"""The ONE writer of a BOM cost row from a price that comes from a document or an order (owner 2026-11-30).

``costs.json`` (motor list) / ``costs_tooling.json`` (tooling list) hold the BOM's CURRENT price of a part: on the motor list ``unit_price`` is the price of the
line PER MOTOR (piece price x quantity per motor, as ``compute_cost_summary`` adds it once per row; a per-order row: the price of the whole order's quantity),
on the tooling list the price of one piece.  Two things
write it from outside the cost sheet: the invoice proposal's confirm and a placed order (``order_bom``: its price is the BOM price); both go through here, so a
price is stored and converted one way and every such row says where it came from (``price_source``).

``price_source`` = ``{"kind": "invoice" | "order", ..., "unit_price", "currency", "at", "by"}``.  It describes the row only while the row still holds the
price / currency it recorded (``source_of_row``): a price typed over it in the cost sheet makes it stale, and a stale source is never shown or compared.
"""
from __future__ import annotations

from typing import Any, Optional

from motor_ai_sim.production import store


def cost_file(tooling: bool) -> str:
    return "costs_tooling.json" if tooling else "costs.json"


def stored_price(piece: Optional[float], per_motor: int, tooling: bool) -> Optional[float]:
    """The value ``costs.json`` keeps for a PIECE price.  Motor list: piece price x quantity per motor; tooling list: the piece price."""
    if piece is None:
        return None
    if tooling:
        return piece
    return round(piece * per_motor, 6) if per_motor > 0 else None


def order_line_price(piece: Optional[float], bom_row: dict, line_qty: int, tooling: bool) -> tuple[Optional[float], dict]:
    """``(the value the cost file keeps, how it was made)`` for the piece price of an ORDER line.  A per-order row of the motor list holds the price of the whole
    order's quantity (``compute_cost_summary`` divides it by the motors, once), so it takes the order's LINE TOTAL: piece price x the ordered quantity
    (owner 2026-12-22).  Every other row goes through :func:`stored_price`."""
    from motor_ai_sim.production import models
    if not tooling and models.is_per_order(bom_row):
        qty = max(0, int(line_qty or 0))
        return (round(piece * qty, 6) if piece is not None and qty else None), {"piece_price": piece, "qty": qty, "basis": "per_order"}
    per_motor = max(0, int(bom_row.get("qty_per_motor") or 0))
    return stored_price(piece, per_motor, tooling), {"piece_price": piece, "qty_per_motor": per_motor, "basis": "per_piece" if tooling else "per_motor"}


def piece_of(row: dict, per_motor: int, tooling: bool) -> Optional[float]:
    """The piece price a stored row stands for (the inverse of ``stored_price``); None when it cannot be told (no price, no quantity per motor)."""
    price = row.get("unit_price") if isinstance(row, dict) else None
    if not isinstance(price, (int, float)) or isinstance(price, bool):
        return None
    if tooling:
        return float(price)
    return round(float(price) / per_motor, 6) if per_motor > 0 else None


def sheet_currency(costs: dict) -> str:
    """The cost sheet's own currency: the one most of its priced rows use, else the default."""
    from motor_ai_sim.production import models
    seen = [str(r.get("currency")) for r in (costs or {}).get("rows") or [] if isinstance(r, dict) and r.get("unit_price") is not None and r.get("currency")]
    return max(set(seen), key=seen.count) if seen else models.DEFAULT_CURRENCY


class PiecePriceError(ValueError):
    """A ``piece_price`` on a cost row that cannot be turned into the stored value (the route answers 422 with the message)."""


