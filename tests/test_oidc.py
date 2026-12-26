"""One sign-in for our own applications (motor_ai_sim.oidc): what a client gets, what it does not get, and when it ends."""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import socket
import time
from urllib.parse import parse_qs, urlencode, urlsplit

import jwt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from motor_ai_sim import agent_keys, auth, auth_email as E, chat_calls as CC, legal_texts as LT, oauth as O, oidc as C, sessions as S, users as U
from motor_ai_sim import client_ip, sign_on_people as P
from motor_ai_sim.routes import account as RA
from motor_ai_sim.routes import auth_local as RL
from motor_ai_sim.routes import chat_integration as CI
from motor_ai_sim.routes import oauth as R

SHIPPED_REFRESH = {c: v["refresh"] for c, v in C.CLIENTS.items()}
ISS = "https://aerostator.com"
SECRET = {c: f"secret-of-{c}-" + "x" * 30 for c in C.CLIENTS}
WHO, PW = "ann@example.com", "correct horse battery"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_keys, "_config_dir", lambda: tmp_path)
    monkeypatch.setattr(U, "_USERS_FILE", tmp_path / "users.json")
    monkeypatch.setenv("AUTH_SECRET", "a" * 64)
    monkeypatch.setattr(S, "_SESSIONS_FILE", tmp_path / ".sessions.json")
    monkeypatch.setattr(S, "_EVENTS_FILE", tmp_path / "auth_events.jsonl")
    monkeypatch.setenv("PUBLIC_BASE_URL", ISS)
    monkeypatch.setenv("OIDC_ENABLED", "1")
    monkeypatch.setenv("OIDC_COOKIE", "1")
    monkeypatch.setenv("OIDC_CLIENTS", "chat,shop,erp")
    monkeypatch.delenv("OIDC_KEYS_FILE", raising=False)
    for c, s in SECRET.items():
        monkeypatch.setenv(f"OIDC_CLIENT_{c.upper()}_SECRET_SHA256", hashlib.sha256(s.encode()).hexdigest())
    monkeypatch.setitem(C.CLIENTS["chat"], "refresh", True)     # nobody has it as shipped (below); the server can still do it
    E.reset_limits()
    monkeypatch.setenv("MOTRES_REGION_DIRECTORY_FILE", str(tmp_path / "region_directory.json"))
    for v in ("MOTRES_REGION", "MOTRES_REGION_GUARD"):
        monkeypatch.delenv(v, raising=False)
    U.create_user(WHO, PW, name="Ann Example")
    U.mark_verified(WHO)
    yield tmp_path
    E.reset_limits()


@pytest.fixture
def web(env):
    app = FastAPI()
    for r in (R.router, RA.router, RL.router, CI.router):
        app.include_router(r)
    with TestClient(app, base_url=ISS, follow_redirects=False) as c:
        yield c


def _login(email=WHO, method="password", proof_at=None):
    """A signed-in person -> (sid, header)."""
    sid = S.create(email, expires=time.time() + 86400, login_method=method, proof_at=proof_at)
    return sid, {"Authorization": f"Bearer {U.issue_token(email, sid)}"}


def _params(cid="erp", **kw):
    ver = secrets.token_urlsafe(48)
    ch = base64.urlsafe_b64encode(hashlib.sha256(ver.encode()).digest()).rstrip(b"=").decode()
    p = {"client_id": cid, "redirect_uri": C.CLIENTS[cid]["redirect_uris"][0], "response_type": "code", "scope": "openid email profile",
         "state": "st", "nonce": "no", "code_challenge": ch, "code_challenge_method": "S256", **kw}
    return ver, {k: v for k, v in p.items() if v is not None}


def _q(url):
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


def _rid(r):
    assert r.status_code == 302 and r.headers["location"].startswith("/agent-consent?request="), r.text
    return _q(r.headers["location"])["request"]


def _token(web, cid, ver, code, **kw):
    f = {"grant_type": "authorization_code", "code": code, "code_verifier": ver, "client_id": cid, "client_secret": SECRET[cid],
         "redirect_uri": C.CLIENTS[cid]["redirect_uris"][0], **kw}
    return web.post("/oauth/token", data=f)


def _sign_on(web, cid="erp", hdr=None, **kw):
    """The whole way -> the token answer."""
    hdr = hdr or _login()[1]
    ver, p = _params(cid, **kw)
    web.cookies.clear()                                 # another browser: the cookie of an earlier sign-on would answer at once
    rid = _rid(web.get("/oauth/authorize", params=p))
    j = web.post(f"/api/oauth/requests/{rid}/sign-on", headers=hdr).json()
    r = _token(web, cid, ver, _q(j["redirect"])["code"])
    assert r.status_code == 200, r.text
    return r.json()


def _claims(web, tok, cid="erp"):
    keys = {k["kid"]: jwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(k)) for k in web.get("/oauth/jwks").json()["keys"]}
    return jwt.decode(tok, keys[jwt.get_unverified_header(tok)["kid"]], algorithms=["RS256"], audience=cid, issuer=ISS)


# ── off by default ───────────────────────────────────────────────────────────

def test_off_means_nothing_changed(web, env, monkeypatch):
    monkeypatch.delenv("OIDC_ENABLED")
    for p in ("/oauth/jwks", "/oauth/userinfo", "/oauth/logout"):
        assert web.get(p).status_code == 404
    r = web.get("/oauth/authorize", params=_params()[1])
    assert r.status_code == 400 and r.json()["error"] == "invalid_client"
    assert "set-cookie" not in web.get("/api/me", headers=_login()[1]).headers
    assert not O.store_path().exists() and not C.keys_path().exists()
    a, b = (web.get(f"/.well-known/{n}") for n in ("oauth-authorization-server", "openid-configuration"))
    assert a.json() == O.authorization_server_metadata()
    assert b.status_code == 200 and b.content == a.content and dict(b.headers) == dict(a.headers)


def test_a_client_is_off_without_its_switch_or_its_secret(web, monkeypatch):
    monkeypatch.setenv("OIDC_CLIENTS", "chat")
    assert C.is_client("chat") and not C.is_client("erp")
    monkeypatch.delenv("OIDC_CLIENT_CHAT_SECRET_SHA256")
    assert not C.is_client("chat")


def test_metadata_says_what_the_server_does(web):
    m = web.get("/.well-known/openid-configuration").json()
    assert m["issuer"] == ISS and m["id_token_signing_alg_values_supported"] == ["RS256"]
    was = O.authorization_server_metadata()
    assert {k: m[k] for k in was} == was                # an MCP client that reads this address finds what it found before
    assert web.get("/.well-known/oauth-authorization-server").json() == was
    assert {"jwks_uri", "userinfo_endpoint", "end_session_endpoint", "subject_types_supported"} <= set(m)
    k = web.get("/oauth/jwks").json()["keys"]
    assert len(k) == 1 and set(k[0]) == {"kty", "use", "alg", "kid", "n", "e"}


