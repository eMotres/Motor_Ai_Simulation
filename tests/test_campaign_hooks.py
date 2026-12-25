"""A campaign that the queue never starts, and a campaign that is stopped from outside its own page.

The optimiser and the 3-D solve keep their own ``running`` / ``cancel`` state; the queue did not know it.  A run stopped
while it waited stayed "running" for ever: the page showed it at 0 %, every new start was refused and the update of the
compute worker waited for it.  A Stop in the job list or in the Admin panel answered "cancelled" and changed nothing.
"""
from __future__ import annotations

import threading
import time
from contextlib import contextmanager

import pytest

from motor_ai_sim import jobs as J
from motor_ai_sim import progress as P
from motor_ai_sim import workspace as WS
from motor_ai_sim.routes import jobs_api  # noqa: F401  (serves the queue, brings the hooks)
from motor_ai_sim.routes import optimization as O
from motor_ai_sim.routes import static3d as S3

USER, ADMIN = "engineer@x.com", "admin@x.com"
CAMPAIGNS = {"optimizer.scan": ("_scan_state", "_scan_lock"), "optimizer.descent": ("_descent_state", "_descent_lock"),
             "optimizer.refine": ("_refine_state", "_refine_lock"), "optimizer.doe": ("_doe_state", "_doe_lock")}


@pytest.fixture(autouse=True)
def _fresh(monkeypatch, tmp_path):
    monkeypatch.setenv(WS.ENV_WORKSPACES_ROOT, str(tmp_path / "workspaces"))
    monkeypatch.delenv(J.ENV_ASYNC, raising=False)
    monkeypatch.delenv(J.ENV_PER_USER, raising=False)
    J.reset_queue(J.InProcessQueue(workers=2, field_limit=2))
    P.reset_registry()
    J.set_draining(False)
    yield
    J.set_draining(False)
    J.reset_queue(J.InProcessQueue(workers=2, field_limit=2))
    P.reset_registry()


def _campaign_stores() -> dict:
    """(id of a live workspace's memory, store name) -> (that memory, the store).  Looks, and creates nothing."""
    names = [getattr(O, state).store_name for state, _lock in CAMPAIGNS.values()]
    out = {}
    for ws in WS.live_workspaces():
        with ws.state.lock:
            out.update({(id(ws.state), n): (ws.state, ws.state.slots[n]) for n in names if n in ws.state.slots})
    return out


@pytest.fixture(autouse=True)
def _states_put_back():
    """The cases write campaign states that say "running" into the workspaces of this process, and those outlive a test: the
    live status, which has to see every running campaign, counted them in the files that came after."""
    before = {key: (memory, store.copy()) for key, (memory, store) in _campaign_stores().items()}
    yield
    for key, (memory, store) in _campaign_stores().items():
        if key in before:
            store.clear()
            store.update(before[key][1])
        else:
            with memory.lock:
                memory.slots.pop(key[1], None)


@contextmanager
def as_user(email: str, admin: bool = False):
    with WS.use_workspace(WS.workspace_for_identity(email)), WS.use_caller({"id": email, "is_admin": admin}):
        yield


def _begin(kind: str, run_id: str, work) -> threading.Thread:
    """What the route does: the state says "running", then a bound thread waits for the queue."""
    name, lock = CAMPAIGNS[kind]
    state = getattr(O, name)
    with getattr(O, lock):
        state.update(running=True, cancel=False, error=None, **({} if kind == "optimizer.doe" else {"run_id": run_id}))
    t = threading.Thread(target=WS.bind(J.as_job(kind, priority=J.Priority.CAMPAIGN, run_id=run_id)(work)), daemon=True)
    t.start()
    return t


@contextmanager
def _another_run_of(email: str):
    """The account's one slot is taken, so the next run of it waits."""
    inside, go = threading.Event(), threading.Event()

    def hold():
        inside.set()
        go.wait(20)

    def _submit():
        with as_user(email):
            J.run_job("transient", hold, run_id="the-first")

    t = threading.Thread(target=_submit, daemon=True)
    t.start()
    assert inside.wait(5)
    try:
        yield
    finally:
        go.set()
        t.join(5)


