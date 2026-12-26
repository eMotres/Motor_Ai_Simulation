"""What the assistant answers about a BOM (owner 2026-12-25): what is not ordered, what is ordered and not here yet, what the assembly still waits for, what has no
drawing, no supplier or no price.  Reading only.  The rows stand on the card of the person who asked; the model gets none of them.  Who may: whoever reads the orders of
the production; no amount stands here, and which parts have no price only for who sees the purchase prices."""
from __future__ import annotations

import datetime
from typing import Any, Optional

from motor_ai_sim import assistant_day
from motor_ai_sim.production import access, assistant_orders as AO, categories, costs_write, models, order as O, order_bom, store
from motor_ai_sim.production.assistant_orders import LISTS, Choose, Refused

GAPS = ("drawing", "supplier")                                       # what "gaps" without a word means
PRICE = "price"
BOUGHT = ("purchased", "consumable")


def _start(request: Any, user: dict, production: Optional[dict], given: dict) -> tuple[dict, AO._Bom, set]:
    if production is None:
        AO._choose_production(request, user, access.can_read_orders, given)
    if not access.can_read_orders(user, production):
        raise Refused("no_right")
    bom = AO._Bom(production["die"], production["config"])
    if not any(bom.rows.values()):
        raise Refused("empty_bom")
    asked = AO._split(given.get("category"))
    unknown = [a for a in asked if AO._category(a) is None]
    if unknown:
        here = {bom.about[p]["effective"] for name in LISTS for p in bom.rows[name]}
        raise Choose("category", [{"label": AO._label(c["id"]), "input": {**given, "category": c["id"]}} for c in categories.CATEGORIES if c["id"] in here], word=AO._said(unknown[0]))
    return production, bom, {AO._category(a) for a in asked}


def _parts(bom: AO._Bom, name: str, cats: set) -> list[str]:
    return [p for p in bom.rows[name] if not bom.assembly(p) and (not cats or bom.about[p]["effective"] in cats)]


def _answer(production: dict, about: str, cats: set, groups: dict[tuple, list[dict]], total: int, heads: Optional[dict[tuple, dict]] = None, **more: Any) -> dict:
    return {"kind": "parts", "about": about, **AO._at(production), "title": AO._title(production), "categories": [AO._label(c) for c in sorted(cats)], "total": total,
            "groups": [{"reason": key[0], "list": key[1], **({"number": key[2]} if key[2] else {}), **(heads or {}).get(key, {}), "rows": rows} for key, rows in groups.items() if rows],
            **more}


def _offer(user: dict, production: dict, cats: set, **more: str) -> Optional[dict]:
    """The press that prepares a draft of everything in no order, for who may order."""
    if not access.can_order_and_price(user, production):
        return None
    return {"name": "order_draft.create", "input": {"all": "yes", **({"category": ";".join(sorted(cats))} if cats else {}), **more}}


def _offer_of(user: dict, production: dict, bom: AO._Bom, cats: set, pids: list[str], **more: str) -> Optional[dict]:
    """The same press for exactly these parts: "all" would also take what came from a shop.  None when their names do not fit into one request."""
    whole = [p for p in _parts(bom, "", cats) if bom.never_ordered("", p)]
    offer = _offer(user, production, cats, **more) if pids else None
    if offer is None or set(whole) == set(pids):
        return offer
    named = ";".join(AO.BY_ID + p for p in pids)
    return {"name": offer["name"], "input": {"parts": named, **more}} if len(named) <= AO.ops.MAX_VALUE else None


