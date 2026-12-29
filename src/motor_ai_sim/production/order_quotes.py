"""The supplier SUBMITS his prices for an order, and only then do they become the order's Unit prices (owner 2026-12-16).

The owner's final answer (it replaces his earlier "at once" / "a mail per change"): «не надо каждое изменение цен слать письмо / изменения
вступают в силу когда ордер resubmit и тогда письмо», and the supplier is the one who presses it.  So:

* his quotes are his DRAFT: saving or changing one writes nothing into an order and sends nothing;
* per order of his company he presses "Submit prices" (later "Submit again"): his current quote of every line goes into the order in one
  step (:func:`submit`), every change a history row and an audit row, a replaced typed / invoice / earlier price kept visible as "was X
  (source)" until dismissed; ONE mail to our side lists every line old -> new;
* he sees which of his prices are not submitted yet and what he submitted last; our side sees only submitted prices;
* an empty line takes his price at any status (Q1); a quote given before the part changed is marked, its price applies (Q4).

Which quote: the quote of the order's supplier company for that part (``company:<id>``, or a quote of a member whose supplier company it is,
``scope.member_company``), the newest if there are several; its break for the line's TOTAL quantity (``offers.break_for``); its currency.
An expired quote, a quantity below its first break or an unknown currency gives no price for that line (he is told before he submits).

A re-submit never brings an unchanged old quote back over a price we set later: a line whose price we typed (or took from an invoice) AFTER
his last submit of that line keeps ours unless his quote for that part changed since that submit.

Stored: the order prices in ``order_prices.json`` (``source: "quote"``, ``offer_id``, ``qty_break``, ``quoted_at``, ``breaks`` of the quote
submitted); what he submitted per order in ``quote_submits.json`` (when, who, every line, the mail result).  The order is a placed one, so
its new prices go into the BOM too (``order_bom``, owner 2026-12-22): written by the server, never part of an answer to him."""
from __future__ import annotations

import json
import logging
import time
from email.message import EmailMessage
from typing import Any, Callable, Dict, Iterable, List, Optional

from motor_ai_sim.production import models, offers, order as O, order_bom, order_flow as F, scope, store

log = logging.getLogger(__name__)

SUBMITS_FILE = "quote_submits.json"
#: the patch keys of a part edit that make an earlier quote "given before the part changed" (Q4)
CHANGE_KEYS = ("name", "revision", "drawing_files", "optional_step", "number", "part_number")


# ── which quote, which price ──────────────────────────────────────────────────────────────────────────────────────────────

def supplier_keys(production: dict, company: str) -> set:
    """The quote keys that speak for a supplier company: the company itself and every factory member whose supplier company it is."""
    keys = {"company:%s" % company} if company else set()
    for m in (production or {}).get("members") or []:
        if isinstance(m, dict) and m.get("role") == "oem":
            em = str(m.get("email") or "").strip().lower()
            if em and company and scope.member_company(em, production) == company:
                keys.add("email:%s" % em)
    return keys


def quote_for(all_offers: Iterable[dict], keys: set, part_id: str) -> Optional[dict]:
    """The newest quote of these keys for this part."""
    mine = [o for o in all_offers if isinstance(o, dict) and o.get("part_id") == part_id and o.get("supplier_key") in keys]
    return max(mine, key=lambda o: str(o.get("updated_at") or "")) if mine else None


def price_of(quote: Optional[dict], qty: int, today: Optional[str] = None) -> tuple:
    """``({unit_price, currency, qty_break}, None)`` of a valid quote for ``qty`` pieces, or ``(None, reason)``: ``no_quote`` | ``expired`` |
    ``below_break`` | ``currency``."""
    if not quote:
        return None, "no_quote"
    if offers.state(quote, today) != "quoted":
        return None, "expired"
    brk = offers.break_for(quote, int(qty or 0))
    if brk is None:
        return None, "below_break"
    currency = str(quote.get("currency") or "").upper()
    price = float(brk.get("unit_price") or 0)
    if currency not in models.CURRENCIES or not 0 < price < 1e9:
        return None, "currency"
    return {"unit_price": price, "currency": currency, "qty_break": int(brk.get("qty") or 0)}, None