# ── the sign-on ──────────────────────────────────────────────────────────────

def test_the_whole_way(web):
    sid, hdr = _login()
    out = _sign_on(web, hdr=hdr)
    c = _claims(web, out["id_token"])
    assert c["email"] == WHO and c["email_verified"] is True and c["name"] == "Ann Example" and c["nonce"] == "no"
    assert c["amr"] == ["pwd"] and c["auth_method"] == "password" and c["auth_time"] == int(S.get(sid)["created"])
    assert "refresh_token" not in out and sid not in json.dumps(c)
    half = hashlib.sha256(out["access_token"].encode()).digest()[:16]
    assert c["at_hash"] == base64.urlsafe_b64encode(half).rstrip(b"=").decode()
    u = web.get("/oauth/userinfo", headers={"Authorization": f"Bearer {out['access_token']}"}).json()
    assert u == {k: c[k] for k in ("sub", "email", "email_verified", "name")}


def test_sub_is_random_permanent_and_the_same_for_every_client(web):
    subs = {_claims(web, _sign_on(web, cid)["id_token"], cid)["sub"] for cid in ("chat", "shop", "erp")}
    assert len(subs) == 1 and subs == {U.get_user(WHO)["account_id"]}
    assert "ann" not in subs.pop()
    assert "account_id" not in U.public_user(WHO)


def test_only_the_scopes_asked_for(web):
    out = _sign_on(web, scope="openid")
    assert not {"email", "email_verified", "name"} & set(_claims(web, out["id_token"]))


def test_google_sign_in_claims_no_amr(web):
    c = _claims(web, _sign_on(web, hdr=_login(method="google")[1])["id_token"])
    assert c["auth_method"] == "google" and "amr" not in c


@pytest.mark.parametrize("bad, err", [
    ({"code_challenge": None}, "invalid_request"), ({"code_challenge_method": "plain"}, "invalid_request"),
    ({"scope": "email"}, "invalid_scope"), ({"scope": "openid catalog:read"}, "invalid_scope"),
    ({"response_type": "token"}, "unsupported_response_type"), ({"prompt": "consent"}, "invalid_request"),
    ({"prompt": "none login"}, "invalid_request"), ({"max_age": "-1"}, "invalid_request"),
    ({"request": "x"}, "request_not_supported"), ({"nonce": "n" * 2000}, "invalid_request")])
def test_a_bad_request_goes_back_to_the_client(web, bad, err):
    r = web.get("/oauth/authorize", params=_params(**bad)[1])
    q = _q(r.headers["location"])
    assert r.headers["location"].startswith(C.CLIENTS["erp"]["redirect_uris"][0] + "?")
    assert q["error"] == err and q["iss"] == ISS and q["state"] == "st"


@pytest.mark.parametrize("uri", ["https://evil.example/cb", "https://erp-eu.emotres.com/api/auth/oidc/callback/",
                                 "https://erp-eu.emotres.com/api/auth/oidc/callback?x=1", None])
def test_no_redirect_to_an_address_that_is_not_registered(web, uri):
    r = web.get("/oauth/authorize", params=_params(redirect_uri=uri)[1])
    assert r.status_code == 400 and "location" not in r.headers


def test_a_parameter_given_twice_is_refused(web):
    r = web.get("/oauth/authorize?" + urlencode(list(_params()[1].items()) + [("scope", "openid")]))
    assert r.status_code == 400


# ── the cookie, prompt and max_age ───────────────────────────────────────────

def _with_cookie(web, hdr):
    r = web.get("/api/me", headers=hdr)
    return r.headers["set-cookie"]


def test_cookie_attributes_and_silent_sign_on(web):
    sid, hdr = _login()
    c = _with_cookie(web, hdr)
    assert c.startswith("__Host-es_sso=") and "domain" not in c.lower()
    assert {"HttpOnly", "Secure", "Path=/", "SameSite=lax"} <= set(c.split("; "))
    ver, p = _params(prompt="none")
    q = _q(web.get("/oauth/authorize", params=p).headers["location"])
    assert q["state"] == "st" and _token(web, "erp", ver, q["code"]).status_code == 200


def test_the_cookie_opens_nothing_else(web):
    _with_cookie(web, _login()[1])
    assert web.get("/api/me").json().get("email") in (None, "")


def test_a_forged_cookie_is_nobody(web):
    sid, _ = _login()
    web.cookies.set(C.COOKIE_NAME, f"{sid}." + "0" * 64, domain="aerostator.com", path="/")
    assert _q(web.get("/oauth/authorize", params=_params(prompt="none")[1]).headers["location"])["error"] == "login_required"


def test_prompt_none_without_a_session(web):
    assert _q(web.get("/oauth/authorize", params=_params(prompt="none")[1]).headers["location"])["error"] == "login_required"
    assert not (O._load().get("requests") or {})


def test_the_cookie_switch(web, monkeypatch):
    sid, hdr = _login()
    _with_cookie(web, hdr)
    monkeypatch.delenv("OIDC_COOKIE")
    assert _q(web.get("/oauth/authorize", params=_params(prompt="none")[1]).headers["location"])["error"] == "login_required"


@pytest.mark.parametrize("kw", [{"prompt": "login"}, {"max_age": "60"}])
def test_an_old_sign_in_is_not_enough(web, kw):
    sid, hdr = _login()
    _age(sid, 3600)
    _with_cookie(web, hdr)
    rid = _rid(web.get("/oauth/authorize", params=_params(**kw)[1]))
    assert web.post(f"/api/oauth/requests/{rid}/sign-on", headers=hdr).json() == {"reauth": True}
    time.sleep(0.01)
    assert "redirect" in web.post(f"/api/oauth/requests/{rid}/sign-on", headers=_login()[1]).json()


def test_linking_an_account_always_takes_a_new_sign_in(web):
    """``max_age=0`` (ERP, when it links an account): a session opened a moment ago is too old, and auth_time is the new sign-in's."""
    sid, hdr = _login()
    _age(sid, 5)
    _with_cookie(web, hdr)
    assert _q(web.get("/oauth/authorize", params=_params(prompt="none", max_age="0")[1]).headers["location"])["error"] == "login_required"
    asked = time.time()
    ver, p = _params(max_age="0")
    rid = _rid(web.get("/oauth/authorize", params=p))
    assert web.post(f"/api/oauth/requests/{rid}/sign-on", headers=hdr).json() == {"reauth": True}
    time.sleep(0.01)
    new, hdr2 = _login()
    code = _q(web.post(f"/api/oauth/requests/{rid}/sign-on", headers=hdr2).json()["redirect"])["code"]
    c = _claims(web, _token(web, "erp", ver, code).json()["id_token"])
    assert c["auth_time"] == int(S.get(new)["created"]) >= int(asked) > int(S.get(sid)["created"])
    assert c["amr"] == ["pwd"]


