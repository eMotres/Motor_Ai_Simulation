"""The one letter the chat asks for: somebody was added to a project of the chat (owner 2026-12-23).  Contract: docs/CHAT_LETTERS.md.

The text is fixed here, in English and then in Chinese; the chat fills in three names and nothing else, and the only link is the address of the chat.
Every ``letter_id`` is one letter: the store beside ``users.json`` remembers it for ``KEEP_S`` with hashes only (the request, the address),
and the daily limits are counted from the same rows, so a restart forgets neither.  A letter to an address that gets no mail from us (an
agent account, ``mail_do_not_write.txt``) is counted and answered like any other: the answer says nothing about the address.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
import uuid
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Dict, Optional

log = logging.getLogger(__name__)

CHAT_URL = "https://chat.aerostator.com"
SUBJECT = 'Invitation to the project "{project}" in AeroStator Chat / 邀请您加入 AeroStator Chat 项目“{project}”'
#: One letter for everybody (coordinator and owner, 2026-12-26): the chat lets in by an AeroStator account or by Google with the same address, and
#: who has neither registers through the chat's own sign-in page.  English, then the same in Chinese; the buttons are named as on the pages.
TEXT = """Hello,

{invited_by} invites you to the project "{project}" in AeroStator Chat.

Open the chat: """ + CHAT_URL + """
Sign in with your AeroStator account or with Google, using this e-mail address: {email}
No AeroStator account yet? Press "Sign in with AeroStator", then "Create account", and register with the same address.

If you did not expect this letter, you can ignore it.

您好，

{invited_by} 邀请您加入 AeroStator Chat 中的项目“{project}”。

打开聊天： """ + CHAT_URL + """
请使用此邮箱地址，通过您的 AeroStator 账户或 Google 登录：{email}
还没有 AeroStator 账户？请点击“使用 AeroStator 登录”，然后点击“创建账户”，并使用同一邮箱地址注册。

如果您没有预料到这封邮件，可以忽略它。

