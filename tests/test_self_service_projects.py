"""Self-service projects (owner 2026-10-30): any signed-in account opens its own development project.

Pins: who may create, the generated id, the owner role, the per-account limit, staff access without a grant, the platform-agreement
gate (428) and the owner-report line.  No solver, no network: the project store lives in tmp_path.
"""
from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from motor_ai_sim import auth, platform_agreement as PA, users
from motor_ai_sim.development import access, self_service, store
from motor_ai_sim.development.routes import router

CUSTOMER = "gonzalo@drone.example"
OTHER = "other@drone.example"
ENGINEER = "eng@example.test"
ADMIN = "admin@example.test"


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("MOTRES_PROJECTS_ROOT", str(tmp_path / "projects"))
    monkeypatch.setenv("MOTRES_LEGAL_ROOT", str(tmp_path / "legal"))
    monkeypatch.setenv("MOTRES_DIRECTORY_ROOT", str(tmp_path / "directory"))
    monkeypatch.setattr(users, "_USERS_FILE", tmp_path / "users.json")      # the limit overrides live next to it
    monkeypatch.delenv("PLATFORM_AGREEMENT_DISABLED", raising=False)
    PA._CACHE.update(sig=None, rows=[])
    people = {
        "t-customer": {"email": CUSTOMER, "role": "user"},
        "t-other": {"email": OTHER, "role": "user"},
        "t-eng": {"email": ENGINEER, "role": "engineer"},
        "t-admin": {"email": ADMIN, "role": "admin"},
    }
    monkeypatch.setattr(auth, "resolve_user", lambda header: dict(people[str(header or "").replace("Bearer ", "")]) if str(header or "").replace("Bearer ", "") in people else None)
    # accounts as the user store holds them: the staff rule reads the ENABLED ACCOUNT's own role, not the role a caller claims
    # (e27982d74, 2026-11-24)
    roles = {p["email"]: p["role"] for p in people.values()}
    monkeypatch.setattr(users, "get_user", lambda email: {"email_verified": True, "name": "Gonzalo",
                                                          "role": roles.get(str(email or "").strip().lower(), "user")})
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app, raise_server_exceptions=False)

    def call(who, method, path, **kw):
        return client.request(method, path, headers={"Authorization": f"Bearer {who}"}, **kw)
    return call


def _create(api, who="t-customer", **body):
    return api(who, "POST", "/api/projects", json={"title": "7-inch high-pitch prop motor", **body})


def test_a_plain_user_creates_a_project_and_is_its_owner(api):
    r = _create(api, customer_org="Drone Co")
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["id"].startswith("project-") and out["status"] == "spec"
    assert out["title"] == self_service.NEW_PROJECT_TITLE        # we name it, not the customer
    assert out["can_edit_spec"] is True                          # the owner fills the requirements
    stored = store.get_project(out["id"])
    assert stored["members"] == [{"email": CUSTOMER, "role": "owner"}]
    assert stored["owner_engineer"] == ""                       # nobody in charge yet: staff pick it up
    assert store.membership_projects(CUSTOMER) == [out["id"]]
    assert access.membership(CUSTOMER, stored) == "owner"
    draft = store.load_json(out["id"], "draft.json", None)
    assert draft["revision"] == 0 and draft["draft"]["fields"] == {}


def test_a_customer_cannot_choose_members_status_or_engineer(api):
    r = _create(api, id="chosen-id", status="production", owner_engineer=ENGINEER,
                members=[{"email": ENGINEER, "role": "owner"}])
    assert r.status_code == 200
    project = store.get_project(r.json()["id"])
    assert project["id"].startswith("project-") and project["id"] != "chosen-id"   # generated, not taken from the body
    assert project["status"] == "spec" and project["owner_engineer"] == ""
    assert project["members"] == [{"email": CUSTOMER, "role": "owner"}]


def test_ids_are_unique_and_a_customers_words_are_not_in_them(api):
    from motor_ai_sim.development import project_limits
    project_limits.set_override(CUSTOMER, "unlimited")                # the default of 2 would stop the third
    ids = [_create(api, title="Gonzalo motor!").json()["id"] for _ in range(3)]
    assert len(set(ids)) == 3 and all(store.valid_id(i) and "gonzalo" not in i for i in ids)
    zh = _create(api, who="t-other", title="七寸高螺距电机").json()["id"]
    assert store.valid_id(zh) and zh.startswith("project-")
    assert self_service.slug_from_title("  Ünïcode — Motor / 7\" ") == "unicode-motor-7"
    assert len(self_service.slug_from_title("x" * 200)) <= 48


