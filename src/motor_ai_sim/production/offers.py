"""SUPPLIER QUOTES ("offers") of a production (owner 2026-12-15, TASK_oem_category_scope_and_quotes): a factory member limited to part
categories (``scope.py``) enters, per part of his scope, his unit price per quantity break, currency, lead time, MOQ, tooling / NRE, a
validity date, a note and his quotation file.  He sees and edits only HIS quotes; never another supplier's, never our cost rows, order
prices, margin or selling price, and he does not get the orders-and-prices right.

Our side - global admins, the production's owner and the holder of ``orders_prices`` (prices are owner-only: owner 2026-12-15, no engineer
without the right) - sees every quote of a part side by side and copies a chosen break into the part's cost row (``costs_write``) with the
quote as its ``price_source``.  An engineer without the right sees only whether a part is quoted.

Stored in ``offers.json`` of the production, keys named ``offer*`` on purpose: ``access.COMMERCIAL_COST_FIELDS`` strips every ``quote*`` key
from the non-full money views.  Every change is a ``log`` row (who, when, old -> new).  One quote per part and supplier; the supplier is his
COMPANY when the account has a confirmed Directory affiliation (two people of one supplier share their quotes), else his e-mail address."""
from __future__ import annotations

import datetime as _dt
import math
import re
import secrets
from typing import Any, Dict, List, Optional

from motor_ai_sim.production import models, store

FILE = "offers.json"
CURRENCIES = ("CNY", "USD", "EUR")
MAX_BREAKS = 10
NOTE_MAX = 500
#: the fields of a quote the supplier writes
FIELDS = ("breaks", "currency", "lead_time_days", "moq", "tooling_nre", "valid_until", "note")


def supplier_key(email: str) -> str:
    """``company:<id>`` for an account with a confirmed company affiliation in the Directory, else ``email:<address>``."""
    e = str(email or "").strip().lower()
    try:
        from motor_ai_sim.directory import service
        person = service.find_person_by_email(e)
        if person:
            ids = sorted({str(a.get("company_id")) for a in service.list_affiliations()
                          if a.get("person_id") == person.get("id") and a.get("status") == "confirmed" and a.get("company_id")})
            if len(ids) == 1:
                return "company:" + ids[0]
    except Exception:                                           # noqa: BLE001 - no directory: the address identifies him
        pass
    return "email:" + e


def supplier_label(key: str) -> str:
    """What our side reads for a supplier key: the company's name, or the address."""
    kind, _, ident = str(key or "").partition(":")
    if kind == "company":
        try:
            from motor_ai_sim.directory import service
            c = service.get_company(ident) or {}
            return str(c.get("legal_name") or c.get("local_name") or ident)
        except Exception:                                       # noqa: BLE001
            return ident
    return ident


#: upper bounds of the numbers of a quote (a value above is a typo or an attack, never a price)
MAX_QTY, MAX_PRICE, MAX_DAYS = 10_000_000, 1e9, 3650


def _num(v: Any, what: str, *, integer: bool = False, minimum: float = 0.0, strict: bool = False, maximum: float = MAX_PRICE) -> Optional[float]:
    """A finite number in [minimum, maximum] (``strict``: above minimum), or None for empty; ``ValueError`` for NaN, an infinity (also a
    literal like 1e400), -0 where above zero is needed, a bool, text or a value out of range."""
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        raise ValueError("%s: a number" % what)
    try:
        f = float(v)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("%s: a number" % what)
    if not math.isfinite(f):
        raise ValueError("%s: a finite number" % what)
    if integer and f != int(f):
        raise ValueError("%s: a whole number" % what)
    x = int(f) if integer else f
    if x < minimum or (strict and x <= minimum) or x > maximum:
        raise ValueError("%s: %s %g and at most %g" % (what, "above" if strict else "at least", minimum, maximum))
    return 0.0 if x == 0 and not integer else x