def fingerprint(quote: Optional[dict]) -> str:
    """What a quote says (breaks, currency, lead time, MOQ, tooling, validity, note): "his quote changed" means this changed - never the time
    alone (times are kept to the second, two saves can share one)."""
    return json.dumps({k: (quote or {}).get(k) for k in offers.FIELDS}, sort_keys=True, default=str) if quote else ""


def _name(line: dict) -> str:
    n = line.get("name") or {}
    return str((n.get("en") or n.get("zh")) if isinstance(n, dict) else n or line.get("part_id"))


def last_submit(die: str, config: str, order_id: str) -> Dict[str, Any]:
    return dict(((store.load_file(die, config, SUBMITS_FILE) or {}).get("orders") or {}).get(order_id) or {})


def lines_now(die: str, config: str, production: dict, order: dict, today: Optional[str] = None) -> List[Dict[str, Any]]:
    """Per line of the order: his price NOW (``now`` or ``reason``), what he submitted last for it (``submitted``) and whether it differs
    (``pending``).  His own numbers only - never a price of ours."""
    today = today or time.strftime("%Y-%m-%d", time.gmtime())
    keys = supplier_keys(production, str((order.get("supplier") or {}).get("id") or ""))
    all_offers = offers.load(die, config)["offers"]
    sub = (last_submit(die, config, order["id"]).get("lines") or {})
    out = []
    for ln in order.get("lines") or []:
        q = quote_for(all_offers, keys, str(ln.get("part_id")))
        now, why = price_of(q, int(ln.get("qty") or 0), today)
        was = sub.get(ln["part_id"])
        pending = bool(now) and not (was and was.get("unit_price") == now["unit_price"] and was.get("currency") == now["currency"]
                                     and was.get("fp") == fingerprint(q))
        out.append({"part_id": ln["part_id"], "now": now, "reason": why, "quote": q,
                    "submitted": ({k: was.get(k) for k in ("unit_price", "currency", "qty_break")} if was else None), "pending": pending})
    return out


# ── the submit ────────────────────────────────────────────────────────────────────────────────────────────────────────────

class SubmitError(Exception):
    def __init__(self, code: str, message: str, status: int = 422):
        super().__init__(message)
        self.code, self.status = code, status


