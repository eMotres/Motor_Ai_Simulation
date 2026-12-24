"""Two accounts at the same run number.

The Simulate page numbers its runs in the browser (``sim.runNonce``: 1, 2, 3 ...) and sends the number as ``run_id``,
so two people are regularly at the same number.  The queue, the progress bars and the meters were keyed by that number
alone: one account's Stop stopped the other's run (or was refused as "belongs to another account"), a Stop of the
morning stopped somebody else's run of the afternoon before it began, and a finished run was labelled with the machine
the other account was solving.

Every test here uses the SAME id for both accounts.
"""
from __future__ import annotations

import threading
import time
from contextlib import contextmanager

import pytest

from motor_ai_sim import job_usage as JU
from motor_ai_sim import jobs as J
from motor_ai_sim import progress as P
from motor_ai_sim import run_target
from motor_ai_sim import workspace as WS

A, B = "a@x.com", "b@x.com"
RID = "12"
MACHINE_A = {"die": "Die One", "config": "120 mm"}
MACHINE_B = {"die": "Die Two", "config": "40 mm"}


@pytest.fixture(autouse=True)
def _fresh(monkeypatch, tmp_path):
    monkeypatch.setenv(WS.ENV_WORKSPACES_ROOT, str(tmp_path / "workspaces"))
    monkeypatch.delenv(J.ENV_ASYNC, raising=False)
    monkeypatch.delenv(J.ENV_PER_USER, raising=False)
    monkeypatch.setattr(J, "_CANCEL_HOOKS", {})
    J.reset_queue(J.InProcessQueue(workers=4, field_limit=2))
    P.reset_registry()
    JU.reset()
    yield
    J.reset_queue(J.InProcessQueue(workers=2, field_limit=2))
    P.reset_registry()
    JU.reset()


@contextmanager
def as_user(email: str, admin: bool = False):
    with WS.use_workspace(WS.workspace_for_identity(email)), WS.use_caller({"id": email, "is_admin": admin}):
        yield


class Run:
    """One run of one account: it lasts until ``end()`` or until its Stop, like a march that looks after every frame."""

    def __init__(self, email: str, target=None, steps: int = 0, run_id: str = RID) -> None:
        self.email, self.target, self.steps, self.run_id = email, target, steps, run_id
        self.inside, self._go = threading.Event(), threading.Event()
        self.stopped = self.finished = False
        self.machine = None
        self._t = threading.Thread(target=self._submit, daemon=True)
        self._t.start()

    def _submit(self) -> None:
        with as_user(self.email):
            try:
                J.run_job("transient", self._work, priority=J.Priority.INTERACTIVE, run_id=self.run_id, target=self.target)
                self.finished = True
            except J.JobCancelled:
                self.stopped = True

    def _work(self) -> None:
        if self.steps:
            bar = P.route_progress("transient")
            bar.start(100, "march")
            bar.update(done=self.steps)
        self.inside.set()
        end = time.time() + 10
        while not self._go.wait(0.01) and time.time() < end:
            if J.is_cancelled(self.run_id):
                raise J.JobCancelled(self.run_id)
        self.machine = run_target.job_machine()

    def started(self, wait: float = 5.0) -> bool:
        return self.inside.wait(wait)

    def end(self) -> "Run":
        self._go.set()
        self._t.join(6)
        return self


def test_a_stop_reaches_only_the_run_of_the_one_who_pressed_it():
    a, b = Run(A), None
    assert a.started()
    b = Run(B)
    assert b.started()
    with as_user(A):
        assert J.cancel_run(RID)["found"] is True       # it was refused: "belongs to another account"
    a._t.join(5)
    assert a.stopped
    time.sleep(0.1)
    assert not b.stopped
    assert b.end().finished


def test_a_stop_of_the_morning_does_not_stop_somebody_elses_run_of_the_afternoon():
    a = Run(A)
    assert a.started()
    with as_user(A):
        J.cancel_run(RID)
    a._t.join(5)
    assert a.stopped
    b = Run(B)
    assert b.started(2.0), "B's run was stopped before it began, by a Stop nobody pressed for it"
    assert b.end().finished


def test_an_old_stop_does_not_stop_a_new_run_of_the_same_account(monkeypatch):
    """The same person in another browser, where the counter is still behind."""
    a = Run(A)
    assert a.started()
    with as_user(A):
        J.cancel_run(RID)
    a._t.join(5)
    monkeypatch.setattr(J, "STOP_HOLDS_S", -1.0, raising=False)      # the ten minutes are over
    again = Run(A)
    assert again.started(2.0)
    assert again.end().finished


