"""The take over the REAL stack (tokens -> middleware -> routes): while the holder has changed the die file AND the stored results in his take, another account and a
project page that shows the linked motor read the catalogue exactly as before; the holder, with his take id, reads his own copy; the save then makes it the catalogue
(take layer part 3, owner 2026-11-30).  Generic fixtures only."""
from __future__ import annotations

import json

import pytest
import yaml
from fastapi.testclient import TestClient

from motor_ai_sim import duty_results as dr
from motor_ai_sim import takes
from motor_ai_sim import workspace as W

DIE, CFG = "Generic Die 1", "L50"
OWNER, OTHER, CUST = "owner@example.com", "other@example.com", "customer@example.com"
GEO = {"stator_diameter": 100.0, "num_slots": 12, "num_poles": 14, "core_thickness": 6.5, "slot_height": 19.3, "air_gap": 1.0, "magnet_height": 5.0,
       "rotor_house_height": 4.0, "tooth_width": 9.0, "slot_width": 7.74, "motor_length": 50}


@pytest.fixture()
def stack(tmp_path, monkeypatch):
    from motor_ai_sim import auth, users as U
    from motor_ai_sim.api import app
    from motor_ai_sim.development import store, motors
    from motor_ai_sim.routes import family
    monkeypatch.setattr(U, "_USERS_FILE", tmp_path / "users.json")
    monkeypatch.setenv("AUTH_SECRET", "test-secret-take-promote-http-1234")
    monkeypatch.setenv(W.ENV_WORKSPACES_ROOT, str(tmp_path / "workspaces"))
    monkeypatch.setenv(W.ENV_SHARED_ROOT, str(tmp_path / "shared"))
    monkeypatch.setenv("MOTRES_PROJECTS_ROOT", str(tmp_path / "projects"))
    (tmp_path / "projects").mkdir()
    monkeypatch.setattr(takes, "path", lambda: tmp_path / "takes.json")
    monkeypatch.setattr(auth, "_ADMIN_EMAILS", {OWNER, OTHER})
    monkeypatch.setattr(auth, "AUTH_ENFORCE", False)
    monkeypatch.setattr(family, "_live_parts", lambda: {})
    monkeypatch.setattr(family, "_autolink_new_config", lambda *a, **k: None)
    monkeypatch.setattr(family, "live_target_problems", lambda d, c: {"ok": True, "context": None, "diffs": []})
    monkeypatch.setattr(family, "_require_die_access", lambda die, authorization, cfg=None, *a, **k: None)
    U.create_user(OWNER, "password-owner", role="admin", name="Owner")
    U.create_user(OTHER, "password-other", role="admin", name="Other")
    U.create_user(CUST, "password-cust", role="user", name="Customer")
    d = tmp_path / "shared" / "dies" / DIE
    d.mkdir(parents=True)
    (d / "die.yaml").write_text(yaml.safe_dump({"name": DIE, "locked": False, "geometry": dict(GEO)}, sort_keys=False), encoding="utf-8")
    (d / f"{CFG}.yaml").write_text(yaml.safe_dump({"name": CFG, "die": DIE, "role": "motor", "locked": False, "geometry_overrides": {"motor_length": 50}, "winding": {"connection": "4S"},
                                                    "materials": {"magnet": "N52UH"}, "duties": [{"name": "peak", "mode": "motor", "current_arms": 40.0, "rpm": 3000.0, "gamma_deg": 10.0}]},
                                                   sort_keys=False), encoding="utf-8")
    (tmp_path / "shared" / ".duty_results.json").write_text(json.dumps({"version": dr.VERSION, "results": {DIE: {CFG: {"peak": {"coupled": {"computed_at": "2026-11-01T10:00:00", "torque_nm": 5.0, "efficiency_pct": 90.0}}}}}, "history": {}}), encoding="utf-8")
    store.create_project({"id": "alpha", "members": [{"email": CUST, "role": "customer"}, {"email": OWNER, "role": "owner"}], "linked_motors": [{"die": DIE, "config": CFG}]})
    store.save_index({"motors": {motors._key(DIE, CFG): {"project_id": "alpha"}}})
    hdr = lambda e, **x: {"Authorization": "Bearer " + U.issue_token(e), **x}                # noqa: E731
    c = TestClient(app)
    c.shared, c.hdr = d, hdr
    return c


def _cfg_duties(c, who):
    r = c.get("/api/family/tree", headers=who)
    assert r.status_code == 200, r.text
    return json.dumps(r.json())


