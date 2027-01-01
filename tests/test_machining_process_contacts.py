import numpy as np

from motor_ai_sim.machining.process.contacts import assembly_contacts


def _tool_catalogue():
    return {"tools": [{"id": "mill-2", "diameter_mm": 2., "flute_length_mm": 1.,
                       "shank_mm": 3., "neck_diameter_mm": None, "reach_mm": None}]}


def _operation(tick=10):
    return {"id": "op1", "catalogue_id": "mill-2", "setup_id": "S1",
            "needed_stickout_mm": 3.,
            "path": [{"x": 1., "y": 1., "z": 1., "tick": tick, "kind": "cut"}]}


def test_shank_contact_uses_time_dependent_remaining_stock():
    initial = np.ones((8, 4, 4), dtype=bool)
    removed = np.full(initial.shape, 30, dtype=np.uint16)
    result = assembly_contacts([_operation(10)], [{"setup": "S1"}], _tool_catalogue(),
                               [{"id": "S1", "frame": np.eye(3)}], initial, removed,
                               np.zeros(3), 1.)
    assert any(row["category"] == "stock" and row["component"] == "shank"
               for row in result["collisions"])
    assert result["coverage"][0]["complete"]

    result = assembly_contacts([_operation(10)], [{"setup": "S1"}], _tool_catalogue(),
                               [{"id": "S1", "frame": np.eye(3)}], initial, removed,
                               np.zeros(3), 1., target=initial)
    assert any(row["category"] == "part" and row["against"] == "part" and
               row["component"] == "shank" for row in result["collisions"])

    removed[:] = 5
    result = assembly_contacts([_operation(10)], [{"setup": "S1"}], _tool_catalogue(),
                               [{"id": "S1", "frame": np.eye(3)}], initial, removed,
                               np.zeros(3), 1.)
    assert not any(row["category"] == "stock" for row in result["collisions"])


def test_assumed_fixture_contact_is_yellow_and_missing_holder_is_reported():
    fixture = {"setup_id": "S1", "type": "vice", "assumed": True,
               "solid": {"fixtures": [{"kind": "box", "bbox_mm": [[0., 0., 0.], [2., 2., 2.]]}]}}
    initial = np.zeros((8, 4, 4), dtype=bool)
    removed = np.full(initial.shape, 65535, dtype=np.uint16)
    result = assembly_contacts([_operation()], [{"setup": "S1"}], _tool_catalogue(),
                               [{"id": "S1", "frame": np.eye(3)}], initial, removed,
                               np.zeros(3), 1., clamps=[fixture])
    assert any(row["category"] == "clamp" and row["component"] == "cutter" and
               row["color"] == "yellow" and row["assumed_fixture"] for row in result["collisions"])
    assert "holder axial extent" in result["coverage"][0]["unknown_components"]


def test_selected_assembly_collet_and_nut_envelopes_are_used():
    op = _operation()
    op["tool"] = {
        "dimensions_mm": {"cutting_diameter": 2., "cutting_length": 1.,
                          "shank_diameter": 3., "free_length": 3.,
                          "neck_diameter": None, "reach": 1.},
        "assembly": {
            "collet": {"dimensions_mm": {"outer_diameter": 8., "length": 4.},
                       "source": "explicit collet record"},
            "nut": {"dimensions_mm": {"outer_diameter": 12., "length": 3.},
                    "assumed": True},
            "holder": {"dimensions_mm": {"outer_diameter": 80., "start_from_nut_mm": 19.},
                       "axial_extent_mm": None},
            "spindle_nose": {"dimensions_mm": {"outer_diameter": 80.,
                                                  "start_from_tool_tip_mm": 25.},
                             "axial_extent_mm": None},
        },
    }
    initial = np.ones((12, 4, 4), dtype=bool)
    removed = np.full(initial.shape, 65535, dtype=np.uint16)
    result = assembly_contacts([op], [{"setup": "S1"}], _tool_catalogue(),
                               [{"id": "S1", "frame": np.eye(3)}], initial, removed,
                               np.zeros(3), 1.)
    components = {row["component"] for row in result["collisions"]}
    assert {"collet", "nut"}.issubset(components)
    assert all(row.get("provenance") for row in result["collisions"]
               if row["component"] in {"collet", "nut"})
    assert {"holder axial extent", "spindle nose axial extent"}.issubset(
        result["coverage"][0]["unknown_components"])


def test_shank_starts_after_a_declared_narrow_neck():
    op = _operation()
    op["tool"] = {"dimensions_mm": {"cutting_diameter": 2., "cutting_length": 1.,
                                    "neck_diameter": 1., "reach": 2.,
                                    "shank_diameter": 4., "free_length": 3.}}
    initial = np.zeros((8, 4, 4), dtype=bool)
    initial[2, 1, 3] = True  # outside the neck radius, inside a mistaken shank radius
    removed = np.full(initial.shape, 65535, dtype=np.uint16)
    result = assembly_contacts([op], [{"setup": "S1"}], _tool_catalogue(),
                               [{"id": "S1", "frame": np.eye(3)}], initial, removed,
                               np.zeros(3), 1.)
    assert not any(row["category"] == "stock" and row["component"] in {"shank", "cutter_neck"}
                   for row in result["collisions"])


def test_distinct_holder_steps_keep_their_own_offsets_and_identity():
    catalogue = _tool_catalogue()
    catalogue["tools"][0]["holder_steps"] = [[2., 0.], [4., 2.], [6., 4.]]
    initial = np.zeros((12, 4, 4), dtype=bool)
    initial[4:5, :, :] = True
    removed = np.full(initial.shape, 65535, dtype=np.uint16)
    result = assembly_contacts([_operation()], [{"setup": "S1"}], catalogue,
                               [{"id": "S1", "frame": np.eye(3)}], initial, removed,
                               np.zeros(3), 1.)
    holder_segments = {row.get("component_segment") for row in result["collisions"]
                       if row["component"] == "holder" and row["category"] == "stock"}
    assert holder_segments == {0}


def test_selected_process_holder_steps_are_used_when_catalogue_lacks_them():
    initial = np.zeros((12, 4, 4), dtype=bool)
    initial[4:5, :, :] = True
    removed = np.full(initial.shape, 65535, dtype=np.uint16)
    grid = {"frame": np.eye(3), "origin": np.zeros(2), "pitch": 1., "top": 10., "bottom": 0.}
    motion = {"grid": grid, "tip": np.zeros((1, 1)), "tool": {
                  "catalogue_id": "mill-2", "holder_steps": [[2., 0.], [4., 2.], [6., 4.]]},
              "order": np.zeros((1, 1), dtype=np.int32), "order_span": 1,
              "step_down": None, "start_tick": 1, "tick_span": 100}
    result = assembly_contacts([_operation()], [{"setup": "S1"}], _tool_catalogue(),
                               [{"id": "S1", "frame": np.eye(3)}], initial, removed,
                               np.zeros(3), 1., full_motion=[motion])
    holder_segments = {row.get("component_segment") for row in result["collisions"]
                       if row["component"] == "holder" and row["category"] == "stock"}
    assert holder_segments == {0}
