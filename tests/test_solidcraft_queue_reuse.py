"""Identical-source artifacts are reused only when their provenance and bytes agree."""
import hashlib
import json

from motor_ai_sim.cad import solidcraft as SC
from motor_ai_sim.cad import solidcraft_queue as Q
from motor_ai_sim.routes import cad_editor as CE


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _prior(tmp_path, *, config="", parameters=None):
    out = tmp_path / "files"
    source = b'{"features":[]}'
    model_folder = tmp_path / "models" / "model"
    model_folder.mkdir(parents=True)
    (model_folder / "v0001.sc").write_bytes(source)
    (model_folder / "v0001.meta.json").write_text(json.dumps({"sha256": _sha(source)}))
    old = Q.folder(out, "model", "v0001.sc", config)
    old.mkdir(parents=True)
    packed = b"packed source"
    (old / "open.sc").write_bytes(packed)
    (old / "open.json").write_text(json.dumps({
        "state": "done", "model_sha256": _sha(source), "program": SC.PINNED_VERSION,
        "sha256": _sha(packed), "bytes": len(packed), "name": "Model",
    }))
    files = {"model.step": b"step", "view.glb": b"view"}
    for name, content in files.items():
        (old / name).write_bytes(content)
    (old / "manifest.json").write_text(json.dumps({
        "schema": SC.FILES_SCHEMA, "model_sha256": _sha(source), "program": SC.PINNED_VERSION,
        "parameters": parameters or {},
        "files": {name: {"sha256": _sha(content), "bytes": len(content)} for name, content in files.items()},
    }))
    (old / "state.json").write_text(json.dumps({"state": "done", "parameters": parameters or {}}))
    return out, source, old


def test_immediate_reuse_publishes_verified_open_and_view_for_new_version(tmp_path):
    out, source, _ = _prior(tmp_path)
    (tmp_path / "models" / "model" / "v0001.meta.json").write_text("{}")
    assert Q.reuse_saved_version(out, "model", "v0002.sc", _sha(source)) == (True, True)
    new = Q.folder(out, "model", "v0002.sc")
    assert (new / "open.sc").read_bytes() == b"packed source"
    assert (new / "view.glb").read_bytes() == b"view"
    assert json.loads((new / "open.json").read_text())["state"] == "done"
    assert json.loads((new / "manifest.json").read_text())["reused_from"] == "v0001"
    assert json.loads((new / "state.json").read_text())["state"] == "done"


def test_project_storage_and_matching_configuration_reuse(tmp_path):
    out, source, old = _prior(tmp_path, config="L12", parameters={"length": "12 mm"})
    project_models = tmp_path / "project_models"
    (project_models / "model").parent.mkdir(exist_ok=True)
    (tmp_path / "models" / "model").rename(project_models / "model")
    project_out = tmp_path / "project_files"
    out.rename(project_out)
    (project_models / "model" / "model.json").write_text(json.dumps({
        "config": "L12", "configs": {"L12": {"length": "12 mm"}},
    }))
    assert Q.reuse_saved_version(project_out, "model", "v0002.sc", _sha(source)) == (False, True)
    new = Q.folder(project_out, "model", "v0002.sc", "L12")
    assert (new / "view.glb").read_bytes() == b"view"


def test_worker_reuses_identical_packed_source_without_cli(tmp_path, monkeypatch):
    out, source, _ = _prior(tmp_path)
    (tmp_path / "models" / "model" / "v0002.sc").write_bytes(source)
    monkeypatch.setattr(Q, "_run", lambda *_args, **_kw: (_ for _ in ()).throw(AssertionError("CLI must not run")))
    record = Q.pack_one(tmp_path / "models", out, "model", "v0002.sc")
    assert record["state"] == "done"
    assert (Q.folder(out, "model", "v0002.sc") / "open.sc").read_bytes() == b"packed source"


