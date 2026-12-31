"""Portable queue limits and freshness tests using synthetic sources only."""
from __future__ import annotations

import json
import shutil

import pytest

from motor_ai_sim.machining import worker
from motor_ai_sim.machining.storage import atomic_json, read_json


def fixture(tmp_path):
    model = tmp_path / "models" / "model-a"
    files = tmp_path / "files"
    out = tmp_path / "out"
    model.mkdir(parents=True)
    out.mkdir()
    atomic_json(model / "model.json", {"id": "model-a"})
    for version in (1, 2):
        (model / f"v{version:04d}.sc").write_text(json.dumps({
            "components": [{"name": "Body", "material": "aluminium"}],
            "features": [{"type": "solid.thread", "component": "Body", "size": "M5", "depth_mm": 8}],
        }), encoding="utf-8")
        step = files / model.name / f"v{version:04d}" / "model.step"
        step.parent.mkdir(parents=True)
        step.write_text("synthetic solid", encoding="utf-8")
    return model, files, out


def extract(_step, target):
    target.mkdir(parents=True)
    step = target / "body.step"
    step.write_text("synthetic body", encoding="utf-8")
    return [{"name": "Body", "step": str(step), "shape_hash": "body-shape",
             "count": 1, "solids": 1, "translation_mm": [0, 0, 0]}]


def engine(calls):
    def fake(_step, destination, rates, **kwargs):
        calls.append({"rates": rates.get("material_EUR_kg"),
                      "features": kwargs["design_features"], "name": kwargs["name"]})
        destination.mkdir()
        (destination / "scene.glb").write_bytes(b"glTF")
        part = {"verdict": "Can be made", "issues": []}
        atomic_json(destination / "part.json", part)
        return part
    return fake