def not_ordered(request: Any, user: dict, production: Optional[dict], given: dict, sid: str) -> dict:
    """A draft is not an order yet, so its parts are named too; a part somebody marked in the schedule stands apart, with its date."""
    production, bom, cats = _start(request, user, production, given)
    bought, groups, total = AO._bought(production["die"], production["config"]), {}, 0
    for name in LISTS:
        for reason in ("free", "no_quantity", "marked"):
            groups[(reason, name, "")] = []
        for pid in _parts(bom, name, cats):
            total += 1
            held, got = bom.held[name].get(pid), bought.get(pid, {})
            row = {"part_id": pid, "name": bom.name(pid), **{k: v for k, v in got.items() if k != "marked_on"}}
            if held is not None:
                if held.get("status") == "draft":
                    groups.setdefault(("in_draft", name, str(held.get("number") or "")), []).append(row)
            elif bom.received.get(pid) or pid in bom.placed[name]:
                continue
            elif got.get("marked_on"):
                groups[("marked", name, "")].append({**row, "marked_on": got["marked_on"]})
            else:
                groups[("free" if bom.per(name, pid) else "no_quantity", name, "")].append(row)
    free = sum(len(groups[("free", name, "")]) for name in LISTS)
    return _answer(production, "not_ordered", cats, groups, total, offer=_offer(user, production, cats) if free else None)


def _count(n: float) -> float:
    """12 for 12.0; a quantity by weight or length keeps its fraction."""
    return int(n) if float(n).is_integer() else round(float(n), 3)


def _expected(row: dict) -> str:
    """The day the goods should come: confirmed by the supplier, asked of him, or the order date plus the lead time.  "" when nobody said one: the order date alone is none."""
    said = row.get("confirmed_on") or row.get("requested_on")
    if said or not (row.get("ordered_on") and int(row.get("lead_time_days") or 0) > 0):
        return str(said or "")
    try:
        return (datetime.date.fromisoformat(str(row["ordered_on"])) + datetime.timedelta(days=int(row["lead_time_days"]))).isoformat()
    except ValueError:
        return ""


def _when(row: dict) -> dict:
    day = _expected(row)
    return {**({"expected": day} if day else {}), **({"late": True} if day and day < assistant_day.today().isoformat() else {})}


def _soonest(rows: list[dict]) -> list[dict]:
    return sorted(rows, key=lambda r: r.get("expected") or "9999")


def _on_the_way(order: dict, bom: AO._Bom) -> dict[str, tuple[float, float]]:
    """``{part_id: (ordered, came)}`` of the positions of a placed order that did not come in full.  Tooling and set-up are paid, they do not come."""
    if order.get("status") not in order_bom.PLACED:
        return {}
    got = order_bom.received_of(order, bom.orders, bom.received)
    return {ln["part_id"]: (float(ln.get("qty") or 0), got.get(ln["part_id"], 0.0)) for ln in order.get("lines") or []
            if not categories.is_service(ln.get("category")) and got.get(ln["part_id"], 0.0) + 1e-9 < float(ln.get("qty") or 0)}


