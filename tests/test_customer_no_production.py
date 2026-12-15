"""Customers see only the project timeline, never the production (owner 2026-12-15: the customer must not see the production at all, only
the timeline, then «тоесть все этапы и готовность»; earlier rule 2026-10-28 «клиент видит только таймлайн»).

Pinned: a project member who is not our staff - the customer as project "owner", his people as project "engineer", a project
"customer" - gets no derived production access: no entry in the project's productions, nothing in the production list, 404 on every
GET route of the production, the motor specification, the checklist and the bench tests of the linked motor (direct file links
included), and no project-side tests by the project role.  The project timeline keeps every stage and the readiness % read from the
production, without a part, a supplier, a price or the production's die / config.  Staff is decided by the GLOBAL account
(``development.access._staff_account``); our staff in the project, real production members (owner / engineer / oem behind the NDA
gate) and global admins are unchanged.  A production linked by hand (``linked_productions``) follows the same rule."""
from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from motor_ai_sim.motor_tests import model_source
from motor_ai_sim.motor_tests import store as MTS

ADMIN = "admin@example.com"
STAFF = "staff@example.com"                # our engineer (global role engineer), project engineer, not a production member
PROD_ENG = "prod-eng@example.com"          # production engineer member (ours)
OEM = "oem@example.com"                    # the factory: production oem member, NDA signed
OEM_NO_NDA = "oem2@example.com"            # production oem member, no NDA
OEM_IN_PROJECT = "oem3@example.com"        # factory account, NDA signed, also a project member; NOT on the production
CUST_OWNER = "owner@example.com"           # the customer: project owner, NDA signed
CUST_ENG = "cust-eng@example.com"          # the customer's colleague: project engineer, NDA signed
CUST_VIEW = "viewer@example.com"           # project customer, NDA signed
CUSTOMER_SIDE = (CUST_OWNER, CUST_ENG, CUST_VIEW, OEM_IN_PROJECT)
DIE, MOTOR, BOARD = "Demo die", "M1", ("Thrust stand", "R09")
PROJECT = "customer-project"
FORBIDDEN_WORDS = ("supplier", "price", "part", "bom", "cost", "po_number")


def _empty_model(die, config):
    return {"available": False, "duties": [], "noload": [], "r_ref": None, "l_ref": None, "l_stator_only": None,
            "magnet": {"points": []}, "mass_kg": None, "mech": None, "connection": "star", "has_bearings": False}


