"""Analytical milling path geometry and time tests."""
import math
import pytest
from motor_ai_sim.machining.process import strategy_path as geometry
from motor_ai_sim.machining.planner import path_time as timing


def circle(radius=10., sweep=2*math.pi, contact=None):
    data = {"kind": "arc", "motion": "cut", "level": 0,
            "start_mm": [radius, 0., 0.],
            "end_mm": [radius*math.cos(sweep), radius*math.sin(sweep), 0.],
            "center_xy_mm": [0., 0.], "sweep_rad": sweep}
    if contact is not None:
        data["contact_radius_mm"] = contact
    return data


def line(a, b, motion, level=0):
    return {"kind": "line", "motion": motion, "level": level,
            "start_mm": a, "end_mm": b}


def test_circle_time_equals_exact_circumference_over_feed():
    path = [circle()]
    result = timing.time_path(path, 500., 100., 2000.)
    assert result["cutting_length_mm"] == pytest.approx(20*math.pi)
    assert result["total_minutes"] == pytest.approx(20*math.pi/500.)
    assert result["rapid_minutes"] == result["plunge_minutes"] == 0
    assert timing.path_at_minutes(path, result["records"], result["total_minutes"]*.25) == pytest.approx([0., 10., 0.])


def test_signed_multiturn_helix_length_and_sampling():
    helix = {**circle(4., -4*math.pi), "kind": "helix",
             "end_mm": [4., 0., -3.]}
    assert geometry.primitive_length_mm(helix) == pytest.approx(math.hypot(16*math.pi, 3.))
    points = geometry.sample_primitive(helix, .5)
    assert points[0] == [4., 0., 0.]
    assert points[-1] == [4., 0., -3.]
    assert all(math.dist(a, b) <= .25+1e-10 for a, b in zip(points, points[1:]))
    assert timing.path_at_minutes([helix], timing.time_path([helix], 400., 100., 2000.)["records"],
                                  timing.time_path([helix], 400., 100., 2000.)["total_minutes"]*.5) == pytest.approx([4., 0., -1.5])


def test_inner_and_outer_wall_centre_feed_without_clamp():
    inner = timing.time_path([circle(4., contact=5.)], 500., 100., 2000.)
    outer = timing.time_path([circle(6., contact=5.)], 500., 100., 2000.)
    assert inner["records"][0]["feed_mm_min"] == pytest.approx(400.)
    assert outer["records"][0]["feed_mm_min"] == pytest.approx(600.)
    assert inner["total_minutes"] == outer["total_minutes"] == pytest.approx(10*math.pi/500.)
    helix = {**circle(4., -2*math.pi, contact=5.), "kind": "helix", "end_mm": [4., 0., -3.]}
    helical = timing.time_path([helix], 500., 100., 2000.)
    expected_contact_length = math.hypot(10*math.pi, 3.)
    assert helical["records"][0]["feed_mm_min"] == pytest.approx(
        500.*math.hypot(8*math.pi, 3.)/expected_contact_length)
    assert helical["total_minutes"] == pytest.approx(expected_contact_length/500.)


def test_curved_contour_polyline_feed_factor_changes_surface_time():
    segment = {**line([0., 0., 0.], [10., 0., 0.], "cut"), "feed_factor": .8}
    result = timing.time_path([segment], 500., 100., 2000.)
    assert result["records"][0]["feed_mm_min"] == pytest.approx(400.)
    assert result["total_minutes"] == pytest.approx(10./400.)
    for bad in (0., -1., float("nan"), float("inf")):
        with pytest.raises(ValueError):
            geometry.validate_primitive({**segment, "feed_factor": bad})
    with pytest.raises(ValueError):
        geometry.validate_primitive({**segment, "motion": "rapid"})


def test_explicit_retract_rapid_and_plunge_have_separate_rates():
    path = [line([0.,0.,0.], [10.,0.,0.], "cut"),
            line([10.,0.,0.], [10.,0.,5.], "rapid"),
            line([10.,0.,5.], [20.,0.,5.], "rapid"),
            line([20.,0.,5.], [20.,0.,0.], "plunge")]
    result = timing.time_path(path, 500., 100., 2000.)
    assert result["cutting_minutes"] == pytest.approx(10/500.)
    assert result["rapid_minutes"] == pytest.approx(15/2000.)
    assert result["plunge_minutes"] == pytest.approx(5/100.)
    assert result["path_length_mm"] == pytest.approx(30.)
    assert [row["start_min"] for row in result["records"]] == sorted(row["start_min"] for row in result["records"])


def test_invalid_geometry_and_sampling_cap_fail_closed():
    with pytest.raises(ValueError):
        geometry.primitive_length_mm({**circle(), "sweep_rad": math.pi})
    with pytest.raises(ValueError):
        geometry.primitive_length_mm({**circle(), "contact_radius_mm": float("nan")})
    with pytest.raises(ValueError):
        geometry.primitive_length_mm({**circle(), "start_mm": ["10", 0., 0.]})
    with pytest.raises(ValueError):
        timing.time_path([circle()], 0., 100., 2000.)
    with pytest.raises(ValueError):
        timing.time_path([circle(), line([100.,0.,0.], [101.,0.,0.], "cut")], 500., 100., 2000.)
    with pytest.raises(ValueError):
        geometry.sample_primitive(circle(100.), .1, max_points=100)
    with pytest.raises(ValueError):
        geometry.evaluate_path([circle(100.)], .1, max_points=100)
    with pytest.raises(ValueError):
        geometry.compact_path([circle(), line([100.,0.,0.], [101.,0.,0.], "cut")])


def test_compact_schema_and_motion_samples_are_deterministic():
    path = [line([0.,0.,0.], [1.,0.,0.], "cut"), line([1.,0.,0.], [1.,0.,2.], "rapid")]
    assert geometry.compact_path(path)["schema_version"] == 1
    evaluated = geometry.evaluate_path(path, 1.)
    assert [row["motion"] for row in evaluated] == ["cut", "rapid"]
    assert evaluated[0]["points_mm"][-1] == evaluated[1]["points_mm"][0]
