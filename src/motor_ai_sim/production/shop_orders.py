"""Shop orders: purchases on an outside shop (DigiKey, MISUMI, AliExpress, JLCPCB, ...) recorded so that our orders match the ERP's
(owner 2026-12-17: «наши ордера в аэростаторе должны совпадать с ордерами, которые получила ERP»).  Orders design PR 2.

They live in their OWN file, ``shop_orders.json`` of the production they are created from - never in ``orders.json`` - so no order route,
no send / mail path, no PO draft and no supplier view can reach one: the supplier is a shop NAME, not a Directory company.  They take the
one global series of numbers (``order_numbers``) and carry the shop's own order number.

A record: ``{id, number, kind: "shop", shop, shop_order_number, ordered_on, currency, status, received_on, notes, created_at, created_by,
lines: [{line_id, code, mpn, description, part_id, qty, unit_price}], fees: [{label, amount}], history}``.  ``unit_price`` and the fee
amounts are money: a reader without the order-price view gets the record through ``project()`` without them.  No conversion between
currencies: one order, one currency."""
from __future__ import annotations

import csv
import io
import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Dict, List, Optional

from motor_ai_sim.production import models, store
from motor_ai_sim.production.order_numbers import SHOP_ORDERS_FILE, allocate

FILE = SHOP_ORDERS_FILE
#: the shop orders' own audit: never the production's audit.jsonl (Changes tab, digest, owner report)
AUDIT_FILE = "shop_orders_audit.jsonl"
STATES = ("ordered", "shipped", "partly_received", "received", "cancelled")
CURRENCIES = ("EUR", "USD", "CNY", "GBP", "JPY", "CHF", "RUB")
MAX_LINES = 500
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
#: the money keys of a record: removed for a reader without the order-price view
MONEY_LINE_KEYS = ("unit_price", "line_total")


class ShopOrderError(ValueError):
    def __init__(self, code: str, message: str, status: int = 422):
        super().__init__(message)
        self.code, self.status = code, status


def _text(v: Any, n: int) -> str:
    return " ".join(str(v or "").split())[:n]


def _money(v: Any, what: str) -> float:
    try:
        d = Decimal(str(v).strip().replace(",", "."))
    except (InvalidOperation, ValueError):
        raise ShopOrderError("bad_money", f"{what} must be a number.") from None
    if d < 0 or d > Decimal("100000000"):
        raise ShopOrderError("bad_money", f"{what} must be from 0.")
    return float(round(d, 4))


def _qty(v: Any) -> int:
    try:
        n = int(str(v).strip())
    except (TypeError, ValueError):
        raise ShopOrderError("bad_qty", "A quantity must be a whole number.") from None
    if not 1 <= n <= 10_000_000:
        raise ShopOrderError("bad_qty", "A quantity must be from 1.")
    return n


def _day(v: Any, what: str) -> Optional[str]:
    if v in (None, ""):
        return None
    if not isinstance(v, str) or not _DAY.match(v):
        raise ShopOrderError("bad_date", f"{what} must be a date (YYYY-MM-DD).")
    return v


def _allocations(ln: dict, i: int, qty: int, home: tuple, part_ids: set, check_target) -> tuple:
    """A line's allocations ``[{die, config, part_id, qty}]`` + ``to_stock``; bought = Σ allocations + to_stock, enforced.  A line sent
    without either goes wholly to the production it was bought for (its BOM part when it names one)."""
    raw, stock = ln.get("allocations"), ln.get("to_stock")
    if raw is None and stock in (None, ""):
        return [{"die": home[0], "config": home[1], "part_id": str(ln.get("part_id") or ""), "qty": qty}], 0
    if raw is not None and not isinstance(raw, list):
        raise ShopOrderError("bad_allocation", f"Line {i + 1}: allocations are a list.")
    out, seen = [], set()
    for a in raw or []:
        if not isinstance(a, dict):
            raise ShopOrderError("bad_allocation", f"Line {i + 1}: an allocation is an object.")
        die, config = str(a.get("die") or ""), str(a.get("config") or "")
        n = int(str(a.get("qty") or 0)) if str(a.get("qty") or "0").strip().isdigit() else -1
        if not die or not config or n < 1:
            raise ShopOrderError("bad_allocation", f"Line {i + 1}: an allocation needs a production and a quantity from 1.")
        pid = str(a.get("part_id") or "")
        if (die, config) == home:
            if pid and pid not in part_ids:
                raise ShopOrderError("unknown_part", f"Line {i + 1}: the allocation names a part this production does not have.")
        else:
            check_target(die, config, pid)                  # another production: it exists, the caller may order there, the part is its own
        key = (die, config, pid)
        if key in seen:
            raise ShopOrderError("bad_allocation", f"Line {i + 1}: the same production and part twice.")
        seen.add(key)
        out.append({"die": die, "config": config, "part_id": pid, "qty": n})
    s = str(stock if stock is not None else "0").strip() or "0"
    if not s.isdigit():
        raise ShopOrderError("bad_allocation", f"Line {i + 1}: the quantity to stock is a whole number from 0.")
    to_stock = int(s)
    if sum(a["qty"] for a in out) + to_stock != qty:
        raise ShopOrderError("allocation_mismatch", f"Line {i + 1}: bought {qty}, but allocated {sum(a['qty'] for a in out)} + to stock {to_stock}.")
    return out, to_stock


