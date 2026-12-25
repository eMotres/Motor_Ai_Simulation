"""The assistant changes a DRAFT order: quantity, motors, spares, positions, supplier (owner 2026-12-25).  Rules as in ``assistant_orders``: the server finds the
draft and the parts, the card shows old -> new, the person's press writes it through ``order_routes.change_order``, the same function as the order's page.
An order that was placed is not changed here: the card opens its page."""
from __future__ import annotations

from typing import Any, Optional

from motor_ai_sim import assistant_ops as ops
from motor_ai_sim.production import access, assistant_orders as AO, assistant_store, models, order as O, order_bom
from motor_ai_sim.production.assistant_orders import BY_ID, Choose, Refused

CHANGES = ("motors", "parts", "qty", "more", "spares", "add", "remove", "supplier")


# ── which draft ──────────────────────────────────────────────────────────────

def _which(request: Any, user: dict, production: Optional[dict], given: dict) -> tuple[dict, dict]:
    """``(production, order)``: the number the person gave, else the only draft there is, else the person chooses."""
    number = given.get("number", "")
    if production is not None and not access.can_order_and_price(user, production):
        raise Refused("no_right")
    where = [production] if production is not None else AO._productions(request, user, access.can_order_and_price)
    if not where:
        raise Refused("no_production")
    every = [(p, o) for p in where for o in O.list_orders(p["die"], p["config"])]
    found = [(p, o) for p, o in every if AO._numbered(o, number)] if AO._digits(number) else [(p, o) for p, o in every if o.get("status") == "draft"]
    if not found:
        raise Refused("order_not_found", value=number[:40]) if AO._digits(number) else Refused("no_draft")
    if len(found) > 1:
        raise Choose("draft", [{**AO._at(p), "label": _draft_label(o), "count": len(o["lines"]), "input": {**given, "number": o["number"]}} for p, o in reversed(found)])
    return found[0]


def _draft_label(o: dict) -> dict:
    name = " · ".join(x for x in (str(o.get("number") or ""), str((o.get("supplier") or {}).get("name") or "")) if x)
    return {"en": name, "zh": name}


# ── which positions ──────────────────────────────────────────────────────────

def _in_draft(bom: AO._Bom, order: dict, asked: str) -> list[str]:
    """The positions of the draft this word means.  The names are those of the order: a part may be gone from the BOM since."""
    names = {ln["part_id"]: (*(ln.get("name") or {}).values(), *(bom.name(ln["part_id"]).values() if ln["part_id"] in bom.parts else ()), ln["part_id"]) for ln in order["lines"]}
    return AO._meant(asked, names)


def _one_of(bom: AO._Bom, order: dict, given: dict, key: str, words: list[str], i: int, hits: list[str]) -> Exception:
    """Several parts fit one word: the same change again, with the part named exactly."""
    names = {ln["part_id"]: ln["name"] for ln in order["lines"]}

    def with_(ids: list[str]) -> dict:
        return {**given, key: ";".join([*words[:i], *(BY_ID + p for p in ids), *words[i + 1:]])}
    options = [{"label": names.get(p) or bom.name(p), "input": with_([p])} for p in hits]
    if len(with_(hits)[key]) <= ops.MAX_VALUE and not {"qty", "more"} & set(given):
        options.append({"all": len(hits), "input": with_(hits)})
    return Choose("part", options, word=AO._said(words[i]))


def _not_found(bom: AO._Bom, order: dict, given: dict, key: str, word: str) -> Optional[Exception]:
    """The one word of the change fits nothing: the person picks a position of the draft, or a part that is still to order.  None: there is nothing to pick from."""
    list_name, mine = order.get("list") or "", {ln["part_id"]: ln["name"] for ln in order["lines"]}
    names = {p: bom.name(p) for p in bom.rows[list_name] if p not in mine and bom.never_ordered(list_name, p)} if key == "add" else mine
    options = [{"label": n, "input": {**given, key: BY_ID + p}} for p, n in names.items()]
    return Choose("not_found_new" if key == "add" else "not_found_draft", options, word=word) if options else None


