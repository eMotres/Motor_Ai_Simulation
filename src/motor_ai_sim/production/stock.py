"""Stock (Orders design PR 4, owner 2026-12-17: «да нужно сделать склад»): what was bought on a shop and not allocated to a production.

There is no separate truth: the stock is computed from the shop orders - the ``to_stock`` quantity of every line of a RECEIVED (or partly
received) shop order, at its landed unit cost (goods + its share of the fees, ``shop_orders.landed``) in the order's currency - plus a
ledger of corrections, ``<production root>/stock_ledger.jsonl``, one JSON line per correction {id, at, by, kind, item, qty_delta, reason,
location}.  A correction is itself the audit.  Step 2 (later): an ``issue`` entry {item, qty, die, config, part_id} lowers the stock and
adds its cost to that production at the stored landed cost - the same ledger, no reshaping.

An ITEM is keyed by its shop code, else its MPN, else its description (trimmed, case-blind)."""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

from motor_ai_sim import json_store
from motor_ai_sim.production import models, store
from motor_ai_sim.production import shop_orders as S

LEDGER_FILE = "stock_ledger.jsonl"
IN_STOCK_STATES = ("received", "partly_received")


class StockError(ValueError):
    def __init__(self, code: str, message: str, status: int = 422):
        super().__init__(message)
        self.code, self.status = code, status


def item_key(code: Any, mpn: Any = "", description: Any = "") -> str:
    for v in (code, mpn, description):
        s = re.sub(r"\s+", " ", str(v or "")).strip().lower()
        if s:
            return s[:120]
    return ""


def _ledger_path():
    return store.production_root() / LEDGER_FILE


def ledger() -> List[dict]:
    p = _ledger_path()
    if not p.is_file():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


def items() -> List[Dict[str, Any]]:
    """Every stock item: quantity (sources + corrections), its sources with the landed unit cost per order, the last location note."""
    by: Dict[str, Dict[str, Any]] = {}
    root = store.production_root()
    for f in (sorted(root.glob(f"*/*/{S.FILE}")) if root.is_dir() else []):
        doc = json_store.read_json(f, default={}) or {}
        prod = json_store.read_json(f.parent / "production.json", default={}) or {}
        for o in doc.get("orders", []) or []:
            if not isinstance(o, dict) or o.get("status") not in IN_STOCK_STATES:
                continue
            lines = {ln.get("line_id"): ln for ln in o.get("lines") or [] if isinstance(ln, dict)}
            for b in S.landed(o):
                if b["kind"] != "stock" or not b["qty"]:
                    continue
                ln = lines.get(b["line_id"]) or {}
                key = item_key(ln.get("code"), ln.get("mpn"), ln.get("description"))
                if not key:
                    continue
                it = by.setdefault(key, {"key": key, "code": ln.get("code") or "", "mpn": ln.get("mpn") or "", "description": ln.get("description") or "",
                                         "part_id": ln.get("part_id") or "", "qty": 0, "sources": [], "corrections": 0, "location": ""})
                it["qty"] += b["qty"]
                it["sources"].append({"order_id": o.get("id"), "number": o.get("number"), "shop": o.get("shop"), "shop_order_number": o.get("shop_order_number"),
                                      "die": prod.get("die"), "config": prod.get("config"), "status": o.get("status"), "received_on": o.get("received_on"),
                                      "qty": b["qty"], "currency": b["currency"], "unit_cents": round(b["landed_cents"] / b["qty"], 4),
                                      "landed_cents": b["landed_cents"]})
    for e in ledger():
        key = str(e.get("item") or "")
        if not key:
            continue
        it = by.setdefault(key, {"key": key, "code": e.get("code") or "", "mpn": "", "description": e.get("description") or "", "part_id": "",
                                 "qty": 0, "sources": [], "corrections": 0, "location": ""})
        if e.get("kind") == "correction":
            it["qty"] += int(e.get("qty_delta") or 0)
            it["corrections"] += 1
        if e.get("location") is not None:
            it["location"] = str(e.get("location") or "")
    for it in by.values():
        cost: Dict[str, Dict[str, float]] = {}
        for s in it["sources"]:
            c = cost.setdefault(s["currency"], {"qty": 0, "cents": 0})
            c["qty"] += s["qty"]
            c["cents"] += s["landed_cents"]
        # the average landed unit cost per currency over its sources (never across currencies)
        it["unit_cost"] = {cur: round(v["cents"] / v["qty"] / 100, 4) for cur, v in sorted(cost.items()) if v["qty"]}
    return sorted(by.values(), key=lambda x: (x["description"] or x["code"] or x["key"]).lower())


#: what a source shows to who may NOT read the orders of its production: the shop, the quantity, the state (partly received is marked)
SOURCE_PUBLIC = ("shop", "qty", "status", "currency")


def project(it: dict, money: bool, readable: Optional[set] = None) -> dict:
    """An item as a reader gets it: no unit or landed cost without ``money``; a source names its production, order and dates only when
    ``readable`` (the (die, config) whose orders the reader may read; None = all) holds its production."""
    out = {**it, "sources": []}
    for s in it["sources"]:
        src = dict(s) if readable is None or (s.get("die"), s.get("config")) in readable else {k: s.get(k) for k in SOURCE_PUBLIC}
        if not money:
            src.pop("unit_cents", None)
            src.pop("landed_cents", None)
        out["sources"].append(src)
    if not money:
        out.pop("unit_cost", None)
    out["partly_received"] = any(s.get("status") == "partly_received" for s in it["sources"])
    return out


def correct(who: str, body: Any, via: str = "") -> dict:
    """A correction {item, qty_delta (a whole number, not 0), reason, location?} or a location note alone {item, location}.  The stock of an
    item never goes below 0.  ``via``: who wrote it for the person (the assistant)."""
    if not isinstance(body, dict):
        raise StockError("bad_body", "A correction is a JSON object.")
    key = item_key(body.get("item"))
    if not key:
        raise StockError("item_required", "Name the item (its key).")
    reason = " ".join(str(body.get("reason") or "").split())[:300]
    loc = body.get("location")
    delta_raw = body.get("qty_delta", 0)
    if isinstance(delta_raw, bool) or not isinstance(delta_raw, int):
        raise StockError("bad_qty", "qty_delta is a whole number.")
    if delta_raw == 0 and loc is None:
        raise StockError("nothing", "Give a quantity change or a location.")
    if delta_raw and not reason:
        raise StockError("reason_required", "A quantity correction needs a reason.")
    entry = {"id": models._new_id("stk"), "at": models._now(), "by": who, "kind": "correction" if delta_raw else "location",
             "item": key, "qty_delta": delta_raw, "reason": reason,
             **({"location": " ".join(str(loc or "").split())[:200]} if loc is not None else {}),
             **({"via": via} if via else {})}
    p = _ledger_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    with json_store.lock_for(p):                           # read, check and append under ONE lock: two corrections never take it below 0
        current = next((it for it in items() if it["key"] == key), None)
        if delta_raw and (current["qty"] if current else 0) + delta_raw < 0:
            raise StockError("negative", "The stock of this item cannot go below 0.", 409)
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry
