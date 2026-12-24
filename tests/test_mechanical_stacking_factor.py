"""A laminated rotor core is k_f metal: weight, stiffness and stress.

The solve is per metre of stack.  It used to take the core as solid steel, so
the page's iron mass was 1/k_f too high, and the stress from everything the core
carries besides itself (magnets, band, hub, torque, pull) was k_f times the
stress in the sheet: 5 % too low at k_f 0.95, 8 % at 0.92.

Hand references: the plain spinning ring and two rings on a common joint (Lame).
"""
from __future__ import annotations

import math

import pytest
from shapely.geometry import Point

from motor_ai_sim.simulation.mechanical import contact as ctc
from motor_ai_sim.simulation.mechanical import rotor_stress as rs
from tests._ring_closed_form import joint_pressure

A, B, C = 30.0, 50.0, 55.0              # mm: bore, outside of the core, of the band
L = 60.0                                # mm, stack
IRON = {"category": "steel", "form": "lamination", "density": 7600.0, "youngs_modulus_gpa": 200.0,
        "poisson_ratio": 0.3, "yield_strength_mpa": 400.0}
#: a solid ring around the core: isotropic, so the closed solution holds
BAND = {"category": "insulator", "density": 7800.0, "youngs_modulus_gpa": 180.0,
        "poisson_ratio": 0.3, "tensile_strength_mpa": 900.0}


def _solve(kf, rpm, fit=0.0):
    ring = lambda ri, ro: Point(0, 0).buffer(ro, quad_segs=64).difference(  # noqa: E731
        Point(0, 0).buffer(ri, quad_segs=64))
    out = rs.solve_rotor_stress(
        {"rotor": ring(A, B), "magnets": [], "shaft": None,
         "sleeve": ring(B, C), "sleeve_r_mm": (B, C)},
        {"rotor_core": "iron", "magnet": "F52SH_120C", "shaft": "iron",
         "sleeve": "band"},
        rpm, 1.0, fit, stack_length_mm=L, mesh_size_mm=2.0, order=2,
        with_field=False, lift_off_solves=0, case_mode="single",
        loads="centrifugal",
        contacts={"sleeve_rotor": ctc.ContactSpec("bonded", 0.0)},
        material_overrides={"iron": dict(IRON, stacking_factor=kf),
                            "band": BAND})
    return out, out["cases"][out["primary_case"]]


def _rings(kf):
    return ((A, B, 200e9 * kf, 0.3, 7600.0 * kf), (B, C, 180e9, 0.3, 7800.0))


def _bore_hoop_mpa(p_joint_pa, rpm, kf):
    """Hoop stress in the SHEET at the bore of a ring under a joint pressure
    (positive = pressed inwards) and its own spin."""
    a, b = A * 1e-3, B * 1e-3
    own = 7600.0 * (rpm * math.pi / 30.0) ** 2 / 4.0 * (
        (3.0 + 0.3) * b * b + (1.0 - 0.3) * a * a)
    return (own - 2.0 * p_joint_pa / kf * b * b / (b * b - a * a)) * 1e-6


@pytest.mark.parametrize("kf", [1.0, 0.92])
def test_the_core_has_the_weight_of_its_metal(kf):
    _out, case = _solve(kf, 0.0, 0.01)
    area = math.pi * (B * B - A * A) * 1e-6
    metal = 7600.0 * kf * area * L * 1e-3
    assert case["parts"]["rotor"]["mass_kg"] == pytest.approx(metal, rel=2e-3)
    assert case["parts"]["rotor"]["mass_drawn_kg"] == pytest.approx(metal, rel=2e-3)


@pytest.mark.parametrize("kf", [1.0, 0.92])
def test_a_shrunk_band_presses_the_metal_and_not_the_coating(kf):
    """At rest: only the band loads the core."""
    p = joint_pressure(*_rings(kf), 0.0, 0.05)
    _out, case = _solve(kf, 0.0, 0.05)
    assert case["interfaces"]["sleeve_rotor"]["pressure_mean_mpa"] == \
        pytest.approx(p * 1e-6, rel=0.01)
    assert case["parts"]["rotor"]["principal_min_mpa"] == \
        pytest.approx(_bore_hoop_mpa(p, 0.0, kf), rel=0.015)


def test_a_core_that_carries_a_heavy_ring_is_stressed_in_its_metal():
    """At speed: its own weight and the pull of the ring glued around it."""
    kf, rpm = 0.92, 20000.0
    p = joint_pressure(*_rings(kf), rpm)
    assert p < 0.0                                       # the ring pulls outwards
    exact = _bore_hoop_mpa(p, rpm, kf)
    solid = _bore_hoop_mpa(joint_pressure(*_rings(1.0), rpm), rpm, 1.0)
    assert exact > 1.01 * solid                          # what was missing
    out, case = _solve(kf, rpm)
    rotor = case["parts"]["rotor"]
    assert rotor["hoop_max_mpa"] == pytest.approx(exact, rel=0.01)
    assert rotor["safety_factor"] == pytest.approx(400.0 / exact, rel=0.01)
    assert out["materials"]["rotor"]["stacking_factor"] == kf


def test_only_a_laminated_core_has_one():
    k = lambda part, name: rs.part_mech(part, name).stacking_factor  # noqa: E731
    assert k("rotor", "20SW1200") == 0.95
    assert k("stator_core", "B15AHV950M") == 0.92
    assert k("rotor", "Somaloy_700HR_5P") == 1.0         # a pressed solid
    assert k("shaft", "20SW1200") == 1.0                 # a shaft is not a stack
    assert k("magnet", "F52SH_120C") == 1.0


def test_the_mass_table_and_the_solve_read_the_same_number():
    from motor_ai_sim.masses import part_material
    for name in ("20SW1200", "B15AHV950M", "Somaloy_700HR_5P"):
        _rho, kf, _n = part_material("rotor_core", {"rotor_core": name})
        assert rs.part_mech("rotor", name).stacking_factor == pytest.approx(kf)
