"""A customer project nobody opens goes to the archive by itself and comes back by itself (owner 2026-12-26).

The clock of the module is moved; every day counts from the day of the test (``utc_day``).  Temporary stores, neutral ids."""
from __future__ import annotations

import datetime
import hashlib
import json
import secrets
import shutil
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from motor_ai_sim import activity, auth, chat_calls as CC, display_state as DS, json_store, project_auto_archive as A, retention
from motor_ai_sim import owner_queue as OQ, users as U
from motor_ai_sim.development import order_requests, project_contract, project_model3d, project_schema_routes, routes, store
from motor_ai_sim.production import order as O, store as pstore
from motor_ai_sim.regions import store as RS
from motor_ai_sim.routes import chat_integration as CI
from tests.utc_day import _now as real_now, one_day  # noqa: F401 - the autouse fixture

CUST, SECOND, MEMBER, STAFF, OEM = "cust@example.test", "second@example.test", "member@example.test", "staff@example.test", "oem@example.test"
KEY = "k" * 40
PASSWORD = "Correct-horse-9-battery"


class Clock:
    """Day 0 is the day of the test, at noon."""

    def __init__(self):
        self.zero = real_now().replace(hour=12, minute=0, second=0, microsecond=0)
        self.now = self.zero

    def day(self, n, **more):
        self.now = self.zero + datetime.timedelta(days=n, **more)
        return self.now


def iso(t):
    return t.isoformat()


@pytest.fixture
def env(tmp_path, monkeypatch):
    for name, sub in (("MOTRES_PROJECTS_ROOT", "projects"), ("MOTRES_PRODUCTION_ROOT", "production"), ("MOTRES_OBJECT_REGISTRY_ROOT", "registry"),
                      ("MOTRES_REGION_DIRECTORY_FILE", "region_directory.json")):
        monkeypatch.setenv(name, str(tmp_path / sub))
    for name in ("MOTRES_REGION", "MOTRES_REGION_GUARD", "MOTRES_OWN_DOMAINS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MOTRES_CHAT_CALLS_SECRET", KEY)
    monkeypatch.setenv("AUTH_SECRET", "a" * 64)
    monkeypatch.setenv(A.MODE_ENV, "on")
    monkeypatch.setattr(U, "_USERS_FILE", tmp_path / "users.json")
    monkeypatch.setattr(OQ, "list_items", lambda **k: [i for i in clock.items if i["project_id"] == k.get("project_id")])
    monkeypatch.setattr(activity, "user_days", lambda user, days=30, now=None: clock.days.get(user, []))
    clock = Clock()
    clock.items, clock.days, clock.tmp, clock.sub = [], {}, tmp_path, {}
    monkeypatch.setattr(A, "_now", lambda: clock.now)
    CC.reset_seen()
    for email, role in ((CUST, "user"), (SECOND, "user"), (MEMBER, "user"), (STAFF, "admin"), (OEM, "oem")):
        U.create_user(email, PASSWORD, name=email.split("@")[0], role=role)
        U.mark_verified(email)
        clock.sub[email] = U.ensure_account_id(email)
    A.run(clock.now.timestamp())                              # the release: counting starts on day 0
    yield clock
    CC.reset_seen()


def project(clock, pid="p1", *, owners=(CUST,), created=0, **more):
    store.create_project({"id": pid, "title": "Title " + pid, "customer_org": "Org", "status": "spec", "updated_at": "t", "notes": "",
                          "created_at": iso(clock.zero + datetime.timedelta(days=created)), "linked_motors": [], "pending_invites": [],
                          "members": [*({"email": e, "role": "owner"} for e in owners), {"email": MEMBER, "role": "customer"},
                                      {"email": STAFF, "role": "engineer"}], **more})
    return pid


def before_the_release(clock):
    shutil.rmtree(clock.tmp / "registry")


def person(email):
    return {"email": email, "role": (U.get_user(email) or {}).get("role")}


def visit(email=CUST, pid="p1"):
    A.visit(person(email), store.get_project(pid))


def state(pid="p1"):
    return DS.effective("project", "project:" + pid, (store.get_project(pid) or {}).get("status"))


