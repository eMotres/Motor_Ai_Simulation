"""A job computed for the other server is never left "running" by a restart, nor by an answer that is not plain data."""
from __future__ import annotations

import datetime
import json

import pytest

from motor_ai_sim import jobs as J
from motor_ai_sim.regions import compute as CP
from motor_ai_sim.regions import foreign as F
from motor_ai_sim.regions import peer as P

TOK = "a" * 24


@pytest.fixture
def sent(tmp_path, monkeypatch):
    monkeypatch.setenv(F.ENV_DIR, str(tmp_path / "foreign"))
    monkeypatch.setattr(CP, "cross_region_enabled", lambda: True)
    monkeypatch.setattr(F, "_local_queue_free", lambda: True)
    monkeypatch.setattr(F, "home_sweep", lambda t: 0)
    monkeypatch.setattr(F, "INPUT_KEYS", {"restart.test": frozenset({"n"})})
    out = []
    monkeypatch.setattr(P, "post", lambda path, body, **k: out.append(body) or {"ok": True})
    F._THREADS.clear()
    yield out
    F._THREADS.clear()


def _accept(monkeypatch, fn):
    monkeypatch.setitem(J.HANDLERS, "restart.test", fn)
    assert F.accept({"v": CP.PAYLOAD_VERSION, "token": TOK, "kind": "restart.test", "inputs": {"n": 1}})["ok"]


def _pass():
    F.tick()
    for th in list(F._THREADS.values()):
        th.join(5)


def _cut_off():
    """The worker stops in the middle of the job: the file says "running", the thread is gone with the process."""
    F._write(dict(F.list_jobs()[0], state="running", started_at=1.0))
    F._THREADS.clear()


def test_a_job_that_a_restart_cut_off_is_computed_after_it(sent, monkeypatch):
    _accept(monkeypatch, lambda body: {"n": body["n"]})
    _cut_off()
    _pass()
    assert sent and sent[-1]["ok"] is True and sent[-1]["result"] == {"n": 1}
    assert F.list_jobs() == []


def test_a_job_that_stops_the_worker_every_time_is_given_back_as_failed(sent, monkeypatch):
    _accept(monkeypatch, lambda body: {})
    monkeypatch.setattr(CP, "cross_region_enabled", lambda: False)          # nothing is started here, only sorted out
    for _ in range(F.MAX_INTERRUPTED):
        assert not sent
        _cut_off()
        F.tick()
    assert sent and sent[-1]["ok"] is False and "interrupted 3 times" in sent[-1]["error"]


def test_an_answer_that_is_not_plain_data_is_given_back(sent, monkeypatch):
    _accept(monkeypatch, lambda body: {"when": datetime.date(2026, 12, 24), "n": 1})
    _pass()
    assert sent and sent[-1]["result"] == {"when": "2026-12-24", "n": 1}
    json.dumps(sent[-1])