def awaited(request: Any, user: dict, production: Optional[dict], given: dict, sid: str) -> dict:
    """Ordered and not received in full: per order of the BOM, per purchase in a shop, and what the schedule only marks as ordered.  The first to come stands first."""
    from motor_ai_sim.production import shop_orders
    production, bom, cats = _start(request, user, production, given)
    die, config = production["die"], production["config"]
    plan = {str(r.get("part_id")): r for r in (store.load_file(die, config, "procurement.json") or {}).get("rows", []) if isinstance(r, dict)}

    def wanted(pid: str, category: Any = "") -> bool:                 # a part that left the BOM keeps the category its order gave it
        return not cats or (bom.about[pid]["effective"] if pid in bom.parts else category) in cats

    groups: dict[tuple, list[dict]] = {}
    heads: dict[tuple, dict] = {}
    total = 0
    for o in bom.orders:
        lines = {ln["part_id"]: ln for ln in o.get("lines") or []} if o.get("status") in order_bom.PLACED else {}
        total += sum(1 for pid, ln in lines.items() if wanted(pid, ln.get("category")))
        key = ("awaited", o.get("list") or "", str(o.get("number") or o.get("id")))
        heads[key] = {"order_id": o["id"], "supplier": str((o.get("supplier") or {}).get("name") or "")}
        groups[key] = _soonest([{"part_id": pid, "name": bom.name(pid) if pid in bom.parts else lines[pid].get("name"), "qty": _count(qty), "came": _count(came), **_when(plan.get(pid, {}))}
                                for pid, (qty, came) in _on_the_way(o, bom).items() if wanted(pid, lines[pid].get("category"))])
    for pid, bought in shop_orders.covering(die, config).items():
        if pid not in bom.parts or not wanted(pid):
            continue
        for b in bought:
            total += 1
            if b.get("status") != "received":
                key = ("awaited_partly" if b.get("status") == "partly_received" else "awaited_shop", "", str(b.get("number") or ""))
                heads[key] = {"supplier": str(b.get("shop") or "")}
                groups.setdefault(key, []).append({"part_id": pid, "name": bom.name(pid), "qty": _count(b["qty"]), **({"ordered_on": b["ordered_on"]} if b.get("ordered_on") else {})})
    for pid, b in AO._bought(die, config).items():                    # an order date typed in the schedule, no order and no purchase behind it
        if not b.get("marked_on") or b.get("shop_qty") or pid not in bom.parts or not wanted(pid):
            continue
        total += 1
        qty, came = float(plan[pid].get("qty_ordered") or 0), bom.received.get(pid, 0.0)
        if came + 1e-9 < qty or not came:
            groups.setdefault(("awaited_marked", "", ""), []).append({"part_id": pid, "name": bom.name(pid), "marked_on": b["marked_on"],
                                                                      **({"qty": _count(qty), "came": _count(came)} if qty else {}), **_when(plan[pid])})
    order = sorted(groups, key=lambda k: min((r.get("expected") or "9999" for r in groups[k]), default="9999"))
    return _answer(production, "awaited", cats, {k: groups[k] for k in order}, total, heads, offer=None)


def missing(request: Any, user: dict, production: Optional[dict], given: dict, sid: str) -> dict:
    """What the assembly of N motors still waits for: the need of the motor BOM against what came (the count of the BOM's Procurement) and what is on its way.  The stock
    is shown to who may read it, never subtracted."""
    from motor_ai_sim.production import routes, shop_orders
    production, bom, cats = _start(request, user, production, given)
    if not bom.rows[""]:
        raise Refused("empty_bom")
    die, config = production["die"], production["config"]
    asked = AO._number(given, "motors", 1)
    motors = asked or O.default_motors(int(production.get("order_quantity") or 0), False)
    plan = {str(r["part_id"]): r for r in routes._get_procurement_data(die, config, production)[0]}
    shop = {pid: sum(b["qty"] for b in bought if b.get("status") != "received") for pid, bought in shop_orders.covering(die, config).items()}
    marked = {pid for pid, b in AO._bought(die, config).items() if b.get("marked_on")}
    on_the_way: dict[str, float] = {}
    for o in bom.orders:
        if not o.get("list"):
            for pid, (qty, came) in _on_the_way(o, bom).items():
                on_the_way[pid] = on_the_way.get(pid, 0.0) + qty - came
    in_stock = AO._in_stock(request) or {}
    groups: dict[tuple, list[dict]] = {(reason, "", ""): [] for reason in ("free", "short", "no_quantity", "coming")}
    total = here = 0
    for pid in _parts(bom, "", cats):
        if categories.is_service(bom.about[pid]["effective"]):
            continue
        total += 1
        row, name = plan.get(pid, {}), {"part_id": pid, "name": bom.name(pid)}
        per = bom.per("", pid)
        if not per:
            groups[("no_quantity", "", "")].append(name)
            continue
        need = float(per if models.is_per_order(bom.rows[""][pid]) else per * motors)
        came, coming = float(row.get("received_qty") or 0), on_the_way.get(pid, 0.0) + shop.get(pid, 0)
        if came >= need:
            here += 1
            continue
        if pid in marked:                                             # the date and the purchase in the shop may be the same goods
            coming = max(coming, float(row.get("qty_ordered") or need) - came)
        line = {**name, "need": _count(need), "came": _count(came), **({"coming": _count(coming), **_when(row)} if coming > 0 else {}), **({"stock": in_stock[pid]} if in_stock.get(pid) else {})}
        held = bom.held[""].get(pid)
        if came + coming >= need:
            groups[("coming", "", "")].append(line)
        elif held is not None and held.get("status") == "draft":
            groups.setdefault(("in_draft", "", str(held.get("number") or "")), []).append(line)
        else:
            groups[("short" if came or coming else "free", "", "")].append(line)
    groups[("coming", "", "")] = _soonest(groups.pop(("coming", "", "")))                                # what nobody ordered stands first
    phases = (store.load_file(die, config, "schedule.json") or {}).get("phases") or []
    start = next((str(p.get("planned_start") or "") for p in phases if isinstance(p, dict) and "assembly" in (p.get("key"), p.get("id"))), "")
    offer = _offer_of(user, production, bom, cats, [r["part_id"] for r in groups[("free", "", "")]], **({"motors": str(asked)} if asked else {}))
    return _answer(production, "missing", cats, groups, total, motors=motors, motors_from="person" if asked else "production", here=here, starts_on=start, offer=offer)


