"""The worker that makes the files of the stored SolidCraft models, and the routes that show them."""
from __future__ import annotations

import hashlib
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
    assert sorted(f.name for f in (out / "m1" / "v0001").iterdir()) == ["manifest.json", "model.step", "open.json", "open.sc", "state.json", "view.glb"]
    assert {f.name: (f.stat().st_mtime_ns, f.read_bytes()) for f in (models / "m1").iterdir()} == before
    assert not (out / ".work").exists()
    (models / "m1" / "v0002.sc").write_text("{}")
    assert Q.todo(models, out) == [Q.Job("m1", "v0002.sc")]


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
    assert Q.todo(models, out) == [Q.Job("m1", "v0002.sc")]


SIZES = {"L12": {"motor_length": "12 mm"}, "L20 b": {"motor_length": "20 mm"}}


def entry(models, **more):
    (models / "m1" / "model.json").write_text(json.dumps(dict(dict(id="m1", title="M", die="d", config="L12", configs=SIZES), **more)))


def test_one_model_gives_every_configuration_its_own_files(store):
    models, out, cli = store
    entry(models)
    assert Q.one_pass(models, out, cli) == 2 and Q.one_pass(models, out, cli) == 0
    for name, values in SIZES.items():
        d = out / "m1" / "v0001" / "configs" / name
        assert sorted(f.name for f in d.iterdir()) == ["manifest.json", "model.step", "state.json", "view.glb"]
        assert json.loads((d / "manifest.json").read_text())["parameters"] == values
        asked = (d / "model.step").read_text().splitlines()[-1]
        assert asked == "--param motor_length=%s" % values["motor_length"]
    assert not (out / "m1" / "v0001" / "state.json").exists()
    entry(models, configs={**SIZES, "L20 b": {"motor_length": "21 mm"}})            # another value: only this one is made again
    assert [j.config for j in Q.todo(models, out)] == ["L20 b"]
    assert Q.read_state(out, "m1", "v0001.sc", "L20 b", {"motor_length": "21 mm"}) is None
    assert Q.main(["retry", "m1", "v0001.sc", "--models", str(models), "--out", str(out)]) == 0
    assert [j.config for j in Q.todo(models, out)] == ["L12", "L20 b"]


@pytest.mark.parametrize("configs", [[], {}, {"L20": {"a": "1"}}, {"L12": {}}, {"L12": {"a": 1}}, {"L12": {"a": "1 mm --out x"}}, {"L12": {"--out": "1"}},
                                     {"L12": {"a": "1"}, "../x": {"a": "1"}}, {"L12": {"a": "1"}, "L20": {"b": "1"}}])
def test_a_wrong_entry_makes_no_files_and_does_not_stop_the_others(store, configs, capsys):
    models, out, cli = store
    shutil.copytree(models / "m1", models / "m2")
    entry(models, configs=configs)
    assert Q.todo(models, out) == [Q.Job("m2", "v0001.sc")] and "m1: model.json" in capsys.readouterr().out
    entry(models, config=["L12"])
    assert Q.todo(models, out) == [Q.Job("m2", "v0001.sc")]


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


def test_all_versions_keeps_every_project_pin(store):
    models, out, _cli = store
    (models / "m1" / "v0002.sc").write_text("synthetic second draft")
    assert [j.version for j in Q.wanted(models)] == ["v0002.sc"]
    assert [j.version for j in Q.wanted(models, all_versions=True)] == ["v0001.sc", "v0002.sc"]