def test_child_deadline_kills_and_waits(tmp_path, monkeypatch):
    request = tmp_path / "request.json"
    request.write_text("{}", encoding="utf-8")
    children = []
    class Child:
        returncode = None
        def __init__(self):
            self.killed = False
            self.waited = False
        def poll(self):
            return self.returncode
        def kill(self):
            self.killed = True
            self.returncode = -9
        def wait(self):
            self.waited = True
            return self.returncode
    def popen(*_args, **_kwargs):
        child = Child()
        children.append(child)
        return child
    ticks = iter((0., 2.))
    monkeypatch.setattr(worker.subprocess, "Popen", popen)
    monkeypatch.setattr(worker.time, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(worker.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(worker, "_windows_private_bytes", lambda _child: 0)
    with pytest.raises(TimeoutError):
        worker._child(request, "--part-job", deadline=1)
    assert len(children) == 1 and children[0].killed and children[0].waited


def test_part_child_thread_limits_are_local(tmp_path, monkeypatch):
    request = tmp_path / "request.json"
    request.write_text("{}", encoding="utf-8")
    seen = {}
    class Child:
        returncode = 0
        def poll(self):
            return 0
    def popen(*_args, **kwargs):
        seen.update(kwargs)
        return Child()
    monkeypatch.setattr(worker.subprocess, "Popen", popen)
    monkeypatch.setenv("OPENBLAS_NUM_THREADS", "8")
    assert worker._child(request, "--part-job") == 0
    assert seen["env"]["OPENBLAS_NUM_THREADS"] == "1"
    assert seen["env"]["OMP_NUM_THREADS"] == "1"
    assert seen["env"]["MKL_NUM_THREADS"] == "1"
    assert worker.os.environ["OPENBLAS_NUM_THREADS"] == "8"


def test_child_error_reports_final_exception_line_and_keeps_log(tmp_path, monkeypatch):
    request = tmp_path / "request.json"
    request.write_text("{}", encoding="utf-8")
    class Child:
        returncode = 1
        def poll(self):
            return 1
    def popen(*_args, **kwargs):
        kwargs["stdout"].write(b'Traceback (most recent call last):\n  File "engine.py", line 8\nValueError: tool path failed\n')
        kwargs["stdout"].flush()
        return Child()
    monkeypatch.setattr(worker.subprocess, "Popen", popen)
    with pytest.raises(RuntimeError, match="ValueError: tool path failed"):
        worker._child(request, "--part-job")
    assert "Traceback" in request.with_suffix(".log").read_text(encoding="utf-8")


def test_failed_unchanged_job_is_not_retried(tmp_path):
    model, files, out = fixture(tmp_path)
    calls = []
    def failing(*_args, **_kwargs):
        calls.append(1)
        raise RuntimeError("synthetic tool failure")
    first = worker.once(model.parent, files, out, failing, extract)[0]
    assert first["state"] == "failed" and len(calls) == 1
    second = worker.once(model.parent, files, out, failing, extract)[0]
    assert second["state"] == "failed" and len(calls) == 1


def test_newest_and_explicit_old_request_then_supersede(tmp_path):
    model, files, out = fixture(tmp_path)
    assert worker.version_dirs(model, files, out) == [("v0002", False)]
    (out / model.name).mkdir()
    (out / model.name / "request-v0001").write_text("requested", encoding="utf-8")
    assert worker.version_dirs(model, files, out) == [("v0002", False), ("v0001", True)]
    called = []
    def newer_during_extract(step, target):
        if "v0002" in str(step):
            (model / "v0003.sc").write_text((model / "v0002.sc").read_text(encoding="utf-8"), encoding="utf-8")
        return extract(step, target)
    rows = worker.once(model.parent, files, out, engine(called), newer_during_extract)
    assert rows[0]["state"] == "failed"  # waiting v2 was superseded
    assert read_json(out / model.name / "v0002" / "state.json")["state"] == "failed"
    assert any(row.get("version") == 1 for row in rows)  # explicit older request survives


def test_rates_and_design_features_invalidate_reuse(tmp_path):
    model, files, out = fixture(tmp_path)
    calls = []
    fake = engine(calls)
    first = worker.once(model.parent, files, out, fake, extract)[0]
    assert first["state"] == "ready" and len(calls) == 1
    (out / model.name / "request-v0001").write_text("requested", encoding="utf-8")
    worker.once(model.parent, files, out, fake, extract)
    assert len(calls) == 1  # same local shape, rates and design intent
    rates_path = out / "rates.json"
    rates = read_json(rates_path)
    rates["material_EUR_kg"] += 1
    atomic_json(rates_path, rates)
    (out / model.name / "request-v0001").write_text("requested", encoding="utf-8")
    worker.once(model.parent, files, out, fake, extract)
    assert len(calls) >= 2
    source = model / "v0001.sc"
    document = json.loads(source.read_text(encoding="utf-8"))
    document["features"][0]["size"] = "M6"
    source.write_text(json.dumps(document), encoding="utf-8")
    (out / model.name / "request-v0001").write_text("requested", encoding="utf-8")
    before = len(calls)
    worker.once(model.parent, files, out, fake, extract)
    assert len(calls) > before


def test_source_io_failure_does_not_stop_next_model(tmp_path, monkeypatch):
    model, files, out = fixture(tmp_path)
    sibling = model.parent / "model-b"
    shutil.copytree(model, sibling)
    shutil.copytree(files / model.name, files / sibling.name)
    original_hash = worker.file_hash
    def file_hash(path):
        if model.name in path.parts:
            raise OSError("synthetic source read failure")
        return original_hash(path)
    monkeypatch.setattr(worker, "file_hash", file_hash)
    rows = worker.once(model.parent, files, out, engine([]), extract)
    assert len(rows) == 2
    assert rows[0]["state"] == "failed"
    assert rows[1]["state"] == "ready"
    assert read_json(out / model.name / "v0002" / "state.json")["state"] == "failed"


def test_warm_idle_does_not_read_source_bytes(tmp_path, monkeypatch):
    model, files, out = fixture(tmp_path)
    calls = []
    first = worker.once(model.parent, files, out, engine(calls), extract)[0]
    assert first["state"] == "ready"
    original_open = worker.Path.open
    blocked = {model / "v0002.sc", files / model.name / "v0002" / "model.step"}
    def open_without_sources(path, *args, **kwargs):
        if path in blocked and "b" in (args[0] if args else kwargs.get("mode", "r")):
            raise AssertionError("warm idle reread source bytes")
        return original_open(path, *args, **kwargs)
    monkeypatch.setattr(worker.Path, "open", open_without_sources)
    assert worker.once(model.parent, files, out, engine(calls), extract)[0]["result_sha256"] == first["result_sha256"]
    assert len(calls) == 1
