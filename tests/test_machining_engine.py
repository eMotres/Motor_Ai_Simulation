"""Portable checks for design intent, verdict wording and lazy imports."""
import pytest
import numpy as np
from motor_ai_sim.machining.engine import _plain_verdict
from motor_ai_sim.machining.planner.stock_routes import design_number, exact_drill, feature_cylinder, thread_bore
from motor_ai_sim.machining.planner.assemble import knowledge_gap, qualify_gear_tooth_issues
from motor_ai_sim.machining.planner.mesh_export import region_triangles
from motor_ai_sim.machining.checker.kernel import candidate_directions, minimum_cover, surface_samples


def test_design_depth_arithmetic_is_bounded():
    assert design_number("8/2+3") == 7
    with pytest.raises(ValueError):
        design_number("diameter/2")
    with pytest.raises(ValueError):
        design_number("__import__('os').system('x')")
    for invalid in (True, -1, 0, float('nan'), float('inf')):
        with pytest.raises(ValueError):
            design_number(invalid)


def test_turned_faces_do_not_require_small_end_mill():
    part = {"issues": [], "stock_variants": [{"selected": True,
             "stock": {"turned_faces": [1, 2, 3]}}],
            "regions": [{"small_cutter": True, "faces": [2], "cutter": "D1"}],
            "process_tools": [{"name": "D1", "diameter": 1}]}
    _plain_verdict(part)
    assert part["verdict"] == "Can be made"
    part["regions"].append({"small_cutter": True, "faces": [5], "cutter": "D1"})
    _plain_verdict(part)
    assert part["verdict"] == "Needs a small cutter: D1"
    part["regions"].append({"small_cutter": True, "faces": [6], "cutter": "D2"})
    part["process_tools"].append({"name": "D2", "diameter": 2})
    _plain_verdict(part)
    assert part["verdict"] == "Needs a small cutter: D1"


def test_synthetic_triangle_witnesses_and_minimum_cover():
    triangles = np.array([[[0., 0., 0.], [1., 0., 0.], [0., 1., 0.]]])
    points, normals, faces, areas = surface_samples(triangles, np.array([4]), spacing=2.)
    assert len(points) == 1
    assert faces.tolist() == [4]
    assert np.allclose(normals[0], [0, 0, 1])
    assert np.isclose(areas.sum(), .5)
    covers = [np.array([True, False, False]), np.array([False, True, True]),
              np.array([True, True, True])]
    assert minimum_cover(covers) == [2]


def test_unmatched_thread_evidence_is_amber():
    part = {"issues": [{"kind": "periodic_bore", "severity": "drawing_required"}],
            "regions": [], "stock_variants": [], "process_tools": []}
    _plain_verdict(part)
    assert part["verdict"] == "Look here: 1 place"


def test_thread_face_matches_analytic_bore_and_depth():
    faces = [{"face": 4, "type": "Cylinder", "internal": True,
              "axis": [0, 0, 1], "axis_origin_mm": [5, 6, 0],
              "axial_range_mm": [3, 11]}]
    match = feature_cylinder({"face": [5, 6, 11]}, faces)
    assert match["face"] == 4
    assert match["axial_range_mm"][1] - match["axial_range_mm"][0] == 8
    assert feature_cylinder({"face": [8, 6, 11]}, faces) is None
    assert feature_cylinder({"type": "hole"}, faces) is None


def test_split_step_cylinder_is_one_hole_only_when_coaxial():
    face = {"face": 31, "type": "Cylinder", "internal": True,
            "axis": [0, 0, 1], "axis_origin_mm": [3, 4, 0],
            "axial_range_mm": [0, 2], "radius_mm": 2}
    hole = {"type": "hole", "position": [3, 4, 2],
            "direction": [0, 0, -1], "diameter_mm": 4}
    split = dict(face, face=32)
    match = feature_cylinder(hole, [face, split])
    assert match["group_faces"] == [31, 32]
    assert feature_cylinder(hole, [face, dict(split, axis_origin_mm=[3.05, 4, 0])]) is None
    assert feature_cylinder(hole, [face, dict(split, axis_origin_mm=[3, 4, .05])]) is None


def test_nearby_drill_diameter_is_not_claimed_as_exact():
    tools = [{"name": "DRILL4.04", "kind": "drill", "diameter": 4.04},
             {"name": "D4", "kind": "endmill", "diameter": 4}]
    assert exact_drill(tools, 4.0) is None
    tools.append({"name": "DRILL4", "kind": "drill", "diameter": 4.0})
    assert exact_drill(tools, 4.0)["name"] == "DRILL4"


def test_part_surface_and_coloured_region_are_disjoint():
    triangles = np.array([[[0., 0., 0.], [.5, 0., 0.], [0., .5, 0.]],
                          [[2., 0., 0.], [2.5, 0., 0.], [2., .5, 0.]]])
    witnesses = {"setup": np.array([0, -1]), "cutter": np.array([0, -1])}
    check = {"strategy": [{"setup": "S1", "cutter": "D2"}],
             "process_tools": [{"name": "D2"}], "input": {"cutters": []}}
    groups = region_triangles(triangles, witnesses, check)
    assert len(groups["region_1"]) == len(groups["part"]) == 1
    assert np.allclose(groups["region_1"][0], triangles[0])
    assert np.allclose(groups["part"][0], triangles[1])


