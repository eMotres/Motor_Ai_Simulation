"""The BOM price follows the order (owner 2026-12-22: «да, согласен со всеми пятью пунктами»).

* From the moment an order is placed, the price of its line IS the BOM price of that part, and it follows every later change of the order's price: typed,
  from the invoice, submitted by the supplier, or read from his file.  A draft writes nothing: its price is a plan and the BOM price stays editable.
* After placing, the BOM price is changed only in the order (:func:`locks`, :func:`refuse_locked`).  The newest placed order that holds the part keeps the
  lock; the newest placed order with a price for it gives the price.
* The order's currency is taken as it is; nothing is converted.
* One active order per BOM position (:func:`active_orders`): a second one is refused with the number of the first until every piece is received, or until the
  first one is deleted or cancelled.
* Revert to draft / cancel: the last price STAYS in the BOM, marked as released, and the field is editable again (:func:`release`).

The server writes, not the person: nobody gains a right or a view on the BOM by it, and callers for the supplier return nothing of the result.  Every write goes
through ``costs_write`` (one conversion, one ``price_source``) and leaves an ``order_to_bom`` audit row with old -> new.  Running it again changes nothing."""
from __future__ import annotations

from typing import Any, Iterable, Optional

from motor_ai_sim.production import costs_write, models, order as O, store

PLACED = ("ordered", "paid")


def _rows(die: str, config: str, name: str) -> list[dict]:
    return [r for r in (store.load_file(die, config, name) or {}).get("rows", []) if isinstance(r, dict)]


def bom_rows(die: str, config: str, tooling: bool) -> dict[str, dict]:
    return {str(r.get("part_id")): r for r in _rows(die, config, "bom_tooling.json" if tooling else "bom.json")}


def part_lines(die: str, config: str) -> dict[str, tuple[bool, dict]]:
    """``{part_id: (tooling list?, its row)}``: the line a part is ordered by; the motor list wins for a part that stands in both."""
    return {**{pid: (True, r) for pid, r in bom_rows(die, config, True).items()},
            **{pid: (False, r) for pid, r in bom_rows(die, config, False).items()}}


def _age(o: dict) -> tuple:
    """Newest last: the day an order was placed, then the moment, then its number."""
    return str(o.get("placed_on") or ""), str(o.get("placed_at") or ""), str(o.get("number") or "")


def _placed(die: str, config: str, tooling: bool) -> list[dict]:
    """The placed orders (ordered / paid) of one list, newest first."""
    found = [o for o in O.list_orders(die, config) if bool(o.get("list")) == tooling and o.get("status") in PLACED]
    return sorted(found, key=_age, reverse=True)


def part_name(line: dict) -> str:
    n = line.get("name") or {}
    return str((n.get("en") or n.get("zh")) if isinstance(n, dict) else n or "") or str(line.get("part_id"))


# ── what is received, per order ──────────────────────────────────────────────

def received_total(die: str, config: str, part_ids: Optional[set] = None) -> dict[str, float]:
    """What the procurement rows hold as received (the receipts, else the simple ``qty_received``), over ALL orders of the part."""
    out: dict[str, float] = {}
    for r in _rows(die, config, "procurement.json"):
        if part_ids is None or r.get("part_id") in part_ids:
            rec = [x for x in r.get("receipts") or [] if isinstance(x, dict)]
            out[str(r.get("part_id"))] = sum(float(x.get("qty") or 0) for x in rec) if rec else float(r.get("qty_received") or 0)
    return out


def received_of(order: dict, orders: list[dict], totals: dict[str, float]) -> dict[str, float]:
    """``{part_id: received against THIS order}``.  The receipts of a part are one list in its procurement row; an order's line records what was already there
    when it was placed (``received_before``), so its own part ends where the next placed order of the same list begins."""
    same = [o for o in orders if o.get("id") != order.get("id") and (o.get("list") or "") == (order.get("list") or "") and o.get("placed_at")]
    out: dict[str, float] = {}
    for ln in order.get("lines") or []:
        pid = ln["part_id"]
        if not order.get("placed_at"):
            out[pid] = 0.0                                            # a draft: whatever is there came with an earlier order
            continue
        start = float(ln.get("received_before") or 0)
        later = sorted((str(o["placed_at"]), float(x["received_before"])) for o in same for x in o.get("lines") or []
                       if x.get("part_id") == pid and x.get("received_before") is not None)
        end = next((before for at, before in later if (at, before) > (str(order["placed_at"]), start)), totals.get(pid, 0.0))
        out[pid] = max(0.0, end - start)
    return out


# ── one active order per position ────────────────────────────────────────────