@pytest.fixture()
def env(tmp_path, monkeypatch):
    from motor_ai_sim import auth, users as U
    from motor_ai_sim.api import app
    from motor_ai_sim.development import motors, store as DS
    from motor_ai_sim.development import timeline_routes as TR
    from motor_ai_sim.production import store as PS

    monkeypatch.setenv("MOTRES_PRODUCTION_ROOT", str(tmp_path / "production"))
    monkeypatch.setenv("MOTRES_MOTOR_TESTS_ROOT", str(tmp_path / "motor_tests"))
    monkeypatch.setenv("MOTRES_PROJECTS_ROOT", str(tmp_path / "projects"))
    (tmp_path / "projects").mkdir()
    monkeypatch.setattr(U, "_USERS_FILE", tmp_path / "users.json")
    monkeypatch.setenv("AUTH_SECRET", "test-secret-customer-no-production-1234")
    monkeypatch.delenv("CATALOG_GRANT_ALL_REGISTERED", raising=False)
    monkeypatch.setattr(auth, "_ADMIN_EMAILS", {ADMIN})
    monkeypatch.setattr(auth, "AUTH_ENFORCE", False)
    monkeypatch.setenv("ADMIN_AUDIT_FILE", str(tmp_path / "admin_audit.jsonl"))
    monkeypatch.setattr(model_source, "collect", _empty_model)
    monkeypatch.setattr(TR, "_today", lambda: "2026-11-03")
    U.create_user(ADMIN, "password-admin", role="admin", name="Admin")
    U.create_user(STAFF, "password-staff", role="engineer", name="Staff engineer")
    U.create_user(PROD_ENG, "password-peng", role="engineer", name="Prod engineer")
    for e, name in ((OEM, "Factory"), (OEM_NO_NDA, "Factory 2"), (OEM_IN_PROJECT, "Factory 3")):
        U.create_user(e, "password-" + name[-1], role="oem", name=name)
    for e, name in ((CUST_OWNER, "Customer owner"), (CUST_ENG, "Customer engineer"), (CUST_VIEW, "Customer viewer")):
        U.create_user(e, "password-cust-" + name[-1], role="user", name=name)
    for e in (OEM, OEM_IN_PROJECT, CUST_OWNER, CUST_ENG, CUST_VIEW):
        U.set_nda(e, True, "2026-10-01", by=ADMIN)
    client = TestClient(app)
    U.create_user("stranger@example.com", "password-stranger", role="user", name="Stranger")
    everyone = (ADMIN, STAFF, PROD_ENG, OEM, OEM_NO_NDA, "stranger@example.com") + CUSTOMER_SIDE
    h = {e: {"Authorization": f"Bearer {U.issue_token(e)}"} for e in everyone}
    h["stranger"] = h["stranger@example.com"]
    for (die, cfg), ptype in (((DIE, MOTOR), "motor"), (BOARD, "electronics")):
        r = client.post(f"/api/admin/production/{die}/{cfg}", headers=h[ADMIN], json={
            "title": {"en": "Customer motor", "zh": "客户电机", "src_lang": "en", "status": {"en": "confirmed", "zh": "confirmed"}},
            "order_quantity": 2, "product_type": ptype,
            "members": [{"email": PROD_ENG, "role": "engineer"}, {"email": OEM, "role": "oem"}, {"email": OEM_NO_NDA, "role": "oem"}]})
        assert r.status_code == 200, r.text
    DS.create_project({"id": PROJECT, "title": "Customer project", "members": [
        {"email": CUST_OWNER, "role": "owner"}, {"email": CUST_ENG, "role": "engineer"}, {"email": CUST_VIEW, "role": "customer"},
        {"email": STAFF, "role": "engineer"}, {"email": OEM_IN_PROJECT, "role": "engineer"}],
        "linked_motors": [{"die": DIE, "config": MOTOR, "status": "current"}]})
    DS.save_index({"motors": {motors._key(DIE, MOTOR): {"project_id": PROJECT, "die": DIE, "config": MOTOR}}})
    assert client.post(f"/api/projects/{PROJECT}/productions/link", headers=h[ADMIN],
                       json={"die": BOARD[0], "config": BOARD[1]}).status_code == 200

    base = f"/api/production/{DIE}/{MOTOR}"
    up = client.post(base + "/documents", headers=h[PROD_ENG], files={"file": ("drawing.pdf", b"%PDF-1.4 x", "application/pdf")})
    assert up.status_code == 200, up.text
    thread = client.post(base + "/threads", headers=h[PROD_ENG], json={}).json()
    assert client.patch(base + f"/threads/{thread['id']}", headers=h[PROD_ENG], json={"customer_visible": True}).status_code == 200
    MTS.mutate(DIE, MOTOR, lambda d: (d["tests"].append({"id": "test_a", "kind": "parameters", "date": "2026-01-15"}),
                                      d["settings"].update(tests_visible_to_customer=False)))
    # the procurement the timeline reads: motor 2 of 4 parts received, tooling 1 of 1
    PS.save_file(DIE, MOTOR, "parts.json", {"parts": [{"id": p, "name": {"en": "secret part " + p, "zh": ""}}
                                                      for p in ("p1", "p2", "p3", "p4", "t1")]})
    PS.save_file(DIE, MOTOR, "bom.json", {"rows": [{"part_id": p, "qty_per_motor": 1} for p in ("p1", "p2", "p3", "p4")]})
    PS.save_file(DIE, MOTOR, "bom_tooling.json", {"rows": [{"part_id": "t1", "qty_per_motor": 1}]})
    PS.save_file(DIE, MOTOR, "procurement.json", {"rows": [{"supplier": "Secret Supplier Ltd", "po_number": "PO-1", **r} for r in (
        {"part_id": "p1", "qty_received": 2, "received_on": "2026-11-01"},
        {"part_id": "p2", "qty_received": 2, "received_on": "2026-11-02"},
        {"part_id": "p3", "due_on": "2026-11-30"}, {"part_id": "p4", "due_on": "2026-11-30"},
        {"part_id": "t1", "qty_received": 1, "received_on": "2026-10-30"})]})
    weeks = {"tooling": 4, "motor": 8, "free_run": 1, "dyno": 2, "shipping": 1}
    r = client.put(f"/api/admin/projects/{PROJECT}/timeline", headers=h[ADMIN], json={
        "revision": 0, "production": None,
        "iterations": [{"start_date": "2026-10-12", "lanes": {k: {"plan_weeks": w} for k, w in weeks.items()}}]})
    assert r.status_code == 200, r.text
    return {"client": client, "h": h, "app": app, "file_id": up.json()["file_id"], "thread_id": thread["id"], "DS": DS}