def test_a_customer_needs_no_title_and_staff_still_do(api):
    assert api("t-customer", "POST", "/api/projects", json={}).status_code == 200
    assert api("t-admin", "POST", "/api/projects", json={"id": "x-1", "title": "   "}).status_code == 422


def test_unsigned_request_is_refused(api):
    r = api("nobody", "POST", "/api/projects", json={"title": "x"})
    assert r.status_code in (401, 403)


def test_per_account_limit_of_open_projects(api):
    assert self_service.MAX_OPEN_OWNED_PROJECTS == 2                  # the owner's default 2026-10-30
    for n in range(self_service.MAX_OPEN_OWNED_PROJECTS):
        assert _create(api, title=f"Motor {n}").status_code == 200
    blocked = _create(api, title="One too many")
    assert blocked.status_code == 429
    detail = blocked.json()["detail"]
    assert detail["code"] == self_service.LIMIT_CODE and detail["limit"] == self_service.MAX_OPEN_OWNED_PROJECTS
    # the limit is per account
    assert _create(api, who="t-other", title="Mine").status_code == 200
    # closing a project frees a place
    first = store.membership_projects(CUSTOMER)[0]
    store.mutate_project(first, lambda d: d.update(status="closed"))
    assert _create(api, title="After closing").status_code == 200


def test_projects_the_account_does_not_own_do_not_count(api):
    for n in range(self_service.MAX_OPEN_OWNED_PROJECTS):
        store.create_project({"id": f"staff-{n}", "title": "S", "customer_org": "", "status": "spec", "created_at": "t",
                              "updated_at": "t", "owner_engineer": ENGINEER, "linked_motors": [], "notes": "",
                              "pending_invites": [],
                              "members": [{"email": ENGINEER, "role": "owner"}, {"email": CUSTOMER, "role": "customer"}]})
    assert self_service.open_owned_count(CUSTOMER) == 0
    assert _create(api).status_code == 200


def test_staff_keep_their_own_way_and_are_not_limited(api):
    r = _create(api, who="t-eng", id="named-by-staff", customer_org="Acme",
                members=[{"email": CUSTOMER, "role": "owner"}])
    assert r.status_code == 200 and r.json()["id"] == "named-by-staff"
    assert store.get_project("named-by-staff")["members"] == [{"email": CUSTOMER, "role": "owner"}]
    assert store.get_project("named-by-staff")["owner_engineer"] == ENGINEER
    assert _create(api, who="t-eng", id="named-by-staff").status_code == 409          # a named id that exists is a conflict
    assert _create(api, who="t-eng", id="Bad Id").status_code == 422
    for n in range(self_service.MAX_OPEN_OWNED_PROJECTS + 1):
        assert _create(api, who="t-admin", title=f"Staff {n}").status_code == 200


def test_staff_see_and_edit_a_customers_project_without_any_grant(api):
    pid = _create(api).json()["id"]
    for who in ("t-eng", "t-admin"):
        assert api(who, "GET", f"/api/projects/{pid}").status_code == 200
        listed = api(who, "GET", "/api/projects").json()["projects"]
        assert pid in [p["id"] for p in listed]
        assert api(who, "PATCH", f"/api/projects/{pid}", json={"owner_engineer": ENGINEER, "status": "design"}).status_code == 200
    # another customer sees nothing of it
    assert api("t-other", "GET", f"/api/projects/{pid}").status_code == 404
    assert pid not in [p["id"] for p in api("t-other", "GET", "/api/projects").json()["projects"]]


def test_a_customer_owner_never_sets_a_commercial_status(api):
    """Owner 2026-11-06: the stage of a project is MOTRES staff's to move.  A customer owner changes no stage; he may only close
    a project of his own that is still in an engineering stage (the limit says "close one to open another")."""
    pid = _create(api).json()["id"]
    patch = lambda who, status: api(who, "PATCH", f"/api/projects/{pid}", json={"status": status})
    for status in ("quote", "prototype", "production"):
        r = patch("t-customer", status)
        assert r.status_code == 403, (status, r.text)
        assert store.get_project(pid)["status"] == "spec"
    for status in ("design", "simulation"):
        assert patch("t-customer", status).status_code == 403, status
    assert store.get_project(pid)["status"] == "spec"
    assert patch("t-customer", "spec").status_code == 200            # the stage it already has: nothing to change
    # staff move it to the commercial stage; from there the customer changes nothing (not back, not closed)
    assert patch("t-eng", "quote").status_code == 200
    for status in ("spec", "design", "prototype", "closed"):
        assert patch("t-customer", status).status_code == 403, status
    assert store.get_project(pid)["status"] == "quote"
    assert patch("t-admin", "production").status_code == 200
    assert patch("t-admin", "spec").status_code == 200
    # closing his own pre-commercial project works; reopening it is staff's
    assert patch("t-customer", "closed").status_code == 200
    assert patch("t-customer", "spec").status_code == 403
    assert patch("t-admin", "spec").status_code == 200
    assert patch("t-customer", "unknown").status_code == 403


