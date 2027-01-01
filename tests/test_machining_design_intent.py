"""Portable SolidCraft component and hole/thread intent parsing."""
from motor_ai_sim.machining.extract import design_components, design_features, match_components
from motor_ai_sim.machining.parts import propose
from motor_ai_sim.machining.planner.stock_routes import design_number, feature_cylinder
import math


def test_body_material_count_and_component_owned_features():
    document = {
        "components": [{"id": 7, "name": "machined group"}, {"id": 8, "name": "electrical group"}],
        "body_components": {"Rotor body": 7, "Board body": 8},
        "materials": {"Rotor body": "Aluminum 6061", "Board body": "Copper"},
        "occurrences": [{"component": 7}, {"component": 7}, {"component": 8}],
        "params": [{"name": "stack", "expr": "20 mm"}, {"name": "half_stack", "expr": "stack / 2"}],
        "features": [{"type": "hole", "component": 7, "name": "Side hole", "depth": "half_stack + 2 mm",
                      "diameter": "4 mm", "direction": [1, 0, 0]},
                     {"type": "thread", "component": 7, "name": "Thread", "target_bodies": ["Rotor body"],
                      "designation": "M4x0.7"},
                     {"type": "hole", "component": 8, "depth": "3 mm"},
                     {"type": "hole", "component": 7, "suppressed": True, "depth": "99 mm"}],
    }
    components = design_components(document)
    assert components[0]["count"] == 2
    assert propose(components)["machined group"]["machined"] is True
    assert propose(components)["electrical group"]["machined"] is False
    features = design_features(document, "Rotor body")
    assert len(features) == 2
    assert features[0]["depth_mm"] == 12
    assert features[0]["diameter_mm"] == 4
    assert features[1]["size"] == "M4x0.7"


def test_feature_bodies_merge_with_partial_body_map_and_canonicalize():
    document = {
        "components": [{"id": 1, "name": "Front shaft 7"},
                       {"id": 2, "name": "Rotor hub"},
                       {"id": 3, "name": "Bearing 6705", "metadata": {"bom_type": "purchased"}}],
        "body_components": {"Bearing 6705": 3},
        "features": [{"type": "revolve", "component": 1, "body_names": ["ShaftBody"]},
                     {"type": "revolve", "component": 2, "body_names": ["RotorHub"]}],
        "materials": {"ShaftBody": "Steel", "RotorHub": "Aluminum 6061"},
        "occurrences": [{"component": 2}, {"component": 2}],
    }
    imported = [{"name": "ShaftBody044", "volume_mm3": 200, "step": "a.step"},
                {"name": "RotorHub005", "volume_mm3": 300, "step": "b.step"},
                {"name": "RotorHub006", "volume_mm3": 300, "step": "c.step"},
                {"name": "Bearing 6705-ZZ 25x32x4", "volume_mm3": 80, "step": "d.step"},
                {"name": "COMPOUND027", "volume_mm3": 20, "step": "e.step"}]
    rows = match_components(imported, document)
    assert [row["name"] for row in rows] == ["Front shaft 7", "Rotor hub"]
    assert rows[0]["material"] == "Steel"
    assert rows[1]["count"] == 2
    assert rows[1]["import_label"] == "RotorHub005"
    assert propose(rows)["Rotor hub"]["machined"] is True


def test_missing_material_is_structured_and_purchased_absent():
    rows = [{"name": "Carrier", "material": "", "volume_mm3": 200, "solids": 1},
            {"name": "Magnet carrier", "material": "Aluminum 6061", "solids": 1},
            {"name": "Socket screw", "material": "Steel", "solids": 1},
            {"name": "Output bearing cap", "material": "Steel", "solids": 1}]
    choices = propose(rows)
    assert choices["Carrier"] == {"machined": False, "material": "", "material_given": False}
    assert choices["Magnet carrier"]["machined"] is True
    assert choices["Output bearing cap"]["machined"] is True
    assert "Socket screw" not in choices


def test_distinct_solids_same_import_label_are_not_checked_as_one():
    document = {"components": [{"id": 1, "name": "Carrier"}],
                "materials": {"Carrier": "Aluminum 6061"}}
    imported = [{"name": "Carrier", "source_label": "Carrier", "shape_hash": "a",
                 "step": "a.step", "volume_mm3": 100},
                {"name": "Carrier (b12e891f)", "source_label": "Carrier", "shape_hash": "b",
                 "step": "b.step", "volume_mm3": 25}]
    rows = match_components(imported, document)
    assert len(rows) == 1
    assert rows[0]["solids"] == 2
    assert propose(rows)["Carrier"]["machined"] is False


def test_thread_resolves_depth_from_referenced_hole():
    document = {"components": [{"id": 1, "name": "Hub"}],
                "features": [{"id": 27, "type": "hole", "component": 1,
                              "diameter": "1.6 mm", "depth": "1.5 mm"},
                             {"id": 28, "type": "thread", "component": 1,
                              "designation": "M2", "face_names": ["F27:bore:side:0"]}]}
    features = design_features(document, "Hub")
    assert features[1]["depth_mm"] == 1.5
    assert features[1]["hole_diameter_mm"] == 1.6


