"""A run that ends while its card is being read: the end is shown, not "interrupted".

A run writes its end into the project first and leaves the queue after that.  The fake queue here is asked between the two looks, so it is the
place where the run ends; without the second look every one of these answers was "interrupted" or "failed"."""
import datetime
import time
from types import SimpleNamespace

import pytest

from motor_ai_sim.development import store
from motor_ai_sim.flight import runs as flight
from motor_ai_sim.structural import runs

RID, KEY = "str-0123456789ab", "0123456789abcdef01234567"
SOURCE = {"kind": "upload", "id": "file-1", "name": "bracket.step", "revision": "", "sha256": "00", "size": 1, "at": "2026-01-01"}


class Queue:
    """Every question runs ``at_the_question`` once, then says ``state`` (None = the record is gone)."""

    def __init__(self, state, at_the_question=lambda: None):
        self.state, self.act, self.asked = state, at_the_question, 0

    def status(self, _run_id):
        self.asked += 1
        act, self.act = self.act, lambda: None
        act()
        return self.state and SimpleNamespace(state=self.state, position=3)


@pytest.fixture
def caller(tmp_path, monkeypatch):
    monkeypatch.setenv("MOTRES_PROJECTS_ROOT", str(tmp_path / "projects"))
    project = store.create_project({"id": "proj1", "title": "Pump", "customer_org": "Org", "status": "design", "created_at": "t", "updated_at": "t",
                                    "owner_engineer": "engineer@example.test", "linked_motors": [], "notes": "", "pending_invites": [], "members": []})
    c = runs.Caller({"email": "engineer@example.test", "role": "engineer"}, project or {"id": "proj1"}, "engineer")
    c.id = "proj1"
    return c


@pytest.fixture
def ask(monkeypatch):
    def use(queue, module=runs):
        monkeypatch.setattr(module._J, "queue", lambda: queue)
        return queue
    return use


def row(status="running"):
    return {"id": RID, "name": "Bracket", "source": SOURCE, "geometry": KEY, "setup": {}, "signatures": {}, "author": "engineer@example.test",
            "created_at": "2026-01-01T00:00:00+00:00", "status": status, "phase": "solve", "summary": None, "internal": False, "archived": False}


def put(status="running"):
    runs._change("proj1", lambda doc: doc["runs"].append(row(status)))


def end(**kw):
    return lambda: runs._patch("proj1", RID, phase=None, finished_at="2026-01-01T00:01:00+00:00", **kw)


@pytest.mark.parametrize("before", ["queued", "running"])
def test_a_finished_run_is_done_in_the_card_and_in_the_list(caller, ask, before):
    put(before)
    ask(Queue("done", end(status="done", summary={"kg": 1.5})))
    r = runs.get_run(caller, RID)
    assert (r["status"], r["error"], r["summary"], r["finished_at"]) == ("done", None, {"kg": 1.5}, "2026-01-01T00:01:00+00:00")


def test_the_list_shows_the_same(caller, ask):
    put()
    ask(Queue("done", end(status="done", summary={"kg": 1.5})))
    r = runs.list_runs(caller)["runs"][0]
    assert (r["status"], r["error"], r["summary"]) == ("done", None, {"kg": 1.5})


def test_a_run_that_failed_says_its_own_reason(caller, ask):
    put()
    ask(Queue("done", end(status="failed", error="The mesh has no volume")))
    r = runs.get_run(caller, RID)
    assert (r["status"], r["error"]) == ("failed", "The mesh has no volume")


def test_a_run_whose_record_is_gone_by_then_is_done(caller, ask):
    put()
    ask(Queue(None, end(status="done")))
    assert runs.get_run(caller, RID)["status"] == "done"


@pytest.mark.parametrize("state", [None, "interrupted", "done"])
def test_a_run_without_an_end_stays_interrupted(caller, ask, state):
    put()
    ask(Queue(state))
    r = runs.get_run(caller, RID)
    assert r["status"] == "interrupted" and "interrupted" in r["error"]


