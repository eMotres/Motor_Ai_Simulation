"""Server checks for the isolated section comparison harness."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
from shapely.geometry import Polygon


SCRIPT = Path(__file__).resolve().parents[2] / "out" / "compare_section.py"
if not SCRIPT.is_file():
    pytest.skip("server comparison script is supplied outside the public worktree",
                allow_module_level=True)


def _module():
    spec = importlib.util.spec_from_file_location("section_compare_trial", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _desc(poly):
    return {"area_mm2": poly.area, "points": len(poly.exterior.coords),
            "rings": 1, "wkt": poly.wkt}


def test_list_regions_have_area_counts_and_outline_distance():
    compare = _module()
    a = Polygon([(0, 0), (1, 0), (1, 1), (0, 1)])
    b = Polygon([(2, 0), (3, 0), (3, 1), (2, 1)])
    shifted = Polygon([(2.1, 0), (3.1, 0), (3.1, 1), (2.1, 1)])
    metrics = compare._metric({"magnets": [_desc(a), _desc(b)]},
                              {"magnets": [_desc(a), _desc(shifted)]})["magnets"]
    assert metrics["old_parts"] == metrics["new_parts"] == 2
    assert metrics["old_area_mm2"] == metrics["new_area_mm2"] == 2
    assert metrics["old_points"] == 10
    assert 0.09 < metrics["hausdorff_mm"] < 0.11


def test_failed_child_keeps_partial_record_and_fresh_config_copies(tmp_path, monkeypatch):
    compare = _module()
    model = tmp_path / "invented-model.fcstd"; model.write_bytes(b"stub")
    spec = tmp_path / "spec.json"; spec.write_text("{}")
    config = tmp_path / "configuration.yaml"
    config.write_text("geometry:\n  num_poles: 2\n")
    seen = []

    def stub(mode, model_path, spec_path, copied, angle, root, rpm, current, gamma, cli, shared_root):
        seen.append((mode, copied, rpm, current, gamma))
        return {"ok": False, "stages": {"section": {"status": "failed", "error": "stub failure"}}}

    monkeypatch.setattr(compare, "_run_child", stub)
    output = tmp_path / "result.json"
    result = compare.compare(model, spec, config, output, rpm=1200, current=3, gamma=12)
    assert result["status"] == "failed"
    assert seen[0][1] != seen[1][1]
    assert seen[0][2:] == seen[1][2:] == (1200, 3, 12)
    saved = json.loads(output.read_text())
    assert saved["old"]["stages"]["section"]["error"] == "stub failure"
    assert saved["inputs"]["model_sha256"]


def test_geometry_diagnostic_excludes_air_gap_overlay():
    compare = _module()
    square = Polygon([(0, 0), (1, 0), (1, 1), (0, 1)])
    near = Polygon([(1 + 1e-9, 0), (2, 0), (2, 1), (1 + 1e-9, 1)])
    check = compare._checks({"stator": _desc(square), "air_gap": _desc(near)},
                            {"geometry": {"num_slots": 4, "num_poles": 4}})
    assert check["shared_border_endpoints"]["near_noncoincident_pairs"] == 0
    assert "air_gap" not in check["shared_border_endpoints"]["included_regions"]
