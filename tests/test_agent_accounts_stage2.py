"""Security boundaries for admin-managed passwordless agent accounts."""
from email.message import EmailMessage
import json
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from motor_ai_sim import agent_keys as K, auth, auth_email as E, users as U
from motor_ai_sim.routes.account import router as account_router
from motor_ai_sim.routes.agent_keys import admin_router, router as own_keys
from motor_ai_sim.routes.auth_local import router as auth_router

ADMIN, HUMAN = "admin@example.test", "human@example.test"
AGENTS = tuple(f"agent{i}@example.test" for i in range(1, 5))



@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MCP_KEYS_DIR", str(tmp_path))
    monkeypatch.setenv("ADMIN_AUDIT_FILE", str(tmp_path / "admin_audit.jsonl"))
    monkeypatch.setenv("AUTH_SECRET", "stage-two-test-secret-long-enough")
    monkeypatch.setenv("AGENT_WEB_API_ACCOUNTS", "")
    monkeypatch.setenv("PUBLIC_EXHIBIT", "0")
    monkeypatch.setattr(U, "_USERS_FILE", tmp_path / "users.json")
    monkeypatch.setattr(auth, "AUTH_ENFORCE", True)
    monkeypatch.setattr(auth, "_ADMIN_EMAILS", {ADMIN})
    U.create_user(ADMIN, "admin-password", role="admin")
    U.create_user(HUMAN, "human-password", role="user")
    K.reset_quotas(); K._touched.clear()
    app = FastAPI()
    for router in (admin_router, own_keys, account_router, auth_router):
        app.include_router(router)
    auth.install_role_gate(app)
    auth.install_web_api_key_middleware(app, allowed_origins=[])
    from motor_ai_sim.session_activity import SessionContextMiddleware
    app.add_middleware(SessionContextMiddleware)
    with TestClient(app) as client:
        yield client, tmp_path


def bearer(email):
    return {"Authorization": "Bearer " + U.issue_token(email)}


def create_agents(client):
    for i, email in enumerate(AGENTS):
        r = client.post("/api/auth/users/agent", headers=bearer(ADMIN),
                        json={"email": email, "name": f"Agent {i+1}",
                              "role": "engineer" if i == 0 else "user"})
        assert r.status_code == 200, r.text


def test_admin_creation_passwordless_and_authorized(env):
    client, _ = env
    assert client.post("/api/auth/users/agent", json={"email": AGENTS[0]}).status_code == 401
    assert client.post("/api/auth/users/agent", headers=bearer(HUMAN), json={"email": AGENTS[0]}).status_code == 403
    create_agents(client)
    forbidden = {"pw_hash", "pw_salt", "pw_iters", "pw_algo", "has_password"}
    for email in AGENTS:
        assert U._load()[email]["kind"] == "agent"
        assert forbidden.isdisjoint(U._load()[email])
    assert client.post("/api/auth/users/agent", headers=bearer(ADMIN),
                       json={"email": "bad@example.test", "role": "admin"}).status_code == 422


def test_password_register_reset_are_unknown_noops(env, monkeypatch):
    client, _ = env; create_agents(client)
    sent = []
    monkeypatch.setattr(E, "send", lambda *a, **k: sent.append((a, k)) or True)
    a = client.post("/api/auth/login", json={"email": AGENTS[0], "password": "wrong-password"})
    b = client.post("/api/auth/login", json={"email": "missing@example.test", "password": "wrong-password"})
    assert (a.status_code, a.json()) == (b.status_code, b.json())
    form = {"password": "valid-password-123", "name": "Someone", "accept_terms": True,
            "terms_version": "test", "accept_label": "test"}
    a = client.post("/api/auth/register", json={**form, "email": AGENTS[0]})
    assert sent == []
    b = client.post("/api/auth/register", json={**form, "email": "fresh-unknown@example.test"})
    assert (a.status_code, a.json()) == (b.status_code, b.json())
    assert sent and sent[-1][0][0] == "fresh-unknown@example.test"
    sent.clear()
    before = json.dumps(U._load()[AGENTS[0]], sort_keys=True)
    a = client.post("/api/auth/reset/request", json={"email": AGENTS[0]})
    b = client.post("/api/auth/reset/request", json={"email": "absent@example.test"})
    assert (a.status_code, a.json()) == (b.status_code, b.json())
    assert json.dumps(U._load()[AGENTS[0]], sort_keys=True) == before
    assert sent == []