def test_only_explicit_tooth_pattern_is_qualified():
    document = {"components": [{"id": 1, "name": "Ring"}, {"id": 2, "name": "Cut tool"}],
                "features": [{"id": 10, "type": "pattern", "component": 2,
                              "name": "Vent slots", "bodies": ["slot"],
                              "body_names": ["slot (2)", "slot (3)"],
                              "pattern": {"type": "circular", "origin": [0, 0, 0],
                                          "axis": [0, 0, 1], "count": "3"}},
                             {"id": 11, "type": "combine", "component": 1,
                              "name": "Slots", "target": "Ring", "operation": "cut",
                              "tools": ["slot", "slot (2)", "slot (3)"]}]}
    assert not [f for f in design_features(document, "Ring") if f["type"] == "gear_tooth_pattern"]
    document["features"][0]["name"] = "Tooth gaps"
    document["features"][1]["name"] = "Teeth"
    tooth = [f for f in design_features(document, "Ring") if f["type"] == "gear_tooth_pattern"]
    assert len(tooth) == 1 and tooth[0]["count"] == 3


def test_rear_bearing_lead_in_requires_complete_downstream_cone():
    hole = {"type": "hole", "position": [0, 0, 9.07],
            "direction": [0, 0, -1], "diameter_mm": 32,
            "hole": {"type": "countersink", "head_clearance": "0.8", "cs_angle": "90"}}
    bore = {"face": 10, "type": "Cylinder", "internal": True,
            "axis": [0, 0, 1], "axis_origin_mm": [0, 0, 0],
            "axial_range_mm": [4.27, 8.07], "radius_mm": 16}
    cone = {"face": 15, "type": "Cone", "axis": [0, 0, 1],
            "axis_origin_mm": [0, 0, 0], "semi_angle_rad": math.pi / 4,
            "mesh_internal": True, "mesh_axial_range_mm": [8.07, 8.27],
            "mesh_end_radius_mm": [16, 16.2],
            "area_mm2": math.pi * 32.2 * math.hypot(.2, .2)}
    assert feature_cylinder(hole, [bore, cone])["face"] == 10
    assert feature_cylinder(hole, [bore]) is None
    for changed in (
            dict(cone, mesh_end_radius_mm=[16.2, 16]),  # reversed taper
            dict(cone, mesh_end_radius_mm=[16.01, 16]),  # tiny reverse taper
            dict(cone, area_mm2=cone["area_mm2"] / 6),  # isolated sector
            dict(cone, mesh_axial_range_mm=[8.27, 8.47]),  # wrong end
            dict(cone, mesh_internal=False),
            dict(cone, semi_angle_rad=math.pi / 6)):
        assert feature_cylinder(hole, [bore, changed]) is None
    assert feature_cylinder(hole, [bore, cone, dict(cone, face=16)]) is None
    assert feature_cylinder(hole, [bore, dict(bore, face=11), cone]) is None
    for changed_hole in (
            dict(hole, hole={"type": "countersink", "cs_angle": "90"}),
            dict(hole, hole={"type": "countersink", "head_clearance": "0.6", "cs_angle": "90"}),
            dict(hole, hole={"type": "countersink", "head_clearance": "0.8", "cs_angle": "82"}),
            dict(hole, direction=[0, 0, 1])):
        assert feature_cylinder(changed_hole, [bore, cone]) is None


def test_direct_bore_still_requires_declared_conical_lead_in():
    hole = {"type": "hole", "position": [0, 0, 8.27],
            "direction": [0, 0, -1], "diameter_mm": 32,
            "hole": {"type": "countersink", "head_clearance": "0", "cs_angle": "90"}}
    bore = {"face": 10, "type": "Cylinder", "internal": True,
            "axis": [0, 0, 1], "axis_origin_mm": [0, 0, 0],
            "axial_range_mm": [4.27, 8.07], "radius_mm": 16}
    cone = {"face": 15, "type": "Cone", "axis": [0, 0, 1],
            "axis_origin_mm": [0, 0, 0], "semi_angle_rad": math.pi / 4,
            "mesh_internal": True, "mesh_axial_range_mm": [8.07, 8.27],
            "mesh_end_radius_mm": [16, 16.2],
            "area_mm2": math.pi * 32.2 * math.hypot(.2, .2)}
    assert design_number("0", allow_zero=True) == 0
    assert feature_cylinder(hole, [bore, cone])["face"] == 10
    assert feature_cylinder(hole, [bore]) is None
    assert feature_cylinder(dict(hole, hole={"type": "countersink", "cs_angle": "90"}), [bore, cone]) is None
    assert feature_cylinder(hole, [bore, dict(cone, mesh_end_radius_mm=[16.2, 16])]) is None
    assert feature_cylinder(hole, [bore, dict(bore, face=11), cone]) is None
