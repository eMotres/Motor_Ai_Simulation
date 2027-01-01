"""Portable queue contracts using synthetic components and a fake engine."""
from __future__ import annotations

import json
from pathlib import Path

from motor_ai_sim.machining import worker
from motor_ai_sim.machining.extract import match_components
from motor_ai_sim.machining.parts import part_id, propose
from motor_ai_sim.machining.storage import atomic_json, read_json


def _fixture(tmp_path: Path):
    models, files, out = (tmp_path / name for name in ("models", "files", "out"))
    model = models / "prj-test"
    model.mkdir(parents=True)
    atomic_json(model / "model.json", {"id": model.name, "projects": ["p1"]})
    for version in (1, 2):
        (model / f"v{version:04d}.sc").write_text(json.dumps({
            "components": [{"name": "Body", "material": "aluminium"},
                           {"name": "Shaft", "material": "steel"},
                           {"name": "Bearing", "material": "steel"}],
            "features": [{"type": "solid.thread", "component": "Shaft", "size": "M6", "depth_mm": 12}]}))
        step = files / model.name / f"v{version:04d}" / "model.step"
        step.parent.mkdir(parents=True)
        step.write_text("synthetic STEP placeholder")
    out.mkdir()
    return model, files, out


def _extract(_step, target):
    target.mkdir(parents=True)
    result = []
    for name in ("Body", "Shaft", "Bearing"):
        step = target / (part_id(name) + ".step")
        step.write_text(name)
        result.append({"name": name, "step": str(step), "shape_hash": part_id(name),
                       "count": 1, "solids": 1, "translation_mm": [0, 0, 0]})
    return result


def test_newest_only_then_requested_older_and_reuse(tmp_path):
    model, files, out = _fixture(tmp_path)
    called = []
    def engine(step, destination, rates, **kwargs):
        called.append(kwargs["name"])
        destination.mkdir()
        (destination / "scene.glb").write_bytes(b"glTF")
        record = {"verdict": "Can be made", "route": [{"cost_EUR": 4}],
                  "issues": [], "design_features": kwargs["design_features"]}
        atomic_json(destination / "part.json", record)
        return record
    rows = worker.once(model.parent, files, out, engine, _extract)
    assert len(rows) == 1 and rows[0]["version"] == 2
    assert called == ["Body", "Shaft"]
    assert "Bearing" not in read_json(out / model.name / "parts.json")
    assert rows[0]["state"] == "ready"
    assert rows[0]["parts"][1]["id"] == part_id("Shaft")
    assert worker.once(model.parent, files, out, engine, _extract)[0]["result_sha256"] == rows[0]["result_sha256"]
    assert len(called) == 2
    (out / model.name / "request-v0001").write_text("requested")
    older = worker.once(model.parent, files, out, engine, _extract)
    assert any(row.get("version") == 1 for row in older)
    assert len(called) == 2  # local shape + rates + thread intent reused


def test_one_part_failure_keeps_other_result(tmp_path):
    model, files, out = _fixture(tmp_path)
    def engine(step, destination, rates, **kwargs):
        if kwargs["name"] == "Shaft":
            raise RuntimeError("tool calculation failed")
        destination.mkdir()
        (destination / "scene.glb").write_bytes(b"glTF")
        row = {"verdict": "Can be made", "issues": []}
        atomic_json(destination / "part.json", row)
        return row
    result = worker.once(model.parent, files, out, engine, _extract)[0]
    assert result["state"] == "failed"
    assert result["parts"][0]["state"] == "ready"
    assert result["parts"][1]["state"] == "failed"
    assert result["parts"][1]["issue_count"] == 0
    assert result["parts"][1]["verdict"].startswith("could not be checked:")
    assert isinstance(result["parts"][1]["calculation_seconds"], float)
    assert result["parts"][1]["memory_bytes"] == 0  # fake in-process engine
    assert (out / model.name / "v0002" / "generations" / result["generation"] / "parts" / part_id("Body") / "scene.glb").is_file()


def test_part_of_unsupported_material_does_not_spoil_the_model(tmp_path):
    model, files, out = _fixture(tmp_path)
    called = []
    def engine(step, destination, rates, **kwargs):
        called.append(kwargs["name"])
        destination.mkdir()
        (destination / "scene.glb").write_bytes(b"glTF")
        return {"verdict": "Can be made", "issues": []}
    atomic_json(out / model.name / "parts.json", {
        "Body": {"machined": True, "material": "aluminium"},
        "Shaft": {"machined": True, "material": "PEEK"}})
    result = worker.once(model.parent, files, out, engine, _extract)[0]
    assert called == ["Body"]
    assert result["state"] == "ready"
    assert read_json(out / model.name / "v0002" / "result.json")["result_sha256"] == result["result_sha256"]
    row = {part["name"]: part for part in result["parts"]}["Shaft"]
    assert row["state"] == "failed" and row["verdict"] == "could not be checked: unsupported material PEEK"


def test_no_parts_is_terminal_and_replaces_previous_result(tmp_path):
    model, files, out = _fixture(tmp_path)
    calls = []
    def engine(step, destination, rates, **kwargs):
        calls.append(kwargs["name"])
        destination.mkdir()
        (destination / "scene.glb").write_bytes(b"glTF")
        return {"verdict": "Can be made", "issues": []}
    first = worker.once(model.parent, files, out, engine, _extract)[0]
    assert first["state"] == "ready"
    selection = read_json(out / model.name / "parts.json")
    for choice in selection.values():
        choice["machined"] = False
    atomic_json(out / model.name / "parts.json", selection)
    second = worker.once(model.parent, files, out, engine, _extract)[0]
    assert second["state"] == "no_parts" and second["parts"] == []
    assert read_json(out / model.name / "v0002" / "result.json")["state"] == "no_parts"
    assert worker.once(model.parent, files, out, engine, _extract)[0]["result_sha256"] == second["result_sha256"]
    assert calls == ["Body", "Shaft"]