def test_the_owner_fills_the_specification_and_others_cannot(api):
    pid = _create(api).json()["id"]
    spec = api("t-customer", "GET", f"/api/projects/{pid}/spec").json()
    saved = api("t-customer", "PUT", f"/api/projects/{pid}/spec",
                json={"draft": {**spec["draft"], "fields": {"1_1": "7-inch high-pitch propeller"}}, "revision": spec["revision"], "schema_version": 2})
    assert saved.status_code == 200, saved.text
    assert api("t-other", "PUT", f"/api/projects/{pid}/spec", json={"draft": spec["draft"], "revision": 1, "schema_version": 2}).status_code == 404


def test_the_agreement_gate_still_answers_428_until_accepted(api, tmp_path, monkeypatch):
    d = tmp_path / "legal" / "platform_agreement" / "v3-final"
    d.mkdir(parents=True)
    (d / "platform_agreement_en.md").write_text("# Agreement\n\nSigned by {{signatory}}.\n", encoding="utf-8")
    (d / "platform_agreement_zh-CN.md").write_text("# 协议\n\n签署人 {{signatory}}。\n", encoding="utf-8")
    (tmp_path / "legal" / "platform_agreement" / "current.txt").write_text("v3-final\n", encoding="utf-8")
    PA._CACHE.update(sig=None, rows=[])
    assert PA.enforced() is True
    blocked = _create(api)
    assert blocked.status_code == 428 and blocked.json()["detail"]["code"] == "agreement_required"
    assert store.list_projects() == []
    # staff are exempt
    assert _create(api, who="t-eng", id="staff-one").status_code == 200


def test_the_owner_report_names_a_self_service_project():
    from motor_ai_sim.owner_report import sources
    own = sources._project_audit_text({"action": "create", "entity": "project", "entity_id": "p", "details": {"self_service": True}})
    staff = sources._project_audit_text({"action": "create", "entity": "project", "entity_id": "p", "details": {}})
    assert own[0] == "project created by the customer (self-service)" and staff[0] == "project created"


def test_internal_notes_are_staffs_in_both_directions(api):
    """Owner 2026-11-06: a customer who creates a project is its OWNER, but the internal notes are MOTRES staff's: the customer neither
    reads them (detail, list, and the answer to his own PATCH) nor writes them; staff keep both."""
    pid = _create(api).json()["id"]
    assert api("t-eng", "PATCH", f"/api/projects/{pid}", json={"notes": "wiring looks risky"}).status_code == 200
    for who, sees in (("t-customer", False), ("t-eng", True), ("t-admin", True)):
        detail = api(who, "GET", f"/api/projects/{pid}").json()
        listed = next(p for p in api(who, "GET", "/api/projects").json()["projects"] if p["id"] == pid)
        assert ("notes" in detail) is sees and ("notes" in listed) is sees, who
        assert sees or "wiring looks risky" not in json.dumps([detail, listed])
    denied = api("t-customer", "PATCH", f"/api/projects/{pid}", json={"notes": "my note"})
    assert denied.status_code == 403
    assert store.get_project(pid)["notes"] == "wiring looks risky"
    ok = api("t-customer", "PATCH", f"/api/projects/{pid}", json={"customer_org": "Acme"})
    assert ok.status_code == 200 and "notes" not in ok.json()
    assert api("t-admin", "PATCH", f"/api/projects/{pid}", json={"notes": "second"}).json()["notes"] == "second"


def test_the_project_status_is_read_only_for_a_customer_and_staff_keep_it(api):
    pid = _create(api).json()["id"]
    for status in ("design", "simulation", "quote", "no-such-stage"):
        assert api("t-customer", "PATCH", f"/api/projects/{pid}", json={"status": status}).status_code == 403, status
    assert store.get_project(pid)["status"] == "spec"
    assert api("t-eng", "PATCH", f"/api/projects/{pid}", json={"status": "simulation"}).json()["status"] == "simulation"
    assert api("t-admin", "PATCH", f"/api/projects/{pid}", json={"status": "spec"}).json()["status"] == "spec"


