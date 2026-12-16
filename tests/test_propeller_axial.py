"""propeller_axial: one call for thrust / torque in axial inflow (Flight, 2026-12-01)."""
import math

import pytest

from motor_ai_sim import propeller as pp
from motor_ai_sim import propeller_axial as pa
from motor_ai_sim import propeller_bemt as pb
from motor_ai_sim import propeller_design as pd
from motor_ai_sim import propeller_mission as pm

CAT = "tmotor_g40x13_1"


def _own():
    d = pm.mission_design()
    return pm.helix_vector(pd.seed_vector(d, 12, 2), 12.0, 0.35, 1.0, 2)


def test_static_catalogue_matches_propeller_exactly():
    prop = pp.get_propeller(CAT)
    lo, hi = prop.rpm_range
    rpm = 0.5 * (lo + hi)
    r = pa.axial_point(CAT, rpm, 0.0)
    assert r["model"] == pa.MODEL_STATIC and r["valid"] is True
    assert r["thrust_N"] == pytest.approx(pp.thrust_N(prop, rpm), rel=1e-12)
    assert r["torque_Nm"] == pytest.approx(pp.torque_Nm(prop, rpm), rel=1e-12)
    assert r["J"] == 0.0 and r["efficiency"] is None


def test_static_catalogue_in_axial_flow_is_flagged_invalid():
    prop = pp.get_propeller(CAT)
    rpm = sum(prop.rpm_range) / 2
    r = pa.axial_point(CAT, rpm, 10.0)
    assert r["valid"] is False and "static_coefficients_in_axial_flow" in r["flags"]
    assert pa.validity(CAT)["model"] == pa.MODEL_STATIC


def test_own_blade_uses_bemt_and_thrust_falls_with_axial_speed():
    vec = _own()
    v = pa.validity(vec)
    assert v["model"] == pa.MODEL_BEMT and v["axial_flow"] is True
    r0 = pa.axial_point(vec, 6000.0, 0.0)
    prop = pa.resolve(vec)
    ref = pb.solve(prop.blade, int(prop.blades), 6000.0, pp.RHO_ISA, 0.0, polar=pb.polar_for(prop), temp_c=15.0)
    assert r0["thrust_N"] == ref.thrust_N and r0["torque_Nm"] == ref.torque_Nm
    r1 = pa.axial_point(vec, 6000.0, 8.0)
    assert r1["model"] == pa.MODEL_BEMT
    assert 0 < r1["thrust_N"] < r0["thrust_N"]
    assert r1["J"] == pytest.approx(8.0 / (100.0 * prop.diameter_m))
    assert r1["efficiency"] is not None and 0 < r1["efficiency"] < 1


def test_tip_mach_limit_makes_point_invalid():
    vec = _own()
    D = pa.resolve(vec).diameter_m
    rpm = 0.8 * pb.sound_speed(15.0) / (math.pi * D) * 60.0
    r = pa.axial_point(vec, rpm, 0.0)
    assert r["valid"] is False and "tip_mach_above_limit" in r["flags"]


@pytest.mark.parametrize("args", [("nope_prop", 5000.0, 0.0), (CAT, 0.0, 0.0), (CAT, 3000.0, -1.0)])
def test_bad_inputs_raise(args):
    with pytest.raises(pa.AxialError):
        pa.axial_point(*args)