def clean(body: Any) -> Dict[str, Any]:
    """The supplier's quote as stored, or ``ValueError`` saying what is wrong."""
    if not isinstance(body, dict):
        raise ValueError("a quote is an object")
    raw = body.get("breaks")
    if not isinstance(raw, list) or not raw or len(raw) > MAX_BREAKS:
        raise ValueError("breaks: 1 to %d rows of {qty, unit_price}" % MAX_BREAKS)
    breaks = []
    for i, b in enumerate(raw):
        if not isinstance(b, dict):
            raise ValueError("breaks[%d]: {qty, unit_price}" % i)
        qty = _num(b.get("qty"), "breaks[%d].qty" % i, integer=True, minimum=1, maximum=MAX_QTY)
        price = _num(b.get("unit_price"), "breaks[%d].unit_price" % i, strict=True)
        if qty is None or price is None:
            raise ValueError("breaks[%d]: qty and unit_price are required" % i)
        breaks.append({"qty": int(qty), "unit_price": round(float(price), 4)})
    qtys = [b["qty"] for b in breaks]
    if qtys != sorted(set(qtys)):
        raise ValueError("breaks: quantities ascending, each once")
    currency = str(body.get("currency") or "").upper()
    if currency not in CURRENCIES:
        raise ValueError("currency: one of %s" % ", ".join(CURRENCIES))
    valid = body.get("valid_until")
    if valid not in (None, ""):
        if not isinstance(valid, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", valid):
            raise ValueError("valid_until: a date YYYY-MM-DD")
        try:
            _dt.date.fromisoformat(valid)
        except ValueError:
            raise ValueError("valid_until: a date YYYY-MM-DD")
    note = body.get("note")
    if note is not None and not isinstance(note, str):
        raise ValueError("note: text")
    note = " ".join("".join(c if c.isprintable() or c == "\n" else " " for c in (note or "")).split(" ")).strip()
    if len(note) > NOTE_MAX:
        raise ValueError("note: at most %d characters" % NOTE_MAX)
    lead = _num(body.get("lead_time_days"), "lead_time_days", integer=True, maximum=MAX_DAYS)
    moq = _num(body.get("moq"), "moq", integer=True, minimum=1, maximum=MAX_QTY)
    nre = _num(body.get("tooling_nre"), "tooling_nre")
    return {"breaks": breaks, "currency": currency, "lead_time_days": None if lead is None else int(lead),
            "moq": None if moq is None else int(moq), "tooling_nre": None if nre is None else round(float(nre), 2),
            "valid_until": valid or None, "note": note}


def state(offer: Optional[dict], today: Optional[str] = None) -> str:
    """``not_quoted`` | ``quoted`` | ``expired`` (a validity date before today)."""
    if not offer:
        return "not_quoted"
    v = offer.get("valid_until")
    t = today or _dt.date.today().isoformat()
    return "expired" if v and str(v) < t else "quoted"


def load(die: str, config: str) -> Dict[str, Any]:
    d = store.load_file(die, config, FILE) or {}
    return {"offers": [o for o in d.get("offers") or [] if isinstance(o, dict)], "log": [x for x in d.get("log") or [] if isinstance(x, dict)]}


def mine(die: str, config: str, key: str) -> List[dict]:
    return [o for o in load(die, config)["offers"] if o.get("supplier_key") == key]


def _log(d: dict, who: str, action: str, offer: dict, old: Optional[dict], new: Optional[dict]) -> None:
    d.setdefault("log", []).append({"at": models._now(), "by": who, "action": action, "offer_id": offer.get("id"),
                                    "part_id": offer.get("part_id"), "supplier_key": offer.get("supplier_key"),
                                    "old": {k: old.get(k) for k in FIELDS} if old else None,
                                    "new": {k: new.get(k) for k in FIELDS} if new else None})


def put(die: str, config: str, part_id: str, key: str, who: str, values: Dict[str, Any]) -> Dict[str, Any]:
    """Create or replace the quote of ``key`` for ``part_id``; returns it.  The change is logged."""
    out: Dict[str, Any] = {}

    def mut(d):
        rows = d.setdefault("offers", [])
        old = next((o for o in rows if isinstance(o, dict) and o.get("part_id") == part_id and o.get("supplier_key") == key), None)
        if old is not None and all(old.get(k) == values.get(k) for k in FIELDS):
            out.update(old)
            return
        now = models._now()
        new = {**(old or {"id": "of_" + secrets.token_hex(6), "part_id": part_id, "supplier_key": key, "created_at": now, "created_by": who}),
               **values, "updated_at": now, "updated_by": who}
        if old is None:
            rows.append(new)
        else:
            rows[rows.index(old)] = new
        _log(d, who, "update" if old else "create", new, old, new)
        out.update(new)

    store.mutate_file(die, config, FILE, mut)
    return out


def delete(die: str, config: str, part_id: str, key: str, who: str) -> bool:
    gone: Dict[str, Any] = {}

    def mut(d):
        rows = d.setdefault("offers", [])
        old = next((o for o in rows if isinstance(o, dict) and o.get("part_id") == part_id and o.get("supplier_key") == key), None)
        if old is not None:
            rows.remove(old)
            _log(d, who, "delete", old, old, None)
            gone["offer"] = old

    store.mutate_file(die, config, FILE, mut)
    return bool(gone)


def set_file(die: str, config: str, part_id: str, key: str, who: str, file_id: str, name: str) -> Optional[dict]:
    out: Dict[str, Any] = {}

    def mut(d):
        for o in d.setdefault("offers", []):
            if isinstance(o, dict) and o.get("part_id") == part_id and o.get("supplier_key") == key:
                before = o.get("file")
                o["file"] = {"file_id": file_id, "name": name}
                d.setdefault("file_ids", []).append(file_id)        # the class register: kept also after a replacement or a delete
                o["updated_at"], o["updated_by"] = models._now(), who
                d.setdefault("log", []).append({"at": o["updated_at"], "by": who, "action": "file", "offer_id": o.get("id"), "part_id": part_id,
                                                "supplier_key": key, "old": before, "new": o["file"]})
                out.update(o)
                return

    store.mutate_file(die, config, FILE, mut)
    return out or None


def quotation_file_ids(die: str, config: str) -> set:
    """Every file ever uploaded as a quotation of this production (current, replaced and of deleted quotes): a class of its own in the
    common file rule (``routes._file_download_allowed``) - served ONLY by the offers routes to its supplier and to the prices right."""
    d = store.load_file(die, config, FILE) or {}
    ids = {str(x) for x in d.get("file_ids") or []}
    for o in d.get("offers") or []:
        if isinstance(o, dict) and isinstance(o.get("file"), dict) and o["file"].get("file_id"):
            ids.add(str(o["file"]["file_id"]))
    for row in d.get("log") or []:
        for k in ("old", "new"):
            v = row.get(k) if isinstance(row, dict) else None
            if isinstance(v, dict) and v.get("file_id"):
                ids.add(str(v["file_id"]))
    return ids


def supplier_view(offer: dict) -> Dict[str, Any]:
    """What the supplier reads of his own quote (no other supplier's key, no log of others)."""
    return {k: offer.get(k) for k in ("id", "part_id", *FIELDS, "file", "updated_at")} | {"state": state(offer)}


def break_for(offer: dict, qty: int) -> Optional[dict]:
    """The break that applies to ``qty`` pieces: the largest break quantity not above it (None below the first)."""
    fit = [b for b in offer.get("breaks") or [] if int(b.get("qty") or 0) <= qty]
    return fit[-1] if fit else None
