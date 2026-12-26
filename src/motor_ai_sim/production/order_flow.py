"""The life of an order after "Make order" (owner 2026-11-30): the Orders tab.

Statuses: ``draft`` -> ``ordered`` (``order.mark_placed``: the supplier, the date, the TOTAL quantity and the order number go into the procurement
rows) -> ``paid`` (a STATUS MARK: date, who, a reference text, a proof attached to the order; the application pays nothing and holds no bank data)
and ``cancelled`` (a draft freely, a later one only with a reason; nothing is deleted).  Receipts are written into the procurement row's own
``receipts`` (one truth: the order only reads them back).  A draft is editable and may be deleted (its PO draft is marked cancelled, the number is
never reused); from ``ordered`` on only the notes, the attachments, the receipts and the quantity of a part change.  Prices of the lines live in their own
file and are returned only to who passes ``can_edit_costs``; they are never in the supplier's Excel or ZIP; from ``ordered`` on they ARE the BOM prices
(``order_bom``).  Rights are checked in ``order_routes.py``."""
from __future__ import annotations

import datetime
from typing import Any, Optional

from motor_ai_sim.production import models, order as O, order_bom, store

PRICES_FILE = "order_prices.json"
MAX_REFERENCE = 200
MAX_SHOP_NUMBER = 80


def _today() -> str:
    return datetime.datetime.now(datetime.timezone.utc).date().isoformat()


def _find(die: str, config: str, order_id: str) -> dict:
    found = O.get_order(die, config, order_id)
    if found is None:
        raise O.OrderError("not_found", "Order not found.", status=404)
    return found


def _mutate(die: str, config: str, order_id: str, fn) -> dict:
    def put(d):
        for o in d.get("orders", []):
            if o.get("id") == order_id:
                fn(o)
    store.mutate_file(die, config, O.ORDERS_FILE, put)
    return _find(die, config, order_id)


def _po_lines(order: dict) -> list[dict]:
    return [{"description": "%s [%s]" % (ln["name"]["en"] or ln["name"]["zh"] or ln["part_id"], ln["part_id"]), "qty": ln["qty"], "unit_price": 0.0, "amount": 0.0}
            for ln in order["lines"]]


# ── edit ─────────────────────────────────────────────────────────────────────

