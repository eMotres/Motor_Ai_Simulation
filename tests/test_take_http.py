"""The take over the REAL stack (token -> middleware chain -> route): the account and the take a request is seen with.  Generic fixtures only."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from motor_ai_sim import takes

OWNER, OTHER = "owner@example.com", "other@example.com"


@pytest.fixture()
def http(tmp_path, monkeypatch):
    from motor_ai_sim import auth, users as U
    from motor_ai_sim import workspace as W
    from motor_ai_sim.api import app
    monkeypatch.setattr(U, "_USERS_FILE", tmp_path / "users.json")
    monkeypatch.setenv("AUTH_SECRET", "test-secret-take-http-1234")
    monkeypatch.setenv(W.ENV_WORKSPACES_ROOT, str(tmp_path / "workspaces"))
    monkeypatch.setattr(takes, "path", lambda: tmp_path / "takes.json")
    monkeypatch.setattr(auth, "_ADMIN_EMAILS", {OWNER, OTHER})
    monkeypatch.setattr(auth, "AUTH_ENFORCE", False)
    U.create_user(OWNER, "password-owner", role="admin", name="Owner")
    U.create_user(OTHER, "password-other", role="admin", name="Other")
    hdr = lambda e: {"Authorization": "Bearer " + U.issue_token(e)}                # noqa: E731
    return TestClient(app), hdr(OWNER), hdr(OTHER)


def test_the_server_sees_the_account_of_the_token_and_the_take_the_header_selects(http):
    c, owner, other = http
    t = takes.create("Generic Die 1", "L50", "config", OWNER, "US · a", "recompute", "fp")
    u = c.get("/api/takes", headers=owner).json()
    assert u["account"] == OWNER and u["me"] == OWNER and u["request_take"] is None                  # no header: no take, although the account holds one
    u = c.get("/api/takes", headers={**owner, "X-Take-Id": t["id"]}).json()
    assert u["account"] == OWNER and u["request_take"] == t["id"]                                    # the id of his own active take selects it
    u = c.get("/api/takes", headers={**owner, "X-Take-Id": "tk_unknown"}).json()
    assert u["request_take"] is None
    u = c.get("/api/takes", headers={**other, "X-Take-Id": t["id"]}).json()
    assert u["account"] == OTHER and u["request_take"] is None                                       # somebody else's id selects nothing


def test_the_recompute_list_is_read_by_admins_and_agent_accounts_only(http):
    from motor_ai_sim import agent_keys as K, users as U
    c, owner, _other = http
    U.create_agent_user("agent9@example.com")
    agent_token, _ = K.create_key("agent9@example.com", "recompute list test", scopes=["web_api"])
    U.create_user("plain@example.com", "password-plain", role="user", name="Plain")
    tok = lambda e: {"Authorization": "Bearer " + U.issue_token(e)}                          # noqa: E731
    url = "/api/takes/recompute?die=Generic%20Die%201"
    assert c.get(url, headers=owner).status_code == 200
    r = c.get(url, headers={"Authorization": "Bearer " + agent_token})
    assert r.status_code == 200 and r.json()["rows"] == []                                    # read-only: an agent account reads the list
    r = c.get(url, headers=tok("plain@example.com"))
    assert r.status_code == 403 and r.json()["detail"]["code"] == "not_allowed"
