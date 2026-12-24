"""One machine wound 2S or 2P must obey one voltage equation.

The coils do not know how they are joined.  At the same COIL current a phase of
two coils in series (2S, current I) and the same two coils in parallel (2P,
current 2·I) carry the same field, so

    torque, iron loss, copper loss    equal
    phase voltage of 2P               exactly half
    terminal power  <sum v*i>         equal
    R_phase                           a quarter

The current and flux series of the solver are those of ONE branch, so the row
v = R*i + dpsi/dt needs the resistance of one branch, R_phase x paths.  It used
the terminal R_phase: the resistive drop of a winding with two paths was half
of what it is, the solved terminal power missed half of the copper loss, and an
imposed voltage drove a different current through the same machine.
"""
from __future__ import annotations

import math
from typing import Any, Dict

import numpy as np
import pytest

from motor_ai_sim.material_context import set_request_materials
from motor_ai_sim.simulation.fem_solver_2d import fem_transient_sliding_band

from tests.test_physics_regression import COMMON, GEO_30MM, K_END, OVERRIDE, RPM

#: Coil current of the pair [A rms]: 2S carries it as the phase current, 2P
#: twice of it.
I_COIL = 60.0


def _solve(connection: str, **over: Any) -> Dict[str, Any]:
    kw = dict(COMMON, element_order=2, demag=False, gamma_deg=0.0)
    kw.update(over)
    set_request_materials(OVERRIDE)
    try:
        # One electrical frame for both: the pair must differ in the winding
        # connection alone, not in a calibrated angle.
        return fem_transient_sliding_band(
            geo_override=dict(GEO_30MM), rpm=RPM, connection=connection,
            end_winding_factor=K_END, daxis_deg=59.9, **kw)
    finally:
        set_request_materials(None)


@pytest.fixture(scope="module")
def imposed_current() -> Dict[str, Dict[str, Any]]:
    return {"2S": _solve("2S", I_phase_rms=I_COIL),
            "2P": _solve("2P", I_phase_rms=2.0 * I_COIL)}


@pytest.fixture(scope="module")
def imposed_voltage() -> Dict[str, Dict[str, Any]]:
    v = dict(drive="voltage", v_delta_deg=10.0)
    return {"2S": _solve("2S", I_phase_rms=I_COIL, v_phase_peak=7.0, **v),
            "2P": _solve("2P", I_phase_rms=2.0 * I_COIL, v_phase_peak=3.5, **v)}


def _series(d: Dict[str, Any], key: str) -> np.ndarray:
    a = np.asarray(d[key], float)
    assert a.size
    return a


@pytest.mark.slow
def test_the_pair_is_the_same_machine(imposed_current):
    s, p = imposed_current["2S"], imposed_current["2P"]
    assert s["n_parallel_eff"] == 1 and p["n_parallel_eff"] == 2
    np.testing.assert_allclose(_series(p, "I_A"), _series(s, "I_A"), rtol=1e-12)
    assert p["T_avg_Nm"] == pytest.approx(s["T_avg_Nm"], rel=1e-9)
    assert p["P_cu_dc_W"] == pytest.approx(s["P_cu_dc_W"], rel=1e-9)
    # the REPORTED resistance stays the one between the winding's terminals
    assert p["R_phase_ohm"] == pytest.approx(s["R_phase_ohm"] / 4.0, rel=1e-9)


@pytest.mark.slow
def test_two_paths_read_half_of_the_series_voltage(imposed_current):
    s, p = imposed_current["2S"], imposed_current["2P"]
    for key in ("V_A", "V_B", "V_C"):
        np.testing.assert_allclose(
            2.0 * _series(p, key), _series(s, key),
            atol=1e-6 * float(np.max(np.abs(_series(s, key)))), rtol=0.0)
    assert p["V_peak"] == pytest.approx(0.5 * s["V_peak"], rel=1e-6)


