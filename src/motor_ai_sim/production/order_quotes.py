"""The order's own supplier's quote IS the order's Unit price (owner 2026-12-16: «если он сам пишет пусть они сразу появляются»).

Answers of the owner the same day (relayed by the coordinator):

* Q1 - an empty line of an order at ANY status (draft, ordered, paid) takes the supplier's price at once;
* Q2 - a line that already has a price (typed, from an invoice, from an earlier quote) is REPLACED by the supplier's new price at once; the
  old price stays in the history and the line keeps a visible "was X (invoice)" (``replaced``) until somebody with the price right
  dismisses it;
* Q3 - our side gets an e-mail when a supplier enters or changes a price (one mail per supplier and production for the entries of a few
  minutes, :data:`MAIL_WINDOW_S`), with every quote and every order price it replaced, old -> new and the replaced source;
* Q4 - a quote given before the part changed (new drawing / STEP, a new revision line, its name or drawing fields edited) is marked, and
  its price still applies.

Which quote: the quote of the order's supplier company for that part (``offers.supplier_key`` ``company:<id>``, or a quote of a member whose
supplier company is that company, ``scope.member_company``), the newest if there are several; its break for the line's TOTAL quantity
(``offers.break_for``); its currency.  An expired quote, or a quantity below its first break, gives no price and changes nothing.

The order price is a piece price (``order_prices.json``, ``order_flow``).  ``costs.json`` (the BOM's cost rows) is never written here: that
stays the explicit "Apply prices to the BOM" step.  Nothing of this reaches the supplier or another factory member: order prices are read
only through ``can_see_order_prices``, and the mail goes to the production's owners and the holders of the price right who are not factory
members."""
from __future__ import annotations

import json
import logging
import threading
import time
from email.message import EmailMessage
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from motor_ai_sim.production import models, offers, order as O, order_flow as F, scope, store

log = logging.getLogger(__name__)

#: the order states whose prices follow the supplier's quote (a cancelled order keeps what it had)
LIVE_STATES = ("draft", "ordered", "paid")
#: the entries of one supplier in one production within this many seconds of the first go out as ONE mail
MAIL_WINDOW_S = 180
PENDING_FILE = "quote_mail_pending.json"
#: a batch that the mail server refused is tried again on the next loops, this many times at most (then one audit row says it was given up)
MAX_ATTEMPTS = 5
RETRY_S = 120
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


