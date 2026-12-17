"""Access for agents — the signed-in account's own MCP keys (Stage 1; Stage 3
adds the ``designs:write`` / ``simulate`` scopes and their descriptions).

GET    /api/agent_keys           my keys (never the secret)
POST   /api/agent_keys           {name, scopes?} -> {token, key}; token shown ONCE
DELETE /api/agent_keys/{id}      revoke
GET    /api/agent_keys/audit     my last MCP calls
"""
from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel

from motor_ai_sim import agent_keys as _keys
from motor_ai_sim.auth import ANON_OWNER, caller_identity
from motor_ai_sim.auth import require_admin

router = APIRouter(prefix="/api/agent_keys", tags=["agent-keys"])
admin_router = APIRouter(prefix="/api/auth/users", tags=["auth"])


class KeyCreate(BaseModel):
    name: str = ""
    scopes: Optional[List[str]] = None


@admin_router.post("/{email}/agent-keys")
def admin_create_agent_key(email: str, req: KeyCreate, _admin: dict = Depends(require_admin)):
    from motor_ai_sim import users as _users, admin_audit as _audit
    ident = _users._norm(email)
    if not _users.is_agent(ident):
        raise HTTPException(404, detail="agent account not found")
    try:
        token, rec = _keys.create_key(ident, req.name, req.scopes)
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc))
    _audit.record(_audit.actor_of(_admin), "agent_key.create", ident, subject=ident, details={"id": rec.get("id"), "scopes": rec.get("scopes")})
    from fastapi.responses import JSONResponse
    return JSONResponse({"token": token, "key": rec, "note": "copy the token now; it cannot be shown again"}, headers={"Cache-Control": "no-store"})


@admin_router.get("/{email}/agent-keys")
def admin_list_agent_keys(email: str, _admin: dict = Depends(require_admin)):
    from motor_ai_sim import users as _users
    ident = _users._norm(email)
    if not _users.is_agent(ident):
        raise HTTPException(404, detail="agent account not found")
    from motor_ai_sim import auth as _auth, agent_designs as _ad
    scopes = list(_keys.SCOPES)
    if not _auth.web_api_account_allowed(ident):
        scopes = [scope for scope in scopes if scope != "web_api"]
    descriptions = _keys.scope_descriptions()
    return {"keys": _keys.list_keys(ident), "scopes": scopes,
            "default_scopes": list(_keys.DEFAULT_SCOPES),
            "scope_descriptions": {s: descriptions[s] for s in scopes if s in descriptions},
            "limits": {"per_minute": _keys.per_minute_limit(),
                       "per_day": _keys.per_day_limit(),
                       "simulations_per_day": _ad.daily_limit(_keys.Principal(email=ident, credential_id=""))}}


@admin_router.delete("/{email}/agent-keys/{kid}")
def admin_revoke_agent_key(email: str, kid: str, _admin: dict = Depends(require_admin)):
    from motor_ai_sim import users as _users, admin_audit as _audit
    ident = _users._norm(email)
    if not _users.is_agent(ident):
        raise HTTPException(404, detail="agent account not found")
    if not _keys.revoke_key(ident, kid):
        raise HTTPException(404, detail="no such active key")
    _audit.record(_audit.actor_of(_admin), "agent_key.revoke", kid, subject=ident, details={"id": kid})
    return {"revoked": kid}


def _owner(authorization: Optional[str]) -> str:
    """The signed-in PERSON who manages his agent keys and app grants (this router and routes/oauth.py).  Never an agent key: a
    `web_api` key resolves to its owner over HTTP, and without this it could mint, list or revoke keys (scopes included) and decide
    an app's consent - agent credentials would manage agent credentials (2026-12-17)."""
    from motor_ai_sim import auth as _auth
    if _auth._is_agent_key_header(authorization):
        raise HTTPException(403, detail="Agent keys and app grants are managed by the person, signed in to AeroStator - not by an "
                                        "agent key.")
    who = caller_identity(authorization)
    ident = str(who.get("id") or "")
    if not ident or ident == ANON_OWNER:
        raise HTTPException(401, detail="Sign in to manage agent keys.")
    from motor_ai_sim import users as _users
    if _users.is_agent(ident):
        raise HTTPException(403, detail="Agent keys are managed by an administrator.")
    return ident


@router.get("")
def list_my_keys(authorization: Optional[str] = Header(default=None)):
    owner = _owner(authorization)
    from motor_ai_sim import auth as _auth
    from motor_ai_sim import agent_designs as _ad
    sim_day = _ad.daily_limit(_keys.Principal(email=owner, credential_id=""))
    scopes = list(_keys.SCOPES)
    if not _auth.web_api_account_allowed(owner):
        scopes = [s for s in scopes if s != "web_api"]
    descriptions = _keys.scope_descriptions()
    descriptions = {s: descriptions[s] for s in scopes if s in descriptions}
    from motor_ai_sim import agent_actions as _aa
    return {"keys": _keys.list_keys(owner), "scopes": scopes,
            # projects:submit is listed but cannot be granted until submit delegation is enabled: the dialog says so
            "submit_delegation": _aa.delegation_enabled(),
            "default_scopes": list(_keys.DEFAULT_SCOPES),
            "scope_descriptions": descriptions,
            "limits": {"per_minute": _keys.per_minute_limit(),
                       "per_day": _keys.per_day_limit(),
                       "simulations_per_day": sim_day}}


@router.post("")
def create_my_key(req: KeyCreate, authorization: Optional[str] = Header(default=None)):
    owner = _owner(authorization)
    from motor_ai_sim import auth as _auth
    if req.scopes and "web_api" in req.scopes and not _auth.web_api_account_allowed(owner):
        raise HTTPException(400, detail="The web API scope is not enabled for this account.")
    from motor_ai_sim import agent_actions as _aa
    _kept, scope_note = _aa.granted_scopes(list(req.scopes or []), allowed=_keys.SCOPES)
    try:
        token, rec = _keys.create_key(owner, req.name, req.scopes)
    except ValueError as e:
        raise HTTPException(400, detail=str(e))
    out = {"token": token, "key": rec,
           "note": "copy the token now — it is not stored and cannot be shown again"}
    if scope_note:
        out["scope_note"] = scope_note                       # asked for projects:submit while delegation is off: not granted
    return out


@router.delete("/{kid}")
def revoke_my_key(kid: str, authorization: Optional[str] = Header(default=None)):
    owner = _owner(authorization)
    if not _keys.revoke_key(owner, kid):
        raise HTTPException(404, detail="no such active key")
    return {"revoked": kid}


@router.get("/audit")
def my_audit(limit: int = 100, authorization: Optional[str] = Header(default=None)):
    owner = _owner(authorization)
    return {"calls": _keys.read_audit(owner, limit=max(1, min(limit, 500)))}
