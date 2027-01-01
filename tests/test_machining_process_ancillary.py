import numpy as np

from motor_ai_sim.machining.process.ancillary import (
    fixtures,
    hole_paths,
    stock_geometry,
    turning_path,
)


def test_round_stock_mask_centres_segment_on_target_not_axis_origin():
    part = {
        "geometry": {"bbox_mm": [[-2, -2, 0], [2, 2, 10]]},
        "selected_machine_route": "turn-mill",
        "machine_routes": [{"id": "turn-mill", "stock_variant": "round"}],
        "stock_variants": [{"id": "round", "stock": {
            "form": "round bar", "axis": [0, 0, 1], "origin_mm": [0, 0, 100],
            "diameter_mm": 10, "length_mm": 20,
        }}],
    }
    box, stock, mask = stock_geometry(part, {}, {})
    assert stock["center_mm"] == [0., 0., 5.]
    assert np.allclose(box, [[-5, -5, -5], [5, 5, 15]])
    field = mask((20, 20, 20), 1., origin=[-10, -10, -5])
    assert field.shape == (20, 20, 20)
    assert field[9, 10, 10]
    assert not field[19, 0, 10]


def test_fixture_records_are_explicit_assumptions_per_route_setup():
    part = {"stock_variants": [{"id": "billet", "stock": {"form": "rectangular billet"}}]}
    route = {"id": "mill", "stock_variant": "billet", "operations": [
        {"setup": "S1", "side_up": [0, 0, 1], "clamping": "vice"},
        {"setup": "S2", "side_up": [0, 0, -1]},
    ]}
    records = fixtures(part, route, [{"id": "S1"}, {"id": "S2"}],
                       np.asarray([[0, 0, 0], [10, 8, 4]], float))
    assert [row["setup_id"] for row in records] == ["S1", "S2"]
    assert all(row["assumed"] and row["label"] == "check clamp" for row in records)
    assert all(len(row["solid"]["fixtures"]) == 2 for row in records)
    assert all(f["kind"] == "box" for row in records for f in row["solid"]["fixtures"])
    planned = fixtures(part, {"id": "mill", "stock_variant": "billet", "operations": [
        {"setup": "S1", "side_up": [0, 0, 1], "clamping": "plate with screws"},
    ]}, [{"id": "S1"}], np.asarray([[0, 0, 0], [10, 8, 4]], float))
    assert planned[0]["type"] == "plate_screws"


def test_assumed_chuck_is_behind_round_stock_end():
    part = {"stock_variants": [{"id": "round", "stock": {
        "form": "round bar", "axis": [0, 0, 1], "diameter_mm": 10, "length_mm": 20,
    }}]}
    records = fixtures(part, {"id": "lathe", "stock_variant": "round",
                              "operations": [{"setup": "T1", "side_up": [0, 0, 1]}]},
                       [{"id": "T1"}], np.asarray([[-5, -5, -5], [5, 5, 15]], float))
    chuck_box = np.asarray(records[0]["solid"]["fixtures"][0]["bbox_mm"])
    assert records[0]["type"] == "chuck"
    assert chuck_box[1, 2] <= -3.9


def test_hole_path_requires_source_face_and_tool_setup_link():
    part = {
        "regions": [{"id": "R7", "faces": [41]}],
        "thread_tools": [{
            "source_feature_id": 3229, "thread": "M2.5", "faces": [41],
            "axis": [0, 0, 1], "origin_mm": [2, 3, 0],
            "process_axial_range_mm": [-1, 4],
            "tools": {"drill": {"setup": "S1", "record": {
                "catalogue_id": "DRILL-25", "name": "drill 2.5"}}},
        }],
    }
    source = {"type": "drilling", "setup": "S1", "side_up": [0, 0, 1],
              "catalogue_id": "DRILL-25", "regions": ["R7"]}
    op = {"setup_id": "S1", "axis_world": [0, 0, 1],
          "tool": {"catalogue_id": "DRILL-25"}}
    path = hole_paths(part, source, op)
    assert path[0]["kind"] == "rapid"
    assert path[1]["kind"] == "cut"
    assert path[0]["source_feature_id"] == 3229
    assert all(point["tool_missing"] is False for point in path)
    assert hole_paths(part, {**source, "regions": ["R8"]}, op) == []


