"""Source-level checks for strict repeated-label diagnostics."""
import ast
from pathlib import Path


SOURCE = Path(__file__).parents[1] / "src" / "motor_ai_sim" / "simulation" / "geo_mesh.py"


def test_stator_refusal_keeps_fixed_limit_and_reports_assignment_evidence():
    text = SOURCE.read_text(encoding="utf-8")
    tree = ast.parse(text)
    limits = [node for node in ast.walk(tree) if isinstance(node, ast.Assign)
              and any(isinstance(target, ast.Name) and target.id == "boundary_limit"
                      for target in node.targets)]
    assert any(ast.dump(node.value) == ast.dump(ast.parse(
        '0.005 if half == "stator" else _ROTOR_DEFEATURE_MM', mode="eval").body)
               for node in limits)
    for field in ("source_region=", "actual_region=", "boundary_distance=", "centre="):
        assert field in text
    messages = [node for node in ast.walk(tree) if isinstance(node, ast.JoinedStr)
                and "material regions differ away from CAD" in "".join(
                    part.value for part in node.values if isinstance(part, ast.Constant)
                    and isinstance(part.value, str))]
    assert len(messages) == 1
    fields = {node.value.id for node in ast.walk(messages[0])
              if isinstance(node, ast.FormattedValue)
              and isinstance(node.value, ast.Name)}
    assert {"boundary_distance", "boundary_limit", "a", "b"} <= fields


def test_refusal_does_not_convert_far_boundary_disagreement_to_acceptance():
    text = SOURCE.read_text(encoding="utf-8")
    assert "if boundary_distance > boundary_limit:" in text
    assert "material regions differ away from CAD" in text


def test_refusal_reports_rotated_owner_cad_probe():
    text = SOURCE.read_text(encoding="utf-8")
    assert "owner_image_boundary_distance={owner_image_distance:.6f} mm" in text
    assert "image_cad_stator={image_cad}" in text
    assert "current_cad_stator={current_cad}" in text
    # The import is aliased and the call is formatted on its own line.
    assert "from shapely.affinity import rotate as rotate_geom" in text
    assert "rotated_boundaries[key] = rotate_geom(" in text
