"""Routes of the production confirmations (production.confirmations).  Rights are decided here, on the server:
* GET  /{die}/{config}/confirmations/mine      - the caller's items to answer (a factory member: his scope only)
* POST /{die}/{config}/confirmations/answer    - {item, state: seen|agreed|disagreed, reason}; a PERSON only, never an agent credential
* GET  /{die}/{config}/confirmations/status    - one status per production and per revision, each member's line (staff: owner /
  engineers / admins; ``items=1`` adds the item x member matrix).  A factory member never reads the others' answers.
* PUT  /api/admin/production/{die}/{config}/confirmations - the admin switch-on (admin_routes)."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Header, HTTPException, Request

from motor_ai_sim import auth
from motor_ai_sim.production import access
from motor_ai_sim.production import confirmations as C

router = APIRouter(prefix="/api/production", tags=["production-confirmations"])


def _fail(e: C.ConfirmError) -> HTTPException:
    return HTTPException(status_code=e.status, detail={"code": e.code, "message": str(e)})


def _not_agent(authorization: Optional[str]) -> None:
    """Confirming is reading and agreeing: a person does it, signed in - never an agent key, an OAuth agent token or an MCP call."""
    from motor_ai_sim import agent_actions as AA
    from motor_ai_sim import oauth as _oauth
    from motor_ai_sim.agent_keys import bearer_token
    token = bearer_token(authorization) or ""
    if auth._is_agent_key_header(authorization) or token.startswith(_oauth.ACCESS_PREFIX) or AA.in_agent_call():
        raise HTTPException(status_code=403, detail="A confirmation is given by the person, signed in to AeroStator - not by an agent.")


@router.get("/{die}/{config}/confirmations/mine")
def my_items(request: Request, die: str, config: str):
    user, production = access.require_member_with_full_view(request, die, config)
    st = C.settings(production)
    return {"enabled": st["enabled"], "items": C.mine(die, config, production, str(user.get("email") or ""))}


@router.post("/{die}/{config}/confirmations/answer")
async def answer_item(request: Request, die: str, config: str, authorization: Optional[str] = Header(default=None)):
    _not_agent(authorization)
    user, production = access.require_member_with_full_view(request, die, config)
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="A JSON object is expected.")
    try:
        got = C.answer(die, config, production, str(user.get("email") or ""), str(body.get("item") or ""), str(body.get("state") or ""),
                       body.get("reason"))
    except C.ConfirmError as e:
        raise _fail(e)
    if str(body.get("state") or "") == "disagreed":              # what he sent now: a later "seen" leaves the item disagreed and is no new message
        got["thread_id"] = C.disagreement_thread(die, config, str(user.get("email") or ""), got, got.get("reason") or "")
    # NOT written to the production's audit.jsonl: that feeds the Changes tab, the digest and other readers a factory member reaches, so
    # supplier B could read supplier A's reason; confirmations.jsonl is the record (review of #1219)
    return {"item": got}


@router.get("/{die}/{config}/confirmations/status")
def confirm_status(request: Request, die: str, config: str, items: int = 0):
    user, production = access.require_member_with_full_view(request, die, config)
    if not (access.is_admin(user) or access.can_edit(str(user.get("email") or ""), production, False)):
        raise HTTPException(status_code=403, detail="The confirmation status is for the production's owner, engineers and admins.")
    return C.status(die, config, production, with_items=bool(items))
