"""What the queue remembers: a live run always, the runs of before a restart, and never a slot that nobody holds."""
from __future__ import annotations

import json
import threading
from contextlib import contextmanager

import pytest

from motor_ai_sim import jobs as J
from motor_ai_sim import progress as P
from motor_ai_sim import workspace as WS

A, B = "a@x.com", "b@x.com"


@pytest.fixture(autouse=True)
def _fresh(monkeypatch, tmp_path):
    monkeypatch.setenv(WS.ENV_WORKSPACES_ROOT, str(tmp_path / "workspaces"))
    monkeypatch.delenv(J.ENV_ASYNC, raising=False)
    monkeypatch.delenv(J.ENV_PER_USER, raising=False)
    J.reset_queue(J.InProcessQueue(workers=3, field_limit=2))
    P.reset_registry()
    yield
    J.reset_queue(J.InProcessQueue(workers=2, field_limit=2))
    P.reset_registry()


@contextmanager
def as_user(email: str):
    with WS.use_workspace(WS.workspace_for_identity(email)), WS.use_caller({"id": email, "is_admin": False}):
        yield


def _run(email: str, run_id: str, work=lambda: None):
    with as_user(email):
        return J.run_job("duty", work, run_id=run_id)


def test_a_running_job_is_never_dropped_from_a_full_table():
    """A campaign of hours, and more than a table (512) of short runs since: its record was the oldest and went first.  From
    then on its page said "interrupted", and its Stop was no longer checked against its owner."""
    go, inside = threading.Event(), threading.Event()

    def campaign():
        inside.set()
        go.wait(180)                                       # longer than 520 short runs take on a busy server

    t = threading.Thread(target=lambda: _run(A, "campaign", campaign), daemon=True)
    t.start()
    assert inside.wait(5)
    for i in range(520):
        _run(B, "short-%d" % i)
    with as_user(A):
        assert J.queue().status("campaign").state == J.JobState.RUNNING
    with as_user(B):
        with pytest.raises(J.NotOwner):
            J.cancel_run("campaign")
    go.set()
    t.join(5)
    with as_user(A):
        assert J.queue().status("campaign").state == J.JobState.DONE


def test_the_first_job_after_a_restart_keeps_the_list_of_before_it():
    _run(A, "yesterday")
    with as_user(A):
        path = J.store_path()
        rows = json.loads(path.read_text(encoding="utf-8"))["jobs"]
        rows.append({**rows[0], "run_id": "cut-off", "state": J.JobState.RUNNING})
        path.write_text(json.dumps({"jobs": rows}), encoding="utf-8")
    J.reset_queue(J.InProcessQueue(workers=3))          # the restart
    _run(A, "today")
    with as_user(A):
        back = {r.run_id: r.state for r in J.queue().list_for_owner(A)}
        on_disk = {r["run_id"]: r["state"] for r in json.loads(path.read_text(encoding="utf-8"))["jobs"]}
    want = {"yesterday": J.JobState.DONE, "cut-off": J.JobState.INTERRUPTED, "today": J.JobState.DONE}
    assert back == want, "the campaign the restart cut off is no longer in the list"
    assert on_disk == want


@pytest.mark.parametrize("text", ["[1, 2]", "{\"jobs\": [3, null]}", "{\"jobs\"", "", "7"])
def test_a_broken_record_file_is_an_empty_list_and_is_replaced(text):
    with as_user(A):
        J.store_path().parent.mkdir(parents=True, exist_ok=True)
        J.store_path().write_text(text, encoding="utf-8")
        assert J.queue().list_for_owner(A) == []
        assert J.queue().status("nothing") is None
    _run(A, "r-1")
    with as_user(A):
        assert [r["run_id"] for r in json.loads(J.store_path().read_text(encoding="utf-8"))["jobs"]] == ["r-1"]


def test_a_job_whose_record_cannot_be_written_still_runs_and_frees_its_slot(caplog):
    """``one running job per account``: a slot that is never released is the account's next run waiting for ever."""
    with as_user(A):
        rec = J.make_record("duty", run_id="odd", body={"not": {"json"}})
        with caplog.at_level("WARNING", logger="motor_ai_sim.jobs"):
            assert J.queue().submit(rec, lambda: 42, block=True) == 42
    assert "not written" in caplog.text
    assert J.queue().snapshot()["running"] == 0
    _run(A, "next")


def test_a_caller_that_leaves_the_queue_takes_its_place_with_it(monkeypatch):
    q = J.queue()

    def broken():
        raise RuntimeError("no scheduler")

    monkeypatch.setattr(q, "_candidates", broken)
    with pytest.raises(RuntimeError):
        _run(A, "r-1")
    monkeypatch.undo()
    assert q.snapshot()["queued"] == 0
    assert q.status("r-1").state == J.JobState.FAILED
