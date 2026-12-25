"""Placing an order with ONE confirmation that also tells the supplier (owner 2026-12-16): «как только я ему его делаю ему должно прилетать
письмо и сообщение в проекте».

The person who places the order first sees, in one window, the order mail exactly as Send would send it (``order_send.preview``) and the
message that goes into the order's own thread in the production Discussion, with who will read it.  ONE button then places the order (the
same step as ``POST …/ordered``), posts the message and sends the mail.  His click on the shown texts is the OK the rule "no outside message
without the owner's OK on the final text" asks for, so:

* ``POST …/ordered`` alone stays silent (an agent placing by API sends nothing);
* the combined step needs the ``digest`` of the preview it confirms and is refused when the order (lines, quantities, supplier, files,
  texts) changed since, and it is refused for an agent account;
* no price in either text (the order sheet and the package carry none either).

The order thread (``threads.json``, ``order_id`` + ``supplier_company``) is read by our side and by the members of the order's supplier
company only (``scope.order_thread_visible``); another supplier of the same production does not see it.  It lists every line of the order,
also a line outside the supplier's categories."""
from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, List, Optional

from motor_ai_sim.production import board_sets, models, order as O, order_send as OS, scope, store


def _line(ln: dict) -> str:
    name = ln["name"]["en"] or ln["name"]["zh"] or ln["part_id"]
    zh = ln["name"]["zh"]
    return "%02d  %s%s  x %s" % (ln["position"], name, (" / " + zh) if zh and zh != name else "", ln["qty"])


def message_text(order: dict, die: str, config: str, product_type: str = "motor", mailed: bool = True) -> Dict[str, str]:
    """The message of the order thread: English and Chinese, facts only, no price.  ``mailed``: the sentence "the order sheet and the drawings
    were sent to you by e-mail" is in it only when that mail really went out (no false statement to a supplier)."""
    number = order.get("number") or order["id"][-8:]
    lines = "\n".join(_line(ln) for ln in order.get("lines") or [])
    note = str(order.get("supplier_note") or "").strip()                     # the note TO the supplier; the internal note never leaves
    count_en = (" - " + O.count_text(order.get("motors", 1), product_type)["en"]) if product_type == "motor" else ""
    count_zh = (" - " + O.count_text(order.get("motors", 1), product_type)["zh"]) if product_type == "motor" else ""
    mail_en = " The order sheet and the drawings were sent to you by e-mail." if mailed else ""
    mail_zh = "订单表和图纸已通过电子邮件发送给您。" if mailed else ""
    en = ("Order %s has been placed with you - %s / %s%s.\n\nLines:\n%s%s\n\nPlease confirm the order and enter your price for every line "
          "(Quotes tab, or answer here).%s No prices in this message.") % (number, die, config, count_en, lines, ("\n\nNote: " + note) if note else "", mail_en)
    zh = ("订单 %s 已下给贵公司 - %s / %s%s。\n\n清单：\n%s%s\n\n请确认订单，并为每一行填写价格（“报价”页，或在此回复）。%s"
          "本消息不含价格。") % (number, die, config, count_zh, lines, ("\n\n备注：" + note) if note else "", mail_zh)
    return {"en": en, "zh": zh}


def readers(production: dict, company: Optional[str]) -> List[str]:
    """The members of the order's supplier company (``scope.member_company``): who of the supplier reads the order thread."""
    if not company:
        return []
    out = []
    for m in (production or {}).get("members") or []:
        if isinstance(m, dict) and m.get("role") == "oem":
            em = str(m.get("email") or "").strip().lower()
            if em and scope.member_company(em, production) == company:
                out.append(em)
    return out


def digest(order: dict, mail: Dict[str, Any], message: Dict[str, Any]) -> str:
    """What the confirmation is about, besides the editable CC / subject / body: the order (supplier, lines, quantities, notes to the supplier),
    the files that go out, the recipient and the message.  A change of any of them after the preview refuses the place step.

    The order sheet (``order.xlsx``) is NOT in it by its bytes: the workbook carries the time it was made, so its size and hash differ between
    the preview and the click (a refused place step the person cannot explain).  It is made from the order, which is in the basis line by line.
    The package is in it by its sha256: it is made from the parts' files with their stored times, so the same files give the same zip."""
    basis = {"order": order.get("id"), "status": order.get("status"), "supplier": (order.get("supplier") or {}).get("id"),
             "motors": order.get("motors"), "note": order.get("supplier_note") or "",
             "lines": [[ln.get("part_id"), ln.get("qty")] for ln in order.get("lines") or []],
             "files": [[f.get("name"), f.get("sha256")] for f in mail.get("files") or [] if f.get("kind") == "package"], "to": mail.get("to"),
             "message": message}
    return hashlib.sha256(json.dumps(basis, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:24]


class PlaceError(Exception):
    def __init__(self, code: str, message: str, status: int = 422):
        super().__init__(message)
        self.code, self.status = code, status


def is_agent(user: dict) -> bool:
    from motor_ai_sim import users
    return user.get("kind") == "agent" or users.is_agent(str(user.get("email") or ""))


def preview(die: str, config: str, order: dict, user: dict, production: dict) -> Dict[str, Any]:
    """Everything the place window shows: the mail (as ``order_send.preview``), whether it can go (``mail.can_send`` / ``mail.disabled``), the
    message of the order thread, who of the supplier reads it, and the ``digest`` the place step must send back."""
    mail = OS.preview(die, config, order, user, production)
    # both texts, shown by the window for the state of its "Send this e-mail" box; the one posted follows what really happened to the mail
    message = {"mail": message_text(order, die, config, models.product_type_of(production), True),
               "no_mail": message_text(order, die, config, models.product_type_of(production), False)}
    company = str((order.get("supplier") or {}).get("id") or "")
    who = readers(production, company)
    reasons = []
    if order.get("status") != "draft":
        reasons.append("not_draft")
    if not company:
        reasons.append("no_supplier")
    if is_agent(user):
        reasons.append("agent")
    if board_sets.open_questions(die, config, order):
        reasons.append("board")
    return {"mail": mail, "message": message, "readers": who, "readers_missing": not who, "digest": digest(order, mail, message),
            "disabled": reasons, "can_place": not reasons}


def post_message(die: str, config: str, order: dict, author: str, message: Dict[str, str]) -> Dict[str, Any]:
    """The message in the order's own thread (made on first use, one per order); the text is ours, so it is stored as confirmed in both languages."""
    bil = models.normalize_bilingual({**message, "src_lang": "en", "status": {"en": "confirmed", "zh": "confirmed"}})
    msg = models.normalize_message({"author_email": author, "src_lang": "en", "text": bil})
    made: Dict[str, Any] = {}

    def mut(d):
        rows = d.setdefault("threads", [])
        thread = next((t for t in rows if isinstance(t, dict) and t.get("order_id") == order["id"]), None)
        if thread is None:
            thread = models.normalize_thread({"order_id": order["id"], "order_number": order.get("number") or "",
                                              "supplier_company": str((order.get("supplier") or {}).get("id") or "")})
            rows.append(thread)
            made["new"] = True
        thread.setdefault("messages", []).append(msg)
        made["thread"] = thread["id"]

    store.mutate_file(die, config, "threads.json", mut)
    return {"thread_id": made["thread"], "message_id": msg["id"], "new_thread": bool(made.get("new"))}
