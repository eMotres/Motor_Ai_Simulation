"""Productions that are not catalog motors, linked to a project by hand (owner 2026-12-14: the thrust stand - one project, four
productions: the stand, the control unit, two meters).

Pinned: link / unlink rights (project editor AND admin or the production's owner / engineer), a motor production refused (it
belongs to the project of its motor), one project per production, the project's productions list and the derived viewer
access follow the link (our staff only since 2026-12-15: a customer gets no entry), the registry and the Overview count it.  Motor
links behave as before."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

ADMIN = "admin@example.com"
PROD_ENG = "prod-eng@example.com"          # engineer member of the board production
CUSTOMER = "customer@example.com"          # project customer, NDA signed
PROJ_ENG = "proj-eng@example.com"          # staff account, project engineer, not a production member
STAND, OTHER = "stand-project", "other-project"
BOARD, ASM, MOTOR = ("Thrust stand", "R09"), ("Thrust stand", "Stand S1"), ("Demo die", "M1")


def _base(p):
    return f"/api/production/{p[0]}/{p[1]}"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    from motor_ai_sim import auth, users as U
    from motor_ai_sim.api import app
    from motor_ai_sim.development import store as DS

    monkeypatch.setenv("MOTRES_PRODUCTION_ROOT", str(tmp_path / "production"))
    monkeypatch.setenv("MOTRES_MOTOR_TESTS_ROOT", str(tmp_path / "motor_tests"))
    monkeypatch.setenv("MOTRES_PROJECTS_ROOT", str(tmp_path / "projects"))
    (tmp_path / "projects").mkdir()
    monkeypatch.setattr(U, "_USERS_FILE", tmp_path / "users.json")
    monkeypatch.setenv("AUTH_SECRET", "test-secret-linked-productions-1234")
    monkeypatch.delenv("CATALOG_GRANT_ALL_REGISTERED", raising=False)
    monkeypatch.setattr(auth, "_ADMIN_EMAILS", {ADMIN})
    monkeypatch.setattr(auth, "AUTH_ENFORCE", False)
    monkeypatch.setenv("ADMIN_AUDIT_FILE", str(tmp_path / "admin_audit.jsonl"))
    U.create_user(ADMIN, "password-admin", role="admin", name="Admin")
    U.create_user(PROD_ENG, "password-peng", role="engineer", name="Prod engineer")
    U.create_user(CUSTOMER, "password-cust", role="user", name="Customer")
    U.create_user(PROJ_ENG, "password-proj", role="engineer", name="Project engineer")
    U.set_nda(CUSTOMER, True, "2026-10-01", by=ADMIN)
    client = TestClient(app)
    h = {e: {"Authorization": f"Bearer {U.issue_token(e)}"} for e in (ADMIN, PROD_ENG, CUSTOMER, PROJ_ENG)}
    for (die, cfg), ptype in ((BOARD, "electronics"), (ASM, "assembly"), (MOTOR, "motor")):
        r = client.post(f"/api/admin/production/{die}/{cfg}", headers=h[ADMIN], json={
            "title": {"en": cfg, "zh": cfg, "src_lang": "en", "status": {"en": "confirmed", "zh": "confirmed"}},
            "order_quantity": 1, "product_type": ptype, "members": [{"email": PROD_ENG, "role": "engineer"}]})
        assert r.status_code == 200, r.text
    for pid in (STAND, OTHER):
        DS.create_project({"id": pid, "title": pid, "members": [{"email": CUSTOMER, "role": "customer"},
                                                                 {"email": PROJ_ENG, "role": "engineer"}], "linked_motors": []})
    return client, h


def _link(client, h, who, pid, prod):
    return client.post(f"/api/projects/{pid}/productions/link", headers=h[who], json={"die": prod[0], "config": prod[1]})


def test_link_lists_the_production_and_gives_the_project_viewer_access(env):
    client, h = env
    assert client.get(_base(BOARD) + "/access", headers=h[CUSTOMER]).json().get("access") != "member"
    linkable = client.get(f"/api/projects/{STAND}/productions/linkable", headers=h[ADMIN]).json()["productions"]
    assert {(x["die"], x["config"]) for x in linkable} == {BOARD, ASM}           # never a motor production
    assert _link(client, h, ADMIN, STAND, BOARD).status_code == 200
    rows = client.get(f"/api/projects/{STAND}/productions", headers=h[PROJ_ENG]).json()["productions"]
    board = next(r for r in rows if (r["die"], r["config"]) == BOARD)
    assert board["linked_via"] == "production" and board["access"] == "project" and board["role"] == "viewer"
    acc = client.get(_base(BOARD) + "/access", headers=h[PROJ_ENG]).json()
    assert acc.get("access") == "member" and acc.get("role") == "viewer"
    # the customer side: no entry and no access (owner 2026-12-15: the customer sees only the timeline)
    assert client.get(f"/api/projects/{STAND}/productions", headers=h[CUSTOMER]).json()["productions"] == []
    assert client.get(_base(BOARD) + "/access", headers=h[CUSTOMER]).json().get("access") == "none"
    linkable = client.get(f"/api/projects/{STAND}/productions/linkable", headers=h[ADMIN]).json()["productions"]
    assert BOARD not in {(x["die"], x["config"]) for x in linkable}


def test_refusals(env):
    client, h = env
    assert _link(client, h, ADMIN, STAND, MOTOR).status_code == 422
    assert _link(client, h, ADMIN, STAND, ("Thrust stand", "nope")).status_code == 404
    assert _link(client, h, PROJ_ENG, STAND, BOARD).status_code == 403               # project editor, not on the production
    assert _link(client, h, CUSTOMER, STAND, BOARD).status_code == 403               # not a project editor
    assert _link(client, h, ADMIN, STAND, BOARD).status_code == 200
    assert _link(client, h, ADMIN, OTHER, BOARD).status_code == 409                  # one project per production
    assert _link(client, h, ADMIN, STAND, BOARD).status_code == 200                  # again: idempotent
    from motor_ai_sim.development import store as DS
    assert len(DS.get_project(STAND)["linked_productions"]) == 1


def test_unlink_removes_the_entry_and_the_access(env):
    client, h = env
    assert _link(client, h, ADMIN, STAND, BOARD).status_code == 200
    url = f"/api/projects/{STAND}/productions/link?die={BOARD[0]}&config={BOARD[1]}"
    assert client.delete(url, headers=h[CUSTOMER]).status_code == 403
    assert client.delete(url, headers=h[ADMIN]).status_code == 200
    assert client.delete(url, headers=h[ADMIN]).status_code == 404
    rows = client.get(f"/api/projects/{STAND}/productions", headers=h[ADMIN]).json()["productions"]
    assert BOARD not in {(r["die"], r["config"]) for r in rows}
    assert client.get(_base(BOARD) + "/access", headers=h[CUSTOMER]).json().get("access") != "member"
    from motor_ai_sim.development import store as DS
    audit = (DS.path_for(STAND) / "audit.jsonl").read_text(encoding="utf-8")
    assert '"production.link"' in audit and '"production.unlink"' in audit


def test_registry_and_overview_count_the_link():
    from motor_ai_sim import object_registry as OR
    from motor_ai_sim.routes import overview as OV
    prods = [{"die": "Thrust stand", "config": "R09", "status": "active", "product_type": "electronics"},
             {"die": "Thrust stand", "config": "Stand S1", "status": "active", "product_type": "assembly"}]
    projects = [{"id": "p1", "title": "Thrust stand", "status": "design", "linked_motors": [],
                 "linked_productions": [{"die": "Thrust stand", "config": "R09", "status": "current"},
                                        {"die": "Thrust stand", "config": "Stand S1", "status": "current"}]}]
    doc: dict = {}
    OR.plan(doc, {}, projects, prods)
    assert len([l for l in doc["links"].values() if l["kind"] == "project_item"]) == 2
    assert not [r for r in doc["review"] if r.get("code") in ("link_to_missing_motor", "production_without_item")]
    ans = OV.build(projects, prods, doc, {}, has_results=lambda *_a: False)
    assert [p["id"] for p in ans["items"]["Thrust stand/R09"]["projects"]] == ["p1"]
    assert "p1" not in ans["no_item_yet"]
    assert not [r for r in ans["review"] if r.get("code") == "project_without_item"]