def run(clock, day=None):
    if day is not None:
        clock.day(day)
    return A.run(clock.now.timestamp())["archived"]


def write_thread(clock, author, day, **more):
    row = {"id": secrets.token_hex(6), "author_email": author, "text": "x", "created_at": iso(clock.zero + datetime.timedelta(days=day)), **more}
    store.append_jsonl("p1", "thread.jsonl", row)
    return row["id"]


def write_version(clock, day):
    store.save_json("p1", "spec/index.json", {"versions": [{"version": 1, "created_at": iso(clock.zero + datetime.timedelta(days=day))}]})


# ── the 30 days ──────────────────────────────────────────────────────────────

def test_day_29_30_and_31(env):
    project(env)
    visit()
    before = (store.path_for("p1") / "project.json").read_bytes()
    assert run(env, 29) == [] and state()["state"] == "active"
    assert run(env, 30) == ["p1"]
    s = state()
    assert (s["state"], s["by"]) == ("archived", "auto") and s["reason"] == f"The customer has not opened it since {A._day(env.zero)}"
    history = len(DS.load()["history"])
    assert run(env) == [] and run(env, 31) == [] and len(DS.load()["history"]) == history      # a second run finds nothing to do
    assert (store.path_for("p1") / "project.json").read_bytes() == before                     # updated_at did not move


def test_the_visit_of_either_owner_counts(env):
    project(env, owners=(CUST, SECOND))
    visit()
    env.day(20)
    visit(SECOND)
    assert run(env, 49) == [] and run(env, 50) == ["p1"]


@pytest.mark.parametrize("who", [STAFF, MEMBER, OEM, "stranger@example.test"])
def test_nobody_else_counts(env, who):
    project(env)
    visit()
    env.day(20)
    visit(who)
    assert A.load()["projects"]["p1"]["opened_at"] == A._iso(env.zero)
    assert run(env, 30) == ["p1"]
    visit(who)
    assert state()["state"] == "archived"


def test_an_agent_of_the_customer_does_not_count(env):
    project(env)
    with CC.acting(person(CUST), "helper"):
        visit()
    assert A.load()["projects"] == {}


def test_only_projects_of_customers(env):
    project(env, "own", owners=(STAFF,))
    project(env, "none", owners=())
    project(env, "closed", status="closed")
    project(env, "both", owners=(STAFF, CUST))
    assert run(env, 40) == ["both"]
    assert not state("closed")["explicit"]
    visit(pid="closed")
    visit(pid="own")
    assert set(A.load()["projects"]) == {"both"}


def test_an_address_of_our_own_is_no_customer(env, monkeypatch):
    monkeypatch.setenv("MOTRES_OWN_DOMAINS", "example.test")
    project(env)
    assert run(env, 40) == []


def test_one_date_written_at_most_once_an_hour(env, monkeypatch):
    project(env)
    writes = []
    real = json_store.mutate_json
    monkeypatch.setattr(json_store, "mutate_json", lambda p, *a, **k: (writes.append(p), real(p, *a, **k))[1])
    visit()
    env.day(0, minutes=59)
    visit()
    assert len(writes) == 1
    env.day(0, minutes=60)
    visit()
    assert len(writes) == 2 and A.load()["projects"] == {"p1": {"opened_at": A._iso(env.now)}}


# ── it comes back ────────────────────────────────────────────────────────────

def test_a_visit_wakes_it_and_the_30_days_count_again(env):
    project(env)
    visit()
    assert run(env, 30) == ["p1"]
    env.day(45)
    visit()
    assert state()["state"] == "active" and state()["by"] == "auto"
    assert A.came_back() == [(env.now, "p1", 45)]
    assert run(env, 74) == [] and run(env, 75) == ["p1"]


def test_what_a_person_set_stays(env):
    for pid, to in (("parked", "parked"), ("archived", "archived")):
        project(env, pid)
        DS.set_state("project:" + pid, to, by=STAFF, at=A._iso(env.now))
    assert run(env, 40) == []
    for pid in ("parked", "archived"):
        visit(pid=pid)
        assert (state(pid)["state"], state(pid)["by"]) == (pid, STAFF)