def test_auth_time_is_there_without_max_age(web):
    sid, hdr = _login()
    assert _claims(web, _sign_on(web, hdr=hdr)["id_token"])["auth_time"] == int(S.get(sid)["created"])


def _age(sid, s):
    with S._LOCK:
        d = S._load()
        d[sid]["created"] -= s
        S._save(d)


@pytest.mark.parametrize("cid", list(C.CLIENTS))
def test_what_every_client_checks_itself(web, cid):
    """The checks of the three applications, from their side: with this one green none of them has to find a difference first."""
    m = web.get("/.well-known/openid-configuration").json()
    assert "client_secret_post" in m["token_endpoint_auth_methods_supported"] and "S256" in m["code_challenge_methods_supported"]
    assert m["issuer"] == ISS
    for k in ("authorization_endpoint", "token_endpoint", "jwks_uri", "userinfo_endpoint", "end_session_endpoint"):
        assert m[k].startswith(ISS + "/"), k
    sid, hdr = _login()
    out = _sign_on(web, cid, hdr=hdr, max_age="43200")   # _token sends the secret in the form
    toks = [out["id_token"]]
    if C.CLIENTS[cid]["refresh"]:
        r = web.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": out["refresh_token"], "client_id": cid,
                                           "client_secret": SECRET[cid]})
        toks.append(r.json()["id_token"])
    for t in toks:
        c = _claims(web, t, cid)
        assert c["iss"] == m["issuer"] and c["aud"] == cid and type(c["auth_time"]) is int
        assert c["auth_time"] == int(S.get(sid)["created"])
    for k in web.get("/oauth/jwks").json()["keys"]:
        n = int.from_bytes(base64.urlsafe_b64decode(k["n"] + "=="), "big")
        assert k["kid"] and k["kty"] == "RSA" and n.bit_length() >= 2048
    _with_cookie(web, hdr)
    ok = _q(web.get("/oauth/authorize", params=_params(cid, prompt="none", max_age="43200")[1]).headers["location"])
    assert "code" in ok and ok["iss"] == ISS
    _age(sid, 43300)
    late = _q(web.get("/oauth/authorize", params=_params(cid, prompt="none", max_age="43200")[1]).headers["location"])
    assert late["error"] == "login_required" and late["iss"] == ISS
    _rid(web.get("/oauth/authorize", params=_params(cid, max_age="43200")[1]))        # without prompt=none: our sign-in page


def test_a_replaced_key_stays_published_for_longer_than_any_client_caches_it():
    assert C.KEY_KEEP_S > 3600 and C.KEY_ACTIVATION_S > 3600


def test_foreign_registrations_cannot_push_our_clients_out(web, monkeypatch):
    monkeypatch.setattr(O, "MAX_CLIENTS", 2)
    for _ in range(4):
        web.post("/oauth/register", json={"redirect_uris": ["https://claude.ai/cb"], "client_name": "x"})
    assert not set(C.CLIENTS) & set(O._load()["clients"])
    assert all(C.is_client(c) for c in C.CLIENTS)
    assert _sign_on(web)["id_token"]


# ── the address and the region ────────────────────────────────────────────────

def _set(email=WHO, drop=(), **kw):
    with U._LOCK:
        d = U._load()
        d[email] |= kw
        for k in drop:
            d[email].pop(k, None)
        U._save(d)


def test_an_address_nobody_confirmed_is_not_called_verified(web):
    _set(drop=("email_verified",))
    out = _sign_on(web, scope="openid email")
    c = _claims(web, out["id_token"])
    assert c["email"] == WHO and c["email_verified"] is False and "name" not in c
    u = web.get("/oauth/userinfo", headers={"Authorization": f"Bearer {out['access_token']}"}).json()
    assert u["email"] == WHO and u["email_verified"] is False


def test_a_confirmed_address_is_called_verified(web):
    _set(email_verified=True, verified_by="link")
    c = _claims(web, _sign_on(web, scope="openid email")["id_token"])
    assert c["email"] == WHO and c["email_verified"] is True


def test_an_account_of_another_region_is_told_so(web):
    _, hdr = _login()
    out = _sign_on(web, "chat", hdr=hdr)
    _with_cookie(web, hdr)
    _set(home_region="us")
    rid = _rid(web.get("/oauth/authorize", params=_params()[1]))
    r = web.post(f"/api/oauth/requests/{rid}/sign-on", headers=hdr)
    assert r.status_code == 403 and "another AeroStator region" in r.json()["detail"]
    assert _q(web.get("/oauth/authorize", params=_params(prompt="none")[1]).headers["location"])["error"] == "login_required"
    assert _refresh(web, out["refresh_token"]).json()["error"] == "invalid_grant"
    assert web.get("/api/me", headers=hdr).status_code == 200                      # AeroStator itself works as before


@pytest.mark.parametrize("kw", [{}, {"home_region": ""}, {"home_region": "eu"}])
def test_no_region_is_eu(web, kw):
    _set(**kw)
    assert _sign_on(web)["id_token"]


def test_two_regions_that_both_claim_the_account(web, caplog):
    from motor_ai_sim.regions import store as RS
    C._disputed.clear()
    _, hdr = _login()
    _set(home_region="eu")
    RS.store_remote_directory({WHO: {"id": "x", "region": "us", "tier": "user"}}, "us")
    rid = _rid(web.get("/oauth/authorize", params=_params()[1]))
    r = web.post(f"/api/oauth/requests/{rid}/sign-on", headers=hdr)
    assert r.status_code == 403 and "another AeroStator region" in r.json()["detail"]
    assert "both regions" in caplog.text and WHO not in caplog.text


# ── codes and tokens ─────────────────────────────────────────────────────────

def _code(web, cid="erp", hdr=None):
    ver, p = _params(cid)
    web.cookies.clear()
    rid = _rid(web.get("/oauth/authorize", params=p))
    return ver, _q(web.post(f"/api/oauth/requests/{rid}/sign-on", headers=hdr or _login()[1]).json()["redirect"])["code"]


def test_a_code_works_once_and_a_second_use_ends_the_grant(web):
    ver, code = _code(web)
    at = _token(web, "erp", ver, code).json()["access_token"]
    assert _token(web, "erp", ver, code).json()["error"] == "invalid_grant"
    assert web.get("/oauth/userinfo", headers={"Authorization": f"Bearer {at}"}).status_code == 401