def test_project_pass_retains_more_than_keep_versions_and_catalogue_pass_prunes(store, monkeypatch):
    models, out, _cli = store
    for number in range(2, Q.KEEP + 3):
        (models / "m1" / f"v{number:04d}.sc").write_text("{}")

    def stub_build(_models, output, model, version, config="", parameters=None, **_kw):
        Q.folder(output, model, version, config).mkdir(parents=True, exist_ok=True)
        return Q._write_state(output, model, version, config, state="done", message="")

    monkeypatch.setattr(Q, "build_one", stub_build)
    assert Q.one_pass(models, out, all_versions=True) == Q.KEEP + 2
    expected = [f"v{number:04d}" for number in range(1, Q.KEEP + 3)]
    assert sorted(p.name for p in (out / "m1").iterdir()) == expected
    assert Q.one_pass(models, out, all_versions=True) == 0

    # The catalogue default still processes only its newest draft and prunes old outputs.
    (models / "m1" / f"v{Q.KEEP + 3:04d}.sc").write_text("{}")
    assert Q.one_pass(models, out) == 1
    assert sorted(p.name for p in (out / "m1").iterdir()) == expected[-(Q.KEEP - 1):] + [f"v{Q.KEEP + 3:04d}"]


def test_poll_interval_is_per_invocation_and_catalogue_default_stays_30(store, monkeypatch):
    models, out, _cli = store
    seen = []

    class StopLoop(Exception):
        pass

    monkeypatch.setattr(Q, "one_pass", lambda *_args, **_kw: 0)
    monkeypatch.setattr(Q, "_only_worker", lambda _out: object())
    monkeypatch.setattr(Q.signal, "signal", lambda *_args: None)

    def stop_after_sleep(seconds):
        seen.append(seconds)
        raise StopLoop

    monkeypatch.setattr(Q.time, "sleep", stop_after_sleep)
    for option in ([], ["--poll-seconds", "3"]):
        with pytest.raises(StopLoop):
            Q.main(["run", "--models", str(models), "--out", str(out), "--loop", *option])
    assert seen == [30, 3] and Q.POLL_S == 30
    for invalid in ("0", "-1", "301", "nan", "1.5"):
        with pytest.raises(SystemExit):
            Q.main(["run", "--poll-seconds", invalid])
    unit = (ROOT / "deploy" / "systemd" / "motres-solidcraft-project.service").read_text(encoding="utf-8")
    assert "--all-versions --poll-seconds 3" in unit and "[Install]" in unit


def test_worker_rejects_symlinked_source_and_output(store, tmp_path):
    models, out, _cli = store
    outside = tmp_path / "outside"
    outside.mkdir()
    try:
        (out / "m1").symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    with pytest.raises(ValueError):
        Q.folder(out, "m1", "v0001.sc")
    (out / "m1").unlink()
    source = models / "m1" / "v0001.sc"
    source.rename(models / "m1" / "saved.sc")
    source.symlink_to(models / "m1" / "saved.sc")
    assert list(Q.newest(models)) == []
    with pytest.raises(ValueError):
        Q.build_one(models, out, "m1", "v0001.sc")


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
    for word in ("--network none", "--read-only", "--cap-drop ALL", "--memory 5g", "/models:ro"):
        assert word in unit


DESIGN = json.dumps({"name": "Motor", "params": [{"name": "motor_length", "expr": "12 mm"}], "features": [{"id": 1, "step": "ISO-10303-21;"}]})