def resolve_piece_prices(rows: Any, bom_rows: list, tooling: bool) -> Any:
    """The rows of a ``PUT .../costs`` body with every ``piece_price`` turned into the STORED ``unit_price`` (owner 2026-12-16: an agent wrote supplier piece
    prices into the motor list's per-motor field).  ``unit_price`` keeps its meaning; ``piece_price`` is optional and converted with :func:`stored_price` from
    the part's quantity per motor in ``bom_rows``.  A row that carries both and disagrees, a part that is not in the list, a per-order line (its price is
    the whole line) and a quantity of 0 are refused (:class:`PiecePriceError`).  Rows without ``piece_price`` pass unchanged."""
    if not isinstance(rows, list):
        return rows
    from motor_ai_sim.production import models
    bom = {str(b.get("part_id")): b for b in bom_rows if isinstance(b, dict) and b.get("part_id")}
    out = []
    for r in rows:
        if not isinstance(r, dict) or r.get("piece_price") is None or str(r.get("piece_price")).strip() == "":
            out.append({k: v for k, v in r.items() if k != "piece_price"} if isinstance(r, dict) else r)
            continue
        pid = str(r.get("part_id") or "")
        try:
            piece = float(r["piece_price"])
        except (ValueError, TypeError):
            raise PiecePriceError(f"part {pid}: piece_price must be a number")
        if not (piece >= 0.0) or piece == float("inf"):
            raise PiecePriceError(f"part {pid}: piece_price must be zero or more")
        b = bom.get(pid)
        if b is None:
            raise PiecePriceError(f"part {pid}: piece_price needs the part in the BOM (its quantity per motor)")
        if models.is_per_order(b):
            raise PiecePriceError(f"part {pid}: a per-order line takes the price of the whole line in unit_price, not a piece_price")
        qty = max(0, int(b.get("qty_per_motor") or 0))
        stored = stored_price(piece, qty, tooling)
        if stored is None:
            raise PiecePriceError(f"part {pid}: piece_price needs a quantity per motor above 0")
        given = r.get("unit_price")
        if given is not None and str(given).strip() != "":
            try:
                same = abs(float(given) - stored) <= 1e-6 * max(1.0, abs(stored))
            except (ValueError, TypeError):
                same = False
            if not same:
                raise PiecePriceError(f"part {pid}: unit_price {given} disagrees with piece_price {piece}"
                                      + ("" if tooling else f" x {qty} per motor = {stored}") + "; send one of them")
        out.append({**{k: v for k, v in r.items() if k != "piece_price"}, "unit_price": stored})
    return out


def rescale_for_qty(die: str, config: str, old_rows: list, new_rows: list) -> list[dict]:
    """The MOTOR list's quantity per motor of a priced part changed in a BOM save (owner 2026-12-16): the PIECE price is kept and the stored per-motor price
    follows (piece x new quantity), in ONE locked update of ``costs.json``.  Only rows whose quantity really changed from one positive number to another and
    that are not per-order lines on either side; nothing else is touched, so stored data changes only when a row is edited.  A price source that described
    the row moves with it (its piece price is still the same).  Returns ``[{part_id, qty: {old, new}, piece_price, currency, old: {unit_price}, new:
    {unit_price}}]``."""
    from motor_ai_sim.production import models
    before = {str(r.get("part_id")): r for r in old_rows if isinstance(r, dict) and r.get("part_id")}
    moved: dict[str, tuple[int, int]] = {}
    for r in new_rows:
        if not isinstance(r, dict):
            continue
        b = before.get(str(r.get("part_id")))
        if b is None or models.is_per_order(b) or models.is_per_order(r):
            continue
        q0, q1 = max(0, int(b.get("qty_per_motor") or 0)), max(0, int(r.get("qty_per_motor") or 0))
        if q0 > 0 and q1 > 0 and q0 != q1:
            moved[str(r["part_id"])] = (q0, q1)
    if not moved:
        return []
    changes: list[dict] = []

    def put(d):
        changes.clear()
        for row in d.get("rows") or []:
            if not isinstance(row, dict) or str(row.get("part_id")) not in moved:
                continue
            q0, q1 = moved[str(row["part_id"])]
            piece = piece_of(row, q0, False)
            new = stored_price(piece, q1, False)
            if piece is None or new is None or new == row.get("unit_price"):
                continue
            src = source_of_row(row)
            old = row["unit_price"]
            row["unit_price"] = new
            if src:
                row["price_source"] = {**src, "unit_price": new}
            changes.append({"part_id": row["part_id"], "qty": {"old": q0, "new": q1}, "piece_price": piece, "currency": row.get("currency"),
                            "old": {"unit_price": old}, "new": {"unit_price": new}})
    store.mutate_file(die, config, cost_file(False), put)
    return list(changes)


