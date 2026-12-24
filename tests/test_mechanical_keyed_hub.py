"""A hub keyed into the bore presses on the ring and never pulls it.

A ``bonded`` hub, the default until 2026-12-24, makes ring and hub one piece: at
speed the hub holds the ring back with a tension that keys, screws or a press fit
cannot carry.  The stress of the thin iron at the bore is then read too low.

Hand references: two rings with a radial fit on a common joint (Lame plus spin),
and the free spinning ring once the joint has opened.
"""
from __future__ import annotations

import math

import pytest
from shapely import affinity
from shapely.geometry import Point, Polygon

from motor_ai_sim.simulation.mechanical import contact as ctc
from motor_ai_sim.simulation.mechanical import rotor_stress as rs
from tests._ring_closed_form import joint_pressure, ring_of

A, B, C, L = 20.0, 30.0, 50.0, 40.0         # mm: hub bore, joint, rotor OD, stack
MAT = {"rotor_core": "20SW1200", "shaft": "Aluminium_7075", "magnet": "F52SH_120C"}
HUB, RING = (rs.part_mech(p, MAT[k]) for p, k in (("shaft", "shaft"), ("rotor", "rotor_core")))


def _keyed(fit=None, mu=0.0):
    return {"shaft_rotor": ctc.ContactSpec("keyed", mu, fit)}


def _ring(ri, ro):
    return Point(0, 0).buffer(ro, quad_segs=64).difference(
        Point(0, 0).buffer(ri, quad_segs=64))


def _solve(rpm, contacts, *, torque=0.0, temps=None, mesh=2.0, lift=0):
    out = rs.solve_rotor_stress(
        {"rotor": _ring(B, C), "shaft": _ring(A, B), "magnets": [], "sleeve": None,
         "sleeve_r_mm": (0.0, 0.0)},
        MAT, rpm, 1.0, 0.0, stack_length_mm=L, mesh_size_mm=mesh, order=2,
        with_field=False, lift_off_solves=lift, case_mode="single",
        contacts=contacts, part_temps_c=temps,
        loads="both" if torque else "centrifugal", torque_nm=torque)
    return out, out["cases"][out["primary_case"]]


def _p(rpm, fit):
    """Joint pressure of the closed solution, MPa."""
    return joint_pressure(ring_of(HUB, A, B), ring_of(RING, B, C), rpm, fit) * 1e-6


def _free_ring_hoop(rpm):
    a, b = B * 1e-3, C * 1e-3
    return RING.density * (rpm * math.pi / 30.0) ** 2 / 4.0 * (
        (3.0 + RING.nu) * b * b + (1.0 - RING.nu) * a * a) * 1e-6


@pytest.mark.parametrize("rpm", [0.0, 15000.0])
def test_a_press_fit_hub_has_its_lame_pressure(rpm):
    exact = _p(rpm, 0.02)
    assert exact > 5.0                                    # still pressed
    _out, case = _solve(rpm, _keyed(0.02))
    joint = case["interfaces"]["shaft_rotor"]
    assert case["contact"]["converged"]
    assert joint["pressure_mean_mpa"] == pytest.approx(exact, rel=0.01)
    assert joint["open_fraction"] == 0.0


@pytest.mark.parametrize("fit", [0.0, -0.02])
def test_an_open_hub_leaves_the_ring_to_itself(fit):
    rpm = 30000.0
    assert _p(rpm, fit) < -1.0                            # a glued hub would pull
    _out, case = _solve(rpm, _keyed(fit))
    joint = case["interfaces"]["shaft_rotor"]
    assert case["contact"]["converged"]
    assert joint["open_fraction"] == 1.0
    assert joint["pressure_min_mpa"] >= 0.0
    assert case["parts"]["rotor"]["hoop_max_mpa"] == pytest.approx(
        _free_ring_hoop(rpm), rel=0.01)


