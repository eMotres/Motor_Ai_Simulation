"""The person's answers to a card of the assistant: choose, confirm, close (owner 2026-12-25).

Every route checks the rights again, now: a card is no permission.  They stand under ``/api/production/{die}/{config}/`` and not in ``scope.SCOPED_ROUTES``, so a
category-scoped member gets 404 as on every other order route.  A card lives in the folder of its production, so only the home server of that production knows it."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from motor_ai_sim.production import access, assistant_boards as AB, assistant_edit as AE, assistant_fields as AF, assistant_orders as AO, assistant_receipts as AR, assistant_store as cards, board_sets as B, order as O, order_routes as OR
from motor_ai_sim.production import routes as R
from motor_ai_sim.production.confirm_routes import _not_agent
from motor_ai_sim.waiting import in_waiting_thread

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
    return {"operation": await in_waiting_thread(AO.answer, request, {"die": die, "config": config}, body.get("name"), body.get("input"), str(body.get("sid") or ""))}


async def _mine(request: Request, die: str, config: str, card_id: str) -> tuple[dict, dict, dict]:
    """``(user, production, card)``: the person's own card, with the right its operation needs, asked now."""
    user, production = access.require_member_with_full_view(request, die, config)
    card = await run_in_threadpool(cards.get, die, config, card_id, R._email(user))
    if card is not None and card["op"] == "board.record":
        return (*access.require_editor_with_full_view(request, die, config), card)
    if card is not None and card["op"] == "order.receive":
        return (*access.require_orders_reader(request, die, config), card)
    if card is not None and card["op"] in AF.RIGHTS:
        return (*AF.require(request, die, config, card["op"]), card)
    user, production = access.require_order_writer(request, die, config)
    if card is None:
        raise _refuse("card_not_found")
    return user, production, card


def _made(die: str, config: str, card: dict) -> Optional[dict]:
    """What this card wrote already."""
    find = {"order_draft.edit": AE.written, "board.record": AB.recorded, "order.shop_number": AB.numbered, "order.receive": AR.received, **dict.fromkeys(AF.RIGHTS, AF.written)}.get(card["op"])
    return find(die, config, card) if find else O.order_of_card(die, config, card["id"])


async def _answers(request: Request, asked: list) -> dict:
    """The person's answers about the circuit boards the card asked for; any other part is dropped."""
    try:
        body = await request.json() if await request.body() else {}
    except ValueError:
        body = {}
    given = body.get("boards") if isinstance(body, dict) else None
    return {k: v for k, v in given.items() if k in asked} if isinstance(given, dict) else {}


@router.post("/{die}/{config}/assistant/cards/{card_id}/confirm")
async def confirm(request: Request, die: str, config: str, card_id: str, authorization: Optional[str] = Header(default=None)):
    """Write what the card showed - a new draft order, the change of a draft, the file set of a circuit board, the shop's number of an order, a goods receipt, fields of the
    production - through the same function as the page.  Pressed twice it answers the same."""
    _not_agent(authorization)
    user, production, card = await _mine(request, die, config, card_id)
    try:
        made = await run_in_threadpool(_made, die, config, card)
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
        elif card["op"] == "board.record":
            try:
                made = await run_in_threadpool(B.record, die, config, body["part_id"], R._email(user), body["set"], {**shown, "was": body["was"]}, via)
            except O.OrderError as exc:
                raise OR._fail(exc)
            await run_in_threadpool(R._touch, die, config)
        elif card["op"] == "order.shop_number":
            made = await OR.note_shop_number(user, die, config, body["order_id"], body["shop"], {"was": body["was"]}, via)
        elif card["op"] == "order.receive":
            try:
                made, changes = await run_in_threadpool(AR.write, die, config, R._email(user), card_id)
            except O.OrderError as exc:
                raise OR._fail(exc)
            await run_in_threadpool(OR.note_receipts, user, die, config, made["id"], changes, via)
        elif card["op"] in AF.RIGHTS:
            try:
                made = await run_in_threadpool(AF.write, die, config, user, production, card_id, via)
            except O.OrderError as exc:
                raise OR._fail(exc)
        else:
            asked = body.get("asked") or []
            answers = {"boards": await _answers(request, asked)} if asked else {}
            made = await OR.create_order(user, production, die, config, body["list"], {**body, **answers}, card={**shown, "boards": asked}, via=via)
        await run_in_threadpool(cards.close, die, config, card_id, "done", made["id"])
    if card["op"] == "board.record":
        return {"part_id": made["part_id"], "revision": made["revision"]}
    if card["op"] in AF.RIGHTS:
        return {"tab": made["tab"], "item": made["item"]}
    return {"order_id": made["id"], "number": made["number"]}


@router.post("/{die}/{config}/assistant/cards/{card_id}/dismiss")
async def dismiss(request: Request, die: str, config: str, card_id: str):
    _user, _production, card = await _mine(request, die, config, card_id)
    if card["state"] == "open":
        await run_in_threadpool(cards.close, die, config, card_id, "dismissed")
    return {"ok": True}
