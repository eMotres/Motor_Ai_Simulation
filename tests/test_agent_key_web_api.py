"""Web API authentication using explicitly scoped, allowlisted agent keys."""
from __future__ import annotations

import json

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from motor_ai_sim import agent_keys as K
from motor_ai_sim import auth
from motor_ai_sim import users as U
from motor_ai_sim.routes.account import router as account_router
from motor_ai_sim.routes.agent_keys import router as agent_keys_router


OWNER = "agent1@example.test"


@pytest.fixture
def web_api_env(tmp_path, monkeypatch):
    monkeypatch.setenv("MCP_KEYS_DIR", str(tmp_path))
    monkeypatch.setenv("AGENT_WEB_API_ACCOUNTS", OWNER)
    monkeypatch.setenv("MCP_RATE_PER_MIN", "30")
    monkeypatch.setenv("MCP_RATE_PER_DAY", "2000")
    monkeypatch.setattr(U, "_USERS_FILE", tmp_path / "users.json")
    monkeypatch.setattr(auth, "AUTH_ENFORCE", False)
    monkeypatch.setattr(auth, "_ADMIN_EMAILS", set())
    monkeypatch.setenv("PUBLIC_EXHIBIT", "1")
    U.create_user(OWNER, "test-password", role="engineer")
    K.reset_quotas()
    K._touched.clear()

    app = FastAPI()
    app.include_router(account_router)
    app.include_router(agent_keys_router)

    @app.get("/api/simulation/caches")
    def admin_table_route():
        return {"ok": True}

    @app.post("/api/write-test")
    def write_test_route():
        return {"written": True}

    @app.get("/api/admin/security-test")
    def admin_dependency_route(user=Depends(auth.require_admin)):
        return {"email": user.get("email")}

    auth.install_role_gate(app)
    auth.install_web_api_key_middleware(app, allowed_origins=[])
    from motor_ai_sim.session_activity import SessionContextMiddleware
    app.add_middleware(SessionContextMiddleware)
    with TestClient(app) as client:
        yield client, tmp_path


def mint(scopes=None, owner=OWNER):
    token, record = K.create_key(owner, "web test", scopes=scopes)
    return token, record


