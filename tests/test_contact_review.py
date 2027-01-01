import json
import math
from motor_ai_sim.machining.process.contact_review import classify_contact, audit_manifest


def test_assumed_yellow_is_retained_and_explicitly_assumed():
    c, reason = classify_contact({"color": "yellow", "assumed": True, "category": "clamp"}, resolution_mm=.2)
    assert c == "assumed_fixture" and "assumed" in reason


def test_red_stock_part_is_not_silently_filtered():
    c, _ = classify_contact({"color": "red", "category": "part"}, resolution_mm=.2)
    assert c == "unresolved_material_contact"


def test_manifest_audits_all_eight_sidecars(tmp_path):
    process_dir = tmp_path / "processes"
    process_dir.mkdir()
    parts = []
    for i in range(8):
        path = process_dir / f"part-{i}.json"
        path.write_text(json.dumps({"resolution_mm": .2, "collisions": [
            {"color": "red", "category": "part", "component": "shank"},
            {"color": "yellow", "category": "clamp", "assumed_fixture": True}
        ]}), encoding="utf-8")
        parts.append({"slug": f"part-{i}", "process_path": f"processes/part-{i}.json"})
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"parts": parts}), encoding="utf-8")
    out = audit_manifest(manifest, root=tmp_path)
    assert len(out["parts"]) == 8
    assert out["original_count"] == out["retained_count"]
    assert out["original_count"] == 16
    assert out["reclassified_count"] == 8


def test_boundary_coordinate_does_not_exonerate_component_witness():
    c, _ = classify_contact({"color": "red", "category": "part", "component": "shank",
                             "point_mm": [0, 0, 0]}, resolution_mm=.2,
                            bounds={"x": [0, 10], "y": [0, 10], "z": [0, 10]})
    assert c == "shank_clearance_unresolved"


def test_confirmed_contact_requires_independent_penetration_larger_than_cell():
    contact = {"category": "part", "component": "shank", "physical_contact_confirmed": True}
    assert classify_contact({**contact, "verified_penetration_mm": .1}, resolution_mm=.2)[0] == "shank_clearance_unresolved"
    assert classify_contact({**contact, "verified_penetration_mm": .3}, resolution_mm=.2)[0] == "confirmed_physical"
    assert classify_contact({**contact, "verified_penetration_mm": math.inf}, resolution_mm=.2)[0] == "shank_clearance_unresolved"
    assert classify_contact({**contact, "verified_penetration_mm": True}, resolution_mm=.2)[0] == "shank_clearance_unresolved"


def test_target_voxel_is_not_a_deep_gouge_without_eroded_target_cells():
    contact = {"category": "part", "component": "cutter", "sampled_target_cells": 10}
    assert classify_contact(contact, resolution_mm=.2, deep_target_cells=0)[0] == "target_surface_grid"
    assert classify_contact(contact, resolution_mm=.2, deep_target_cells=None)[0] == "target_removal_unresolved"