def test_knowledge_gap_keeps_hard_geometry_and_non_tooth_remainder_visible():
    floor = {"kind": "swept_residual", "severity": "check",
             "reason": "Below the declared 1 mm3 component reporting floor; sampled residual is not proof of impossibility."}
    shoulder = {"kind": "swept_residual", "severity": "check",
                "reason": "External coaxial shoulder candidate is outside the checked end-mill sweep; insert access unverified."}
    assert knowledge_gap(floor) and knowledge_gap(shoulder)
    assert knowledge_gap({"kind": "design_hole_unmatched", "severity": "check"})
    assert knowledge_gap({"kind": "thread_process_unresolved", "severity": "check"})
    assert not knowledge_gap(dict(floor, severity="refuse"))
    assert not knowledge_gap({"kind": "swept_residual", "severity": "refuse",
                              "diagnosis": "occluded ledge / undercut"})
    assert not knowledge_gap({"kind": "sharp_concave_edge", "severity": "refuse",
                              "feature_kind": "pin_groove"})
    assert not knowledge_gap({"kind": "swept_residual", "severity": "check",
                              "reason": "A sampled remainder extends beyond the periodic tooth band; separate non-tooth process review required."})


def test_thread_uses_exact_linked_hole_geometry():
    faces = [{"face": 4, "type": "Cylinder", "internal": True,
              "axis": [0, 0, 1], "axis_origin_mm": [5, 6, 0],
              "axial_range_mm": [0, 2], "radius_mm": .8}]
    hole = {"id": 2076, "type": "hole", "position": [5, 6, 1],
            "direction": [0, 0, 1], "diameter_mm": 1.6}
    thread = {"type": "thread", "hole_id": 2076, "face": [5.8, 6, 1],
              "depth_mm": 1.5, "designation": "M2"}
    assert feature_cylinder(thread, faces) is None
    assert thread_bore(thread, [hole, thread], faces)["face"] == 4
    assert thread_bore(dict(thread, hole_id=2077), [hole, thread], faces) is None


def test_counterbore_hole_requires_physical_shoulder_and_downstream_bore():
    hole = {"type": "hole", "position": [4, 5, 2.8], "direction": [0, 0, -1],
            "diameter_mm": 2.5,
            "hole": {"type": "counterbore", "cb_depth": "2", "cb_diameter": "5"}}
    inner = {"face": 81, "type": "Cylinder", "internal": True,
             "axis": [0, 0, 1], "axis_origin_mm": [4, 5, 0],
             "axial_range_mm": [-4.3, .8], "radius_mm": 1.25}
    outer = {"face": 106, "type": "Cylinder", "internal": True,
             "axis": [0, 0, 1], "axis_origin_mm": [4, 5, 0],
             "axial_range_mm": [.8, 2.8], "radius_mm": 2.5}
    assert feature_cylinder(hole, [inner, outer])["face"] == 81
    assert feature_cylinder(hole, [inner, dict(outer, face=112)])["face"] == 81
    assert feature_cylinder(hole, [inner]) is None
    assert feature_cylinder(dict(hole, hole={}), [inner, outer]) is None
    assert feature_cylinder(dict(hole, hole={"type": "counterbore", "cb_depth": 3,
                                             "cb_diameter": 5}), [inner, outer]) is None
    upstream = dict(inner, axial_range_mm=[2.8, 5.8])
    assert feature_cylinder(hole, [upstream, outer]) is None
    assert feature_cylinder(hole, [inner, dict(inner, face=82), outer]) is None
    assert feature_cylinder(hole, [dict(inner, axial_range_mm=[.8, 2.8])]) is None


def test_raw_direction_budget_is_after_pruning():
    angles = np.arange(17) * 2 * np.pi / 17
    allowed = [[float(np.cos(a)), float(np.sin(a)), 0.] for a in angles]
    assert len(candidate_directions([], allowed)) == 17
    with pytest.raises(ValueError, match="128 raw"):
        candidate_directions([], [[float(np.cos(a)), float(np.sin(a)), 0.]
                                  for a in np.arange(129) * 2 * np.pi / 129])


def test_only_source_linked_periodic_tooth_edges_get_process_review():
    feature = {"type": "gear_tooth_pattern", "count": 12, "tool_count": 12,
               "origin": [0, 0, 0], "axis": [0, 0, 1],
               "pattern_name": "Tooth gaps", "combine_name": "Teeth",
               "pattern_feature_id": 20, "combine_feature_id": 21}
    model = {"bbox_mm": [[-10, -10, -3], [10, 10, 3]],
             "design_features": [feature]}
    edges = [{"id": i + 1, "kind": "sharp_concave_edge", "severity": "refuse",
              "point_mm": [8 * np.cos(2 * np.pi * i / 12 + .1),
                           8 * np.sin(2 * np.pi * i / 12 + .1), 0],
              "axis": [0, 0, 1], "length_mm": 6} for i in range(12)]
    other = {"id": 13, "kind": "swept_residual", "severity": "refuse",
             "point_mm": [0, 0, 0]}
    qualify_gear_tooth_issues(edges + [other], model)
    assert all(e["severity"] == "process_review" and
               e["original_severity"] == "refuse" for e in edges)
    assert other["severity"] == "refuse"
    unlinked = [dict(e, severity="refuse") for e in edges]
    qualify_gear_tooth_issues(unlinked, dict(model, design_features=[]))
    assert all(e["severity"] == "refuse" for e in unlinked)
    partial = [dict(e, severity="refuse") for e in edges[:8]]
    qualify_gear_tooth_issues(partial, model)
    assert all(e["severity"] == "refuse" for e in partial)