def submit(die: str, config: str, production: dict, order: dict, who: str) -> Dict[str, Any]:
    """His current quotes into this ONE order's prices, one mail to our side.  Returns ``{changes, kept, without, mail}``: the lines changed
    (old with its source -> new), the lines that kept a price we set after his last submit, the lines he has no price for (with the reason)."""
    if order.get("status") not in scope.SUPPLIER_ORDER_STATES:
        raise SubmitError("not_placed", "Only an order placed with you takes your prices.", status=409)
    rows = lines_now(die, config, production, order)
    if not any(r["now"] for r in rows):
        raise SubmitError("no_price", "None of the lines has a valid price of yours yet.")
    prev = last_submit(die, config, order["id"])
    prev_at, prev_lines = str(prev.get("at") or ""), prev.get("lines") or {}
    prices = F.prices_of(die, config, order["id"])
    stamp = models._now()
    names = {ln["part_id"]: _name(ln) for ln in order.get("lines") or []}
    plan: Dict[str, dict] = {}
    changes, kept, without, submitted = [], [], [], {}
    for r in rows:
        pid, now, q = r["part_id"], r["now"], r["quote"]
        if now is None:
            without.append({"part_id": pid, "name": names.get(pid), "reason": r["reason"]})
            continue
        submitted[pid] = {**now, "offer_id": q.get("id"), "quoted_at": q.get("updated_at"), "breaks": q.get("breaks") or [], "fp": fingerprint(q)}
        old = prices.get(pid) or {}
        mine_before = prev_lines.get(pid)
        if old and old.get("source") != "quote" and prev_at and str(old.get("at") or "") >= prev_at and mine_before \
                and mine_before.get("fp") == fingerprint(q):
            kept.append({"part_id": pid, "name": names.get(pid), "ours": {"unit_price": old.get("unit_price"), "currency": old.get("currency"),
                                                                          "source": old.get("source") or "typed"}})
            continue                                              # we set this price after his last submit and his quote did not change
        if old.get("source") == "quote" and old.get("unit_price") == now["unit_price"] and old.get("currency") == now["currency"] \
                and old.get("offer_id") == q.get("id") and mine_before and mine_before.get("fp") == fingerprint(q):
            continue                                              # the same submitted price again
        was = {"unit_price": old.get("unit_price"), "currency": old.get("currency"), "source": old.get("source") or "typed"} if old else None
        entry = {"at": stamp, "by": who, "old": was, "new": {"unit_price": now["unit_price"], "currency": now["currency"]}, "source": "quote",
                 "reason": "submitted by the supplier (%s pcs break)" % now["qty_break"]}
        replaced = old.get("replaced") if old.get("source") == "quote" else (dict(was, at=old.get("at")) if was else None)
        plan[pid] = {"unit_price": now["unit_price"], "currency": now["currency"], "source": "quote", "offer_id": q.get("id"),
                     "qty_break": now["qty_break"], "quoted_at": q.get("updated_at"), "breaks": q.get("breaks") or [], "doc_id": None,
                     "by": who, "at": stamp, "history": [*(old.get("history") or []), entry], **({"replaced": replaced} if replaced else {})}
        if not (was and was["unit_price"] == now["unit_price"] and was["currency"] == now["currency"]):
            changes.append({"part_id": pid, "name": names.get(pid), "old": was, "new": now})
    if plan:
        def put(d):
            d.setdefault("orders", {}).setdefault(order["id"], {}).update(plan)
        store.mutate_file(die, config, F.PRICES_FILE, put)
    mail = _mail(die, config, production, order, who, changes, kept, without)
    record = {"at": stamp, "by": who, "lines": submitted, "changes": len(changes), "mail": mail}

    def put_submit(d):
        d.setdefault("orders", {})[order["id"]] = record
    store.mutate_file(die, config, SUBMITS_FILE, put_submit)
    order_bom.link_order(die, config, order, list(submitted), who, "quote")
    return {"changes": changes, "kept": kept, "without": without, "mail": mail, "at": stamp}


def apply_file(die: str, config: str, production: dict, order: dict, rec: dict, picks: Dict[str, dict], who: str) -> Dict[str, Any]:
    """OUR person enters the supplier's prices read from his file into this order (only with ``quote_import.OUR_UPLOAD_NEXT == "ours"``):
    each ticked line at its break for the line's quantity, a history row "entered by us from the supplier's file", the "was X (source)" note
    where a price was replaced, ONE mail to our side.  The supplier's own quotes are not touched."""
    if order.get("status") not in scope.SUPPLIER_ORDER_STATES:
        raise SubmitError("not_placed", "Only a placed order takes the supplier's prices.", status=409)
    names = {ln["part_id"]: _name(ln) for ln in order.get("lines") or []}
    qty = {ln["part_id"]: int(ln.get("qty") or 0) for ln in order.get("lines") or []}
    prices = F.prices_of(die, config, order["id"])
    stamp = models._now()
    plan: Dict[str, dict] = {}
    changes, without = [], []
    for pid, values in picks.items():
        now, why = price_of(values, qty.get(pid, 0))
        if now is None:
            without.append({"part_id": pid, "name": names.get(pid), "reason": why})
            continue
        old = prices.get(pid) or {}
        was = {"unit_price": old.get("unit_price"), "currency": old.get("currency"), "source": old.get("source") or "typed"} if old else None
        entry = {"at": stamp, "by": who, "old": was, "new": {"unit_price": now["unit_price"], "currency": now["currency"]}, "source": "supplier_file",
                 "reason": "entered by us from the supplier's file (%s pcs break)" % now["qty_break"]}
        replaced = old.get("replaced") if old.get("source") in ("quote", "supplier_file") else (dict(was, at=old.get("at")) if was else None)
        plan[pid] = {"unit_price": now["unit_price"], "currency": now["currency"], "source": "supplier_file", "import_id": rec["id"],
                     "qty_break": now["qty_break"], "breaks": values.get("breaks") or [], "doc_id": None, "by": who, "at": stamp,
                     "history": [*(old.get("history") or []), entry], **({"replaced": replaced} if replaced else {})}
        if not (was and was["unit_price"] == now["unit_price"] and was["currency"] == now["currency"]):
            changes.append({"part_id": pid, "name": names.get(pid), "old": was, "new": now})
    if not plan:
        raise SubmitError("no_price", "None of the ticked lines has a valid price for its quantity.")

    def put(d):
        d.setdefault("orders", {}).setdefault(order["id"], {}).update(plan)
    store.mutate_file(die, config, F.PRICES_FILE, put)
    order_bom.link_order(die, config, order, list(plan), who, "supplier_file")
    mail = _mail(die, config, production, order, who, changes, [], without, by_us=True)
    return {"changes": changes, "without": without, "mail": mail, "at": stamp}


