"""Send an order with its documents to the manufacturer by e-mail, straight from the app (owner 2026-12-04).

Nothing leaves before the person presses Send in the PREVIEW (``preview`` builds exactly what ``send`` would send).  The mail carries the order sheet (``order.xlsx``,
no price) and the package of the order's current files (``package.zip``, drawings / STEP / flat / nesting files only, no price) - the same two files the order's own
downloads give.  Over the size limit the package is not attached: the mail carries a link to the SAME zip, kept for 14 days, opened without a login, every
download logged.  The send is recorded in the order's history and its full record (who, when, to whom, the text, the sha256 of the zip, the files, the result) is kept
with the order (``sends``).  The order's state does not change by itself: placing it stays its own step.

Mail goes through ``SEND`` (default ``auth_email.deliver``; a server without SMTP answers ``not_configured`` and sends nothing); tests replace ``SEND``."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import tempfile
import time
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from motor_ai_sim import auth_email
from motor_ai_sim.production import models, order as O, store

log = logging.getLogger(__name__)

LINK_DAYS = 14
ATTACH_MAX_BYTES = 20 * 1024 * 1024
#: the relay (a server without SMTP of its own sends through the EU peer) carries 2 MB of base64 text per message
RELAY_ATTACH_MAX_BYTES = 1_300_000
PRICE_LINE = {"en": "No prices: the order sheet and the package hold files and quantities only.", "zh": "不含价格：订单表和资料包只含文件和数量。"}
_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")


def _send_default(msg: EmailMessage) -> str:
    """``sent`` | ``failed`` | ``not_configured`` (no SMTP and no relay on this server: nothing leaves it)."""
    if not auth_email.smtp_configured():
        return "not_configured"
    try:
        auth_email.deliver(msg)
        return "sent"
    except Exception as exc:                                  # noqa: BLE001 - the answer is the status, the reason goes to the log
        log.warning("order mail failed: %s: %s", type(exc).__name__, str(exc)[:160])
        return "failed"


#: the one place the order mail leaves this module; tests replace it with a fake mailer
SEND: Callable[[EmailMessage], str] = _send_default


def attach_limit() -> int:
    return min(ATTACH_MAX_BYTES, RELAY_ATTACH_MAX_BYTES) if auth_email._relay() else ATTACH_MAX_BYTES


# ── who gets it ──────────────────────────────────────────────────────────────

#: the sentence ``order.add_supplier`` writes into the notes: it names the person of OUR side who added the company, never an address of the supplier
_ADDED_BY = re.compile(r"Added from the order of production .*? by \S+@\S+", re.S)


def supplier_email(company_id: str) -> Optional[str]:
    """The address of a supplier record: its ``email`` field; for a company added from the order form (its contact line went into the notes) the first address in
    the notes, the address of the person who added the company left out.  None when the record has none (the Send button is then disabled, with that reason)."""
    from motor_ai_sim.directory import service
    c = service.get_company(company_id) if company_id else None
    if not isinstance(c, dict):
        return None
    for text in (c.get("email"), _ADDED_BY.sub(" ", str(c.get("notes") or ""))):
        m = _EMAIL.search(str(text or ""))
        if m:
            return m.group(0).lower()
    return None


_CONTACT = re.compile(r"Contact:\s*([^,@\n]+?)\s*(?:,|$|\n)")


def supplier_contact(company_id: str) -> Optional[str]:
    """The contact person of a supplier record for the greeting: its ``contact_person`` field, else the name in the "Contact: <name>, <address>" line the order form wrote
    into the notes.  None when the record names nobody."""
    from motor_ai_sim.directory import service
    c = service.get_company(company_id) if company_id else None
    if not isinstance(c, dict):
        return None
    name = " ".join(str(c.get("contact_person") or "").split())
    if not name:
        m = _CONTACT.search(str(c.get("notes") or ""))
        name = " ".join(m.group(1).split()) if m else ""
    return name[:80] or None


def sender_name(user: dict) -> str:
    return " ".join(str(user.get("name") or user.get("display_name") or "").split())[:80] or str(user.get("email") or "").strip().lower()


def default_cc(production: dict, sender: str) -> List[str]:
    """The sender first, then the owners of the production (the editable default of the CC line); no agent account, no duplicate."""
    from motor_ai_sim import users as _users
    out: List[str] = []
    for em in [sender] + [str(m.get("email") or "") for m in (production or {}).get("members") or [] if isinstance(m, dict) and m.get("role") == "owner"]:
        em = em.strip().lower()
        if em and em not in out and not _users.is_agent(em):
            out.append(em)
    return out


def clean_addresses(raw: Any) -> List[str]:
    out: List[str] = []
    for x in raw if isinstance(raw, list) else re.split(r"[,;\s]+", str(raw or "")):
        m = _EMAIL.fullmatch(str(x).strip())
        if m and m.group(0).lower() not in out:
            out.append(m.group(0).lower())
    return out[:10]


# ── the text ─────────────────────────────────────────────────────────────────

def default_subject(order: dict, die: str, config: str, product_type: str = "motor") -> str:
    head = "%s - %s / %s" % (order.get("number") or order["id"][-8:], die, config)
    return "%s - %s" % (head, O.count_text(order.get("motors", 1), product_type)["en"]) if product_type == "motor" else head        # a count of "motors" only for a motor


def _line(ln: dict) -> str:
    name = ln["name"]["en"] or ln["name"]["zh"] or ln["part_id"]
    zh = ln["name"]["zh"]
    return "%02d  %s%s  x %s" % (ln["position"], name, (" / " + zh) if zh and zh != name else "", ln["qty"])


def default_body(order: dict, die: str, config: str, sender: str, mode: str, link: Optional[str] = None, expires: Optional[str] = None, product_type: str = "motor",
                 contact: Optional[str] = None, sender_label: Optional[str] = None) -> str:
    """The fixed template, English then Chinese, facts only; editable in the preview before sending."""
    number = order.get("number") or order["id"][-8:]
    lines = "\n".join(_line(ln) for ln in order["lines"])
    notes = str(order.get("supplier_note") or "").strip()                    # the note TO the supplier; the internal note never goes into the mail
    if mode == "link":
        files_en = "The drawings, models and cutting files are NOT attached (too large). Download them here (no login needed, valid until %s):\n%s" % (expires, link)
        files_zh = "图纸、模型和切割文件因文件过大未作为附件发送。请在此下载（无需登录，有效期至 %s）：\n%s" % (expires, link)
    else:
        files_en = "Attached: the order sheet (%s.xlsx) and the package of drawings, models and cutting files (%s_package.zip)." % (number, number)
        files_zh = "附件：订单表（%s.xlsx）和图纸、模型、切割文件资料包（%s_package.zip）。" % (number, number)
    count_en = (" - " + O.count_text(order.get("motors", 1), product_type)["en"]) if product_type == "motor" else ""     # no "N motors" for a controller or a board
    count_zh = (" - " + O.count_text(order.get("motors", 1), product_type)["zh"]) if product_type == "motor" else ""
    en = ("%s\n\nOrder %s - %s / %s" + count_en + "\n\n%s\n\nLines:\n%s\n%s\n%s\n\nPlease answer to %s.") % (
        ("Dear %s," % contact) if contact else "Hello,", number, die, config, files_en, lines, ("\nNotes: " + notes) if notes else "", PRICE_LINE["en"], sender)
    zh = ("%s\n\n订单 %s - %s / %s" + count_zh + "\n\n%s\n\n清单：\n%s\n%s\n%s\n\n请回复至 %s。") % (
        ("%s 您好：" % contact) if contact else "您好：", number, die, config, files_zh, lines, ("\n备注：" + notes) if notes else "", PRICE_LINE["zh"], sender)
    return en + "\n\n--------\n\n" + zh


# ── the files ────────────────────────────────────────────────────────────────

def _build(die: str, config: str, order: dict, production: dict) -> Dict[str, Any]:
    """The order sheet and the package, as the order's own downloads build them.  ``zip_path`` is a temp file the caller removes."""
    from motor_ai_sim.production import order_nesting
    title = str((production.get("title") or {}).get("en") or "") if isinstance(production.get("title"), dict) else ""
    order = {**order, "nesting": order_nesting.status(die, config, order["id"])}                # the sheet lists the laser nesting, as the download does
    xlsx = O.build_xlsx(order, title, models.product_type_of(production))
    files = O.package_files(die, config, order)
    zip_path, zip_bytes, zip_sha = None, 0, None
    if files:
        fd, tmp = tempfile.mkstemp(prefix="order_send_", suffix=".zip")
        os.close(fd)
        O.build_zip(files, Path(tmp))
        zip_path = Path(tmp)
        zip_bytes = zip_path.stat().st_size
        h = hashlib.sha256()
        with open(zip_path, "rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                h.update(block)
        zip_sha = h.hexdigest()
    return {"xlsx": xlsx, "files": files, "zip_path": zip_path, "zip_bytes": zip_bytes, "zip_sha256": zip_sha}


def _mode(built: Dict[str, Any]) -> str:
    if not built["zip_path"]:
        return "none"                                           # the order has no files: the sheet only
    return "attachment" if built["zip_bytes"] + len(built["xlsx"]) <= attach_limit() else "link"


def previous_sends(order: dict) -> List[dict]:
    return [s for s in order.get("sends") or [] if isinstance(s, dict) and s.get("result") == "sent"]


def digest(order: dict, to: Optional[str], files: List[dict]) -> str:
    """What the preview showed besides the texts a person edits: the order (manufacturer, motors, note, the lines with their quantities), the recipient and the package.
    The text of the mail names the quantities; sent with another order sheet, the two would contradict each other.  The sheet itself is not in it by its bytes
    (the workbook carries the time it was made); it is made from these lines."""
    basis = [order.get("id"), (order.get("supplier") or {}).get("id"), order.get("motors"), order.get("supplier_note") or "",
             [[ln.get("part_id"), ln.get("qty"), ln.get("revision") or ""] for ln in order.get("lines") or []], to,
             [[f.get("name"), f.get("sha256")] for f in files if f.get("kind") == "package"]]
    return hashlib.sha256(json.dumps(basis, ensure_ascii=False).encode("utf-8")).hexdigest()[:24]


def preview(die: str, config: str, order: dict, user: dict, production: dict) -> Dict[str, Any]:
    """Everything the person sees before pressing Send: To, CC, Reply-To, subject, the body, the exact files with sizes, whether prices ride along, attachment or
    link, the earlier sends - and ``disabled`` (the reasons Send is not possible)."""
    sender = str(user.get("email") or "").strip().lower()
    to = supplier_email(str((order.get("supplier") or {}).get("id") or ""))
    reasons: List[str] = []
    if not (order.get("supplier") or {}).get("id"):
        reasons.append("no_supplier")

    if order.get("status") == "cancelled":
        reasons.append("cancelled")
    if not order.get("lines"):
        reasons.append("no_lines")
    if not auth_email.smtp_configured():
        reasons.append("not_configured")
    built = _build(die, config, order, production)
    try:
        mode = _mode(built)
        number = order.get("number") or order["id"][-8:]
        files = [{"name": "%s.xlsx" % number, "bytes": len(built["xlsx"]), "kind": "order_sheet"}]
        if built["zip_path"]:
            files.append({"name": "%s_package.zip" % number, "bytes": built["zip_bytes"], "kind": "package", "sha256": built["zip_sha256"],
                          "contains": [f["arcname"] for f in built["files"]]})
        link_note = "https://<server>/api/order-links/<token>" if mode == "link" else None
        expires = time.strftime("%Y-%m-%d", time.gmtime(time.time() + LINK_DAYS * 86400))
        return {
            "to": to, "to_missing": not to, "can_save_address": bool(order.get("supplier", {}).get("id")), "cc": default_cc(production, sender), "reply_to": sender, "subject": default_subject(order, die, config, models.product_type_of(production)),
            "body": default_body(order, die, config, sender, mode, link_note, expires, models.product_type_of(production),
                                 supplier_contact(str((order.get("supplier") or {}).get("id") or "")), sender_name(user)),
            "files": files, "mode": mode, "limit_bytes": attach_limit(), "link_days": LINK_DAYS,
            "prices": {"included": False, **{"line_" + k: v for k, v in PRICE_LINE.items()}},
            "previous_sends": [{k: s.get(k) for k in ("at", "by", "to", "result", "sha256", "mode")} for s in previous_sends(order)],
            "disabled": reasons, "can_send": not reasons, "digest": digest(order, to, files),
        }
    finally:
        if built["zip_path"]:
            built["zip_path"].unlink(missing_ok=True)


# ── the signed, expiring download ────────────────────────────────────────────

def _links_dir(die: str, config: str) -> Path:
    d = store.path_for(die, config) / "order_links"
    d.mkdir(parents=True, exist_ok=True)
    return d


def create_link(die: str, config: str, order_id: str, zip_path: Path, sha256: str, who: str, name: str, file_set: Optional[int] = None, draft: bool = False) -> Dict[str, Any]:
    """Keep a copy of the zip under an unguessable token for ``LINK_DAYS`` days.  The link serves exactly the bytes that were sent (the sha256 is recorded).
    ``file_set``: the file set of the order it was made from; the link says so when the order has a later one (``order_files.newer_than_link``)."""
    token = secrets.token_urlsafe(32)
    d = _links_dir(die, config)
    tmp = d / (token + ".zip.new")
    tmp.write_bytes(zip_path.read_bytes())
    os.replace(tmp, d / (token + ".zip"))
    expires = time.time() + LINK_DAYS * 86400
    meta = {"die": die, "config": config, "order_id": order_id, "sha256": sha256, "created_at": models._now(), "created_by": who, "expires": expires, "name": name, "downloads": [], **({"file_set": file_set, "draft": draft} if file_set else {})}
    (d / (token + ".json")).write_text(json.dumps(meta), encoding="utf-8")
    return {"token": token, "expires": expires}


def link_url(die: str, config: str, token: str) -> str:
    return "%s/api/order-links/%s" % (auth_email.app_url(), token)


def open_link(die: str, config: str, token: str, ip: str = "", count: bool = True) -> Optional[Dict[str, Any]]:
    """The file and the name of a live link, or None (unknown token, expired, file gone).  The download is logged on the link; an expired link is removed.
    ``count`` False: only looked at, nothing is logged."""
    if not re.fullmatch(r"[A-Za-z0-9_\-]{20,80}", token or ""):
        return None
    d = _links_dir(die, config)
    try:
        meta = json.loads((d / (token + ".json")).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if float(meta.get("expires") or 0) < time.time():
        for ext in (".zip", ".json"):
            (d / (token + ext)).unlink(missing_ok=True)
        return None
    path = d / (token + ".zip")
    if not path.is_file():
        return None
    if not count:
        return {"path": path, "name": meta.get("name") or "package.zip", "meta": meta}
    meta.setdefault("downloads", []).append({"at": models._now(), "ip": ip[:64]})
    try:
        (d / (token + ".json")).write_text(json.dumps(meta), encoding="utf-8")
    except OSError:
        pass
    return {"path": path, "name": meta.get("name") or "package.zip", "meta": meta}


def find_link(token: str) -> Optional[tuple]:
    """``(die, config)`` of the production that holds a token (the public route has no other way to know)."""
    if not re.fullmatch(r"[A-Za-z0-9_\-]{20,80}", token or ""):
        return None
    root = store.production_root()
    if not root.is_dir():
        return None
    for meta in root.glob("*/*/order_links/%s.json" % token):
        try:
            m = json.loads(meta.read_text(encoding="utf-8"))
            return str(m["die"]), str(m["config"])
        except (OSError, ValueError, KeyError):
            return None
    return None


# ── sending ──────────────────────────────────────────────────────────────────

class SendError(Exception):
    def __init__(self, code: str, message: str, status: int = 422):
        super().__init__(message)
        self.code, self.status = code, status


#: a send that never came back (a restart in the middle of it) blocks the next one no longer than this
SENDING_S = 300.0


def _claim(die: str, config: str, order_id: str, who: str, confirm_resend: bool) -> str:
    """One mail of an order at a time: marks the stored order as being sent, or refuses - somebody is sending it right now, or it was sent since it was read."""
    token = secrets.token_hex(8)

    def put(d):
        for o in d.get("orders", []):
            if isinstance(o, dict) and o.get("id") == order_id:
                busy = o.get("sending") if isinstance(o.get("sending"), dict) else {}
                if busy and time.time() - float(busy.get("t") or 0) < SENDING_S:
                    raise SendError("sending", "%s is sending this order right now." % (busy.get("by") or "Somebody"), status=409)
                if previous_sends(o) and not confirm_resend:
                    raise SendError("already_sent", "This order was already sent; confirm to send it again.", status=409)
                o["sending"] = {"token": token, "by": who, "t": time.time()}
    store.mutate_file(die, config, O.ORDERS_FILE, put)
    return token


def _release(die: str, config: str, order_id: str, token: str) -> None:
    def put(d):
        for o in d.get("orders", []):
            if isinstance(o, dict) and o.get("id") == order_id and (o.get("sending") or {}).get("token") == token:
                o.pop("sending")
    store.mutate_file(die, config, O.ORDERS_FILE, put)


def send(die: str, config: str, order: dict, user: dict, production: dict, *, cc: Any, subject: str, body: str, confirm_resend: bool = False,
         to: Any = None, save_address: bool = False, may_save_address: bool = False, shown: Optional[str] = None) -> Dict[str, Any]:
    """Build the mail exactly as the preview shows it (with the person's edits of CC, subject and body), hand it to ``SEND`` and record it with the order.
    ``shown`` (optional): the ``digest`` of the preview the person confirms; refused when the order says something else by now."""
    p = preview(die, config, order, user, production)
    if p["disabled"]:
        raise SendError("cannot_send", "Not possible: %s." % ", ".join(p["disabled"]))
    if shown is not None and str(shown) != p["digest"]:
        raise SendError("stale_preview", "The order changed since the preview; open the window again.", status=409)
    if previous_sends(order) and not confirm_resend:
        raise SendError("already_sent", "This order was already sent; confirm to send it again.", status=409)
    subject = " ".join(str(subject or "").split())[:200] or p["subject"]
    body = str(body or "").strip() or p["body"]
    sender = p["reply_to"]
    typed = (clean_addresses(to) or [None])[0] if str(to or "").strip() else None
    if str(to or "").strip() and not typed:
        raise SendError("bad_address", "The address in To is not a valid e-mail address.")
    to_addr = typed or p["to"]
    if not to_addr:
        raise SendError("no_recipient", "Type the supplier's e-mail address in To.")
    saved = False
    if save_address and typed and typed != p["to"] and may_save_address:           # the typed address goes into the supplier record (only for a supplier tied to this production)
        from motor_ai_sim.directory import service
        service.update_company(str(order["supplier"]["id"]), {"email": typed}, actor=sender)
        saved = True
    p["to"] = to_addr
    cc_list = [a for a in clean_addresses(cc) if a != to_addr]
    claim = _claim(die, config, order["id"], sender, confirm_resend)
    try:
        return _send_claimed(die, config, order, production, p, cc_list, subject, body, sender, saved)
    finally:
        _release(die, config, order["id"], claim)


def _send_claimed(die: str, config: str, order: dict, production: dict, p: Dict[str, Any], cc_list: List[str], subject: str, body: str, sender: str, saved: bool) -> Dict[str, Any]:
    built = _build(die, config, order, production)
    number = order.get("number") or order["id"][-8:]
    mode = _mode(built)
    try:
        link = None
        if mode == "link":
            from motor_ai_sim.production import order_files
            made = create_link(die, config, order["id"], built["zip_path"], built["zip_sha256"], sender, "%s_package.zip" % number, order_files.current_set(order), order.get("status") == "draft")
            link = link_url(die, config, made["token"])
            expires = time.strftime("%Y-%m-%d", time.gmtime(made["expires"]))
            if "<token>" in body:                                    # the preview's placeholder: the real link replaces it
                body = re.sub(r"https://<server>/\S*<token>\S*", link, body)
            elif link not in body:
                body += "\n\n%s (valid until %s)" % (link, expires)
        msg = EmailMessage()
        msg["From"] = auth_email.mail_from()
        msg["To"] = p["to"]
        if cc_list:
            msg["Cc"] = ", ".join(cc_list)
        msg["Reply-To"] = sender
        msg["Subject"] = subject
        msg.set_content(body)
        msg.add_attachment(built["xlsx"], maintype="application", subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet", filename="%s.xlsx" % number)
        if mode == "attachment":
            msg.add_attachment(built["zip_path"].read_bytes(), maintype="application", subtype="zip", filename="%s_package.zip" % number)
        result = SEND(msg)
        record = {"at": models._now(), "by": sender, "to": p["to"], "address_saved": saved, "cc": cc_list, "reply_to": sender, "subject": subject, "body": body, "mode": mode,
                  "result": result, "sha256": built["zip_sha256"], "files": [f["name"] for f in p["files"]],
                  "package_files": [{"arcname": f["arcname"], "name": f["name"], "sha256": f["sha256"]} for f in built["files"]]}
        if link:
            record["link_expires"] = time.strftime("%Y-%m-%d", time.gmtime(made["expires"]))
        _record(die, config, order["id"], record)
        return record
    finally:
        if built["zip_path"]:
            built["zip_path"].unlink(missing_ok=True)


def _record(die: str, config: str, order_id: str, record: dict) -> None:
    def put(d):
        for o in d.get("orders", []):
            if isinstance(o, dict) and o.get("id") == order_id:
                o.setdefault("sends", []).append(record)
                o.setdefault("history", []).append({"status": "sent_to_supplier", "at": record["at"], "by": record["by"], "to": record["to"], "result": record["result"],
                                                    "sha256": record["sha256"], "files": record["files"]})
    store.mutate_file(die, config, O.ORDERS_FILE, put)
