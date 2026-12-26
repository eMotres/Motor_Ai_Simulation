"""Read-only export of the companies catalogue, the production motor prices and the placed orders for MOTRES ERP (owner
2026-10-18: "the company catalogue must be synchronised with the ERP, and the motor price we compute in production must
reach the ERP"; orders 2026-12-25).  The ERP pulls; nothing here writes a company, a price or an order (the feed of orders
keeps one file of its own: what it gave last).  Bank details are never stored in the directory, so none can leave here.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import time
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional

SCHEMA = "aerostator-erp-export-1"


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# ── companies + people ───────────────────────────────────────────────────────

_COMPANY_KEYS = ("legal_name", "local_name", "country", "address", "phone", "website", "reg_no", "vat_no", "roles",
                 "notes", "domains", "source", "created", "updated")
_DOC_KEYS = ("id", "number", "date", "kind", "currency", "total", "status", "paid_on", "terms", "lines")


def directory_export() -> Dict[str, Any]:
    from motor_ai_sim.directory import store
    companies = store.load_companies()
    people = {p["id"]: p for p in store.load_people() if isinstance(p, dict) and p.get("id")}
    affs = [a for a in store.load_affiliations() if isinstance(a, dict)]
    out = []
    for c in companies:
        if not isinstance(c, dict) or not c.get("id"):
            continue
        row: Dict[str, Any] = {"id": c["id"], **{k: c.get(k) for k in _COMPANY_KEYS}}
        row["nda_status"] = (c.get("nda") or {}).get("status")
        row["verification_status"] = (c.get("verification") or {}).get("status")
        row["documents"] = [{k: d.get(k) for k in _DOC_KEYS} for d in c.get("documents") or [] if isinstance(d, dict)]
        row["people"] = []
        for a in affs:
            if a.get("company_id") != c["id"] or a.get("status") == "ended":
                continue
            p = people.get(a.get("person_id"))
            if not p:
                continue
            row["people"].append({"id": p["id"], "name": p.get("name"), "emails": p.get("emails") or [],
                                  "phone": p.get("phone"), "title": a.get("title"), "status": a.get("status"),
                                  "updated": max(str(p.get("updated") or ""), str(a.get("updated") or ""))})
        out.append(row)
    return {"schema": SCHEMA, "generated_at": _now(), "companies": out}


# ── production motor prices ──────────────────────────────────────────────────

def _price_of(die: str, config: str, production: Dict[str, Any]) -> Dict[str, Any]:
    from motor_ai_sim.production import categories, models, store
    costs = store.load_file(die, config, "costs.json") or {}
    bom_rows = (store.load_file(die, config, "bom.json") or {}).get("rows", [])
    cost_map = {r["part_id"]: r for r in costs.get("rows", []) if isinstance(r, dict) and r.get("part_id")}
    rows = []
    for br in bom_rows:
        if not isinstance(br, dict):
            continue
        pid = str(br.get("part_id") or "")
        cr = cost_map.get(pid)
        if cr:
            nr = models.normalize_cost_row(cr)
            nr["part_id"] = pid
            rows.append(nr)
        else:
            rows.append({"part_id": pid, "unit_price": None, "currency": "CNY"})
    qty = max(0, int(production.get("order_quantity") or 0))
    s = models.compute_cost_summary(bom_rows, rows, costs.get("extras", []), costs.get("margin_pct", 0.0), qty,
                                   assembly=costs.get("assembly_cost"),
                                   service_ids=categories.service_part_ids((store.load_file(die, config, "parts.json") or {}).get("parts")))
    currencies = Counter(str(r.get("currency") or "CNY") for r in rows if r.get("unit_price") is not None)
    title = production.get("title") if isinstance(production.get("title"), dict) else {}
    return {"id": f"{die}/{config}", "die": die, "config": config,
            "title": title.get("en") or title.get("zh") or f"{die} {config}",
            "status": production.get("status"), "revision": production.get("current_revision"),
            "currency": currencies.most_common(1)[0][0] if currencies else "CNY",
            "mixed_currencies": len(currencies) > 1,
            "order_quantity": qty,
            "unit_cost_per_motor": s["cost_per_motor"], "factory_price_per_motor": s["price_per_motor"],
            "margin_pct": s["margin_pct"], "parts_subtotal": s["parts_subtotal"], "tooling_subtotal": s["tooling_subtotal"],
            "extra_subtotal": s["extra_subtotal"], "missing_prices_count": s["missing_prices_count"],
            "updated_at": production.get("updated_at")}


def motor_prices_export() -> Dict[str, Any]:
    from motor_ai_sim.production import store
    root: Path = store.production_root()
    out: List[Dict[str, Any]] = []
    if root.is_dir():
        for p in sorted(root.glob("*/*/production.json")):
            try:
                prod = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            die, config = str(prod.get("die") or ""), str(prod.get("config") or "")
            if die and config:
                out.append(_price_of(die, config, prod))
    return {"schema": SCHEMA, "generated_at": _now(), "productions": out,
            "note": "unit_cost_per_motor = sum of the BOM line prices per motor + extras; factory_price_per_motor = "
                    "cost / (1 - margin); prices are per motor in the production's currency"}


# ── placed orders (docs/ERP_ORDERS_FEED.md) ──────────────────────────────────
#
# When an order last changed is not stamped where it is written: an order is spread over three files (the order, its prices, the goods
# received) and a dozen functions write them.  The feed compares what it gives now with what it gave before instead, so no way of
# changing an order can be forgotten.

#: next to the counter of the order numbers: ``{"orders": {order id: {"digest", "changed_at", "seen", "missing_since"?, "gone"?}}}``, no prices
FEED_STATE_FILE = "erp_orders_feed.json"
#: an order that is nowhere to be found, without a record that it was deleted, counts as withdrawn only after this time: the folder of a
#: production is moved when its motor is renamed
MISSING_S = 3600


def parse_since(text: Optional[str]) -> Optional[str]:
    """``changed_since`` in UTC, to the second; ``None`` for everything.  ``ValueError`` for a time that cannot be read or has no time zone."""
    if text is None:
        return None
    at = datetime.datetime.fromisoformat(text.strip())
    if at.tzinfo is None:
        raise ValueError("no time zone")
    return at.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _whole(x: float) -> Any:
    return int(x) if x == int(x) else x


def _revision_at(revisions: List[Any], at: str) -> Optional[str]:
    """The revision of the production that was the released one when the order was placed; ``None`` when nothing was released yet."""
    before = [(str(r.get("date") or ""), i, str(r.get("number") or "")) for i, r in enumerate(revisions) if isinstance(r, dict) and str(r.get("date") or "") <= at]
    return max(before)[2] or None if before else None


def _withdrawn(oid: str, number: Any, die: str, config: str, supplier_id: Any, dates: List[dict]) -> Dict[str, Any]:
    """An order that was placed and is a draft again, or is deleted: only the fact.  What is in the draft now is nobody's business outside."""
    return {"id": oid, "number": number, "production": {"id": f"{die}/{config}", "die": die, "config": config}, "status": "withdrawn",
            "supplier_company_id": supplier_id, "first_placed_at": dates[0]["at"] if dates else None, "status_dates": dates}


