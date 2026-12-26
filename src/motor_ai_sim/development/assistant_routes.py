"""The person's answers to a card of the assistant in a project: choose, confirm, close (owner 2026-12-25).  Included by ``routes.router`` (prefix /api/projects).

As in ``production.assistant_routes``: every route checks the rights again, now; a card is no permission, and only the person presses, never an agent."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from motor_ai_sim.development import access, assistant_projects as AP
from motor_ai_sim.production import assistant_orders as AO, order as O, order_routes as OR
from motor_ai_sim.production.confirm_routes import _not_agent
from motor_ai_sim.waiting import in_waiting_thread

router = APIRouter(tags=["development-assistant"])        # included by routes.router (prefix /api/projects)


@router.post("/{project_id}/assistant/prepare")
async def prepare(request: Request, project_id: str):
    """The same operation once more with what the person chose on the card (a project, a motor, a document)."""
    access.require_project(request, project_id)
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="JSON object body required")
    return {"operation": await in_waiting_thread(AO.answer, request, None, body.get("name"), body.get("input"), str(body.get("sid") or ""), {"project_id": project_id})}


@router.post("/{project_id}/assistant/cards/{card_id}/confirm")
async def confirm(request: Request, project_id: str, card_id: str, authorization: Optional[str] = Header(default=None)):
    """Write what the card showed through the same function as the page.  Pressed twice it answers the same."""
    _not_agent(authorization)
    user, _project, _role = access.require_project(request, project_id, edit=True)
    try:
        return await run_in_threadpool(AP.write, project_id, user, card_id, "by the assistant for %s" % str(user.get("email") or ""))
    except O.OrderError as exc:
        raise OR._fail(exc)


@router.post("/{project_id}/assistant/cards/{card_id}/dismiss")
async def dismiss(request: Request, project_id: str, card_id: str):
    user, _project, _role = access.require_project(request, project_id)
    card = await run_in_threadpool(AP.get, project_id, card_id, user)
    if card is None:
        raise HTTPException(status_code=404, detail={"code": "card_not_found", "message": "This card is not known here. Ask the assistant again."})
    if card["state"] == "open":
        await run_in_threadpool(AP.close, project_id, card_id, "dismissed")
    return {"ok": True}
