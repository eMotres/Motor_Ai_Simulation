"""The ends of a short stack take flux from the magnets, not from the winding: the 3-D factor belongs to the magnets' part of a
loaded voltage (voltage_3d.load_factor; second review of 2026-12-24)."""
from __future__ import annotations

import math

import pytest

from motor_ai_sim import voltage_3d as V

K = 0.9534


def _run(k=1.0, *, rpm=4700.0, p=10, psi=0.0318, ld=0.088, lq=0.0621, ohm=0.0122, amps=166.0, gamma=8.0, gen=False, delta=False):
    """The fundamental line voltage of a dq machine whose magnets give k x psi, and the summary of its 2-D run (k = 1)."""
    w = 2.0 * math.pi * rpm / 60.0 * p
    i, g = amps * math.sqrt(2.0), math.radians(gamma)
    i_d, i_q = -i * math.sin(g), (-i if gen else i) * math.cos(g)
    v_d = ohm * i_d - w * lq * 1e-3 * i_q
    v_q = ohm * i_q + w * (k * psi + ld * 1e-3 * i_d)
    root3 = 1.0 if delta else math.sqrt(3.0)
    v = math.hypot(v_d, v_q) * root3
    s = {"rpm": rpm, "KV_noload_rpm_per_V_line": rpm / (w * psi * root3), "psi_pm_Wb": psi, "V1_LL_V": v,
         "I_winding_rms_A": amps, "gamma_deg": gamma, "R_phase_ohm": ohm, "Lq_chord_mH": lq, "Ld_mH": ld,
         "star_delta": "delta" if delta else "star", "op_mode": "generator" if gen else "motor",
         "V_line_peak_V": 1.03 * v}
    return v, s


@pytest.mark.parametrize("kw", [{}, {"amps": 212.0, "gamma": 12.0, "rpm": 5300.0}, {"gen": True, "gamma": 6.0},
                                {"delta": True, "ohm": 0.0053}, {"rpm": 1000.0, "amps": 110.0}])
def test_the_factor_of_a_loaded_voltage_is_that_of_the_machine_with_weaker_magnets(kw):
    v2, s = _run(**kw)
    v3, _ = _run(K, **kw)
    k_v = V.load_factor(s, K)
    assert k_v == pytest.approx(v3 / v2, abs=6e-4)
    assert K < k_v < 1.0                       # the whole voltage was multiplied by K before: low, the unsafe side


def test_without_a_current_it_is_the_flux_factor():
    _, s = _run(amps=0.0)
    assert V.load_factor(s, K) == pytest.approx(K, abs=1e-9)
    del s["Lq_chord_mH"], s["gamma_deg"]       # nothing else is needed at no load
    assert V.load_factor(s, K) == pytest.approx(K, abs=1e-9)


@pytest.mark.parametrize("gone", ["rpm", "KV_noload_rpm_per_V_line", "psi_pm_Wb", "V1_LL_V", "I_winding_rms_A", "gamma_deg"])
def test_a_summary_that_lacks_a_number_keeps_the_earlier_rule(gone):
    _, s = _run()
    s[gone] = None
    assert V.load_factor(s, K) == K
    assert V.load_factor(None, K) == K and V.load_factor({}, K) == K
    assert V.load_factor(s, None) is None and V.load_factor(s, 0.2) is None          # no factor, or one that is refused


def test_a_contradiction_in_the_stored_numbers_makes_no_finer_claim():
    _, s = _run()
    s["V1_LL_V"] = 60.0                        # less than the drop across the magnets alone
    assert V.load_factor(s, K) == K


def test_the_shown_peak_takes_it_and_the_flux_factor_keeps_its_name():
    v2, s = _run()
    p, k_v = V.peak({"summary": s}, K), V.load_factor(s, K)
    assert p["v"] == pytest.approx(1.03 * v2 * k_v) and p["v_2d"] == pytest.approx(1.03 * v2)
    # `k` is read as the flux factor (KV of the support catalog, the k_3d of the report): it stays that; `k_v` is this voltage's
    assert p["k"] == K and p["k_v"] == pytest.approx(k_v) and p["basis"] == V.BASIS_3D
    assert V.peak({"summary": {}}, K)["k_v"] is None and V.peak({"summary": {"V_line_peak_V": 10.0}})["k_v"] is None
    # a peak stored with the flux factor of an earlier record goes back to 2-D by its stamp and takes the rule once
    d = {"summary": s, "result": {"v_ll_peak_v": 1.03 * v2 * 0.9641, "end3d_k": 0.9641}}
    assert V.peak(d, K)["v"] == pytest.approx(p["v"])
    assert V.peak(d)["v"] == pytest.approx(1.03 * v2 * V.load_factor(s, 0.9641)) and V.peak(d)["k"] == 0.9641


def test_the_no_load_kv_takes_the_flux_factor_and_a_loaded_kv_that_of_its_voltage():
    _, s = _run()
    kv0 = s["KV_noload_rpm_per_V_line"]
    assert V.kv({"summary": s}, K)["v"] == pytest.approx(kv0 / K)
    d = {"summary": s, "result": {"kv_rpm_per_v": 16.0, "kv_is_noload": False}}
    assert V.kv(d, K)["v"] == pytest.approx(16.0 / V.load_factor(s, K)) and V.kv(d, K)["k"] == K
    d["result"]["kv_is_noload"] = True
    assert V.kv(d, K)["v"] == pytest.approx(16.0 / K)