def test_corrupt_or_other_program_artifacts_are_not_reused(tmp_path):
    out, source, old = _prior(tmp_path)
    (old / "open.sc").write_bytes(b"corrupt")
    (old / "view.glb").write_bytes(b"corrupt")
    assert Q.reuse_saved_version(out, "model", "v0002.sc", _sha(source)) == (False, False)
    (old / "open.sc").write_bytes(b"packed source")
    (old / "view.glb").write_bytes(b"view")
    record = json.loads((old / "open.json").read_text()); record["program"] = "other"
    (old / "open.json").write_text(json.dumps(record))
    manifest = json.loads((old / "manifest.json").read_text()); manifest["program"] = "other"
    (old / "manifest.json").write_text(json.dumps(manifest))
    assert Q.reuse_saved_version(out, "model", "v0002.sc", _sha(source)) == (False, False)


def test_only_earlier_version_and_matching_config_can_supply_view(tmp_path):
    out, source, old = _prior(tmp_path, config="L12", parameters={"length": "12 mm"})
    assert Q._reuse_prior(out, "model", "v0002.sc", _sha(source), "L12", {"length": "20 mm"}) is None
    assert Q._reuse_prior(out, "model", "v0002.sc", _sha(source), "L12", {"length": "12 mm"})
    assert Q._reuse_prior(out, "model", "v0001.sc", _sha(source), "L12", {"length": "12 mm"}) is None
    assert old.parent.name == "configs"


def test_save_stages_reuse_before_publishing_new_source(tmp_path, monkeypatch):
    models = tmp_path / "models"
    model = models / "model"
    model.mkdir(parents=True)
    first = model / "v0001.sc"
    first.write_bytes(b'{"features":[]}')
    monkeypatch.setattr(CE, "_models", lambda: models)
    seen = []
    def reuse(out, mid, version, digest):
        seen.append((out, mid, version, digest, (model / version).exists()))
        return False, False
    monkeypatch.setattr(Q, "reuse_saved_version", reuse)
    result = CE._store(model, [first], "v0001.sc", b'{"features":[],"name":"new"}', {"format": "json", "sha256": _sha(b'{"features":[],"name":"new"}')})
    assert result["version"] == "v0002.sc"
    assert seen == [(tmp_path / "files", "model", "v0002.sc", _sha(b'{"features":[],"name":"new"}'), False)]
    assert (model / "v0002.sc").read_bytes() == b'{"features":[],"name":"new"}'


def test_reuse_failure_does_not_prevent_source_save(tmp_path, monkeypatch):
    models = tmp_path / "models"
    model = models / "model"
    model.mkdir(parents=True)
    first = model / "v0001.sc"
    first.write_bytes(b'{"features":[]}')
    monkeypatch.setattr(CE, "_models", lambda: models)
    monkeypatch.setattr(Q, "reuse_saved_version", lambda *_: (_ for _ in ()).throw(OSError("full cache disk")))
    result = CE._store(model, [first], "v0001.sc", b'{"features":[],"name":"new"}', {"format": "json", "sha256": _sha(b'{"features":[],"name":"new"}')})
    assert result["version"] == "v0002.sc"
    assert (model / "v0002.sc").read_bytes() == b'{"features":[],"name":"new"}'


def test_queue_rechecks_newest_packs_before_each_long_view(tmp_path, monkeypatch):
    order = []
    arrivals = iter([[('model', 'v0001.sc')], [('model', 'v0002.sc')], []])
    monkeypatch.setattr(Q, "to_pack", lambda *_: next(arrivals, []))
    monkeypatch.setattr(Q, "todo", lambda *_args, **_kw: [Q.Job("model", "v0001.sc"), Q.Job("model", "v0002.sc")])
    monkeypatch.setattr(Q, "to_whole", lambda *_: [])
    monkeypatch.setattr(Q, "pack_one", lambda _models, _out, _model, version, **kw: order.append("pack " + version))
    monkeypatch.setattr(Q, "build_one", lambda _models, _out, _model, version, *_args, **_kw:
                        (order.append("view " + version) or {"state": "done", "message": ""}))
    monkeypatch.setattr(Q, "prune", lambda *_: [])
    Q.one_pass(tmp_path / "models", tmp_path / "files")
    assert order[:3] == ["pack v0001.sc", "pack v0002.sc", "view v0001.sc"]