def _fit(text: Any, most: int) -> Any:
    """A text no longer than the ERP takes it (section 11 of its contract): it refuses the whole answer for one that is longer."""
    return text.strip()[:most - 1] + "…" if isinstance(text, str) and len(text.strip()) > most else text


def _order_row(o: Dict[str, Any], die: str, config: str, prices: Dict[str, Any], received: Dict[str, float], revisions: List[Any]) -> Dict[str, Any]:
    from motor_ai_sim.production import order as O
    dates = O.status_dates(o)
    lines = []
    for ln in o["lines"]:
        name = ln.get("name") if isinstance(ln.get("name"), dict) else {"en": str(ln.get("name") or ""), "zh": ""}
        p = prices.get(ln["part_id"])
        p = p if isinstance(p, dict) and p.get("unit_price") else {}
        lines.append({"part_id": ln["part_id"], "name": {k: _fit(v, 300) for k, v in name.items()}, "category": _fit(ln.get("category"), 60),
                      "revision": _fit(ln.get("revision"), 60) or None, "qty": ln.get("qty"), "qty_received": _whole(received.get(ln["part_id"], 0.0)),
                      "unit_price": p.get("unit_price"), "currency": p.get("currency")})
    currencies = {ln["currency"] for ln in lines if ln["currency"]}
    seller = o.get("shop_order") or {}
    placed = next((d["at"] for d in reversed(dates) if d["status"] == "ordered"), None)
    return {"id": o["id"], "number": _fit(o.get("number"), 100) or None, "production": {"id": f"{die}/{config}", "die": die, "config": config}, "status": o["status"],
            "supplier_company_id": (o.get("supplier") or {}).get("id"), "first_placed_at": dates[0]["at"] if dates else None, "status_dates": dates,
            "placed_by": o.get("placed_side"), "list": o.get("list") or "parts", "revision": _fit(_revision_at(revisions, str(placed or "")), 40), "motors": o.get("motors"),
            "seller_order_no": seller.get("number") or None, "seller_order_date": seller.get("on") or None,
            "currency": currencies.pop() if len(currencies) == 1 else None, "lines": lines}