def test_the_glued_hub_reads_the_ring_too_low():
    """What a bonded joint does to the same ring: the size of the point."""
    _o, glued = _solve(30000.0, {"shaft_rotor": ctc.ContactSpec("bonded", 0.0)})
    _o, keyed = _solve(30000.0, None)                     # the default
    ratio = (keyed["parts"]["rotor"]["hoop_max_mpa"]
             / glued["parts"]["rotor"]["hoop_max_mpa"])
    assert glued["interfaces"]["shaft_rotor"]["pressure_mean_mpa"] < -1.0
    assert ratio > 1.05


def test_the_keys_carry_the_torque_of_an_open_joint():
    _o, still = _solve(30000.0, _keyed(-0.02))
    _o, case = _solve(30000.0, _keyed(-0.02), torque=60.0)
    joint = case["interfaces"]["shaft_rotor"]
    assert case["contact"]["converged"]
    assert joint["open_fraction"] == 1.0
    assert abs(joint["torque_transmitted_nm"]) == pytest.approx(60.0, rel=1e-3)
    assert abs(joint["key_torque_nm"]) == pytest.approx(60.0, rel=1e-3)
    assert case["torque_balance"] == pytest.approx(1.0, abs=1e-6)
    # the ring is loaded by the torque, not bent by a drifting hub
    assert case["parts"]["rotor"]["hoop_max_mpa"] == pytest.approx(
        still["parts"]["rotor"]["hoop_max_mpa"], rel=0.02)


def test_a_hot_aluminium_hub_presses_from_inside():
    temps = {"rotor_core": 150.0, "shaft": 150.0}
    grow = B * 130.0 * (HUB.cte_pair()[0] - RING.cte_pair()[0])
    assert grow > 0.03                                    # mm
    out, case = _solve(0.0, _keyed(-0.01), temps=temps)
    joint = case["interfaces"]["shaft_rotor"]
    assert joint["fit_effective_mm"] == pytest.approx(grow - 0.01, rel=1e-3)
    assert joint["pressure_mean_mpa"] == pytest.approx(_p(0.0, grow - 0.01), rel=0.01)
    assert "hub fit" in out["thermal"]["applied_as"]


def test_without_a_given_fit_the_heat_is_left_out_and_said():
    temps = {"rotor_core": 150.0, "shaft": 150.0}
    out, case = _solve(0.0, _keyed(), temps=temps)
    joint = case["interfaces"]["shaft_rotor"]
    assert joint["fit_given"] is False and joint["fit_effective_mm"] == 0.0
    assert joint["pressure_max_mpa"] < 1e-6
    assert out["hub_joint"]["fit_given"] is False


def test_the_opening_speed_of_a_press_fit():
    lo, hi = 1000.0, 60000.0
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        lo, hi = (mid, hi) if _p(mid, 0.02) > 0.0 else (lo, mid)
    out, _case = _solve(1.3 * lo, _keyed(0.02), lift=8)
    assert out["lift_off_rpm"]["shaft_rotor"] == pytest.approx(lo, rel=0.03)


# ── a spoke rotor: the full model and one sector are the same joint ─────────

def _spoke():
    poles = 4
    rotor, magnets = _ring(20.0, 50.0), []
    slab = Polygon([(26.0, -4.0), (46.0, -4.0), (46.0, 4.0), (26.0, 4.0)])
    for k in range(poles):
        m = affinity.rotate(slab, 360.0 * k / poles, origin=(0, 0))
        magnets.append((m, 1 if k % 2 == 0 else -1))
        rotor = rotor.difference(m)
    return {"rotor": rotor, "magnets": magnets, "shaft": _ring(14.0, 20.0),
            "sleeve": None, "sleeve_r_mm": (0.0, 0.0)}


def _spoke_case(symmetry, contacts):
    out = rs.solve_rotor_stress(
        _spoke(), MAT, 20000.0, 1.0, 0.0, stack_length_mm=50.0, mesh_size_mm=1.5,
        order=2, with_field=False, contacts=contacts, lift_off_solves=0,
        case_mode="single", loads="both", torque_nm=40.0, symmetry=symmetry)
    return out["cases"][out["primary_case"]]