def test_archived_by_the_rule_then_by_a_person_stays(env):
    project(env)
    run(env, 40)
    DS.set_state("project:p1", "archived", by=STAFF)
    visit()
    assert (state()["state"], state()["by"]) == ("archived", STAFF)


def test_active_by_a_person_counts_from_that_day(env):
    project(env)
    assert run(env, 40) == ["p1"]
    env.day(41)
    DS.set_state("project:p1", "active", by=STAFF, at=A._iso(env.now))
    assert run(env, 70) == [] and run(env, 71) == ["p1"]


def test_a_state_set_while_the_run_works_wins(env, monkeypatch):
    project(env)
    env.day(40)
    real = A._write

    def between(change, now):
        real(change, now)
        DS.set_state("project:p1", "parked", by=STAFF)
    monkeypatch.setattr(A, "_write", between)
    assert run(env) == [] and state()["state"] == "parked"


def test_a_visit_while_the_run_works_wins(env, monkeypatch):
    project(env)
    env.day(40)
    real = A._write

    def between(change, now):
        real(change, now)
        monkeypatch.setattr(A, "_write", real)
        visit()
    monkeypatch.setattr(A, "_write", between)
    assert run(env) == [] and state()["state"] == "active"


def test_a_failed_write_breaks_nothing(env, monkeypatch):
    project(env)
    run(env, 40)

    def broken(*_a, **_k):
        raise OSError("read-only")
    with monkeypatch.context() as m:
        m.setattr(json_store, "mutate_json", broken)
        visit()
    assert state()["state"] == "archived"
    with monkeypatch.context() as m:                          # the state could be written, the date not: awake all the same
        m.setattr(A, "_write", broken)
        visit()
    assert state()["state"] == "active"


# ── what holds a project ─────────────────────────────────────────────────────

def order(clock, *, received=0, status="ordered", list_name=""):
    row = {"id": "o1", "status": status, "list": list_name, "placed_at": iso(clock.zero), "lines": [{"part_id": "a", "qty": 5}]}
    pstore.save_file("DIE", "L1", O.ORDERS_FILE, {"orders": [row]})
    pstore.save_file("DIE", "L1", "procurement.json", {"rows": [{"part_id": "a", "receipts": [{"qty": received}] if received else []}]})


def link(field="linked_motors"):
    store.mutate_project("p1", lambda d: d.update({field: [{"die": "DIE", "config": "L1"}]}))


def set_field(**kw):
    store.mutate_project("p1", lambda d: d.update(kw))


HOLDS = {
    "prototype": ("status", lambda c: set_field(status="prototype")),
    "production": ("status", lambda c: set_field(status="production")),
    "order": ("order", lambda c: (link(), order(c))),
    "part received": ("order", lambda c: (link("linked_productions"), order(c, received=2))),
    "shop order": ("order", lambda c: (link(), pstore.save_file("DIE", "L1", "shop_orders.json", {"orders": [{"id": "s", "status": "shipped"}]}))),
    "order request": ("order_request", lambda c: set_field(order_requests=[{"id": "r", "status": order_requests.ACTIVE[0]}])),
    "contract sent": ("contract", lambda c: store.save_json("p1", project_contract.CONTRACT_JSON, {"status": "sent"})),
    "contract signed": ("contract", lambda c: store.save_json("p1", project_contract.CONTRACT_JSON, {"status": "signed_both"})),
    "specification": ("specification", lambda c: write_version(c, 1)),
    "decision open": ("specification", lambda c: c.items.append({"project_id": "p1", "state": "open"})),
    "message": ("message", lambda c: write_thread(c, CUST, 1)),
    "message of a member": ("message", lambda c: write_thread(c, MEMBER, 1)),
    "only an internal note after it": ("message", lambda c: (write_thread(c, CUST, 1), write_thread(c, STAFF, 2, staff_only=True))),
    "chat never reported": ("chat", lambda c: set_field(chat_linked=True)),
    "part of a project in work": ("tree", lambda c: (project(c, "main", owners=(STAFF,)), set_field(parent_project="main"))),
    "owner at home on the other server": ("region", lambda c: RS.set_home_region(CUST, "us", by="admin")),
}