def gaps(request: Any, user: dict, production: Optional[dict], given: dict, sid: str) -> dict:
    """Parts without a current drawing file, without a supplier, or (only when asked for) without a price in the BOM.  Bought parts and consumables without a drawing are a
    group of their own: most need none.  A part that is ordered already and has no price is one too."""
    production, bom, cats = _start(request, user, production, given)
    die, config = production["die"], production["config"]
    asked = [w for w in (*GAPS, PRICE) if w in given.get("what", "").lower()] or list(GAPS)
    if PRICE in asked and not access.can_see_order_prices(user, production):
        raise Refused("no_right")
    docs = [d for d in (store.load_file(die, config, "documents.json") or {}).get("documents", []) if isinstance(d, dict)]
    named = {str(r.get("part_id")) for r in (store.load_file(die, config, "procurement.json") or {}).get("rows", []) if isinstance(r, dict) and str(r.get("supplier") or "").strip()}
    named |= {ln["part_id"] for o in bom.orders if o.get("status") != "cancelled" and (o.get("supplier") or {}).get("id") for ln in o.get("lines") or []}
    got = {pid for pid, b in AO._bought(die, config).items() if b.get("shop_qty")} | {pid for pid, n in bom.received.items() if n}    # it came from somewhere
    groups: dict[tuple, list[dict]] = {}
    total = 0
    for name in LISTS:
        for reason in ("no_drawing", "no_drawing_bought", "no_supplier", "no_price", "no_price_ordered"):
            groups[(reason, name, "")] = []
        rows = (store.load_file(die, config, costs_write.cost_file(bool(name))) or {}).get("rows", []) if PRICE in asked else []
        priced = {str(r.get("part_id")) for r in rows if isinstance(r, dict) and r.get("unit_price") is not None}                  # what the cost summary counts as priced
        for pid in _parts(bom, name, cats):
            total += 1
            row = {"part_id": pid, "name": bom.name(pid)}
            category = bom.about[pid]["effective"]
            if "drawing" in asked and not categories.is_service(category) and not any(O.part_files(die, config, bom.parts[pid], docs, category).values()):
                groups[("no_drawing_bought" if bom.parts[pid].get("kind") in BOUGHT else "no_drawing", name, "")].append(row)
            if "supplier" in asked and pid not in named and pid not in got:
                groups[("no_supplier", name, "")].append(row)
            if PRICE in asked and pid not in priced:
                groups[("no_price_ordered" if pid in bom.placed[name] or pid in got else "no_price", name, "")].append(row)
    return _answer(production, asked[0] if len(asked) == 1 else "gaps" if asked == list(GAPS) else "several", cats, groups, total, offer=None)
