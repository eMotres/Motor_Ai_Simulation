"""The admin's side of the public documents (``production/public_documents.py``): look, say yes, take down.  A GLOBAL admin signed in on the web only - never a
production's owner or engineer, never an agent (MCP, an ``emk_`` key), and the agent-account gate does not list these paths."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from motor_ai_sim import agent_actions, auth
from motor_ai_sim.production import access, public_documents as PD, routes as R

router = APIRouter(prefix="/api/production", tags=["production"])
_PATH = "/{die}/{config}/documents/{doc_id}/public"


def is_web_admin(request: Request, user: dict) -> bool:
    return access.is_admin(user) and not agent_actions.in_agent_call() and not auth._is_agent_key_header(request.headers.get("authorization"))


def _admin(request: Request, die: str, config: str) -> str:
    user, _production = access.require_member(request, die, config)
    if not is_web_admin(request, user):
        raise HTTPException(403, detail={"code": "admin_required", "message": "Documents of the public site are set by an admin on the web."})
    if not PD.available():
        raise HTTPException(409, detail={"code": "wrong_region", "message": "Documents of the public site are set on aerostator.com."})
    return R._email(user)


async def _do(fn, *args):
    try:
        return await run_in_threadpool(fn, *args)
    except PD.Refused as e:
        raise HTTPException(e.status, detail={"code": e.code, "message": str(e)})


@router.get(_PATH)
async def review(request: Request, die: str, config: str, doc_id: str):
    _admin(request, die, config)
    return await _do(PD.review, die, config, doc_id)


@router.put(_PATH)
async def approve(request: Request, die: str, config: str, doc_id: str):
    """Body ``{sku, kind, title: {en, sl, zh}, order, revision, sha256, replace?}``; ``sha256`` is the one :func:`review` answered."""
    who = _admin(request, die, config)
    try:
        body = await request.json()
    except ValueError:
        body = None
    out = await _do(PD.approve, die, config, doc_id, who, body)
    R._audit(who, die, config, "update", "document", doc_id, {"public": {k: out[k] for k in ("id", "sku", "kind", "title", "order", "revision")}})
    return out


@router.delete(_PATH)
async def take_down(request: Request, die: str, config: str, doc_id: str):
    who = _admin(request, die, config)
    out = await _do(PD.take_down, die, config, doc_id, who)
    R._audit(who, die, config, "update", "document", doc_id, {"public": None, "was": {k: out[k] for k in ("id", "sku", "kind", "revision")}})
    return out