def dismiss_replaced(die: str, config: str, order_id: str, part_id: str) -> bool:
    """Take the "was X (invoice)" note off a line (the price and its history stay)."""
    done = {}

    def put(d):
        rec = ((d.get("orders") or {}).get(order_id) or {}).get(part_id)
        if isinstance(rec, dict) and rec.pop("replaced", None) is not None:
            done["ok"] = True
    store.mutate_file(die, config, F.PRICES_FILE, put)
    return bool(done)


# ── the mail to our side ──────────────────────────────────────────────────────────────────────────────────────────────────

def _send_default(msg: EmailMessage) -> str:
    from motor_ai_sim import auth_email
    if not auth_email.smtp_configured():
        return "not_configured"
    try:
        auth_email.deliver(msg)
        return "sent"
    except Exception as exc:                                       # noqa: BLE001 - the answer is the status, the reason goes to the log
        log.warning("supplier prices mail failed: %s: %s", type(exc).__name__, str(exc)[:160])
        return "failed"


#: the one place this mail leaves the module; tests replace it
SEND: Callable[[EmailMessage], str] = _send_default


def recipients(production: dict) -> List[str]:
    """Our side who see order prices: the global admins (the owner asked to be told; an admin sees every order price already, member or not),
    the production's owners and every other non-factory member who passes the price right (``access.can_order_and_price``).  Never a factory
    member, never an agent account, never a disabled one."""
    from motor_ai_sim import auth, users
    from motor_ai_sim.production import access
    out: List[str] = []
    allow = {str(x).strip().lower() for x in (getattr(auth, "_ADMIN_EMAILS", set()) or set())}
    stored = {u["email"]: u for u in users.list_users()}
    for em in sorted(set(stored) | allow):
        u = stored.get(em) or {}
        if em and (u.get("role") == "admin" or em in allow) and u.get("kind") != "agent" and not u.get("disabled") and auth.principal_is_admin(em):
            out.append(em)
    for m in (production or {}).get("members") or []:
        if not isinstance(m, dict) or m.get("role") == "oem":
            continue
        em = str(m.get("email") or "").strip().lower()
        if not em or em in out or users.is_agent(em):
            continue
        rec = users.get_user(em) or {}
        if access.can_order_and_price({"email": em, "role": rec.get("role") or ""}, production):
            out.append(em)
    return out


def _money(p: Optional[dict]) -> str:
    return "%s %s" % (("%.4f" % float(p["unit_price"])).rstrip("0").rstrip("."), p.get("currency") or "") if p and p.get("unit_price") is not None else "-"


