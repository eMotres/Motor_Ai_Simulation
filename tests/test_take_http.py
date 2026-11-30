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