def test_nobody_but_the_holder_sees_the_take_until_the_save(stack):
    c = stack
    r = c.post("/api/take", json={"die": DIE, "config": CFG, "load": False, "purpose": "recompute"}, headers=c.hdr(OWNER))
    assert r.status_code == 200, r.text
    tid = r.json()["take"]["id"]
    mine = c.hdr(OWNER, **{"X-Take-Id": tid})
    # the holder changes the die file (a duty) and the stored results in his take
    r = c.post("/api/family/duty", json={"die": DIE, "config": CFG, "duty": {"name": "rated", "mode": "motor", "current_arms": 55.0, "rpm": 2000.0, "gamma_deg": 0.0}}, headers=mine)
    assert r.status_code == 200, r.text
    from motor_ai_sim import takes as tk
    with W.use_workspace(W.workspace_for_identity(OWNER)), W.use_caller({"id": OWNER, "is_admin": True, "role": "admin"}):
        tok = tk.set_request_take_id(tid)
        try:
            assert dr.record(DIE, CFG, "peak", "coupled", {"computed_at": "2026-11-30T10:00:00", "torque_nm": 5.5, "efficiency_pct": 92.0}) is True
        finally:
            tk.reset_request_take_id(tok)
    cat = (c.shared / f"{CFG}.yaml").read_text(encoding="utf-8")
    assert "rated" not in cat and json.loads((c.shared.parent.parent / ".duty_results.json").read_text(encoding="utf-8"))["results"][DIE][CFG]["peak"]["coupled"]["torque_nm"] == 5.0
    # another account: the catalogue, both the configuration and the stored result
    other = c.hdr(OTHER)
    assert '"rated"' not in _cfg_duties(c, other) and '"peak"' in _cfg_duties(c, other)
    r = c.get(f"/api/family/duty_results/{DIE}/{CFG}", headers=other)
    assert r.status_code == 200 and "5.5" not in json.dumps(r.json()) and "5.0" in json.dumps(r.json())
    # the SAME account without the take id (his other session): the catalogue as well
    assert '"rated"' not in _cfg_duties(c, c.hdr(OWNER))
    # a project page that shows the linked motor: the catalogue (stored result and duties as before)
    for member in (CUST, OWNER):
        r = c.get("/api/projects/alpha/motors", headers=c.hdr(member))
        assert r.status_code == 200, r.text
        body = json.dumps(r.json())
        assert '"rated"' not in body and '"torque_nm": 5.5' not in body
        assert '"duties": ["peak"]' in body and '"stored_results": {"coupled": {"torque_nm": 5.0' in body       # the page DOES show the stored result: the catalogue's
    # the holder with his take id reads his own copy
    assert '"rated"' in _cfg_duties(c, mine)
    mine_res = c.get(f"/api/family/duty_results/{DIE}/{CFG}", headers=mine)
    assert mine_res.status_code == 200 and "5.5" in json.dumps(mine_res.json())
    # report, approval and save through the routes
    rep = c.get(f"/api/take/{tid}/report", headers=mine).json()
    assert rep["class"] == "design" and rep["results"][0]["after"]["torque_nm"] == 5.5
    r = c.post(f"/api/take/{tid}/promote", json={}, headers=mine)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "approval_required"
    assert c.post(f"/api/take/{tid}/approve", json={"hash": rep["hash"]}, headers=c.hdr(OWNER)).status_code == 200
    r = c.post(f"/api/take/{tid}/promote", json={}, headers=mine)
    assert r.status_code == 200, r.text
    assert '"rated"' in _cfg_duties(c, other)
    assert "5.5" in json.dumps(c.get(f"/api/family/duty_results/{DIE}/{CFG}", headers=other).json())
    body = json.dumps(c.get("/api/projects/alpha/motors", headers=c.hdr(CUST)).json())
    assert '"duties": ["peak", "rated"]' in body and '"torque_nm": 5.5' in body                        # after the save the project page shows the saved motor