@O.one_at_a_time
def update_order(die: str, config: str, order_id: str, who: str, patch: Any, list_name: str, bom_file: str, order_qty: int, allowed: Optional[list],
                 card: Optional[dict] = None) -> dict:
    """A draft: positions (add / remove / quantity / spares), the number of motors, the manufacturer, the notes.  Later: only the notes, and the quantity of a
    part (``quantities``, :func:`change_quantities`).  A part a draft gains must not be held by another order.  Changing
    the motors recomputes the totals but keeps hand-set spares and a hand-edited total (shown marked, with the computed value beside it).
    ``version`` (``order.version_of``, optional): the state the edit was made on; an edit names every position, so on another state it would silently undo
    what somebody else saved, and it is refused (409 ``changed_meanwhile``).  ``card`` = the confirmed card of the assistant ``{"id", "digest"}``: its id stays in the
    order (``edit_cards``), so one card edits once (``AlreadyMade``), and only the positions the card showed are written."""
    from motor_ai_sim.directory import service
    if not isinstance(patch, dict):
        raise O.OrderError("bad_form", "A JSON object is expected.")
    order = _find(die, config, order_id)
    if card and card["id"] in (order.get("edit_cards") or []):
        raise O.AlreadyMade(order)
    if order["status"] == "cancelled":
        raise O.OrderError("cancelled", "A cancelled order cannot be changed.", status=409)
    if patch.get("version") is not None and str(patch["version"]) != O.version_of(order):
        raise O.OrderError("changed_meanwhile", "This order was changed since you opened it. Nothing was saved; check the order as it is now and enter your change again.", status=409)
    structural = {"items", "motors", "supplier_id", "boards"} & set(patch)
    if structural and order["status"] != "draft":
        raise O.OrderError("read_only", "An order that was already placed can only get notes, attachments and receipts.", status=409)
    if "quantities" in patch:
        if structural or order["status"] == "draft":
            raise O.OrderError("bad_form", "quantities is for an order that was placed; a draft takes items.")
        change_quantities(die, config, order, who, patch["quantities"])
    notes = str(patch["notes"])[:2000] if "notes" in patch else None
    supplier_note = str(patch["supplier_note"])[:2000] if "supplier_note" in patch else None
    new_lines, new_motors, new_supplier = None, None, None
    if structural:
        new_motors = order["motors"] if "motors" not in patch else O._whole(patch["motors"], 1, "The number of motors")
        if "items" in patch:
            items = patch["items"]
        else:                                                           # only the motors / the manufacturer changed: keep spares and edited totals
            items = [{"part_id": ln["part_id"], "spares": ln.get("spares", 0), **({"qty": ln["qty"]} if ln.get("qty_edited") else {})} for ln in order["lines"]]
        new_lines = O.build_lines(die, config, list_name, bom_file, items, new_motors, boards=patch.get("boards"), was=order["lines"])
        if card and O.lines_digest(new_lines) != card["digest"]:
            raise O.OrderError("card_changed", "The BOM or the drawings changed since the assistant showed this change. Nothing was saved; ask for it again.", status=409)
        have = {ln["part_id"] for ln in order["lines"]}
        gained = [ln for ln in new_lines if ln["part_id"] not in have]
        if gained:
            order_bom.refuse_second(O.list_orders(die, config), order_bom.received_total(die, config, {ln["part_id"] for ln in gained}),
                                    order.get("list") or "", gained, order_id)
        if "supplier_id" in patch:
            new_supplier = O.chosen_supplier(patch["supplier_id"], allowed)

    def apply(o):
        if notes is not None:
            o["notes"] = notes
        if supplier_note is not None:
            o["supplier_note"] = supplier_note
        if new_lines is not None:
            o["lines"], o["motors"] = new_lines, new_motors
        if new_supplier is not None:
            o["supplier"] = {"id": new_supplier["id"], "name": new_supplier["name"]}
        if card:
            o["edit_cards"] = [*(o.get("edit_cards") or []), card["id"]][-20:]
    updated = _mutate(die, config, order_id, apply)
    if structural:
        po = updated.get("po") or {}
        if new_supplier is not None and po.get("company_id") != new_supplier["id"]:
            if po.get("company_id") and po.get("doc_id"):
                service.update_document(po["company_id"], po["doc_id"], {"status": "cancelled"}, actor=who)    # the old PO draft stays, cancelled
            fresh = O._po_draft(die, config, who, updated) if new_supplier["id"] else None                  # "not chosen yet": no PO draft until one is set
            def put_po(o):
                o["po"] = fresh
            updated = _mutate(die, config, order_id, put_po)
        elif po.get("company_id") and po.get("doc_id"):
            service.update_document(po["company_id"], po["doc_id"], {"lines": _po_lines(updated)}, actor=who)
        keep = {ln["part_id"] for ln in updated["lines"]}
        _prune_prices(die, config, order_id, keep)
    return updated


def change_quantities(die: str, config: str, order: dict, who: str, wanted: Any) -> dict:
    """The quantity of parts in a PLACED order (owner 2026-12-22: before the first order of a part is received in full, more of it is ordered by changing the
    quantity there).  ``{part_id: whole number}``: never below what this order received.  The procurement row, the PO draft and - for a per-order line, whose BOM
    price is the line total - the BOM price follow; the order's history keeps old -> new and who."""
    if not isinstance(wanted, dict) or not wanted:
        raise O.OrderError("bad_form", "quantities: {part_id: quantity} expected.")
    lines = {ln["part_id"]: ln for ln in order["lines"]}
    if set(wanted) - set(lines):
        raise O.OrderError("unknown_part", "That part is not in this order.")
    got = received_here(die, config, order)
    moved: dict[str, tuple[int, int]] = {}
    for pid, v in wanted.items():
        qty = O._whole(v, 1, "The quantity of a part")
        if qty + 1e-9 < got.get(pid, 0.0):
            raise O.OrderError("below_received", "%s: %g are received already; the quantity cannot be less." % (order_bom.part_name(lines[pid]), got[pid]), status=409)
        if qty != lines[pid]["qty"]:
            moved[pid] = (int(lines[pid]["qty"]), qty)
    if not moved:
        return order
    stamp = models._now()
    rows_now: dict[str, tuple[dict, dict]] = {}

    def put(d):
        for i, r in enumerate(d.get("rows") or []):
            if not isinstance(r, dict) or r.get("part_id") not in moved:
                continue
            total = float(lines[r["part_id"]].get("received_before") or 0) + moved[r["part_id"]][1]
            row = models.normalize_procurement_line({**r, "qty_ordered": int(total) if total == int(total) else total})
            row["updated_by"], row["updated_at"] = who, stamp
            rows_now[r["part_id"]] = (dict(r), dict(row))
            d["rows"][i] = row
    store.mutate_file(die, config, "procurement.json", put)

    def apply(o):
        for ln in o.get("lines") or []:
            if ln["part_id"] in moved:
                ln["qty"] = moved[ln["part_id"]][1]
                ln["qty_edited"] = ln["qty"] != ln.get("qty_computed")
        for w in o.get("placed_changes") or []:                       # the undo record follows, so that a revert to draft still finds the rows as this order left them
            was, row = rows_now.get(w.get("part_id")) or (None, None)
            if row is not None and w.get("new_row") == was:
                w["new_row"], w["new"] = row, {k: row.get(k) for k in O.PLACED_FIELDS}
        o.setdefault("history", []).append({"status": o.get("status"), "at": stamp, "by": who,
                                            "quantities": [{"part_id": pid, "old": q0, "new": q1} for pid, (q0, q1) in moved.items()]})
    updated = _mutate(die, config, order["id"], apply)
    po = updated.get("po") or {}
    if po.get("company_id") and po.get("doc_id"):
        from motor_ai_sim.directory import service
        service.update_document(po["company_id"], po["doc_id"], {"lines": _po_lines(updated)}, actor=who)
    for pid, (q0, q1) in moved.items():
        store.append_audit(die, config, models.audit_entry(who, "update", "order_quantity", pid, {"order_id": order["id"], "number": order.get("number"), "old": q0, "new": q1}))
    order_bom.link_order(die, config, updated, set(moved), who, "quantity")
    return updated


