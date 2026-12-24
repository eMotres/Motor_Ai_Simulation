"""A sleeve whose fit has OPENED at temperature stands off the rotor.

The effective interference came out negative, the note said "the band is no
longer clamping", and the solve then put the band on the rotor with no gap: it
carried load from the first rpm.  Now that gap is in the joint.

Reference: the closed solution of two concentric rings (Lame, plane stress).
"""
from __future__ import annotations

import pytest
from shapely.geometry import Point

from motor_ai_sim.simulation.mechanical import contact as ctc
from motor_ai_sim.simulation.mechanical import rotor_stress as rs
from tests._ring_closed_form import joint_pressure

A, B, C = 20.0, 50.0, 53.0              # mm: bore, joint, outside of the band
FIT, COLD = 0.033, -40.0                 # mm radial at 20 C, degC
IRON = "20SW1200"
#: stiff, light, and it keeps its size: the iron shrinks away from it
BAND = {"category": "insulator", "density": 1600.0, "youngs_modulus_gpa": 215.0,
        "poisson_ratio": 0.3, "tensile_strength_mpa": 2700.0, "cte_ppm_k": 0.0}


def _rings():
    fe = rs.part_mech("rotor", IRON)
    gap = fe.cte_1 * (20.0 - COLD) * B - FIT                  # mm, radial
    return (A, B, fe.E, fe.nu, fe.density), (
        B, C, BAND["youngs_modulus_gpa"] * 1e9, BAND["poisson_ratio"],
        BAND["density"]), gap


def _solve(rpm: float):
    ring = lambda ri, ro: Point(0, 0).buffer(ro, resolution=48).difference(  # noqa: E731
        Point(0, 0).buffer(ri, resolution=48))
    return rs.solve_rotor_stress(
        {"rotor": ring(A, B), "magnets": [], "sleeve": ring(B, C),
         "shaft": None, "sleeve_r_mm": (B, C)},
        {"rotor_core": IRON, "magnet": "F52SH_120C", "shaft": IRON,
         "sleeve": "test band"},
        rpm, 1.0, FIT, stack_length_mm=50.0, mesh_size_mm=3.0, order=2,
        with_field=False, material_overrides={"test band": BAND},
        contacts={"sleeve_rotor": ctc.ContactSpec("separation", 0.0)},
        part_temps_c={"rotor_core": COLD, "sleeve": COLD},
        lift_off_solves=0, case_mode="single", loads="centrifugal")


def _joint(out):
    case = out["cases"][out["primary_case"]]
    return case["interfaces"]["sleeve_rotor"], case["parts"]["sleeve"]


def test_an_opened_band_carries_only_itself_until_the_rotor_reaches_it():
    ring, band, gap = _rings()
    rpm = 10000.0
    # held shut, the joint would have to pull: so the exact answer is "open"
    assert gap == pytest.approx(0.003) and joint_pressure(ring, band, rpm, -gap) < 0.0
    # and a band that rests on the rotor WOULD be pressed: the old answer
    assert joint_pressure(ring, band, rpm, 0.0) > 0.1e6
    out = _solve(rpm)
    assert out["interference_effective_mm"] == pytest.approx(-gap, abs=1e-4)
    joint, sleeve = _joint(out)
    assert joint["open_fraction"] == pytest.approx(1.0)
    assert joint["pressure_max_mpa"] == pytest.approx(0.0, abs=1e-6)
    # a free thin ring: s_t = rho w^2 r^2, 4.7 MPa here
    own = BAND["density"] * (rpm * 3.14159265 / 30.0) ** 2 * (51.5e-3) ** 2 * 1e-6
    assert sleeve["hoop_max_mpa"] == pytest.approx(own, rel=0.05)


def test_the_opened_band_is_loaded_once_the_rotor_has_grown_into_it():
    ring, band, gap = _rings()
    rpm = 36000.0
    exact = joint_pressure(ring, band, rpm, -gap) * 1e-6
    touching = joint_pressure(ring, band, rpm, 0.0) * 1e-6
    assert 0.0 < exact < 0.6 * touching
    joint, _sleeve = _joint(_solve(rpm))
    assert joint["open_fraction"] == pytest.approx(0.0, abs=0.01)
    # 0.1 um of the 3 um gap is 0.02 MPa
    assert joint["pressure_mean_mpa"] == pytest.approx(exact, abs=0.04)


def test_a_closed_fit_is_solved_as_before():
    """No gap where the band still clamps: the pair gaps stay zero."""
    ring, band, _gap = _rings()
    warm = dict(part_temps_c={"rotor_core": 20.0, "sleeve": 20.0})
    out = rs.solve_rotor_stress(
        {"rotor": Point(0, 0).buffer(B, resolution=48).difference(
            Point(0, 0).buffer(A, resolution=48)), "magnets": [],
         "sleeve": Point(0, 0).buffer(C, resolution=48).difference(
             Point(0, 0).buffer(B, resolution=48)),
         "shaft": None, "sleeve_r_mm": (B, C)},
        {"rotor_core": IRON, "magnet": "F52SH_120C", "shaft": IRON,
         "sleeve": "test band"},
        10000.0, 1.0, FIT, stack_length_mm=50.0, mesh_size_mm=3.0, order=2,
        with_field=False, material_overrides={"test band": BAND},
        contacts={"sleeve_rotor": ctc.ContactSpec("separation", 0.0)},
        lift_off_solves=0, case_mode="single", loads="centrifugal", **warm)
    joint, _sleeve = _joint(out)
    assert joint["pressure_mean_mpa"] == pytest.approx(
        joint_pressure(ring, band, 10000.0, FIT) * 1e-6, rel=0.02)