def test_the_newest_design_is_packed_once_beside_its_files(store, capsys, monkeypatch):
    monkeypatch.setattr(Q, "KEEP_PACKED", 2)
    models, out, cli = store
    stored = models / "m1" / "v0001.sc"
    stored.write_text(DESIGN)
    assert Q.to_pack(models, out) == [("m1", "v0001.sc")]
    Q.one_pass(models, out, cli)
    assert Q.to_pack(models, out) == [] and stored.read_text() == DESIGN and sorted(f.name for f in (models / "m1").iterdir()) == ["model.json", "v0001.sc"]
    sha = hashlib.sha256(DESIGN.encode()).hexdigest()
    path, held, own = Q.packed_file(out, "m1", "v0001.sc", sha, "0.78.0")
    assert hashlib.sha256(path.read_bytes()).hexdigest() == held
    assert Q.packed_file(out, "m1", "v0001.sc", sha, "0.75.0") is None                 # a newer copy is not given to an older program
    assert Q.SC.same_program("0.75.0") and not Q.SC.same_program("0.74.0") and not Q.SC.same_program(None) and not Q.SC.same_program("0.78.0", "0.75.0")
    assert Q.packed_file(out, "m1", "v0001.sc", "0" * 64, "0.78.0") is None          # another design
    assert Q.packed_file(out, "m1", "v0001.sc", sha, "0.76.0") is None               # another program than the editor's
    assert Q.packed_file(out, "m1", "v0002.sc", sha, "0.78.0") is None and Q.packed_file(out, "..", "v0001.sc", sha, "0.78.0") is None
    for n in (2, 3):                                                                 # only the two newest keep it, all keep their files
        (models / "m1" / ("v%04d.sc" % n)).write_text(DESIGN)
        Q.one_pass(models, out, cli)
    assert [(out / "m1" / v / "open.sc").exists() for v in ("v0001", "v0002", "v0003")] == [False, True, True]
    assert (out / "m1" / "v0001" / "view.glb").exists()
    path.unlink(missing_ok=True)
    assert Q.main(["retry", "m1", "v0003.sc", "--models", str(models), "--out", str(out)]) == 0
    assert Q.to_pack(models, out) == [("m1", "v0003.sc")]


def test_a_packed_file_with_another_design_is_refused_and_an_original_file_is_left_alone(store):
    models, out, cli = store
    (models / "m1" / "v0001.sc").write_text(json.dumps({"features": [], "drift": 1}))
    Q.one_pass(models, out, cli)
    rec = json.loads((out / "m1" / "v0001" / "open.json").read_text())
    assert rec["state"] == "failed" and "not the stored one" in rec["message"] and not (out / "m1" / "v0001" / "open.sc").exists()
    assert Q.read_state(out, "m1", "v0001.sc")["state"] == "done" and Q.to_pack(models, out) == []       # its files are there, no second try
    (models / "m1" / "v0002.sc").write_bytes(b"PK\x03\x04")
    assert Q.to_pack(models, out) == []


@pytest.mark.parametrize("sheets, state", [([], "done"), (["Shaft", "Ring"], "done"), (["Shaft", "lost"], "failed"), (["lost"], "failed"), (["changed"], "failed")])
def test_the_drawing_sheets_stand_beside_the_design_and_are_compared_too(store, sheets, state):
    models, out, cli = store
    design = {**json.loads(DESIGN), "drawings": [{"id": "d%d" % i, "name": n, "scale": 1} for i, n in enumerate(sheets)]}
    (models / "m1" / "v0001.sc").write_text(json.dumps(design))
    Q.one_pass(models, out, cli)
    assert json.loads((out / "m1" / "v0001" / "open.json").read_text()).get("state", "done") == state
    assert (out / "m1" / "v0001" / "open.sc").exists() is (state == "done")


def test_packing_that_takes_its_worker_down_ends_as_failed(store):
    models, out, cli = store
    d = Q.folder(out, "m1", "v0001.sc")
    d.mkdir(parents=True)
    (d / "open.json").write_text(json.dumps({"state": "building", "interrupted": Q.MAX_INTERRUPTED - 1}))
    assert Q.to_pack(models, out) == [("m1", "v0001.sc")]
    assert Q.pack_one(models, out, "m1", "v0001.sc", cli)["state"] == "failed" and Q.to_pack(models, out) == []


def test_the_editor_gets_the_packed_copy_of_exactly_the_stored_design(store, page):
    models, out, cli = store
    c, base, ok, _logged = page
    stored = models / "m1" / "v0001.sc"
    stored.write_text(DESIGN)
    ask = lambda **body: c.post("/api/cad-editor/models/m1/ticket", headers=ok, json=body).json()
    first = ask(packed=True)                                                         # not packed yet: the stored version
    assert first["packed"] is False and c.get(first["path"]).text == DESIGN
    Q.one_pass(models, out, cli)
    copy = out / "m1" / "v0001" / "open.sc"
    made = ask(packed=True, version="v0001.sc")
    assert made["packed"] is True and made["path"].endswith("/Motor.sc") and made["name"] == "Motor"
    assert c.get(made["path"]).content == copy.read_bytes()
    assert ask()["packed"] is False                                                  # nobody gets it unasked
    assert c.post("/api/cad-editor/models/m1/ticket", json={"packed": True}).status_code == 401
    assert c.post("/api/cad-editor/models/m1/ticket", json={"packed": True}, headers={"Authorization": "Bearer other"}).status_code == 403
    good = copy.read_bytes()
    copy.write_bytes(good + b"x")                                                    # a damaged copy
    assert ask(packed=True)["packed"] is False
    copy.write_bytes(good)
    stored.write_text(DESIGN + " ")                                                  # a copy of another design
    again = ask(packed=True)
    assert again["packed"] is False and c.get(again["path"]).text == DESIGN + " "