def _positions(bom: AO._Bom, order: dict, given: dict) -> tuple[list[str], list[str], list[str], list[dict]]:
    """``(to change, to add, to remove, what was named and does not fit)``."""
    list_name, left = order.get("list") or "", []
    mine = [ln["part_id"] for ln in order["lines"]]
    picked: dict[str, list[str]] = {"parts": [], "add": [], "remove": []}
    for key in ("remove", "parts", "add"):
        words = AO._split(given.get(key))
        for i, asked in enumerate(words):
            here = _in_draft(bom, order, asked)
            if key == "add" and any(p not in mine for p in bom.named(list_name, asked)):      # the BOM has more of them: those are meant
                here = []
            cid = None if here or asked.startswith(BY_ID) else AO._category(asked)
            if len(here) > 1 and key != "add":
                raise _one_of(bom, order, given, key, words, i, here)
            if here and (key != "add" or len(here) == 1):
                pid = here[0]
                if key == "add" and not {"qty", "more", "spares"} & set(given):
                    left.append({"part_id": pid, "name": _name(bom, order, pid), "reason": "in_this_draft"})
                else:
                    picked["parts" if key == "add" else key].append(pid)
                continue
            if cid and key != "add":
                of_cat = [ln["part_id"] for ln in order["lines"] if ln.get("category") == cid]
                if of_cat:
                    picked[key] += of_cat
                else:
                    left.append({"word": AO._said(asked), "reason": "not_in_draft"})
                continue
            if key == "remove":
                left.append({"word": AO._said(asked), "reason": "not_in_draft"})
                continue
            new = [p for p in bom.of_category(list_name, {cid}) if p not in mine] if cid else [p for p in bom.named(list_name, asked) if p not in mine]
            if len(new) > 1 and not cid:
                raise _one_of(bom, order, given, key, words, i, new)
            if new:
                picked["add"] += new
            else:
                left.append({"word": AO._said(asked), "reason": "not_in_bom"})
    said = [(key, w) for key in picked for w in AO._split(given.get(key))]
    if len(said) == 1 and not any(picked.values()) and "word" in (left[0] if left else {}) and not said[0][1].startswith(BY_ID):
        ask = _not_found(bom, order, given, said[0][0], left[0]["word"])
        if ask:
            raise ask
    return (*(list(dict.fromkeys(picked[k])) for k in ("parts", "add", "remove")), left)


def _name(bom: AO._Bom, order: dict, pid: str) -> dict:
    return next((ln["name"] for ln in order["lines"] if ln["part_id"] == pid), None) or bom.name(pid)


# ── the change ───────────────────────────────────────────────────────────────