#: what a line says about its quantity: the plain "ordered" step takes the current files and texts of a part but never moves these
_QTY_FIELDS = ("qty_per_motor", "per_order", "motors", "spares", "qty_computed", "qty", "qty_edited")


@O.one_at_a_time
def refresh_files(die: str, config: str, order_id: str, list_name: str, bom_file: str, keep_quantities: bool = False) -> dict:
    """A draft's package is made from the CURRENT files: the file names and hashes are recorded again (an ordered one keeps what was ordered).
    ``keep_quantities``: the quantities stay as they are on the order (the plain "ordered" step, which shows no preview).  Written only while the order is
    still the draft that was read: an edit or a placing that came in between is never overwritten.  The lines of its PO draft follow the quantities."""
    order = _find(die, config, order_id)
    if order["status"] != "draft":
        return order
    items = [{"part_id": ln["part_id"], "spares": ln.get("spares", 0), **({"qty": ln["qty"]} if ln.get("qty_edited") else {})} for ln in order["lines"]]
    try:
        lines = O.build_lines(die, config, list_name, bom_file, items, order["motors"], was=order["lines"])
    except O.OrderError:                                                # a part left the BOM: names and quantities stay as recorded, the files are the current ones
        lines, keep_quantities = O.with_current_files(die, config, order["lines"]), False
    if keep_quantities:
        was = {ln["part_id"]: ln for ln in order["lines"]}
        lines = [{**{k: v for k, v in ln.items() if k not in _QTY_FIELDS}, **{k: was[ln["part_id"]][k] for k in _QTY_FIELDS if k in was[ln["part_id"]]}} for ln in lines]
    if lines == order["lines"]:
        return order

    def put(o):
        if o.get("status") == "draft" and O._normal(o)["lines"] == order["lines"]:
            o["lines"] = lines
    updated = _mutate(die, config, order_id, put)
    po = updated.get("po") or {}
    if po.get("company_id") and po.get("doc_id") and _po_lines(updated) != _po_lines(order):
        from motor_ai_sim.directory import service
        service.update_document(po["company_id"], po["doc_id"], {"lines": _po_lines(updated)}, actor="system")
    return updated