def to_per_order(die: str, config: str, part_id: str, order_qty: int) -> Optional[dict]:
    """A MOTOR-list line becomes a line of the whole ORDER (its part was given a service category, owner 2026-12-22): one per order, and the stored
    per-motor price times the order quantity, so the cost of the order stays what it was.  Returns ``{order_quantity, currency, old: {unit_price},
    new: {unit_price}}`` (prices None when the line has none), or None when there is nothing to change (no such line, or a per-order line already)."""
    from motor_ai_sim.production import models
    turned: list = []

    def put_row(d):
        turned.clear()
        for r in d.get("rows") or []:
            if isinstance(r, dict) and str(r.get("part_id")) == part_id and not models.is_per_order(r):
                r.update({"qty_per_motor": 0, "order_total": 1, "per_order": True, "fixed_qty": 1})
                turned.append(part_id)
    store.mutate_file(die, config, "bom.json", put_row)
    if not turned:
        return None
    qty = max(1, int(order_qty or 0))
    out: dict = {"order_quantity": qty, "currency": None, "old": {"unit_price": None}, "new": {"unit_price": None}}

    def put_price(d):
        for row in d.get("rows") or []:
            if not isinstance(row, dict) or str(row.get("part_id")) != part_id or not isinstance(row.get("unit_price"), (int, float)):
                continue
            src, old = source_of_row(row), row["unit_price"]
            row["unit_price"] = round(float(old) * qty, 6)
            if src:
                row["price_source"] = {**src, "unit_price": row["unit_price"]}
            out.update({"currency": row.get("currency"), "old": {"unit_price": old}, "new": {"unit_price": row["unit_price"]}})
    store.mutate_file(die, config, cost_file(False), put_price)
    return out


def source_of_row(row: dict) -> Optional[dict]:
    """The row's ``price_source`` while it still describes the row (same price and currency), else None."""
    src = row.get("price_source") if isinstance(row, dict) else None
    if not isinstance(src, dict):
        return None
    if src.get("unit_price") != row.get("unit_price") or src.get("currency") != row.get("currency"):
        return None
    return src


def apply_cost_rows(die: str, config: str, tooling: bool, entries: list[dict]) -> list[dict]:
    """Write the priced entries (``{part_id, unit_price (the STORED value), currency, source: {...}, extra: {...}}``) into the cost file in ONE locked update.
    Returns one change per entry: ``{part_id, what: 'price', old: {unit_price, currency}, new: {unit_price, currency, **extra}}``."""
    changes: list[dict] = []

    def put(d):
        rows = d.setdefault("rows", [])
        for e in entries:
            if e.get("unit_price") is None:
                continue
            idx = next((i for i, r in enumerate(rows) if isinstance(r, dict) and r.get("part_id") == e["part_id"]), None)
            old = dict(rows[idx]) if idx is not None else None
            new = {**(old or {}), "part_id": e["part_id"], "unit_price": e["unit_price"], "currency": e["currency"]}
            new.setdefault("note", None)
            src = dict(e.get("source") or {})
            if src:
                new["price_source"] = {**src, "unit_price": e["unit_price"], "currency": e["currency"]}
            else:
                new.pop("price_source", None)
            if idx is None:
                rows.append(new)
            else:
                rows[idx] = new
            changes.append({"part_id": e["part_id"], "what": "price",
                            "old": {"unit_price": (old or {}).get("unit_price"), "currency": (old or {}).get("currency")},
                            "new": {"unit_price": e["unit_price"], "currency": e["currency"], **dict(e.get("extra") or {})}})
    store.mutate_file(die, config, cost_file(tooling), put)
    return changes


def apply_piece_price(die: str, config: str, tooling: bool, items: list[dict], source: dict) -> list[dict]:
    """``items`` = ``[{part_id, piece_price, currency, qty_per_motor}]`` -> the stored value is derived here (piece x quantity per motor, or the piece for the
    tooling list) and written with ``source``.  Items that cannot be converted (no quantity per motor) are not written; the caller lists them before."""
    entries = []
    for it in items:
        stored = stored_price(it["piece_price"], int(it["qty_per_motor"]), tooling)
        if stored is None:
            continue
        entries.append({"part_id": it["part_id"], "unit_price": stored, "currency": it["currency"], "source": source,
                        "extra": {"piece_price": it["piece_price"], "qty_per_motor": it["qty_per_motor"], "basis": "per_piece" if tooling else "per_motor"}})
    return apply_cost_rows(die, config, tooling, entries)
