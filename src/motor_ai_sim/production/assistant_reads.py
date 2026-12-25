"""What the assistant answers about a BOM (owner 2026-12-25): what is not ordered, what has no drawing or no supplier.  Reading only.  The rows stand on the card of
the person who asked; the model gets none of them.  Who may: whoever reads the orders of the production; no price stands here."""
from __future__ import annotations

from typing import Any, Optional

from motor_ai_sim.production import access, assistant_orders as AO, categories, order as O, store
from motor_ai_sim.production.assistant_orders import LISTS, Choose, Refused

GAPS = ("drawing", "supplier")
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


def _answer(production: dict, about: str, cats: set, groups: dict[tuple, list[dict]], total: int, **more: Any) -> dict:
    return {"kind": "parts", "about": about, **AO._at(production), "title": AO._title(production), "categories": [AO._label(c) for c in sorted(cats)], "total": total,
            "groups": [{"reason": reason, "list": name, **({"number": number} if number else {}), "rows": rows} for (reason, name, number), rows in groups.items() if rows], **more}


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
    offer = {"name": "order_draft.create", "input": {"all": "yes", **({"category": ";".join(sorted(cats))} if cats else {})}} if free and access.can_order_and_price(user, production) else None
    return _answer(production, "not_ordered", cats, groups, total, offer=offer)


def gaps(request: Any, user: dict, production: Optional[dict], given: dict, sid: str) -> dict:
    """Parts without a current drawing file, or without a supplier.  Bought parts and consumables without a drawing are a group of their own: most need none."""
    production, bom, cats = _start(request, user, production, given)
    die, config = production["die"], production["config"]
    asked = [w for w in GAPS if w in given.get("what", "").lower()] or list(GAPS)
    docs = [d for d in (store.load_file(die, config, "documents.json") or {}).get("documents", []) if isinstance(d, dict)]
    named = {str(r.get("part_id")) for r in (store.load_file(die, config, "procurement.json") or {}).get("rows", []) if isinstance(r, dict) and str(r.get("supplier") or "").strip()}
    named |= {ln["part_id"] for o in bom.orders if o.get("status") != "cancelled" and (o.get("supplier") or {}).get("id") for ln in o.get("lines") or []}
    got = {pid for pid, b in AO._bought(die, config).items() if b.get("shop_qty")} | {pid for pid, n in bom.received.items() if n}    # it came from somewhere
    groups: dict[tuple, list[dict]] = {}
    total = 0
    for name in LISTS:
        for reason in ("no_drawing", "no_drawing_bought", "no_supplier"):
            groups[(reason, name, "")] = []
        for pid in _parts(bom, name, cats):
            total += 1
            row = {"part_id": pid, "name": bom.name(pid)}
            category = bom.about[pid]["effective"]
            if "drawing" in asked and not categories.is_service(category) and not any(O.part_files(die, config, bom.parts[pid], docs, category).values()):
                groups[("no_drawing_bought" if bom.parts[pid].get("kind") in BOUGHT else "no_drawing", name, "")].append(row)
            if "supplier" in asked and pid not in named and pid not in got:
                groups[("no_supplier", name, "")].append(row)
    return _answer(production, asked[0] if len(asked) == 1 else "gaps", cats, groups, total, offer=None)