@O.one_at_a_time
def delete_order(die: str, config: str, order_id: str, who: str) -> dict:
    """Only a draft: it leaves the list, its PO draft is marked cancelled, a record of the fact stays (and the number is never reused)."""
    order = _find(die, config, order_id)
    if order["status"] != "draft":
        raise O.OrderError("not_draft", "An order that was placed cannot be deleted; cancel it with a reason instead.", status=409)
    po = order.get("po") or {}
    if po.get("company_id") and po.get("doc_id"):
        from motor_ai_sim.directory import service
        service.update_document(po["company_id"], po["doc_id"], {"status": "cancelled"}, actor=who)

    def drop(d):
        d["orders"] = [o for o in d.get("orders", []) if o.get("id") != order_id]
        entry = {"id": order_id, "number": order.get("number"), "at": models._now(), "by": who, "lines": len(order["lines"]), **({"card": order["card"]} if order.get("card") else {})}
        dates = O.status_dates(order)
        if dates:                                             # it was placed once and taken back: whoever took it over (the ERP) must still hear that it is gone
            entry["placed"] = {"dates": dates, "supplier_id": (order.get("supplier") or {}).get("id")}
        # the number is never given back (owner 2026-12-17: one global series; a number once issued names one order only)
        d.setdefault("deleted", []).append(entry)
    store.mutate_file(die, config, O.ORDERS_FILE, drop)
    _prune_prices(die, config, order_id, set())
    return {"id": order_id, "number": order.get("number")}


# ── paid, received ───────────────────────────────────────────────────────────

@O.one_at_a_time
def mark_paid(die: str, config: str, order_id: str, who: str, body: Any) -> dict:
    """A status mark: ``paid_on`` (default today), a ``reference`` text and the id of a ``proof`` document attached to this order.  Only from
    ``ordered``.  No bank detail is accepted or stored."""
    from motor_ai_sim.directory.models import check_no_bank_fields
    body = body if isinstance(body, dict) else {}
    try:
        check_no_bank_fields(body)
    except ValueError as exc:
        raise O.OrderError("bank_details", str(exc))
    order = _find(die, config, order_id)
    if order["status"] != "ordered":
        raise O.OrderError("not_ordered", "Only an ordered order can be marked as paid.", status=409)
    day = str(body.get("paid_on") or _today())
    models.validate_iso_date(day, "paid_on")
    reference = " ".join(str(body.get("reference") or "").split())[:MAX_REFERENCE]
    proof = str(body.get("proof_doc_id") or "")
    if proof and proof not in {a.get("doc_id") for a in order["attachments"]}:
        raise O.OrderError("unknown_attachment", "The proof must be a document attached to this order.")
    stamp = models._now()

    def apply(o):
        o["status"], o["paid_on"], o["paid_by"], o["paid_at"], o["payment_reference"], o["payment_proof"] = "paid", day, who, stamp, reference, proof or None
        o.setdefault("history", []).append({"status": "paid", "at": stamp, "by": who, "paid_on": day, "reference": reference})
    return _mutate(die, config, order_id, apply)


def shop_note(order: dict) -> Optional[dict]:
    """The number and the day of the shop, without who wrote them; None when there is none."""
    was = order.get("shop_order")
    return {k: was[k] for k in ("number", "on")} if was else None


@O.one_at_a_time
def set_shop_order(die: str, config: str, order_id: str, who: str, body: Any, card: Optional[dict] = None) -> tuple[dict, Optional[dict]]:
    """The number the shop gave this order on its own site, and the day (``{"number", "on"}``; an empty number takes it off again).  A note beside the order: the
    status, positions, quantities and files do not change, so it is written at any time, also after the order was placed.  Returns ``(order, what stood there before)``.
    ``card`` = the confirmed card of the assistant ``{"was"}``: written only while the number it showed as the old one stands there."""
    from motor_ai_sim.directory.models import check_no_bank_fields
    body = body if isinstance(body, dict) else {}
    try:
        check_no_bank_fields(body)
    except ValueError as exc:
        raise O.OrderError("bank_details", str(exc))
    order = _find(die, config, order_id)
    if order["status"] == "cancelled":
        raise O.OrderError("cancelled", "A cancelled order gets no shop order number.", status=409)
    number = " ".join(str(body.get("number") or "").split())
    if len(number) > MAX_SHOP_NUMBER:
        raise O.OrderError("bad_form", "The order number of the shop: at most %d characters." % MAX_SHOP_NUMBER)
    day = str(body.get("on") or _today())
    models.validate_iso_date(day, "on")
    was = order.get("shop_order")
    if (was or {}).get("number", "") == number and (not number or was.get("on") == day):
        return order, was                                    # the same again (a double click)
    if card and shop_note(order) != card["was"]:
        raise O.OrderError("shop_number_changed", "The order number of the shop was changed since the assistant showed this card. Nothing was written; ask again.", status=409)

    def apply(o):
        if number:
            o["shop_order"] = {"number": number, "on": day, "by": who, "at": models._now()}
        else:
            o.pop("shop_order", None)
    return _mutate(die, config, order_id, apply), was