@pytest.mark.parametrize("kw, status", [({"code_verifier": "w" * 43}, 400), ({"redirect_uri": "https://x.example"}, 400),
                                        ({"client_secret": "wrong"}, 401), ({"client_secret": ""}, 401)])
def test_a_code_needs_its_client_its_address_and_its_verifier(web, kw, status):
    ver, code = _code(web)
    assert _token(web, "erp", ver, code, **kw).status_code == status


def test_a_code_of_another_client(web):
    ver, code = _code(web, "erp")
    assert _token(web, "shop", ver, code, redirect_uri=C.CLIENTS["erp"]["redirect_uris"][0]).json()["error"] == "invalid_grant"


def test_an_expired_code(web, monkeypatch):
    ver, code = _code(web)
    now = time.time()
    monkeypatch.setattr(O, "_now", lambda: now + C.CODE_TTL_S + 5)
    assert _token(web, "erp", ver, code).json()["error"] == "invalid_grant"


def _refresh(web, rt, cid="chat"):
    return web.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": rt}, auth=(cid, SECRET[cid]))


def test_refresh_rotates_and_reuse_ends_the_grant(web):
    a = _sign_on(web, "chat")
    b = _refresh(web, a["refresh_token"]).json()
    c = _claims(web, b["id_token"], "chat")
    assert "nonce" not in c and c["auth_time"] == _claims(web, a["id_token"], "chat")["auth_time"]
    assert _refresh(web, a["refresh_token"]).json()["error"] == "invalid_grant"
    assert _refresh(web, b["refresh_token"]).json()["error"] == "invalid_grant"


def test_a_wrong_secret_is_limited_and_a_valid_refresh_is_served(web):
    a = _sign_on(web, "chat")
    ver, code = _code(web, "erp")
    for _ in range(E.OAUTH_TOKEN_CLIENT.max_hits):
        for cid in ("erp", "chat"):
            assert _token(web, cid, ver, code, client_secret="wrong").status_code == 401
    r = _token(web, "erp", ver, code)
    assert r.status_code == 429 and r.headers.get("retry-after")
    assert web.post("/oauth/revoke", data={"token": "x"}, auth=("erp", SECRET["erp"])).status_code == 429
    assert _refresh(web, a["refresh_token"]).status_code == 200                         # the chat keeps renewing
    assert _token(web, "shop", ver, "no-such-code").json()["error"] == "invalid_grant"  # another application at that address


def test_a_bad_code_does_not_stop_the_application_for_everybody(web):
    for _ in range(E.OAUTH_TOKEN_CLIENT.max_hits + 1):
        assert _token(web, "erp", "v" * 43, "no-such-code").json()["error"] == "invalid_grant"
    ver, code = _code(web, "erp")
    assert _token(web, "erp", ver, code).status_code == 200


def test_refresh_only_for_the_chat(web):
    a = _sign_on(web, "chat")
    assert _refresh(web, a["refresh_token"], "erp").json()["error"] == "unsupported_grant_type"


def test_our_tokens_open_neither_the_api_nor_mcp(web, monkeypatch):
    monkeypatch.setattr(auth, "_ADMIN_EMAILS", {"admin@example.com"})       # as on the server: nobody is the local developer
    out = _sign_on(web, "chat")
    for t in (out["access_token"], out["id_token"], out["refresh_token"]):
        assert O.verify_access(t)[0] is None
        assert web.get("/api/oauth/grants", headers={"Authorization": f"Bearer {t}"}).status_code in (401, 403)


def test_an_ai_app_cannot_take_our_scopes_or_answer_our_requests(web):
    reg = web.post("/oauth/register", json={"redirect_uris": ["https://claude.ai/cb"], "client_name": "eMotres ERP"}).json()
    ver, p = _params(client_id=reg["client_id"], redirect_uri="https://claude.ai/cb")
    r = web.get("/oauth/authorize", params=p)              # nobody has let this program in yet: the error is answered here
    assert r.status_code == 400 and r.json()["error"] == "invalid_scope"
    p["scope"] = "catalog:read"
    rid = _q(web.get("/oauth/authorize", params=p).headers["location"])["request"]
    hdr = _login()[1]
    assert web.get(f"/oauth/requests/{rid}").status_code == 404
    assert web.post(f"/api/oauth/requests/{rid}/sign-on", headers=hdr).status_code == 404
    ours = _rid(web.get("/oauth/authorize", params=_params()[1]))
    assert web.get(f"/oauth/requests/{ours}").json() == {"client_name": "eMotres ERP"}
    assert web.get(f"/api/oauth/requests/{ours}", headers=hdr).status_code == 404
    assert web.post(f"/api/oauth/requests/{ours}", headers=hdr, json={"approve": True}).status_code == 404
    assert "redirect" in web.post(f"/api/oauth/requests/{ours}/sign-on", headers=hdr).json()


# ── when it ends ─────────────────────────────────────────────────────────────

def _userinfo(web, out):
    return web.get("/oauth/userinfo", headers={"Authorization": f"Bearer {out['access_token']}"}).status_code


def test_sign_out_ends_the_applications_and_the_cookie(web):
    _, hdr = _login()
    out = _sign_on(web, "chat", hdr=hdr)
    r = web.post("/api/auth/logout", headers=hdr)
    assert "Max-Age=0" in r.headers["set-cookie"]
    assert _userinfo(web, out) == 401 and _refresh(web, out["refresh_token"]).json()["error"] == "invalid_grant"


@pytest.mark.parametrize("how", ["disabled", "deleted", "unverified"])
def test_an_account_that_may_not_sign_in(web, how):
    _, hdr = _login()
    out = _sign_on(web, "chat", hdr=hdr)
    with U._LOCK:
        d = U._load()
        if how == "deleted":
            del d[WHO]
        elif how == "disabled":
            d[WHO]["disabled"] = True
        else:
            d[WHO]["email_verified"] = False
        U._save(d)
    assert _userinfo(web, out) == 401 and _refresh(web, out["refresh_token"]).json()["error"] == "invalid_grant"
    assert _q(web.get("/oauth/authorize", params=_params(prompt="none")[1]).headers["location"])["error"] == "login_required"


def test_the_same_address_registered_again_is_another_person(web):
    out = _sign_on(web, "chat")
    with U._LOCK:
        d = U._load()
        d[WHO]["account_id"] = "f" * 32
        U._save(d)
    assert _userinfo(web, out) == 401


