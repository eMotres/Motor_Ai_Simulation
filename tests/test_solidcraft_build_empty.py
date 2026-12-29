"""Empty own-geometry artifacts for assemblies with verified pinned parts."""
import hashlib
import json
from pathlib import Path

import pytest

from motor_ai_sim.cad import solidcraft_build as B
from motor_ai_sim.cad import solidcraft_queue as Q
from motor_ai_sim.cad import solidcraft as SC


def _stored(tmp_path: Path):
    models, out = tmp_path / "models", tmp_path / "files"
    source = models / "sample" / "v0001.sc"
    source.parent.mkdir(parents=True)
    out.mkdir()
    source.write_text('{"features": []}', encoding="utf-8")
    source_sha = hashlib.sha256(source.read_bytes()).hexdigest()
    parts = [{"project_id": "p", "model_id": "part", "version": 1,
              "place": {"position_mm": [0, 0, 0], "rotation_deg": [0, 0, 0]}}]
    canonical = json.dumps(parts, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    assembly_sha = hashlib.sha256(source_sha.encode() + b"\0" + canonical).hexdigest()
    source.with_suffix(".meta.json").write_text(json.dumps({"sha256": source_sha, "parts": parts,
                                                             "assembly_sha256": assembly_sha}), encoding="utf-8")
    return models, out, source, assembly_sha


def test_empty_export_requires_exact_error(monkeypatch, tmp_path):
    class Result:
        returncode = 1
        stderr = "error: nothing to export: the design has no bodies"
    monkeypatch.setattr(B.subprocess, "run", lambda *a, **k: Result())
    with pytest.raises(B.EmptyDesignError):
        B.export(str(tmp_path / "source.sc"), [str(tmp_path / "model.step")], [], "synthetic-cli")
    Result.stderr = "nothing to export: the design has no bodies"
    with pytest.raises(B.EmptyDesignError):
        B.export(str(tmp_path / "source.sc"), [str(tmp_path / "model.step")], [], "synthetic-cli")
    Result.stderr += "; another export error"
    with pytest.raises(SC.SolidCraftError, match="another export error"):
        B.export(str(tmp_path / "source.sc"), [str(tmp_path / "model.step")], [], "synthetic-cli")


def test_empty_build_requires_pins_and_writes_only_bound_manifest(monkeypatch, tmp_path):
    models, out, source, assembly_sha = _stored(tmp_path)
    monkeypatch.setattr(B.SC, "sizes", lambda *a: ([], []))
    monkeypatch.setattr(B.SC, "version", lambda *a: B.SC.PINNED_VERSION)
    monkeypatch.setattr(B, "export", lambda *a: (_ for _ in ()).throw(B.EmptyDesignError("empty")))
    with pytest.raises(SC.SolidCraftError, match="no pinned parts"):
        B.build(str(source), str(out / "empty"))
    assert not (out / "empty").exists()
    manifest = B.build(str(source), str(out / "ready"), assembly_sha256=assembly_sha)
    assert manifest["state"] == "empty"
    assert manifest["model_sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
    assert manifest["assembly_sha256"] == assembly_sha and manifest["files"] == {}
    assert sorted(p.name for p in (out / "ready").iterdir()) == ["manifest.json"]


def test_queue_reuses_empty_only_while_pin_snapshot_matches(tmp_path):
    models, out, source, assembly_sha = _stored(tmp_path)
    second = source.with_name("v0002.sc")
    second.write_bytes(source.read_bytes())
    second.with_suffix(".meta.json").write_bytes(source.with_suffix(".meta.json").read_bytes())
    prior = Q.folder(out, "sample", "v0001.sc")
    prior.mkdir(parents=True)
    manifest = {"state": "empty", "schema": SC.FILES_SCHEMA, "program": SC.PINNED_VERSION,
                "model_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                "assembly_sha256": assembly_sha, "parameters": {}, "files": {}}
    (prior / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    Q._write_state(out, "sample", "v0001.sc", state="done", parameters={})
    assert Q._reuse_prior(out, "sample", "v0002.sc", manifest["model_sha256"], models=models)["state"] == "done"
    assert Q._current_state(models, out, Q.Job("sample", "v0002.sc"))["state"] == "done"
    meta = json.loads(second.with_suffix(".meta.json").read_text())
    meta["parts"] = []
    second.with_suffix(".meta.json").write_text(json.dumps(meta), encoding="utf-8")
    assert Q._current_state(models, out, Q.Job("sample", "v0002.sc")) is None
    assert Q.assembly_sha_for(second) is None


def test_obj_warning_is_scoped_to_its_output_and_passed_to_view(monkeypatch, tmp_path):
    source = tmp_path / "sample.sc"
    source.write_text('{"features": []}', encoding="utf-8")
    monkeypatch.setattr(B.SC, "sizes", lambda *a: ([], []))
    monkeypatch.setattr(B.SC, "version", lambda *a: B.SC.PINNED_VERSION)
    observed = {}

    def fake_export(model, outputs, extra, cli, script=None):
        target = Path(outputs[0])
        target.write_bytes(b"synthetic")
        if target.suffix == ".obj":
            other = target.with_name("other.obj")
            return (f"{target}: warning: body fin is NOT in this file, it could not be meshed: face 1\n"
                    f"{other}: warning: body bogus is NOT in this file, it could not be meshed: face 2\n")
        for extra_output in outputs[1:]:
            Path(extra_output).write_bytes(b"synthetic")
        return ""

    def fake_view(glb, fine, coarse, *, missing_fine, missing_coarse):
        observed.update(fine=missing_fine, coarse=missing_coarse)
        return b"view", {"body_count": 1}

    monkeypatch.setattr(B, "export", fake_export)
    monkeypatch.setattr(B.V, "light_view", fake_view)
    result = B.build(str(source), str(tmp_path / "built"))
    assert observed == {"fine": ("fin",), "coarse": ("fin",)}
    assert result["files"]["view.glb"]["bytes"] == 4


def test_reuse_rebinds_changed_pins_and_rejects_unpinned_target(tmp_path):
    models, out, source, old_digest = _stored(tmp_path)
    second = source.with_name("v0002.sc")
    second.write_bytes(source.read_bytes())
    meta = json.loads(source.with_suffix(".meta.json").read_text())
    meta["parts"][0]["version"] = 2
    canonical = json.dumps(meta["parts"], sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    meta["assembly_sha256"] = hashlib.sha256(meta["sha256"].encode() + b"\0" + canonical).hexdigest()
    second.with_suffix(".meta.json").write_text(json.dumps(meta))
    prior = Q.folder(out, "sample", "v0001.sc")
    prior.mkdir(parents=True)
    (prior / "manifest.json").write_text(json.dumps({
        "state": "empty", "schema": SC.FILES_SCHEMA, "program": SC.PINNED_VERSION,
        "model_sha256": meta["sha256"], "assembly_sha256": old_digest,
        "parameters": {}, "files": {}}))
    Q._write_state(out, "sample", "v0001.sc", state="done", parameters={})
    assert Q._reuse_prior(out, "sample", "v0002.sc", meta["sha256"], models=models)["state"] == "done"
    reused = json.loads((Q.folder(out, "sample", "v0002.sc") / "manifest.json").read_text())
    assert reused["assembly_sha256"] == meta["assembly_sha256"] != old_digest
    second.with_suffix(".meta.json").unlink()
    third = source.with_name("v0003.sc")
    third.write_bytes(source.read_bytes())
    assert Q._reuse_prior(out, "sample", "v0003.sc", meta["sha256"], models=models) is None


def test_queue_marks_empty_done_once_and_retries_only_after_pin_change(monkeypatch, tmp_path):
    models, out, source, digest = _stored(tmp_path)
    (source.parent / "model.json").write_text(json.dumps({"id": "sample", "title": "Sample"}))
    calls = []

    def fake_run(cmd, limit, env):
        calls.append(cmd)
        built = Path(cmd[cmd.index("motor_ai_sim.cad.solidcraft_build") + 2])
        built.mkdir(parents=True)
        (built / "manifest.json").write_text(json.dumps({
            "state": "empty", "schema": SC.FILES_SCHEMA, "program": SC.PINNED_VERSION,
            "model_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
            "assembly_sha256": digest, "parameters": {}, "files": {}}))
        return 0, ""

    monkeypatch.setattr(Q, "_run", fake_run)
    assert Q.build_one(models, out, "sample", "v0001.sc")["state"] == "done"
    assert "--assembly-sha256" in calls[0] and digest in calls[0]
    assert Q.todo(models, out) == []
    meta = json.loads(source.with_suffix(".meta.json").read_text())
    meta["parts"] = []
    source.with_suffix(".meta.json").write_text(json.dumps(meta))
    assert Q.todo(models, out) == [Q.Job("sample", "v0001.sc")]
    assert Q.assembly_sha_for(source) is None


def test_retention_removes_old_empty_manifest_with_its_state(tmp_path):
    out = tmp_path / "files"
    for number in (1, 2):
        target = Q.folder(out, "sample", f"v{number:04d}.sc")
        target.mkdir(parents=True)
        (target / "manifest.json").write_text('{"state":"empty","files":{}}')
        (target / "state.json").write_text('{"state":"done"}')
    assert Q.prune(out, "sample", keep=1) == ["v0001"]
    assert not (out / "sample" / "v0001").exists()
    assert (out / "sample" / "v0002" / "manifest.json").exists()