def received_here(die: str, config: str, order: dict) -> dict[str, float]:
    """What THIS order received of each part: the procurement rows are the one truth, a part ordered again after a full receipt is split by ``received_before``."""
    return order_bom.received_of(order, O.list_orders(die, config), order_bom.received_total(die, config, {ln["part_id"] for ln in order["lines"]}))


@O.one_at_a_time
def receive(die: str, config: str, order_id: str, who: str, body: Any) -> tuple[dict, dict]:
    """A goods receipt of one position (``part_id``, ``qty``, ``date`` default today, ``note``), partly or fully, written into the procurement row's
    own receipts.  Only for an ordered or paid order; never more than ordered."""
    body = body if isinstance(body, dict) else {}
    updated, changes = take(die, config, order_id, who, [(str(body.get("part_id") or ""), body.get("qty"))], str(body.get("date") or _today()), body.get("note"))
    return updated, changes[0]


def take(die: str, config: str, order_id: str, who: str, came: list[tuple[str, Any]], day: str, note: Any = "") -> tuple[dict, list[dict]]:
    """The positions ``[(part_id, qty)]`` that came on ``day``: all of them are written, or none.  The caller holds the lock of the orders (``order.one_at_a_time``)."""
    order = _find(die, config, order_id)
    if order["status"] not in ("ordered", "paid"):
        raise O.OrderError("not_ordered", "Goods are received against an ordered order.", status=409)
    lines, here = {ln["part_id"]: ln for ln in order["lines"]}, received_here(die, config, order)
    for pid, qty in came:
        if pid not in lines:
            raise O.OrderError("unknown_part", "That part is not in this order.")
        if isinstance(qty, bool) or not isinstance(qty, (int, float)) or qty <= 0:
            raise O.OrderError("bad_qty", "The received quantity must be a number above 0.")
        already = here.get(pid, 0.0)
        if already + qty > lines[pid]["qty"] + 1e-9:
            raise O.OrderError("over_received", "More than ordered: %s of %s are received already." % (("%g" % already), lines[pid]["qty"]))
    changes: list[dict] = []

    def put(d):
        rows = d.setdefault("rows", [])
        for pid, qty in came:
            idx = next((i for i, r in enumerate(rows) if isinstance(r, dict) and r.get("part_id") == pid), None)
            old = dict(rows[idx]) if idx is not None else {"part_id": pid}
            again = float(lines[pid].get("received_before") or 0) > 0                        # ordered again: the row's order date is the first order's
            if not old.get("receipts") and float(old.get("qty_received") or 0) > 0:          # a quantity typed without receipts stays, as the first receipt
                old["receipts"] = [models.normalize_receipt({"date": old.get("received_on") or old.get("ordered_on") or day, "qty": old["qty_received"],
                                                             "accepted": old["qty_received"], "rejected": 0, "inspector": "", "note": ""}, None)]
            receipt = models.normalize_receipt({"date": day, "qty": qty, "accepted": qty, "rejected": 0, "inspector": who,
                                                "note": " ".join(str(note or "").split())[:300]}, order.get("placed_on") if again else old.get("ordered_on"))
            row = models.normalize_procurement_line({**old, "receipts": [*(old.get("receipts") or []), receipt]})
            row["updated_by"], row["updated_at"] = who, models._now()
            if idx is None:
                rows.append(row)
            else:
                rows[idx] = row
            changes.append({"part_id": pid, "receipt": receipt})
    store.mutate_file(die, config, "procurement.json", put)
    return _find(die, config, order_id), changes


# ── attachments ──────────────────────────────────────────────────────────────

@O.one_at_a_time
def add_attachment(die: str, config: str, order_id: str, who: str, doc: dict, kind: str) -> dict:
    """Record a production document (internal + price-restricted, like an invoice) as an attachment of the order."""
    order = _find(die, config, order_id)
    if order["status"] == "cancelled":
        raise O.OrderError("cancelled", "A cancelled order cannot get attachments.", status=409)
    row = {"doc_id": doc["id"], "kind": kind, "name": doc.get("name"), "at": models._now(), "by": who}
    def put(o):
        o.setdefault("attachments", []).append(row)
    return _mutate(die, config, order_id, put)


# ── prices (their own file; only who passes can_edit_costs reads or writes them) ──

