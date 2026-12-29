"""Who may write a stored parametric model right now: one right and one queue per PERMANENT MODEL ID (owner 2026-12-28).

Not per project: two models are edited side by side, and one model that stands in two projects has one queue.  ``cad_editor/rights/<id>.json``
holds the entries in order; the first live one edits, the others wait.

* ``take`` gives a ticket.  It is a secret of that window: only its hash is stored, and it counts for the account it was given to.
* ``renew`` is the sign of life (the page sends it every :data:`RENEW_S`).  Without one for :data:`LIVE_S` the entry is gone, whatever happened to
  the window.  An editor who changed nothing for :data:`IDLE_S` loses the right only when somebody waits.
* ``writing`` stands around a save: the right cannot move while the version is written, and it is free after a stored save.  A ticket that ran out
  is refused, also when nobody took the right since: the person asks again and sees what is the newest version now.
* a save without a ticket (the command line of the agents) passes only while nobody holds the right.

The clock is the server's.  Every change runs under the lock of the file, which holds across processes.
"""
from __future__ import annotations

import hashlib
import re
import secrets
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional

from motor_ai_sim import json_store
from motor_ai_sim.workspace import shared_root

RENEW_S = 25
LIVE_S = 90
IDLE_S = 15 * 60
MAX_ENTRIES = 30
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


class RightLost(Exception):
    """The ticket does not give the right to write (any more)."""
    def __init__(self, message: str, code: str = "write_right"):
        super().__init__(message)
        self.code = code


def _now() -> float:
    return time.time()


def _path(model_id: str) -> Path:
    if not _ID.fullmatch(model_id or ""):
        raise ValueError("invalid model id")
    return Path(str(shared_root())) / "cad_editor" / "rights" / (model_id + ".json")


def _hash(ticket: Any) -> str:
    return hashlib.sha256(str(ticket or "").encode("utf-8", "replace")).hexdigest()


def _live(doc: Any, now: float) -> list[dict]:
    """The entries that still count, in order.  Reading never writes: the next change of the file drops the others."""
    rows = [e for e in (doc.get("entries") if isinstance(doc, dict) else None) or [] if isinstance(e, dict)]
    rows = [e for e in rows if now - float(e["seen"]) <= LIVE_S]
    if len(rows) > 1 and rows[0].get("editing_since") is not None and now - float(rows[0]["changed"]) > IDLE_S:
        rows = rows[1:]
    return rows


def _settle(rows: list[dict], now: float) -> None:
    if rows and rows[0].get("editing_since") is None:           # the turn has come: the 15 minutes start here, not in the queue
        rows[0]["editing_since"] = rows[0]["changed"] = now


