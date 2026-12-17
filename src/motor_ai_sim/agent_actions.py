"""What an MCP agent may do by itself, what waits for its person, and what it never does (owner 2026-12-17: «Агенты делать могут все
сами, но все сабмиты и подтверждения пускай пока делают люди, но делегировать с возможностью делегирования прав»).

Every MCP tool has ONE class (``TOOL_ACTIONS``):

* ``read``           reads what the credential may see;
* ``fill``           prepares or changes the person's own work (a draft, an order's answers, a design, a queued run);
* ``submit_confirm`` submits or confirms for the person (task items 1-3: a specification submit, an order placement, an
                     acknowledgement).  Without delegation it does NOT run: it is stored as a pending action
                     (``development.agent_pending``) that the person confirms or rejects in AeroStator, signed in on the web;
* ``never``          prices, quotes, costs and agreements (task items 4-5): refused for agents, no delegation.

A tool missing from the table is ``never`` at RUN time (``tool_action``), not only in the sweep test: a new tool cannot slip through
unclassified.  This covers MCP agent calls (``mcp_tools.acting_as``) only; the web API keys of MOTRES's own agent accounts keep working
as before (owner 2026-12-17: «Нет, не распространяется»).

Delegation: the scope ``projects:submit`` (never a default, not part of ``projects:write``) lets an agent run ``submit_confirm`` tools
itself.  It covers items 1-3 only, never prices or agreements.  It is grantable only while ``AGENT_SUBMIT_DELEGATION=1``; until then a
key or a consent that asks for it does not get it, and the person is told so.
"""
from __future__ import annotations

import contextvars
import os
from contextlib import contextmanager
from typing import Any, Dict, Iterator, Optional

READ, FILL, SUBMIT_CONFIRM, NEVER = "read", "fill", "submit_confirm", "never"
CLASSES = (READ, FILL, SUBMIT_CONFIRM, NEVER)

#: the scope that delegates ``submit_confirm`` to an agent
SUBMIT_SCOPE = "projects:submit"

#: a pending action left unconfirmed this long is expired (coordinator 2026-12-17: 7 days)
PENDING_TTL_S = 7 * 24 * 3600

#: every MCP tool, by what it does.  ``mcp_app.TOOL_SCOPES`` / ``PUBLIC_TOOLS`` must be a subset (tests/test_agent_actions.py).
TOOL_ACTIONS: Dict[str, str] = {
    # public service description
    "describe_service": READ, "list_capabilities": READ, "list_calculation_types": READ, "get_input_requirements": READ,
    "how_to_authenticate": READ, "start_sign_up": READ,
    # catalog and machines
    "list_catalog": READ, "get_catalog_entry": READ, "list_machines": READ, "get_machine_performance": READ, "check_fit": READ,
    # drafts and runs of the person's own designs
    "start_design": FILL, "get_design": READ, "simulate": FILL, "get_job": READ, "get_design_result": READ,
    "open_in_configure": READ,
    # the order flow: fill the specification; SUBMIT it only with the person (or delegated)
    "get_spec_form": READ, "get_order_status": READ, "create_order": FILL, "update_spec": FILL,
    "submit_spec": SUBMIT_CONFIRM,
    # the project thread (agents task B): read, post as the person (marked "agent of"), mark read; an order request needs the person
    "get_messages": READ, "mark_read": FILL, "post_message": FILL, "create_order_request": SUBMIT_CONFIRM,
}


def tool_action(name: str) -> str:
    """The class of a tool; an unknown tool is ``never`` (fail closed)."""
    return TOOL_ACTIONS.get(str(name or ""), NEVER)


def delegation_enabled() -> bool:
    """May ``projects:submit`` be granted at all (``AGENT_SUBMIT_DELEGATION=1``)?  Off until the person's side of it is live."""
    return os.environ.get("AGENT_SUBMIT_DELEGATION", "").strip() == "1"


#: the MCP principal of the call being served (set by ``mcp_tools.acting_as``); None outside an MCP agent call
_PRINCIPAL: "contextvars.ContextVar[Optional[Any]]" = contextvars.ContextVar("motor_ai_sim_agent_principal", default=None)


@contextmanager
def use_principal(principal: Any) -> Iterator[None]:
    tok = _PRINCIPAL.set(principal)
    try:
        yield
    finally:
        _PRINCIPAL.reset(tok)


def current_principal() -> Optional[Any]:
    return _PRINCIPAL.get()


def in_agent_call() -> bool:
    """Is this code running for an MCP agent (inside ``acting_as``)?"""
    from motor_ai_sim import auth
    return auth._AGENT_USER.get() is not None or _PRINCIPAL.get() is not None


def may_submit(principal: Any) -> bool:
    """May THIS agent run a ``submit_confirm`` action itself?  Only with the delegated scope, and only while delegation is enabled."""
    return bool(principal is not None and delegation_enabled() and getattr(principal, "has", lambda s: False)(SUBMIT_SCOPE))


def agent_label(principal: Any) -> Dict[str, str]:
    """What an audit row and a pending action record about the agent: its name and its credential, never the token."""
    return {"agent": str(getattr(principal, "client_name", "") or "")[:80],
            "credential_id": str(getattr(principal, "credential_id", "") or "")[:40],
            "credential_kind": str(getattr(principal, "kind", "") or "")[:20]}


def granted_scopes(requested, *, allowed) -> tuple:
    """The scopes a key or a consent really gets: the requested ones that are allowed, minus ``projects:submit`` while delegation is
    off.  Returns ``(scopes, note)``; ``note`` tells the person when submit delegation was asked for and is not available yet."""
    want = [s for s in (requested or []) if s in allowed]
    note = None
    if SUBMIT_SCOPE in want and not delegation_enabled():
        want = [s for s in want if s != SUBMIT_SCOPE]
        note = ("Submit delegation is not available yet: this agent will prepare submissions and you confirm them in AeroStator.")
    return want, note