def prices_of(die: str, config: str, order_id: str) -> dict:
    return dict(((store.load_file(die, config, PRICES_FILE) or {}).get("orders") or {}).get(order_id) or {})


def _prune_prices(die: str, config: str, order_id: str, keep: set) -> None:
    def put(d):
        mine = (d.get("orders") or {}).get(order_id)
        if mine is None:
            return
        left = {k: v for k, v in mine.items() if k in keep}
        if left:
            d["orders"][order_id] = left
        else:
            d["orders"].pop(order_id, None)
    store.mutate_file(die, config, PRICES_FILE, put)


@O.one_at_a_time
def set_prices(die: str, config: str, order_id: str, who: str, body: Any, source: str = "typed", doc_id: str = "") -> dict:
    """``{"lines": {part_id: {"unit_price", "currency"}}, "reason"?}`` typed in.  A price is a number above 0 with a currency of the cost sheet.  Every CHANGE is
    recorded on the price (``history``: who, when, old -> new, source, reason); once the order is placed (ordered / paid) a typed change needs a ``reason``
    (422 ``reason_required``).  Writing the same price again changes nothing and records nothing.  The price of a placed order goes into the BOM (``order_bom``)."""
    order = _find(die, config, order_id)
    if order["status"] == "cancelled":
        raise O.OrderError("cancelled", "A cancelled order cannot get prices.", status=409)
    lines = (body or {}).get("lines") if isinstance(body, dict) else None
    if not isinstance(lines, dict) or not lines:
        raise O.OrderError("bad_form", "lines: {part_id: {unit_price, currency}} expected.")
    reason = " ".join(str((body or {}).get("reason") or "").split())[:300] if isinstance(body, dict) else ""
    have = {ln["part_id"] for ln in order["lines"]}
    prev = prices_of(die, config, order_id)
    clean = {}
    for pid, v in lines.items():
        if pid not in have or not isinstance(v, dict):
            raise O.OrderError("unknown_part", "A price names a part that is not in this order.")
        price = v.get("unit_price")
        if price is None:
            continue
        if isinstance(price, bool) or not isinstance(price, (int, float)) or not 0 < price < 1e9:
            raise O.OrderError("bad_price", "A price is a number above 0.")
        currency = str(v.get("currency") or "").strip().upper()
        if currency not in models.CURRENCIES:
            raise O.OrderError("bad_currency", "The currency is one of %s." % ", ".join(models.CURRENCIES))
        old = prev.get(pid) or {}
        if old.get("unit_price") == float(price) and old.get("currency") == currency:
            continue                                                      # the same price again: nothing changes, nothing is recorded
        stamp = models._now()
        entry = {"at": stamp, "by": who, "old": ({"unit_price": old.get("unit_price"), "currency": old.get("currency")} if old else None),
                 "new": {"unit_price": float(price), "currency": currency}, "source": source, "reason": reason or ("from invoice" if source == "invoice" else "")}
        clean[pid] = {"unit_price": float(price), "currency": currency, "source": source, "doc_id": doc_id or None, "by": who, "at": stamp,
                      "history": [*(old.get("history") or []), entry]}
    if clean and order["status"] != "draft" and source != "invoice" and not reason:
        raise O.OrderError("reason_required", "The order is placed: say why its price changes.", status=422)

    def put(d):
        d.setdefault("orders", {}).setdefault(order_id, {}).update(clean)
    if clean:
        store.mutate_file(die, config, PRICES_FILE, put)
    order_bom.link_order(die, config, order, set(lines), who, "price")          # also for the same price again: the BOM is brought in line if it was not
    return prices_of(die, config, order_id)


def prices_from_invoice(die: str, config: str, order_id: str, who: str, doc_id: str) -> dict:
    """Fill the prices from the newest proposal of an invoice attached to this order (the piece price and the currency of the matching lines)."""
    from motor_ai_sim.production import invoice
    order = _find(die, config, order_id)
    if doc_id not in {a.get("doc_id") for a in order["attachments"] if a.get("kind") == "invoice"}:
        raise O.OrderError("unknown_attachment", "The invoice must be attached to this order.")
    props = [p for p in invoice.list_proposals(die, config) if p.get("doc_id") == doc_id and p.get("status") in ("ready", "confirmed")]
    if not props:
        raise O.OrderError("no_proposal", "Read the invoice first (BOM > Invoice).")
    have = {ln["part_id"] for ln in order["lines"]}
    lines = {ln["part_id"]: {"unit_price": ln.get("piece_price"), "currency": ln.get("currency")}
             for ln in props[-1].get("lines", []) if ln.get("part_id") in have and ln.get("piece_price") and ln.get("currency")}
    if not lines:
        raise O.OrderError("no_proposal", "The invoice has no price for the parts of this order.")
    return set_prices(die, config, order_id, who, {"lines": lines}, source="invoice", doc_id=doc_id)


