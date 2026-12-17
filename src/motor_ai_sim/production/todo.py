"""What is waiting for a factory member, over all his productions (owner 2026-12-17: «нужно сделать так что бы все действия были
очевидные и люди понимали что сделать»): one row per thing to do, each naming the production and the place that does it.

Only a production's ``oem`` members get rows (our staff have their own lists).  Every row is built from the helpers that already decide
what this member may see, so a row never says more than the page it opens:

- ``nda``       the production is closed for him (``access.full_view_denial``); nothing else is listed for it until it opens
- ``prices``    an order of HIS company that still waits for his prices (``offers_routes.supplier_orders``: ``unpriced + pending``); only
                for a category-scoped supplier - the one who has the Quotes view
- ``revision``  a revision he has not acknowledged (``revision_ack.pending``: already skips a revision that does not touch his parts)
- ``messages``  unread messages in the threads he may read (``scope`` for a scoped supplier, ``scope.order_thread_visible`` otherwise)

Counts, numbers and names only: no price, no other member, no customer, no other supplier.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Dict, List

from fastapi import Request

from motor_ai_sim.production import access, models, revision_ack, scope, store, unread

log = logging.getLogger(__name__)

#: the production sub-tab each kind opens (ProductionPage TabId)
TARGET_TAB = {"nda": None, "prices": "quotes", "revision": "changes", "messages": "discussion"}


def _memberships(email: str) -> List[dict]:
    root = store.production_root()
    out: List[dict] = []
    if not root.is_dir():
        return out
    for d in sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")):
        for c in sorted(p for p in d.iterdir() if p.is_dir() and not p.name.startswith(".")):
            rec = store._read_json(c / "production.json", default={}) if (c / "production.json").is_file() else {}
            if isinstance(rec, dict) and rec.get("die") and rec.get("status", "active") != "archived" and models.is_member(email, rec) == "oem":
                out.append(rec)
    return out


def rows_for(request: Request, user: dict) -> List[Dict[str, Any]]:
    from motor_ai_sim.production import offers_routes
    from motor_ai_sim.production.routes import _list_designation
    email = str(user.get("email") or "").strip().lower()
    now = time.time()
    out: List[Dict[str, Any]] = []
    for rec in _memberships(email):
        die, config = str(rec["die"]), str(rec["config"])
        head = {"die": die, "config": config, "designation": _list_designation(rec)}

        def row(kind: str, **kw: Any) -> None:
            out.append({**head, "kind": kind, "tab": TARGET_TAB[kind], **kw})

        if access.full_view_denial(request, user, rec) is not None:
            row("nda")
            continue
        cats = scope.member_categories(email, rec)
        try:
            if cats is not None:
                for o in offers_routes.supplier_orders(die, config, rec, email):
                    waiting = int(o.get("unpriced") or 0) + int(o.get("pending") or 0)
                    if waiting:
                        row("prices", order_id=o.get("id"), number=o.get("number"), lines=waiting)
            revisions = [r for r in store.load_file(die, config, "revisions.json").get("revisions") or [] if isinstance(r, dict)]
            for r in revision_ack.pending(die, config, rec, revisions, now):
                if r.get("email") == email:
                    row("revision", number=r.get("number"))
            if cats is not None:
                threads = scope.for_member(die, config, email, rec).threads(unread.threads_with_unread(die, config, email))
                n = sum(int(t.get("unread") or 0) for t in threads)
            else:
                n = unread.production_count(die, config, email, None, lambda t, _rec=rec: scope.order_thread_visible(user, _rec, t))
            if n:
                row("messages", count=n)
        except Exception:                                   # noqa: BLE001 - one broken production never empties the whole list
            log.warning("to-do rows failed for %s/%s", die, config, exc_info=True)
    return out