def test_duplicate_import_label_with_distinct_geometry_is_not_partially_checked():
    document = {"components": [{"id": 1, "name": "Housing", "metadata": {"material": "Aluminum 6061"}}]}
    extracted = [
        {"name": "Housing", "source_label": "Housing", "shape_hash": "geometry-a", "volume_mm3": 100},
        {"name": "Housing (deadbeef)", "source_label": "Housing", "shape_hash": "geometry-b", "volume_mm3": 40},
    ]
    matched = match_components(extracted, document)
    assert len(matched) == 1
    assert matched[0]["solids"] == 2
    assert propose(matched)["Housing"]["machined"] is False


def test_saved_multi_solid_selection_cannot_run_partial_engine(tmp_path):
    model, files, out = _fixture(tmp_path)
    atomic_json(out / model.name / "parts.json", {"Body": {"machined": True, "material": "aluminium"},
                                                  "Shaft": {"machined": False, "material": "steel"}})
    def multi_extract(step, target):
        rows = _extract(step, target)
        rows[0]["source_label"] = "Body"
        rows.append(dict(rows[0], name="Body (deadbeef)", source_label="Body", shape_hash="second-geometry"))
        return rows
    calls = []
    def engine(*args, **kwargs):
        calls.append(1)
        raise AssertionError("partial geometry must never reach engine")
    result = worker.once(model.parent, files, out, engine, multi_extract)[0]
    assert result["state"] == "failed"
    assert result["parts"][0]["state"] == "failed"
    assert "multiple distinct solids" in result["parts"][0]["error"]
    assert calls == []


def test_keep_work_retains_private_diagnostic_scratch_only_when_requested(tmp_path):
    model, files, out = _fixture(tmp_path)
    scratch_root = tmp_path / "scratch"
    atomic_json(out / model.name / "parts.json", {"Body": {"machined": False, "material": "aluminium"},
                                                  "Shaft": {"machined": False, "material": "steel"}})
    result = worker.once(model.parent, files, out, extractor=_extract,
                         scratch_root=scratch_root, keep_work=True)[0]
    assert result["state"] == "no_parts"
    kept = list(scratch_root.iterdir())
    assert len(kept) == 1 and (kept[0] / "extracted").is_dir()


def test_empty_extraction_with_only_purchased_design_is_no_parts(tmp_path):
    model, files, out = _fixture(tmp_path)
    (model / "v0002.sc").write_text(json.dumps({
        "components": [{"name": "Bearing", "material": "steel", "library_part": True}]}))
    result = worker.once(model.parent, files, out, extractor=lambda _step, _target: [])[0]
    assert result["state"] == "no_parts"
    assert result["parts"] == []
    assert read_json(out / model.name / "v0002" / "result.json")["state"] == "no_parts"


def test_empty_extraction_with_eligible_design_is_failed_mapping(tmp_path):
    model, files, out = _fixture(tmp_path)
    result = worker.once(model.parent, files, out, extractor=lambda _step, _target: [])[0]
    assert result["state"] == "failed"
    assert "no recognized one-solid components" in result["error"]
    assert not (out / model.name / "v0002" / "result.json").exists()


def test_catalogue_revision_and_snapshot_follow_rechecks(tmp_path):
    from motor_ai_sim.machining.catalogue import seed,digest
    model,files,out=_fixture(tmp_path);calls=[]
    def engine(step,destination,rates,**kwargs):
        calls.append(kwargs['config']['catalogue'])
        destination.mkdir();(destination/'scene.glb').write_bytes(b'glTF')
        return {'verdict':'Can be made','issues':[]}
    first=worker.process_model(model,files,out,engine,extractor=_extract)
    assert first['catalogue_revision']==digest(seed())
    assert first['catalogue_snapshot']==seed()
    changed=seed();changed['tools'][0]['enabled']=False
    atomic_json(out/'tools.json',{'revision':digest(changed),'catalogue':changed})
    second=worker.process_model(model,files,out,engine,extractor=_extract)
    assert len(calls)==4
    assert second['catalogue_revision']==digest(changed)
    assert second['catalogue_snapshot']==changed
    part=read_json(out/model.name/'v0002'/'generations'/second['generation']/'parts'/part_id('Body')/'part.json')
    assert part['catalogue_revision']==digest(changed) and part['catalogue_snapshot']==changed


def test_catalogue_changed_during_check_cannot_publish_stale_generation(tmp_path):
    from motor_ai_sim.machining.catalogue import seed,digest
    model,files,out=_fixture(tmp_path)
    def engine(step,destination,rates,**kwargs):
        changed=seed();changed['tools'][0]['enabled']=False
        atomic_json(out/'tools.json',{'revision':digest(changed),'catalogue':changed})
        destination.mkdir();(destination/'scene.glb').write_bytes(b'glTF')
        return {'verdict':'Can be made','issues':[]}
    result=worker.process_model(model,files,out,engine,extractor=_extract)
    assert result['state']=='failed' and 'inputs changed' in result['error']
    assert not (out/model.name/'v0002'/'result.json').exists()