# ── what a caller gets ───────────────────────────────────────────────────────

# ── revert a mistaken "ordered" ──────────────────────────────────────────────

def _record_from_audit(die: str, config: str, order: dict) -> list[dict]:
    """For an order placed before ``placed_changes`` existed: what the step wrote is in the audit (``order_procurement`` entries: old / new of the supplier, the
    order date and the quantity).  The order number the step put into the row is taken back only where the row still holds THIS order's number; the
    "updated by / at" stamps cannot be restored (they stay)."""
    import json
    path = store.audit_path(die, config)
    out: dict[str, dict] = {}
    if not path.is_file():
        return []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        snap = e.get("snapshot") or {}
        if e.get("entity") != "order_procurement" or snap.get("order_id") != order["id"] or snap.get("reverted"):
            continue
        new, old = dict(snap.get("new") or {}), dict(snap.get("old") or {})
        number = order.get("number") or ""
        out[str(e.get("entity_id"))] = {"part_id": str(e.get("entity_id")), "existed": True, "fields": ["supplier", "ordered_on", "qty_ordered", "po_number"],
                                        "old": {**old, "po_number": None}, "new": {**new, "po_number": number}}
    return [w for w in out.values() if w["part_id"] in {ln["part_id"] for ln in order["lines"]}]

@O.one_at_a_time
def revert_to_draft(die: str, config: str, order_id: str, who: str, reason: Any) -> tuple[dict, list[dict]]:
    """``ordered`` -> ``draft`` for an order placed by mistake (not paid, nothing received): the procurement fields the "ordered" step wrote are put back from
    the values recorded at that step (an exact undo), the order returns to a draft that can be edited or deleted as usual.  Refused (409, nothing changed)
    when a row was changed since by something else - the answer lists which parts - and for an order that was paid, received or placed before the undo
    record existed.  The order's price stays in the BOM as the last known one and can be edited there again (``order_bom.release``).
    Returns ``(order, [{part_id, restored}])``."""
    why = " ".join(str(reason or "").split())[:300]
    if not why:
        raise O.OrderError("reason_required", "Say why the order is taken back to a draft.", status=422)
    order = _find(die, config, order_id)
    if order["status"] != "ordered":
        raise O.OrderError("not_revertable", "Only an order that is ordered (not paid, not cancelled) goes back to a draft.", status=409)
    written = order.get("placed_changes")
    if not isinstance(written, list) or not written:
        written = _record_from_audit(die, config, order)           # an order placed before the undo record existed: rebuilt from the audit of that step
    if not written:
        raise O.OrderError("no_undo_record", "No record of what the 'ordered' step wrote was found; cancel the order with a reason instead.", status=409)
    got = received_here(die, config, order)
    if any(v > 0 for v in got.values()):
        raise O.OrderError("received", "Goods were received against this order; it cannot go back to a draft.", status=409)
    rows = (store.load_file(die, config, "procurement.json") or {}).get("rows", [])
    by_part = {r.get("part_id"): r for r in rows if isinstance(r, dict)}
    def unchanged(w):                              # the whole row as the step left it (a record rebuilt from the audit knows only some fields)
        cur = by_part.get(w["part_id"])
        if cur is None:
            return False
        if isinstance(w.get("new_row"), dict):
            return cur == w["new_row"]
        return all(cur.get(k) == w["new"].get(k) for k in (w.get("fields") or O.PLACED_FIELDS))
    changed = [w["part_id"] for w in written if not unchanged(w)]
    if changed:
        raise O.OrderError("rows_changed", "These procurement rows were changed after the order was placed: %s. Nothing was reverted." % ", ".join(changed), status=409)
    restored: list[dict] = []

    def put(d):
        keep = []
        index = {w["part_id"]: w for w in written}
        for r in d.get("rows", []):
            w = index.get(r.get("part_id")) if isinstance(r, dict) else None
            if w is None:
                keep.append(r)
                continue
            restored.append({"part_id": w["part_id"], "restored": w["old"], "removed_row": not w["existed"]})
            if not w["existed"]:
                continue                                          # the row did not exist before the step: it goes again
            if isinstance(w.get("new_row"), dict):                # the exact undo: the row as it was, or gone when the step created it
                if w.get("old_row") is not None:
                    keep.append(dict(w["old_row"]))
                continue
            row = dict(r)
            for k in (w.get("fields") or O.PLACED_FIELDS):
                if w["old"].get(k) is None:
                    row.pop(k, None)
                else:
                    row[k] = w["old"][k]
            keep.append(models.normalize_procurement_line(row) | {k: row[k] for k in ("updated_by", "updated_at") if k in row and k not in (w.get("fields") or ())})
        d["rows"] = keep
    store.mutate_file(die, config, "procurement.json", put)
    stamp = models._now()

    def back(o):
        o["status"] = "draft"
        o["placed_at"], o["placed_by"], o["placed_on"] = None, None, None
        o.pop("placed_changes", None)
        o.pop("placed_side", None)
        for ln in o.get("lines") or []:
            ln.pop("received_before", None)
        o.setdefault("history", []).append({"status": "draft", "at": stamp, "by": who, "reverted_from": "ordered", "reason": why})
    draft = _mutate(die, config, order_id, back)
    order_bom.release(die, config, order, who, "reverted")
    return draft, restored


