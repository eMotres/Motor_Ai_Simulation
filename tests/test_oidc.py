"""One sign-in for our own applications (motor_ai_sim.oidc): what a client gets, what it does not get, and when it ends."""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
from urllib.parse import parse_qs, urlencode, urlsplit

import jwt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from motor_ai_sim import agent_keys, auth, auth_email as E, oauth as O, oidc as C, sessions as S, users as U
from motor_ai_sim.routes import account as RA
from motor_ai_sim.routes import auth_local as RL
from motor_ai_sim.routes import oauth as R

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
    for r in (R.router, RA.router, RL.router):
        app.include_router(r)
    with TestClient(app, base_url=ISS, follow_redirects=False) as c:
        yield c


def _login(email=WHO, method="password"):
    """A signed-in person -> (sid, header)."""
    sid = S.create(email, expires=time.time() + 86400, login_method=method)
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
    assert c.startswith("__Secure-es_sso=") and all(x in c for x in ("HttpOnly", "Secure", "Path=/oauth/authorize", "SameSite=lax"))
    ver, p = _params(prompt="none")
    q = _q(web.get("/oauth/authorize", params=p).headers["location"])
    assert q["state"] == "st" and _token(web, "erp", ver, q["code"]).status_code == 200


def test_the_cookie_opens_nothing_else(web):
    _with_cookie(web, _login()[1])
    assert web.get("/api/me").json().get("email") in (None, "")


def test_a_forged_cookie_is_nobody(web):
    sid, _ = _login()
    web.cookies.set(C.COOKIE_NAME, f"{sid}." + "0" * 64, domain="aerostator.com", path="/oauth/authorize")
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
    _set(email_verified=True)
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
    assert _q(web.get("/oauth/authorize", params=p).headers["location"])["error"] == "invalid_scope"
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
    ks[-1]["use_from"] = time.time() - 1
    C._write_keys(ks)
    assert jwt.get_unverified_header(_sign_on(web)["id_token"])["kid"] != old
    _claims(web, out["id_token"])                       # the token of the old key is still good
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


def test_pending_requests_have_their_own_cap(web, monkeypatch):
    monkeypatch.setattr(C, "MAX_PENDING_REQUESTS", 1)
    _rid(web.get("/oauth/authorize", params=_params()[1]))
    assert _q(web.get("/oauth/authorize", params=_params()[1]).headers["location"])["error"] == "temporarily_unavailable"


def test_a_sign_up_started_by_the_shop_comes_back_to_it(web):
    rid = _rid(web.get("/oauth/authorize", params=_params("shop")[1]))
    secret = O.create_continuation(rid, WHO)
    assert O.consume_continuation(secret, WHO) == rid
    U.create_user("bob@example.com", PW, name="Bob")
    assert web.post(f"/api/oauth/requests/{rid}/sign-on", headers=_login("bob@example.com")[1]).status_code == 403
    assert "redirect" in web.post(f"/api/oauth/requests/{rid}/sign-on", headers=_login()[1]).json()