def test_a_stop_that_overtakes_its_request_still_holds():
    with as_user(A):
        J.cancel_run(RID)
    a = Run(A)
    a._t.join(5)
    assert a.stopped and not a.inside.is_set()


def test_each_account_reads_its_own_record_and_its_own_bar():
    a = Run(A, steps=70)
    assert a.started()
    b = Run(B, steps=5)
    assert b.started()
    for who, steps in ((A, 70), (B, 5)):
        with as_user(who):
            assert J.queue().status(RID).owner == who
            assert P.poll("transient", RID)["step"] == steps
            assert P.poll("transient")["step"] == steps
            assert [r.owner for r in J.queue().list_for_owner(who)] == [who]
    with as_user(A, admin=True):
        assert {r.owner for r in J.queue().list_for_owner(A, is_admin=True)} == {A, B}
    assert a.end().finished and b.end().finished


def test_a_run_keeps_its_machine_when_another_account_starts_the_same_number():
    """The machine a result is filed under, and whose coils and bearings its post-processing takes."""
    a = Run(A, target=MACHINE_A)
    assert a.started()
    b = Run(B, target=MACHINE_B)
    assert b.started()
    assert a.end().machine == MACHINE_A
    assert b.end().machine == MACHINE_B


def test_two_runs_with_one_number_take_two_slots():
    J.reset_queue(J.InProcessQueue(workers=2, field_limit=2))
    a, b = Run(A), Run(B)
    assert a.started() and b.started()
    third = Run("c@x.com")
    assert not third.started(0.4), "a third run was admitted beside two on a queue of two"
    a.end()
    assert third.started()
    assert J.queue().snapshot()["running"] == 2, "the end of A's run freed B's slot as well"
    b.end()
    third.end()
    assert J.queue().snapshot()["running"] == 0


def test_a_strangers_stop_is_refused_and_changes_nothing():
    a = Run(A)
    assert a.started()
    with as_user(B):
        with pytest.raises(J.NotOwner):
            J.cancel_run(RID)
    time.sleep(0.1)
    assert not a.stopped
    assert a.end().finished


def test_a_stop_calls_the_hook_of_a_kind_once(monkeypatch):
    """The transient's hook stops the run through ``cancel_run`` itself.  Each Stop used to go round until the interpreter's
    recursion limit, writing the record file on every turn."""
    calls = []

    def hook(run_id):                                   # ``routes/simulation._cancel_transient``, word for word
        calls.append(run_id)
        if run_id:
            J.cancel_run(run_id, requester="", is_admin=True)

    J.register_cancel_hook("transient", hook)
    a, b = Run(A), Run(B)
    assert a.started() and b.started()
    with as_user(A):
        J.cancel_run(RID)
    a._t.join(5)
    assert a.stopped
    assert calls == [RID]
    time.sleep(0.1)
    assert not b.stopped, "the hook of A's run stopped B's"
    assert b.end().finished


def test_each_run_has_its_own_meter():
    class Rec:
        body, kind, started_at, queued_at = {}, "transient", 0.0, 0.0

        def __init__(self, owner):
            self.owner, self.run_id = owner, RID

    a, b = JU.start(Rec(A), sampler=False), JU.start(Rec(B), sampler=False)
    assert JU.live(RID, A) is not None and JU.live(RID, B) is not None
    monkey = JU.record
    try:
        JU.record = lambda row: None
        assert JU.finish(a, "done")["user"] == A
        assert JU.live(RID, B) is not None, "the end of A's run closed B's meter"
        assert JU.finish(b, "done")["user"] == B
    finally:
        JU.record = monkey
    assert JU.live(RID) is None


def test_each_waiting_run_has_its_own_place_in_the_queue():
    J.reset_queue(J.InProcessQueue(workers=1, field_limit=1))
    first = Run(A, target=MACHINE_A, steps=40, run_id="1")
    assert first.started()
    b = Run(B, target=MACHINE_B)
    for _ in range(200):
        if J.server_load()["queued"] == 1:
            break
        time.sleep(0.01)
    a = Run(A, target=MACHINE_A)
    for _ in range(200):
        if J.server_load()["queued"] == 2:
            break
        time.sleep(0.01)
    rows = {(r["state"], r["die"]): r for r in J.live_targets()}
    assert rows[("queued", "Die Two")]["position"] == 1 and rows[("queued", "Die Two")]["ahead"] == 0
    assert rows[("queued", "Die One")]["position"] == 2 and rows[("queued", "Die One")]["ahead"] == 1
    assert rows[("running", "Die One")]["progress"] == 0.4 and rows[("running", "Die One")]["eta"]["expected_finish"]
    for r in (first, b, a):
        r.end()
