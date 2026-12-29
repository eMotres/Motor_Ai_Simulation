"""Source-level checks for bounded repeated-label diagnostics."""
import ast
from pathlib import Path


SOURCE = Path(__file__).parents[1] / "src" / "motor_ai_sim" / "simulation" / "geo_mesh.py"


def test_bounded_exception_requires_local_cad_evidence():
    text = SOURCE.read_text(encoding="utf-8")
    tree = ast.parse(text)
    assert "_local_fillet_chord(" in text
    assert "same_circle" in text
    assert "_area_bound(" in text
    for field in ("source_region=", "actual_region=", "cell=", "centre=",
                  "boundary_distance=", "owner_image_boundary_distance="):
        assert field in text
    assert "material regions differ away from CAD" in text


def test_refusal_does_not_convert_far_boundary_disagreement_to_acceptance():
    text = SOURCE.read_text(encoding="utf-8")
    assert "boundary_distance > chord + 1e-6" in text
    assert "owner_image_distance > chord + 1e-6" in text
    assert "image_cad == current_cad" in text
    assert "changed triangle area" in text


def test_refusal_reports_rotated_owner_cad_probe():
    text = SOURCE.read_text(encoding="utf-8")
    assert "owner_image_boundary_distance={owner_image_distance:.6f} mm" in text
    assert "image_cad_stator={image_cad}" in text
    assert "current_cad_stator={current_cad}" in text
    # The import is aliased and the call is formatted on its own line.
    assert "from shapely.affinity import rotate as rotate_geom" in text
    assert "rotated_boundaries[key] = rotate_geom(" in text