@pytest.mark.parametrize("name", HOLDS)
def test_it_stays_while_something_runs(env, name):
    reason, prepare = HOLDS[name]
    project(env)
    prepare(env)
    assert run(env, 60) == []
    row = next(r for r in A.plan(env.now) if r["project_id"] == "p1")
    assert row["keep"] == [reason] and state()["state"] == "active"


def test_every_reason_has_a_test():
    assert {reason for reason, _p in HOLDS.values()} == {name for name, _t, _f in A.KEEP}


FREE = {
    "received in full": lambda c: (link(), order(c, received=5)),
    "draft order": lambda c: (link(), order(c, status="draft")),
    "shop order received": lambda c: (link(), pstore.save_file("DIE", "L1", "shop_orders.json", {"orders": [{"id": "s", "status": "received"}]})),
    "contract is a draft": lambda c: store.save_json("p1", project_contract.CONTRACT_JSON, {"status": "draft"}),
    "specification answered": lambda c: (write_version(c, 1), write_thread(c, STAFF, 2)),
    "specification decided": lambda c: (write_version(c, 1), c.items.append({"project_id": "p1", "state": "answered"})),
    "message answered": lambda c: (write_thread(c, CUST, 1), write_thread(c, STAFF, 2)),
    "message resolved": lambda c: store.append_jsonl("p1", "thread.jsonl", {"id": "z", "kind": "resolution", "resolves_id": write_thread(c, CUST, 1),
                                                                            "resolved": True, "created_at": iso(c.zero)}),
    "part of a closed project": lambda c: (project(c, "main", owners=(STAFF,), status="closed"), set_field(parent_project="main")),
}


@pytest.mark.parametrize("name", FREE)
def test_what_is_over_does_not_hold_it(env, name):
    project(env)
    FREE[name](env)
    assert run(env, 60) == ["p1"]


def test_what_cannot_be_read_holds_it(env, monkeypatch):
    project(env)
    monkeypatch.setattr(project_contract, "load", lambda pid: 1 / 0)
    assert run(env, 60) == []


def test_main_project_and_part_go_in_one_run_and_a_loop_ends(env):
    project(env, "z-main")
    project(env, "a-part", parent_project="z-main")
    project(env, "l1", parent_project="l2")
    project(env, "l2", parent_project="l1")
    done = run(env, 40)
    assert done[:2] != ["a-part", "z-main"] and {"a-part", "z-main"} <= set(done)


# ── where the count starts ───────────────────────────────────────────────────

def test_no_project_goes_on_the_first_day_for_a_visit_nobody_recorded(env):
    before_the_release(env)
    project(env, created=-200)
    assert run(env, 0) == [] and run(env, 29) == [] and run(env, 30) == ["p1"]


def test_an_owner_known_to_be_away_goes_on_the_first_day(env):
    project(env, created=-200)
    env.days[CUST] = [{"last_ts": (env.zero - datetime.timedelta(days=n)).timestamp()} for n in (90, 31)] + [{"last_ts": None}]
    assert [r["from"][:10] for r in A.plan(env.now) if r["archive"]] == [(env.zero - datetime.timedelta(days=31)).date().isoformat()]
    assert run(env, 0) == ["p1"]


def test_the_latest_known_day_counts(env):
    project(env, created=-200)
    env.days[CUST] = [{"last_ts": (env.zero - datetime.timedelta(days=90)).timestamp()}]
    write_version(env, -60)
    write_thread(env, STAFF, -20)
    look = A.Look(env.now, store.list_projects())
    assert A.counted_from(look, store.get_project("p1")) == env.zero - datetime.timedelta(days=60)
    store.append_jsonl("p1", "audit.jsonl", {"time": iso(env.zero - datetime.timedelta(days=10)), "actor_email": CUST, "action": "read"})
    assert A.counted_from(look, store.get_project("p1")) == env.zero - datetime.timedelta(days=10)


def test_signing_in_later_is_not_a_visit(env):
    project(env, created=-200)
    run(env, 0)
    env.days[CUST] = [{"last_ts": (env.zero + datetime.timedelta(days=25)).timestamp()}]
    assert run(env, 30) == ["p1"]