def test_allowlisted_web_key_authenticates_as_its_owner(web_api_env):
    client, tmp_path = web_api_env
    token, record = mint(["web_api"])

    response = client.get("/api/me", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 200
    body = response.json()
    assert (body["uid"], body["email"], body["role"], body["isAdmin"]) == (
        OWNER, OWNER, "engineer", False)
    rows = [json.loads(line) for line in (tmp_path / "mcp_audit.jsonl").read_text().splitlines()]
    assert len(rows) == 1
    assert {k: rows[0][k] for k in ("key", "path", "method", "status")} == {
        "key": record["id"], "path": "/api/me", "method": "GET", "status": 200}
    assert rows[0]["email"] == OWNER


def test_missing_scope_is_401_and_emk_never_falls_through_local_admin(web_api_env):
    client, _ = web_api_env
    token, _ = mint(["catalog:read"])
    assert client.get("/api/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    assert client.get("/api/me", headers={"Authorization": "Bearer emk_bad"}).status_code == 401
    assert client.get("/api/admin/security-test", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    malformed = f"Bearer {token} extra"
    assert client.get("/api/me", headers={"Authorization": malformed}).status_code == 401
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as exc:
        auth.require_admin(malformed)
    assert exc.value.status_code == 401


def test_non_allowlisted_and_admin_accounts_are_refused(web_api_env, monkeypatch):
    client, _ = web_api_env
    token, _ = mint(["web_api"])
    monkeypatch.setenv("AGENT_WEB_API_ACCOUNTS", "")
    assert client.get("/api/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401

    monkeypatch.setenv("AGENT_WEB_API_ACCOUNTS", OWNER)
    monkeypatch.setattr(auth, "_ADMIN_EMAILS", {OWNER})
    assert client.get("/api/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    # The local development admin fallback must not turn this key into an admin.
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as exc:
        auth.require_admin(f"Bearer {token}")
    assert exc.value.status_code == 401


def test_stored_admin_and_missing_account_are_refused(web_api_env, monkeypatch):
    client, _ = web_api_env
    monkeypatch.setattr(auth, "_ADMIN_EMAILS", set())
    U.update_user(OWNER, role="admin")
    token, _ = mint(["web_api"])
    assert client.get("/api/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401

    missing = "missing@example.test"
    monkeypatch.setenv("AGENT_WEB_API_ACCOUNTS", missing)
    missing_key, _ = mint(["web_api"], owner=missing)
    assert client.get("/api/me", headers={"Authorization": f"Bearer {missing_key}"}).status_code == 401


def test_web_scope_is_not_offered_when_feature_is_unconfigured(web_api_env, monkeypatch):
    client, _ = web_api_env
    monkeypatch.delenv("AGENT_WEB_API_ACCOUNTS")
    token = U.issue_token(OWNER)
    response = client.get("/api/agent_keys", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    assert "web_api" not in response.json()["scopes"]
    assert not auth.web_api_account_allowed(OWNER)


def test_scope_is_advertised_and_creatable_only_for_eligible_account(web_api_env, monkeypatch):
    client, _ = web_api_env
    owner_session = U.issue_token(OWNER)
    listed = client.get("/api/agent_keys", headers={"Authorization": f"Bearer {owner_session}"})
    assert listed.status_code == 200 and "web_api" in listed.json()["scopes"]
    created = client.post("/api/agent_keys", headers={"Authorization": f"Bearer {owner_session}"},
                          json={"name": "web access", "scopes": ["web_api"]})
    assert created.status_code == 200
    assert created.json()["key"]["scopes"] == ["web_api"]

    unlisted = "unlisted@example.test"
    U.create_user(unlisted, "test-password", role="user")
    unlisted_session = U.issue_token(unlisted)
    unlisted_list = client.get("/api/agent_keys", headers={"Authorization": f"Bearer {unlisted_session}"})
    assert unlisted_list.status_code == 200 and "web_api" not in unlisted_list.json()["scopes"]
    refused = client.post("/api/agent_keys", headers={"Authorization": f"Bearer {unlisted_session}"},
                          json={"name": "web access", "scopes": ["web_api"]})
    assert refused.status_code == 400

    admin = "admin@example.test"
    U.create_user(admin, "test-password", role="admin")
    monkeypatch.setenv("AGENT_WEB_API_ACCOUNTS", f"{OWNER},{admin}")
    admin_session = U.issue_token(admin)
    admin_list = client.get("/api/agent_keys", headers={"Authorization": f"Bearer {admin_session}"})
    assert admin_list.status_code == 200 and "web_api" not in admin_list.json()["scopes"]
    admin_refused = client.post("/api/agent_keys", headers={"Authorization": f"Bearer {admin_session}"},
                                json={"name": "web access", "scopes": ["web_api"]})
    assert admin_refused.status_code == 400


def test_disabled_and_revoked_keys_are_refused(web_api_env):
    client, _ = web_api_env
    token, record = mint(["web_api"])
    assert client.get("/api/me", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    U.update_user(OWNER, disabled=True)
    assert client.get("/api/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    U.update_user(OWNER, disabled=False)
    assert K.revoke_key(OWNER, record["id"])
    assert client.get("/api/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_admin_role_gate_and_direct_admin_dependency_still_refuse(web_api_env):
    client, _ = web_api_env
    token, _ = mint(["web_api"])
    headers = {"Authorization": f"Bearer  {token}"}
    assert client.get("/api/simulation/caches", headers=headers).status_code == 403
    assert client.get("/api/admin/security-test", headers=headers).status_code == 403


def test_web_key_quota_is_charged_once_and_audits_rate_rejection(web_api_env, monkeypatch):
    client, tmp_path = web_api_env
    monkeypatch.setenv("MCP_RATE_PER_MIN", "1")
    token, record = mint(["web_api"])
    headers = {"Authorization": f"Bearer {token}"}

    assert client.get("/api/me", headers=headers).status_code == 200
    assert len(K._minute[record["id"]]) == 1
    limited = client.get("/api/me", headers=headers)
    assert limited.status_code == 429
    assert int(limited.headers["retry-after"]) > 0
    rows = [json.loads(line) for line in (tmp_path / "mcp_audit.jsonl").read_text().splitlines()]
    assert [row["status"] for row in rows] == [200, 429]
    assert all(row["path"] == "/api/me" and row["key"] == record["id"] for row in rows)


def test_duplicate_authorization_headers_use_the_same_identity_for_quota_and_audit(web_api_env):
    client, tmp_path = web_api_env
    token, record = mint(["web_api"])
    response = client.get("/api/me", headers=[("Authorization", f"Bearer {token}"),
                                               ("Authorization", "Bearer unrelated")])
    assert response.status_code == 200
    assert response.json()["email"] == OWNER
    assert len(K._minute[record["id"]]) == 1
    rows = [json.loads(line) for line in (tmp_path / "mcp_audit.jsonl").read_text().splitlines()]
    assert len(rows) == 1 and rows[0]["key"] == record["id"]


def test_credential_bearing_options_request_is_audited(web_api_env):
    client, tmp_path = web_api_env
    token, record = mint(["web_api"])
    response = client.options("/api/me", headers={"Authorization": f"Bearer {token}"})
    rows = [json.loads(line) for line in (tmp_path / "mcp_audit.jsonl").read_text().splitlines()]
    assert len(rows) == 1
    assert {k: rows[0][k] for k in ("key", "path", "method", "status")} == {
        "key": record["id"], "path": "/api/me", "method": "OPTIONS", "status": response.status_code}


def test_header_redaction_covers_emk_credentials_and_oauth_stays_unchanged():
    from motor_ai_sim.log_redaction import redact
    from motor_ai_sim import mcp_discovery
    token = "emk_deadbeef_secret-value-that-must-not-appear"
    assert token not in redact(f"Authorization: Bearer {token}")
    assert "web_api" not in K.OAUTH_SCOPES
    assert K.DEFAULT_SCOPES == ("catalog:read", "machines:read")
    assert "web_api" not in {row["scope"] for row in mcp_discovery.capabilities()["scopes"]}
    assert "web_api" not in mcp_discovery.server_card([])["authentication"]["scopes"]


def test_expiration_is_enforced_when_record_has_an_expiry(web_api_env, monkeypatch):
    client, _ = web_api_env
    token, record = mint(["web_api"])
    path = K.store_path()
    raw = json.loads(path.read_text())
    raw["keys"][record["id"]]["expires_at"] = 1
    path.write_text(json.dumps(raw))
    assert client.get("/api/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_mcp_only_key_remains_valid_on_mcp_but_not_web_api(web_api_env):
    from contextlib import asynccontextmanager
    from motor_ai_sim import mcp_app
    from motor_ai_sim.session_activity import SessionContextMiddleware

    @asynccontextmanager
    async def lifespan(_app):
        async with mcp_app.lifespan():
            yield

    app = FastAPI(lifespan=lifespan)
    app.include_router(account_router)
    auth.install_role_gate(app)
    auth.install_web_api_key_middleware(app, allowed_origins=[])
    app.add_middleware(SessionContextMiddleware)
    # Match production: the MCP gate wraps the API gates and owns /mcp.
    mcp_app.install(app)
    token, _ = mint()
    with TestClient(app) as client:
        mcp_response = client.post(
            "/mcp", headers={"Authorization": f"Bearer {token}",
                              "Accept": "application/json, text/event-stream"},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        )
        assert mcp_response.status_code == 200
        assert client.get("/api/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_web_key_obeys_existing_freeze_and_wrong_region_guards(web_api_env, monkeypatch):
    client, tmp_path = web_api_env
    owner = "agent-user@example.test"
    monkeypatch.setenv("AGENT_WEB_API_ACCOUNTS", owner)
    U.create_user(owner, "test-password", role="user")
    token, record = mint(["web_api"], owner=owner)
    headers = {"Authorization": f"Bearer {token}"}
    users_path = tmp_path / "users.json"
    users = json.loads(users_path.read_text())
    users[owner]["region_freeze"] = {"on": True}
    users_path.write_text(json.dumps(users))

    assert client.get("/api/me", headers=headers).status_code == 200
    frozen = client.post("/api/write-test", headers=headers, json={})
    assert frozen.status_code == 423
    assert frozen.json()["detail"]["code"] == "account_migrating"

    users = json.loads(users_path.read_text())
    users[owner].pop("region_freeze")
    users[owner]["home_region"] = "us"
    users[owner]["region_guard"] = {"on": True}
    users_path.write_text(json.dumps(users))
    wrong_region = client.get("/api/me", headers=headers)
    assert wrong_region.status_code == 421
    assert wrong_region.json()["detail"]["code"] == "wrong_region"
    assert wrong_region.headers["x-motres-region"] == "eu"

    rows = [json.loads(line) for line in (tmp_path / "mcp_audit.jsonl").read_text().splitlines()]
    assert [row["status"] for row in rows] == [200, 423, 421]
    assert all(row["key"] == record["id"] for row in rows)