def _change(model_id: str, act) -> Any:
    """``act(live entries, now)`` under the lock; it edits the list in place and its answer is returned."""
    out: dict = {}

    def apply(doc: dict) -> dict:
        now = _now()
        rows = _live(doc, now)
        _settle(rows, now)
        try:
            out["value"] = act(rows, now)
        except RightLost as lost:                               # what was dropped stays dropped
            out["lost"] = lost
        _settle(rows, now)
        return {"entries": rows}

    path = _path(model_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    json_store.mutate_json(path, apply, default={})
    if "lost" in out:
        raise out["lost"]
    return out["value"]


def _place(rows: list[dict], entry: dict) -> dict:
    n = rows.index(entry)
    return {"state": "waiting" if n else "editing", "place": n, "renew_s": RENEW_S}


def _mine(rows: list[dict], user: str, ticket: str) -> dict:
    for e in rows:
        if secrets.compare_digest(e["ticket"], _hash(ticket)) and e["user"] == user:
            return e
    if any(e.get("user") == user for e in rows):
        raise RightLost("Editing went on in another window", "another_window")
    raise RightLost("Your right to write this model has run out; ask for it again")


def take(model_id: str, user: str) -> dict:
    """Take a turn, replacing this account's older windows at its earliest place."""
    ticket = secrets.token_urlsafe(32)

    def act(rows: list[dict], now: float) -> dict:
        old_rows = [e for e in rows if e.get("user") == user]
        old = old_rows[0] if old_rows else None
        if old is not None:
            entry = {"ticket": _hash(ticket), "user": user, "seen": now,
                     "changed": now, "editing_since": old.get("editing_since")}
            first = rows.index(old)
            rows[:] = [e for e in rows if e.get("user") != user]
            rows.insert(first, entry)
            return {**_place(rows, entry), "ticket": ticket, "replaced": True}
        if len(rows) >= MAX_ENTRIES:
            raise RightLost("Too many windows wait for this model already")
        entry = {"ticket": _hash(ticket), "user": user, "seen": now, "changed": now, "editing_since": None}
        rows.append(entry)
        return {**_place(rows, entry), "ticket": ticket}

    return _change(model_id, act)


def renew(model_id: str, user: str, ticket: str, *, changed: bool = False) -> dict:
    """The sign of life of an editing or a waiting window; ``changed``: the design was changed since the last one."""
    def act(rows: list[dict], now: float) -> dict:
        entry = _mine(rows, user, ticket)
        entry["seen"] = now
        if changed:
            entry["changed"] = now
        return _place(rows, entry)

    return _change(model_id, act)


def release(model_id: str, user: str, ticket: str) -> None:
    """Give the right or the place back; a ticket that is gone already is no error."""
    def act(rows: list[dict], now: float) -> None:
        mine = [e for e in rows if e.get("user") == user]
        if mine and not any(secrets.compare_digest(e["ticket"], _hash(ticket)) for e in mine):
            return
        rows[:] = [e for e in rows if not (e["user"] == user and secrets.compare_digest(e["ticket"], _hash(ticket)))]

    _change(model_id, act)


def status(model_id: str) -> dict:
    """``{"editor": account or None, "since": seconds since 1970 or None, "waiting": how many}``; no ticket, nothing is written."""
    now = _now()
    rows = _live(json_store.read_json(_path(model_id), {}), now)
    return {"editor": rows[0]["user"] if rows else None, "since": (rows[0]["editing_since"] or now) if rows else None,
            "waiting": max(0, len(rows) - 1)}


@contextmanager
def writing(model_id: str, user: str, ticket: Optional[str]) -> Iterator[None]:
    """Around one save, OUTSIDE the lock of the model folder; the check of ``based_on`` belongs inside.  Raises :class:`RightLost` before anything is written; an error inside leaves the right where it is."""
    path = _path(model_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    with json_store.lock_for(path):
        def check(rows: list[dict], now: float) -> None:
            if ticket:
                if _place(rows, _mine(rows, user, ticket))["state"] != "editing":
                    raise RightLost("Somebody else is editing this model; you are in the queue")
            elif rows:
                raise RightLost("%s is editing this model now" % rows[0]["user"])

        _change(model_id, check)
        yield
        if ticket:
            release(model_id, user, ticket)


@contextmanager
def automatic(model_id: str, user: str) -> Iterator[None]:
    """One short command-line turn, serialized with all browser claims and writes.

    Keep the rights lock until the model version has been committed. A waiting
    editor counts as busy too; the caller must not jump the queue.
    """
    path = _path(model_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    with json_store.lock_for(path):
        rows = _live(json_store.read_json(path, {}), _now())
        if rows:
            raise RightLost("This model has an active write right")
        claim = take(model_id, user)
        try:
            yield
        finally:
            release(model_id, user, claim["ticket"])


@contextmanager
def reading(model_id: str, user: str, ticket: str) -> Iterator[None]:
    """Check the current turn without consuming it; the lock closes the check-to-read gap."""
    path = _path(model_id)
    with json_store.lock_for(path):
        rows = _live(json_store.read_json(path, {}), _now())
        if not rows or _place(rows, _mine(rows, user, ticket))["state"] != "editing":
            raise RightLost("Your editing turn is not current")
        yield
