"""The help assistant's way through the invoice proposal (owner 2026-11-30): read the invoice, write ONLY the lines that are safe, show what was
read / set / left, undo in one command.

Nothing here is a second reader or a second writer: the read is ``invoice.create_proposal`` and the write is ``invoice.confirm`` (prices through
``costs_write`` with ``price_source``, lead time and order date into procurement, audit rows by the route).  This module only SORTS the lines of a
ready proposal with fixed rules; a doubtful line is never written - it is returned with its reason and the part it was matched to, and the person
confirms it (the same confirm route) or leaves it.

A line is safe when: matched by part number (no ``review`` flag), no quantity mismatch, not ambiguous, a price that can be converted, the currency equals
the currency the BOM row already has (or the row has none), and the new piece price is within ``PRICE_RATIO`` times of the old one in both directions.
The payment date is not stored in the BOM or procurement (it lives on the order), so it is never written; the report says so.
"""
from __future__ import annotations

from typing import Any, Optional

from motor_ai_sim.production import costs_write, invoice, models, order_bom, store

PRICE_RATIO = 3.0
_HOLD_FLAGS = ("review", "ambiguous", "qty_mismatch", "no_qty")


def _old_rows(die: str, config: str, tooling: bool) -> dict:
    rows = (store.load_file(die, config, costs_write.cost_file(tooling)) or {}).get("rows", [])
    return {str(r.get("part_id")): r for r in rows if isinstance(r, dict)}


def doubt_of(line: dict, old: Optional[dict], tooling: bool) -> Optional[str]:
    """Why this line must be asked and not written (None = safe)."""
    for f in _HOLD_FLAGS:
        if f in (line.get("flags") or []):
            return f
    piece = line.get("piece_price")
    if piece is not None and isinstance(old, dict) and isinstance(old.get("unit_price"), (int, float)):
        if old.get("currency") and line.get("currency") and old["currency"] != line["currency"]:
            return "currency_differs"
        prev = _prev_piece(line, old, tooling)
        if prev and prev > 0 and not (1.0 / PRICE_RATIO <= piece / prev <= PRICE_RATIO):
            return "price_jump"
    return None


def _prev_piece(line: dict, old: dict, tooling: bool) -> Optional[float]:
    """The piece price the BOM row holds now; a per-order row holds the price of its whole quantity."""
    if line.get("price_basis") != "per_order":
        return costs_write.piece_of(old, int(line.get("qty_per_motor") or 0), tooling)
    price, piece, whole = old.get("unit_price"), line.get("piece_price"), line.get("unit_price")
    return round(price * piece / whole, 6) if isinstance(price, (int, float)) and piece and whole else None


def _names(catalog: list[dict]) -> dict:
    return {c["part_id"]: {"name": c.get("name_en") or c.get("name_zh") or "", "name_zh": c.get("name_zh") or "", "spec": c.get("spec") or ""} for c in catalog}


def _row(line: dict, names: dict, old: Optional[dict], tooling: bool) -> dict:
    prev = _prev_piece(line, old, tooling) if isinstance(old, dict) else None
    return {"line_id": line["line_id"], "part_id": line["part_id"], "part": names.get(line["part_id"], {}),
            "source_text": (line.get("source") or {}).get("text") or "", "match": "name" if "review" in (line.get("flags") or []) else "part_number",
            "piece_price": line.get("piece_price"), "currency": line.get("currency"), "lead_time_days": line.get("lead_time_days"),
            "ordered_on": line.get("ordered_on"), "old_piece_price": prev, "old_currency": (old or {}).get("currency"),
            "qty_invoice": line.get("qty_invoice"), "qty_expected": line.get("qty_expected")}


