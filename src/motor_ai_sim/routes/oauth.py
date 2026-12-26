"""OAuth 2.1 for the MCP server (Stage 2) — HTTP surface.  motor_ai_sim.oauth.

Public (no session; outside /api so the tier gate lets them through):
  GET  /.well-known/oauth-protected-resource[/mcp]   RFC 9728
  GET  /.well-known/oauth-authorization-server[/…]   RFC 8414
  POST /oauth/register                               RFC 7591
  GET  /oauth/authorize        -> 302 to the web consent page /agent-consent
  POST /oauth/token            authorization_code (+PKCE) | refresh_token
  POST /oauth/revoke           RFC 7009

Sign-on of our own applications (motor_ai_sim.oidc, off by default; the three endpoints above answer its clients too):
  GET  /.well-known/openid-configuration             the OAuth metadata above; plus the OpenID Connect fields while on
  GET  /oauth/jwks, GET|POST /oauth/userinfo, GET|POST /oauth/logout
  GET  /oauth/requests/{id}    which application is asking (nothing else)
  POST /api/oauth/requests/{id}/sign-on  -> {redirect} | {reauth}   the signed-in person goes on

Signed-in owner (session token):
  GET    /api/oauth/requests/{id}            what the consent page shows
  POST   /api/oauth/requests/{id}  {approve} -> {redirect}
  GET    /api/oauth/grants                   connected apps
  DELETE /api/oauth/grants/{id}              disconnect (revoke)
"""
from __future__ import annotations

from typing import List, Optional
from urllib.parse import quote

from fastapi import APIRouter, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel

from motor_ai_sim import auth_email as _limits
from motor_ai_sim import oauth as _o
from motor_ai_sim import oidc as _oidc
from motor_ai_sim.routes.agent_keys import _owner

router = APIRouter(tags=["oauth"])

_NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


def _err(e: _o.OAuthError) -> JSONResponse:
    h = dict(_NO_STORE)
    if e.status == 401:
        h["WWW-Authenticate"] = 'Basic realm="emotres-oauth"'
    return JSONResponse(e.body(), status_code=e.status, headers=h)


def _ip(request: Request) -> str:
    try:
        from motor_ai_sim.client_ip import from_request
        return from_request(request) or "?"
    except Exception:                                   # noqa: BLE001
        return "?"


def _too_many() -> JSONResponse:
    body = _o.OAuthError("temporarily_unavailable", "Too many requests from this address; try again in a few minutes.").body()
    return JSONResponse(body, status_code=429, headers={**_NO_STORE, "Retry-After": "300"})


@router.get("/.well-known/oauth-protected-resource")
@router.get("/.well-known/oauth-protected-resource/mcp")
def protected_resource():
    return JSONResponse(_o.protected_resource_metadata())


@router.get("/.well-known/oauth-authorization-server")
@router.get("/.well-known/oauth-authorization-server/{rest:path}")
def authorization_server(rest: str = ""):
    return JSONResponse(_o.authorization_server_metadata())


def _oidc_off() -> JSONResponse:
    return JSONResponse({"detail": "Not Found"}, status_code=404, headers=_NO_STORE)


@router.get("/.well-known/openid-configuration")
def openid_configuration():
    # MCP clients read this address too: off = the same answer as the OAuth one, on = its fields unchanged and ours added
    return JSONResponse(_oidc.metadata() if _oidc.enabled() else _o.authorization_server_metadata())


@router.get("/oauth/jwks")
def jwks():
    if not _oidc.enabled():
        return _oidc_off()
    try:
        return JSONResponse(_oidc.jwks(), headers={"Cache-Control": "public, max-age=3600"})
    except _o.OAuthError as e:
        return _err(e)


@router.post("/oauth/register")
async def register(request: Request):
    ip = _ip(request)
    if _limits.OAUTH_REGISTER_IP.blocked(ip):
        return _too_many()
    try:
        meta = await request.json()
    except Exception:                                   # noqa: BLE001
        return _err(_o.OAuthError("invalid_client_metadata", "JSON body expected"))
    try:
        out = _o.register_client(meta)
    except _o.OAuthError as e:
        return _err(e)
    _limits.OAUTH_REGISTER_IP.hit(ip)                   # only a registration that was stored counts
    return JSONResponse(out, status_code=201, headers=_NO_STORE)