# ── the switch, the server, the daily job ────────────────────────────────────

@pytest.mark.parametrize("value,seen", [("", []), ("off", []), ("dry", ["p1"]), ("nonsense", [])])
def test_the_switch(env, monkeypatch, value, seen):
    monkeypatch.setenv(A.MODE_ENV, value)
    project(env)
    env.day(40)
    assert A.run(env.now.timestamp()).get("archived", []) == seen and state()["state"] == "active"


def test_the_day_counting_starts_is_kept_while_the_switch_is_off(env, monkeypatch):
    before_the_release(env)
    monkeypatch.setenv(A.MODE_ENV, "off")
    A.run(env.now.timestamp())
    assert A.load()["since"] == A._iso(env.zero)
    env.day(3)
    A.run(env.now.timestamp())
    assert A.load()["since"] == A._iso(env.zero)


def test_the_other_server_only_reads(env, monkeypatch):
    before_the_release(env)
    project(env)
    monkeypatch.setenv("MOTRES_REGION", "us")
    visit()
    env.day(40)
    assert A.run(env.now.timestamp()) == {"mode": "off"} and not (env.tmp / "registry").exists()


def test_the_daily_job_and_the_list(env, monkeypatch, capsys):
    project(env)
    before = A.store_path().read_bytes()
    env.day(40)
    out = retention.run(now=env.now.timestamp(), dry_run=True)
    assert out["steps"]["unopened_projects"]["archived"] == ["p1"] and state()["state"] == "active"
    A._main()
    line = capsys.readouterr().out.strip().split("\t")
    assert line == ["p1", "Title p1", env.zero.date().isoformat(), "WOULD BE ARCHIVED"]
    assert A.store_path().read_bytes() == before and not DS.store_path().exists()


# ── the pages and the chat ───────────────────────────────────────────────────

@pytest.fixture
def pages(env, monkeypatch):
    monkeypatch.setattr(auth, "resolve_user", lambda authorization, **_k: person(str(authorization or "").split(" ")[-1]))
    app = FastAPI()
    for module in (routes, project_model3d, project_contract, project_schema_routes, CI):
        app.include_router(module.router)
    return TestClient(app)


@pytest.mark.parametrize("path", ["", "/spec", "/spec/versions", "/thread", "/documents", "/model3d", "/contract", "/schemas", "/schemas/main"])
def test_the_pages_of_a_project_count(env, pages, path):
    project(env)
    assert run(env, 40) == ["p1"]
    assert pages.get("/api/projects/p1" + path, headers={"Authorization": "Bearer " + STAFF}).status_code == 200
    assert state()["state"] == "archived"
    assert pages.get("/api/projects/p1" + path, headers={"Authorization": "Bearer " + CUST}).status_code == 200
    assert state()["state"] == "active"


def test_the_list_of_projects_is_no_visit(env, pages):
    project(env)
    run(env, 40)
    assert pages.get("/api/projects", headers={"Authorization": "Bearer " + CUST}).status_code == 200
    assert state()["state"] == "archived"


def chat(env, c, who=CUST, pid="p1", **query):
    from urllib.parse import urlencode
    target = f"/api/integrations/chat/projects/{pid}/files?" + urlencode({"person": env.sub[who], "n": secrets.token_urlsafe(18), **query})
    ts = str(int(time.time()))
    return c.get(target, headers={CC.H_TS: ts, CC.H_SIG: CC.signature(KEY, "GET", target, ts, hashlib.sha256(b"").hexdigest())})


def report(c, body, key=KEY):
    path, raw = "/api/integrations/chat/projects/activity", json.dumps({"n": secrets.token_urlsafe(18), **body}).encode()
    ts = str(int(time.time()))
    return c.post(path, content=raw, headers={CC.H_TS: ts, CC.H_SIG: CC.signature(key, "POST", path, ts, hashlib.sha256(raw).hexdigest())})


