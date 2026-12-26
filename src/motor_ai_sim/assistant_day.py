"""What day it is where the person sits (2026-12-26): the server counts in UTC, and in China "today" is one day further until 08:00.

The browser sends its own date with a question to the assistant (:data:`HEADER`); it is taken only within one day of the UTC day, which is as far as a real clock can be."""
from __future__ import annotations

import datetime
from contextvars import ContextVar
from typing import Any

HEADER = "x-person-day"
_said: ContextVar[str] = ContextVar("person_day", default="")


def utc() -> datetime.date:
    return datetime.datetime.now(datetime.timezone.utc).date()


def hear(request: Any) -> None:
    """Take the date of this request; nothing usable: the UTC day."""
    _said.set(str(getattr(request, "headers", {}).get(HEADER) or "")[:10])


def today() -> datetime.date:
    now = utc()
    try:
        day = datetime.date.fromisoformat(_said.get())
    except ValueError:
        return now
    return day if abs((day - now).days) <= 1 else now
