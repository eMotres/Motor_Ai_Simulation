"""The queue of the CAD rebuilds: a request is never lost, whatever happens to the build that was running.

The worker's service is restarted by every API release.  The request it was building stayed "building" for ever: not in the
queue, not accepted again, a model "being rebuilt" until somebody changed a dimension.  And an edit saved while a build ran was
overwritten by the answer of that build.
"""
from __future__ import annotations

import os
import sys
import time

import pytest

from motor_ai_sim.cad import rebuild_queue as RQ

D, C = "Die 1", "L12"
MANIFEST = {"cad_overrides_hash": "none"}
posix = pytest.mark.skipif(os.name == "nt", reason="needs flock and process groups")


def _ok(*a, **k):
    return 0, "built"


def test_an_edit_saved_while_a_build_runs_is_built_next(tmp_path, monkeypatch):
    RQ.request(tmp_path, D, C, overrides_hash="h1")

    def build(cmd, **kw):
        assert RQ.status(tmp_path, D, C, "h1", manifest=MANIFEST)["state"] == "building"
        RQ.request(tmp_path, D, C, overrides_hash="h2", requested_by="somebody")
        return 0, "built"
    monkeypatch.setattr(RQ, "_build", build)
    assert RQ.run_one(tmp_path, RQ.pending(tmp_path)[0])["state"] == "done"
    assert [(r["overrides_hash"], r["requested_by"]) for r in RQ.pending(tmp_path)] == [("h2", "somebody")]


def test_a_die_renamed_while_its_build_runs_gets_no_second_request(tmp_path, monkeypatch):
    RQ.request(tmp_path, D, C, overrides_hash="h1")

    def build(cmd, **kw):
        RQ._write(tmp_path, dict(RQ.read(tmp_path, D, C), die="Die 2"))
        os.unlink(RQ._path(tmp_path, D, C))
        return 0, "built"
    monkeypatch.setattr(RQ, "_build", build)
    RQ.run_one(tmp_path, RQ.pending(tmp_path)[0])
    assert RQ.read(tmp_path, D, C) is None and RQ.read(tmp_path, "Die 2", C)["state"] == "building"


def test_a_build_that_was_cut_off_with_its_worker_is_built_by_the_next(tmp_path, monkeypatch, capsys):
    RQ._write(tmp_path, dict(RQ.request(tmp_path, D, C, overrides_hash="h1"), state="building", started_at=time.time()))
    built = []
    monkeypatch.setattr(RQ, "_build", lambda cmd, **k: built.append(cmd) or (0, "built"))
    assert RQ.main(["run", "--root", str(tmp_path)]) == 0
    assert len(built) == 1 and RQ.read(tmp_path, D, C)["state"] == "done"
    assert "was cut off with its worker -> pending" in capsys.readouterr().out


def test_a_build_that_takes_its_worker_down_does_not_go_round_for_ever(tmp_path):
    rec = RQ.request(tmp_path, D, C, overrides_hash="h1")
    states = []
    for _ in range(3):
        RQ._write(tmp_path, dict(rec, state="building", started_at=time.time()))
        rec = RQ.take_back_interrupted(tmp_path)[0]
        states.append(rec["state"])
    assert states == ["pending", "pending", "failed"] and "cut off 3 times" in rec["message"]
    assert RQ.status(tmp_path, D, C, "h1", manifest=MANIFEST)["state"] == "failed"
    assert RQ.request(tmp_path, D, C, overrides_hash="h1").get("interrupted") is None, "asked for again: a new count"


@posix
def test_a_second_worker_leaves_the_running_build_alone(tmp_path, monkeypatch, capsys):
    RQ._write(tmp_path, dict(RQ.request(tmp_path, D, C), state="building", started_at=time.time()))
    monkeypatch.setattr(RQ, "_build", _ok)
    first = RQ._only_worker(tmp_path)
    assert first is not None
    assert RQ.main(["run", "--root", str(tmp_path)]) == 0
    assert RQ.read(tmp_path, D, C)["state"] == "building" and "another worker" in capsys.readouterr().out
    first.close()
    RQ.main(["run", "--root", str(tmp_path)])
    assert RQ.read(tmp_path, D, C)["state"] == "done"


def test_a_build_without_a_worker_can_be_asked_for_again(tmp_path):
    rec = RQ.request(tmp_path, D, C, overrides_hash="h1")
    RQ._write(tmp_path, dict(rec, state="building", started_at=time.time() - RQ.BUILD_LIMIT_S))
    assert RQ.read(tmp_path, D, C)["state"] == "building", "still inside its hour and the margin"
    RQ._write(tmp_path, dict(rec, state="building", started_at=time.time() - RQ.LOST_AFTER_S - 5))
    st = RQ.status(tmp_path, D, C, "h1", manifest=MANIFEST)
    assert st["state"] == "pending" and st["requested"] is False, "the page offers 'Rebuild now' again"
    assert RQ.request(tmp_path, D, C, overrides_hash="h1")["state"] == "pending"
    assert len(RQ.pending(tmp_path)) == 1


@posix
def test_the_time_limit_stops_the_children_of_the_build_too(tmp_path, monkeypatch):
    monkeypatch.setattr(RQ, "BUILD_LIMIT_S", 1.0)
    sign = tmp_path / "alive"
    child = "import time, pathlib; time.sleep(2.5); pathlib.Path(%r).write_text('x')" % str(sign)
    code, out = RQ._build([sys.executable, "-c", "import subprocess, sys, time; print('begun', flush=True); "
                                                 "subprocess.Popen([sys.executable, '-c', %r]); time.sleep(60)" % child])
    assert code is None and "begun" in out
    time.sleep(3)
    assert not sign.exists(), "FreeCAD went on beside the next build"


def test_output_that_is_no_text_does_not_end_the_worker(tmp_path, monkeypatch):
    real = RQ._build
    monkeypatch.setattr(RQ, "_build", lambda cmd, **k: real(
        [sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'refused \\xff\\xfe'); sys.exit(3)"], **k))
    done = RQ.run_one(tmp_path, RQ.request(tmp_path, D, C))
    assert done["state"] == "failed" and "exit 3" in done["message"] and "refused" in done["message"]
