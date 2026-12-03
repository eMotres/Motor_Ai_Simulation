"""A top-level message of a Discussion thread is a REMARK with a state, like a review comment (owner 2026-12-03).  The state lives on the remark itself (``state``,
``state_by``, ``state_at``, ``fixed_in``); a message without it is open, so every older message reads as an open remark and nothing is migrated.  Every change is
also written into the thread as a system line (``state_change``) under the remark."""
from __future__ import annotations

import re
from typing import Any, Optional

from motor_ai_sim.production import models

#: The states, in ONE list (owner 2026-12-03: "accepted" dropped; one more can go the same way).  A stored value outside it reads as open.
STATES = ("open", "fixed", "rejected", "answered")


def state_of(message: dict) -> str:
    s = str((message or {}).get("state") or "open")
    return s if s in STATES else "open"


_OLD_NOTICE = re.compile(r"^Revision \S+ was published", re.IGNORECASE)


def is_system(message: Any) -> bool:
    """A notice the application wrote: flagged ``system``, or - a revision notice written before the flag existed - recognised by its English text (the same rule
    as the web's ``isSystemMessage``)."""
    if not isinstance(message, dict):
        return False
    if message.get("system") is True:
        return True
    text = message.get("text")
    return bool(isinstance(text, dict) and _OLD_NOTICE.match(str(text.get("en") or "")))


def is_remark(message: Any) -> bool:
    """A person's top-level message (not an answer, not a notice written by the application)."""
    return isinstance(message, dict) and not message.get("reply_to") and not is_system(message) and bool(message.get("id"))


def root_of(messages: list, message_id: str) -> Optional[dict]:
    """The remark that ``message_id`` belongs to: itself when it is one, else the top of its chain of answers; ``None`` when the id is unknown."""
    by_id = {m.get("id"): m for m in messages if isinstance(m, dict)}
    cur, seen = by_id.get(message_id), set()
    while cur is not None and cur.get("reply_to") and cur.get("id") not in seen:
        seen.add(cur.get("id"))
        cur = by_id.get(cur.get("reply_to"))
    return cur


def open_count(threads: list) -> int:
    return sum(1 for t in threads if isinstance(t, dict) for m in t.get("messages") or [] if is_remark(m) and state_of(m) == "open")


def may_set(new: str, *, is_editor: bool, actor: str, remark: dict) -> bool:
    """Editors (the owner, the engineers, the admins) set any state; the author of the remark may only reopen it (disagreement with the answer)."""
    if is_editor:
        return True
    return new == "open" and str(remark.get("author_email") or "").lower() == actor.lower()


def apply_state(thread: dict, remark: dict, new: str, actor: str, fixed_in: Optional[str]) -> Optional[dict]:
    """Set the state on ``remark`` and return the system line to append to the thread; ``None`` when nothing changes."""
    old = state_of(remark)
    fixed = (fixed_in or "") if new == "fixed" else ""
    if new == old and fixed == str(remark.get("fixed_in") or ""):
        return None
    remark["state"], remark["state_by"], remark["state_at"] = new, actor, models._now()
    if fixed:
        remark["fixed_in"] = fixed
    else:
        remark.pop("fixed_in", None)
    en = f"Remark state: {old} -> {new}" + (f" (revision {fixed})" if fixed else "")
    zh = f"状态：{old} -> {new}" + (f"（版本 {fixed}）" if fixed else "")
    bil = models.normalize_bilingual({"en": en, "zh": zh, "src_lang": "en", "status": {"en": "confirmed", "zh": "confirmed"}})
    return models.normalize_message({"author_email": actor, "src_lang": "en", "text": bil, "system": True, "reply_to": remark["id"],
                                     "state_change": {"from": old, "to": new, **({"fixed_in": fixed} if fixed else {})}})


# ── numbers (owner 2026-12-03) ───────────────────────────────────────────────
# Every remark has a permanent number in its production, running through ALL its threads (general and per part): #1, #2, ... in the order they were written.  The
# number is written into the message, under the lock of threads.json, and never changes or comes back.  A remark written before numbers existed gets its number
# the first time the threads are read or written (``assign_numbers``, by created_at); notices and answers have none (an answer is #7.1, #7.2 ... under its remark).

def _remark_rows(doc: dict) -> list:
    rows = []
    for ti, t in enumerate((doc or {}).get("threads") or []):
        if isinstance(t, dict):
            for mi, m in enumerate(t.get("messages") or []):
                if is_remark(m):
                    rows.append((str(m.get("created_at") or ""), ti, mi, m))
    return sorted(rows, key=lambda r: r[:3])


def _top_number(doc: dict) -> int:
    return max((int(m.get("number") or 0) for _, _, _, m in _remark_rows(doc) if isinstance(m.get("number"), int)), default=0)


def assign_numbers(doc: dict) -> bool:
    """Number the remarks that have none, oldest first, after the highest number in use.  True when something was written; a second pass writes nothing."""
    top, changed = _top_number(doc), False
    for _, _, _, m in _remark_rows(doc):
        if not isinstance(m.get("number"), int) or m["number"] < 1:
            top += 1
            m["number"], changed = top, True
    return changed


def next_number(doc: dict) -> int:
    return _top_number(doc) + 1


def item_label(messages: list, message_id: str) -> Optional[str]:
    """``"7"`` for remark #7, ``"7.2"`` for its second answer; a state line is labelled by its remark; ``None`` for an unnumbered remark or an unknown id."""
    root = root_of(messages, message_id)
    if root is None or not isinstance(root.get("number"), int):
        return None
    if root.get("id") == message_id:
        return str(root["number"])
    target = next((m for m in messages if isinstance(m, dict) and m.get("id") == message_id), None)
    if target is None or is_system(target):
        return str(root["number"])
    answers = [m for m in messages if isinstance(m, dict) and m is not root and not is_system(m) and (root_of(messages, m.get("id")) or {}).get("id") == root.get("id")]
    for i, m in enumerate(answers, 1):
        if m.get("id") == message_id:
            return f"{root['number']}.{i}"
    return str(root["number"])
