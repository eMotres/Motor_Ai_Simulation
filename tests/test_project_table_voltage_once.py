"""The project table corrects a voltage for the 3-D end effect once (results review, 2026-12-24).

A duty saved with the 3-D view on stores its voltages with the factor inside (``result.end3d_k`` names it).  The table took the
phase peak from there and multiplied it a second time: 4 to 6 % low, while the line peak beside it was right.
"""
from __future__ import annotations

import pytest

from motor_ai_sim.development import motors

K = 0.95
RUN = {"T_em_avg_Nm": 40.0, "P_mech_W": 12566.0, "rpm": 3000, "V_line_peak_V": 100.0, "V_phase_peak_V": 60.0, "end3d": {"k_flux": K}}


def row(result, summary=RUN, k_now=None, stored=None):
    return motors._comparison_projection({"name": "rated", "rpm": 3000, "result": result, "summary": summary}, stored or {}, k_now)


def test_a_stamped_result_is_not_corrected_again():
    c = row({"v_ll_peak_v": 95.0, "v_phase_peak_v": 57.0, "end3d_k": K})
    assert c["v_phase_peak_v"] == pytest.approx(57.0) and c["v_phase_peak_v_2d"] == pytest.approx(60.0)
    assert c["v_line_peak_v"] == pytest.approx(95.0) and c["v_line_peak_v_2d"] == pytest.approx(100.0)
    assert c["torque_nm"] == pytest.approx(38.0) and c["torque_nm_2d"] == 40.0            # the torque of the run: corrected once, as before


def test_a_2d_result_is_corrected_once():
    c = row({"v_ll_peak_v": 100.0, "v_phase_peak_v": 60.0})
    assert c["v_phase_peak_v"] == pytest.approx(57.0) and c["v_line_peak_v"] == pytest.approx(95.0)
    c = row({}, RUN)
    assert c["v_line_peak_v"] == pytest.approx(95.0)


def test_the_two_peaks_keep_their_ratio_in_every_case():
    for result in ({"v_ll_peak_v": 95.0, "v_phase_peak_v": 57.0, "end3d_k": K}, {"v_ll_peak_v": 100.0, "v_phase_peak_v": 60.0}):
        for k_now in (None, 0.97):
            c = row(result, k_now=k_now)
            assert c["v_phase_peak_v"] / c["v_line_peak_v"] == pytest.approx(0.6)


def test_a_run_without_a_factor_takes_the_current_one_or_stays_2d():
    bare = {k: v for k, v in RUN.items() if k != "end3d"}
    c = row({"v_ll_peak_v": 100.0, "v_phase_peak_v": 60.0}, bare, k_now=0.97)
    assert c["v_phase_peak_v"] == pytest.approx(58.2) and c["v_line_peak_v"] == pytest.approx(97.0)
    c = row({"v_ll_peak_v": 100.0, "v_phase_peak_v": 60.0}, bare)
    assert c["v_phase_peak_v"] == 60.0 and "v_phase_peak_v_2d" not in c