def edit(request: Any, user: dict, production: Optional[dict], given: dict, sid: str) -> dict:
    production, order = _which(request, user, production, given)
    if given.get("qty", "").strip()[:1] in ("+", "-") and "more" not in given:     # "+5" is five more
        given = {**{k: v for k, v in given.items() if k != "qty"}, "more": given["qty"]}
    motors, qty, more, spares = (AO._number(given, k, low) for k, low in (("motors", 1), ("qty", 1), ("more", -O.MAX_QTY), ("spares", 0)))
    die, config, list_name = production["die"], production["config"], order.get("list") or ""
    if order["status"] != "draft" or not set(CHANGES) & set(given):       # placed: its page has the quantity change with a reason; nothing named: the person edits there
        return AO._opened(production, order, "edit")
    if motors and list_name:
        raise Refused("tooling_motors")
    bom = AO._Bom(die, config)
    change, add, remove, left = _positions(bom, order, given)
    change = [p for p in change if p not in remove]
    gone = [ln["name"] for ln in order["lines"] if ln["part_id"] not in bom.rows[list_name] and ln["part_id"] not in remove]
    if gone:
        raise Refused("gone_from_bom", names=gone)
    if qty and more:
        raise Refused("one_quantity", value=str(qty))
    if qty and not given.get("parts") and change:                         # "add 5 shafts" to a draft that has shafts: five more
        qty, more = None, qty
    if (qty or more) and len(change) + len(add) != 1:
        if not change and not add and left:
            raise Refused("nothing_changes", left_out=left)
        raise Refused("one_quantity", value=str(qty or more))

    old = {ln["part_id"]: ln for ln in order["lines"]}
    n = motors or int(order["motors"])
    named = bool(change or add or given.get("parts") or given.get("add"))
    items = []
    for pid, ln in old.items():
        if pid in remove:
            continue
        item = {"part_id": pid, "spares": ln.get("spares", 0), **({"qty": ln["qty"]} if ln.get("qty_edited") else {})}
        if spares is not None and (pid in change or not named):
            if "qty" in item:                                             # a total typed by hand keeps its own base
                item["qty"] = max(1, item["qty"] - item["spares"] + spares)
            item["spares"] = spares
        if pid in change and qty:
            item["qty"] = qty
        elif pid in change and more:
            row, per = bom.rows[list_name][pid], bom.per(list_name, pid)
            base = ln["qty"] if n == order["motors"] or ln.get("qty_edited") else (per if models.is_per_order(row) else per * n) + item["spares"]
            if base + more < 1:
                raise Refused("bad_number", field="qty", value=str(base + more))
            item["qty"] = base + more
        items.append(item)
    held = order_bom.active_orders(bom.orders, bom.received, list_name, order["id"])
    for pid in add:
        line = {"part_id": pid, "name": bom.name(pid)}
        if bom.assembly(pid):
            left.append({**line, "reason": "assembly"})
        elif bom.board(pid):
            left.append({**line, "reason": bom.board(pid)})
        elif pid in held:
            left.append({**line, "reason": "in_order", "number": held[pid].get("number"), "order_id": held[pid].get("id"), "status": held[pid].get("status")})
        elif not bom.per(list_name, pid) and not (qty or (more or 0) > 0):
            left.append({**line, "reason": "no_quantity"})
        elif more and more < 0:
            left.append({**line, "reason": "not_in_draft"})
        else:
            items.append({"part_id": pid, "spares": spares or 0, **({"qty": qty or more} if qty or more else {})})
    if not items:
        raise Refused("last_position", value=str(order["number"]))
    if len(items) > O.MAX_LINES:
        raise Refused("too_many", value=str(O.MAX_LINES))
    from motor_ai_sim.production import routes as R
    try:
        lines = O.build_lines(die, config, list_name, R._bom_file(list_name), items, n, was=order["lines"])
    except O.OrderError as exc:
        raise Refused("not_possible", message=str(exc))

    was = {"id": (order.get("supplier") or {}).get("id"), "name": (order.get("supplier") or {}).get("name") or ""}
    supplier, why = AO._supplier(user, production, given, []) if given.get("supplier") else (was, "")
    if why:                                                               # not one the person can choose: the supplier stays, and the card says so
        supplier = was
    now = {ln["part_id"]: ln for ln in lines}
    in_stock, bought = AO._in_stock(request), AO._bought(die, config)
    rows, same = [], 0
    for ln in lines:
        before = old.get(ln["part_id"])
        kept = before is not None and (before["qty"], before.get("spares", 0)) == (ln["qty"], ln["spares"])
        if kept and not (n != order["motors"] and ln["qty_edited"]):      # a total typed by hand does not follow the number of motors: the card names it
            same += 1
            continue
        rows.append({**AO._shown(ln, bom, in_stock, bought), "change": "same" if kept else "changed" if before else "added", **({"was": before["qty"]} if before else {})})
    rows += [{**AO._shown({"category": "other", "files": {}, **ln}, bom, in_stock, bought), "change": "removed", "was": ln["qty"]} for pid, ln in old.items() if pid not in now]
    if not any(r["change"] != "same" for r in rows) and n == order["motors"] and supplier["id"] == was["id"]:
        raise Refused("supplier_unknown", value=given["supplier"][:80]) if why else Refused("nothing_changes", left_out=left)
    card = assistant_store.add(die, config, op="order_draft.edit", by=str(user.get("email") or ""), sid=sid, digest=O.lines_digest(lines),
                               body={"order_id": order["id"], "patch": {"version": O.version_of(order), "items": items, "motors": n,
                                                                        **({"supplier_id": supplier["id"]} if supplier["id"] != was["id"] else {})}})
    return {"kind": "edit", "id": card["id"], **AO._at(production), "title": AO._title(production), "list": list_name, "order": {"id": order["id"], "number": order["number"]},
            "motors": n, "motors_was": order["motors"], "supplier": {**supplier, "why": why, **({"asked": given["supplier"][:80]} if why else {})}, "supplier_was": was["name"],
            "lines": rows, "same": same, "left_out": left, "stock_read": in_stock is not None, "expires_at": card["expires_at"]}


def written(die: str, config: str, card: dict) -> Optional[dict]:
    """The order this card changed already; None when it did not."""
    order = O.get_order(die, config, card["body"]["order_id"])
    return order if order and card["id"] in (order.get("edit_cards") or []) else None