def active_orders(orders: list[dict], totals: dict[str, float], list_name: str, skip: str = "", statuses: Iterable[str] = ("draft", *PLACED)) -> dict[str, dict]:
    """``{part_id: order}`` of the positions held by an order of this list: a draft, or a placed order that is not received in full."""
    out: dict[str, dict] = {}
    for o in orders:
        if o.get("id") == skip or (o.get("list") or "") != (list_name or "") or o.get("status") not in statuses:
            continue
        got = received_of(o, orders, totals) if o.get("status") != "draft" else {}
        for ln in o.get("lines") or []:
            if o.get("status") == "draft" or got.get(ln["part_id"], 0.0) + 1e-9 < float(ln.get("qty") or 0):
                out.setdefault(ln["part_id"], o)
    return out


def refuse_second(orders: list[dict], totals: dict[str, float], list_name: str, lines: list[dict], skip: str = "",
                  statuses: Iterable[str] = ("draft", *PLACED)) -> None:
    held = active_orders(orders, totals, list_name, skip, statuses)
    clash = [(part_name(ln), str(held[ln["part_id"]].get("number") or "")) for ln in lines if ln["part_id"] in held]
    if clash:
        raise O.OrderError("already_ordered", "Already in an order: %s. Change the quantity there, or order again once it is received in full."
                           % "; ".join("%s (%s)" % c for c in clash), status=409)


# ── the price of the order in the BOM ────────────────────────────────────────

def plan(die: str, config: str, tooling: bool, part_ids: Optional[Iterable[str]] = None) -> dict[str, Any]:
    """What :func:`link` would write (nothing is written here): ``{"entries": [{part_id, unit_price, currency, source, extra, old}], "skipped": [...]}``.
    ``part_ids`` None = every part of the list that a placed order has a price for."""
    prices = (store.load_file(die, config, "order_prices.json") or {}).get("orders") or {}
    bom = bom_rows(die, config, tooling)
    cost = {str(r.get("part_id")): r for r in _rows(die, config, costs_write.cost_file(tooling))}
    wanted = None if part_ids is None else {str(p) for p in part_ids}
    entries: list[dict] = []
    skipped: list[dict] = []
    done: set = set()
    for o in _placed(die, config, tooling):
        for ln in o.get("lines") or []:
            pid = ln["part_id"]
            p = (prices.get(o["id"]) or {}).get(pid)
            if pid in done or (wanted is not None and pid not in wanted) or not isinstance(p, dict) or not p.get("unit_price"):
                continue
            done.add(pid)
            if pid not in bom:
                skipped.append({"part_id": pid, "why": "not_in_bom"})
                continue
            value, how = costs_write.order_line_price(p["unit_price"], bom[pid], int(ln.get("qty") or 0), tooling)
            if value is None:
                skipped.append({"part_id": pid, "why": "no_quantity_per_motor"})
                continue
            cur = cost.get(pid) or {}
            src = costs_write.source_of_row(cur) or {}
            if cur.get("unit_price") == value and cur.get("currency") == p["currency"] and src.get("order_id") == o["id"] and not src.get("released"):
                continue
            entries.append({"part_id": pid, "unit_price": value, "currency": p["currency"], "extra": how,
                            "source": {"kind": "order", "order_id": o["id"], "number": o.get("number"), "placed_on": o.get("placed_on"), "origin": p.get("source") or "typed"},
                            "old": {"unit_price": cur.get("unit_price"), "currency": cur.get("currency")}})
    return {"entries": entries, "skipped": skipped}


def write(die: str, config: str, tooling: bool, entries: list[dict], who: str, why: str) -> list[dict]:
    """Write planned entries and record them (audit ``order_to_bom``, one row per order with old -> new)."""
    if not entries:
        return []
    stamp = models._now()
    changes = costs_write.apply_cost_rows(die, config, tooling, [{**e, "source": {**e["source"], "at": stamp, "by": who}} for e in entries])
    by_order: dict[str, list] = {}
    for e, ch in zip(entries, changes):
        by_order.setdefault(e["source"]["order_id"], []).append((e, ch))
    for order_id, rows in by_order.items():
        store.append_audit(die, config, models.audit_entry(who, "update", "order_to_bom", order_id, {
            "number": rows[0][0]["source"]["number"], "list": "tooling" if tooling else "", "why": why,
            "changes": [{**ch, "source": e["source"]["origin"]} for e, ch in rows]}))
    return changes


def link(die: str, config: str, tooling: bool, part_ids: Iterable[str], who: str, why: str) -> list[dict]:
    """The prices of the placed orders into the BOM for these parts; returns the changes.  Safe to run again."""
    return write(die, config, tooling, plan(die, config, tooling, part_ids)["entries"], who, why)


def link_order(die: str, config: str, order: Optional[dict], part_ids: Optional[Iterable[str]], who: str, why: str) -> list[dict]:
    """The same for the lines of one order; nothing for a draft or a cancelled one."""
    if order is None or order.get("status") not in PLACED:
        return []
    return link(die, config, bool(order.get("list")), [ln["part_id"] for ln in order["lines"]] if part_ids is None else part_ids, who, why)


