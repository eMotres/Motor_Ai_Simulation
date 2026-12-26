"""OpenID Connect sign-on for our own applications ("one account"), on top of the OAuth 2.1 server (motor_ai_sim.oauth).

The clients are ours, written down here, never registered through ``/oauth/register``: exact return addresses, a secret of
which the server knows only the SHA-256, no consent page.  What a client gets is WHO signed in (``sub``, ``email``, ``name``)
and nothing else: its tokens open no route of this application and no MCP tool (own prefixes, own tables; ``oauth.verify_access``
never sees them), and no permission travels in a token.

* ``GET  /.well-known/openid-configuration``  the OAuth metadata, plus ours while ``OIDC_ENABLED`` is on
* ``GET  /oauth/jwks``                        public signing keys
* ``GET  /oauth/authorize``                   code + PKCE S256; ``prompt`` none / login, ``max_age``
* ``POST /oauth/token``                       ID token (RS256) + opaque access token; a refresh token only where the client has one
* ``GET  /oauth/userinfo``, ``/oauth/logout`` (RP-initiated logout)

Everything is off by default: ``OIDC_ENABLED`` (the server), ``OIDC_COOKIE`` (the sign-on cookie), ``OIDC_CLIENTS`` (which of the
clients below), and a client without its secret hash is off as well.  docs/OPENID_CONNECT.md.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from motor_ai_sim import agent_keys as _keys
from motor_ai_sim import oauth as _o
from motor_ai_sim.oauth import OAuthError

log = logging.getLogger(__name__)

ACCESS_PREFIX = "eoa_"
REFRESH_PREFIX = "eor_"
SCOPES = ("openid", "email", "profile")
ALG = "RS256"
RSA_BITS = 2048
CODE_TTL_S = 120
ID_TOKEN_TTL_S = 600
ACCESS_TTL_S = 900                # 15 min: a closed session or account is noticed at the next refresh or prompt=none
REFRESH_TTL_S = 7 * 86400         # rotated on every use
GRANT_MAX_AGE_S = 30 * 86400      # never longer than this without a new authorization
MAX_PENDING_REQUESTS = 1000       # own cap: anonymous MCP authorizations cannot fill it, nor it theirs; no reason to refuse a newcomer
MAX_PENDING_PER_ADDRESS = 20      # sign-in pages opened from one address and not finished yet
GOOGLE_PROOF_S = 300              # a new sign-in was asked for: Google must have confirmed the person this recently
MAX_GRANTS_PER_ACCOUNT = 200      # a silent re-check makes a grant; the oldest go first
#: A rotated key signs only after every client has had time to fetch the new key set.
KEY_ACTIVATION_S = 2 * 3600
#: A replaced key stays published while a token it signed can still come back as an ``id_token_hint``.
KEY_KEEP_S = GRANT_MAX_AGE_S + 86400
COOKIE_NAME = "__Host-es_sso"     # the prefix makes the browser refuse it from any other host, and requires the path /
COOKIE_PATH = "/"

#: Our applications.  The return addresses are compared as exact strings.
CLIENTS: Dict[str, Dict[str, Any]] = {
    "chat": {"name": "AeroStator Chat", "refresh": False,
             "redirect_uris": ("https://chat.aerostator.com/api/oidc/callback",),
             "post_logout_redirect_uris": ("https://chat.aerostator.com/",)},
    "shop": {"name": "eMotres", "refresh": False,
             "redirect_uris": ("https://emotres.com/api/shop/auth/callback",),
             "post_logout_redirect_uris": ("https://emotres.com/",)},
    "erp": {"name": "eMotres ERP", "refresh": False,
            "redirect_uris": ("https://erp-eu.emotres.com/api/auth/oidc/callback",),
            "post_logout_redirect_uris": ("https://erp-eu.emotres.com/login",)},
}


class Unavailable(OAuthError):
    """A store or the key file cannot be read now: nobody's grant is touched, the client tries again."""

    def __init__(self, description: str = "try again in a moment"):
        super().__init__("temporarily_unavailable", description, 503)


class AuthorizeRedirectError(_o.AuthorizeRedirectError):
    def location(self) -> str:                          # RFC 9207: ``iss`` in every answer
        return _o._append_query(super().location(), {"iss": _o.base_url()})


# ── switches ─────────────────────────────────────────────────────────────────