def test_revoked_sessions_end_it_and_an_idle_one_does_not(web):
    sid, hdr = _login()
    out = _sign_on(web, "chat", hdr=hdr)
    with S._LOCK:
        d = S._load()
        d[sid] |= {"revoked": True, "revoked_reason": S.IDLE_REASON}
        S._save(d)
    out = _refresh(web, out["refresh_token"]).json()
    assert _userinfo(web, out) == 200
    sid2, hdr2 = _login()                               # back in AeroStator, and signing out there ends the idle-closed one too
    web.post("/api/auth/logout", headers=hdr2)
    assert _userinfo(web, out) == 401
    out = _sign_on(web, "chat", hdr=_login()[1])
    S.revoke_all(WHO)
    assert _userinfo(web, out) == 401


def _idle(sid):
    """The session is closed for idling, by the sweep's own function."""
    assert S.close_idle(sid, time.time() + 7200, 1800.0) and S.get(sid)["revoked_reason"] == S.IDLE_REASON


@pytest.mark.parametrize("how", ["single", "all", "password"])
def test_ending_the_sessions_ends_an_idle_closed_one_too(web, how):
    sid, hdr = _login()
    out = _sign_on(web, "chat", hdr=hdr)
    _idle(sid)
    out = _refresh(web, out["refresh_token"]).json()
    assert _userinfo(web, out) == 200                   # idling alone leaves the person signed in to the chat
    if how == "single":
        assert S.revoke(sid)
    elif how == "all":
        assert S.revoke_all(WHO) == 0                   # nothing live was left to count
    else:
        r = web.post("/api/auth/password", headers=_login()[1], json={"old_password": PW, "new_password": PW + " new"})
        assert r.status_code == 200, r.text
    assert S.get(sid)["revoked_reason"] == S.EXPLICIT_REASON
    assert _userinfo(web, out) == 401 and _refresh(web, out["refresh_token"]).json()["error"] == "invalid_grant"


def test_an_outage_revokes_nothing(web, monkeypatch):
    out = _sign_on(web, "chat")

    def down(*a, **k):
        raise S.StoreUnavailable("busy")
    with monkeypatch.context() as m:
        m.setattr(S, "get", down)
        r = _refresh(web, out["refresh_token"])
        assert r.status_code == 503 and r.json()["error"] == "temporarily_unavailable"
    assert _refresh(web, out["refresh_token"]).status_code == 200


@pytest.mark.parametrize("cid, back", [("chat", "https://chat.aerostator.com/"), ("shop", "https://emotres.com/"),
                                       ("erp", "https://erp-eu.emotres.com/login")])
def test_where_each_application_may_send_the_person_after_sign_out(web, cid, back):
    out = _sign_on(web, cid)
    r = web.get("/oauth/logout", params={"id_token_hint": out["id_token"], "post_logout_redirect_uri": back.rstrip("/") + "/x"})
    assert r.status_code == 400
    r = web.get("/oauth/logout", params={"id_token_hint": out["id_token"], "post_logout_redirect_uri": back})
    assert r.status_code == 303 and r.headers["location"] == back


def test_application_sign_out(web):
    sid, hdr = _login()
    out = _sign_on(web, "erp", hdr=hdr)
    back = C.CLIENTS["erp"]["post_logout_redirect_uris"][0]
    assert web.get("/oauth/logout").status_code == 400
    assert web.get("/oauth/logout", params={"id_token_hint": out["id_token"], "post_logout_redirect_uri": back + "x"}).status_code == 400
    forged = jwt.encode({"iss": ISS, "aud": "erp", "sub": "x", "sid": "y"}, "k" * 32, algorithm="HS256")
    assert web.get("/oauth/logout", params={"id_token_hint": forged}).status_code == 400
    assert not S.get(sid).get("revoked")
    r = web.get("/oauth/logout", params={"id_token_hint": out["id_token"], "post_logout_redirect_uri": back, "state": "s"})
    assert r.status_code == 303 and r.headers["location"] == back + "?state=s"
    assert S.get(sid)["revoked"] and _userinfo(web, out) == 401


def test_a_deleted_account_leaves_no_sign_on(env, web):
    from motor_ai_sim import account_lifecycle as L
    _sign_on(web, "chat")
    _code(web)
    assert O._load()["oidc_grants"] and O._load()["oidc_codes"]
    L.purge(WHO, actor="test")
    assert not O._load()["oidc_grants"] and not O._load()["oidc_codes"]


# ── keys ─────────────────────────────────────────────────────────────────────

def test_the_key_file_is_private_and_never_replaced(web):
    web.get("/oauth/jwks")
    p = C.keys_path()
    assert p.stat().st_mode & 0o777 == 0o600
    for broken in ("", "{", '{"keys": []}'):
        p.write_text(broken)
        assert web.get("/oauth/jwks").status_code == 503 and p.read_text() == broken


def test_rotation(web, monkeypatch):
    out = _sign_on(web)
    old = jwt.get_unverified_header(out["id_token"])["kid"]
    C.rotate_keys()
    assert len(web.get("/oauth/jwks").json()["keys"]) == 2
    assert jwt.get_unverified_header(_sign_on(web)["id_token"])["kid"] == old
    ks = C._read_keys()
    ks[0]["use_from"] -= 10                             # made a moment ago in this test: it is the older one
    ks[-1]["use_from"] = time.time() - 1
    C._write_keys(ks)
    assert jwt.get_unverified_header(_sign_on(web)["id_token"])["kid"] != old
    _claims(web, out["id_token"])                       # the token of the old key is still good
    ks[0]["use_from"] = time.time() - C.KEY_KEEP_S - 100
    ks[-1]["use_from"] = time.time() - C.KEY_KEEP_S - 1
    C._write_keys(ks)
    C.rotate_keys()
    assert old not in {k["kid"] for k in C._read_keys()}
    C.rotate_keys(now_at_once=True)
    assert len(C._read_keys()) == 1


def test_the_command_line_prints_no_secret(env, capsys):
    f = env / "s"
    C.main(["secret", "erp", str(f)])
    C.main(["init"])
    C.main(["list"])
    shown = capsys.readouterr().out
    assert f.read_text().strip() not in shown and "PRIVATE" not in shown and f.stat().st_mode & 0o777 == 0o600
    with pytest.raises(FileExistsError):
        C.main(["secret", "erp", str(f)])


def test_a_full_house_makes_room_for_a_newcomer(web, monkeypatch):
    """At the cap the oldest page of the address with the most open ones goes; the others keep theirs."""
    monkeypatch.setattr("motor_ai_sim.client_ip.from_request", lambda r: r.headers["x-real-ip"])
    monkeypatch.setattr(C, "MAX_PENDING_REQUESTS", 4)
    ann = _ask(web, "203.0.113.1")["request"]
    many = [_ask(web, "203.0.113.2")["request"] for _ in range(3)]
    ben = _ask(web, "203.0.113.3")["request"]
    held = [web.get(f"/oauth/requests/{rid}").status_code for rid in (ann, *many, ben)]
    assert held == [200, 404, 200, 200, 200]