def test_we_name_a_customers_project_from_its_specification(api):
    project = _create(api, title="demo").json()
    assert project["title"] == self_service.NEW_PROJECT_TITLE and project["id"].startswith("project-")
    draft = {"fields": {"1_1": {"value": "Vehicle traction"}, "1_2": {"value": "Motor with regeneration"},
                        "1_4": {"value": {"torque_Nm": 100, "speed_rpm": 1500}}}}
    assert self_service.spec_title(draft) == "Vehicle traction motor, 100 N·m, 1500 rpm"
    self_service.refresh_title(project["id"], draft)
    assert store.get_project(project["id"])["title"] == "Vehicle traction motor, 100 N·m, 1500 rpm"


def test_the_name_says_generator_and_uses_the_first_point_and_waits_for_data():
    points = {"fields": {"1_1": {"value": "Hydrofoil"}, "1_2": {"value": "Generator"},
                         "key_points": {"value": [{"torque_Nm": 159, "speed_rpm": 3000}]}}}
    assert self_service.spec_title(points) == "Hydrofoil generator, 159 N·m, 3000 rpm"
    assert self_service.spec_title({"fields": {"1_1": {"value": "Pump motor"}, "1_2": {"value": "Motor, one direction"}}}) == "Pump motor"
    assert self_service.spec_title({"fields": {}}) == ""
    # owner rule: dimensional values to 0.1 in the title (a typed 21.0085 N·m read "21.0085 N·m")
    odd = {"fields": {"1_1": {"value": "Marine propulsion"}, "1_2": {"value": "Motor"},
                      "1_4": {"value": {"torque_Nm": 21.0085, "speed_rpm": 1499.96}, "status": "filled"}}}
    assert self_service.spec_title(odd) == "Marine propulsion motor, 21 N·m, 1500 rpm"


def test_only_staff_rename_and_their_name_stays(api):
    pid = _create(api).json()["id"]
    assert api("t-customer", "PATCH", f"/api/projects/{pid}", json={"title": "Mine"}).status_code == 403
    assert api("t-admin", "PATCH", f"/api/projects/{pid}", json={"title": "Staff name"}).json()["title"] == "Staff name"
    self_service.refresh_title(pid, {"fields": {"1_1": {"value": "Pump"}}})
    assert store.get_project(pid)["title"] == "Staff name"


def test_the_name_says_what_the_key_points_say_now_not_the_point_that_was_removed(api):
    stale = {"value": {"torque_Nm": 100, "speed_rpm": 1500}, "status": "filled"}       # 1_4 keeps its value while no usable point is left
    base = {"1_1": {"value": "Pump"}, "1_2": {"value": "Motor, one direction"}, "1_4": stale}
    row = {"row_id": "a", "name": "Peak", "torque_Nm": 200, "speed_rpm": 3000, "duration_s": None}
    assert self_service.spec_title({"fields": {**base, "key_points": {"value": [row], "status": "filled"}}}) == "Pump motor, 200 N·m, 3000 rpm"
    assert self_service.spec_title({"fields": {**base, "key_points": {"value": [], "status": "missing"}}}) == "Pump motor"
    assert self_service.spec_title({"fields": {**base, "key_points": {"value": [row], "status": "not_known_yet"}}}) == "Pump motor"
    # the continuous point of several, the same one the rest of the system reads
    peak = {**row, "duration_s": 30}
    cont = {"row_id": "b", "name": "Continuous", "torque_Nm": 80, "speed_rpm": 2500, "duration_s": "continuous"}
    assert self_service.spec_title({"fields": {**base, "key_points": {"value": [peak, cont], "status": "filled"}}}) == "Pump motor, 80 N·m, 2500 rpm"
    # no key points stored: the old answer still names it, unless it was taken back
    assert self_service.spec_title({"fields": base}) == "Pump motor, 100 N·m, 1500 rpm"
    assert self_service.spec_title({"fields": {**base, "1_4": {**stale, "status": "not_known_yet"}}}) == "Pump motor"
    # nothing left to name it after: back to the first name, the removed point never stays
    pid = _create(api).json()["id"]
    self_service.refresh_title(pid, {"fields": {"1_4": stale}})
    assert store.get_project(pid)["title"] == "100 N·m, 1500 rpm"
    self_service.refresh_title(pid, {"fields": {"1_4": stale, "key_points": {"value": [], "status": "missing"}}})
    assert store.get_project(pid)["title"] == self_service.NEW_PROJECT_TITLE
