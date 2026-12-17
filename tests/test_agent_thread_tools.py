"""MCP thread tools for agents (agents task B, 2026-12-17; development.thread_tools).

* get_messages reads the person's project thread with a cursor; staff-only and price-restricted messages never reach an agent;
* post_message posts AS the person, stored with via "mcp" + the agent's name, shown "agent of <person>", never staff-only / restricted;
* mark_read clears the person's unread count;
* create_order_request is PREPARED (awaiting_person) and the person confirms it on the web; nothing is ordered before.
Synthetic data only."""
from __future__ import annotations

import json
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from motor_ai_sim import mcp_tools as T
from motor_ai_sim import users as U
from motor_ai_sim.development import agent_pending, store, unread

from tests.test_mcp_spec_order import A, B, _call, _key, _order, _payload, env  # noqa: F401 - the fixture

ALL = ["projects:read", "projects:write"]
AGENT = "agent"             # the test client calls itself "Customer's Claude": the apostrophe is not in the safe form (routes.agent_label)


def _thread(pid):
    path = store._file(pid, "thread.jsonl")
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()] if path.is_file() else []


def _seed(pid, rows):
    for r in rows:
        # after the unread feature's start marker (message_reads.since_for: written on first use) - an older message is never unread
        store.append_jsonl(pid, "thread.jsonl", {"created_at": (unread.since() + timedelta(seconds=1)).isoformat(), "field_ref": None, "row_id": None,
                                                 "version": None, "revision": None, **r})


@pytest.fixture()
def proj(env):
    tok = _key(A, scopes=ALL)
    pid = _order(env, tok)["project_id"]
    _seed(pid, [{"id": "m1", "author_email": "eng@motres.test", "text": "Which cooling do you have?"},
                {"id": "m2", "author_email": "eng@motres.test", "text": "internal note", "staff_only": True},
                {"id": "m3", "author_email": A, "text": "a price line", "price_restricted": True},
                {"id": "m4", "author_email": "eng@motres.test", "text": "Second question"}])
    return tok, pid


def test_get_messages_hides_staff_and_price_messages_and_pages_with_a_cursor(env, proj):
    tok, pid = proj
    out = _payload(_call(env["c"], tok, "get_messages", {"project_id": pid}))
    assert [m["id"] for m in out["messages"]] == ["m1", "m4"] and out["cursor"] == "m4"
    assert all("author_email" not in m for m in out["messages"])
    T.assert_no_commercial(out)
    _seed(pid, [{"id": "m5", "author_email": "eng@motres.test", "text": "Third"}])
    nxt = _payload(_call(env["c"], tok, "get_messages", {"project_id": pid, "since_cursor": out["cursor"]}))
    assert [m["id"] for m in nxt["messages"]] == ["m5"]
    bad = _payload(_call(env["c"], tok, "get_messages", {"project_id": pid, "since_cursor": "m2"}))     # a hidden id is no cursor
    assert "__error__" in bad


def test_post_message_is_the_persons_marked_as_the_agents(env, proj):
    tok, pid = proj
    out = _payload(_call(env["c"], tok, "post_message", {"project_id": pid, "text": "We use forced air.", "reply_to": "m1"}))
    assert out["status"] == "posted" and out["message"]["agent"] == AGENT and out["message"]["via"] == "mcp"
    stored = [r for r in _thread(pid) if r.get("text") == "We use forced air."][0]
    assert stored["author_email"] == A and stored["via"] == "mcp" and stored["agent"] == AGENT
    assert not stored.get("staff_only") and not stored.get("price_restricted") and stored["reply_to"] == "m1"


def test_an_agent_cannot_answer_inside_a_hidden_message(env, proj):
    tok, pid = proj
    for hidden in ("m2", "m3"):
        out = _payload(_call(env["c"], tok, "post_message", {"project_id": pid, "text": "x", "reply_to": hidden}))
        assert "__error__" in out, hidden
    assert not [r for r in _thread(pid) if r.get("text") == "x"]


def test_mark_read_clears_the_unread_count(env, proj):
    tok, pid = proj
    before = _payload(_call(env["c"], tok, "get_messages", {"project_id": pid}))
    assert before["unread"] == 2
    out = _payload(_call(env["c"], tok, "mark_read", {"project_id": pid}))
    assert out["unread"] == 0


def test_another_persons_project_is_not_reachable(env, proj):
    _tok, pid = proj
    other = _key(B, scopes=ALL)
    for tool, args in (("get_messages", {}), ("post_message", {"text": "x"}), ("mark_read", {})):
        out = _payload(_call(env["c"], other, tool, {"project_id": pid, **args}))
        assert "__error__" in out and "not found" in out["__error__"], tool