@router.get("/oauth/authorize")
def authorize(request: Request):
    ip = _ip(request)
    if _oidc.is_client(request.query_params.get("client_id")):
        return _sign_on(request, ip)
    if _limits.OAUTH_AUTHORIZE_IP.blocked(ip):
        return _too_many()
    q = dict(request.query_params)
    try:
        rid = _o.start_authorization(q)
    except _o.AuthorizeRedirectError as e:
        # RFC 9700, 4.11.2: a browser is sent on by itself only to the address of a program a person has let in; for a new one the
        # answer stays here
        if not _o.approved_before(q.get("client_id") or ""):
            return _err(_o.OAuthError(e.error, e.description))
        return RedirectResponse(e.location(), status_code=302)
    except _o.OAuthError as e:
        # bad client / redirect URI: never redirect to an unverified URI
        return _err(e)
    _limits.OAUTH_AUTHORIZE_IP.hit(ip)                  # only a request that was stored counts
    return RedirectResponse(f"{_o.CONSENT_PATH}?request={quote(rid)}", status_code=302)


def _sign_on(request: Request, ip: str):
    from motor_ai_sim.client_ip import bucket
    ip = bucket(ip)
    if _limits.OIDC_AUTHORIZE_IP.blocked(ip):
        return _too_many()
    _limits.OIDC_AUTHORIZE_IP.hit(ip)
    try:
        to = _oidc.start_authorization(request.query_params.multi_items(), request.cookies.get(_oidc.COOKIE_NAME), ip)
    except _o.AuthorizeRedirectError as e:
        to = e.location()
    except _o.OAuthError as e:
        return _err(e)
    return RedirectResponse(to, status_code=302, headers=_NO_STORE)


async def _form(request: Request) -> dict:
    try:
        return {k: str(v) for k, v in (await request.form()).items()}
    except Exception:                                   # noqa: BLE001
        return {}


def _server_of(request: Request, form: dict):
    """The module that knows the client of this request: ``oidc`` for our own applications, ``oauth`` for everybody else."""
    cid = _o.parse_basic(request.headers.get("authorization"))[0] or form.get("client_id")
    return _oidc if _oidc.is_client(cid) else _o


def _failure_keys(request: Request, form: dict) -> tuple:
    from motor_ai_sim.client_ip import bucket
    ip = bucket(_ip(request))
    cid = _o.parse_basic(request.headers.get("authorization"))[0] or form.get("client_id") or ""
    return ip, f"{ip} {cid[:128]}"


def _failures_blocked(keys: tuple) -> bool:
    return _limits.OAUTH_TOKEN_IP.blocked(keys[0]) or _limits.OAUTH_TOKEN_CLIENT.blocked(keys[1])


def _count_failure(keys: tuple, e: _o.OAuthError, server) -> None:
    # Only a refused credential counts, never a request that was served.  One of our own applications is one address for all its
    # people and has shown its secret before a grant is looked at: a bad code there must not stop the others, a bad secret counts.
    if e.error == "invalid_client" or (e.error == "invalid_grant" and server is not _oidc):
        _limits.OAUTH_TOKEN_IP.hit(keys[0])
        _limits.OAUTH_TOKEN_CLIENT.hit(keys[1])


@router.post("/oauth/token")
async def token_endpoint(request: Request):
    form = await _form(request)
    keys = _failure_keys(request, form)
    blocked = _failures_blocked(keys)
    # A connected app keeps renewing whatever others do from its address: a valid refresh token is served past the limit.
    if blocked and form.get("grant_type") != "refresh_token":
        return _too_many()
    server = _server_of(request, form)
    try:
        return JSONResponse(server.token(form, request.headers.get("authorization")),
                            headers=_NO_STORE)
    except _o.OAuthError as e:
        if blocked:
            return _too_many()
        _count_failure(keys, e, server)
        return _err(e)


@router.post("/oauth/revoke")
async def revoke_endpoint(request: Request):
    form = await _form(request)
    keys = _failure_keys(request, form)
    if _failures_blocked(keys):
        return _too_many()
    server = _server_of(request, form)
    try:
        server.revoke_token(form, request.headers.get("authorization"))
    except _o.OAuthError as e:
        _count_failure(keys, e, server)
        return _err(e)
    return JSONResponse({}, headers=_NO_STORE)