def test_admin_keys_hash_once_audit_role_and_revoke(env):
    client, tmp_path = env; create_agents(client)
    made = client.post(f"/api/auth/users/{AGENTS[0]}/agent-keys", headers=bearer(ADMIN),
                       json={"name": "primary", "scopes": ["web_api"]})
    assert made.status_code == 200 and made.headers["cache-control"] == "no-store"
    token, kid = made.json()["token"], made.json()["key"]["id"]
    stored = json.loads((tmp_path / "agent_keys.json").read_text(encoding="utf-8"))
    private = stored["keys"][kid]
    assert private["owner"] == AGENTS[0]
    assert private["hash"] == K._hash(token.split("_", 2)[2])
    assert token not in json.dumps(stored)
    assert "hash" not in made.json()["key"]
    listed = client.get(f"/api/auth/users/{AGENTS[0]}/agent-keys", headers=bearer(ADMIN))
    assert listed.status_code == 200
    assert "token" not in json.dumps(listed.json()) and "hash" not in json.dumps(listed.json())
    me = client.get("/api/me", headers={"Authorization": "Bearer " + token})
    assert (me.status_code, me.json()["email"], me.json()["role"], me.json()["isAdmin"]) == (200, AGENTS[0], "engineer", False)
    audit = (tmp_path / "admin_audit.jsonl").read_text(encoding="utf-8")
    assert "agent_key.create" in audit and token not in audit
    assert client.delete(f"/api/auth/users/{AGENTS[1]}/agent-keys/{kid}", headers=bearer(ADMIN)).status_code == 404
    assert client.delete(f"/api/auth/users/{AGENTS[0]}/agent-keys/{kid}", headers=bearer(ADMIN)).status_code == 200
    assert client.get("/api/me", headers={"Authorization": "Bearer " + token}).status_code == 401


def test_key_routes_refuse_anon_human_target_and_agent_self_service(env):
    client, _ = env; create_agents(client)
    target = f"/api/auth/users/{AGENTS[0]}/agent-keys"
    for headers, expected in (({}, 401), (bearer(HUMAN), 403)):
        assert client.get(target, headers=headers).status_code == expected
        assert client.post(target, headers=headers, json={}).status_code == expected
        assert client.delete(target + "/unknown", headers=headers).status_code == expected
    assert client.post(f"/api/auth/users/{HUMAN}/agent-keys", headers=bearer(ADMIN), json={}).status_code == 404
    made = client.post(f"/api/auth/users/{AGENTS[0]}/agent-keys", headers=bearer(ADMIN),
                       json={"scopes": ["web_api"]}).json()
    h = {"Authorization": "Bearer " + made["token"]}
    assert client.get("/api/agent_keys", headers=h).status_code in (401, 403)
    assert client.post("/api/agent_keys", headers=h, json={}).status_code in (401, 403)
    assert client.delete(f"/api/agent_keys/{made['key']['id']}", headers=h).status_code in (401, 403)


def test_no_role_password_session_or_env_elevation(env, monkeypatch):
    client, _ = env; create_agents(client); email = AGENTS[0]
    for role in ("admin", "oem"):
        with pytest.raises(ValueError): U.update_user(email, role=role)
        with pytest.raises(ValueError): U.invite_user(email, role=role)
    for action in (lambda: U.set_password(email, "new-password"),
                   lambda: U.reset_password(email, "new-password"), lambda: U.issue_token(email)):
        with pytest.raises(ValueError): action()
    monkeypatch.setattr(auth, "AUTH_ENFORCE", False)
    monkeypatch.setattr(auth, "_ADMIN_EMAILS", {email})
    monkeypatch.setattr(auth, "ADMIN_OWNER", email)
    assert not auth.principal_is_admin(email)
    assert not auth.allowlist_elevates(email, U.get_user(email))
    token, _ = K.create_key(email, "env role", ["web_api"])
    me = client.get("/api/me", headers={"Authorization": "Bearer " + token})
    assert (me.status_code, me.json()["role"], me.json()["isAdmin"]) == (200, "engineer", False)
    # An env-listed agent is not a backup admin: the last real admin remains protected.
    with pytest.raises(U.RoleProtected):
        U.update_user(ADMIN, role="user")
    monkeypatch.setattr(auth, "_verify_google_token", lambda _token: {
        "sub": "google-sub", "email": email, "email_verified": True})
    raw_google = auth.resolve_user_detail("Bearer raw-google-token")
    assert raw_google["user"] is None
    # Corrupt legacy role text must be clamped at every public/auth boundary.
    raw = U._load(); raw[email]["role"] = "admin"; U._save(raw)
    assert U.public_user(email)["role"] == "user"
    assert auth._registry_role(email) == "user"