def _get_routes(app, prefix):
    """Every GET route under ``prefix`` (``/api/production/{die}/{config}`` ...), with the path parameters filled."""
    out = []
    for route in app.routes:
        path = getattr(route, "path", "")
        if "GET" in (getattr(route, "methods", None) or ()) and path.startswith(prefix):
            out.append(path)
    return sorted(set(out))


def _fill(path, env, die, config):
    fill = {"die": die, "config": config, "file_id": env["file_id"], "thread_id": env["thread_id"], "test_id": "test_a"}
    return re.sub(r"\{(\w+)(?::\w+)?\}", lambda m: fill.get(m.group(1), "1"), path)


def test_the_customer_side_gets_no_production_route_at_all(env):
    c, h, app = env["client"], env["h"], env["app"]
    routes = _get_routes(app, "/api/production/{die}/{config}") + _get_routes(app, "/api/motor-tests/{die}/{config}")
    assert len(routes) > 30                                    # the production module, its spec / checklist / orders and the tests
    for die, config in ((DIE, MOTOR), BOARD):
        for path in routes:
            url = _fill(path, env, die, config)
            if path.endswith("/access"):
                continue                                       # answered below: "none", the same as for a stranger
            stranger = c.get(url, headers=h["stranger"]).status_code
            for who in CUSTOMER_SIDE:
                code = c.get(url, headers=h[who]).status_code
                # 404, or the path validation a stranger gets too (it runs before any access check and says nothing)
                assert code == 404 or (code == 422 and stranger == 422), (who, url, code)
        for who in CUSTOMER_SIDE:
            assert c.get(f"/api/production/{die}/{config}/access", headers=h[who]).json()["access"] == "none"
    for who in CUSTOMER_SIDE:
        assert c.get("/api/production", headers=h[who]).json()["productions"] == []
        rows = c.get(f"/api/projects/{PROJECT}/productions", headers=h[who])
        assert rows.status_code == 200 and rows.json() == {"productions": []}       # no entry, not even a name
        assert c.get(f"/api/production/{DIE}/{MOTOR}/files/{env['file_id']}", headers=h[who]).status_code == 404


def test_the_customer_side_cannot_unlink_or_write(env):
    c, h = env["client"], env["h"]
    url = f"/api/projects/{PROJECT}/productions/link?die={BOARD[0]}&config={BOARD[1]}"
    assert c.delete(url, headers=h[CUST_OWNER]).status_code == 404                 # a project editor, but not our staff
    assert c.delete(url, headers=h[CUST_VIEW]).status_code == 403                  # not a project editor at all
    base = f"/api/production/{DIE}/{MOTOR}"
    for who in CUSTOMER_SIDE:
        assert c.post(base + "/threads", headers=h[who], json={}).status_code == 404
        assert c.post(f"/api/motor-tests/{DIE}/{MOTOR}/tests", headers=h[who], json={"kind": "parameters"}).status_code == 404
    from motor_ai_sim.development import store as DS
    assert len(DS.get_project(PROJECT)["linked_productions"]) == 1


def test_project_side_tests_follow_the_global_role_not_the_project_role(env):
    c, h = env["client"], env["h"]
    url = f"/api/projects/{PROJECT}/motors/tests"
    for who in (CUST_OWNER, CUST_ENG, CUST_VIEW):
        listed = c.get(url, headers=h[who])
        assert listed.status_code == 200 and not listed.json().get("motors"), (who, listed.text)
        assert c.get(url, headers=h[who], params={"die": DIE, "config": MOTOR}).status_code == 404
    from motor_ai_sim.motor_tests import routes as MR
    from motor_ai_sim import users as U
    for who in (CUST_OWNER, CUST_ENG):                       # the project role owner / engineer no longer makes staff
        assert MR._project_staff(U.get_user(who), "owner" if who == CUST_OWNER else "engineer") is False
    assert MR._project_staff(U.get_user(STAFF), "engineer") is True
    assert MR._project_staff(U.get_user(OEM), "engineer") is False