def _wait_queued(run_id: str) -> None:
    end = time.time() + 5
    while time.time() < end:
        rec = J.queue().status(run_id)
        if rec is not None and rec.state == J.JobState.QUEUED:
            return
        time.sleep(0.01)
    raise AssertionError("%s is not in the queue" % run_id)


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
@pytest.mark.parametrize("kind", sorted(CAMPAIGNS))
def test_a_campaign_stopped_while_it_waits_is_not_running(kind):
    ran = []
    with as_user(USER), _another_run_of(USER):
        t = _begin(kind, "camp-1", lambda: ran.append(1))
        _wait_queued("camp-1")
        J.cancel_run("camp-1")
        t.join(5)
        state = getattr(O, CAMPAIGNS[kind][0])
        assert not ran
        assert state["running"] is False, "the page shows a run that does not exist, and every new start is refused"
        assert "stopped" in str(state["error"])


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
@pytest.mark.parametrize("kind", sorted(CAMPAIGNS))
def test_a_campaign_refused_by_an_updating_worker_is_not_running(kind):
    ran = []
    J.set_draining(True)
    with as_user(USER):
        _begin(kind, "camp-1", lambda: ran.append(1)).join(5)
        state = getattr(O, CAMPAIGNS[kind][0])
        assert not ran
        assert state["running"] is False
        assert "updated" in str(state["error"])


def test_a_later_run_of_the_same_account_keeps_its_state():
    """The thread of a refused run may answer late: it must not switch off the run that has the state by then."""
    from motor_ai_sim import campaign_hooks as H
    with as_user(USER):
        with O._descent_lock:
            O._descent_state.update(running=True, run_id="second", error=None)
        H._campaign_not_started("optimizer.descent")("first", "stopped before it started")
        assert O._descent_state["running"] is True and O._descent_state["error"] is None


@pytest.mark.parametrize("kind", ["optimizer.scan", "optimizer.descent", "optimizer.refine"])
@pytest.mark.parametrize("who", ["the owner, in the job list", "an admin, in the panel"])
def test_a_stop_from_outside_reaches_a_running_campaign(kind, who, monkeypatch):
    killed = []
    monkeypatch.setattr(O, "_kill_live_evals", lambda owner: killed.append((owner, WS.workspace().id)) or 0)
    inside = threading.Event()
    seen = {}

    def campaign():                                     # looks at its own flag between two evaluations, like the real ones
        inside.set()
        end = time.time() + 8
        while time.time() < end:
            if getattr(O, CAMPAIGNS[kind][0]).get("cancel"):
                seen["stopped"] = True
                return
            time.sleep(0.01)

    with as_user(USER):
        t = _begin(kind, "camp-1", campaign)
        own_ws = WS.workspace().id
        assert inside.wait(5)
        if who.startswith("the owner"):
            J.cancel_run("camp-1")
    if who.startswith("an admin"):
        with as_user(ADMIN, admin=True):
            J.cancel_run("camp-1", requester="", is_admin=True)
            assert not getattr(O, CAMPAIGNS[kind][0]).get("cancel"), "the flag was set for the admin's own campaigns"
    t.join(9)
    assert seen.get("stopped"), "the Stop was answered with 'cancelled' and the campaign went on"
    assert all(ws == own_ws for _kind, ws in killed)


def test_a_stop_from_outside_reaches_a_3d_solve():
    inside, seen = threading.Event(), {}

    def solve():
        with J.admit("static3d.solve", run_id="s3-1"):
            inside.set()
            end = time.time() + 8
            while time.time() < end:
                if S3._cancelled():
                    seen["stopped"] = True
                    return
                time.sleep(0.01)

    with as_user(USER):
        with P.use_run("s3-1", route="static3d", owner=USER):
            S3._solve_state.update(running=True, phase="queued", run_id="s3-1")
        t = WS.bind_thread(solve, daemon=True)
        t.start()
        assert inside.wait(5)
    with as_user(ADMIN, admin=True):
        J.cancel_run("s3-1", requester="", is_admin=True)
    t.join(9)
    assert seen.get("stopped")


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_3d_solve_stopped_while_it_waits_is_not_running():
    def solve():
        with J.admit("static3d.solve", run_id="s3-1"):
            raise AssertionError("it started")

    with as_user(USER), _another_run_of(USER):
        with P.use_run("s3-1", route="static3d", owner=USER):
            S3._solve_state.update(running=True, phase="queued", run_id="s3-1")
        S3._solve_current["run_id"] = "s3-1"
        t = WS.bind_thread(solve, daemon=True)
        t.start()
        _wait_queued("s3-1")
        J.cancel_run("s3-1")
        t.join(5)
        now = S3._solve_state_now()
        assert now["running"] is False and now["phase"] == "cancelled"


def test_every_campaign_of_the_optimiser_has_its_hook():
    """A new kind of campaign in ``routes/optimization.py`` needs a line in ``campaign_hooks``."""
    import re
    from pathlib import Path
    src = Path(O.__file__).read_text(encoding="utf-8")
    kinds = set(re.findall(r"as_job\([^\"']*[\"'](optimizer\.[a-z_]+)[\"']", src))
    assert kinds, "no campaign found: the pattern is out of date"
    assert kinds <= set(J._NOT_STARTED_HOOKS)
    assert kinds - {"optimizer.doe"} <= set(J._CANCEL_HOOKS)
