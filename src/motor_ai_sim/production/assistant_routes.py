"""The person's answers to a card of the assistant: choose, confirm, close (owner 2026-12-25).

Every route checks the rights again, now: a card is no permission.  They stand under ``/api/production/{die}/{config}/`` and not in ``scope.SCOPED_ROUTES``, so a
category-scoped member gets 404 as on every other order route.  A card lives in the folder of its production, so only the home server of that production knows it."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from motor_ai_sim.production import access, assistant_edit as AE, assistant_orders as AO, assistant_store as cards, order as O, order_routes as OR
from motor_ai_sim.production import routes as R
from motor_ai_sim.production.confirm_routes import _not_agent

router = APIRouter(prefix="/api/production", tags=["production"])

_CLOSED = {"card_not_found": (404, "This card is not known here. Ask the assistant again."),
           "card_closed": (409, "This card was closed. Ask the assistant again."),
           "order_gone": (409, "This draft was deleted meanwhile."),
           "card_expired": (409, "This card is older than 30 minutes. Ask the assistant again.")}


def _refuse(code: str) -> HTTPException:
    status, message = _CLOSED[code]
    return HTTPException(status_code=status, detail={"code": code, "message": message})


@router.post("/{die}/{config}/assistant/prepare")
async def prepare(request: Request, die: str, config: str):
    """The same operation once more with what the person chose on the card (a production, a category, a part, a supplier)."""
    access.require_member_with_full_view(request, die, config)
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="JSON object body required")
    return {"operation": await run_in_threadpool(AO.answer, request, {"die": die, "config": config}, body.get("name"), body.get("input"), str(body.get("sid") or ""))}


@router.post("/{die}/{config}/assistant/cards/{card_id}/confirm")
async def confirm(request: Request, die: str, config: str, card_id: str, authorization: Optional[str] = Header(default=None)):
    """Write what the card showed - a new draft order, or the change of a draft - through the same function as the page.  Pressed twice it answers the same."""
    _not_agent(authorization)
    user, production = access.require_order_writer(request, die, config)
    card = await run_in_threadpool(cards.get, die, config, card_id, R._email(user))
    if card is None:
        raise _refuse("card_not_found")
    try:
        made = await run_in_threadpool(AE.written, die, config, card) if card["op"] == "order_draft.edit" else await run_in_threadpool(O.order_of_card, die, config, card_id)
    except O.OrderError as exc:
        raise OR._fail(exc)
    if made is None:
        if card["state"] != "open":
            raise _refuse("card_closed")
        if cards.expired(card):
            raise _refuse("card_expired")
        body, shown, via = card["body"], {"id": card_id, "digest": card["digest"]}, "by the assistant for %s" % R._email(user)
        if card["op"] == "order_draft.edit":
            if await run_in_threadpool(O.get_order, die, config, body["order_id"]) is None:
                raise _refuse("order_gone")
            made = await OR.change_order(user, production, die, config, body["order_id"], body["patch"], card=shown, via=via)
        else:
            made = await OR.create_order(user, production, die, config, body["list"], body, card=shown, via=via)
        await run_in_threadpool(cards.close, die, config, card_id, "done", made["id"])
    return {"order_id": made["id"], "number": made["number"]}


@router.post("/{die}/{config}/assistant/cards/{card_id}/dismiss")
async def dismiss(request: Request, die: str, config: str, card_id: str):
    user, _production = access.require_order_writer(request, die, config)
    card = await run_in_threadpool(cards.get, die, config, card_id, R._email(user))
    if card is None:
        raise _refuse("card_not_found")
    if card["state"] == "open":
        await run_in_threadpool(cards.close, die, config, card_id, "dismissed")
    return {"ok": True}