def price_of(quote: Optional[dict], qty: int, today: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """``{unit_price, currency, qty_break}`` of a valid quote for ``qty`` pieces, or None (no quote, expired, below the first break, an unknown currency)."""
    if not quote or offers.state(quote, today) != "quoted":
        return None
    brk = offers.break_for(quote, int(qty or 0))
    currency = str(quote.get("currency") or "").upper()
    if brk is None or currency not in models.CURRENCIES:
        return None
    price = float(brk.get("unit_price") or 0)
    if not 0 < price < 1e9:
        return None
    return {"unit_price": price, "currency": currency, "qty_break": int(brk.get("qty") or 0)}


# ── the sync ──────────────────────────────────────────────────────────────────────────────────────────────────────────────

def _name(line: dict) -> str:
    n = line.get("name") or {}
    return str((n.get("en") or n.get("zh")) if isinstance(n, dict) else n or line.get("part_id"))


def sync(die: str, config: str, production: dict, *, order_id: Optional[str] = None, company: Optional[str] = None,
         actor: str = "supplier quote", entry_part: Optional[str] = None) -> List[Dict[str, Any]]:
    """Write the supplier's quote into the matching order lines: one order (``order_id``) or every live order of one supplier company
    (``company``).  Returns the changes: ``{order_id, number, status, part_id, name, old, new}`` (``old`` with its source, None for an
    empty line).  A line whose stored price already is that quote's price is left alone (nothing written, nothing recorded).
    ``entry_part``: the part whose quote the supplier just saved - for THAT part his price is the newest fact and replaces any price (Q2).
    Every other line (another part of his orders, or a call from an order event) keeps a price we typed or took from an invoice AFTER his
    quote: only a newer quote of his for that part replaces it.

    The stored prices are read before the write; two saves in the same instant could lose one history row of the other (the price itself is
    right, the later save wins).  Accepted: the supplier saves one quote at a time."""
    orders = [o for o in O.list_orders(die, config) if o.get("status") in LIVE_STATES
              and (order_id is None or o.get("id") == order_id)
              and (company is None or str((o.get("supplier") or {}).get("id") or "") == company)]
    if not orders:
        return []
    all_offers = offers.load(die, config)["offers"]
    today = time.strftime("%Y-%m-%d", time.gmtime())
    plan: Dict[str, Dict[str, dict]] = {}
    changes: List[Dict[str, Any]] = []
    for o in orders:
        comp = str((o.get("supplier") or {}).get("id") or "")
        keys = supplier_keys(production, comp)
        if not keys:
            continue
        prices = F.prices_of(die, config, o["id"])
        for ln in o.get("lines") or []:
            q = quote_for(all_offers, keys, str(ln.get("part_id")))
            p = price_of(q, int(ln.get("qty") or 0), today)
            if p is None:
                continue
            old = prices.get(ln["part_id"]) or {}
            if old.get("source") == "quote" and old.get("offer_id") == q.get("id") and old.get("unit_price") == p["unit_price"] \
                    and old.get("currency") == p["currency"] and old.get("quoted_at") == q.get("updated_at"):
                continue
            if ln["part_id"] != entry_part and old and old.get("source") != "quote" and str(old.get("at") or "") >= str(q.get("updated_at") or ""):
                continue                                               # a price we typed (or took from an invoice) AFTER this quote stays: only a newer quote replaces it
            stamp = models._now()
            was = {"unit_price": old.get("unit_price"), "currency": old.get("currency"), "source": old.get("source") or "typed"} if old else None
            entry = {"at": stamp, "by": actor, "old": was, "new": {"unit_price": p["unit_price"], "currency": p["currency"]}, "source": "quote",
                     "reason": "supplier quote (%s pcs break)" % p["qty_break"]}
            # what the line showed before the supplier's prices took over: kept visible until dismissed (Q2)
            replaced = old.get("replaced") if old.get("source") == "quote" else (dict(was, at=old.get("at")) if was else None)
            plan.setdefault(o["id"], {})[ln["part_id"]] = {
                "unit_price": p["unit_price"], "currency": p["currency"], "source": "quote", "offer_id": q.get("id"), "qty_break": p["qty_break"],
                "quoted_at": q.get("updated_at"), "doc_id": None, "by": actor, "at": stamp, "history": [*(old.get("history") or []), entry],
                **({"replaced": replaced} if replaced else {})}
            if not (was and was["unit_price"] == p["unit_price"] and was["currency"] == p["currency"]):
                changes.append({"order_id": o["id"], "number": o.get("number"), "status": o.get("status"), "part_id": ln["part_id"],
                                "name": _name(ln), "old": was, "new": {"unit_price": p["unit_price"], "currency": p["currency"], "qty_break": p["qty_break"]}})
    if plan:
        def put(d):
            for oid, lines in plan.items():
                d.setdefault("orders", {}).setdefault(oid, {}).update(lines)
        store.mutate_file(die, config, F.PRICES_FILE, put)
    return changes


def dismiss_replaced(die: str, config: str, order_id: str, part_id: str) -> bool:
    """Take the "was X (invoice)" note off a line (the price and its history stay)."""
    done = {}

    def put(d):
        rec = ((d.get("orders") or {}).get(order_id) or {}).get(part_id)
        if isinstance(rec, dict) and rec.pop("replaced", None) is not None:
            done["ok"] = True
    store.mutate_file(die, config, F.PRICES_FILE, put)
    return bool(done)


# ── "quoted before the part changed" (Q4) ─────────────────────────────────────────────────────────────────────────────────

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


def changed_after(changes: Dict[str, str], part_id: str, quoted_at: Any) -> bool:
    return bool(quoted_at) and changes.get(str(part_id), "") > str(quoted_at)


# ── the mail to our side (Q3) ─────────────────────────────────────────────────────────────────────────────────────────────

def _send_default(msg: EmailMessage) -> str:
    from motor_ai_sim import auth_email
    if not auth_email.smtp_configured():
        return "not_configured"
    try:
        auth_email.deliver(msg)
        return "sent"
    except Exception as exc:                                       # noqa: BLE001 - the answer is the status, the reason goes to the log
        log.warning("quote mail failed: %s: %s", type(exc).__name__, str(exc)[:160])
        return "failed"


#: the one place this mail leaves the module; tests replace it
SEND: Callable[[EmailMessage], str] = _send_default


def recipients(production: dict) -> List[str]:
    """Our side who see order prices: the global admins (the owner asked «как сообщать вам»; an admin sees every order price already, member
    or not), the production's owners and every other non-factory member who passes the price right (``access.can_order_and_price``).  Never a
    factory member, never an agent account, never a disabled one."""
    from motor_ai_sim import auth, users
    from motor_ai_sim.production import access
    out: List[str] = []
    stored = {u["email"]: u for u in users.list_users()}
    for em in sorted(set(stored) | {str(x).strip().lower() for x in getattr(auth, "_ADMIN_EMAILS", set()) or set()}):
        u = stored.get(em) or {}
        if em and (u.get("role") == "admin" or em in (auth._ADMIN_EMAILS or set())) and u.get("kind") != "agent" and not u.get("disabled") \
                and auth.principal_is_admin(em) and em not in out:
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


def queue(die: str, config: str, supplier: str, quote: Dict[str, Any], changed: List[Dict[str, Any]], now: Optional[float] = None) -> None:
    """Add one supplier entry (his quote of one part, and the order prices it replaced) to the mail waiting for his other entries."""
    t = time.time() if now is None else now

    def put(d):
        batches = d.setdefault("batches", [])
        b = next((x for x in batches if x.get("supplier") == supplier), None)
        if b is None:
            b = {"supplier": supplier, "first_at": t, "entries": []}
            batches.append(b)
        b["entries"].append({"quote": quote, "changed": changed})
    store.mutate_file(die, config, PENDING_FILE, put)


def _money(p: Optional[dict]) -> str:
    return "%s %s" % (("%.4f" % float(p["unit_price"])).rstrip("0").rstrip("."), p.get("currency") or "") if p and p.get("unit_price") is not None else "-"


def mail_text(die: str, config: str, production: dict, batch: dict) -> Tuple[str, str]:
    """Subject and body: every quote he entered, and every order price it replaced (old -> new, and what the old price came from)."""
    from motor_ai_sim import auth_email
    from motor_ai_sim import return_path as RP
    title = (production.get("title") or {}).get("en") if isinstance(production.get("title"), dict) else ""
    head = "%s / %s" % (die, config)
    subject = "Supplier prices: %s%s - %s" % (head, (" (%s)" % title) if title else "", offers.supplier_label(offers.supplier_key(batch["supplier"])))
    quotes, replaced = [], []
    for e in batch.get("entries") or []:
        q = e.get("quote") or {}
        breaks = " / ".join("%s pcs: %s" % (b.get("qty"), _money({"unit_price": b.get("unit_price"), "currency": q.get("currency")})) for b in q.get("breaks") or [])
        quotes.append("- %s: %s%s" % (q.get("name") or q.get("part_id"), breaks, ("; valid until %s" % q["valid_until"]) if q.get("valid_until") else ""))
        for c in e.get("changed") or []:
            was = ("%s (%s)" % (_money(c["old"]), c["old"].get("source"))) if c.get("old") else "no price"
            replaced.append("- order %s (%s), %s: %s -> %s (supplier quote, %s pcs break)" % (
                c.get("number") or c.get("order_id"), c.get("status"), c.get("name"), was, _money(c["new"]), c["new"].get("qty_break")))
    link = RP.production_path(die, config, "orders")
    body = ("%s entered or changed prices in production %s.\n\nQuotes:\n%s\n\n%s\n\n%s\n\nOnly the production's owners and the holders of the price "
            "right get this mail.") % (
        batch["supplier"], head, "\n".join(quotes),
        ("Order prices replaced by these quotes (the old price stays in each line's history):\n" + "\n".join(replaced)) if replaced
        else "No order price changed.",
        ("Open the orders: %s%s" % (auth_email.app_url(), link)) if link else "")
    return subject, body


def flush_due(now: Optional[float] = None, window: float = MAIL_WINDOW_S) -> int:
    """Send every waiting batch whose first entry is older than ``window``; returns the number of mails handed to :data:`SEND`.  The batches
    are taken out under the file lock, so two processes never send the same one."""
    from motor_ai_sim.production import access
    t = time.time() if now is None else now
    root = store.production_root()
    if not root.is_dir():
        return 0
    sent = 0
    for pending in root.glob("*/*/%s" % PENDING_FILE):
        try:
            rec = json.loads(pending.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not any(_due(b, t, window) for b in rec.get("batches") or []):
            continue
        production = store._read_json(pending.parent / "production.json", default={}) or {}
        die, config = str(production.get("die") or ""), str(production.get("config") or "")
        if not die or not config:
            continue
        taken: List[dict] = []

        def take(d):
            keep = []
            for b in d.get("batches") or []:
                (taken if _due(b, t, window) else keep).append(b)
            d["batches"] = keep
        store.mutate_file(die, config, PENDING_FILE, take)
        to = recipients(access.load_production(die, config) or production)
        for b in taken:
            if not to:
                store.append_audit(die, config, models.audit_entry("system", "send", "quote_mail", b["supplier"], {"result": "no_recipient"}))
                continue
            subject, body = mail_text(die, config, production, b)
            from motor_ai_sim import auth_email
            msg = EmailMessage()
            msg["From"] = auth_email.mail_from()
            msg["To"] = ", ".join(to)
            msg["Subject"] = subject
            msg.set_content(body)
            result = SEND(msg)
            sent += 1
            tries = int(b.get("attempts") or 0) + 1
            store.append_audit(die, config, models.audit_entry("system", "send", "quote_mail", b["supplier"],
                                                               {"to": to, "result": result, "entries": len(b.get("entries") or []), "attempt": tries}))
            if result != "sent":
                if tries < MAX_ATTEMPTS:                       # back into the queue: tried again after RETRY_S, never lost silently
                    _requeue(die, config, {**b, "attempts": tries, "next_at": t + RETRY_S})
                else:
                    store.append_audit(die, config, models.audit_entry("system", "give_up", "quote_mail", b["supplier"],
                                                                       {"to": to, "result": result, "attempts": tries,
                                                                        "entries": len(b.get("entries") or [])}))
    return sent


def _due(b: dict, t: float, window: float) -> bool:
    return float(b.get("first_at") or 0) <= t - window and float(b.get("next_at") or 0) <= t


def _requeue(die: str, config: str, batch: dict) -> None:
    def put(d):
        d.setdefault("batches", []).insert(0, batch)
    store.mutate_file(die, config, PENDING_FILE, put)


_STARTED = False


def start_background(interval: float = 30.0) -> None:
    """A daemon thread that sends the due quote mails (started once per API process; the lock in :func:`flush_due` keeps two processes apart)."""
    global _STARTED
    if _STARTED:
        return
    _STARTED = True

    def loop():
        while True:
            time.sleep(interval)
            try:
                flush_due()
            except Exception:                                      # noqa: BLE001 - a bad batch never stops the loop
                log.warning("quote mail flush failed", exc_info=True)
    threading.Thread(target=loop, name="quote-mail", daemon=True).start()
