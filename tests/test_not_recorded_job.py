"""What the take rule refuses to file inside a QUEUED job (owner 2026-11-30): the worker sees the SUBMITTER's account, and the refusal rides on the job's record."""
from __future__ import annotations

import json
import time

import pytest

from motor_ai_sim import duty_results as dr
from motor_ai_sim import jobs as J
from motor_ai_sim import progress as P
from motor_ai_sim import run_recording as rr
from motor_ai_sim import takes
from motor_ai_sim import workspace as WS

DIE, CFG = "Generic Die 1", "L50"


@pytest.fixture(autouse=True)
def _queue(monkeypatch, tmp_path):
    monkeypatch.setenv(WS.ENV_WORKSPACES_ROOT, str(tmp_path / "workspaces"))
    monkeypatch.setattr(takes, "path", lambda: tmp_path / "takes.json")
    monkeypatch.delenv("MOTRES_TAKE_ENFORCE", raising=False)
    J.reset_queue(J.InProcessQueue(workers=2, field_limit=2))
    P.reset_registry()
    yield
    J.reset_queue(J.InProcessQueue(workers=2, field_limit=2))
    P.reset_registry()


def _submit(email, work, block):
    ws = WS.workspace_for_identity(email)
    tok = rr.begin_not_recorded()                                    # what the middleware does at the start of the request
    try:
        with WS.use_workspace(ws), WS.use_caller({"id": email, "is_admin": False, "role": ""}):
            rec = J.make_record("coupled", priority=J.Priority.DUTY)
            try:
                out = J.queue().submit(rec, work, block=block)
            except J.JobAccepted:                                    # a parked (202) run: the answer comes later, from the worker
                out = None
            return out, rec
    finally:
        rr.end_not_recorded(tok)


def _file():
    with dr.using_store(dr.shared_store_path()):
        return dr.record(DIE, CFG, "rated", "thermal", {"t_winding_c": 90.0}), takes.current_account()


@pytest.mark.parametrize("block", [True, False])
def test_the_worker_runs_as_the_submitter_and_the_holders_result_is_stored(block):
    takes.create(DIE, CFG, "config", "agent1@example.com", "US · a", "recompute", "fp")
    out, rec = _submit("agent1@example.com", _file, block)
    if not block:
        deadline = time.time() + 10
        while rec.state not in ("done", "failed") and time.time() < deadline:
            time.sleep(0.05)
        assert rec.state == "done"
    else:
        filed, account = out
        assert filed is True and account == "agent1@example.com"        # the worker sees the submitter, not '' or the process
    assert rec.not_recorded == []
    rows = json.loads((WS.shared_root() / ".duty_results.json").read_text(encoding="utf-8"))["results"]
    assert rows[DIE][CFG]["rated"]["thermal"]["t_winding_c"] == 90.0     # the holder's own result IS stored


@pytest.mark.parametrize("block", [True, False])
def test_another_accounts_result_is_refused_and_the_job_record_says_so(block):
    takes.create(DIE, CFG, "config", "agent1@example.com", "US · a", "recompute", "fp")
    out, rec = _submit("agent2@example.com", _file, block)
    if not block:
        deadline = time.time() + 10
        while rec.state not in ("done", "failed") and time.time() < deadline:
            time.sleep(0.05)
    assert rec.not_recorded and rec.not_recorded[0]["code"] == "held_by" and rec.not_recorded[0]["holder"] == "agent1@example.com"
    assert "not_recorded" in rec.public()