@pytest.fixture
def page(store, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from motor_ai_sim import auth, model3d
    from motor_ai_sim.routes import cad_editor
    from motor_ai_sim.routes import model3d as _routes      # noqa: F401  loaded before the identity below is replaced: it keeps the name it imports
    models = store[0]
    monkeypatch.setattr(cad_editor, "_models", lambda: models)
    monkeypatch.setattr(auth, "_is_admin_caller", lambda a: ((True, {"uid": "admin", "role": "admin"}) if a == "Bearer admin" else
                                                              (False, {"uid": "u", "role": "engineer"}) if a else (False, None)))
    monkeypatch.setattr(auth, "caller_identity", lambda a: dict(id="admin", is_admin=True, role="admin", email="admin@example.com"))
    logged = []
    monkeypatch.setattr(model3d, "log_download", lambda rec: logged.append(rec) or rec)
    app = FastAPI()
    app.include_router(cad_editor.router)
    return TestClient(app), "/api/cad-editor/models/m1/versions/v0001.sc", {"Authorization": "Bearer admin"}, logged


def test_routes_show_the_files_of_the_asked_configuration(store, page):
    models, out, cli = store
    c, base, ok, logged = page
    entry(models)
    Q.one_pass(models, out, cli)
    assert c.get("/api/cad-editor/models", headers=ok).json()["models"][0]["configs"] == SIZES
    for query, size in (("", "12 mm"), ("?config=L12", "12 mm"), ("?config=L20%20b", "20 mm")):
        assert c.get(base + "/files" + query, headers=ok).json()["state"] == "done"
        assert c.get(base + "/view.glb" + query, headers=ok).status_code == 200
        assert ("--param motor_length=" + size).encode() in c.get(base + "/model.step" + query, headers=ok).content
    assert [(r["config"], r["motor_id"]) for r in logged] == [("L12", "m1-L12"), ("L12", "m1-L12"), ("L20 b", "m1-L20 b")]
    for f in ("files", "view.glb", "model.step"):
        assert c.get("%s/%s?config=L30" % (base, f), headers=ok).status_code == 404
        assert c.get("%s/%s?config=..%%2F..%%2Fm2" % (base, f), headers=ok).status_code == 404
    entry(models, configs={**SIZES, "L20 b": {"motor_length": "21 mm"}})             # the files of the old value are not shown
    assert c.get(base + "/files?config=L20%20b", headers=ok).json()["state"] == "waiting"
    assert c.get(base + "/model.step?config=L20%20b", headers=ok).status_code == 404
    entry(models, configs={"L20": {}})
    assert c.get(base + "/files", headers=ok).status_code == 404


def test_routes_for_administrators_only(store, page):
    models, out, cli = store
    c, base, ok, logged = page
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
    assert step.status_code == 200 and b"Download ID" in step.content and b"SolidCraft 0.78.0" in step.content and b"FreeCAD" not in step.content
    assert len(logged) == 1 and logged[0]["source_file"] == "m1/v0001.sc" and logged[0]["motor_id"] == "m1"
    assert c.get(base + "/files?config=c", headers=ok).status_code == 200 and c.get(base + "/files?config=x", headers=ok).status_code == 404
    assert c.get(base.replace("v0001", "v0009") + "/files", headers=ok).status_code == 404
