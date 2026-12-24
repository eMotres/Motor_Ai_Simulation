"""Sign-in upkeep: the address written to the session log, sign-in counters that outlive a restart, one password rule for every
way to set a password, one counter for every place that asks for the current one, the end of an account at every administrator's
route, the peer nonce table, headers of served images, limits on refused token requests."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from motor_ai_sim import agent_keys, auth_email as E, oauth as O, sessions as S, users as U
from motor_ai_sim.api import app
from motor_ai_sim.regions import peer as P
from motor_ai_sim.routes import oauth as R

ROOT = Path(__file__).resolve().parents[1]
WHO = "client@example.com"
PW = "correct horse battery"
CSP = "default-src 'none'"

client = TestClient(app)


@pytest.fixture()
def env(tmp_path, monkeypatch):
    from motor_ai_sim import auth as A
    monkeypatch.setattr(U, "_USERS_FILE", tmp_path / "users.json")
    monkeypatch.setattr(S, "_SESSIONS_FILE", tmp_path / ".sessions.json")
    monkeypatch.setattr(S, "_EVENTS_FILE", tmp_path / "auth_events.jsonl")
    monkeypatch.setenv("AUTH_SECRET", "test-secret-not-the-real-one")
    monkeypatch.setattr(A, "_ADMIN_EMAILS", {"owner@example.com"})
    monkeypatch.setattr(A, "AUTH_ENFORCE", False)
    monkeypatch.setattr(S, "_last_touch", {})
    E.reset_limits()
    U.create_user(WHO, PW, role="user", name="Client")
    yield tmp_path
    E.reset_limits()


# ── the address in the session log ───────────────────────────────────────────

def test_a_session_keeps_the_visitors_address_not_the_proxys(env):
    for addr in ("203.0.113.7", "198.51.100.9"):
        r = client.post("/api/auth/login", headers={"X-Real-IP": addr}, json={"email": WHO, "password": PW})
        assert r.status_code == 200, r.text
    kept = {r["ip"] for r in S._load().values()}
    assert len(kept) == 2 and "" not in kept


# ── renewal ──────────────────────────────────────────────────────────────────

def test_only_a_token_of_a_session_is_renewed(env):
    left = 3 * 86400                                    # inside the renewal window
    sid = S.create(WHO, expires=time.time() + left, login_method="password")
    for tok, renewed in ((U.issue_token(WHO, sid=sid, ttl_s=left), True), (U.issue_token(WHO, ttl_s=left), False)):
        me = client.get("/api/me", headers={"Authorization": f"Bearer {tok}"}).json()
        assert me["email"] == WHO and ("renewedToken" in me) is renewed


# ── sign-in counters ─────────────────────────────────────────────────────────

def test_the_account_counter_outlives_a_restart(env):
    for _ in range(E.LOGIN_ACCOUNT.max_hits):
        E.LOGIN_ACCOUNT.hit(WHO)
    assert E.LOGIN_ACCOUNT.blocked(WHO)
    L = E.LOGIN_ACCOUNT
    fresh = E.Limiter(L.max_hits, L.window_s, L.lock_s, store="login_account")     # a new process
    assert fresh.blocked(WHO) and not fresh.blocked("other@example.com")
    assert WHO not in (env / ".sign_in_limits.json").read_text(encoding="utf-8")
    fresh.clear(WHO)
    assert not E.LOGIN_ACCOUNT.blocked(WHO)


def test_a_store_that_cannot_be_written_still_counts_in_memory(env, monkeypatch):
    from motor_ai_sim import json_store

    def _fail(*_a, **_k):
        raise OSError("read-only")
    monkeypatch.setattr(json_store, "mutate_json", _fail)
    for _ in range(E.LOGIN_ACCOUNT.max_hits):
        E.LOGIN_ACCOUNT.hit(WHO)
    assert E.LOGIN_ACCOUNT.blocked(WHO)


@pytest.mark.parametrize("store", ["", "test_overflow"])
def test_a_full_table_gives_up_its_oldest_keys_only(env, monkeypatch, store):
    lim = E.Limiter(max_hits=1, window_s=900.0, lock_s=900.0, store=store)
    lim.MAX_KEYS = 20
    t0 = time.time()
    for i in range(21):
        monkeypatch.setattr(E.time, "time", lambda i=i: t0 + i)
        lim.hit(f"k{i}")
    assert not lim.blocked("k0") and all(lim.blocked(f"k{i}") for i in range(3, 21))


# ── one password rule ────────────────────────────────────────────────────────

@pytest.mark.parametrize("bad", ["ninechars", "1234567890", "aaaaaaaaaaaa", "new.person@example.com", ""])
def test_every_way_to_set_a_password_applies_the_same_rule(env, bad):
    new = "new.person@example.com"
    with pytest.raises(U.PasswordPolicyError):
        U.create_user(new, bad)
    U.create_user(new, PW)
    with pytest.raises(U.PasswordPolicyError):
        U.set_password(new, bad)
    assert U.check_login(new, PW) is not None


# ── the current password, asked again ────────────────────────────────────────

@pytest.mark.parametrize("path, body", [
    ("/api/auth/password", lambda pw: {"old_password": pw, "new_password": "another good password"}),
    ("/api/account/deletion", lambda pw: {"password": pw}),
])
def test_a_wrong_current_password_counts_like_a_failed_sign_in(env, path, body):
    r = client.post("/api/auth/login", json={"email": WHO, "password": PW})
    h = {"Authorization": "Bearer " + r.json()["token"]}
    for i in range(E.LOGIN_ACCOUNT.max_hits):
        assert client.post(path, headers=h, json=body(f"not the password {i}")).status_code == 403
    assert client.post(path, headers=h, json=body(PW)).status_code == 429
    assert client.post("/api/auth/login", json={"email": WHO, "password": PW}).status_code == 429       # the same counter
    assert client.get("/api/me", headers=h).json()["email"] == WHO                                      # the session goes on


# ── the end of an account ────────────────────────────────────────────────────

BOSS = "owner@example.com"


def _everything_of(who):
    """A session, an agent key and a connected app of the account -> what each of them is answered with now."""
    sid = S.create(who, expires=time.time() + 86400, login_method="password")
    session, key, out = U.issue_token(who, sid=sid), agent_keys.create_key(who, "k")[0], {}

    def seed(d):
        g = {"id": "g1", "client_id": "c1", "owner": who, "scopes": list(agent_keys.DEFAULT_SCOPES)}
        d["grants"]["g1"] = g
        out.update(O._mint(g))
    O._mutate(seed)

    def works():
        me = client.get("/api/me", headers={"Authorization": f"Bearer {session}"}).json()
        return [bool(me.get("email")), agent_keys.verify("Bearer " + key)[1] == "ok", O.verify_access(out["access_token"])[1] == "ok"]
    return works


def _boss():
    return {"Authorization": "Bearer " + U.issue_token(BOSS, sid=S.create(BOSS, expires=time.time() + 86400, login_method="password"))}


def test_disabling_ends_everything_and_enabling_gives_nothing_back(env):
    U.create_user(BOSS, PW, role="admin")
    works = _everything_of(WHO)
    assert works() == [True, True, True]
    for off in (True, False):
        r = client.post(f"/api/admin/users/{WHO}/disable", headers=_boss(), json={"disabled": off})
        assert r.status_code == 200 and U.get_user(WHO)["disabled"] is off
        assert works() == [False, False, False]


def test_a_withdrawn_invite_ends_everything(env):
    U.create_user(BOSS, PW, role="admin")
    U.invite_user("guest@example.com", by=BOSS)
    works = _everything_of("guest@example.com")
    assert works() == [True, True, True]
    assert client.delete("/api/admin/invites/guest@example.com", headers=_boss()).status_code == 200
    assert works() == [False, False, False]


def test_a_key_needs_an_account_behind_it(env):
    works = _everything_of(WHO)
    U.delete_user(WHO)
    assert works() == [False, False, False]
    assert U.get_user(BOSS) is None                                         # a listed administrator needs no record
    assert agent_keys.verify("Bearer " + agent_keys.create_key(BOSS, "k")[0])[1] == "ok"


# ── the peer nonce table ─────────────────────────────────────────────────────

def test_a_nonce_is_kept_until_its_request_goes_stale(monkeypatch):
    secret = "s" * 40
    for k, v in (("MOTRES_REGION", "eu"), ("MOTRES_PEER_URL", "http://peer.invalid:8001"),
                 ("MOTRES_PEER_HMAC_SECRET", secret)):
        monkeypatch.setenv(k, v)
    P.reset_nonces()
    path, t = "/api/peer/v1/health", time.time()
    first = P.sign_headers("GET", path, secret=secret, region="us")
    assert P.verify("GET", path, first, now=t) == (True, "ok")
    P._NONCES.update({f"other-{i}": t + P.SKEW_S for i in range(20000)})
    P._NONCES["gone"] = t - 1
    assert P.verify("GET", path, P.sign_headers("GET", path, secret=secret, region="us"), now=t) == (True, "ok")
    assert P.verify("GET", path, first, now=t) == (False, "replay")
    assert "gone" not in P._NONCES
    P.reset_nonces()


# ── headers ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("conf", ["deploy/nginx.conf", "web/nginx.conf"])
def test_every_proxied_location_empties_the_internal_header(conf):
    text = re.sub(r"(?m)^\s*#.*$", "", (ROOT / conf).read_text(encoding="utf-8"))
    blocks = [b for b in re.split(r"(?m)^\s*location ", text)[1:] if re.search(r"(?m)^\s*proxy_pass ", b)]
    assert blocks and all('proxy_set_header X-Motres-Internal "";' in b for b in blocks)


def test_served_images_open_as_images_only(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from motor_ai_sim.routes import controller as C, geometry as G
    from motor_ai_sim.services import dimension_sheet as D
    (tmp_path / "img").mkdir()
    (tmp_path / "img" / "x.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>", encoding="utf-8")
    monkeypatch.setattr(C._dev, "devices_dir", lambda: tmp_path)
    monkeypatch.setattr(C._dev, "get_device", lambda part: SimpleNamespace(part=part, doc={"image": "x.svg"}))
    monkeypatch.setattr(D, "build_dimension_sheet", lambda *a, **k: b"<svg xmlns='http://www.w3.org/2000/svg'/>")
    monkeypatch.setattr(G, "_dimsheet_cache", {})
    for r in (client.get("/api/controller/devices/X/image"), client.get("/api/geometry/dimension_sheet")):
        assert r.status_code == 200, r.text
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["content-security-policy"].startswith(CSP) and "sandbox" in r.headers["content-security-policy"]


# ── refused token requests ───────────────────────────────────────────────────

@pytest.fixture()
def oauth(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_keys, "_config_dir", lambda: tmp_path)
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://aerostator.com")
    E.reset_limits()
    a = FastAPI()
    a.include_router(R.router)
    with TestClient(a) as c:
        yield c
    E.reset_limits()


def _token(c, grant, cid="cid-1", ip="203.0.113.7"):
    return c.post("/oauth/token", headers={"X-Real-IP": ip}, data={"grant_type": grant, "client_id": cid})


def test_refused_token_requests_stop_but_a_valid_refresh_is_served(oauth, monkeypatch):
    def _answer(form, _auth):
        if form.get("refresh_token") == "good":
            return {"access_token": "t"}
        raise O.OAuthError("invalid_grant")
    monkeypatch.setattr(R._o, "token", _answer)
    for _ in range(E.OAUTH_TOKEN_CLIENT.max_hits):
        assert _token(oauth, "authorization_code").status_code == 400
    r = _token(oauth, "authorization_code")
    assert r.status_code == 429 and r.headers.get("retry-after")
    assert _token(oauth, "refresh_token").status_code == 429
    good = {"grant_type": "refresh_token", "client_id": "cid-1", "refresh_token": "good"}
    assert oauth.post("/oauth/token", headers={"X-Real-IP": "203.0.113.7"}, data=good).status_code == 200
    assert _token(oauth, "authorization_code", cid="cid-2").status_code == 400          # another client at that address
    assert _token(oauth, "authorization_code", ip="198.51.100.9").status_code == 400    # the same client elsewhere


def test_served_and_malformed_token_requests_are_not_counted(oauth, monkeypatch):
    monkeypatch.setattr(R._o, "token", lambda *_a: {"access_token": "t"})
    for _ in range(E.OAUTH_TOKEN_CLIENT.max_hits + 1):
        assert _token(oauth, "refresh_token").status_code == 200

    def _bad(*_a):
        raise O.OAuthError("unsupported_grant_type")
    monkeypatch.setattr(R._o, "token", _bad)
    for _ in range(E.OAUTH_TOKEN_CLIENT.max_hits + 1):
        assert _token(oauth, "password").status_code == 400