@pytest.mark.parametrize("state,shown", [("queued", "queued"), ("running", "running"), ("cancelled", "stopped"), ("failed", "failed")])
def test_the_other_states_of_the_queue_are_as_before(caller, ask, state, shown):
    put()
    ask(Queue(state))
    assert runs.get_run(caller, RID)["status"] == shown


def test_stopping_a_run_that_ends_at_that_moment_keeps_its_result(caller, ask, monkeypatch):
    put()
    q = ask(Queue("running"))

    def cancel(*_a, **_k):
        end(status="done", summary={"kg": 1.5})()
        q.state = "cancelled"
    monkeypatch.setattr(runs._J, "cancel_run", cancel)
    runs.stop_run(caller, RID)
    assert runs.get_run(caller, RID)["status"] == "done"


@pytest.mark.parametrize("age,shown", [(1, "queued"), (120, "interrupted")])
def test_a_run_not_yet_in_the_queue_waits_and_a_lost_one_does_not(caller, ask, age, shown):
    put("queued")
    at = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=age)
    runs._patch("proj1", RID, created_at=at.isoformat(timespec="seconds"))
    ask(Queue(None))
    r = runs.get_run(caller, RID)
    assert (r["status"], r["position"]) == (shown, None)


@pytest.mark.parametrize("age,shown", [(1, "queued"), (120, "failed")])
def test_a_reading_not_yet_in_the_queue_waits_too(caller, ask, age, shown):
    reading_files(status="queued", at=time.time() - age)
    ask(Queue(None))
    assert runs.reading(caller, KEY)["status"] == shown


def reading_files(**state):
    d = runs.folder("proj1") / "geometry" / KEY
    runs._write(d / "state.json", {"status": "running", "source": SOURCE, "bodies": None, "run_id": RID, **state})
    return d


def test_a_step_that_is_read_at_that_moment_is_done_with_its_geometry(caller, ask):
    d = reading_files()

    def finish():
        runs._write(d / "geometry.json", {"faces": []})
        reading_files(status="done")
    ask(Queue("done", finish))
    assert runs.reading(caller, KEY) == {"key": KEY, "status": "done", "geometry": {"faces": []}}


def test_a_reading_that_failed_says_its_own_reason(caller, ask):
    reading_files()
    ask(Queue("done", lambda: reading_files(status="failed", error="Too many faces", list=[{"id": 0}])))
    r = runs.reading(caller, KEY)
    assert (r["status"], r["error"], r["list"]) == ("failed", "Too many faces", [{"id": 0}])


@pytest.mark.parametrize("state", [None, "interrupted", "done"])
def test_a_reading_without_an_end_was_interrupted(caller, ask, state):
    reading_files()
    ask(Queue(state))
    r = runs.reading(caller, KEY)
    assert r["status"] == "failed" and "interrupted" in r["error"]


# ── the flight runs keep files instead of rows, the order is the same ──

FID = "flt-0123456789ab"


@pytest.fixture
def flights(tmp_path, monkeypatch):
    monkeypatch.setattr(flight, "_dir", lambda: tmp_path)
    flight._write(tmp_path / (FID + ".progress.json"), {"run_id": FID, "status": "running", "done": 1, "total": 2, "created_utc": "t"})

    def finish():
        flight._write(tmp_path / (FID + ".run.json"), {"run_id": FID, "status": "done", "created_utc": "t", "run": {"x": 1}})
        (tmp_path / (FID + ".progress.json")).unlink()
    return finish


def test_a_flight_that_ends_at_that_moment_is_done(flights, ask):
    ask(Queue("done", flights), flight)
    assert flight.get_run(FID)["run"] == {"x": 1}


def test_the_list_of_flights_shows_the_same(flights, ask):
    ask(Queue("done", flights), flight)
    assert [(r["run_id"], r["status"]) for r in flight.list_runs()["runs"]] == [(FID, "done")]


def test_a_flight_without_an_end_stays_interrupted(flights, ask):
    ask(Queue("done"), flight)
    assert flight.get_run(FID)["status"] == "interrupted" and flight.list_runs()["runs"][0]["status"] == "interrupted"
