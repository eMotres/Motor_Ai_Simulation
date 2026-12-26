"""One wording for a rotor answer whose contact did not settle with friction.

The solver then answers with the same rotor with frictionless joints and notes it in ``contact.friction_note`` of the case; the compact
stored record keeps the note at the same place.  Everything that prints a safety factor of such an answer says so with these words.
"""
from __future__ import annotations

from typing import Any, Optional, Tuple

SHORT = "solved without friction"


def solved_without_friction(case: Any) -> bool:
    """``case`` (a case of a solve, or a compact stored record) is an answer with frictionless joints."""
    contact = case.get("contact") if isinstance(case, dict) else None
    return isinstance(contact, dict) and bool(contact.get("friction_note"))


def limit_speed_share(ls: Any) -> Optional[Tuple[int, int]]:
    """``(speeds solved without friction, speeds the search used)``, or ``None`` when friction settled at every one."""
    n = len(ls.get("without_friction_rpm") or []) if isinstance(ls, dict) else 0
    return (n, int(ls.get("n_solves") or 0) + 1) if n else None


def limit_speed_words(ls: Any) -> str:
    """``"solved without friction at 3 of 6 speeds"`` or ``""``."""
    share = limit_speed_share(ls)
    return "%s at %d of %d speeds" % ((SHORT,) + share) if share else ""
