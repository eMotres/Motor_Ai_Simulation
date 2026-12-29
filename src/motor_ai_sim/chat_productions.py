"""Which pages stand beside a room of the chat for one person: the project, and the productions of its motors (owner 2026-12-29: "we see only
projects in the window on the right, production has to be there too, with a menu to change").  Contract: docs/CHAT_PROJECT_FILES.md.

Nothing is opened by this: it says in advance what the pages themselves would answer.  The project by ``development.access``, a production by the
same three cases as ``production.access.require_reader``: a member of it (the factory), an administrator, or our staff who are in the project.  A
factory account learns the die and the configuration of its own productions and never the id or the title of a project.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

log = logging.getLogger(__name__)


def pages(user: Dict[str, Any], project_id: str) -> Dict[str, Any]:
    """``{"project": may this person open it, "productions": [{"die", "config"}]}``; the same empty answer for a project that does not exist."""
    from motor_ai_sim.development import access as DA, store
    from motor_ai_sim.production import access as PA, project_link
    project = store.get_project(project_id) if store.valid_id(project_id) else None
    if project is None:
        return {"project": False, "productions": []}
    email = str(user.get("email") or "")
    all_of_them = PA.is_admin(user) or project_link.viewer_role(email, project) is not None
    found: Dict[tuple, Dict[str, str]] = {}
    for link in list(project.get("linked_motors") or []) + list(project.get("linked_productions") or []):
        if not isinstance(link, dict):
            continue
        die, config = str(link.get("die") or ""), str(link.get("config") or "")
        try:
            production = PA.load_production(die, config) if die and config else None
        except Exception as e:                              # noqa: BLE001 - one broken production never hides the rest
            log.warning("chat productions: one record is unreadable (%s)", type(e).__name__)
            continue
        if not isinstance(production, dict) or not production.get("die"):
            continue
        if all_of_them or PA.is_member(email, production) is not None:
            row = {"die": str(production["die"]), "config": str(production.get("config") or config)}
            found.setdefault((row["die"], row["config"]), row)
    return {"project": DA.can_view(user, project), "productions": list(found.values())}


def _pair(die: str, config: str) -> tuple:
    from motor_ai_sim.production import project_link
    return project_link._norm(die), project_link._norm(config)


def room_project(user: Dict[str, Any], die: str, config: str, among: List[str]) -> Optional[str]:
    """Behind the link "Chat" on a production: the project of ``among`` (the rooms this person is in, sent by the chat) that this production
    belongs to, when this person may open the production; else ``None``.  An id the chat did not send is never said."""
    for project_id in among:
        if any(_pair(p["die"], p["config"]) == _pair(die, config) for p in pages(user, project_id)["productions"]):
            return project_id
    return None