def release(die: str, config: str, order: dict, who: str, why: str) -> None:
    """The order went back to a draft or was cancelled: an earlier placed order with a price takes over; otherwise the price stays as the last known one, its
    source marked ``released`` (the BOM field is editable again as soon as no placed order holds the part)."""
    tooling, parts = bool(order.get("list")), {ln["part_id"] for ln in order["lines"]}
    link(die, config, tooling, parts, who, why)
    left: list[str] = []

    def put(d):
        left.clear()
        for r in d.get("rows") or []:
            src = costs_write.source_of_row(r) if isinstance(r, dict) and r.get("part_id") in parts else None
            if src and src.get("order_id") == order["id"] and not src.get("released"):
                r["price_source"] = {**src, "released": why}
                left.append(r["part_id"])
    if any((costs_write.source_of_row(r) or {}).get("order_id") == order["id"] for r in _rows(die, config, costs_write.cost_file(tooling))):
        store.mutate_file(die, config, costs_write.cost_file(tooling), put)
    if left:
        store.append_audit(die, config, models.audit_entry(who, "update", "order_to_bom", order["id"], {
            "number": order.get("number"), "list": "tooling" if tooling else "", "why": why, "price_stays": sorted(left)}))


def lines_changed(before: list, after: list) -> list[str]:
    """The parts whose BOM line was added or whose quantity (per motor, or per order) changed: only those are brought in line after a BOM save."""
    def key(r: dict) -> tuple:
        return (True, models.fixed_qty(r)) if models.is_per_order(r) else (False, max(0, int(r.get("qty_per_motor") or 0)))
    was = {str(r.get("part_id")): key(r) for r in before if isinstance(r, dict)}
    return [str(r["part_id"]) for r in after if isinstance(r, dict) and r.get("part_id") and was.get(str(r["part_id"])) != key(r)]


# ── the lock ─────────────────────────────────────────────────────────────────

def locks(die: str, config: str, tooling: bool) -> dict[str, dict]:
    """``{part_id: {id, number, status}}``: the newest placed order that holds the part, with or without a price.  Only parts of the list."""
    bom = bom_rows(die, config, tooling)
    out: dict[str, dict] = {}
    for o in _placed(die, config, tooling):
        for ln in o.get("lines") or []:
            if ln["part_id"] in bom:
                out.setdefault(ln["part_id"], {"id": o["id"], "number": o.get("number"), "status": o.get("status")})
    return out


class PriceLocked(ValueError):
    """A BOM price that belongs to a placed order was to be changed outside the order (409 ``price_from_order``)."""
    code = "price_from_order"

    def __init__(self, held: list[tuple[str, dict]], names: dict[str, str]):
        super().__init__("The price comes from the order: %s. Change it there." % "; ".join("%s (%s)" % (names.get(pid) or pid, lock.get("number")) for pid, lock in held))
        self.parts = [pid for pid, _ in held]


def part_names(die: str, config: str) -> dict[str, str]:
    return {str(p.get("id")): part_name({"name": p.get("name"), "part_id": p.get("id")})
            for p in (store.load_file(die, config, "parts.json") or {}).get("parts", []) if isinstance(p, dict)}


def refuse_locked(die: str, config: str, tooling: bool, part_ids: Iterable[str]) -> None:
    held = locks(die, config, tooling)
    hit = [(pid, held[pid]) for pid in part_ids if pid in held]
    if hit:
        raise PriceLocked(hit, part_names(die, config))


def keep_locked(die: str, config: str, tooling: bool, rows: list) -> list:
    """The rows of a cost-sheet save with the locked prices in place.  A locked row that says nothing about its price (no ``unit_price`` key) or repeats the
    stored one keeps the stored price and currency; a missing one is put back; one that brings another price, another currency or none is refused."""
    held = locks(die, config, tooling)
    if not held or not isinstance(rows, list):
        return rows
    cost = {str(r.get("part_id")): r for r in _rows(die, config, costs_write.cost_file(tooling))}
    out, hit, seen = [], [], set()
    for r in rows:
        pid = str(r.get("part_id") or r.get("bom_row_id") or "").strip() if isinstance(r, dict) else ""
        if pid not in held:
            out.append(r)
            continue
        seen.add(pid)
        was = cost.get(pid) or {}
        old = was.get("unit_price")
        new = models.normalize_cost_row(r)
        said = "unit_price" in r
        same = (new["unit_price"] is None and old is None) or (new["unit_price"] is not None and old is not None
                                                               and abs(new["unit_price"] - old) <= 1e-6 * max(1.0, abs(old)))
        if (said and not same) or (r.get("currency") and old is not None and new["currency"] != was.get("currency")):
            hit.append((pid, held[pid]))
            continue
        out.append({**r, "unit_price": old, "currency": was.get("currency") or r.get("currency")})
    if hit:
        raise PriceLocked(hit, part_names(die, config))
    return out + [dict(cost[pid]) for pid in held if pid not in seen and pid in cost]
