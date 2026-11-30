"""The life of an order after "Make order" (owner 2026-11-30): the Orders tab.

Statuses: ``draft`` -> ``ordered`` (``order.mark_placed``: the supplier, the date, the TOTAL quantity and the order number go into the procurement
rows) -> ``paid`` (a STATUS MARK: date, who, a reference text, a proof attached to the order; the application pays nothing and holds no bank data)
and ``cancelled`` (a draft freely, a later one only with a reason; nothing is deleted).  Receipts are written into the procurement row's own
``receipts`` (one truth: the order only reads them back).  A draft is editable and may be deleted (its PO draft is marked cancelled, the number is
never reused); from ``ordered`` on only the notes, the attachments and the receipts change.  Prices of the lines live in their own file and are
returned only to who passes ``can_edit_costs``; they are never in the supplier's Excel or ZIP.  Rights are checked in ``order_routes.py``."""
from __future__ import annotations

import datetime
from typing import Any, Optional

from motor_ai_sim.production import models, order as O, store

PRICES_FILE = "order_prices.json"
MAX_REFERENCE = 200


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

def update_order(die: str, config: str, order_id: str, who: str, patch: Any, list_name: str, bom_file: str, order_qty: int, allowed: Optional[list]) -> dict:
    """A draft: positions (add / remove / quantity / spares), the number of motors, the manufacturer, the notes.  Later: only the notes.  Changing
    the motors recomputes the totals but keeps hand-set spares and a hand-edited total (shown marked, with the computed value beside it)."""
    from motor_ai_sim.directory import service
    if not isinstance(patch, dict):
        raise O.OrderError("bad_form", "A JSON object is expected.")
    order = _find(die, config, order_id)
    if order["status"] == "cancelled":
        raise O.OrderError("cancelled", "A cancelled order cannot be changed.", status=409)
    structural = {"items", "motors", "supplier_id"} & set(patch)
    if structural and order["status"] != "draft":
        raise O.OrderError("read_only", "An order that was already placed can only get notes, attachments and receipts.", status=409)
    notes = str(patch["notes"])[:2000] if "notes" in patch else None
    new_lines, new_motors, new_supplier = None, None, None
    if structural:
        new_motors = order["motors"] if "motors" not in patch else O._whole(patch["motors"], 1, "The number of motors")
        if "items" in patch:
            items = patch["items"]
        else:                                                           # only the motors / the manufacturer changed: keep spares and edited totals
            items = [{"part_id": ln["part_id"], "spares": ln.get("spares", 0), **({"qty": ln["qty"]} if ln.get("qty_edited") else {})} for ln in order["lines"]]
        new_lines = O.build_lines(die, config, list_name, bom_file, items, new_motors)
        if "supplier_id" in patch:
            new_supplier = O.supplier(str(patch["supplier_id"] or ""), allowed)

    def apply(o):
        if notes is not None:
            o["notes"] = notes
        if new_lines is not None:
            o["lines"], o["motors"] = new_lines, new_motors
        if new_supplier is not None:
            o["supplier"] = {"id": new_supplier["id"], "name": new_supplier["name"]}
    updated = _mutate(die, config, order_id, apply)
    if structural:
        po = updated.get("po") or {}
        if new_supplier is not None and po.get("company_id") and po["company_id"] != new_supplier["id"]:
            service.update_document(po["company_id"], po["doc_id"], {"status": "cancelled"}, actor=who)    # the old PO draft stays, cancelled
            fresh = O._po_draft(die, config, who, updated)
            def put_po(o):
                o["po"] = fresh
            updated = _mutate(die, config, order_id, put_po)
        elif po.get("company_id") and po.get("doc_id"):
            service.update_document(po["company_id"], po["doc_id"], {"lines": _po_lines(updated)}, actor=who)
        keep = {ln["part_id"] for ln in updated["lines"]}
        _prune_prices(die, config, order_id, keep)
    return updated


def refresh_files(die: str, config: str, order_id: str, list_name: str, bom_file: str) -> dict:
    """A draft's package is made from the CURRENT files: the file names and hashes are recorded again (an ordered one keeps what was ordered)."""
    order = _find(die, config, order_id)
    if order["status"] != "draft":
        return order
    items = [{"part_id": ln["part_id"], "spares": ln.get("spares", 0), **({"qty": ln["qty"]} if ln.get("qty_edited") else {})} for ln in order["lines"]]
    try:
        lines = O.build_lines(die, config, list_name, bom_file, items, order["motors"])
    except O.OrderError:
        return order                                                    # a part left the BOM: the order keeps what it recorded
    def put(o):
        o["lines"] = lines
    return _mutate(die, config, order_id, put)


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
        d.setdefault("deleted", []).append({"id": order_id, "number": order.get("number"), "at": models._now(), "by": who, "lines": len(order["lines"])})
    store.mutate_file(die, config, O.ORDERS_FILE, drop)
    _prune_prices(die, config, order_id, set())
    return {"id": order_id, "number": order.get("number")}


# ── paid, received ───────────────────────────────────────────────────────────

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