def test_a_sign_up_started_by_the_shop_comes_back_to_it(web):
    rid = _rid(web.get("/oauth/authorize", params=_params("shop")[1]))
    secret = O.create_continuation(rid, WHO)
    assert O.consume_continuation(secret, WHO) == rid
    U.create_user("bob@example.com", PW, name="Bob")
    assert web.post(f"/api/oauth/requests/{rid}/sign-on", headers=_login("bob@example.com")[1]).status_code == 403
    assert "redirect" in web.post(f"/api/oauth/requests/{rid}/sign-on", headers=_login()[1]).json()


def test_no_client_has_a_refresh_token_as_shipped():
    assert SHIPPED_REFRESH == {"chat": False, "shop": False, "erp": False}


# ── sign-ins in progress ──────────────────────────────────────────────────────

def _ask(web, ip, **kw):
    web.cookies.clear()
    r = web.get("/oauth/authorize", params=_params(**kw)[1], headers={"CF-Connecting-IP": ip, "X-Forwarded-For": ip, "X-Real-IP": ip})
    return _q(r.headers["location"])


def test_one_address_cannot_hold_all_the_places(web, monkeypatch):
    monkeypatch.setattr("motor_ai_sim.client_ip.from_request", lambda r: r.headers["x-real-ip"])
    monkeypatch.setattr(C, "MAX_PENDING_PER_ADDRESS", 3)
    for i in range(3):
        assert "request" in _ask(web, f"2001:db8:1:2::{i + 1}")
    assert _ask(web, "2001:db8:1:2:ffff::9")["error"] == "temporarily_unavailable"      # the same /64
    assert "request" in _ask(web, "2001:db8:1:3::1") and "request" in _ask(web, "203.0.113.7")
    for _ in range(5):                                                                  # an office: silent checks keep nothing
        assert _ask(web, "203.0.113.7", prompt="none")["error"] == "login_required"
    assert "request" in _ask(web, "203.0.113.7")
    assert "203.0.113.7" not in O.store_path().read_text()


# ── who has shown what ────────────────────────────────────────────────────────

@pytest.mark.parametrize("by, said", [("link", True), ("reset", True), ("google", True), ("admin", False), (None, False)])
def test_only_the_person_can_prove_the_address(web, by, said):
    _set(drop=("verified_by",))
    _set(email_verified=True, **({"verified_by": by} if by else {}))
    assert _claims(web, _sign_on(web)["id_token"])["email_verified"] is said


def _google(web, monkeypatch, email, cred, iat=0):
    now = int(time.time())
    monkeypatch.setattr(auth, "GOOGLE_CLIENT_ID", "test-client")
    monkeypatch.setattr(auth, "_verify_google_token", lambda c: {"email": email, "email_verified": True, "sub": "g", "name": "Ann",
                                                                 "iat": now + iat, "exp": now + 3600})
    return web.post("/api/auth/google", json={"credential": cred})


def test_google_fills_in_who_proved_the_address_and_keeps_the_password(web, monkeypatch):
    _set(drop=("email_verified", "verified_by"))
    r = _google(web, monkeypatch, WHO, "c1")
    assert r.status_code == 200, r.text
    rec = U.get_user(WHO)
    assert rec["email_verified"] is True and rec["verified_by"] == "google" and U.authenticate(WHO, PW)[0] == "ok"
    out = _sign_on(web, hdr={"Authorization": f"Bearer {r.json()['token']}"})
    assert _claims(web, out["id_token"])["email_verified"] is True


def test_invites_wait_for_a_proven_address(web, monkeypatch):
    claimed = []
    monkeypatch.setattr("motor_ai_sim.development.routes.claim_pending_invites", lambda e, *a, **k: claimed.append(e))
    for by, n in (("admin", 0), ("link", 1)):
        _set(email_verified=True, verified_by=by)
        assert web.post("/api/auth/login", json={"email": WHO, "password": PW}).status_code == 200
        assert len(claimed) == n


def test_a_google_credential_works_once(web, env, monkeypatch):
    assert _google(web, monkeypatch, WHO, "same").status_code == 200
    r = _google(web, monkeypatch, WHO, "same")
    assert r.status_code == 401 and "already" in r.json()["detail"]
    assert _google(web, monkeypatch, WHO, "next").status_code == 200
    from motor_ai_sim import google_credentials as GC
    kept = GC.used_path().read_text()
    assert GC.used_path().parent == env and "same" not in kept and len(json.loads(kept)) == 2
    assert GC.used_path().stat().st_mode & 0o777 == 0o600
    assert GC.spend("late", time.time() + 10_000, now=time.time() + 5000) and len(json.loads(GC.used_path().read_text())) == 1
    soon = time.time() + 600
    assert GC.spend("head.body.sign", soon) and not GC.spend("head.body.sign=", soon) and GC.spend("head.other.sign", soon)     # the signed part counts
    GC.used_path().write_text("{")
    assert _google(web, monkeypatch, WHO, "third").status_code == 503


@pytest.mark.parametrize("kw", [{"prompt": "login"}, {"max_age": "0"}])
@pytest.mark.parametrize("iat, ok", [(-5, True), (-1800, False)])
def test_a_new_sign_in_by_google_needs_a_new_answer_of_google(web, monkeypatch, kw, iat, ok):
    rid = _rid(web.get("/oauth/authorize", params=_params(**kw)[1]))
    time.sleep(0.01)
    tok = _google(web, monkeypatch, WHO, secrets.token_hex(8), iat=iat).json()["token"]
    j = web.post(f"/api/oauth/requests/{rid}/sign-on", headers={"Authorization": f"Bearer {tok}"}).json()
    assert ("redirect" in j) is ok and (j == {"reauth": True}) is not ok


def _forget_method(sid):
    with S._LOCK:
        d = S._load()
        d[sid].pop("login_method", None)
        S._save(d)


@pytest.mark.parametrize("method, said, amr", [("password", "password", ["pwd"]), ("region_handoff", "region_handoff", None),
                                               ("something", None, None), (None, None, None)])
def test_the_method_is_said_only_when_it_is_known(web, method, said, amr):
    sid, hdr = _login(method=method or "password")
    if method is None:                                  # a session older than the field
        _forget_method(sid)
    c = _claims(web, _sign_on(web, hdr=hdr)["id_token"])
    assert c.get("auth_method") == said and c.get("amr") == amr and c["auth_time"] == int(S.get(sid)["created"])
    shown = {r["sid"]: r["loginMethod"] for r in web.get("/api/auth/sessions", headers=hdr).json()["sessions"]}
    assert shown[sid] == (said or "")
    web.cookies.clear()                                 # else the cookie answers at once
    rid = _rid(web.get("/oauth/authorize", params=_params(max_age="3600")[1]))
    j = web.post(f"/api/oauth/requests/{rid}/sign-on", headers=hdr).json()
    assert ("redirect" in j) is (method == "password")  # only a sign-in that happened here answers max_age


