"""Pure policy checks for the fast-search geometry gate."""
from pathlib import Path

from motor_ai_sim.simulation.fast2d_geometry import KNOWN_KEYS, geometry_refusal


# Exact key sets copied from the four stored family payloads, with no values or names.
FAMILY_GEOMETRY_KEY_LISTS = (
    ('air_gap', 'angle_pole', 'angle_slot', 'core_thickness', 'cut_width', 'insulation_thickness', 'k_end_by_turns', 'magnet_down_height', 'magnet_fill_down', 'magnet_fill_radius', 'magnet_fill_up', 'magnet_flat', 'magnet_height', 'magnet_lamination', 'magnet_pocket_clearance', 'magnet_up_gap', 'motor_length', 'num_poles', 'num_poles_per_segment', 'num_seg', 'num_slots', 'num_slots_per_segment', 'num_wires_per_slot', 'pole_pitch', 'rotor_fill_r', 'rotor_hole', 'rotor_house_height', 'rotor_inner_radius', 'rotor_outer_radius', 'shaft_diameter', 'shaft_height', 'sleeve_thickness', 'slot_height', 'slot_hs', 'slot_pitch', 'slot_width', 'stator_diameter', 'stator_fillet_r', 'stator_fillet_r1', 'stator_inner_radius', 'stator_outer_radius', 'tooth2_width', 'tooth_width', 'wire_height', 'wire_omit', 'wire_parallel', 'wire_spacing_x', 'wire_spacing_y', 'wire_split', 'wire_width'),
    ('air_gap', 'angle_pole', 'angle_slot', 'core_thickness', 'cut_width', 'insulation_thickness', 'k_end_by_turns', 'magnet_down_height', 'magnet_fill_down', 'magnet_fill_radius', 'magnet_fill_up', 'magnet_flat', 'magnet_height', 'magnet_lamination', 'magnet_pocket_clearance', 'magnet_up_gap', 'motor_length', 'num_poles', 'num_poles_per_segment', 'num_seg', 'num_slots', 'num_slots_per_segment', 'num_wires_per_slot', 'pole_pitch', 'rotor_fill_r', 'rotor_hole', 'rotor_house_height', 'rotor_inner_radius', 'rotor_outer_radius', 'shaft_height', 'sleeve_thickness', 'slot_height', 'slot_hs', 'slot_pitch', 'slot_width', 'stator_diameter', 'stator_fillet_r', 'stator_fillet_r1', 'stator_inner_radius', 'stator_outer_radius', 'tooth2_width', 'tooth_width', 'wire_height', 'wire_omit', 'wire_parallel', 'wire_spacing_x', 'wire_spacing_y', 'wire_split', 'wire_width'),
    ('air_gap', 'angle_pole', 'angle_slot', 'core_thickness', 'cut_width', 'insulation_thickness', 'k_end_by_turns', 'magnet_down_height', 'magnet_fill_down', 'magnet_fill_radius', 'magnet_fill_up', 'magnet_flat', 'magnet_height', 'magnet_lamination', 'magnet_pocket_clearance', 'magnet_up_gap', 'motor_length', 'num_poles', 'num_poles_per_segment', 'num_seg', 'num_slots', 'num_slots_per_segment', 'num_wires_per_slot', 'pole_pitch', 'rotor_fill_r', 'rotor_hole', 'rotor_house_height', 'rotor_inner_radius', 'rotor_outer_radius', 'shaft_height', 'sleeve_thickness', 'slot_height', 'slot_hs', 'slot_pitch', 'slot_width', 'stator_diameter', 'stator_fillet_r', 'stator_fillet_r1', 'stator_inner_radius', 'stator_outer_radius', 'tooth2_width', 'tooth_width', 'wire_bore_margin', 'wire_height', 'wire_omit', 'wire_parallel', 'wire_spacing_x', 'wire_spacing_y', 'wire_split', 'wire_width'),
    ('air_gap', 'angle_pole', 'angle_slot', 'core_thickness', 'cut_width', 'insulation_thickness', 'k_end_by_turns', 'magnet_down_height', 'magnet_fill_down', 'magnet_fill_radius', 'magnet_fill_up', 'magnet_flat', 'magnet_height', 'magnet_lamination', 'magnet_pocket_clearance', 'magnet_up_gap', 'motor_length', 'num_poles', 'num_poles_per_segment', 'num_seg', 'num_slots', 'num_slots_per_segment', 'num_wires_per_slot', 'pole_pitch', 'rotor_fill_r', 'rotor_hole', 'rotor_house_height', 'rotor_inner_radius', 'rotor_outer_radius', 'shaft_height', 'sleeve_thickness', 'slot_height', 'slot_hs', 'slot_pitch', 'slot_width', 'stator_diameter', 'stator_fillet_r', 'stator_fillet_r1', 'stator_inner_radius', 'stator_outer_radius', 'tooth2_width', 'tooth_width', 'wire_height', 'wire_omit', 'wire_parallel', 'wire_spacing_x', 'wire_spacing_y', 'wire_split', 'wire_width'),
 )


def test_family_keys_are_explicitly_decided():
    assert set().union(*map(set, FAMILY_GEOMETRY_KEY_LISTS)) <= KNOWN_KEYS
    assert len(FAMILY_GEOMETRY_KEY_LISTS) == 4
    assert "slot_width" in set().union(*map(set, FAMILY_GEOMETRY_KEY_LISTS))


def test_public_geometry_schema_has_explicit_policy():
    # Keep this independent of the policy's own list: a newly added application
    # field fails here until its repeated-cell behavior has been reviewed.
    candidates = (parent / "config/motor_config.yaml" for parent in Path(__file__).resolve().parents)
    config = next((path for path in candidates if path.is_file()), None)
    assert config is not None
    lines = config.read_text(encoding="utf-8").split("geometry_schema:", 1)[1].splitlines()
    schema_keys = set()
    for line in lines:
        if line and not line.startswith(" "):
            break
        if line.startswith("  ") and not line.startswith("   ") and line.strip().endswith(":"):
            schema_keys.add(line.strip()[:-1])
    assert schema_keys
    assert schema_keys <= KNOWN_KEYS


def test_neutral_unknown_is_accepted_but_non_neutral_is_named():
    assert geometry_refusal({"future_neutral": 0}) is None
    assert geometry_refusal({"future_neutral": False}) is None
    assert geometry_refusal({"future_neutral": None}) is None
    reason = geometry_refusal({"future_feature": 1})
    assert reason == "unknown geometry key future_feature=1 has a non-neutral value"
    assert "future_feature=True" in geometry_refusal({"future_feature": True})


def test_stored_symmetric_features_are_accepted_by_value():
    assert geometry_refusal({"magnet_flat": 1, "magnet_pocket_clearance": 0.2,
                             "k_end_by_turns": 2.0, "wire_omit": 1,
                             "stator_outer_notches": False, "pocket_follows_chamfer": True}) is None


def test_axial_segment_and_tangential_segment_are_explicitly_decided():
    assert geometry_refusal({"magnet_lamination": 10}) is None
    assert geometry_refusal({"magnet_lamination_tan": 1}) is None
    for key in ("magnet_lamination", "magnet_lamination_tan"):
        assert key + "=-1" in geometry_refusal({key: -1})


def test_nonfinite_and_text_values_are_refused():
    assert "finite" in geometry_refusal({"air_gap": "nan"})
    assert "numeric" in geometry_refusal({"air_gap": "wide"})
    assert "invalid boolean" in geometry_refusal({"air_gap": True})
