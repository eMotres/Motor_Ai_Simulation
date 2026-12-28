"""The worker that makes the files of the stored SolidCraft models, and the routes that show them."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("fcntl")
from motor_ai_sim.cad import solidcraft_queue as Q      # noqa: E402

from tests.test_solidcraft_view import BODIES, FAKE_CLI, glb, obj      # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def store(tmp_path):
    models, out = tmp_path / "models", tmp_path / "files"
    (models / "m1").mkdir(parents=True)
    out.mkdir()
    (models / "m1" / "model.json").write_text(json.dumps(dict(id="m1", title="M", die="d", config="c")))
    (models / "m1" / "v0001.sc").write_text("{}")
    (tmp_path / "cli.py").write_text(FAKE_CLI)
    (tmp_path / "in.glb").write_bytes(glb())
    (tmp_path / "in.obj").write_bytes(obj(BODIES))
    (tmp_path / "in.step").write_bytes(b"ISO-10303-21;\nHEADER;\nFILE_SCHEMA(('AP242'));\nENDSEC;\nDATA;\nENDSEC;\n")
    return models, out, "%s %s" % (sys.executable, tmp_path / "cli.py")


def test_a_new_version_is_built_once_and_the_model_is_not_touched(store):
    models, out, cli = store
    before = {f.name: (f.stat().st_mtime_ns, f.read_bytes()) for f in (models / "m1").iterdir()}
    assert Q.one_pass(models, out, cli) == 1 and Q.one_pass(models, out, cli) == 0
    assert Q.read_state(out, "m1", "v0001.sc")["state"] == "done"
    assert sorted(f.name for f in (out / "m1" / "v0001").iterdir()) == ["manifest.json", "model.step", "state.json", "view.glb"]
    assert {f.name: (f.stat().st_mtime_ns, f.read_bytes()) for f in (models / "m1").iterdir()} == before
    assert not (out / ".work").exists()
    (models / "m1" / "v0002.sc").write_text("{}")
    assert Q.todo(models, out) == [("m1", "v0002.sc")]


def test_a_failed_build_says_why_is_not_repeated_and_does_not_stop_the_others(store):
    models, out, cli = store
    (models / "m1" / "v0002.sc").write_text('{"bad": 1}')
    shutil.copytree(models / "m1", models / "m2")
    (models / "m2" / "v0002.sc").unlink()
    assert Q.one_pass(models, out, cli) == 2
    rec = Q.read_state(out, "m1", "v0002.sc")
    assert rec["state"] == "failed" and "a step failed" in rec["message"]
    assert Q.read_state(out, "m2", "v0001.sc")["state"] == "done"
    assert Q.todo(models, out) == []
    assert Q.main(["retry", "m1", "v0002.sc", "--models", str(models), "--out", str(out)]) == 0
    assert Q.todo(models, out) == [("m1", "v0002.sc")]


def test_the_time_limit_stops_the_program_too(store, tmp_path):
    models, out, _ = store
    (tmp_path / "slow.py").write_text("import os, pathlib, time\npathlib.Path(%r).write_text(str(os.getpid()))\ntime.sleep(60)\n" % str(tmp_path / "pid"))
    rec = Q.build_one(models, out, "m1", "v0001.sc", cli="%s %s" % (sys.executable, tmp_path / "slow.py"), limit=5)
    assert rec["state"] == "failed" and "stopped after" in rec["message"]
    pid = int((tmp_path / "pid").read_text())
    for _ in range(50):
        stat = Path("/proc/%d/stat" % pid)
        if not stat.exists() or stat.read_text().rsplit(")", 1)[1].split()[0] == "Z":
            break
        time.sleep(0.1)
    else:
        pytest.fail("the program still runs")


def test_a_build_that_takes_its_worker_down_ends_as_failed(store):
    models, out, cli = store
    for n in range(Q.MAX_INTERRUPTED - 1):
        Q._write_state(out, "m1", "v0001.sc", state="building", started_at=time.time(), interrupted=n, message="")
    Q._write_state(out, "m1", "v0001.sc", state="building", started_at=time.time(), interrupted=Q.MAX_INTERRUPTED - 1, message="")
    assert Q.one_pass(models, out, cli) == 1
    rec = Q.read_state(out, "m1", "v0001.sc")
    assert rec["state"] == "failed" and "cut off 3 times" in rec["message"] and Q.todo(models, out) == []


def test_only_one_worker_and_an_old_building_is_lost(store):
    models, out, cli = store
    lock = Q._only_worker(out)
    assert lock is not None and Q._only_worker(out) is None
    lock.close()
    Q._write_state(out, "m1", "v0001.sc", state="building", started_at=time.time() - Q.LOST_AFTER_S - 1)
    assert Q.read_state(out, "m1", "v0001.sc")["state"] == "lost"


def test_old_files_go_the_newest_stay(store):
    _, out, _ = store
    for n in range(1, 8):
        (out / "m1" / ("v%04d" % n)).mkdir(parents=True)
    assert Q.prune(out, "m1") == ["v0001", "v0002"]


@pytest.mark.parametrize("model,version", [("..", "v0001.sc"), ("a/b", "v0001.sc"), ("m1", "../x"), ("m1", "v1.sc")])
def test_no_other_folder(store, model, version):
    with pytest.raises(ValueError):
        Q.folder(store[1], model, version)


def test_the_image_has_every_module_the_worker_needs(tmp_path):
    text = (ROOT / "deploy" / "Dockerfile.solidcraft").read_text(encoding="utf-8")
    for line in text.splitlines():
        if line.startswith("COPY src/"):
            *src, dst = line.split()[1:]
            (tmp_path / dst).mkdir(parents=True, exist_ok=True)
            for s in src:
                shutil.copy2(ROOT / s, tmp_path / dst)
    env = dict(os.environ, PYTHONPATH=str(tmp_path / "src"))
    code = "import motor_ai_sim.cad.solidcraft_build as b, motor_ai_sim.cad.solidcraft_queue as q; print(b.__file__)"
    out = subprocess.run([sys.executable, "-c", code], env=env, cwd=tmp_path, capture_output=True, text=True)
    assert out.returncode == 0 and out.stdout.startswith(str(tmp_path)), out.stderr
    assert re.search(r"SOLIDCRAFT_SHA256=[0-9a-f]{64}\n", text) and "USER 10001:10001" in text
    unit = (ROOT / "deploy" / "systemd" / "motres-solidcraft.service").read_text(encoding="utf-8")
    for word in ("--network none", "--read-only", "--cap-drop ALL", "--memory 3g", "/models:ro"):
        assert word in unit


def test_routes_for_administrators_only(store, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from motor_ai_sim import auth, model3d
    from motor_ai_sim.routes import cad_editor
    models, out, cli = store
    monkeypatch.setattr(cad_editor, "_models", lambda: models)
    monkeypatch.setattr(auth, "_is_admin_caller", lambda a: ((True, {"uid": "admin", "role": "admin"}) if a == "Bearer admin" else
                                                              (False, {"uid": "u", "role": "engineer"}) if a else (False, None)))
    monkeypatch.setattr(auth, "caller_identity", lambda a: dict(id="admin", is_admin=True, role="admin", email="admin@example.com"))
    logged = []
    monkeypatch.setattr(model3d, "log_download", lambda rec: logged.append(rec) or rec)
    app = FastAPI()
    app.include_router(cad_editor.router)
    c, base, ok = TestClient(app), "/api/cad-editor/models/m1/versions/v0001.sc", {"Authorization": "Bearer admin"}
    for f in ("files", "view.glb", "model.step"):
        assert c.get("%s/%s" % (base, f)).status_code == 401
        assert c.get("%s/%s" % (base, f), headers={"Authorization": "Bearer other"}).status_code == 403
    assert c.get(base + "/files", headers=ok).json() == {"state": "waiting", "message": ""}
    assert c.get(base + "/view.glb", headers=ok).status_code == 404
    Q.one_pass(models, out, cli)
    got = c.get(base + "/files", headers=ok).json()
    assert got["state"] == "done" and got["bodies"] == 3
    view = c.get(base + "/view.glb", headers=ok)
    assert view.content[:4] == b"glTF" and view.headers["etag"] == '"%s"' % got["view_sha256"]
    assert c.get(base + "/view.glb", headers={**ok, "If-None-Match": view.headers["etag"]}).status_code == 304
    step = c.get(base + "/model.step", headers=ok)
    assert step.status_code == 200 and b"Download ID" in step.content and b"SolidCraft 0.75.0" in step.content and b"FreeCAD" not in step.content
    assert len(logged) == 1 and logged[0]["source_file"] == "m1/v0001.sc"
    assert c.get(base.replace("v0001", "v0009") + "/files", headers=ok).status_code == 404