def test_the_files_open_in_the_chat_at_the_first_press(env, pages):
    project(env, chat_linked=True)
    env.day(40)
    assert report(pages, {"projects": {"p1": None}}).json() == {"ok": True}
    assert run(env) == ["p1"]
    for who, extra in ((MEMBER, {}), (STAFF, {}), (CUST, {"agent": "helper"})):
        assert chat(env, pages, who, **extra).status_code == 404
    assert chat(env, pages).status_code == 200 and state()["state"] == "active"
    assert chat(env, pages, MEMBER).status_code == 200


def test_archived_by_a_person_stays_closed_in_the_chat(env, pages):
    project(env, chat_linked=True)
    DS.set_state("project:p1", "archived", by=STAFF)
    assert chat(env, pages).status_code == 404 and state()["state"] == "archived"


def test_a_room_in_use_holds_its_project(env, pages):
    """With "Files in the chat" and without: a mixed list is kept whole, only the unknown id is dropped."""
    project(env, chat_linked=True)
    project(env, "plain")
    project(env, "quiet")
    project(env, "roomless")
    env.day(40)
    recent = iso(env.now - datetime.timedelta(days=29))
    assert report(pages, {"projects": {"p1": recent, "plain": recent, "quiet": None, "unknown": recent}}).status_code == 200
    assert set(A.load()["chat"]) == {"p1", "plain", "quiet"}
    assert sorted(run(env)) == ["quiet", "roomless"]
    assert sorted(run(env, 41)) == ["p1", "plain"]


@pytest.mark.parametrize("files", [True, False])
def test_an_old_report_of_the_chat_holds_it(env, pages, files):
    project(env, **({"chat_linked": True} if files else {}))
    report(pages, {"projects": {"p1": None}})
    assert run(env, 40) == []


def test_a_room_the_chat_no_longer_reports_is_gone(env, pages):
    """One old row beside fresh ones holds nothing, whatever its last message was; when all rows are old, the chat is silent: all stay."""
    for pid in ("p1", "quiet", "used"):
        project(env, pid)
    project(env, "files", chat_linked=True)
    env.day(35)
    report(pages, {"projects": {"p1": iso(env.now), "files": iso(env.now), "quiet": None, "used": iso(env.now)}})
    assert run(env, 39) == []                                  # 4 days of silence about everything
    report(pages, {"projects": {"quiet": None, "used": iso(env.now)}})
    assert sorted(run(env)) == ["p1", "quiet"]


def test_without_a_report_only_open_files_hold_it(env):
    project(env, chat_linked=True)
    project(env, "plain")
    assert run(env, 40) == ["plain"]


def test_a_report_of_which_nothing_is_kept_is_in_the_log(env, pages, caplog):
    project(env)
    with caplog.at_level("WARNING", logger=A.log.name):
        report(pages, {"projects": {"p1": None, "elsewhere": None}})
        report(pages, {"projects": {}})
        assert not caplog.records
        assert report(pages, {"projects": {"elsewhere": None, "gone": None}}).json() == {"ok": True}
    assert [r.getMessage() for r in caplog.records] == ["the chat reported 2 projects and none of them is known here: nothing was kept"]


def test_a_report_opens_no_files(env, pages):
    project(env)
    report(pages, {"projects": {"p1": iso(env.now)}})
    assert set(A.load()["chat"]) == {"p1"} and "chat_linked" not in store.get_project("p1")
    assert chat(env, pages).status_code == 404


def test_bad_reports(env, pages):
    assert report(pages, {"projects": {}}, key="x" * 40).status_code == 401
    for body in ({}, {"projects": []}, {"projects": {"p1": "yesterday"}}, {"projects": {"p1": 5}}, {"projects": {}, "more": 1},
                 {"projects": {f"p{i}": None for i in range(201)}}):
        assert report(pages, body).status_code == 422


def test_the_report_to_the_owner_has_one_line(env, monkeypatch):
    from motor_ai_sim.owner_report import sources
    project(env)
    visit()
    run(env, 30)
    env.day(45)
    visit()
    at = env.now.timestamp()
    blocks = [b for b in sources._fmt_projects(at - 60, at + 60) if b.title == "Back from the archive"]
    assert [ln.text for b in blocks for ln in b.lines] == ["Customer opened Title p1 again after 45 days"]
    assert not [b for b in sources._fmt_projects(at + 60, at + 90) if b.title == "Back from the archive"]
