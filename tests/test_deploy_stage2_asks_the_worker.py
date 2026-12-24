"""Two processes, one queue: what the web process says about running work has to come from the process that runs it.

Since deploy stage 2 the web process (``MOTRES_ROLE=api``) has a queue of its own that is always empty.  Everything that
looked into it got the answer "nothing runs": the Stop of the Admin panel answered "cancelled" and stopped nothing, a
configuration could be archived in the middle of its own computation, the activity feed never showed a running job, and a
long flight could not be started at all.
"""
from __future__ import annotations

import threading

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from motor_ai_sim import jobs as J
from motor_ai_sim import roles, worker_client
from motor_ai_sim import workspace as WS
from motor_ai_sim.routes import cluster, worker_state

A, B = "a@x.com", "b@x.com"


@pytest.fixture(autouse=True)
def _fresh(monkeypatch, tmp_path):
    monkeypatch.setenv(WS.ENV_WORKSPACES_ROOT, str(tmp_path / "workspaces"))
    monkeypatch.delenv(roles.ENV_ROLE, raising=False)
    monkeypatch.delenv(J.ENV_ASYNC, raising=False)
    J.reset_queue(J.InProcessQueue(workers=3, persist=False))
    yield
    J.reset_queue(J.InProcessQueue(workers=2, persist=False))


class Running:
    """A job of the compute process that ends when it is stopped (or after ten seconds)."""

    def __init__(self, email: str, run_id: str = "12", target=None) -> None:
        self.stopped = threading.Event()
        self.over = threading.Event()
        inside = threading.Event()
        queue = J.queue()                                   # the worker's: ``web()`` puts the empty one in its place

        def work():
            inside.set()
            for _ in range(1000):
                if queue.is_cancelled(run_id):
                    self.stopped.set()
                    return
                if self.over.wait(0.01):
                    return

        def go():
            with WS.use_workspace(WS.workspace_for_identity(email)), WS.use_caller({"id": email, "is_admin": False}):
                J.run_job("transient", work, run_id=run_id, target=target)

        self.t = threading.Thread(target=go, daemon=True)
        self.t.start()
        assert inside.wait(5)

    def end(self) -> None:
        self.over.set()
        self.t.join(5)


@pytest.fixture
def two_processes(monkeypatch):
    """The web process asks over HTTP; the worker's side answers with ITS queue.  ``worker_client`` is the only door."""
    worker = FastAPI()
    worker.include_router(worker_state.router)
    door = TestClient(worker, client=("127.0.0.1", 5))
    busy = J.queue()                                        # the worker's
    empty = J.InProcessQueue(workers=1, persist=False)      # the web process has its own, always empty
    state = {"up": True}

    def call(method, path, body=None, timeout=2.0):
        if not state["up"]:
            return None
        monkeypatch.setenv(roles.ENV_ROLE, "worker")
        J.reset_queue(busy)
        try:
            r = door.request(method, path, json=body)
            return r.json() if r.status_code == 200 else None
        finally:
            J.reset_queue(empty)
            monkeypatch.setenv(roles.ENV_ROLE, "api")

    monkeypatch.setattr(worker_client, "_call", call)

    def web():
        J.reset_queue(empty)
        monkeypatch.setenv(roles.ENV_ROLE, "api")
        app = FastAPI()
        app.include_router(cluster.router)
        app.dependency_overrides[cluster.require_admin] = lambda: {"email": "admin@x.com", "role": "admin"}
        return TestClient(app)

    yield web, state
    J.reset_queue(busy)


def test_the_stop_of_the_admin_panel_reaches_the_job(two_processes):
    web, _state = two_processes
    a, b = Running(A), Running(B)
    out = web().post("/api/admin/cluster/jobs/12/stop", json={"owner": A})
    assert out.status_code == 200 and out.json()["found"] is True
    assert a.stopped.wait(3), "the panel said 'cancelled', and the job went on"
    assert not b.stopped.wait(0.2), "the other account's job with the same number was stopped as well"
    b.end()