def test_only_the_approver_sees_the_approve_rights_and_the_row_carries_the_approval(stack):
    c = stack
    takes.set_setting("approvers", [OWNER], OWNER)                      # the owner is the approver (rule 2026-11-30); without the list every admin is one
    # an agent-like account (OTHER is an admin who is NOT an approver) holds the take; the owner (approver) reads and approves it
    r = c.post("/api/take", json={"die": DIE, "config": CFG, "load": False, "purpose": "recompute"}, headers=c.hdr(OTHER))
    assert r.status_code == 200, r.text
    tid = r.json()["take"]["id"]
    mine = c.hdr(OTHER, **{"X-Take-Id": tid})
    assert c.post("/api/family/duty", json={"die": DIE, "config": CFG, "duty": {"name": "rated", "mode": "motor", "current_arms": 55.0, "rpm": 2000.0, "gamma_deg": 0.0}}, headers=mine).status_code == 200
    # the list tells who may manage: the approver yes (the web shows Report / Approve only then), the other admin no
    assert c.get("/api/takes", headers=c.hdr(OWNER)).json()["can_manage"] is True
    assert c.get("/api/takes", headers=c.hdr(OTHER)).json()["can_manage"] is False
    rep = c.get(f"/api/take/{tid}/report", headers=c.hdr(OWNER))
    assert rep.status_code == 200 and rep.json()["needs_approval"] and not rep.json()["approved"]
    digest = rep.json()["hash"]
    # a non-approver, with or without the right hash, gets 403; a customer too
    assert c.post(f"/api/take/{tid}/approve", json={"hash": digest}, headers=c.hdr(OTHER)).status_code == 403
    assert c.post(f"/api/take/{tid}/approve", json={"hash": digest}, headers=c.hdr(CUST)).status_code == 403
    assert c.get(f"/api/take/{tid}/report", headers=c.hdr(CUST)).status_code in (401, 403)
    # a stale hash is refused, the right one approves, and the list row says who and when
    assert c.post(f"/api/take/{tid}/approve", json={"hash": "0" * 64}, headers=c.hdr(OWNER)).status_code == 409
    assert c.post(f"/api/take/{tid}/approve", json={"hash": digest}, headers=c.hdr(OWNER)).status_code == 200
    row = next(t for t in c.get("/api/takes", headers=c.hdr(OWNER)).json()["takes"] if t["id"] == tid)
    assert row["approval"]["by"] == OWNER and row["approval"]["at"] and "hash" not in row["approval"]
    assert c.get(f"/api/take/{tid}/report", headers=c.hdr(OWNER)).json()["approved"] is True


def test_a_customer_is_told_of_the_takes_of_his_own_motors_only(stack):
    from motor_ai_sim import users as U
    c = stack
    U.create_user("plain@example.com", "password-plain", role="user", name="Plain")            # an account of its own, nothing granted
    r = c.post("/api/take", json={"die": DIE, "config": CFG, "load": False, "purpose": "recompute"}, headers=c.hdr(OWNER))
    tid, plain = r.json()["take"]["id"], c.hdr("plain@example.com")
    assert c.get("/api/takes", headers=plain).json()["takes"] == []
    hidden = c.get(f"/api/take/{tid}", headers=plain)
    assert hidden.status_code == 404 and hidden.json() == c.get("/api/take/tk_unknown", headers=plain).json()
    U.set_motor_grants("plain@example.com", all_motors=False, dies=[DIE])
    assert [t["id"] for t in c.get("/api/takes", headers=plain).json()["takes"]] == [tid]
    assert c.get(f"/api/take/{tid}", headers=plain).status_code == 200
    U.create_agent_user("agent9@example.com")                                                  # our own side is told of every take
    U.create_user("eng@example.com", "password-eng", role="engineer", name="Eng")
    from motor_ai_sim import agent_keys as K
    key = K.create_key("agent9@example.com", "takes", scopes=["web_api"])[0]
    for h in (c.hdr("eng@example.com"), {"Authorization": "Bearer " + key}, c.hdr(OTHER)):
        assert [t["id"] for t in c.get("/api/takes", headers=h).json()["takes"]] == [tid]


def test_administrators_engineers_and_agent_accounts_take_a_motor_and_nobody_else(stack):
    from motor_ai_sim import agent_keys as K, users as U
    c = stack
    U.create_user("maker@example.com", "password-maker", role="oem", name="Maker")
    U.create_user("eng@example.com", "password-eng", role="engineer", name="Eng")
    U.create_agent_user("agent9@example.com")
    key = {"Authorization": "Bearer " + K.create_key("agent9@example.com", "takes", scopes=["web_api"])[0]}
    take = lambda who, **more: c.post("/api/take", json={"die": DIE, "config": CFG, "load": False, "purpose": "look", **more}, headers=who)    # noqa: E731
    for who in (c.hdr(CUST), c.hdr("maker@example.com")):
        answers = [take(who), take(who, scope="die"), take(who, config="no such configuration")]
        assert [(r.status_code, r.json()["detail"]["code"]) for r in answers] == [(403, "take_staff_only")] * 3
        assert len({r.text for r in answers}) == 1                                              # the refusal says nothing about the motor
    assert takes.active() == []
    for who in (c.hdr(OWNER), c.hdr("eng@example.com"), key):
        r = take(who)
        assert r.status_code == 200, r.text
        assert c.delete("/api/take/" + r.json()["take"]["id"], headers=who).status_code == 200