def _order_rows(root: Path, known: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Every order that was ever placed, by its id.  A file that is there and cannot be read stops the feed (``StoreUnreadable``, 503): its orders must not
    look as if they were gone."""
    from motor_ai_sim.json_store import read_json_strict
    from motor_ai_sim.production import order as O, order_bom, store
    rows: Dict[str, Dict[str, Any]] = {}
    for f in sorted(root.glob("*/*/" + O.ORDERS_FILE)):
        doc = read_json_strict(f, {})
        prod = read_json_strict(f.parent / "production.json", {})
        die, config = str(prod.get("die") or ""), str(prod.get("config") or "")
        if not die or not config:
            continue
        orders = [O._normal(o) for o in doc.get("orders") or [] if isinstance(o, dict) and o.get("id")]
        placed = [o for o in orders if o["status"] != "draft" and (o["status"] != "cancelled" or o.get("placed_at"))]
        if any(not o.get("number") for o in placed):
            orders = O.list_orders(die, config)                       # gives an order from before the numbers its number, as the Orders tab does
            placed = [o for o in orders if o["id"] in {x["id"] for x in placed}]
        own = store.path_for(die, config) == f.parent.resolve()
        if own and any("placed_side" not in o for o in placed):
            orders = O.decide_sides(die, config)                      # an order from before the side was kept gets it once, for the same reason
            placed = [o for o in orders if o["id"] in {x["id"] for x in placed}]
        here: Dict[str, Dict[str, Any]] = {}
        if placed:
            prices = read_json_strict(f.parent / "order_prices.json", {}).get("orders") or {}
            revisions = read_json_strict(f.parent / "revisions.json", {}).get("revisions") or []
            read_json_strict(f.parent / "procurement.json", {})
            totals = order_bom.received_total(die, config)
            for o in placed:
                here[o["id"]] = _order_row(o, die, config, prices.get(o["id"]) or {}, order_bom.received_of(o, orders, totals), revisions)
        gone = [(o["id"], o.get("number"), (o.get("supplier") or {}).get("id"), O.status_dates(o)) for o in orders if o["id"] not in here]
        gone += [(x.get("id"), x.get("number"), x["placed"].get("supplier_id"), x["placed"].get("dates") or [])
                 for x in doc.get("deleted") or [] if isinstance(x, dict) and x.get("id") and isinstance(x.get("placed"), dict)]
        for oid, number, supplier_id, dates in gone:
            if dates:
                seen = (known.get(oid) or {}).get("seen") or {}
                here[oid] = _withdrawn(oid, number, die, config, seen.get("supplier_company_id", supplier_id), dates)
        rows.update({k: v for k, v in here.items() if own or k not in rows})      # a copy of the folder never replaces the production itself
    return rows


def orders_export(changed_since: Optional[str] = None) -> Dict[str, Any]:
    """The orders placed in production, with ``changed_at`` = when this feed first gave the row as it is now.  The caller keeps ``as_of`` and sends it back
    as ``changed_since``; an order that changed in that very second is given twice, never left out."""
    from motor_ai_sim import json_store
    from motor_ai_sim.production import store
    since = parse_since(changed_since)
    root = store.production_root()
    if not root.is_dir():
        return {"schema": SCHEMA, "generated_at": _now(), "as_of": _now(), "orders": []}
    path = root / FEED_STATE_FILE
    with json_store.lock_for(path):
        known = json_store.read_json_strict(path, {}).get("orders") or {}
        as_of = max([_now(), *(str(e.get("changed_at") or "") for e in known.values())])           # never before a time already given, whatever the clock does
        rows = _order_rows(root, known)
        state: Dict[str, Any] = {}
        for oid, e in known.items():
            if oid in rows:
                continue
            seen = e.get("seen") or {}
            missing = e.get("missing_since") or as_of
            if not e.get("gone") and _seconds(missing, as_of) < MISSING_S:
                state[oid] = {**e, "missing_since": missing}                                       # not given this time, neither as changed nor as withdrawn
                continue
            if not e.get("gone"):
                seen = {**seen, "status_dates": [*seen.get("status_dates", []), *([] if seen.get("status") == "withdrawn" else [{"status": "withdrawn", "at": missing, "on": None}])]}
            p = seen.get("production") or {}
            rows[oid] = {**_withdrawn(oid, seen.get("number"), p.get("die", ""), p.get("config", ""), seen.get("supplier_company_id"), seen["status_dates"]), "gone": True}
        out = []
        for oid, row in rows.items():
            gone = row.pop("gone", False)
            digest = hashlib.sha256(json.dumps(row, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
            old = known.get(oid) or {}
            changed_at = old["changed_at"] if old.get("digest") == digest else as_of
            state[oid] = {"digest": digest, "changed_at": changed_at, "seen": {k: row[k] for k in ("number", "production", "status", "supplier_company_id", "status_dates")},
                          **({"gone": True} if gone else {})}
            if since is None or changed_at >= since:
                out.append({**row, "changed_at": changed_at})
        if state != known:
            json_store.atomic_write_json(path, {"orders": state})
    out.sort(key=lambda r: (r["changed_at"], r["id"]))
    return {"schema": SCHEMA, "generated_at": _now(), "as_of": as_of, "orders": out}


def _seconds(a: str, b: str) -> float:
    f = "%Y-%m-%dT%H:%M:%SZ"
    return (datetime.datetime.strptime(b, f) - datetime.datetime.strptime(a, f)).total_seconds()
