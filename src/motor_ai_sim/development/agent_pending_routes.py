"""The person's side of pending agent actions (development.agent_pending): list, confirm, reject.  Included by ``routes.router``
(prefix /api/projects).

Only the PERSON the agent acted for, signed in on the web: a request carrying an agent key, or made inside an MCP agent call, is
refused (coordinator 2026-12-17: confirming requires the web session of that person, never a key)."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Header, HTTPException, Request

from motor_ai_sim import agent_actions as AA
from motor_ai_sim import auth
from motor_ai_sim.development import access, agent_pending

router = APIRouter(tags=["development-agent-pending"])      # included by routes.router (prefix /api/projects)


def _person(request: Request, project_id: str, authorization: Optional[str]) -> dict:
    from motor_ai_sim import oauth as _oauth
    from motor_ai_sim.agent_keys import bearer_token
    token = bearer_token(authorization) or ""
    # never an agent credential: an emk_ key (which /api may accept), an emo_ OAuth access token (which /api does not), or a call made
    # inside an MCP agent call
    if auth._is_agent_key_header(authorization) or token.startswith(_oauth.ACCESS_PREFIX) or AA.in_agent_call():
        raise HTTPException(403, detail="A pending action is confirmed by the person, signed in to AeroStator - not by an agent.")
    user, _project, _role = access.require_project(request, project_id)
    return user


@router.get("/{project_id}/agent-pending")
def list_pending(project_id: str, request: Request, all: bool = False, authorization: Optional[str] = Header(default=None)):
    user = _person(request, project_id, authorization)
    return {"actions": agent_pending.list_for(project_id, str(user.get("email") or ""), include_closed=bool(all))}


@router.post("/{project_id}/agent-pending/{action_id}/confirm")
def confirm_pending(project_id: str, action_id: str, request: Request, authorization: Optional[str] = Header(default=None)):
    user = _person(request, project_id, authorization)
    try:
        return {"action": agent_pending.confirm(project_id, action_id, user, request)}
    except agent_pending.PendingError as e:
        raise HTTPException(e.status, detail=str(e))


@router.post("/{project_id}/agent-pending/{action_id}/reject")
def reject_pending(project_id: str, action_id: str, request: Request, authorization: Optional[str] = Header(default=None)):
    user = _person(request, project_id, authorization)
    try:
        return {"action": agent_pending.reject(project_id, action_id, str(user.get("email") or ""))}
    except agent_pending.PendingError as e:
        raise HTTPException(e.status, detail=str(e))
