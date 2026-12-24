"""The answer says what its safety factors cover.

A failure mode without a card value was skipped without a word: a wound sleeve
in pure shear read 1000.  A part above its material's temperature limit kept its
room-temperature strength.  Nothing said that fatigue is not computed.  And the
hub, solved as one piece with the ring, pulled it inwards at speed, which no key
and no press fit can do.
"""
from __future__ import annotations

import numpy as np
import pytest
from shapely.geometry import Point

from motor_ai_sim.simulation.mechanical import contact as ctc
from motor_ai_sim.simulation.mechanical import rotor_stress as rs
from motor_ai_sim.simulation.mechanical.strength_scope import strength_scope
from tests._ring_closed_form import joint_pressure

STEEL = "20SW1200"
HUB = "Aluminium_6061"


def _missing(scope):
    return {(m["part"], m["mode"]) for m in scope["missing"]}


# ---------------------------------------------------------------------------
# failure modes and temperature limits
# ---------------------------------------------------------------------------

def test_a_wound_sleeve_names_the_modes_nobody_checked():
    band = rs.part_mech("sleeve", "HM63_UD_60")
    # 60 MPa of pure shear in the sleeve's own axes: the factor is the clamp
    s = 60.0e6
    sf = rs.element_safety_factor(band, "sleeve", np.array([s * 3 ** 0.5]),
                                  np.array([s]), np.array([-s]),
                                  np.array([0.0]), np.array([0.0]))
    assert sf[0] == rs.SF_CLAMP
    scope = strength_scope({"sleeve": band})
    assert {("sleeve", "in_plane_shear"), ("sleeve", "transverse_tension"),
            ("sleeve", "fibre_compression")} <= _missing(scope)
    assert scope["complete"] is False
    assert all(m["why"] for m in scope["missing"])


def test_iron_and_magnets_with_full_cards_are_complete():
    scope = strength_scope({"rotor": rs.part_mech("rotor", STEEL),
                            "magnet": rs.part_mech("magnet", "F52SH_120C"),
                            "shaft": rs.part_mech("shaft", HUB)})
    assert scope["complete"] and not scope["missing"]
    assert {(m["part"], m["mode"]) for m in scope["modes"]} == {
        ("rotor", "yield"), ("shaft", "yield"),
        ("magnet", "tension"), ("magnet", "compression")}


def test_a_magnet_card_without_compressive_strength_is_not_complete():
    ov = {"brittle": {"category": "magnet", "density": 7500.0,
                      "youngs_modulus_gpa": 160.0, "poisson_ratio": 0.24,
                      "tensile_strength_mpa": 80.0}}
    scope = strength_scope({"magnet": rs.part_mech("magnet", "brittle", ov)})
    assert _missing(scope) == {("magnet", "compression")}


def test_a_part_above_the_limit_of_its_material_is_named():
    band = rs.part_mech("sleeve", "T800_UD_60")
    assert band.max_temp_c == 180.0
    hot = strength_scope({"sleeve": band}, {"sleeve": 200.0})
    assert hot["over_temperature"] == [
        {"part": "sleeve", "temp_c": 200.0, "limit_c": 180.0}]
    warm = strength_scope({"sleeve": band}, {"sleeve": 150.0})
    assert not warm["over_temperature"]
    # inside the limit, but the strength on the card is the 20 C one
    assert warm["hotter_than_card"] == [{"part": "sleeve", "temp_c": 150.0}]
    assert not strength_scope({"sleeve": band}, {"sleeve": 20.0})["hotter_than_card"]


def test_fatigue_and_repeated_loading_are_named_as_not_computed():
    scope = strength_scope({"rotor": rs.part_mech("rotor", STEEL)})
    assert scope["static_only"] is True
    assert scope["not_computed"] == ["fatigue", "repeated_loading"]


# ---------------------------------------------------------------------------
# the hub joint, against the closed solution of two glued rings
# ---------------------------------------------------------------------------

A, B, C = 20.0, 35.0, 55.0               # mm: hub bore, joint, rotor OD
RPM = 9000.0


def _solve(kind: str, **kw):
    ring = lambda ri, ro: Point(0, 0).buffer(ro, resolution=48).difference(  # noqa: E731
        Point(0, 0).buffer(ri, resolution=48))
    return rs.solve_rotor_stress(
        {"rotor": ring(B, C), "magnets": [], "sleeve": None,
         "shaft": ring(A, B), "sleeve_r_mm": (0.0, 0.0)},
        {"rotor_core": STEEL, "magnet": "F52SH_120C", "shaft": HUB},
        RPM, 1.2, 0.0, stack_length_mm=50.0, mesh_size_mm=3.0, order=2,
        with_field=False, contacts={"shaft_rotor": ctc.ContactSpec(kind, 0.0)},
        lift_off_solves=0, loads="centrifugal", **kw)


def test_a_glued_hub_says_how_hard_it_pulls_the_ring_inwards():
    al, fe = rs.part_mech("shaft", HUB), rs.part_mech("rotor", STEEL)
    exact = -joint_pressure((A, B, al.E, al.nu, al.density),
                            (B, C, fe.E, fe.nu, fe.density), 1.2 * RPM)
    assert exact > 0.0                                       # it does pull
    out = _solve("bonded")
    hub = out["hub_joint"]
    assert hub["assumed_glued"] is True
    assert hub["rpm"] == pytest.approx(1.2 * RPM)            # the fastest case
    assert hub["tension_mean_mpa"] == pytest.approx(exact * 1e-6, rel=0.01)
    assert out["strength_scope"]["complete"] is True


def test_a_hub_that_may_open_does_not_pull():
    hub = _solve("separation", case_mode="single")["hub_joint"]
    assert hub["assumed_glued"] is False
    assert hub["tension_max_mpa"] == hub["tension_mean_mpa"] == 0.0


def test_a_rotor_without_a_hub_has_no_hub_joint():
    out = rs.solve_rotor_stress(
        {"rotor": Point(0, 0).buffer(C, resolution=48).difference(
            Point(0, 0).buffer(B, resolution=48)), "magnets": [], "sleeve":
         Point(0, 0).buffer(C + 2, resolution=48).difference(
             Point(0, 0).buffer(C, resolution=48)), "shaft": None,
         "sleeve_r_mm": (C, C + 2)},
        {"rotor_core": STEEL, "magnet": "F52SH_120C", "shaft": HUB,
         "sleeve": "HM63_UD_60"},
        RPM, 1.0, 0.02, stack_length_mm=50.0, mesh_size_mm=4.0, order=1,
        with_field=False, lift_off_solves=0, case_mode="single",
        loads="centrifugal")
    assert out["hub_joint"] is None
    assert ("sleeve", "in_plane_shear") in _missing(out["strength_scope"])