def test_mail_sink_all_headers_and_registry_failure(env, monkeypatch):
    client, _ = env; create_agents(client); touched = []
    monkeypatch.setattr(E, "_relay", lambda: False)
    monkeypatch.setattr(E, "_env", lambda k, default="": {"SMTP_USER": "sender@example.test", "SMTP_PASS": "secret"}.get(k, default))
    monkeypatch.setattr(E.smtplib, "SMTP", lambda *a, **k: touched.append("smtp"))
    for header in ("To", "Cc", "Bcc", "Resent-To", "Resent-Cc", "Resent-Bcc"):
        msg = EmailMessage(); msg["From"] = HUMAN; msg[header] = f"{HUMAN}, {AGENTS[0]}"; msg["Subject"] = "blocked"
        with pytest.raises(RuntimeError): E.deliver(msg)
    assert touched == []
    monkeypatch.setattr(U, "_load", lambda: (_ for _ in ()).throw(RuntimeError("busy")))
    msg = EmailMessage(); msg["To"] = HUMAN; msg["Subject"] = "fail closed"
    with pytest.raises(RuntimeError): E.deliver(msg)
    assert touched == []


def test_digest_and_production_recipient_filters(env):
    client, _ = env; create_agents(client)
    from motor_ai_sim.digest import build as DB
    from motor_ai_sim.production import revision_alert as RA
    production = {"die": "x", "config": "y", "members": [
        {"email": AGENTS[0], "role": "engineer"}, {"email": HUMAN, "role": "owner"}]}
    assert {r["email"] for r in RA.recipients(production)} == {HUMAN}
    group = DB.production_group(production)
    recipients, skipped = DB.resolve_recipients(group, {"recipients": "all"}, locales={})
    assert {r["email"] for r in recipients} == {HUMAN}
    assert any(r["email"] == AGENTS[0] for r in skipped)


def test_secondary_mail_paths_never_call_delivery_for_agent(env, monkeypatch, tmp_path):
    client, _ = env; create_agents(client)
    from motor_ai_sim import mailing, notify
    from motor_ai_sim.development import routes as DR
    from motor_ai_sim.owner_report import send as OR
    from motor_ai_sim.regions import relay
    calls = []

    monkeypatch.setattr(E, "send", lambda *a, **k: calls.append(("development", a[0])))
    DR._notify_added_member("missing-project", AGENTS[0], {"email": ADMIN, "role": "admin"})
    assert calls == []

    monkeypatch.setenv("NOTIFY_TO", f"{HUMAN},{AGENTS[0]}")
    monkeypatch.setenv("SMTP_USER", HUMAN); monkeypatch.setenv("SMTP_PASSWORD", "secret")
    monkeypatch.setattr("motor_ai_sim.regions.relay.relay_enabled", lambda: False)
    monkeypatch.setattr(notify.smtplib, "SMTP", lambda *a, **k: calls.append(("notify", a)))
    assert notify._send_email("subject", "body") is False
    assert not [x for x in calls if x[0] == "notify"]
    monkeypatch.setenv("OWNER_REPORT_TO", AGENTS[0])
    monkeypatch.setattr(auth, "_ADMIN_EMAILS", {ADMIN, AGENTS[0]})
    assert AGENTS[0] not in OR.recipients()

    msg = EmailMessage(); msg["To"] = AGENTS[0]; msg["Subject"] = "blocked"
    monkeypatch.setattr(relay, "_ask", lambda *a, **k: calls.append(("relay", a)))
    with pytest.raises(relay.RelayError): relay.send_mail(msg)
    assert not [x for x in calls if x[0] == "relay"]

    plan = mailing.Plan("test", [mailing.Recipient(AGENTS[0], "Agent", "en")], [])
    def build(_recipient):
        out = EmailMessage(); out["To"] = AGENTS[0]; out["Message-ID"] = "<test@example.test>"; return out
    result = mailing.send(plan, deliver=lambda _m: calls.append(("mailing", "sent")),
                          log_file=tmp_path / "send.jsonl", base_url="https://example.test",
                          api_base=None, sender=HUMAN, delay_s=0, build=build)
    assert result["sent"] == 0 and not [x for x in calls if x[0] == "mailing"]