@pytest.mark.slow
@pytest.mark.parametrize("connection", ["2S", "2P"])
def test_the_terminals_pay_the_whole_copper_loss(imposed_current, connection):
    """The winding part of the terminal power IS the DC copper loss.

    The balance uses the mean current of each step; for a sinusoid sampled N
    times a period that mean is cos(pi/N) of it, hence the square."""
    d = imposed_current[connection]
    bal = d["power_balance"]
    step_mean = math.cos(math.pi / COMMON["n_steps_per_period"]) ** 2
    assert bal["P_winding_R_W"] == pytest.approx(d["P_cu_dc_W"] * step_mean,
                                                 rel=1e-3)
    other = imposed_current["2P" if connection == "2S" else "2S"]
    assert d["P_elec_in_W"] == pytest.approx(other["P_elec_in_W"], rel=1e-6)


@pytest.mark.slow
def test_half_of_the_voltage_drives_the_same_coils(imposed_voltage):
    s, p = imposed_voltage["2S"], imposed_voltage["2P"]
    np.testing.assert_allclose(_series(p, "I_A"), _series(s, "I_A"),
                               atol=1e-3 * float(np.max(np.abs(_series(s, "I_A")))),
                               rtol=0.0)
    assert p["T_avg_Nm"] == pytest.approx(s["T_avg_Nm"], rel=1e-3)


@pytest.fixture(scope="module")
def closed_delta() -> Dict[str, Dict[str, Any]]:
    return {"2S": _solve("2S", I_phase_rms=I_COIL, star_delta="delta"),
            "2P": _solve("2P", I_phase_rms=2.0 * I_COIL, star_delta="delta")}


def _loop(d: Dict[str, Any]) -> Dict[str, float]:
    """The third harmonic round the closed delta, from its EMF and impedance
    (the reported watts are rounded to 0.1 W, too coarse for a 30 mm motor)."""
    row, = [r for r in d["circulating_harmonics"]
            if abs(float(r["harmonic"]) - 3.0) < 1e-6]
    i_rms = row["E_rms_V"] / math.hypot(row["R_ohm"], row["X_ohm"])
    return {"X": row["X_ohm"], "I": i_rms, "P": 3.0 * i_rms ** 2 * row["R_ohm"]}


@pytest.mark.slow
def test_the_closed_delta_burns_the_same_in_series_and_in_parallel(closed_delta):
    """The triplen EMF drives a current round the closed delta.  Through the
    same coils it is the same coil current: the phase of the 2P winding carries
    twice the ampere of the 2S one at a quarter of its impedance, and both burn
    the same power.  With one branch's inductance set against the phase
    resistance the 2P winding read four times its reactance and about a quarter
    of its loss."""
    s, p = closed_delta["2S"], closed_delta["2P"]
    assert p["L0_mH"] == pytest.approx(s["L0_mH"] / 4.0, rel=2e-3)
    ls, lp = _loop(s), _loop(p)
    assert lp["X"] == pytest.approx(ls["X"] / 4.0, rel=5e-3)
    assert lp["I"] == pytest.approx(2.0 * ls["I"], rel=0.02)
    assert lp["P"] == pytest.approx(ls["P"], rel=0.03)


@pytest.mark.slow
@pytest.mark.parametrize("connection", ["2S", "2P"])
def test_the_loop_loss_is_in_the_copper_and_in_the_total(
        imposed_current, closed_delta, connection):
    """The same coil current gives the same field, so a delta burns what the
    star burns plus the loss of the current round its closed loop.  That loss
    was reported on a line of its own and contained in no total: neither in
    P_cu_W, which the thermal model takes as the heat of the winding, nor in
    the loss total and the efficiency."""
    star, delta = imposed_current[connection], closed_delta[connection]
    loop = sum(3.0 * r["E_rms_V"] ** 2 * r["R_ohm"]
               / (r["R_ohm"] ** 2 + r["X_ohm"] ** 2)
               for r in delta["circulating_harmonics"])
    assert loop > 0.0
    copper = float(np.mean(_series(delta, "P_cu_W")) - np.mean(_series(star, "P_cu_W")))
    assert copper == pytest.approx(loop, rel=0.05)       # the rows are rounded
    total = float(np.mean(_series(delta, "P_loss_total_W"))
                  - np.mean(_series(star, "P_loss_total_W")))
    assert total == pytest.approx(copper, rel=1e-6)
    assert delta["P_loss_total_avg_W"] == pytest.approx(
        float(np.mean(_series(delta, "P_loss_total_W"))), abs=1e-3)
