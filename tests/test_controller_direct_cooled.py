"""Direct liquid cooled six-packs (pin fins in the coolant) in the loss model.

Their datasheets print the resistance from the junction to the COOLING FLUID
(R_th,j-f).  Base plate and film are inside that number, so nothing may be
added to it: no thermal grease, no cold plate, no air-cooled heatsink.
"""
from __future__ import annotations

import pytest

from motor_ai_sim.inverter import devices as D
from motor_ai_sim.inverter import losses as lo

PARTS = ["FS01M3R08A7MA2B", "FS01MR08A8MA2C", "FS01MR12A8MA2B",
         "FS02MR08A7MA2B", "FS02MR12A8MA2B", "FS03MR12A7MA2B"]


def _req(part="FS03MR12A7MA2B", **kw):
    cooling = {"coolant": "water_glycol_50", "flow_lpm": 10.0, "t_in_c": 60.0}
    cooling.update(kw.pop("cooling", {}))
    r = dict(standalone=True, n_inverters=1, device=part, devices_parallel=1,
             v_dc_V=750.0, i_phase_rms_A=200.0, f_elec_hz=500.0,
             f_carrier_hz=10_000.0, modulation_index=0.9, power_factor=0.9,
             dead_time_us=0.5, cooling=cooling)
    r.update(kw)
    return r


@pytest.mark.parametrize("part", PARTS)
def test_the_junction_sits_on_the_coolant_not_on_a_cold_plate(part):
    card = D.get_device(part)
    assert card.direct_liquid_cooled
    assert card.r_th_jf_test_flow_lpm == 10.0
    # what the page sends for every device: a 0.03 K/W interface
    r = lo.solve_controller(_req(part, r_tim_k_w=0.03))
    th = r["thermal"]
    p_dev = max(lg["p_device_W"] for b in r["bridges"] for lg in b["legs"])
    assert th["r_tim_k_w"] == 0.0 and th["r_coldplate_k_w"] == 0.0
    assert th["r_th_reference"] == "fluid"
    assert th["t_case_c"] == th["t_coolant_mean_c"]
    assert th["t_j_max_c"] == pytest.approx(
        th["t_coolant_mean_c"] + p_dev * card.r_th_jc_k_w, abs=0.15)
    assert th["coolant_rise_K"] > 0.5                  # the fluid still warms up
    assert not any("R_th(j-f)" in w for w in r["warnings"])


@pytest.mark.parametrize("cooling, word", [
    ({"flow_lpm": 5.0}, "5 L/min"),
    ({"coolant": "water"}, "water at 10 L/min"),
])
def test_another_flow_or_coolant_than_the_datasheets_is_said(cooling, word):
    r = lo.solve_controller(_req(cooling=cooling))
    hit = [w for w in r["warnings"] if "R_th(j-f)" in w]
    assert len(hit) == 1 and word in hit[0] and "NOT corrected" in hit[0]


def test_a_stated_plate_does_not_exist_for_this_module():
    plain = lo.solve_controller(_req())
    r = lo.solve_controller(_req(cooling={"r_override_k_w": 0.05}))
    assert r["thermal"]["t_j_max_c"] == plain["thermal"]["t_j_max_c"]
    assert any("has no cold plate" in w for w in r["warnings"])


def test_an_air_cooled_direct_liquid_module_is_refused():
    with pytest.raises(lo.ControllerRefusal) as exc:
        lo.solve_controller(_req(cooling={"mode": "air_forced"}))
    assert exc.value.code == "direct_liquid_module"


def test_a_discrete_part_keeps_its_interface_and_plate():
    r = lo.solve_controller(_req("IMCQ120R004M2H", r_tim_k_w=0.03))
    assert r["thermal"]["r_tim_k_w"] == 0.03
    assert r["thermal"]["r_coldplate_k_w"] > 0.0
    assert r["thermal"]["r_th_reference"] == "case"
