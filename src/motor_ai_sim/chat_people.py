"""Suggestions while an administrator types a name or an address in the chat (owner 2026-12-25).  Contract: docs/CHAT_PEOPLE_SEARCH.md.

Who asks is decided here, not by the chat: only an administrator of AeroStator gets people.  Anybody else, an unknown id included, gets the
answer of a search that found nothing, after the same reads.  What was typed and what was found never reaches the log.
"""
from __future__ import annotations

import logging
import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

from motor_ai_sim.auth_email import Limiter

log = logging.getLogger(__name__)

MAX_ROWS = 8
Q_MAX = 64
RETRY_S = 10
#: one letter is one call: 120 a minute per person, then a pause
PER_PERSON = Limiter(max_hits=120, window_s=60.0, lock_s=float(RETRY_S))

_SPLIT = re.compile(r"[\s,·・•\-‐-―]+")
#: a Chinese name is written with or without a space: family and given name may start at any character of it
_HAN = re.compile(r"[㐀-䶿一-鿿豈-﫿\U00020000-\U0003ffff]")


def fold(text: Any) -> str:
    """Letters as they are compared: no case, no marks above them, one width."""
    flat = unicodedata.normalize("NFKD", str(text or "")).casefold()
    return "".join(c for c in unicodedata.normalize("NFKD", flat) if unicodedata.category(c) != "Mn").strip()


def _words(folded: str) -> List[str]:
    return [w for w in _SPLIT.split(folded) if w]


def _starts(folded_name: str) -> List[str]:
    """The name from every place where a part of it begins."""
    words = _words(folded_name)
    out = ["".join(words)] if _HAN.search(folded_name) else []
    for w in words:
        out.append(w)
        out += [w[i:] for i in range(1, len(w)) if _HAN.match(w[i])]
    return out


def matches(q: str, name: str, email: str) -> bool:
    """``q``, ``name`` and ``email`` folded: the beginning of the address, or every word of ``q`` begins a part of the name."""
    if email.startswith(q):
        return True
    parts, typed = _starts(name), _words(q)
    return bool(typed) and all(any(p.startswith(w) for p in parts) for w in typed)


def _in_order(rec: Any) -> bool:
    from motor_ai_sim import users as U
    return isinstance(rec, dict) and not rec.get("disabled") and rec.get("kind") != "agent" and U.is_verified(rec)


def _is_admin(email: str, rec: Optional[Dict[str, Any]]) -> bool:
    """An administrator who may sign on to our other applications (``oidc._account``)."""
    from motor_ai_sim import auth, oidc, users as U
    here = oidc._here(email, rec or {})
    return bool(here and _in_order(rec) and not U.needs_own_password(rec)
                and (rec.get("role") == "admin" or auth.allowlist_elevates(email, rec)))


def _asker(accounts: Dict[str, Any], person: Optional[str], email: Optional[str]) -> Tuple[str, Optional[Dict[str, Any]]]:
    """The account of the one who types: by the id of the single sign-in, or by the address (exactly one is given)."""
    from motor_ai_sim import users as U
    wanted = U._norm(email or "")
    found: Tuple[str, Optional[Dict[str, Any]]] = ("", None)
    for e, r in accounts.items():
        if isinstance(r, dict) and (r.get("account_id") == person if person else e == wanted):
            found = (e, r)
    return found


def search(q: str, *, person: Optional[str] = None, email: Optional[str] = None) -> List[Dict[str, str]]:
    """At most ``MAX_ROWS`` people ``{name, email}`` for the one who types.  Raises ``users.StoreUnavailable``."""
    from motor_ai_sim import oidc, users as U
    accounts = U._load()
    asker, asker_rec = _asker(accounts, person, email)
    allowed = _is_admin(asker, asker_rec)
    typed = fold(q)
    hits = []
    for address, rec in accounts.items():
        if not _in_order(rec):
            continue
        name = U.clean_person_name(rec.get("name"), address)
        by_name = fold(name)
        if typed and matches(typed, by_name, fold(address)):
            first = by_name.startswith(typed) or fold(address).startswith(typed)
            hits.append((not first, by_name or fold(address), address, name, rec))
    rows: List[Dict[str, str]] = []
    for _later, _by, address, name, rec in sorted(hits, key=lambda h: h[:3]):
        if len(rows) == MAX_ROWS:
            break
        if oidc._here(address, rec):
            rows.append({"name": name, "email": address})
    who = (asker_rec or {}).get("account_id") or "unknown"
    if not allowed:
        rows = []
    elif who == "unknown":
        who = U.ensure_account_id(asker)                           # the log names an administrator by the id, never by the address
    log.info("chat people search: person %s, found %d", who, len(rows))
    return rows
