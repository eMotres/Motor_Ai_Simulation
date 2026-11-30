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
            new_supplier = O.chosen_supplier(patch["supplier_id"], allowed)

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

def revert_to_draft(die: str, config: str, order_id: str, who: str, reason: Any) -> tuple[dict, list[dict]]:
    """``ordered`` -> ``draft`` for an order placed by mistake (not paid, nothing received): the procurement fields the "ordered" step wrote are put back from
    the values recorded at that step (an exact undo), the order returns to a draft that can be edited or deleted as usual.  Refused (409, nothing changed)
    when a row was changed since by something else - the answer lists which parts - and for an order that was paid, received or placed before the undo
    record existed.  Returns ``(order, [{part_id, restored}])``."""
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
    got = received_by_part(die, config, {w["part_id"] for w in written})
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
        o.setdefault("history", []).append({"status": "draft", "at": stamp, "by": who, "reverted_from": "ordered", "reason": why})
    return _mutate(die, config, order_id, back), restored


def public(die: str, config: str, order: dict, with_prices: bool) -> dict:
    """The order as the Orders tab shows it: every line with what is received (read from the procurement rows); the prices and the totals per
    currency ONLY when ``with_prices`` (the caller passes ``can_edit_costs``)."""
    out = dict(order)
    out.pop("placed_changes", None)                      # the undo record is internal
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