def test_an_order_request_is_prepared_and_the_person_confirms_it(env, proj, monkeypatch):
    from motor_ai_sim.api import app
    from motor_ai_sim.development import order_requests
    tok, pid = proj
    out = _payload(_call(env["c"], tok, "create_order_request",
                         {"project_id": pid, "die": "CIANO14 40", "config": "L12", "quantity": 10, "note": "first batch"}))
    assert out["status"] == "awaiting_person" and out["ordered"] is False, out
    assert not (store.get_project(pid) or {}).get("order_requests")
    again = _payload(_call(env["c"], tok, "create_order_request",
                           {"project_id": pid, "die": "CIANO14 40", "config": "L12", "quantity": 10, "note": "first batch"}))
    assert again["pending_id"] == out["pending_id"]                                         # idempotent (agents task A)
    monkeypatch.setattr(order_requests, "_has_results", lambda request, project_id, die, config: True)
    web = TestClient(app)
    r = web.post(f"/api/projects/{pid}/agent-pending/{out['pending_id']}/confirm",
                 headers={"Authorization": f"Bearer {U.issue_token(A)}"})
    assert r.status_code == 200, r.text
    rows = (store.get_project(pid) or {}).get("order_requests")
    assert [(x["die"], x["config"], x["quantity"], x["by"]) for x in rows] == [("CIANO14 40", "L12", 10, A)]
    assert agent_pending.list_for(pid, A) == []


def test_the_export_carries_the_agent_mark(env, proj, tmp_path):
    from motor_ai_sim.development import chat_export as CE
    tok, pid = proj
    _payload(_call(env["c"], tok, "post_message", {"project_id": pid, "text": "hello"}))
    report = CE.export(tmp_path / "out", [pid])
    rows = [json.loads(x) for x in (tmp_path / "out" / pid / "thread.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()] \
        if (tmp_path / "out" / pid / "thread.jsonl").is_file() else []
    assert report is not None
    assert any(r.get("agent") == AGENT and r.get("via") == "mcp" for r in rows), rows


def test_the_agent_name_is_a_safe_short_form():
    from motor_ai_sim.development.routes import agent_label
    assert agent_label("Claude Desktop 1.2_beta") == "Claude Desktop 1.2_beta"
    for hostile in ("<img src=x onerror=alert(1)>", "MOTRES support", "AeroStator staff", "x" * 41, "", None, "a\nb<b>", "Mallory's bot"):
        assert agent_label(hostile) == "agent", hostile


def test_mark_read_needs_write_access(env, proj):
    _tok, pid = proj
    ro = _key(A, scopes=["projects:read"])
    res = _call(env["c"], ro, "mark_read", {"project_id": pid})
    assert "insufficient_scope" in res.text and "projects:write" in res.text
    assert _payload(_call(env["c"], ro, "get_messages", {"project_id": pid}))["unread"] == 2     # nothing was hidden from the person


def _agent_row(pid, mid, author, **extra):
    _seed(pid, [{"id": mid, "author_email": author, "text": "from an agent", "via": "mcp", "agent": "other", **extra}])


def test_an_agent_never_answers_another_agent_without_a_person_in_between(env, proj):
    tok, pid = proj
    _agent_row(pid, "a1", "eng@motres.test")                                     # the engineer's agent wrote last
    for args in ({"reply_to": "a1"}, {}):
        out = _payload(_call(env["c"], tok, "post_message", {"project_id": pid, "text": "answer", **args}))
        assert "__error__" in out and "another agent" in out["__error__"], args
    _seed(pid, [{"id": "p1", "author_email": "eng@motres.test", "text": "a person writes"}])
    assert _payload(_call(env["c"], tok, "post_message", {"project_id": pid, "text": "answer", "reply_to": "a1"}))["status"] == "posted"
    # its own agent's message is no loop: the person's agent may add to it
    assert _payload(_call(env["c"], tok, "post_message", {"project_id": pid, "text": "and more"}))["status"] == "posted"


def test_agent_posts_are_capped_per_hour(env, proj, monkeypatch):
    from motor_ai_sim.development import routes
    tok, pid = proj
    monkeypatch.setattr(routes, "AGENT_POSTS_PER_HOUR", 3)
    for i in range(3):
        assert _payload(_call(env["c"], tok, "post_message", {"project_id": pid, "text": f"n{i}"}))["status"] == "posted"
    out = _payload(_call(env["c"], tok, "post_message", {"project_id": pid, "text": "one too many"}))
    assert "__error__" in out and "at most 3 messages an hour" in out["__error__"]
    assert not [r for r in _thread(pid) if r.get("text") == "one too many"]
