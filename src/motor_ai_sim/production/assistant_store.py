"""The cards the assistant showed in one production (``assistant_cards.json`` in its own folder): what will be written, who may confirm it, until when.

A card belongs to the person it was shown to.  It is confirmed once, within :data:`TTL_S`; a newer card of the same conversation closes the older one.  The cards of a
project stand in its own folder in the same form (``development.assistant_projects``: :func:`new_card`, :func:`keep`, :func:`find`, :func:`mark`).  Whether an order came out of it is decided by the ORDER (its ``card`` key, ``order.order_of_card``), not here: that is written under the lock the order is made under."""
from __future__ import annotations

import time
from typing import Any, Optional

from motor_ai_sim.production import models, store

CARDS_FILE = "assistant_cards.json"
TTL_S = 30 * 60
KEEP_S = 7 * 24 * 3600
KEEP_MAX = 200                      # of one person: the oldest go first, they are past their half hour long ago


def _who(email: Any) -> str:
    return str(email or "").strip().lower()


def new_card(*, op: str, by: str, sid: str, body: dict, digest: str) -> dict:
    now = int(time.time())
    return {"id": models._new_id("card"), "op": op, "by": _who(by), "sid": str(sid or "")[:80], "created_at": now, "expires_at": now + TTL_S, "state": "open",
            "body": body, "digest": digest, "order_id": None}


def keep(d: dict, card: dict) -> None:
    """Put a new card into the file."""
    kept = [c for c in d.get("cards") or [] if isinstance(c, dict) and card["created_at"] - int(c.get("created_at") or 0) < KEEP_S]
    for c in kept:
        if c.get("state") == "open" and c.get("by") == card["by"] and c.get("sid") == card["sid"]:
            c["state"] = "replaced"
    old = [c["id"] for c in kept if c.get("by") == card["by"] and c.get("id")][:1 - KEEP_MAX]
    d["cards"] = [*(c for c in kept if c.get("id") not in old), card]


def find(d: Any, card_id: str, by: str) -> Optional[dict]:
    """The card of THIS person; somebody else's card reads like a missing one."""
    return next((c for c in (d or {}).get("cards") or [] if isinstance(c, dict) and c.get("id") == card_id and c.get("by") == _who(by)), None)


def mark(d: dict, card_id: str, state: str, order_id: Optional[str] = None) -> None:
    for c in d.get("cards") or []:
        if isinstance(c, dict) and c.get("id") == card_id:
            c["state"] = state
            if order_id:
                c["order_id"] = order_id


def expired(card: dict) -> bool:
    return time.time() > float(card.get("expires_at") or 0)


def add(die: str, config: str, *, op: str, by: str, sid: str, body: dict, digest: str) -> dict:
    card = new_card(op=op, by=by, sid=sid, body=body, digest=digest)
    store.mutate_file(die, config, CARDS_FILE, lambda d: keep(d, card))
    return card


def get(die: str, config: str, card_id: str, by: str) -> Optional[dict]:
    return find(store.load_file(die, config, CARDS_FILE), card_id, by)


def close(die: str, config: str, card_id: str, state: str, order_id: Optional[str] = None) -> None:
    store.mutate_file(die, config, CARDS_FILE, lambda d: mark(d, card_id, state, order_id))
