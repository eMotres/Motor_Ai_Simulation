"""Who takes part in a project: the ONE place that reads ``project["members"]`` (A0 of the project parts, 2026-12-26).

``effective``  the people of the project with their role, for every question of RIGHTS and of who is in it;
``own``        the rows stored in this very project, for what belongs to the row itself: the mails and digests of the project, the price switch,
               who has to be asked, and every change of the list;
``entry``      one person's row.

Today both lists are the same.  When a part takes over the people of its whole (``project_tree``), only ``effective`` changes: it adds them with the role they have
there, without the marks of their row (``sees_prices``); a row of their own in the part goes first, also when it gives less.

``ROLES`` are the roles that open the WHOLE project (its specification, thread and documents).  A role that opens less must not be added to them: it gets readers of
its own, and until then ``access.takes_part`` lets nobody in with it.

``tests/test_project_members_one_function.py`` fails on a new direct read elsewhere.  A production has a list ``members`` of its own (``production/scope.py``)."""
from __future__ import annotations

from typing import Any, List, Optional

from motor_ai_sim.development import MEMBER_ROLES

ROLES = MEMBER_ROLES


def address(row: Any) -> str:
    return str(row.get("email") or "").strip().lower() if isinstance(row, dict) else ""


def own(project: Optional[dict]) -> List[dict]:
    return [m for m in (project or {}).get("members") or [] if isinstance(m, dict)]


def effective(project: Optional[dict]) -> List[dict]:
    return own(project)


def entry(project: Optional[dict], email: Any) -> Optional[dict]:
    """The row of one person among the effective ones, the first when there are two; None for a stranger."""
    key = str(email or "").strip().lower()
    return next((m for m in effective(project) if address(m) == key), None)
