"""A web_api agent key cannot manage agent credentials (2026-12-17): over HTTP it resolves to its owner, and without the guard it
could create, list or revoke the owner's keys (any scope) and decide an app's OAuth consent.  The person, signed in, still can."""
from __future__ import annotations

from tests.test_agent_key_web_api import OWNER, mint, web_api_env  # noqa: F401 - the fixture

from motor_ai_sim import agent_keys as K
from motor_ai_sim import users as U


def _h(token):
    return {"Authorization": f"Bearer {token}"}


def test_a_web_api_key_cannot_list_create_or_revoke_keys(web_api_env):
    client, _ = web_api_env
    token, record = mint(["web_api"])
    before = [(k["id"], k["active"], tuple(k["scopes"])) for k in K.list_keys(OWNER)]
    assert client.get("/api/agent_keys", headers=_h(token)).status_code == 403
    r = client.post("/api/agent_keys", headers=_h(token), json={"name": "more", "scopes": ["projects:write", "web_api"]})
    assert r.status_code == 403 and "signed in" in r.json()["detail"]
    assert client.delete(f"/api/agent_keys/{record['id']}", headers=_h(token)).status_code == 403
    assert client.get("/api/agent_keys/audit", headers=_h(token)).status_code == 403
    after = [(k["id"], k["active"], tuple(k["scopes"])) for k in K.list_keys(OWNER)]
    assert after == before                                               # nothing minted, nothing revoked


def test_the_signed_in_person_still_manages_keys(web_api_env):
    client, _ = web_api_env
    session = U.issue_token(OWNER)
    r = client.post("/api/agent_keys", headers=_h(session), json={"name": "mine", "scopes": ["catalog:read"]})
    assert r.status_code == 200 and r.json()["token"].startswith("emk_")
    kid = r.json()["key"]["id"]
    assert client.get("/api/agent_keys", headers=_h(session)).status_code == 200
    assert client.delete(f"/api/agent_keys/{kid}", headers=_h(session)).status_code == 200


def test_a_web_api_key_cannot_decide_or_revoke_an_apps_consent(web_api_env):
    from fastapi.testclient import TestClient
    from motor_ai_sim.routes import oauth as oauth_routes
    client, _ = web_api_env
    client.app.include_router(oauth_routes.router)
    c = TestClient(client.app)
    token, _rec = mint(["web_api"])
    assert c.get("/api/oauth/requests/r-x", headers=_h(token)).status_code == 403
    assert c.post("/api/oauth/requests/r-x", headers=_h(token), json={"approve": True}).status_code == 403
    assert c.get("/api/oauth/grants", headers=_h(token)).status_code == 403
    assert c.delete("/api/oauth/grants/g-x", headers=_h(token)).status_code == 403