def run(die: str, config: str, doc: dict, who: str, list_name: str, bom_file: str, order_qty: int, http_post=None) -> dict:
    """Read the invoice, confirm the safe lines, return the report ``{proposal_id, status, invoice_date, applied, questions, unmatched, payment_date_stored}``."""
    tooling = bool(list_name)
    prop = invoice.create_proposal(die, config, doc, who, list_name, bom_file, order_qty, http_post)
    report: dict[str, Any] = {"proposal_id": prop["id"], "status": prop["status"], "error": prop.get("error"), "invoice_date": prop.get("invoice_date"),
                              "applied": [], "questions": [], "unmatched": prop.get("unmatched") or [], "changes": [], "payment_date_stored": False}
    if prop["status"] != "ready":
        return report
    names = _names(invoice.bom_catalog(die, config, bom_file, order_qty, per_motor_total=not list_name))
    olds = _old_rows(die, config, tooling)
    held = order_bom.locks(die, config, tooling)
    safe, asked = [], []
    for ln in prop["lines"]:
        why = doubt_of(ln, olds.get(ln["part_id"]), tooling)
        if not why and ln.get("piece_price") is not None and ln["part_id"] in held:
            why = "price_from_order"                                # a placed order holds the part: its price is changed in the order
        (asked if why else safe).append((ln, why))
    picked = {}
    for ln, _ in safe:
        picked.setdefault(ln["part_id"], ln)
    for ln, _ in safe:                                              # a part named by two lines is ambiguous (the parser flags it); never write two
        if picked[ln["part_id"]] is not ln:
            asked.append((ln, "ambiguous"))
    safe = [(ln, None) for ln in picked.values()]
    for ln, why in asked:
        report["questions"].append({**_row(ln, names, olds.get(ln["part_id"]), tooling), "reason": why})
    if safe:
        done = invoice.confirm(die, config, prop["id"], who, {"lines": [{"line_id": ln["line_id"]} for ln, _ in safe]})
        report["changes"] = done["changes"]
        report["audit"] = done["audit"]
        for ln, _ in safe:
            report["applied"].append(_row(ln, names, olds.get(ln["part_id"]), tooling))
    return report


def undo(die: str, config: str, proposal_id: str, who: str) -> dict:
    """Give back what the proposal's confirms changed: the old price / currency of a BOM row and the old lead time / order date, each only while the row still
    holds the value the invoice set (a row edited since is left and listed).  ``LookupError`` for an unknown proposal."""
    prop = invoice.get_proposal(die, config, proposal_id)
    if prop is None:
        raise LookupError("proposal not found")
    restored: list[dict] = []
    skipped: list[dict] = []
    undo_list = [c for c in (prop.get("undo") or []) if not c.get("undone")]
    for tooling in (False, True):
        mine = [c for c in undo_list if c.get("what") == "price" and bool(c.get("list")) == tooling]
        if not mine:
            continue

        held = order_bom.locks(die, config, tooling)

        def put(d, mine=mine, held=held):
            rows = d.setdefault("rows", [])
            for c in mine:
                if c["part_id"] in held:
                    skipped.append({"part_id": c["part_id"], "what": "price", "reason": "price_from_order"})
                    continue
                row = next((r for r in rows if isinstance(r, dict) and r.get("part_id") == c["part_id"]), None)
                if row is None or row.get("unit_price") != c["new"]["unit_price"] or row.get("currency") != c["new"]["currency"]:
                    skipped.append({"part_id": c["part_id"], "what": "price", "reason": "changed_since"})
                    continue
                if c["old"].get("unit_price") is None:
                    row["unit_price"] = None
                    row.pop("price_source", None)
                else:
                    row["unit_price"], row["currency"] = c["old"]["unit_price"], c["old"]["currency"]
                    row.pop("price_source", None)
                c["undone"] = True
                restored.append({"part_id": c["part_id"], "what": "price", "from": c["new"]["unit_price"], "to": c["old"].get("unit_price")})
        store.mutate_file(die, config, costs_write.cost_file(tooling), put)
    leads = [c for c in undo_list if c.get("what") == "lead_time"]
    if leads:
        def put_proc(d):
            rows = d.setdefault("rows", [])
            for c in leads:
                idx = next((i for i, r in enumerate(rows) if isinstance(r, dict) and r.get("part_id") == c["part_id"]), None)
                cur = rows[idx] if idx is not None else None
                if cur is None or any(cur.get(k) != c["new"].get(k) for k in ("lead_time_days", "ordered_on")):
                    skipped.append({"part_id": c["part_id"], "what": "lead_time", "reason": "changed_since"})
                    continue
                merged = {**cur, "part_id": c["part_id"], **{k: c["old"].get(k) for k in ("lead_time_days", "ordered_on")}}
                merged["lead_time_days"] = merged.get("lead_time_days") or 0
                row = models.normalize_procurement_line(merged)
                row["updated_by"], row["updated_at"] = who, models._now()
                rows[idx] = row
                c["undone"] = True
                restored.append({"part_id": c["part_id"], "what": "lead_time", "to": {k: c["old"].get(k) for k in ("lead_time_days", "ordered_on")}})
        store.mutate_file(die, config, "procurement.json", put_proc)
    flags = {(c["part_id"], c["what"], bool(c.get("list"))) for c in undo_list if c.get("undone")}

    def mark(d):
        for p in d.get("proposals", []):
            if p.get("id") == proposal_id:
                for c in p.get("undo", []):
                    if (c["part_id"], c["what"], bool(c.get("list"))) in flags:
                        c["undone"] = True
                p["undone_by"], p["undone_at"] = who, models._now()
    store.mutate_file(die, config, invoice.INVOICES_FILE, mark)
    return {"restored": restored, "skipped": skipped}