def test_a_take_that_exists_works_on_for_its_holder_and_only_our_own_side_is_told_to_take(stack):
    from motor_ai_sim import users as U
    from motor_ai_sim.routes import family
    c, plain = stack, stack.hdr(CUST)
    U.set_motor_grants(CUST, all_motors=False, dies=[], configs=[f"{DIE}/{CFG}"])               # a motor he may see, as when he took it
    t = takes.create(DIE, CFG, "config", CUST, "", "from before", family.catalog_fingerprint(DIE, CFG))
    dr.seed_take_ledger(t)
    assert c.get(f"/api/take/{t['id']}", headers=plain).json()["take"]["holder"] == CUST
    assert c.get(f"/api/take/{t['id']}/report", headers=plain).status_code == 200
    assert c.delete(f"/api/take/{t['id']}", headers=plain).status_code == 200 and takes.active() == []
    # the page offers to take a motor when a save is answered with ``take_required``: a customer's save goes into his own copy and never gets that answer
    takes.set_setting("enforce", "all", OWNER)
    body = {"die": DIE, "config": CFG, "duty": {"name": "rated", "mode": "motor", "current_arms": 55.0, "rpm": 2000.0, "gamma_deg": 0.0}}
    assert c.post("/api/family/duty", json=body, headers=c.hdr(OWNER)).json()["detail"]["code"] == "take_required"
    r = c.post("/api/family/duty", json=body, headers=plain)
    assert r.status_code == 200, r.text


def test_the_plan_of_an_asked_rename_names_accounts_and_projects_to_our_own_side_only(stack):
    from motor_ai_sim import agent_keys as K, users as U
    from motor_ai_sim.routes import family
    c = stack
    U.set_motor_grants(CUST, all_motors=False, dies=[], configs=[f"{DIE}/{CFG}"])               # what the rename will have to rewrite: a grant and the project "alpha"
    U.create_user("plain@example.com", "password-plain", role="user", name="Plain")
    U.set_motor_grants("plain@example.com", all_motors=False, dies=[DIE])
    U.create_agent_user("agent9@example.com")
    key = {"Authorization": "Bearer " + K.create_key("agent9@example.com", "takes", scopes=["web_api"])[0]}
    for who, told in ((c.hdr("plain@example.com"), False), (key, True), (c.hdr(OWNER), True)):
        if told:
            r = c.post("/api/take", json={"die": DIE, "config": CFG, "load": False}, headers=who)
            assert r.status_code == 200, r.text
            tid = r.json()["take"]["id"]
        else:                                                                                   # a customer's take from before 2026-12-24
            old = takes.create(DIE, CFG, "config", "plain@example.com", "", "", family.catalog_fingerprint(DIE, CFG))
            dr.seed_take_ledger(old)
            tid = old["id"]
        asked = c.post(f"/api/take/{tid}/rename", json={"name": "L50 new"}, headers=who)
        assert asked.status_code == 200, asked.text
        digest = c.get(f"/api/take/{tid}/report", headers=c.hdr(OWNER)).json()["hash"]
        assert c.post(f"/api/take/{tid}/approve", json={"hash": digest}, headers=c.hdr(OWNER)).status_code == 200
        tried = c.post(f"/api/take/{tid}/promote", json={"dry_run": True}, headers=who)             # the approved take, tried: the same plan again
        assert tried.status_code == 200 and tried.json()["ok"] is True, tried.text
        for body in (asked.text, tried.text):
            assert (CUST in body, "alpha" in body) == (told, told)
        stores = {row["store"]: row for row in asked.json()["plan"]["changes"]}
        assert {"user_grants", "projects"} <= set(stores)                                       # everybody reads WHICH stores follow the new name
        assert ("where" in stores["user_grants"]) is told
        assert c.post(f"/api/take/{tid}/discard", headers=who).status_code == 200