def test_missing_drill_owner_allows_only_source_linked_geometry_path():
    part = {
        "regions": [{"id": "R1", "faces": [36, 38]}],
        "thread_tools": [
            {"source_feature_id": 7001, "thread": "M4x0.7", "diameter_mm": 3.3,
             "faces": [36], "axis": [0, 0, 1], "origin_mm": [1, 2, 0],
             "process_axial_range_mm": [0, 8], "tools": {"tap": {"setup": "S1"}}},
            {"source_feature_id": 7002, "thread": "M4x0.7", "diameter_mm": 3.3,
             "faces": [38], "axis": [1, 0, 0], "origin_mm": [1, 2, 0],
             "process_axial_range_mm": [0, 8], "tools": {"tap": {"setup": "S1"}}},
        ],
    }
    source = {"type": "drilling", "setup": "S1", "side_up": [0, 0, 1],
              "regions": ["R1"]}
    path = hole_paths(part, source, {"setup_id": "S1", "axis_world": [0, 0, 1]})
    assert path
    assert {row["source_feature_id"] for row in path} == {7001}
    assert all(row["tool_missing"] and row["source_geometry"] for row in path)
    assert all("no selected drill catalogue geometry" in row["missing_reason"] for row in path)


def test_turning_path_uses_exact_triangles_and_reports_missing_tool():
    triangles = np.asarray([
        [[1, 0, 0], [1, 0, 2], [0, 1, 2]],
        [[1, 0, 0], [0, 1, 2], [0, 1, 0]],
        [[2, 0, 0], [2, 0, 2], [0, 2, 2]],
        [[2, 0, 0], [0, 2, 2], [0, 2, 0]],
    ], dtype=float)
    part = {"process_tools": [{"catalogue_id": "INSERT-1", "name": "insert",
                               "kind": "turning_insert"}]}
    result = {"turning": {"axis": [0, 0, 1], "axis_origin_mm": [0, 0, 0]},
              "triangles": triangles, "resolution": {"reach_grid_mm": .25}}
    source = {"type": "turning_finish", "catalogue_id": "INSERT-1", "allowance_mm": .2}
    out = turning_path(part, result, source, {})
    assert out["path"]
    assert out["tool_missing"] is False
    assert out["profile_source"] == "exact supplied target triangles"
    assert max(row["target_radius_mm"] for row in out["path"]) > 1.9
    missing = turning_path({}, {"turning": result["turning"]}, source, {})
    assert missing["path"] == []
    assert missing["tool_missing"] is True
    assert "triangles" in missing["missing_reason"]
    no_insert = turning_path({}, {**result, "turning": result["turning"]},
                             {"type": "turning_finish"}, {})
    assert no_insert["path"]
    assert no_insert["tool_missing"] is True
    assert no_insert["clearance_claim"] == "unverified_missing_tool_geometry"
    internal = turning_path(part, result, {"type": "turning_finish", "internal": True,
                                           "catalogue_id": "INSERT-1"}, {})
    assert internal["path"] == []
    assert "bore radius profile" in internal["missing_reason"]
    no_origin = turning_path(part, {"triangles": triangles, "turning": {"axis": [0, 0, 1]}},
                             source, {})
    assert no_origin["path"] == []
    assert "axis origin" in no_origin["missing_reason"]


def test_turning_profile_conservatively_catches_ridge_between_slice_centres():
    # A narrow radial ridge at z=.2 lies between the old .1/.3 slice centres.
    # Every axial bin intersecting that ridge must retain its full maximum.
    triangles = np.asarray([
        [[1, 0, 0], [5, 0, .2], [1, 0, .4]],
        [[1, 0, 0], [1, 0, .4], [1, 0, .2]],
    ], dtype=float)
    out = turning_path({}, {"turning": {"axis": [0, 0, 1], "axis_origin_mm": [0, 0, 0]},
                            "triangles": triangles,
                            "resolution": {"reach_grid_mm": .2}},
                       {"type": "turning_finish"}, {})
    assert out["path"]
    assert max(row["target_radius_mm"] for row in out["path"]) >= 5.
    assert out["profile_axial_interval_mm"] == [0., .4]