def mail_text(die: str, config: str, production: dict, order: dict, who: str, changes: list, kept: list, without: list,
              by_us: bool = False) -> tuple:
    from motor_ai_sim import auth_email
    from motor_ai_sim import return_path as RP
    number = order.get("number") or order["id"][-8:]
    subject = ("Supplier prices entered from his file: order %s - %s / %s" if by_us else "Supplier prices submitted: order %s - %s / %s") % (number, die, config)
    lines = ["- %s: %s -> %s (%s pcs break)" % (c["name"], ("%s (%s)" % (_money(c["old"]), c["old"]["source"])) if c.get("old") else "no price",
                                               _money(c["new"]), c["new"]["qty_break"]) for c in changes]
    keep = ["- %s: kept %s (%s, set after his last submit; his quote is unchanged)" % (k["name"], _money(k["ours"]), k["ours"]["source"]) for k in kept]
    none = ["- %s: no price (%s)" % (w["name"], w["reason"].replace("_", " ")) for w in without]
    link = RP.production_path(die, config, "orders")
    head = ("%s entered the supplier's prices from his quotation file into order %s (%s, %s / %s)." if by_us
            else "%s submitted his prices for order %s (%s, %s / %s).") % (who, number, order.get("status"), die, config)
    body = ("%s\n\n%s%s%s\n\n%s\n\nThe old prices stay in each line's history. Only the "
            "production's owners, the holders of the price right and the admins get this mail.") % (
        head,
        ("Prices that changed:\n" + "\n".join(lines)) if lines else "No price changed.",
        ("\n\nKept:\n" + "\n".join(keep)) if keep else "", ("\n\nWithout a price:\n" + "\n".join(none)) if none else "",
        ("Open the order: %s%s" % (auth_email.app_url(), link)) if link else "")
    return subject, body


def _mail(die: str, config: str, production: dict, order: dict, who: str, changes: list, kept: list, without: list,
          by_us: bool = False) -> Dict[str, Any]:
    """One mail, sent in the submit step.  A refused mail does not undo the submit: the result is stored with it and the order shows it."""
    from motor_ai_sim import auth_email
    to = recipients(production)
    if not to:
        return {"result": "no_recipient", "to": []}
    subject, body = mail_text(die, config, production, order, who, changes, kept, without, by_us)
    from motor_ai_sim.digest import notices
    if notices.enabled():
        for email in to:
            notices.enqueue(email, "price-change", subject, body, group=f"production:{die}/{config}",
                            identity=f"price:{order.get('id')}:{subject}:{body}",
                            valid={"production": f"{die}/{config}", "price_right": True, "order_id": order.get("id")})
        return {"result": "queued", "to": to}
    msg = EmailMessage()
    msg["From"] = auth_email.mail_from()
    msg["To"] = ", ".join(to)
    msg["Subject"] = subject
    msg.set_content(body)
    return {"result": SEND(msg), "to": to}


# ── "quoted before the part changed" (Q4) and "another break now" ─────────────────────────────────────────────────────────

def part_changes(die: str, config: str) -> Dict[str, str]:
    """``{part_id: time of its newest change}`` that matters for a quote: a document of the part uploaded, a revision line naming the part,
    an edit of its name or drawing fields (``CHANGE_KEYS``)."""
    out: Dict[str, str] = {}

    def bump(pid: Any, ts: Any) -> None:
        if pid and ts and str(ts) > out.get(str(pid), ""):
            out[str(pid)] = str(ts)
    for d in (store.load_file(die, config, "documents.json") or {}).get("documents") or []:
        if isinstance(d, dict):
            bump(d.get("part_id"), d.get("uploaded_at") or d.get("created_at"))
    for r in (store.load_file(die, config, "revisions.json") or {}).get("revisions") or []:
        if isinstance(r, dict):
            for c in r.get("changes") or []:
                if isinstance(c, dict):
                    bump(c.get("part_id"), r.get("date"))
    try:
        with open(store.audit_path(die, config), encoding="utf-8") as fh:
            for raw in fh:
                if '"part"' not in raw:
                    continue
                try:
                    ev = json.loads(raw)
                except ValueError:
                    continue
                patch = ((ev.get("snapshot") or {}).get("patch") or {}) if isinstance(ev.get("snapshot"), dict) else {}
                if ev.get("entity") == "part" and ev.get("action") == "update" and isinstance(patch, dict) and set(patch) & set(CHANGE_KEYS):
                    bump(ev.get("entity_id"), ev.get("time"))
    except OSError:
        pass
    return out


def break_moved(price: dict, qty: int) -> bool:
    """A submitted quote price whose line quantity now falls into another break of the SAME submitted quote (our quantity edit): shown as
    waiting for his submit, never applied by itself."""
    brk = offers.break_for({"breaks": price.get("breaks") or []}, int(qty or 0))
    return bool(price.get("breaks")) and (brk is None or int(brk.get("qty") or 0) != int(price.get("qty_break") or 0))