def test_the_timeline_keeps_every_stage_and_the_readiness(env):
    c, h = env["client"], env["h"]
    for who in (CUST_OWNER, CUST_ENG, CUST_VIEW):
        r = c.get(f"/api/projects/{PROJECT}/timeline", headers=h[who])
        assert r.status_code == 200, (who, r.text)
        view = r.json()
        lanes = {lane["lane"]: lane for lane in view["iterations"][0]["lanes"]}
        assert list(lanes) == ["tooling", "motor", "free_run", "dyno", "shipping"]
        assert lanes["motor"]["readiness_pct"] == 50.0 and lanes["tooling"]["readiness_pct"] == 100.0
        assert lanes["tooling"]["status"] == "done" and lanes["motor"]["status"] == "in_progress"
        text = r.text
        for leak in ("Secret Supplier", "secret part", "PO-1", DIE, '"%s"' % MOTOR, "/api/production", OEM, "drawing.pdf"):
            assert leak not in text, (who, leak)
        keys = set()

        def walk(o):
            if isinstance(o, dict):
                for k, v in o.items():
                    keys.add(k)
                    walk(v)
            elif isinstance(o, list):
                for v in o:
                    walk(v)
        walk(view)
        assert not any(bad in k for k in keys for bad in FORBIDDEN_WORDS) and not keys & {"die", "config", "link", "url"}
        assert view["motor"] == {"en": "Customer motor", "zh": "客户电机"}          # the display name only


def test_staff_production_members_the_factory_and_admins_are_unchanged(env):
    c, h = env["client"], env["h"]
    base = f"/api/production/{DIE}/{MOTOR}"
    # our engineer in the project: the derived read-only viewer, as before
    staff = c.get(base, headers=h[STAFF]).json()
    assert staff["access"] == "project" and staff["members"] == []
    assert [d["name"] for d in c.get(base + "/documents", headers=h[STAFF]).json()["documents"]] == ["drawing.pdf"]
    entry = c.get(f"/api/projects/{PROJECT}/productions", headers=h[STAFF]).json()["productions"]
    assert {(p["die"], p["config"]): p["role"] for p in entry} == {(DIE, MOTOR): "viewer", BOARD: "viewer"}
    # production members and admins
    for who in (PROD_ENG, OEM, ADMIN):
        assert c.get(base, headers=h[who]).status_code == 200, who
        assert c.get(base + "/documents", headers=h[who]).status_code == 200, who
    assert c.get(f"/api/motor-tests/{DIE}/{MOTOR}", headers=h[OEM]).json()["can"]["add"] is True
    # the factory without the NDA: the same 403 as before, the header still readable
    no_nda = c.get(base + "/documents", headers=h[OEM_NO_NDA])
    assert no_nda.status_code == 403 and no_nda.json()["detail"]["code"] == "nda_required"
    adm = c.get(f"/api/projects/{PROJECT}/productions", headers=h[ADMIN]).json()["productions"]
    assert {p["role"] for p in adm} == {"admin"}


def test_a_factory_account_in_the_project_gets_its_production_rights_only_from_the_production(env):
    c, h, DS = env["client"], env["h"], env["DS"]
    base = f"/api/production/{DIE}/{MOTOR}"
    assert c.get(base, headers=h[OEM_IN_PROJECT]).status_code == 404
    # put it on the production: now a real oem member behind its NDA, exactly like the factory
    r = c.put(f"/api/admin/production/{DIE}/{MOTOR}/members", headers=h[ADMIN], json={"members": [
        {"email": PROD_ENG, "role": "engineer"}, {"email": OEM, "role": "oem"}, {"email": OEM_NO_NDA, "role": "oem"},
        {"email": OEM_IN_PROJECT, "role": "oem"}]})
    assert r.status_code == 200, r.text
    assert c.get(base + "/documents", headers=h[OEM_IN_PROJECT]).status_code == 200


def test_the_staff_rule_is_the_global_account(env):
    from motor_ai_sim.production import project_link
    project = env["DS"].get_project(PROJECT)
    assert project_link.viewer_role(STAFF, project) == "engineer"
    for who in CUSTOMER_SIDE + ("nobody@example.com",):
        assert project_link.viewer_role(who, project) is None, who
        assert project_link.viewer_context(who, DIE, MOTOR) is None, who
    assert project_link.viewer_context(STAFF, DIE, MOTOR) == {"project_id": PROJECT, "project_role": "engineer"}
