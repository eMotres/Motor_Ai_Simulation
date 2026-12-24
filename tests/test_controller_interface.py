"""The thermal interface between a device and its plate.

The default said "a 9 x 7 mm tab through a 100 um, 5 W/(m.K) pad is ~0.03 K/W".
That pad on that area is 0.32 K/W; on the 12.00 x 9.83 mm tab of the package it
is 0.17 K/W — larger than R_th(j-c) itself.
"""
from __future__ import annotations

import pytest

from motor_ai_sim.inverter import devices as D
from motor_ai_sim.inverter import losses as lo


def _solve(part, **kw):
    r = dict(standalone=True, n_inverters=1, device=part, devices_parallel=1,
             v_dc_V=0.5 * D.get_device(part).v_dss_V, i_phase_rms_A=20.0,
             f_elec_hz=300.0, f_carrier_hz=16_000.0, modulation_index=0.9,
             power_factor=0.9, switching_source="datasheet",
             cooling={"coolant": "water_glycol_50", "flow_lpm": 10.0, "t_in_c": 60.0})
    r.update(kw)
    return lo.solve_controller(r)


def _said(res, words):
    return [w for w in res["warnings"] if words in w]


@pytest.mark.parametrize("part, area_mm2", [
    ("IMCQ120R004M2H", 12.00 * 9.83),       # PG-HDSOP-22-U03, D1 x E2
    ("IMDQ75R004M2H", 12.01 * 10.33),       # PG-HDSOP-22-U01, E1 x D1
    ("IGC019S06S1", 4.336 * 2.616),         # the exposed die, from the card
    ("IGC016K10S2", 4.60 * 2.616),
])
def test_the_default_interface_is_the_pad_it_says_it_is(part, area_mm2):
    want = 100e-6 / (5.0 * area_mm2 * 1e-6)
    r = _solve(part)["thermal"]
    assert r["r_tim_k_w"] == pytest.approx(want, abs=6e-4)
    assert r["r_tim_basis"].startswith("assumed") and f"{area_mm2:.0f} mm2" in r["r_tim_basis"]


def test_the_one_number_for_every_part_is_the_q_dpaks():
    assert lo.DEFAULT_TIM_K_W == pytest.approx(
        100e-6 / (5.0 * 12.00e-3 * 9.83e-3), rel=0.01)


def test_the_junction_sees_the_interface():
    hot, cold = _solve("IMCQ120R004M2H", i_phase_rms_A=150.0), \
        _solve("IMCQ120R004M2H", i_phase_rms_A=150.0, r_tim_k_w=0.03)
    p = hot["bridges"][0]["legs"][0]["p_device_W"]
    dt = hot["thermal"]["t_j_max_c"] - cold["thermal"]["t_j_max_c"]
    # at least the watts through the added 0.14 K/W; the hotter channel adds more
    assert dt >= p * (0.17 - 0.03) * 0.95 and dt < p * (0.17 - 0.03) * 1.6


def test_a_stated_interface_no_pad_can_reach_is_said():
    r = _solve("IMCQ120R004M2H", r_tim_k_w=0.03)       # 3.5 mm2 K/W
    assert r["thermal"]["r_tim_k_w"] == 0.03           # used as stated ...
    assert r["thermal"]["r_tim_basis"] == "the request"
    assert len(_said(r, "soldered or sintered joint")) == 1      # ... and said
    assert not _said(_solve("IMCQ120R004M2H", r_tim_k_w=0.06), "soldered")
    assert not _said(_solve("IMCQ120R004M2H"), "soldered")


@pytest.mark.parametrize("part", ["IQE050N08NM5SC", "IQE018N06NM6SC"])
def test_a_part_cooled_through_its_board_says_the_board_is_missing(part):
    assert len(_said(_solve(part), "circuit board")) == 1
    assert not _said(_solve(part, r_tim_k_w=4.0), "circuit board")
    assert not _said(_solve(part, r_spread_k_w=4.0), "circuit board")


@pytest.mark.parametrize("part", ["FS03MR12A7MA2B", "2MBI800XNE120-50"])
def test_modules_keep_their_own_interface_and_get_none_of_these(part):
    r = _solve(part)
    assert not _said(r, "R_th TIM")
    assert not r["thermal"]["r_tim_basis"].startswith("assumed")
