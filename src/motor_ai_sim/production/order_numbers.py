"""Order numbers unique across ALL productions (owner 2026-12-17: «нумерация ордеров должна быть разная ... чтобы я говорил, какой ордер, мы
понимали все»; three productions each had a PO-2026-001).

One counter per year for the whole production store, ``<production root>/order_numbers.json`` (``{"years": {"2026": {"last": N, ...}}}``),
written under its own cross-process lock (``json_store.mutate_json``).  A year is SEEDED on its first use from the highest PO-<year>-NNN that
exists anywhere in the store, in the orders and in the record of deleted orders, so the new numbers continue above every number ever issued.
A number is never reused: a deleted or failed order keeps its number spent.

Existing duplicates are not changed here.  ``duplicates()`` lists them (read-only); ``renumber()`` gives ONE draft that no supplier has
seen a fresh number - an audited admin action run by the coordinator after the owner's yes - and refuses an order a supplier may have seen."""
from __future__ import annotations

import datetime
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from motor_ai_sim import json_store
from motor_ai_sim.production import models, store

COUNTER_FILE = "order_numbers.json"
ORDERS_FILE = "orders.json"
_NUMBER = re.compile(r"^PO-(\d{4})-(\d+)$")


def _counter_path() -> Path:
    return store.production_root() / COUNTER_FILE


#: shop orders (bought on an outside shop, production.shop_orders) share the one series of numbers
SHOP_ORDERS_FILE = "shop_orders.json"


def _orders_files() -> List[Path]:
    root = store.production_root()
    return sorted([*root.glob(f"*/*/{ORDERS_FILE}"), *root.glob(f"*/*/{SHOP_ORDERS_FILE}")]) if root.is_dir() else []


def _all_numbers() -> List[tuple]:
    """(number, orders file, order or deleted record, deleted?) for every numbered order and deletion record in the store."""
    out = []
    for f in _orders_files():
        doc = json_store.read_json(f, default={}) or {}
        for o in doc.get("orders", []) or []:
            if isinstance(o, dict) and o.get("number"):
                out.append((str(o["number"]), f, o, False))
        for x in doc.get("deleted", []) or []:
            if isinstance(x, dict) and x.get("number"):
                out.append((str(x["number"]), f, x, True))
    return out


def highest(year: int) -> int:
    """The highest running number of ``year`` issued anywhere in the store (0 = none)."""
    best = 0
    for number, *_ in _all_numbers():
        m = _NUMBER.match(number)
        if m and int(m.group(1)) == year:
            best = max(best, int(m.group(2)))
    return best


def allocate(year: Optional[int] = None) -> str:
    """The next order number, unique across all productions: ``PO-<year>-<NNN>``.  Two productions allocating at once never get the same one."""
    y = int(year or datetime.datetime.now(datetime.timezone.utc).year)
    got: Dict[str, int] = {}

    def mut(doc):
        doc = doc if isinstance(doc, dict) else {}
        years = doc.setdefault("years", {})
        cur = years.get(str(y))
        if not isinstance(cur, dict) or not isinstance(cur.get("last"), int):
            seed = highest(y)
            cur = {"last": seed, "seeded_from": seed, "seeded_at": models._now()}
        cur["last"] = int(cur["last"]) + 1
        years[str(y)] = cur
        got["n"] = cur["last"]
        return doc
    json_store.mutate_json(_counter_path(), mut, default={})
    return "PO-%d-%03d" % (y, got["n"])


def _key_of(f: Path) -> Dict[str, str]:
    """die / config of an orders file, from the production record next to it (the folder names are slugs)."""
    prod = json_store.read_json(f.parent / "production.json", default={}) or {}
    return {"die": str(prod.get("die") or f.parent.parent.name), "config": str(prod.get("config") or f.parent.name)}


def supplier_may_have_seen(o: dict) -> bool:
    """True when a supplier may have seen this order: anything but a draft, or a draft that was sent, or that carries an attachment (a PI,
    a quote).  Conservative on purpose: such an order keeps its number."""
    if str(o.get("status") or "draft") != "draft":
        return True
    if any(isinstance(h, dict) and str(h.get("status") or "") in ("sent_to_supplier", "ordered", "placed") for h in o.get("history") or []):
        return True
    return bool(o.get("attachments") or o.get("placed_at") or o.get("sent"))


def duplicates() -> List[dict]:
    """Every order number held by more than one order, with where each one is (no prices, no lines): read-only."""
    by: Dict[str, List[dict]] = {}
    for number, f, o, deleted in _all_numbers():
        if deleted:
            continue
        by.setdefault(number, []).append({**_key_of(f), "order_id": str(o.get("id") or ""), "status": str(o.get("status") or ""),
                                          "created_at": o.get("created_at"), "supplier": (o.get("supplier") or {}).get("name"),
                                          "supplier_may_have_seen": supplier_may_have_seen(o)})
    return [{"number": n, "orders": rows} for n, rows in sorted(by.items()) if len(rows) > 1]


class RenumberError(ValueError):
    def __init__(self, code: str, message: str, status: int = 409):
        super().__init__(message)
        self.code, self.status = code, status


def renumber(die: str, config: str, order_id: str, who: str, *, dry_run: bool = True) -> dict:
    """Give ONE draft order that no supplier has seen a fresh global number; the old one is kept on the order (``number_was``) and in the
    audit.  ``dry_run`` (the default) only says what would happen."""
    doc = store.load_file(die, config, ORDERS_FILE) or {}
    o = next((x for x in doc.get("orders", []) if isinstance(x, dict) and x.get("id") == order_id), None)
    if o is None:
        raise RenumberError("not_found", "No such order in this production.", 404)
    if supplier_may_have_seen(o):
        raise RenumberError("supplier_seen", "A supplier may have seen this order (it is not a draft, was sent or has an attachment): "
                                             "it keeps its number.")
    old = str(o.get("number") or "")
    if dry_run:
        return {"dry_run": True, "order_id": order_id, "number": old, "would_get": "the next global number"}
    new = allocate()

    def put(d):
        for x in d.get("orders", []):
            if isinstance(x, dict) and x.get("id") == order_id:
                if supplier_may_have_seen(x):
                    raise RenumberError("supplier_seen", "The order changed meanwhile: a supplier may have seen it.")
                x.setdefault("number_was", []).append(old)
                x["number"] = new
    store.mutate_file(die, config, ORDERS_FILE, put)
    po = o.get("po") or {}
    if po.get("company_id") and po.get("doc_id"):
        from motor_ai_sim.directory import service
        service.update_document(po["company_id"], po["doc_id"], {"number": new}, actor=who)      # the PO draft carries the order number
    store.append_audit(die, config, models.audit_entry(who, "update", "order", order_id, {"renumber": {"old": old, "new": new}}))
    return {"dry_run": False, "order_id": order_id, "old": old, "number": new}
