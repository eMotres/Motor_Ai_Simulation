"""Invented STEP section selectors and export refusals."""
from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest
from shapely.geometry import Polygon

from motor_ai_sim.cad import solidcraft as SC
from motor_ai_sim.cad import solidcraft_section_step as step


def test_select_requires_pinned_unambiguous_bodies():
    rows = [(object(), [], "Stator"), (object(), [], "Rotor"), (object(), [], "Magnet")]
    spec = {"stator": [{"solid_index": 1, "component": "Stator"}],
            "rotor": [{"component": "Rotor"}], "magnets": [{"solid_index": 3, "component": "Magnet"}]}
    assert len(step._select(spec, rows)["magnets"]) == 1
    spec["magnets"] = [{"solid_index": 2, "component": "Rotor"}]
    with pytest.raises(step.StepSectionError, match="repeated"):
        step._select(spec, rows)


def test_export_and_cut_use_zero_clearance_and_report_accuracy(tmp_path, monkeypatch):
    model = tmp_path / "invented.json"
    model.write_text("{}", encoding="utf-8")
    seen = {}

    def fake_run(path, commands, params, cli):
        seen["params"] = params
        return ({"edges": [("Feature:body", n) for n in params]},
                {"params": [{"name": n} for n in params], "timeline": []})

    def fake_export(argv, **kwargs):
        target = argv[argv.index("--out") + 1]
        from pathlib import Path
        Path(target).write_text("invented STEP", encoding="utf-8")
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(SC, "run", fake_run)
    monkeypatch.setattr(SC, "sizes", lambda *a: ([], []))
    monkeypatch.setattr(SC, "command_line", lambda *a: ["stub-cli"])
    monkeypatch.setattr(step.subprocess, "run", fake_export)
    class Body:
        def BoundingBox(self):
            return SimpleNamespace(zmin=-5, zmax=5)

    monkeypatch.setitem(sys.modules, "motor_ai_sim.production.step_glb",
                        SimpleNamespace(coloured_solids=lambda *a, **k:
                                        [(Body(), [], "Stator"), (Body(), [], "Rotor"),
                                         (Body(), [], "Magnet")]))
    monkeypatch.setattr(step, "_cut_solid", lambda solid, z, scale, accuracy, period_count=1:
                        accuracy.append({"exact_area_mm2": 1, "chord_area_mm2": 1,
                                         "abs_area_error_mm2": 0}) or
                        Polygon([(0, 0), (1, 0), (1, 1), (0, 1)]))
    spec = {"solid_count": 3, "plane_fraction": 0.5,
            "regions": {"stator": [{"solid_index": 1, "component": "Stator"}],
                        "rotor": [{"solid_index": 2, "component": "Rotor"}],
                        "magnets": [{"solid_index": 3, "component": "Magnet"}]}}
    out = step.section_from_step(str(model), {"motor_length": "10 mm", "offset_rotor": "0.2 mm"}, spec)
    assert seen["params"]["offset_rotor"] == "0 mm"
    assert out["provenance"]["plane_z_mm"] == 0
    assert len(out["magnets"]) == 1
    assert out["provenance"]["cut_accuracy"][0]["abs_area_error_mm2"] == 0


def test_failed_build_refuses_without_other_geometry(tmp_path, monkeypatch):
    model = tmp_path / "invented.json"
    model.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(SC, "run", lambda *a: ({}, {"params": [], "timeline": [{"error": "failed"}]}))
    spec = {"solid_count": 3, "plane_fraction": 0.5,
            "regions": {"stator": [{"solid_index": 1, "component": "Stator"}],
                        "rotor": [{"solid_index": 2, "component": "Rotor"}],
                        "magnets": [{"solid_index": 3, "component": "Magnet"}]}}
    with pytest.raises(step.StepSectionError, match="timeline"):
        step.section_from_step(str(model), {"motor_length": "10 mm", "offset_rotor": "0 mm"}, spec)


def test_reversed_first_edge_is_followed_in_wire_order():
    import cadquery as cq

    wire = cq.Workplane("XY").rect(2, 2).val().wrapped
    points = step._wire_points(wire.Reversed(), 10)
    assert Polygon(points).area == pytest.approx(4)
    assert points[0] == points[-1]


def test_full_and_split_circle_share_canonical_stations():
    import cadquery as cq

    full = cq.Workplane("XY").circle(2).val().wrapped
    first = cq.Edge.makeCircle(2, (0, 0, 0), (0, 0, 1), 0, 180)
    second = cq.Edge.makeCircle(2, (0, 0, 0), (0, 0, 1), 180, 360)
    split = cq.Wire.assembleEdges([first, second]).wrapped
    a = step._wire_points(full, 10, period_count=4)
    b = step._wire_points(split, 10, period_count=4)
    reverse = step._wire_points(split.Reversed(), 10, period_count=4)
    assert set(a[:-1]) == set(b[:-1]) == set(reverse[:-1])
    assert len(a) - 1 == len(b) - 1


def test_ocp_hollow_cylinder_cut_keeps_hole_and_exact_area():
    import cadquery as cq

    solid = cq.Workplane("XY").circle(2).circle(1).extrude(10).translate((0, 0, -5)).val()
    accuracy = []
    shape = step._cut_solid(solid, 0, 10, accuracy)
    assert shape.area < 3.141592653589793 * 3
    assert len(shape.interiors) == 1
    assert sum(a["exact_area_mm2"] for a in accuracy) == pytest.approx(3.141592653589793 * 3)


def test_section_edges_matches_face_cut_for_hollow_cylinder():
    import cadquery as cq

    solid = cq.Workplane("XY").circle(2).circle(1).extrude(10).translate((0, 0, -5)).val()
    face = step._cut_solid(solid, 0, 10, period_count=4)
    accuracy = []
    edges = step._section_edges(solid, 0, 10, accuracy, period_count=4)
    assert len(edges.interiors) == 1
    assert edges.symmetric_difference(face).area < 1e-8
    assert accuracy[0]["exact_area_mm2"] is None
    assert accuracy[0]["max_chord_sagitta_mm"] > 0


def test_ocp_ellipse_cut_is_refused():
    import cadquery as cq

    solid = cq.Workplane("XY").ellipse(2, 1).extrude(10).translate((0, 0, -5)).val()
    with pytest.raises(step.StepSectionError, match="non-line, non-circle"):
        step._cut_solid(solid, 0, 10)
