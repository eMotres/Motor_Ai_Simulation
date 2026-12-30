"""Agent accounts may START calculations while SOLVE_ADMIN_ONLY is on (owner 2026-11-29: agents compute through the web
interface under agent1..4 - "главное чтобы всё считалось").

Pinned: an agent account (registry ``kind: agent``, engineer) with a ``web_api`` key passes every solve route at its old tier
capped at engineer; the same key's account stays refused on admin-only routes that are not solves; a disabled agent and a human
engineer stay refused with ``solve.admin_only``; the queue's own lock and ``/api/me canSolve`` agree.  No solver runs."""
from __future__ import annotations

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from motor_ai_sim import agent_keys as K
from motor_ai_sim import auth
from motor_ai_sim import users as U

AGENT, ENG = "agent1@example.test", "eng@example.test"
ROUTES = [("GET", "/api/propellers/mission"), ("POST", "/api/coupled/run"), ("POST", "/api/simulation/run"),
          ("GET", "/api/simulation/physics/fem_transient"), ("POST", "/api/controller/solve"),
          ("POST", "/api/optimization/scan"), ("POST", "/api/optimization/descent/start"), ("POST", "/api/optimization/auto"),
          ("POST", "/api/static3d/runs"), ("POST", "/api/static3d/runs/mesh")]
#: optimisation routes that are not solves but belong to running one (owner 2026-11-29: «да, открой агентам и оптимизацию»)
OPT_ADMIN = [("POST", "/api/optimization/scan/cancel"), ("POST", "/api/optimization/scan/apply_point"),
             ("POST", "/api/optimization/saved"), ("POST", "/api/optimization/saved/last"),
             ("POST", "/api/optimization/run-settings/resolve"), ("POST", "/api/optimization/auto/plan"),
             # beside the start of a 3-D run (owner 2026-12-28): the plan the page asks for first, and the cancel
             ("POST", "/api/static3d/runs/plan"), ("POST", "/api/static3d/runs/r3d-20261228T151600-ab12/cancel")]
OPT_KEPT_ADMIN = [("POST", "/api/optimization/scan/clear_cache"), ("POST", "/api/optimization/saved/rebuild"),
                  ("DELETE", "/api/optimization/saved/s1"), ("PUT", "/api/sweep/config"),
                  ("DELETE", "/api/static3d/runs/r3d-20261228T151600-ab12"), ("POST", "/api/static3d/runs/r3d-20261228T151600-ab12/plan"),
                  ("POST", "/api/static3d/passport/adopt"),
                  ("POST", "/api/static3d/points"), ("DELETE", "/api/static3d/points")]


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MCP_KEYS_DIR", str(tmp_path))
    monkeypatch.setattr(U, "_USERS_FILE", tmp_path / "users.json")
    monkeypatch.setenv("AUTH_SECRET", "test-secret-not-the-real-one")
    monkeypatch.delenv("MOTRES_SOLVE_ADMIN_ONLY", raising=False)              # the default: closed
    monkeypatch.setattr(auth, "AUTH_ENFORCE", True)
    monkeypatch.setattr(auth, "_ADMIN_EMAILS", {"owner@example.test"})
    U.create_agent_user(AGENT, role="engineer", name="Agent 1")
    U.create_user(ENG, "password-engineer", role="engineer")
    K.reset_quotas()
    token, _ = K.create_key(AGENT, "solve test", scopes=["web_api"])
    app = FastAPI()
    for method, path in ROUTES + OPT_ADMIN + OPT_KEPT_ADMIN + [("GET", "/api/simulation/caches")]:
        app.add_api_route(path, lambda: {"ran": True}, methods=[method])
    auth.install_role_gate(app)
    auth.install_web_api_key_middleware(app, allowed_origins=[])
    with TestClient(app) as client:
        yield client, {"Authorization": f"Bearer {token}"}, {"Authorization": f"Bearer {U.issue_token(ENG)}"}


@pytest.mark.parametrize("route", ROUTES)
def test_agent_account_passes_solve_routes_and_a_human_engineer_does_not(env, route):
    client, agent, eng = env
    method, path = route
    r = client.request(method, path, headers=agent, json={} if method == "POST" else None)
    assert r.status_code == 200 and r.json() == {"ran": True}, (route, r.status_code, r.text)
    r = client.request(method, path, headers=eng, json={} if method == "POST" else None)
    assert r.status_code == 403 and r.json()["code"] == "solve.admin_only"


def test_agent_account_stays_refused_on_admin_routes_that_are_not_solves(env):
    client, agent, _ = env
    assert not auth.is_solve_route("GET", "/api/simulation/caches")
    assert client.get("/api/simulation/caches", headers=agent).status_code == 403


@pytest.mark.parametrize("route", OPT_ADMIN)
def test_agent_account_runs_the_rest_of_an_optimisation_and_a_human_engineer_does_not(env, route):
    client, agent, eng = env
    method, path = route
    assert client.request(method, path, headers=agent, json={}).json() == {"ran": True}, route
    assert client.request(method, path, headers=eng, json={}).status_code == 403


@pytest.mark.parametrize("route", OPT_KEPT_ADMIN)
def test_maintenance_deletion_and_settings_writes_stay_admin_for_agents(env, route):
    client, agent, _ = env
    method, path = route
    assert client.request(method, path, headers=agent, json={} if method != "DELETE" else None).status_code == 403, route


def test_disabled_agent_is_not_exempt(env):
    assert auth.solve_exempt_account(AGENT) is True
    store = U._load(); store[AGENT]["disabled"] = True; U._save(store)
    assert auth.solve_exempt_account(AGENT) is False
    assert auth.solve_exempt_account(ENG) is False and auth.solve_exempt_account("") is False


def test_queue_lock_lets_the_agent_account_in(env):
    from motor_ai_sim import jobs as J
    from motor_ai_sim import workspace as WSP

    @J.queued("test.agent_solve")
    def start():
        return {"ran": True}

    with WSP.use_caller({"id": AGENT, "role": "engineer", "is_admin": False}):
        assert start()["ran"] is True
    with WSP.use_caller({"id": ENG, "role": "engineer", "is_admin": False}):
        with pytest.raises(HTTPException):
            start()