def validate(body: Any, part_ids: set, old: Optional[dict] = None, home: tuple = ("", ""), check_target=None) -> Dict[str, Any]:
    """The stored fields of a shop order from a request body (create, or edit over ``old``).  ``home`` = the (die, config) it is stored in;
    ``check_target(die, config, part_id)`` vets an allocation to ANOTHER production (raises ``ShopOrderError``)."""
    if not isinstance(body, dict):
        raise ShopOrderError("bad_body", "A shop order is a JSON object.")
    old = old or {}
    shop = _text(body.get("shop", old.get("shop")), 80)
    if not shop:
        raise ShopOrderError("shop_required", "Name the shop (e.g. DigiKey).")
    currency = str(body.get("currency", old.get("currency")) or "").upper()
    if currency not in CURRENCIES:
        raise ShopOrderError("bad_currency", "The currency must be one of %s." % ", ".join(CURRENCIES))
    status = str(body.get("status", old.get("status")) or "ordered")
    if status not in STATES:
        raise ShopOrderError("bad_status", "The state must be one of %s." % ", ".join(STATES))
    raw_lines = body.get("lines", old.get("lines"))
    if not isinstance(raw_lines, list) or not raw_lines:
        raise ShopOrderError("lines_required", "A shop order needs at least one line.")
    if len(raw_lines) > MAX_LINES:
        raise ShopOrderError("too_many_lines", f"At most {MAX_LINES} lines.")
    old_ids = {str(ln.get("line_id")) for ln in old.get("lines") or [] if isinstance(ln, dict)}
    lines = []
    for i, ln in enumerate(raw_lines):
        if not isinstance(ln, dict):
            raise ShopOrderError("bad_line", f"Line {i + 1} is not an object.")
        code, desc = _text(ln.get("code"), 80), _text(ln.get("description"), 300)
        if not code and not desc:
            raise ShopOrderError("bad_line", f"Line {i + 1} needs a shop code or a description.")
        pid = str(ln.get("part_id") or "")
        if pid and pid not in part_ids:
            raise ShopOrderError("unknown_part", f"Line {i + 1} names a part this production does not have.")
        lid = str(ln.get("line_id") or "")
        qty = _qty(ln.get("qty"))
        allocs, to_stock = _allocations(ln, i, qty, home, part_ids, check_target or _no_other_production)
        lines.append({"line_id": lid if lid in old_ids else models._new_id("sl"), "code": code, "mpn": _text(ln.get("mpn"), 80),
                      "description": desc, "part_id": pid, "qty": qty, "unit_price": _money(ln.get("unit_price", 0), f"Line {i + 1}'s unit price"),
                      "allocations": allocs, "to_stock": to_stock,
                      # the shop's own extended price of the line, when it differs from qty x unit (discount tiers); None = qty x unit
                      "line_total": None if ln.get("line_total") in (None, "") else _money(ln.get("line_total"), f"Line {i + 1}'s line total")})
    fees = []
    for f in body.get("fees", old.get("fees")) or []:
        if not isinstance(f, dict):
            raise ShopOrderError("bad_fee", "A fee is an object {label, amount}.")
        label = _text(f.get("label"), 80) or "Shipping"
        fees.append({"label": label, "amount": _money(f.get("amount"), f"The fee '{label}'")})
    if len(fees) > 20:
        raise ShopOrderError("bad_fee", "At most 20 fees.")
    return {"shop": shop, "shop_order_number": _text(body.get("shop_order_number", old.get("shop_order_number")), 80),
            "ordered_on": _day(body.get("ordered_on", old.get("ordered_on")), "The order date"),
            "received_on": _day(body.get("received_on", old.get("received_on")), "The received date"),
            "currency": currency, "status": status, "notes": str(body.get("notes", old.get("notes")) or "")[:2000], "lines": lines, "fees": fees}