def public(die: str, config: str, order: dict, with_prices: bool) -> dict:
    """The order as the Orders tab shows it: every line with what is received (read from the procurement rows); the prices and the totals per
    currency ONLY when ``with_prices`` (the caller passes ``can_edit_costs``)."""
    out = dict(order)
    out.pop("placed_changes", None)                      # the undo record is internal
    out.pop("placed_side", None)                         # for the feed of the ERP
    out.pop("edit_cards", None)                          # which cards of the assistant changed it
    out.pop("sending", None)                             # the mark of a mail that is on its way (order_send)
    out.pop("file_sets", None)                           # the earlier files: GET .../file-history (order_files)
    out.pop("file_marks", None)
    out["version"] = O.version_of(order)                 # an edit sends it back (update_order)
    from motor_ai_sim.production import order_nesting
    out["nesting"] = order_nesting.status(die, config, order["id"])
    out["nesting_settings"] = order_nesting.settings_of(order)
    got = received_here(die, config, order)
    out["lines"] = [{**{k: v for k, v in ln.items() if k != "received_before"}, "received": got.get(ln["part_id"], 0.0)} for ln in order["lines"]]
    from motor_ai_sim.production import board_sets
    questions = board_sets.open_questions(die, config, order)
    if questions:                                        # a draft whose board needs an answer before it can be placed
        out["board_questions"] = questions
    if not with_prices:
        for key in ("payment_reference", "payment_proof"):
            out.pop(key, None)
        out["attachments"] = [a for a in order.get("attachments", []) if a.get("kind") not in ("invoice", "payment_proof")]
        return out
    prices = prices_of(die, config, order["id"])
    changed: dict = {}
    if any(p.get("source") == "quote" for p in prices.values() if isinstance(p, dict)):
        from motor_ai_sim.production import order_quotes
        changed = order_quotes.part_changes(die, config)
    totals: dict = {}
    lines = []
    for ln in out["lines"]:
        p = prices.get(ln["part_id"])
        if p:
            totals[p["currency"]] = round(totals.get(p["currency"], 0.0) + p["unit_price"] * ln["qty"], 2)
            if p.get("source") == "quote" and changed.get(ln["part_id"], "") > str(p.get("quoted_at") or "~"):
                p = {**p, "part_changed": True}                 # quoted before the part changed (owner 2026-12-16, Q4): marked, the price applies
            if p.get("source") == "quote":
                from motor_ai_sim.production import order_quotes
                if order_quotes.break_moved(p, ln["qty"]):
                    p = {**p, "break_moved": True}              # our quantity edit moved the line to another break: waiting for his submit
                p = {k: v for k, v in p.items() if k != "breaks"}
        lines.append({**ln, "price": p})
    out["lines"], out["totals"] = lines, totals
    from motor_ai_sim.production import order_quotes
    sub = order_quotes.last_submit(die, config, order["id"])
    if sub:                                                     # the supplier's last submit of prices, and whether its mail reached us
        out["supplier_submit"] = {"at": sub.get("at"), "by": sub.get("by"), "changes": sub.get("changes"), "mail": (sub.get("mail") or {}).get("result")}
    return out