def test_one_sector_of_a_keyed_spoke_rotor_is_the_whole_rotor():
    full, sector = (_spoke_case(s, _keyed(0.005)) for s in ("full", "sector"))
    for case in (full, sector):
        assert case["contact"]["converged"]
        assert case["interfaces"]["shaft_rotor"]["pressure_min_mpa"] >= 0.0
        assert abs(case["interfaces"]["shaft_rotor"]["key_torque_nm"]) == \
            pytest.approx(40.0, rel=0.02)
    assert sector["rotor_od_growth_um"] == pytest.approx(
        full["rotor_od_growth_um"], rel=0.02)
    assert sector["parts"]["rotor"]["von_mises_p995_mpa"] == pytest.approx(
        full["parts"]["rotor"]["von_mises_p995_mpa"], rel=0.05)


@pytest.mark.parametrize("raw,field", [
    ({"magnet_rotor": {"type": "keyed"}}, "contacts.magnet_rotor.type"),
    ({"shaft_rotor": {"type": "bonded", "fit_mm": 0.02}}, "contacts.shaft_rotor.fit_mm"),
    ({"shaft_rotor": {"type": "keyed", "fit_mm": "x"}}, "contacts.shaft_rotor.fit_mm"),
    ({"shaft_rotor": {"type": "keyed", "fit_mm": 5}}, "contacts.shaft_rotor.fit_mm")])
def test_a_wrong_fit_is_refused_by_name(raw, field):
    with pytest.raises(ctc.ContactConfigError) as err:
        ctc.parse_contacts(raw)
    assert err.value.field_name == field


def test_the_hub_is_keyed_unless_the_caller_says_bonded():
    assert ctc.parse_contacts(None)["shaft_rotor"].as_dict() == {
        "type": "keyed", "mu": 0.0}
    glued = ctc.parse_contacts({"shaft_rotor": {"type": "bonded"}})
    assert glued["shaft_rotor"].type == "bonded"
    spec = ctc.parse_contacts('{"shaft_rotor": {"type": "keyed", "fit_mm": -0.02}}')
    assert spec["shaft_rotor"].as_dict() == {"type": "keyed", "mu": 0.0, "fit_mm": -0.02}


def test_a_stored_bonded_hub_nobody_picked_is_the_old_default():
    mag = {"type": "separation", "mu": 0.2}
    hub = {"type": "bonded", "mu": 0}
    assert ctc.saved_contacts({"magnet_rotor": mag, "shaft_rotor": hub}) == {
        "magnet_rotor": mag}
    picked = {"shaft_rotor": {**hub, "chosen": True}}
    assert ctc.saved_contacts(picked) == picked
    assert ctc.parse_contacts(picked)["shaft_rotor"].type == "bonded"
    assert ctc.saved_contacts(None) == {}


def test_another_fit_is_another_answer_in_the_cache():
    from motor_ai_sim.routes import mechanical as rm
    sig = [rm._contact_sig({"shaft_rotor": _keyed(f)["shaft_rotor"].as_dict()})
           for f in (0.0, 0.0, -0.02, None)]
    assert sig[0] == sig[1] and len({sig[0], sig[2], sig[3]}) == 3
    # the other joints keep the key they had, so stored answers stay reachable
    assert rm._contact_sig({"magnet_rotor": {"type": "separation", "mu": 0.2}}) == (
        ("magnet_rotor", "separation", 0.2),)


def test_the_answer_says_with_which_fit_the_hub_was_solved():
    out, _case = _solve(15000.0, _keyed(0.02))
    hub = out["hub_joint"]
    assert hub["type"] == "keyed" and not hub["assumed_glued"]
    assert hub["fit_cold_mm"] == pytest.approx(0.02)
    assert hub["fit_effective_mm"] == pytest.approx(0.02)