def _no_other_production(die: str, config: str, part_id: str) -> None:
    raise ShopOrderError("bad_allocation", "An allocation to another production is not allowed here.")


def _cents(v: Decimal) -> int:
    """Cents, rounded half UP as a shop rounds (Decimal's default would be half even)."""
    return int((Decimal(v) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def line_cents(ln: dict) -> int:
    """ONE rule everywhere (review of #1216): a line costs its EXTENDED price in cents - the shop's own line total when the person entered
    it (``line_total``: discount tiers make it differ from qty x unit), else qty x unit price rounded half up per line, as a shop does."""
    if ln.get("line_total") not in (None, ""):
        return _cents(Decimal(str(ln["line_total"])))
    return _cents(Decimal(int(ln.get("qty") or 0)) * Decimal(str(ln.get("unit_price") or 0)))


def fee_cents(o: dict) -> int:
    return sum(_cents(Decimal(str(f.get("amount") or 0))) for f in o.get("fees") or [])


def _split(total_c: int, weights: List[int]) -> List[int]:
    """``total_c`` split by ``weights`` in whole cents; the remainder goes to the largest weight (the first of equals)."""
    W = sum(weights)
    if not weights:
        return []
    if W <= 0:
        out = [0] * len(weights)
        out[0] = total_c
        return out
    out = [(total_c * w) // W for w in weights]
    big = max(range(len(weights)), key=lambda k: (weights[k], -k))
    out[big] += total_c - sum(out)
    return out


def landed(o: dict) -> List[Dict[str, Any]]:
    """Where the money of a shop order goes: one bucket per allocation and per line's stock part, in cents.  Each line's ``line_cents`` is
    split over its buckets by quantity (remainder on the largest), so Σ buckets of a line = that line's cents exactly; the fees are spread
    over all buckets by goods value (by quantity when the goods are all free), remainder on the largest.  So Σ landed = ``total()`` to the
    cent, and Σ goods = Σ the shop's line totals."""
    buckets: List[Dict[str, Any]] = []
    for ln in o.get("lines") or []:
        allocs = ln.get("allocations")
        if allocs is None:                                  # a line stored before allocations: all of it to its production
            allocs = [{"die": "", "config": "", "part_id": ln.get("part_id") or "", "qty": ln.get("qty")}]
        mine = [{"line_id": ln.get("line_id"), "kind": "production", "die": a.get("die"), "config": a.get("config"),
                 "part_id": a.get("part_id") or "", "qty": int(a.get("qty") or 0)} for a in allocs]
        if int(ln.get("to_stock") or 0):
            mine.append({"line_id": ln.get("line_id"), "kind": "stock", "code": ln.get("code"), "mpn": ln.get("mpn"),
                         "description": ln.get("description"), "part_id": ln.get("part_id") or "", "qty": int(ln["to_stock"])})
        for bk, g in zip(mine, _split(line_cents(ln), [bk["qty"] for bk in mine])):
            bk["goods_cents"] = g
        buckets.extend(mine)
    goods_c = [bk["goods_cents"] for bk in buckets]
    shares = _split(fee_cents(o), goods_c if sum(goods_c) > 0 else [bk["qty"] for bk in buckets])
    out = []
    for bk, f in zip(buckets, shares):
        out.append({**bk, "fee_cents": f, "landed_cents": bk["goods_cents"] + f, "currency": o.get("currency")})
    return out


def total(o: dict) -> float:
    """The purchase to the cent: Σ line cents (the shop's extended prices) + Σ fee cents - what the ERP shows.  The Orders list, the audit
    and the landed costs all use this one rule."""
    return (sum(line_cents(ln) for ln in o.get("lines") or []) + fee_cents(o)) / 100


def append_audit(die: str, config: str, entry: dict) -> None:
    import json
    from motor_ai_sim import json_store
    p = store.path_for(die, config) / AUDIT_FILE
    p.parent.mkdir(parents=True, exist_ok=True)
    with json_store.lock_for(p):
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


def list_for(die: str, config: str) -> List[dict]:
    return [o for o in (store.load_file(die, config, FILE) or {}).get("orders", []) if isinstance(o, dict)]


def get(die: str, config: str, order_id: str) -> Optional[dict]:
    return next((o for o in list_for(die, config) if o.get("id") == order_id), None)


def create(die: str, config: str, who: str, body: Any, part_ids: set, check_target=None) -> dict:
    v = validate(body, part_ids, home=(die, config), check_target=check_target)
    o = {"id": models._new_id("shp"), "number": "", "kind": "shop", **v, "created_at": models._now(), "created_by": who,
         "history": [{"status": v["status"], "at": models._now(), "by": who}]}

    def put(d):
        o["number"] = allocate()
        d.setdefault("orders", []).append(o)
        return d
    store.mutate_file(die, config, FILE, put)
    return o


def update(die: str, config: str, order_id: str, who: str, body: Any, part_ids: set, check_target=None) -> dict:
    got: Dict[str, Any] = {}

    def put(d):
        for o in d.get("orders", []) or []:
            if isinstance(o, dict) and o.get("id") == order_id:
                v = validate(body, part_ids, o, home=(die, config), check_target=check_target)
                if v["status"] != o.get("status"):
                    o.setdefault("history", []).append({"status": v["status"], "at": models._now(), "by": who})
                o.update(v, updated_at=models._now(), updated_by=who)
                got["o"] = dict(o)
        return d
    store.mutate_file(die, config, FILE, put)
    if "o" not in got:
        raise ShopOrderError("not_found", "No such shop order.", 404)
    return got["o"]


def allocated_to(die: str, config: str) -> List[Dict[str, Any]]:
    """Every allocation of any production's shop orders to ``die/config``, with its landed cost (cents, the order's currency): what this
    production's cost counts from shop purchases.  A cancelled order counts nothing."""
    out = []
    for f in _shop_files():
        doc = store._read_json(f, default={}) or {}
        for o in doc.get("orders", []) or []:
            if not isinstance(o, dict) or o.get("status") == "cancelled":
                continue
            for b in landed(o):
                if b["kind"] == "production" and b.get("die") == die and b.get("config") == config:
                    out.append({**b, "order_id": o.get("id"), "number": o.get("number"), "shop": o.get("shop")})
    return out


def covering(die: str, config: str) -> Dict[str, List[Dict[str, Any]]]:
    """``{part_id: [{number, shop, status, ordered_on, received_on, qty}]}``: the shop orders that bought a part of
    ``die/config``, one entry per order, oldest first.  No money.  Pieces for stock or for another production are not in it, a cancelled order
    counts nothing."""
    out: Dict[str, Dict[str, Dict[str, Any]]] = {}
    own = store.path_for(die, config) / FILE
    for f in _shop_files():
        home = f == own
        for o in (store._read_json(f, default={}) or {}).get("orders", []) or []:
            if not isinstance(o, dict) or o.get("status") == "cancelled":
                continue
            for ln in o.get("lines") or []:
                allocs = ln.get("allocations")
                if allocs is None:                          # a line stored before allocations: all of it to its production
                    allocs = [{"die": die, "config": config, "qty": ln.get("qty")}] if home else []
                for a in allocs:
                    if a.get("die") != die or a.get("config") != config:
                        continue
                    # the BOM part chosen on the line after its pieces were allocated: the line names it
                    pid = str(a.get("part_id") or (ln.get("part_id") if home else "") or "")
                    if not pid:
                        continue
                    e = out.setdefault(pid, {}).setdefault(str(o.get("id")), {
                        "number": o.get("number"), "shop": o.get("shop"), "status": o.get("status"), "ordered_on": o.get("ordered_on"),
                        "received_on": o.get("received_on"), "qty": 0})
                    e["qty"] += int(a.get("qty") or 0)
    return {pid: sorted(es.values(), key=lambda e: (str(e["ordered_on"] or ""), str(e["number"] or ""))) for pid, es in out.items()}


def _shop_files():
    root = store.production_root()
    return sorted(root.glob(f"*/*/{FILE}")) if root.is_dir() else []


def project(o: dict, money: bool) -> dict:
    """A shop order as a reader gets it: with ``total`` when ``money``; without any price or fee amount otherwise."""
    out = {**o, "lines": [dict(ln) for ln in o.get("lines") or []], "fees": [dict(f) for f in o.get("fees") or []]}
    if money:
        out["total"] = total(o)
        out["landed"] = landed(o)
    else:
        for ln in out["lines"]:
            for k in MONEY_LINE_KEYS:
                ln.pop(k, None)
        for f in out["fees"]:
            f.pop("amount", None)
    return out


# ── import: paste / CSV of lines ─────────────────────────────────────────────

_HEADERS = {
    "code": ("digi-key part number", "digikey part number", "dk part number", "part number", "code", "sku", "item", "shop code", "product code"),
    "mpn": ("manufacturer part number", "mfr part number", "mpn", "manufacturer pn", "mfr #"),
    "description": ("description", "product description", "name", "title"),
    "qty": ("quantity", "qty", "quantity ordered", "ordered quantity", "qty ordered"),
    "unit_price": ("unit price", "price", "unit price (usd)", "unit price (eur)", "unit price usd", "unit price eur", "price each"),
}


def parse_lines(text: str) -> Dict[str, Any]:
    """Lines from a pasted table or a CSV (tab, comma or semicolon separated).  With a header row (a DigiKey order export has one: Digi-Key
    Part Number, Manufacturer Part Number, Description, Quantity, Unit Price) the columns are found by name; without one the order is
    code, description, quantity, unit price.  Nothing is written; rows that cannot be read are listed with the reason."""
    text = str(text or "").strip()
    if not text:
        return {"lines": [], "skipped": []}
    if len(text) > 500_000:
        raise ShopOrderError("too_large", "The pasted text is too large.")
    sample = text.splitlines()[0]
    delim = "\t" if "\t" in sample else (";" if sample.count(";") > sample.count(",") else ",")
    rows = [r for r in csv.reader(io.StringIO(text), delimiter=delim) if any(c.strip() for c in r)]
    head = [c.strip().lower().lstrip("﻿") for c in rows[0]]
    cols: Dict[str, int] = {}
    for key, names in _HEADERS.items():
        idx = next((i for i, h in enumerate(head) if h in names), None)
        if idx is not None:
            cols[key] = idx
    if "qty" in cols and ("code" in cols or "description" in cols):
        body = rows[1:]
    else:
        cols, body = {"code": 0, "description": 1, "qty": 2, "unit_price": 3}, rows
    lines, skipped, no_price = [], [], 0
    for n, r in enumerate(body, start=2 if body is not rows else 1):
        cell = lambda k: (r[cols[k]].strip() if k in cols and cols[k] < len(r) else "")  # noqa: E731
        price = price_text(cell("unit_price"))
        try:
            line = {"code": _text(cell("code"), 80), "mpn": _text(cell("mpn"), 80), "description": _text(cell("description"), 300),
                    "qty": _qty(qty_text(cell("qty")) or "x"), "unit_price": _money(price or 0, "The unit price")}
        except ShopOrderError as e:
            skipped.append({"row": n, "reason": str(e)})
            continue
        if not line["code"] and not line["description"]:
            skipped.append({"row": n, "reason": "no code and no description"})
            continue
        lines.append(line)
        no_price += 0 if price else 1
        if len(lines) >= MAX_LINES:
            break
    # no_price: lines read without a price (no price column, or an empty cell): they would be saved at 0 - the page says so
    return {"lines": lines, "skipped": skipped, "no_price": no_price}


def qty_text(raw: str) -> str:
    """A quantity cell as a plain whole number: spaces and a unit word dropped ("10 pcs"), three digits after a separator are thousands ("1,000" -> "1000"),
    zero decimals are none ("10.00" -> "10").  A fraction, a minus sign or a second number is no quantity: "" (the row is listed with the reason)."""
    m = re.fullmatch(r"(\d{1,3}(?:[.,]\d{3})+|\d+)(?:[.,]0{1,2})?(?:[^\d.,-]\D*)?", re.sub(r"\s", "", str(raw or "")))
    return re.sub(r"[.,]", "", m.group(1)) if m else ""


def price_text(raw: str) -> str:
    """A price cell as a plain decimal: currency signs and spaces dropped; with both separators the LAST one is the decimal one
    ("1,234.56" and "1.234,56" -> "1234.56"); one kind repeated is a thousands separator ("1,234,567"); a single one is the decimal one."""
    s = re.sub(r"[^\d.,-]", "", str(raw or ""))
    if not s:
        return ""
    if "," in s and "." in s:
        dec = "," if s.rfind(",") > s.rfind(".") else "."
        s = s.replace("." if dec == "," else ",", "").replace(dec, ".")
    elif s.count(",") > 1 or s.count(".") > 1:
        s = s.replace(",", "").replace(".", "")
    else:
        s = s.replace(",", ".")
    return s
