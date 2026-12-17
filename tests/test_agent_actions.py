"""Agents fill, people submit (agents task A, 2026-12-17; agent_actions, development.agent_pending).

* every MCP tool has a class; a tool with none is refused at RUN time (fail closed), not only here;
* ``submit_spec`` by an agent without ``projects:submit`` prepares a pending action and submits nothing;
* the PERSON confirms it on the web (never with a key, never another person), only while the draft is unchanged, within 7 days;
* ``projects:submit`` is grantable only while ``AGENT_SUBMIT_DELEGATION=1``; then the agent submits and the audit says who delegated;
* inside an agent call an admin's or an engineer's global role counts for nothing in a project (no more than a customer's agent).
Synthetic data only."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from motor_ai_sim import agent_actions as AA
from motor_ai_sim import agent_keys as K
from motor_ai_sim import auth, mcp_app
from motor_ai_sim import users as U
from motor_ai_sim.development import access, agent_pending, store

from tests.test_mcp_spec_order import A, B, FULL, ORDER, _call, _key, _order, _payload, env  # noqa: F401 - the fixture


# ── the classification ────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_every_tool_has_a_class_and_no_class_names_a_missing_tool():
    tools = set(mcp_app.TOOL_SCOPES) | set(mcp_app.PUBLIC_TOOLS)
    assert tools - set(AA.TOOL_ACTIONS) == set(), "classify every MCP tool in agent_actions.TOOL_ACTIONS"
    assert set(AA.TOOL_ACTIONS) - tools == set(), "TOOL_ACTIONS names a tool that does not exist"
    assert set(AA.TOOL_ACTIONS.values()) <= set(AA.CLASSES)
    assert all(AA.TOOL_ACTIONS[t] in (AA.FILL, AA.SUBMIT_CONFIRM) for t in mcp_app.WRITE_TOOLS)
    assert AA.tool_action("a_tool_nobody_classified") == AA.NEVER


def test_an_unclassified_tool_is_refused_at_run_time(env, monkeypatch):
    monkeypatch.delitem(AA.TOOL_ACTIONS, "get_order_status")
    out = _call(env["c"], _key(), "get_order_status", {})
    assert out.status_code == 403 and out.json()["error"]["data"]["error"] == "not_for_agents"


# ── submit_spec: prepared, then confirmed by the person ─────────────────────────────────────────────────────────────────────

@pytest.fixture()
def web(env):
    from motor_ai_sim.api import app
    return TestClient(app)


def _prepared(env):
    tok = _key(A)
    pid = _order(env, tok, answers=FULL)["project_id"]
    st = _payload(_call(env["c"], tok, "get_order_status", {"project_id": pid}))
    rev = st["project"]["spec"]["draft_revision"]
    out = _payload(_call(env["c"], tok, "submit_spec", {"project_id": pid, "revision": rev}))
    return tok, pid, rev, out


def _versions(pid):
    return store.load_json(pid, "spec/index.json", {"versions": []}).get("versions", [])


def _h(email):
    return {"Authorization": f"Bearer {U.issue_token(email)}"}


def test_without_delegation_submit_spec_prepares_and_submits_nothing(env):
    _tok, pid, rev, out = _prepared(env)
    assert out["status"] == "awaiting_person" and out["submitted"] is False and out["pending_id"].startswith("pa-"), out
    assert _versions(pid) == []
    rows = agent_pending.list_for(pid, A)
    assert [(r["kind"], r["status"], r["payload"]) for r in rows] == [("spec_submit", "pending", {"revision": rev})]
    assert rows[0]["agent"]["agent"] == "Customer's Claude" and "token" not in str(rows[0])


def test_the_person_confirms_on_the_web_and_it_is_submitted_once(env, web):
    _tok, pid, _rev, out = _prepared(env)
    listed = web.get(f"/api/projects/{pid}/agent-pending", headers=_h(A))
    assert listed.status_code == 200 and [a["id"] for a in listed.json()["actions"]] == [out["pending_id"]]
    r = web.post(f"/api/projects/{pid}/agent-pending/{out['pending_id']}/confirm", headers=_h(A))
    assert r.status_code == 200, r.text
    assert r.json()["action"]["status"] == "confirmed" and len(_versions(pid)) == 1
    again = web.post(f"/api/projects/{pid}/agent-pending/{out['pending_id']}/confirm", headers=_h(A))
    assert again.status_code == 409 and len(_versions(pid)) == 1
    confirmed = [r for r in _audit_rows(pid) if r.get("action") == "submit"]
    assert confirmed and confirmed[-1]["details"].get("confirmed_by") == A and confirmed[-1]["details"].get("via") == "mcp"
    assert web.get(f"/api/projects/{pid}/agent-pending", headers=_h(A)).json()["actions"] == []


def test_a_key_or_another_person_cannot_confirm(env, web):
    tok, pid, _rev, out = _prepared(env)
    by_key = web.post(f"/api/projects/{pid}/agent-pending/{out['pending_id']}/confirm", headers={"Authorization": f"Bearer {tok}"})
    assert by_key.status_code in (401, 403)
    assert _versions(pid) == []
    with pytest.raises(agent_pending.PendingError) as e:
        agent_pending.confirm(pid, out["pending_id"], {"email": B, "role": "user"})
    assert e.value.status == 404 and _versions(pid) == []


def test_a_draft_changed_after_preparing_is_refused(env, web):
    tok, pid, rev, out = _prepared(env)
    upd = _payload(_call(env["c"], tok, "update_spec", {"project_id": pid, "revision": rev, "answers": {"1_6": 9000}}))
    assert upd["status"] == "saved", upd
    r = web.post(f"/api/projects/{pid}/agent-pending/{out['pending_id']}/confirm", headers=_h(A))
    assert r.status_code == 409 and "changed" in r.json()["detail"] and _versions(pid) == []


def test_reject_and_expiry_close_the_action(env, web, monkeypatch):
    _tok, pid, _rev, out = _prepared(env)
    r = web.post(f"/api/projects/{pid}/agent-pending/{out['pending_id']}/reject", headers=_h(A))
    assert r.status_code == 200 and r.json()["action"]["status"] == "rejected"
    assert web.post(f"/api/projects/{pid}/agent-pending/{out['pending_id']}/confirm", headers=_h(A)).status_code == 409
    _tok2, pid2, _rev2, out2 = _prepared(env)
    now = agent_pending._now()
    monkeypatch.setattr(agent_pending, "_now", lambda: now + AA.PENDING_TTL_S + 1)
    assert agent_pending.list_for(pid2, A) == []
    assert web.post(f"/api/projects/{pid2}/agent-pending/{out2['pending_id']}/confirm", headers=_h(A)).status_code == 409
    assert _versions(pid2) == []


# ── delegation ───────────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_submit_delegation_is_not_granted_while_off(env, monkeypatch):
    monkeypatch.delenv("AGENT_SUBMIT_DELEGATION", raising=False)
    _token, rec = K.create_key(A, "agent", scopes=ORDER + [AA.SUBMIT_SCOPE])
    assert AA.SUBMIT_SCOPE not in rec["scopes"]
    kept, note = AA.granted_scopes(ORDER + [AA.SUBMIT_SCOPE], allowed=K.SCOPES)
    assert AA.SUBMIT_SCOPE not in kept and "not available yet" in note
    assert AA.SUBMIT_SCOPE not in K.OAUTH_DEFAULT_SCOPES and AA.SUBMIT_SCOPE not in K.DEFAULT_SCOPES


def test_with_delegation_the_agent_submits_and_the_audit_names_the_person(env, monkeypatch):
    monkeypatch.setenv("AGENT_SUBMIT_DELEGATION", "1")
    tok = _key(A, scopes=ORDER + [AA.SUBMIT_SCOPE])
    pid = _order(env, tok, answers=FULL)["project_id"]
    rev = _payload(_call(env["c"], tok, "get_order_status", {"project_id": pid}))["project"]["spec"]["draft_revision"]
    out = _payload(_call(env["c"], tok, "submit_spec", {"project_id": pid, "revision": rev}))
    assert out["status"] == "submitted" and len(_versions(pid)) == 1, out
    rows = [r for r in _audit_rows(pid) if r.get("action") == "submit"]
    assert rows and rows[-1]["details"].get("delegated_by") == A and rows[-1]["details"].get("via") == "mcp"


def _audit_rows(pid):
    import json
    path = store._file(pid, "audit.jsonl")
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


# ── an admin's agent gets no more in a project than a customer's agent ──────────────────────────────────────────────────

def test_inside_an_agent_call_a_global_role_counts_for_nothing_in_a_project(env):
    admin = {"email": "boss@example.com", "role": "admin"}
    project = {"members": [{"email": "boss@example.com", "role": "customer"}]}
    assert access.can_edit_spec(admin, project) is True and access.is_engineer(admin) is True     # in the web
    with auth.use_agent_user(admin), AA.use_principal(K.Principal(email="boss@example.com", credential_id="k1")):
        assert access.can_edit_spec(admin, project) is False                                      # only the owner role counts
        assert access.is_engineer(admin) is False and access.can_view(admin, {"members": []}) is False


# ── review of #1203: no duplicates, no open row pushed out, no OAuth token on the person's routes ──────────────────────────────

def test_a_repeated_submit_returns_the_same_pending_action(env):
    tok, pid, rev, out = _prepared(env)
    again = _payload(_call(env["c"], tok, "submit_spec", {"project_id": pid, "revision": rev}))
    assert again["status"] == "awaiting_person" and again["pending_id"] == out["pending_id"]
    assert len(agent_pending.list_for(pid, A)) == 1


def test_an_open_action_is_never_dropped_to_make_room(env, monkeypatch):
    _tok, pid, _rev, out = _prepared(env)
    filler = [{"id": f"pa-old{i}", "kind": "spec_submit", "person": B, "status": "rejected", "payload": {}, "fingerprint": {"n": i},
               "created_at": "2026-12-01T00:00:00Z", "expires_at": "2026-12-08T00:00:00Z", "expires_at_s": 0} for i in range(600)]
    store.mutate_json(pid, agent_pending.FILE, lambda d: d.update(actions=filler + d.get("actions", [])), default={"actions": []})
    agent_pending.create(pid, kind="spec_submit", person=B, principal=None, payload={"revision": 0},
                         fingerprint={"other": 1}, what="x")
    rows = store.load_json(pid, agent_pending.FILE, {})["actions"]
    assert len(rows) <= agent_pending.MAX_ROWS
    assert out["pending_id"] in {r["id"] for r in rows}                         # the open one of the other person survived


def test_too_many_open_actions_are_refused_clearly(env, monkeypatch):
    monkeypatch.setattr(agent_pending, "MAX_OPEN", 1)
    tok, pid, rev, _out = _prepared(env)
    upd = _payload(_call(env["c"], tok, "update_spec", {"project_id": pid, "revision": rev, "answers": {"1_6": 9000}}))
    nxt = _payload(_call(env["c"], tok, "submit_spec", {"project_id": pid, "revision": upd["revision"]}))
    assert nxt["status"] == "too_many_pending" and nxt["submitted"] is False and "waiting" in nxt["message"]


def test_an_oauth_access_token_cannot_list_confirm_or_reject(env, web):
    _tok, pid, _rev, out = _prepared(env)
    h = {"Authorization": "Bearer emo_" + "x" * 40}
    for method, url in (("get", f"/api/projects/{pid}/agent-pending"),
                        ("post", f"/api/projects/{pid}/agent-pending/{out['pending_id']}/confirm"),
                        ("post", f"/api/projects/{pid}/agent-pending/{out['pending_id']}/reject")):
        assert getattr(web, method)(url, headers=h).status_code in (401, 403), url
    assert _versions(pid) == [] and agent_pending.list_for(pid, A)[0]["status"] == "pending"
