"""MCP thread tools for agents (agents task B, owner 2026-12-17: «Агенты должны постоянно мониторить аэростатор, все новые сообщения»).

An agent reads and writes its person's project thread as that person, inside ``mcp_tools.acting_as`` (``mcp_app._order``), through the
SAME functions the web routes use (``routes.thread_view`` / ``routes.post_message_for``, ``unread.mark_read``), so every rule holds:

* staff-only and price-restricted messages are invisible to an agent and cannot be written by one (development.access: an MCP agent
  never sees prices, never is staff); the tools take no such flag;
* a message an agent posts is stored with ``via: "mcp"`` and ``agent: <client name>`` and shows as "agent of <person>";
* ``create_order_request`` is a submit/confirm action (agent_actions): it is PREPARED for the person, who confirms it in AeroStator.
  Today it is prepared even for an agent holding ``projects:submit``: the order request's own check (the motor is linked and has
  results) needs the person's web request; delegation is off anyway (``AGENT_SUBMIT_DELEGATION``).
No answer carries a price."""
from __future__ import annotations

from typing import Any, Optional

from fastapi import HTTPException

from motor_ai_sim.development import spec_order as SO

#: what an agent reads of a message (never the author's e-mail: the display name, as the web shows it)
FIELDS = ("id", "author_display_name", "created_at", "text", "reply_to", "field_ref", "version", "revision", "resolved", "unread",
          "via", "agent", "system")
PAGE = 50


def _refused(exc: HTTPException, project_id: str) -> "SO.OrderError":
    """A refusal of the thread or order-request code, in words an agent can relay (never the specification wording of spec_order)."""
    detail = SO._detail(exc)
    text = detail.get("message") if isinstance(detail, dict) else str(detail or "")
    if exc.status_code == 404:
        return SO.OrderError(text or f"not found in project '{project_id}'")
    if exc.status_code == 403:
        return SO.OrderError("an agent cannot do this in the project's messages; your person can, signed in to AeroStator")
    if exc.status_code == 409 and isinstance(detail, dict):
        return SO.OrderError(text or "the project's messages moved; see the link in the project")
    return SO.OrderError(text or f"refused ({exc.status_code})")


def get_messages(user: dict, project_id: Any, since_cursor: Any = None) -> dict:
    """The visible messages of one of the user's projects, oldest first, after ``since_cursor`` (a message id from the last answer), at most
    ``PAGE``; ``cursor`` = where the next call continues, ``more`` = there are more after this page."""
    from motor_ai_sim.development import routes
    project = SO._own_project(user, str(project_id or ""))
    pid = project["id"]
    msgs = routes.thread_view(user, project, pid)["messages"]
    if since_cursor:
        ids = [str(m.get("id")) for m in msgs]
        if str(since_cursor) not in ids:
            raise SO.OrderError("unknown cursor: start again without since_cursor (the message it named is not visible or gone)")
        msgs = msgs[ids.index(str(since_cursor)) + 1:]
    page, more = msgs[:PAGE], len(msgs) > PAGE
    out = [{k: m.get(k) for k in FIELDS if m.get(k) not in (None, "")} for m in page]
    cursor = page[-1]["id"] if page else (str(since_cursor) if since_cursor else None)
    unread = sum(1 for m in msgs if m.get("unread"))
    return {"project_id": pid, "messages": out, "cursor": cursor, "more": more, "unread": unread,
            "note": "Messages your person may read. Call again with since_cursor=cursor for newer ones; mark_read when you have shown them."}


def post_message(user: dict, project_id: Any, text: Any, reply_to: Any = None, field_ref: Any = None, client: str = "") -> dict:
    """Post a message in one of the user's projects AS the user, marked as written by this agent."""
    from motor_ai_sim.development import routes
    project = SO._own_project(user, str(project_id or ""))
    body = {"text": text, **({"reply_to": reply_to} if reply_to else {}), **({"field_ref": field_ref} if field_ref else {})}
    try:
        msg = routes.post_message_for(user, project, project["id"], body, agent=str(client or "agent"))
    except HTTPException as exc:
        raise _refused(exc, project["id"])
    return {"status": "posted", "project_id": project["id"], "message": {k: msg.get(k) for k in FIELDS if msg.get(k) not in (None, "")}}


def mark_read(user: dict, project_id: Any, up_to: Any = None) -> dict:
    """The user has seen the thread up to ``up_to`` (the newest when omitted)."""
    from motor_ai_sim.development import unread
    project = SO._own_project(user, str(project_id or ""))
    if up_to is not None and not isinstance(up_to, str):
        raise SO.OrderError("up_to must be a message id")
    email = str(user.get("email") or "").strip().lower()
    try:
        last = unread.mark_read(project["id"], email, up_to, user=user)
    except KeyError:
        raise SO.OrderError("no visible message with that id")
    return {"project_id": project["id"], "last_read_id": last, "unread": len(unread.unread_ids(project["id"], email, user=user))}


def create_order_request(user: dict, project_id: Any, die: Any, config: Any, quantity: Any, note: Any = None, client: str = "") -> dict:
    """Prepare an order request ("order N pcs of this motor") for the user to confirm in AeroStator (agent_actions SUBMIT_CONFIRM)."""
    from motor_ai_sim import agent_actions as AA
    from motor_ai_sim.development import agent_pending as AP
    from motor_ai_sim.development import order_requests
    project = SO._own_project(user, str(project_id or ""))
    pid = project["id"]
    try:
        v = order_requests.validate({"die": die, "config": config, "quantity": quantity, "note": note})
    except HTTPException as exc:
        raise _refused(exc, pid)
    try:
        row = AP.create(pid, kind="order_request", person=str(user.get("email") or ""), principal=AA.current_principal(), payload=v,
                        fingerprint=AP.payload_fingerprint(v), what=f"order {v['quantity']} pcs of {v['die']} {v['config']}".strip())
    except AP.PendingError as e:
        return {"status": "too_many_pending", "project_id": pid, "ordered": False, "message": str(e)}
    return {"status": "awaiting_person", "project_id": pid, "ordered": False, "pending_id": row["id"], "what": row["what"],
            "expires_at": row["expires_at"], "how": SO.project_link(pid),
            "user_message": ("The order request is ready. Please confirm it in AeroStator (the project page shows it waiting for you); "
                             "I cannot place it for you.")}