AeroStator Chat
"""
FIELDS = ("project", "invited_by", "email")

NAME_MAX = 200
DAY_S = 86400
PER_ADDRESS, PER_DAY = 3, 60
KEEP_S = 90 * DAY_S
#: a letter still "sending" after this long belongs to a process that is gone: it may be asked for again
SENDING_S = 600

#: one plain address: no display name, no list, no quoting
_EMAIL = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z][A-Za-z0-9-]*[A-Za-z0-9]")
#: what a mail program turns into a link: the letter has one link, and it is ours
_LINK = re.compile(r"://|\bwww\.|\w\.[a-z]{2,}/|\w\.(?:com|net|org|info|biz|io|ai|app|dev|co|me|cc|eu|us|uk|de|fr|ru|cn|xyz|top|site|online"
                   r"|link|shop|club|live|pro|рф)\b", re.IGNORECASE)


class Refused(Exception):
    def __init__(self, status: int, code: str, retry_after: int = 0) -> None:
        super().__init__(code)
        self.status, self.code, self.retry_after = status, code, retry_after


def template() -> Dict[str, Any]:
    return {"subject": SUBJECT, "text": TEXT, "url": CHAT_URL, "fields": list(FIELDS)}


def check(d: Dict[str, Any]) -> Dict[str, str]:
    """The four fields of a request, checked; anything else is a 422."""
    if set(d) != {"letter_id", *FIELDS} or not all(isinstance(v, str) for v in d.values()):
        raise Refused(422, "bad_request")
    try:
        letter_id = str(uuid.UUID(d["letter_id"]))
    except ValueError:
        letter_id = ""
    if not letter_id or letter_id != d["letter_id"].lower():
        raise Refused(422, "bad_request")
    for k in ("project", "invited_by"):
        v = d[k]
        if not v.strip() or v != v.strip() or len(v) > NAME_MAX or not v.isprintable():
            raise Refused(422, "bad_request")
        if _LINK.search(v):
            raise Refused(422, "link_in_name")
    if len(d["email"]) > 254 or not _EMAIL.fullmatch(d["email"]):
        raise Refused(422, "bad_email")
    return {**d, "letter_id": letter_id}


def compose(d: Dict[str, str]) -> EmailMessage:
    from motor_ai_sim import auth_email as E
    names = {k: d[k] for k in FIELDS}
    msg = EmailMessage()
    msg["From"] = E.mail_from()
    msg["To"] = d["email"]
    msg["Subject"] = SUBJECT.format(**names)
    msg.set_content(TEXT.format(**names))
    return msg


def _dir() -> Path:
    from motor_ai_sim import users as U
    return Path(U._USERS_FILE).parent


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _no_mail(msg: EmailMessage, email: str) -> bool:
    """Does this address get no mail from us?  ``mail_do_not_write.txt``: one address or ``@domain`` per line, ``#`` starts a comment.
    A list that is there and cannot be read refuses the letter: nobody is written to by mistake."""
    from motor_ai_sim import users as U
    try:
        if U.contains_agent_recipient(msg):
            return True
        lines = (_dir() / "mail_do_not_write.txt").read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return False
    except Exception as e:
        log.warning("chat letters: who gets no mail could not be read (%s)", type(e).__name__)
        raise Refused(503, "unavailable") from e
    listed = {ln.split("#", 1)[0].strip().lower() for ln in lines}
    return email.lower() in listed or "@" + email.lower().rsplit("@", 1)[1] in listed


def _change(fn) -> None:
    from motor_ai_sim.json_store import mutate_json

    def _fn(doc):
        doc = doc if isinstance(doc, dict) else {}
        fn(doc.setdefault("letters", {}))
        return doc
    try:
        mutate_json(_dir() / ".chat_letters.json", _fn, default={}, indent=0)
    except Refused:
        raise
    except Exception as e:
        log.warning("chat letters: the store was not written (%s)", type(e).__name__)
        raise Refused(503, "unavailable") from e


def _wait(times: list, cap: int, now: float) -> int:
    """Seconds until one more letter fits, 0 = now."""
    recent = sorted(t for t in times if now - t < DAY_S)
    return 0 if len(recent) < cap else max(1, int(recent[len(recent) - cap] + DAY_S - now) + 1)


def _reserve(d: Dict[str, str], now: float) -> bool:
    """Takes the ``letter_id`` -> is there a letter to send (False: it has gone out already).  One writer at a time, over all processes."""
    body, to, hit = _sha(json.dumps(d, sort_keys=True)), _sha(d["email"].lower()), {"send": True}

    def _fn(rows):
        for k in [k for k, r in rows.items() if now - r["at"] >= KEEP_S]:
            del rows[k]
        row = rows.get(d["letter_id"])
        if row is not None and row["body"] != body:
            raise Refused(409, "id_reused")
        if row is not None and row["state"] == "done":
            hit["send"] = False
            return
        if row is not None and row["state"] == "sending" and now - row["at"] < SENDING_S:
            raise Refused(503, "in_progress", 30)
        counted = [r for k, r in rows.items() if r["state"] != "failed" and k != d["letter_id"]]
        wait = max(_wait([r["at"] for r in counted if r["to"] == to], PER_ADDRESS, now), _wait([r["at"] for r in counted], PER_DAY, now))
        if wait:
            raise Refused(429, "too_many", wait)
        rows[d["letter_id"]] = {"body": body, "to": to, "at": now, "state": "sending"}
    _change(_fn)
    return hit["send"]


def _finish(letter_id: str, state: str) -> None:
    def _fn(rows):
        if letter_id in rows:
            rows[letter_id]["state"] = state
    _change(_fn)


def _record(d: Dict[str, str], ok: bool, error: str = "") -> None:
    """One line in the audit log; the address as in the other line about mail there (``relay.mail``): its SHA-256."""
    from motor_ai_sim import admin_audit as AA
    AA.record("chat", "chat.letter", d["letter_id"], details={
        "ok": ok, "error": error, "project": d["project"], "invited_by": d["invited_by"], "to_sha256": _sha(d["email"].lower())})


def send(d: Dict[str, Any], *, now: Optional[float] = None) -> Dict[str, str]:
    """One letter, once.  Blocks for the hand-over to the mail server (or to the other region's, ``auth_email.deliver``)."""
    from motor_ai_sim import auth_email as E
    d = check(d)
    answer = {"letter_id": d["letter_id"], "status": "accepted"}
    msg = compose(d)
    skip = _no_mail(msg, d["email"])
    if not _reserve(d, time.time() if now is None else now):
        return answer
    if skip:
        _record(d, False, "no_mail_to_this_address")
    else:
        try:
            E.deliver(msg)
        except Exception as e:                               # noqa: BLE001 - whatever the mail server says: the letter has not gone out
            _record(d, False, type(e).__name__)
            _finish(d["letter_id"], "failed")
            raise Refused(502, "mail_failed") from e
        _record(d, True)
    try:
        _finish(d["letter_id"], "done")
    except Refused:
        log.error("chat letters: letter %s went out and is not marked as sent", d["letter_id"])
    return answer
