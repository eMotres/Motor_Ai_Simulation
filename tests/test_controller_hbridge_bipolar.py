"""A bipolar H-bridge switches its two diagonals together.

The choice changed only the label: both answers drew the unipolar coil voltage
and summed the unipolar bus current.
"""
from __future__ import annotations

import math

import numpy as np
import pytest

from motor_ai_sim.inverter import waveforms as wf
from motor_ai_sim.inverter.losses import solve_controller
from motor_ai_sim.inverter.topology import Bridge, Leg


def _bridge(mod):
    return Bridge(id="HB1", kind="h_bridge", legs=[Leg(name="P", coils=[1], polarity=1),
                                                   Leg(name="N", coils=[1], polarity=-1)],
                  connection="independent", coils=[1], label="x", modulation=mod)


def test_the_bus_carries_plus_or_minus_the_whole_coil_current():
    st = wf.ModulatorSetup(f_elec_hz=500.0, f_carrier_hz=50_000.0, v_dc_V=800.0,
                           modulation_index=0.8, samples_per_carrier=200)
    u = st.grid()
    i = 100.0 * np.sin(2 * math.pi * u)
    got = {}
    for mod in ("unipolar", "bipolar"):
        s = wf.bridge_states(_bridge(mod), st, u, {"P": 0.0, "N": 180.0})
        a = wf.bridge_states(_bridge(mod), st, u, {"P": 0.0, "N": 180.0}, average=True)
        got[mod] = wf.dc_link_current([s["P"], s["N"]], [i, -i],
                                      mean_states=[a["P"], a["N"]])
    # the same power either way: m * I_peak / 2
    for g in got.values():
        assert g["i_dc_mean_A"] == pytest.approx(40.0, rel=2e-3)
    # bipolar: |i_dc| = |i| at every instant, so rms^2 = I_rms^2
    assert got["bipolar"]["i_cap_rms_A"] == pytest.approx(math.sqrt(5000.0 - 1600.0), rel=5e-3)
    # unipolar: i_dc = i or 0; mean of i^2 * |m sin| = 8 m I^2 / (6 pi)
    assert got["unipolar"]["i_cap_rms_A"] == pytest.approx(
        math.sqrt(1e4 * 0.8 * 4 / (3 * math.pi) - 1600.0), rel=1e-2)


@pytest.mark.parametrize("device, f_c", [("IMCQ120R004M2H", 20_000.0), ("2MBI800XNE120-50", 8000.0)])
def test_the_solve_shows_the_difference_and_keeps_the_losses(device, f_c):
    def run(mod):
        return solve_controller(dict(
            num_slots=12, num_poles=10, single_layer=True, star_delta="star",
            topology="h_bridge", h_bridge_modulation=mod, device=device, v_dc_V=800.0,
            i_phase_rms_A=150.0, f_elec_hz=500.0, f_carrier_hz=f_c, dead_time_us=0.5,
            modulation_index=1.0, p_ac_W=3 * 150.0 * 400.0 / math.sqrt(2) * 0.95,
            cooling={"mode": "liquid", "flow_lpm": 10.0, "t_in_c": 60.0}))
    un, bi = run("unipolar"), run("bipolar")
    assert bi["losses"] == un["losses"]
    assert bi["dc_link"]["i_dc_mean_A"] == pytest.approx(un["dc_link"]["i_dc_mean_A"], rel=0.02)
    # three balanced phases on one link: the single bridges' difference cancels
    assert bi["dc_link"]["i_cap_rms_A"] == pytest.approx(un["dc_link"]["i_cap_rms_A"], rel=0.02)
    # the coil sees no zero level: its rms is the full link
    v = {k: next(iter(o["waveforms"]["coils"].values()))["v_rms_V"] for k, o in (("u", un), ("b", bi))}
    assert v["b"] > 0.95 * 800.0 > v["u"]