def received_by_part(die: str, config: str, part_ids: set) -> dict[str, float]:
    """What the procurement rows hold as received (the receipts, else the simple ``qty_received``): the one truth, read back."""
    out: dict[str, float] = {}
    for r in (store.load_file(die, config, "procurement.json") or {}).get("rows", []):
        if isinstance(r, dict) and r.get("part_id") in part_ids:
            rec = [x for x in r.get("receipts") or [] if isinstance(x, dict)]
            out[str(r["part_id"])] = sum(float(x.get("qty") or 0) for x in rec) if rec else float(r.get("qty_received") or 0)
    return out


def receive(die: str, config: str, order_id: str, who: str, body: Any) -> tuple[dict, dict]:
    """A goods receipt of one position (``part_id``, ``qty``, ``date`` default today, ``note``), partly or fully, written into the procurement row's
    own receipts.  Only for an ordered or paid order; never more than ordered."""
    body = body if isinstance(body, dict) else {}
    order = _find(die, config, order_id)
    if order["status"] not in ("ordered", "paid"):
        raise O.OrderError("not_ordered", "Goods are received against an ordered order.", status=409)
    pid = str(body.get("part_id") or "")
    line = next((ln for ln in order["lines"] if ln["part_id"] == pid), None)
    if line is None:
        raise O.OrderError("unknown_part", "That part is not in this order.")
    qty = body.get("qty")
    if isinstance(qty, bool) or not isinstance(qty, (int, float)) or qty <= 0:
        raise O.OrderError("bad_qty", "The received quantity must be a number above 0.")
    already = received_by_part(die, config, {pid}).get(pid, 0.0)
    if already + qty > line["qty"] + 1e-9:
        raise O.OrderError("over_received", "More than ordered: %s of %s are received already." % (("%g" % already), line["qty"]))
    day = str(body.get("date") or _today())
    change: dict = {}

    def put(d):
        rows = d.setdefault("rows", [])
        idx = next((i for i, r in enumerate(rows) if isinstance(r, dict) and r.get("part_id") == pid), None)
        old = dict(rows[idx]) if idx is not None else {"part_id": pid}
        receipt = models.normalize_receipt({"date": day, "qty": qty, "accepted": qty, "rejected": 0, "inspector": who,
                                            "note": " ".join(str(body.get("note") or "").split())[:300]}, old.get("ordered_on"))
        row = models.normalize_procurement_line({**old, "receipts": [*(old.get("receipts") or []), receipt]})
        row["updated_by"], row["updated_at"] = who, models._now()
        if idx is None:
            rows.append(row)
        else:
            rows[idx] = row
        change.update(part_id=pid, receipt=receipt)
    store.mutate_file(die, config, "procurement.json", put)
    return _find(die, config, order_id), change


# ── attachments ──────────────────────────────────────────────────────────────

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


def set_prices(die: str, config: str, order_id: str, who: str, body: Any, source: str = "typed", doc_id: str = "") -> dict:
    """``{"lines": {part_id: {"unit_price", "currency"}}}`` typed in.  A price is a number above 0 with a currency of the cost sheet."""
    order = _find(die, config, order_id)
    if order["status"] == "cancelled":
        raise O.OrderError("cancelled", "A cancelled order cannot get prices.", status=409)
    lines = (body or {}).get("lines") if isinstance(body, dict) else None
    if not isinstance(lines, dict) or not lines:
        raise O.OrderError("bad_form", "lines: {part_id: {unit_price, currency}} expected.")
    have = {ln["part_id"] for ln in order["lines"]}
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
        clean[pid] = {"unit_price": float(price), "currency": currency, "source": source, "doc_id": doc_id or None, "by": who, "at": models._now()}

    def put(d):
        d.setdefault("orders", {}).setdefault(order_id, {}).update(clean)
    store.mutate_file(die, config, PRICES_FILE, put)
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

def public(die: str, config: str, order: dict, with_prices: bool) -> dict:
    """The order as the Orders tab shows it: every line with what is received (read from the procurement rows); the prices and the totals per
    currency ONLY when ``with_prices`` (the caller passes ``can_edit_costs``)."""
    out = dict(order)
    from motor_ai_sim.production import order_nesting
    out["nesting"] = order_nesting.status(die, config, order["id"])
    out["nesting_settings"] = order_nesting.settings_of(order)
    got = received_by_part(die, config, {ln["part_id"] for ln in order["lines"]})
    out["lines"] = [{**ln, "received": got.get(ln["part_id"], 0.0)} for ln in order["lines"]]
    if not with_prices:
        for key in ("payment_reference", "payment_proof"):
            out.pop(key, None)
        out["attachments"] = [a for a in order.get("attachments", []) if a.get("kind") not in ("invoice", "payment_proof")]
        return out
    prices = prices_of(die, config, order["id"])
    totals: dict = {}
    lines = []
    for ln in out["lines"]:
        p = prices.get(ln["part_id"])
        if p:
            totals[p["currency"]] = round(totals.get(p["currency"], 0.0) + p["unit_price"] * ln["qty"], 2)
        lines.append({**ln, "price": p})
    out["lines"], out["totals"] = lines, totals
    return out