def test_the_stop_of_a_row_that_has_ended_stops_nobody_else(two_processes):
    web, _state = two_processes
    b = Running(B)
    out = web().post("/api/admin/cluster/jobs/12/stop", json={"owner": A}).json()
    assert out["found"] is False and out["cancelled"] is False
    assert not b.stopped.wait(0.2)
    b.end()


def test_a_stop_that_nobody_heard_is_an_error(two_processes):
    web, state = two_processes
    a = Running(A)
    state["up"] = False
    out = web().post("/api/admin/cluster/jobs/12/stop", json={"owner": A})
    assert out.status_code == 503 and "not stopped" in out.json()["detail"]
    a.end()


def test_the_internal_stop_is_closed_to_the_outside(monkeypatch):
    app = FastAPI()
    app.include_router(worker_state.router)
    assert TestClient(app).post("/api/worker/state", json={"stop": {"run_id": "12"}}).status_code == 403


def test_a_configuration_is_not_archived_during_its_own_computation(two_processes):
    from motor_ai_sim import config_archive as CA
    from motor_ai_sim import die_archive as DA
    web, state = two_processes
    a = Running(A, target={"die": "Die One", "config": "120 mm"})
    web()
    assert [(j["die"], j["config"]) for j in CA._live_jobs_strict("Die One")] == [("Die One", "120 mm")]
    assert CA._live_jobs_strict("Die Two") == []
    assert [j["die"] for j in DA._live_jobs()] == ["Die One"]
    state["up"] = False
    with pytest.raises(worker_client.WorkerSilent):         # the route answers 503: unknown is no proof of "not in use"
        CA._live_jobs_strict("Die One")
    assert DA._live_jobs() == []                            # documented there: best effort, an archived die loses nothing
    a.end()


def test_the_activity_feed_shows_the_running_job(two_processes, monkeypatch, tmp_path):
    from motor_ai_sim import job_usage
    from motor_ai_sim.routes import admin_analytics as AN
    monkeypatch.setattr(job_usage, "jobs", lambda *a, **k: [])
    web, _state = two_processes
    a = Running(A)
    web()
    rows = [e for e in AN.fetch_live_events(limit=50) if e["type"] == "run_started"]
    assert [(e["user"], "running" in e["details"]) for e in rows] == [(A, True)]
    a.end()


def test_a_worker_that_cannot_say_what_runs_did_not_say_nothing(two_processes, monkeypatch):
    web, _state = two_processes
    web()
    assert worker_client.live_runs() == []

    def broken():
        raise RuntimeError("x")
    monkeypatch.setattr(worker_state._JOBS, "live_targets", broken)
    with pytest.raises(worker_client.WorkerSilent):
        worker_client.live_runs()


def test_the_motor_list_shows_the_running_job_of_the_application(two_processes):
    from motor_ai_sim import job_status as JS
    web, state = two_processes
    a = Running(A, target={"die": "Die One", "config": "120 mm"})
    web()
    rows = JS._app_jobs()
    assert [(r["state"], r["die"], r["configuration"], r["session"]) for r in rows] == [("running", "Die One", "120 mm", A)]
    assert rows[0]["started_at"] and rows[0]["submitted_at"]
    state["up"] = False
    assert JS._app_jobs() == []
    a.end()


def test_loading_a_motor_is_sent_to_the_process_that_knows_what_runs(monkeypatch):
    """``activate`` refuses while a job runs in the workspace and ``cancel_running`` stops it: both read the queue."""
    from motor_ai_sim.api import app
    have = {r.path for r in app.routes}
    for p in ("/api/family/activate", "/api/family/cancel_running"):
        assert p in have and roles.is_worker_path(p), p


def test_a_long_flight_is_sent_to_the_process_that_can_run_it(monkeypatch):
    from motor_ai_sim.api import app
    paths = [r.path for r in app.routes if str(getattr(r, "path", "")).startswith("/api/flight/runs")]
    assert len(paths) >= 5
    for p in paths:
        assert roles.is_worker_path(p.replace("{run_id}", "flt-0123456789")), p
    assert not roles.is_worker_path("/api/flight/run")      # the short one is answered inside its request
