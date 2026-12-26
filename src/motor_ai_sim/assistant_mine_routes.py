"""The person's answers to a card of the assistant that belongs to no project and no production (owner 2026-12-25): choose, confirm, close.

As in ``production.assistant_routes``: every route checks the rights again, now; a card is no permission, and only the person presses, never an agent."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from motor_ai_sim import assistant_mine as AM
from motor_ai_sim.production import assistant_orders as AO, order as O, order_routes as OR
from motor_ai_sim.production.access import require_signed_in
from motor_ai_sim.production.confirm_routes import _not_agent
from motor_ai_sim.waiting import in_waiting_thread

router = APIRouter(prefix="/api/assistant", tags=["assistant"])


@router.post("/prepare")
async def prepare(request: Request):
    """The same operation once more with what the person chose on the card (a project, a company, a summary)."""
    require_signed_in(request)
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="JSON object body required")
    return {"operation": await in_waiting_thread(AO.answer, request, None, body.get("name"), body.get("input"), str(body.get("sid") or ""))}


@router.post("/cards/{card_id}/confirm")
async def confirm(request: Request, card_id: str, authorization: Optional[str] = Header(default=None)):
    """Write what the card showed through the same function as the page.  Pressed twice it answers the same."""
    _not_agent(authorization)
    user = require_signed_in(request)
    try:
        return await run_in_threadpool(AM.write, user, card_id, "by the assistant for %s" % str(user.get("email") or ""))
    except O.OrderError as exc:
        raise OR._fail(exc)


@router.post("/cards/{card_id}/dismiss")
async def dismiss(request: Request, card_id: str):
    user = require_signed_in(request)
    card = await run_in_threadpool(AM.get, user, card_id)
    if card is None:
        raise HTTPException(status_code=404, detail={"code": "card_not_found", "message": "This card is not known here. Ask the assistant again."})
    if card["state"] == "open":
        await run_in_threadpool(AM.close, user, card_id, "dismissed")
    return {"ok": True}