def _on(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def enabled() -> bool:
    return _on("OIDC_ENABLED")


def cookie_enabled() -> bool:
    return enabled() and _on("OIDC_COOKIE")


def _secret_hash(cid: str) -> str:
    h = os.environ.get(f"OIDC_CLIENT_{cid.upper()}_SECRET_SHA256", "").strip().lower()
    return h if re.fullmatch(r"[0-9a-f]{64}", h) else ""


def client(cid: Optional[str]) -> Optional[Dict[str, Any]]:
    """The client when it is ours, switched on and has its secret; else None."""
    c = CLIENTS.get(cid or "")
    if not c or not enabled():
        return None
    on = {x.strip() for x in os.environ.get("OIDC_CLIENTS", "").split(",")}
    return {"client_id": cid, **c} if cid in on and _secret_hash(cid) else None


def is_client(cid: Optional[str]) -> bool:
    return client(cid) is not None


def _authenticate(form: Dict[str, str], authorization: Optional[str]) -> Dict[str, Any]:
    cid, sec = _o.parse_basic(authorization)
    cid = cid or form.get("client_id") or ""
    sec = sec or form.get("client_secret") or ""
    c = client(cid)
    if not c or not sec or not hmac.compare_digest(_secret_hash(cid), _o._h(sec)):
        raise OAuthError("invalid_client", "client authentication failed", 401)
    return c


def metadata() -> Dict[str, Any]:
    """The OpenID Connect document: every field an MCP client reads there today, unchanged, plus ours.

    So ``scopes_supported`` lists the scopes of AI apps only (such an app asks for what it finds there, and ours are not for it),
    and ``authorization_response_iss_parameter_supported`` is left out: AI apps get ``iss`` in most answers, not in all."""
    m = _o.authorization_server_metadata()
    b = m["issuer"]
    return {**m,
            "userinfo_endpoint": b + "/oauth/userinfo",
            "jwks_uri": b + "/oauth/jwks",
            "end_session_endpoint": b + "/oauth/logout",
            "subject_types_supported": ["public"],
            "id_token_signing_alg_values_supported": [ALG],
            "prompt_values_supported": ["none", "login"],
            "claims_supported": ["iss", "sub", "aud", "exp", "iat", "auth_time", "nonce", "amr", "auth_method", "sid",
                                 "at_hash", "email", "email_verified", "name"],
            "claims_parameter_supported": False,
            "request_parameter_supported": False,
            "request_uri_parameter_supported": False}


# ── signing keys ─────────────────────────────────────────────────────────────

def keys_path() -> Path:
    p = os.environ.get("OIDC_KEYS_FILE", "").strip()
    return Path(p) if p else Path(_keys._config_dir()) / "oidc_keys.json"


def _read_keys() -> List[Dict[str, Any]]:
    """The key records, oldest first; [] only when there is no file.  A file that is there but unreadable or empty is an
    outage: a new key in its place would break every client that cached the old one."""
    p = keys_path()
    try:
        ks = json.loads(p.read_text(encoding="utf-8"))["keys"]
        if not ks or not all(k["kid"] and k["pem"] for k in ks):
            raise ValueError("no usable key")
    except FileNotFoundError:
        return []
    except Exception as e:                              # noqa: BLE001
        log.error("oidc: %s cannot be used (%s) - refusing to make a new key in its place", p, type(e).__name__)
        raise Unavailable("signing key unavailable") from e
    return sorted(ks, key=lambda k: float(k.get("use_from") or 0))


def _write_keys(ks: List[Dict[str, Any]]) -> None:
    from motor_ai_sim.private_files import ensure_private_dir, write_private_text
    p = keys_path()
    if not p.parent.is_dir():
        ensure_private_dir(p.parent)
    tmp = p.with_name(f"{p.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    try:
        write_private_text(tmp, json.dumps({"version": 1, "keys": ks}, indent=1))
        os.replace(tmp, p)
    finally:
        tmp.unlink(missing_ok=True)


def _new_key(use_from: float) -> Dict[str, Any]:
    from cryptography.hazmat.primitives import serialization as ser
    from cryptography.hazmat.primitives.asymmetric import rsa
    k = rsa.generate_private_key(public_exponent=65537, key_size=RSA_BITS)
    pem = k.private_bytes(ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption()).decode("ascii")
    return {"kid": secrets.token_hex(8), "created_at": time.time(), "use_from": use_from, "pem": pem}


def _keys_or_create() -> List[Dict[str, Any]]:
    ks = _read_keys()
    if ks:
        return ks
    from motor_ai_sim.json_store import lock_for
    with lock_for(keys_path()):
        ks = _read_keys()
        if not ks:
            ks = [_new_key(time.time())]
            _write_keys(ks)
            log.warning("oidc: made the first signing key %s", ks[0]["kid"])
    return ks


def rotate_keys(now_at_once: bool = False) -> List[Dict[str, Any]]:
    """Add a key.  Planned: published at once, signing after ``KEY_ACTIVATION_S``, the old one kept in the key set.
    ``now_at_once`` (the old key leaked): the new one signs at once and every old one is gone."""
    from motor_ai_sim.json_store import lock_for
    with lock_for(keys_path()):
        t = time.time()
        old = _read_keys()
        if now_at_once or not old:
            ks = [_new_key(t)]
        else:
            # a key is dropped once its successor has been signing for longer than KEY_KEEP_S
            kept = [k for i, k in enumerate(old)
                    if i + 1 == len(old) or t - float(old[i + 1].get("use_from") or 0) < KEY_KEEP_S]
            ks = kept + [_new_key(t + KEY_ACTIVATION_S)]
        _write_keys(ks)
    return ks


def _signing_key() -> Dict[str, Any]:
    ks = _keys_or_create()
    ready = [k for k in ks if float(k.get("use_from") or 0) <= time.time()]
    return ready[-1] if ready else ks[0]


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")


def _public(k: Dict[str, Any]):
    from cryptography.hazmat.primitives import serialization as ser
    return ser.load_pem_private_key(k["pem"].encode("ascii"), password=None).public_key()


def jwks() -> Dict[str, Any]:
    out = []
    for k in _keys_or_create():
        n = _public(k).public_numbers()
        out.append({"kty": "RSA", "use": "sig", "alg": ALG, "kid": k["kid"],
                    "n": _b64(n.n.to_bytes((n.n.bit_length() + 7) // 8, "big")),
                    "e": _b64(n.e.to_bytes((n.e.bit_length() + 7) // 8, "big"))})
    return {"keys": out}


# ── account and session ──────────────────────────────────────────────────────

class ElsewhereError(OAuthError):
    def __init__(self):
        super().__init__("access_denied", "This account belongs to another AeroStator region. Signing in to other applications "
                                          "is not available for it yet.", 403)


_disputed: set = set()              # accounts already written to the log: a page load asks about them every time


def _here(email: str, rec: Dict[str, Any]) -> bool:
    """Is this server the home of the account?  No region on the record = EU.  When the other region lists the same address as
    its own, the two records disagree: nobody guesses, the sign-on is refused and the log says so."""
    from motor_ai_sim.regions import config as RC, store as RS
    if RS.effective_region(rec) != RC.local_region():
        return False
    if RS.region_of_peer_entry(email) is None:
        return True
    from motor_ai_sim.workspace import workspace_id
    wid = workspace_id(email)
    if wid not in _disputed:
        _disputed.add(wid)
        log.error("oidc: account %s: both regions name themselves as its home - sign-on refused", wid)
    return False


def _account(email: str) -> Optional[Dict[str, Any]]:
    """The record of a person who may sign on: it exists, is enabled, is no agent, its address is not waiting for its
    confirmation and its password is the person's own.  ``ElsewhereError`` when its home is another region."""
    from motor_ai_sim import users as U
    try:
        rec = U._load().get(U._norm(email))
    except U.StoreUnavailable as e:
        raise Unavailable() from e
    if not rec or rec.get("disabled") or rec.get("kind") == "agent" or not U.is_verified(rec) \
            or U.needs_own_password(rec):
        return None
    if not _here(email, rec):
        raise ElsewhereError()
    return rec


def _refusal_text(email: str) -> str:
    from motor_ai_sim import users as U
    if U.needs_own_password(U.get_user(email)):
        return "Set your own password first: use Forgot password on the sign-in page."
    return "this account cannot sign in to other applications"


def _session(sid: str) -> Optional[Dict[str, Any]]:
    from motor_ai_sim import sessions as S
    try:
        rec = S.get(sid)
    except S.StoreUnavailable as e:
        raise Unavailable() from e
    return rec if isinstance(rec, dict) else None


def _live_session(sid: str) -> Optional[Dict[str, Any]]:
    """The session when it could be used in AeroStator right now.  The check itself is not user activity.  A session a command on the
    server opened is nobody's sign-in and opens no other application."""
    from motor_ai_sim import sessions as S
    rec = _session(sid)
    if not rec or rec.get("login_method") == S.SERVER or rec.get("revoked") or float(rec.get("expires") or 0) <= time.time() or S.check_idle(sid, rec):
        return None
    return rec


def _session_ended(sid: str) -> bool:
    """Did the person end this sign-in?  A session closed for idling is not a sign-out: the application the person is working
    in goes on; a sign-out, a password change or an administrator's revocation ends it."""
    from motor_ai_sim import sessions as S
    rec = _session(sid)
    return not rec or bool(rec.get("revoked") and rec.get("revoked_reason") != S.IDLE_REASON)


# ── store: the tables oidc_codes / oidc_grants beside the MCP ones ───────────

def _now() -> float:
    return _o._now()


def _mutate(fn: Callable[[Dict[str, Any]], None]) -> None:
    def _m(d):
        now = _now()
        codes, grants = d.setdefault("oidc_codes", {}), d.setdefault("oidc_grants", {})
        fn(d)
        for k in [k for k, r in codes.items() if (r.get("expires_at") or 0) < now]:
            del codes[k]
        for k in [k for k, g in grants.items() if now - (g.get("created_at") or 0) > GRANT_MAX_AGE_S]:
            del grants[k]
    _o._mutate(_m)


# ── authorize ────────────────────────────────────────────────────────────────

def start_authorization(params: List[Tuple[str, str]], cookie: Optional[str] = None, address: str = "") -> str:
    """Validate an /oauth/authorize request of one of our clients -> the address to send the browser to: the client's (signed in
    already) or our sign-in page.  ``OAuthError`` = never redirect; ``AuthorizeRedirectError`` = the error goes to the client."""
    q = dict(params)
    c = client(q.get("client_id"))
    if not c:
        raise OAuthError("invalid_client", "unknown client_id")
    if len(q) != len(params):
        raise OAuthError("invalid_request", "a parameter is given twice")
    ruri = q.get("redirect_uri") or ""
    if ruri not in c["redirect_uris"]:
        raise OAuthError("invalid_request", "redirect_uri does not match the registration")

    def back(err, desc):
        return AuthorizeRedirectError(ruri, q.get("state"), err, desc)
    if "request" in q:
        raise back("request_not_supported", "request objects are not supported")
    if "request_uri" in q:
        raise back("request_uri_not_supported", "request objects are not supported")
    if q.get("response_type") != "code":
        raise back("unsupported_response_type", "response_type must be code")
    if q.get("response_mode") not in (None, "query"):
        raise back("invalid_request", "response_mode must be query")
    if q.get("code_challenge_method") != "S256" or not re.fullmatch(r"[A-Za-z0-9_-]{43}", q.get("code_challenge") or ""):
        raise back("invalid_request", "PKCE with code_challenge_method S256 is required")
    scopes = list(dict.fromkeys((q.get("scope") or "").split()))
    if "openid" not in scopes or any(s not in SCOPES for s in scopes):
        raise back("invalid_scope", f"openid is required; allowed scopes: {' '.join(SCOPES)}")
    if any(len(q.get(k) or "") > 1024 for k in ("state", "nonce")):
        raise back("invalid_request", "state or nonce is too long")
    prompt = q.get("prompt") or ""
    if prompt not in ("", "none", "login"):
        raise back("invalid_request", "prompt must be none or login")
    max_age = q.get("max_age")
    if max_age is not None and not re.fullmatch(r"\d{1,9}", max_age):
        raise back("invalid_request", "max_age must be a number of seconds")
    now = _now()
    r = {"client_id": c["client_id"], "redirect_uri": ruri, "state": q.get("state"), "nonce": q.get("nonce"), "scopes": scopes,
         "code_challenge": q["code_challenge"],
         # the oldest sign-in that will do
         "min_auth_time": now if prompt == "login" else (now - int(max_age) if max_age is not None else None)}
    try:
        sid = _cookie_sid(cookie)
        s = _live_session(sid) if sid else None
        if s and _fresh_enough(r, s) and _account(s["email"]):
            return _issue_code(r, s)
    except ElsewhereError:
        pass                                            # the sign-in page says it
    except Unavailable as e:
        raise back(e.error, e.description) from e
    if prompt == "none":
        raise back("login_required", "sign in to AeroStator first")
    from motor_ai_sim.log_redaction import hash_ip
    rid, addr = secrets.token_urlsafe(24), hash_ip(address)

    def _fn(d):
        waiting = [x for x in d["requests"].values() if x.get("oidc") and (x.get("expires_at") or 0) >= now]
        per = Counter(x.get("addr") for x in waiting)
        if addr and per[addr] >= MAX_PENDING_PER_ADDRESS:
            raise back("temporarily_unavailable", "too many authorizations in progress; try again in a few minutes")
        if len(waiting) >= MAX_PENDING_REQUESTS:        # full: the oldest page of the address with the most open ones makes room
            d["requests"].pop(min(waiting, key=lambda x: (-per[x.get("addr")], x.get("created_at") or 0))["id"])
        d["requests"][rid] = {"id": rid, "oidc": True, **r, "addr": addr, "created_at": now, "expires_at": now + _o.REQUEST_TTL_S}
    _mutate(_fn)
    return _o.consent_path(rid)


def _signed_in(s: Dict[str, Any]) -> Tuple[float, Optional[str]]:
    """When and how the person of a session last proved who they are; how = None when the record does not say."""
    if s.get("auth_at"):                                # the password was asked for again inside the session (sessions.proved)
        return float(s["auth_at"]), "password"
    return float(s.get("created") or 0), s.get("login_method") or None


def _fresh_enough(r: Dict[str, Any], s: Dict[str, Any]) -> bool:
    """Is the sign-in new enough for the request?  Only a sign-in that happened here counts as new: not the arrival from another
    region, and a Google answer only when Google gave it shortly before."""
    if r.get("min_auth_time") is None:
        return True
    at, method = _signed_in(s)
    if method == "google" and at - float(s.get("proof_at") or 0) > GOOGLE_PROOF_S:
        return False
    return method in ("password", "google") and at >= float(r["min_auth_time"])


def _pending(rid: str) -> Optional[Dict[str, Any]]:
    r = (_o._load().get("requests") or {}).get(rid or "")
    if not r or not r.get("oidc") or (r.get("expires_at") or 0) < _now() or not is_client(r["client_id"]):
        return None
    return r


def describe_request(rid: str) -> Optional[Dict[str, Any]]:
    """What the sign-in page may know before anybody signed in: which of our applications is asking."""
    r = _pending(rid)
    return {"client_name": CLIENTS[r["client_id"]]["name"]} if r else None


def complete(rid: str, email: str, sid: str) -> Optional[str]:
    """The signed-in person goes on to the application -> its return address; None = the client wants a newer sign-in."""
    r = _pending(rid)
    if not r:
        raise OAuthError("invalid_request", "This sign-in expired. Start again from the application.", 404)
    _o.check_request_account(rid, email)
    s = _live_session(sid)
    if not s or _o._norm_email(s.get("email")) != _o._norm_email(email):
        raise OAuthError("login_required", "sign in again", 401)
    if not _account(email):
        raise OAuthError("access_denied", _refusal_text(email), 403)
    return _issue_code(r, s, rid) if _fresh_enough(r, s) else None


def _issue_code(r: Dict[str, Any], s: Dict[str, Any], rid: Optional[str] = None) -> str:
    from motor_ai_sim import users as U
    try:
        sub = U.ensure_account_id(s["email"])
    except (U.StoreUnavailable, KeyError) as e:
        raise Unavailable() from e
    code = secrets.token_urlsafe(32)
    at, method = _signed_in(s)

    def _fn(d):
        if rid is not None and d["requests"].pop(rid, None) is None:      # answered in another tab meanwhile
            raise OAuthError("invalid_request", "This sign-in expired. Start again from the application.", 404)
        d["oidc_codes"][_o._h(code)] = {
            **{k: r[k] for k in ("client_id", "redirect_uri", "nonce", "scopes", "code_challenge")},
            "owner": _o._norm_email(s["email"]), "sub": sub, "sid": s["sid"], "auth_time": int(at),
            "auth_method": method, "expires_at": _now() + CODE_TTL_S}
    _mutate(_fn)
    p = {"code": code, "iss": _o.base_url()}
    if r.get("state") is not None:
        p["state"] = r["state"]
    return _o._append_query(r["redirect_uri"], p)


# ── tokens ───────────────────────────────────────────────────────────────────

def _identity(g: Dict[str, Any], rec: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {"sub": g["sub"]}
    if "email" in g["scopes"]:
        from motor_ai_sim.users import address_proven
        out |= {"email": g["owner"], "email_verified": address_proven(rec)}
    if "profile" in g["scopes"] and rec.get("name"):
        out["name"] = rec["name"]
    return out


def _grant_account(g: Dict[str, Any]) -> Dict[str, Any]:
    """The account behind a grant, re-checked at every use; invalid_grant when the person signed out or may not sign in."""
    try:
        rec = _account(g["owner"])
    except ElsewhereError as e:
        raise OAuthError("invalid_grant", e.description) from e
    # the id differs when the account was erased and the address registered again: another person's grant
    if not rec or rec.get("account_id") != g["sub"]:
        raise OAuthError("invalid_grant", "the account cannot sign in")
    if _session_ended(g["sid"]):
        raise OAuthError("invalid_grant", "the person signed out")
    return rec


def _tokens(c: Dict[str, Any], g: Dict[str, Any], rec: Dict[str, Any], nonce: Optional[str] = None) -> Dict[str, Any]:
    import jwt
    now = _now()
    at = f"{ACCESS_PREFIX}{g['id']}_{secrets.token_urlsafe(32)}"
    g["access_hash"], g["access_exp"] = _o._h(at), now + ACCESS_TTL_S
    claims = {"iss": _o.base_url(), "aud": c["client_id"], "iat": int(now), "exp": int(now) + ID_TOKEN_TTL_S,
              "auth_time": g["auth_time"], "sid": g["id"],
              "at_hash": _b64(hashlib.sha256(at.encode("ascii")).digest()[:16]), **_identity(g, rec)}
    if g.get("auth_method"):                            # an old session may not say how it began: then nothing is claimed
        claims["auth_method"] = g["auth_method"]
    if g.get("auth_method") == "password":              # Google does not tell us how it signed the person in
        claims["amr"] = ["pwd"]
    if nonce is not None:
        claims["nonce"] = nonce
    k = _signing_key()
    out = {"access_token": at, "token_type": "Bearer", "expires_in": ACCESS_TTL_S, "scope": " ".join(g["scopes"]),
           "id_token": jwt.encode(claims, k["pem"], algorithm=ALG, headers={"kid": k["kid"]})}
    if c["refresh"]:
        rt = f"{REFRESH_PREFIX}{g['id']}_{secrets.token_urlsafe(32)}"
        if g.get("refresh_hash"):
            g["rotated"] = ((g.get("rotated") or []) + [g["refresh_hash"]])[-50:]
        g["refresh_hash"], g["refresh_exp"] = _o._h(rt), min(now + REFRESH_TTL_S, g["created_at"] + GRANT_MAX_AGE_S)
        out["refresh_token"] = rt
    return out


def token(form: Dict[str, str], authorization: Optional[str] = None) -> Dict[str, Any]:
    c = _authenticate(form, authorization)
    gt = form.get("grant_type")
    if gt == "authorization_code":
        step = _exchange
    elif gt == "refresh_token" and c["refresh"]:
        step = _refresh
    else:
        raise OAuthError("unsupported_grant_type", "this grant_type is not available to the client")
    out: Dict[str, Any] = {}

    def _fn(d):
        try:
            out["tok"] = step(c, form, d)
        except Unavailable:
            raise                                       # nothing is written: the same code or token works again
        except OAuthError as e:
            out["err"] = e                              # what the step burnt or revoked is written
    _mutate(_fn)
    if "err" in out:
        raise out["err"]
    return out["tok"]


def _exchange(c, form, d) -> Dict[str, Any]:
    r = d["oidc_codes"].get(_o._h(form.get("code") or ""))
    if not r or (r.get("expires_at") or 0) < _now():
        raise OAuthError("invalid_grant", "invalid or expired code")
    if r.get("used"):
        # spent twice: somebody has a copy, and the tokens of the first use may be theirs
        g = d["oidc_grants"].get(r.get("gid") or "")
        if g:
            g.setdefault("revoked_at", _now())
        raise OAuthError("invalid_grant", "the code was used already")
    r["used"] = True                                    # single use, a failed attempt included
    if r["client_id"] != c["client_id"]:
        raise OAuthError("invalid_grant", "code was issued to another client")
    if form.get("redirect_uri") != r["redirect_uri"]:
        raise OAuthError("invalid_grant", "redirect_uri mismatch")
    if not _o._pkce_ok(form.get("code_verifier") or "", r["code_challenge"]):
        raise OAuthError("invalid_grant", "PKCE verification failed")
    rec = _grant_account(r)
    g = {"id": secrets.token_hex(12), "created_at": _now(),
         **{k: r[k] for k in ("client_id", "owner", "sub", "sid", "scopes", "auth_time", "auth_method")}}
    tok = _tokens(c, g, rec, r.get("nonce"))
    mine = sorted((x for x in d["oidc_grants"].values() if x["sub"] == g["sub"]), key=lambda x: x["created_at"])
    for x in mine[:max(0, len(mine) - MAX_GRANTS_PER_ACCOUNT + 1)]:
        del d["oidc_grants"][x["id"]]
    d["oidc_grants"][g["id"]] = g
    r["gid"] = g["id"]
    from motor_ai_sim import sign_on_people
    sign_on_people.seen(d, g["sub"], c["client_id"], _now())
    return tok


def _refresh(c, form, d) -> Dict[str, Any]:
    gid, rt = _o._split(form.get("refresh_token") or "", REFRESH_PREFIX)
    g = d["oidc_grants"].get(gid)
    if not g or g["client_id"] != c["client_id"] or g.get("revoked_at"):
        raise OAuthError("invalid_grant", "invalid or revoked refresh token")
    h = _o._h(rt)
    if h in (g.get("rotated") or []):
        g["revoked_at"] = _now()
        raise OAuthError("invalid_grant", "refresh token reuse; grant revoked")
    if not hmac.compare_digest(str(g.get("refresh_hash") or ""), h) or (g.get("refresh_exp") or 0) < _now():
        raise OAuthError("invalid_grant", "invalid or expired refresh token")
    if any(s not in g["scopes"] for s in (form.get("scope") or "").split()):
        raise OAuthError("invalid_scope", "cannot widen scopes on refresh")
    try:
        rec = _grant_account(g)
    except Unavailable:
        raise
    except OAuthError:
        g["revoked_at"] = _now()
        raise
    return _tokens(c, g, rec)


def userinfo(access_token: Optional[str]) -> Dict[str, Any]:
    gid, tok = _o._split(access_token or "", ACCESS_PREFIX)
    g = (_o._load().get("oidc_grants") or {}).get(gid)
    if not g or g.get("revoked_at") or not is_client(g["client_id"]) or (g.get("access_exp") or 0) < _now() \
            or not hmac.compare_digest(str(g.get("access_hash") or ""), _o._h(tok)):
        raise OAuthError("invalid_token", "invalid or expired access token", 401)
    try:
        return _identity(g, _grant_account(g))
    except Unavailable:
        raise
    except OAuthError as e:
        raise OAuthError("invalid_token", e.description, 401) from e


def revoke_token(form: Dict[str, str], authorization: Optional[str] = None) -> None:
    c = _authenticate(form, authorization)
    tok = form.get("token") or ""
    gid = _o._split(tok, ACCESS_PREFIX)[0] or _o._split(tok, REFRESH_PREFIX)[0]

    def _fn(d):
        g = d["oidc_grants"].get(gid)
        if g and g["client_id"] == c["client_id"] and _o._h(tok) in (g.get("access_hash"), g.get("refresh_hash")):
            g.setdefault("revoked_at", _now())
    if gid:
        _mutate(_fn)


# ── sign-out ─────────────────────────────────────────────────────────────────

def end_grants(email: str, sid: str) -> int:
    """The person signed out of AeroStator session ``sid`` -> how many application grants ended: those of this session, and
    those of the account's sessions that idling had closed (nothing else could end them any more)."""
    if not _o.store_path().is_file() or not _o._load().get("oidc_grants"):
        return 0
    owner = _o._norm_email(email)
    hit = {"n": 0}

    def _idle_closed(other: str) -> bool:
        s = _session(other)
        return not s or bool(s.get("revoked"))

    def _fn(d):
        for g in d["oidc_grants"].values():
            if g["owner"] == owner and not g.get("revoked_at") and (g["sid"] == sid or _idle_closed(g["sid"])):
                g["revoked_at"] = _now()
                hit["n"] += 1
        for k in [k for k, r in d["oidc_codes"].items() if r["owner"] == owner and r["sid"] == sid]:
            del d["oidc_codes"][k]
    _mutate(_fn)
    return hit["n"]


def end_all_grants(email: str) -> int:
    """Every application grant and unused code of the account ends -> how many grants."""
    if not _o.store_path().is_file():
        return 0
    owner = _o._norm_email(email)
    hit = {"n": 0}

    def _fn(d):
        for g in d["oidc_grants"].values():
            if g["owner"] == owner and not g.get("revoked_at"):
                g["revoked_at"] = _now()
                hit["n"] += 1
        for k in [k for k, r in d["oidc_codes"].items() if r["owner"] == owner]:
            del d["oidc_codes"][k]
    _mutate(_fn)
    return hit["n"]


def end_session(q: Dict[str, str]) -> Tuple[str, Optional[Dict[str, Any]]]:
    """RP-initiated logout -> (where the browser goes, the AeroStator session that ended or None).

    The ``id_token_hint`` is required and must be ours (an expired one is fine): without it any page could sign people out."""
    import jwt
    hint = q.get("id_token_hint") or ""
    try:
        kid = jwt.get_unverified_header(hint).get("kid")
        key = next(k for k in _keys_or_create() if k["kid"] == kid)
        claims = jwt.decode(hint, _public(key), algorithms=[ALG], issuer=_o.base_url(),
                            options={"verify_exp": False, "verify_aud": False, "require": ["aud", "sub", "sid"]})
    except (jwt.PyJWTError, StopIteration, UnicodeError) as e:
        raise OAuthError("invalid_request", "id_token_hint is missing or not ours") from e
    c = client(claims["aud"] if isinstance(claims["aud"], str) else None)
    if not c or q.get("client_id") not in (None, "", c["client_id"]):
        raise OAuthError("invalid_request", "id_token_hint is of another client")
    to = q.get("post_logout_redirect_uri")
    if to and to not in c["post_logout_redirect_uris"]:
        raise OAuthError("invalid_request", "post_logout_redirect_uri does not match the registration")
    ended = None
    g = (_o._load().get("oidc_grants") or {}).get(claims["sid"])
    if g and g["sub"] == claims["sub"] and g["client_id"] == c["client_id"]:
        from motor_ai_sim import sessions as S
        s = _session(g["sid"])
        if s and not s.get("revoked"):
            ended = S.revoke(g["sid"])
            if ended is None:                           # not written: do not tell the application that the person is signed out
                raise Unavailable()
        end_grants(g["owner"], g["sid"])
    if to and q.get("state"):
        to = _o._append_query(to, {"state": q["state"]})
    return to or _o.base_url() + "/", ended


# ── the sign-on cookie ───────────────────────────────────────────────────────

def _mac(sid: str) -> str:
    from motor_ai_sim import users as U
    return hmac.new(U._secret().encode("utf-8"), f"sso-cookie|{sid}".encode("utf-8"), hashlib.sha256).hexdigest()


def _cookie_sid(value: Optional[str]) -> Optional[str]:
    from motor_ai_sim import users as U
    if not value or not cookie_enabled():
        return None
    sid, _, mac = value.partition(".")
    try:
        return sid if re.fullmatch(r"[A-Za-z0-9_-]{8,64}", sid) and hmac.compare_digest(_mac(sid).encode(), mac.encode()) else None
    except U.StoreUnavailable as e:
        raise Unavailable() from e


def set_cookie(response, sid: Optional[str]) -> None:
    """Tell /oauth/authorize which session this browser has; no other route reads it, the API takes no cookie.  Never raises: a
    page must load without it."""
    if not sid or not cookie_enabled():
        return
    try:
        s = _live_session(sid)
        if s and _account(s["email"]):
            response.set_cookie(COOKIE_NAME, f"{sid}.{_mac(sid)}", max_age=max(0, int(float(s["expires"]) - time.time())),
                                path=COOKIE_PATH, secure=True, httponly=True, samesite="lax")
    except ElsewhereError:
        pass
    except Exception as e:                              # noqa: BLE001
        log.warning("oidc: sign-on cookie not set (%s)", type(e).__name__)


def clear_cookie(response) -> None:
    if enabled():
        response.delete_cookie(COOKIE_NAME, path=COOKIE_PATH, secure=True, httponly=True, samesite="lax")


# ── command line: python -m motor_ai_sim.oidc init | list | rotate [--now] | secret ──────────────────────────────────

def main(argv: Optional[List[str]] = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m motor_ai_sim.oidc", description="OpenID Connect signing keys (never printed)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="make the first key if there is none")
    sub.add_parser("list", help="key ids and dates")
    rot = sub.add_parser("rotate", help="add a key; it signs after two hours, the old one stays published")
    rot.add_argument("--now", action="store_true", help="the old key leaked: drop it and sign with the new one at once")
    sec = sub.add_parser("secret", help="make a client secret into a new file; print its SHA-256 for the environment")
    sec.add_argument("client", choices=sorted(CLIENTS))
    sec.add_argument("file")
    a = ap.parse_args(argv)
    if a.cmd == "secret":
        value = secrets.token_urlsafe(48)
        fd = os.open(a.file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(value + "\n")
        print(f"OIDC_CLIENT_{a.client.upper()}_SECRET_SHA256={_o._h(value)}")
        return 0
    ks = rotate_keys(a.now) if a.cmd == "rotate" else (_keys_or_create() if a.cmd == "init" else _read_keys())
    signing = _signing_key()["kid"] if ks else ""
    for k in ks:
        t = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(float(k["use_from"])))
        print(f"{k['kid']}  signs from {t}{'  signing now' if k['kid'] == signing else ''}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
