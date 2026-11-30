"""The ONE writer of a BOM cost row from a price that comes from a document or an order (owner 2026-11-30).

``costs.json`` (motor list) / ``costs_tooling.json`` (tooling list) hold the BOM's CURRENT price of a part: on the motor list ``unit_price`` is the price of the
line PER MOTOR (piece price x quantity per motor, as ``compute_cost_summary`` adds it once per row), on the tooling list the price of one piece.  Two things
write it from outside the cost sheet: the invoice proposal's confirm and an order's *Apply prices to the BOM*; both go through here, so a price is stored and
converted one way and every such row says where it came from (``price_source``).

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


def piece_of(row: dict, per_motor: int, tooling: bool) -> Optional[float]:
    """The piece price a stored row stands for (the inverse of ``stored_price``); None when it cannot be told (no price, no quantity per motor)."""
    price = row.get("unit_price") if isinstance(row, dict) else None
    if not isinstance(price, (int, float)) or isinstance(price, bool):
        return None
    if tooling:
        return float(price)
    return round(float(price) / per_motor, 6) if per_motor > 0 else None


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