def _patch(web, monkeypatch, **body):
    """What the administrator's window sends."""
    mails = []
    monkeypatch.setattr(RL, "_send_reset_mail", lambda e, *a, **k: mails.append(e))
    web.app.dependency_overrides[RL.require_admin] = lambda: {"email": "admin@example.com", "role": "admin"}
    try:
        r = web.patch(f"/api/auth/users/{WHO}", json=body)
    finally:
        web.app.dependency_overrides.clear()
    assert r.status_code == 200, r.text
    return mails


def test_a_password_set_by_an_administrator_opens_no_application(web, monkeypatch):
    assert _patch(web, monkeypatch, password="chosen by somebody else") == [WHO]
    hdr = {"Authorization": "Bearer " + web.post("/api/auth/login", json={"email": WHO, "password": "chosen by somebody else"}).json()["token"]}
    assert web.get("/api/me", headers=hdr).status_code == 200                       # AeroStator itself as before
    web.cookies.clear()
    rid = _rid(web.get("/oauth/authorize", params=_params()[1]))
    r = web.post(f"/api/oauth/requests/{rid}/sign-on", headers=hdr)
    assert r.status_code == 403 and "own password" in r.json()["detail"]
    U.reset_password(WHO, "a password of my own 7")
    assert _sign_on(web)["id_token"]


def test_disabling_ends_everything_for_good(web, monkeypatch):
    sid, hdr = _login()
    out = _sign_on(web, "chat", hdr=hdr)
    ended = []
    monkeypatch.setattr(agent_keys, "revoke_all_keys", lambda e: ended.append(e) or 0)
    assert _patch(web, monkeypatch, disabled=True) == []
    _patch(web, monkeypatch, disabled=False)
    assert S.get(sid)["revoked"] and ended == [WHO]
    assert _userinfo(web, out) == 401 and _refresh(web, out["refresh_token"]).json()["error"] == "invalid_grant"


def test_sign_out_and_blocking_call_nobody(web, monkeypatch):
    """No back channel: the applications find out when they ask, so an application that is down delays nobody here."""
    _, one = _login()
    _, two = _login()
    out = [_sign_on(web, c, hdr=h) for c, h in (("chat", one), ("shop", one), ("erp", two))]
    called = []
    monkeypatch.setattr(client_ip, "resolver", lambda host: [])          # our own front server, asked for once a minute, is not an application

    def no(*a, **k):
        called.append(a)
        raise OSError("no network in this test")

    monkeypatch.setattr(socket, "getaddrinfo", no)
    monkeypatch.setattr(socket.socket, "connect", no)
    monkeypatch.setattr(socket.socket, "connect_ex", no)
    assert web.post("/api/auth/logout", headers=one).status_code == 200
    assert [_userinfo(web, o) for o in out] == [401, 401, 200]
    _patch(web, monkeypatch, disabled=True)
    assert _userinfo(web, out[2]) == 401
    assert called == []


def test_a_password_change_is_a_new_sign_in_of_this_session(web):
    sid, hdr = _login()
    _age(sid, 3600)
    out = _sign_on(web, "chat", hdr=hdr)
    before = int(time.time())
    r = web.post("/api/auth/password", headers=hdr, json={"old_password": PW, "new_password": PW + " new"})
    assert r.status_code == 200, r.text
    assert _userinfo(web, out) == 401                   # the applications ask again ...
    c = _claims(web, _sign_on(web, hdr=hdr, max_age="60")["id_token"])
    assert c["auth_time"] >= before and c["auth_method"] == "password"          # ... and are answered by the session that goes on


@pytest.mark.parametrize("name, error", [("_load", S.StoreUnavailable), ("_save", PermissionError)])
def test_a_changed_password_is_answered_also_while_the_store_is_busy(web, monkeypatch, name, error):
    sid, hdr = _login()
    before = S.get(sid).get("auth_at")
    real = S.proved

    def busy(*a):
        def down(*a, **k):
            raise error("busy")
        with monkeypatch.context() as m:
            m.setattr(S, name, down)
            real(*a)
    monkeypatch.setattr(S, "proved", busy)
    r = web.post("/api/auth/password", headers=hdr, json={"old_password": PW, "new_password": PW + " new"})
    assert r.status_code == 200, r.text
    assert U.check_login(WHO, PW + " new") and S.get(sid).get("auth_at") == before


def test_registering_from_the_sign_in_of_an_application(web, monkeypatch):
    sent = []
    monkeypatch.setattr(RL, "_check_domain", lambda e: None)
    monkeypatch.setattr(RL, "_send_verification", lambda e, *a, **k: sent.append((e, k)))
    rid = _rid(web.get("/oauth/authorize", params=_params("shop")[1]))
    body = {"email": "new@example.com", "password": "correct horse battery 9", "name": "New Person", "accept_terms": True,
            "terms_version": LT.TERMS_VERSION, "return_to": f"/agent-consent?request={rid}"}
    r = web.post("/api/auth/register", json=body)
    assert r.status_code == 202, r.text
    (email, k), = sent
    assert email == "new@example.com" and k["application"] == C.CLIENTS["shop"]["name"]
    secret = _q(k["return_path"])["continue"]
    assert O.consume_continuation(secret, email) == rid
    U.mark_verified(email)
    assert "redirect" in web.post(f"/api/oauth/requests/{rid}/sign-on", headers=_login(email)[1]).json()
    body |= {"email": "late@example.com", "return_to": "/agent-consent?request=no-such-request-at-all"}
    assert web.post("/api/auth/register", json=body).status_code == 410


# ── what the chat asks about its people ───────────────────────────────────────

KEY = "k" * 40
STATUS = "/api/integrations/chat/people/status"


@pytest.fixture
def chat(web, monkeypatch):
    monkeypatch.setenv("MOTRES_CHAT_CALLS_SECRET", KEY)
    CC.reset_seen()
    yield web
    CC.reset_seen()


def _status(web, subs, *, key=KEY, n=None, ts=None, **extra):
    raw = json.dumps({"subs": subs, "n": n or secrets.token_urlsafe(18), **extra}).encode()
    ts = str(int(time.time()) if ts is None else ts)
    return web.post(STATUS, content=raw, headers={
        CC.H_TS: ts, CC.H_SIG: CC.signature(key, "POST", STATUS, ts, hashlib.sha256(raw).hexdigest())})