@router.api_route("/oauth/userinfo", methods=["GET", "POST"])
def userinfo(authorization: Optional[str] = Header(default=None)):
    if not _oidc.enabled():
        return _oidc_off()
    scheme, _, tok = (authorization or "").partition(" ")
    try:
        return JSONResponse(_oidc.userinfo(tok.strip() if scheme.lower() == "bearer" else ""), headers=_NO_STORE)
    except _o.OAuthError as e:
        r = _err(e)
        if e.status == 401:
            r.headers["WWW-Authenticate"] = 'Bearer realm="aerostator", error="invalid_token"'
        return r


@router.api_route("/oauth/logout", methods=["GET", "POST"])
async def end_session(request: Request):
    if not _oidc.enabled():
        return _oidc_off()
    q = dict(request.query_params) if request.method == "GET" else await _form(request)
    try:
        to, ended = _oidc.end_session(q)
    except _o.OAuthError as e:
        return _err(e)
    if ended:
        from motor_ai_sim import sessions as S
        S.record_event("logout", email=ended.get("email") or "", sid=ended.get("sid") or "", reason="application_sign_out",
                       ip=_ip(request), user_agent=request.headers.get("user-agent", ""), path="/oauth/logout")
    r = RedirectResponse(to, status_code=303, headers=_NO_STORE)
    _oidc.clear_cookie(r)
    return r


@router.get("/oauth/requests/{rid}")
def sign_on_info(rid: str):
    info = _oidc.describe_request(rid)
    return JSONResponse(info, headers=_NO_STORE) if info else _oidc_off()


# ── owner side ───────────────────────────────────────────────────────────────

@router.get("/api/oauth/requests/{rid}")
def consent_info(rid: str, authorization: Optional[str] = Header(default=None)):
    owner = _owner(authorization)
    info = _o.describe_request(rid)
    if not info:
        raise HTTPException(404, detail="This authorization request expired. Start again from the app.")
    try:
        # a request resumed by a sign-up is for the account that signed up only
        _o.check_request_account(rid, owner)
    except _o.OAuthError as e:
        raise HTTPException(e.status, detail=e.description)
    from motor_ai_sim import agent_keys as _keys
    from motor_ai_sim import agent_actions as _aa
    return info | {"account": owner,
                   "scope_descriptions": _keys.scope_descriptions(),
                   # the consent page shows projects:submit as not available while delegation is off (it is not granted)
                   "submit_delegation": _aa.delegation_enabled()}


class Decision(BaseModel):
    approve: bool
    #: Stage 3: the scopes the owner left ticked (a subset of the request).
    scopes: Optional[List[str]] = None


@router.post("/api/oauth/requests/{rid}")
def consent_decide(rid: str, req: Decision, authorization: Optional[str] = Header(default=None)):
    owner = _owner(authorization)
    try:
        return {"redirect": _o.decide(rid, owner, req.approve, req.scopes)}
    except _o.OAuthError as e:
        raise HTTPException(e.status if e.status >= 400 else 400, detail=e.description)


@router.post("/api/oauth/requests/{rid}/sign-on")
def sign_on(rid: str, response: Response, authorization: Optional[str] = Header(default=None)):
    owner = _owner(authorization)
    from motor_ai_sim.auth import resolve_user_detail
    sid = resolve_user_detail(authorization)["sid"]
    try:
        to = _oidc.complete(rid, owner, sid)
    except _o.OAuthError as e:
        raise HTTPException(e.status if e.status >= 400 else 400, detail=e.description)
    _oidc.set_cookie(response, sid)
    return {"redirect": to} if to else {"reauth": True}


@router.get("/api/oauth/grants")
def my_grants(authorization: Optional[str] = Header(default=None)):
    return {"grants": _o.list_grants(_owner(authorization))}


@router.delete("/api/oauth/grants/{gid}")
def revoke_my_grant(gid: str, authorization: Optional[str] = Header(default=None)):
    if not _o.revoke_grant(_owner(authorization), gid):
        raise HTTPException(404, detail="no such active connection")
    return {"revoked": gid}