def _state(web, sub):
    r = _status(web, [sub])
    assert r.status_code == 200, r.text
    assert set(r.json()) == {"people"} and set(r.json()["people"]) == {sub}
    return r.json()["people"][sub]


def _sub(web, cid="chat"):
    return _claims(web, _sign_on(web, cid)["id_token"], cid)["sub"]


UNKNOWN = {"state": "unknown", "sessions_since": None, "keys_since": None}


def test_the_state_of_a_person_and_of_nobody(chat):
    sub = _sub(chat)
    r = _status(chat, [sub, "f" * 32])
    assert r.json()["people"] == {sub: {"state": "active", "sessions_since": None, "keys_since": None}, "f" * 32: UNKNOWN}
    assert WHO not in r.text and r.headers["cache-control"] == "no-store"


def test_the_largest_question_is_answered_and_a_larger_body_is_not_read(chat, monkeypatch):
    _sub(chat)                                          # before the first sign-on there is no table and so no answer (503)
    assert _status(chat, [f"{i:0128d}" for i in range(200)]).status_code == 200
    monkeypatch.setattr(CC, "verify", lambda *a, **k: pytest.fail("read to the end"))
    big = b"x" * (64 * 1024 + 1)

    def parts():                                        # no length given: it is counted while it comes in
        for _ in range(64):
            yield b"x" * 4096
    for r in (chat.post(STATUS, content=big), chat.post(STATUS, content=parts())):
        assert r.status_code == 413 and r.json() == {"error": "too_large"} and r.headers["cache-control"] == "no-store"
    monkeypatch.delenv("MOTRES_CHAT_CALLS_SECRET")
    assert chat.post(STATUS, content=big).status_code == 404


def test_a_body_nested_without_end_is_refused_like_any_other(chat):
    r = chat.post(STATUS, content=b"[" * 60_000, headers={CC.H_TS: str(int(time.time())), CC.H_SIG: "sha256=" + "0" * 64})
    assert r.status_code == 401 and r.json() == {"error": "bad_signature"}


def test_a_person_who_uses_only_another_application_is_unknown_to_the_chat(chat):
    assert _state(chat, _sub(chat, "erp")) == UNKNOWN


def test_an_ordinary_password_change_leaves_the_keys(chat):
    sid, hdr = _login()
    sub = _sub(chat)
    before = int(time.time())
    assert chat.post("/api/auth/password", headers=hdr, json={"old_password": PW, "new_password": PW + " new"}).status_code == 200
    s = _state(chat, sub)
    assert s["state"] == "active" and s["keys_since"] is None and before <= s["sessions_since"] <= int(time.time())
    assert int(S.get(sid)["auth_at"]) >= s["sessions_since"]        # the session that made the change is not older than the change


@pytest.mark.parametrize("taken", [False, True])
def test_signing_out_everywhere(chat, monkeypatch, taken):
    sid, hdr = _login()
    other, _ = _login()
    sub = _sub(chat)
    ended = []
    monkeypatch.setattr(agent_keys, "revoke_all_keys", lambda e: ended.append(e) or 1)
    r = chat.post("/api/auth/sessions/end-all", headers=hdr, json={"taken_over": taken})
    assert r.status_code == 200 and "Max-Age=0" in r.headers["set-cookie"]
    assert S.get(sid)["revoked"] and S.get(other)["revoked"] and ended == ([WHO] if taken else [])
    s = _state(chat, sub)
    assert s["sessions_since"] and s["keys_since"] == (s["sessions_since"] if taken else None)


def test_ending_everything_takes_a_signed_in_person(chat):
    assert chat.post("/api/auth/sessions/end-all", json={"taken_over": True}).status_code == 401


def test_a_disabled_account(chat, monkeypatch):
    sub = _sub(chat)
    _patch(chat, monkeypatch, disabled=True)
    s = _state(chat, sub)
    assert s["state"] == "disabled" and s["sessions_since"] and s["keys_since"] is None
    _patch(chat, monkeypatch, disabled=False)
    assert _state(chat, sub) == s | {"state": "active"}


def test_an_account_that_is_gone_or_somebody_elses_now(chat):
    from motor_ai_sim import account_lifecycle as L
    sub = _sub(chat)
    L.purge(WHO, actor="test")
    assert _state(chat, sub)["state"] == "deleted"
    U.create_user(WHO, PW, name="Ann Again")
    U.mark_verified(WHO)
    new = _sub(chat)
    assert new != sub and _state(chat, sub)["state"] == "deleted" and _state(chat, new)["state"] == "active"
    assert WHO not in json.dumps(O._load().get(P.TABLE))


def test_an_account_whose_home_is_the_other_region(chat):
    sub = _sub(chat)
    _set(home_region="us")
    assert _state(chat, sub)["state"] == "moved"
    P.gone(sub, moved=True)                             # and after its record has left this server
    with U._LOCK:
        d = U._load()
        del d[WHO]
        U._save(d)
    assert _state(chat, sub)["state"] == "moved"


def test_an_account_both_regions_claim(chat):
    from motor_ai_sim.regions import store as RS
    C._disputed.clear()
    sub = _sub(chat)
    _set(home_region="eu")
    RS.store_remote_directory({WHO: {"id": "x", "region": "us", "tier": "user"}}, "us")
    assert _state(chat, sub)["state"] == "disabled"


def test_only_the_chat_is_answered(chat, monkeypatch):
    sub = _sub(chat)
    assert _status(chat, [sub], key="z" * 40).status_code == 401
    assert _status(chat, [sub], ts=time.time().__int__() - 400).json() == {"error": "stale"}
    n = secrets.token_urlsafe(18)
    assert _status(chat, [sub], n=n).status_code == 200 and _status(chat, [sub], n=n).json() == {"error": "replay"}
    for subs, kw in (([sub] * 201, {}), ([1], {}), ("x", {}), ([""], {}), ([sub], {"more": 1}), ([sub], {"n": "short"})):
        assert _status(chat, subs, **kw).status_code == 422, (subs if len(subs) < 9 else len(subs), kw)
    assert _status(chat, [sub] * 200).status_code == 200
    monkeypatch.delenv("MOTRES_CHAT_CALLS_SECRET")
    r = _status(chat, [sub])
    assert r.status_code == 404 and r.json() == {"error": "not_found"}
    assert _sign_on(chat, "chat")["id_token"]           # the sign-on does not need that secret


def test_a_store_that_cannot_be_read_says_nothing_about_people(chat):
    sub = _sub(chat)
    O.store_path().write_text("{")
    r = _status(chat, [sub])
    assert r.status_code == 503 and r.json() == {"error": "unavailable"}
