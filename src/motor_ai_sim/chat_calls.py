"""Signed calls of the chat server (docs/CHAT_PROJECT_FILES.md, docs/OPENID_CONNECT.md): who called, and for which person.

Every call carries two headers::

    X-Aerostator-Timestamp   unix seconds, at most 300 s off
    X-Aerostator-Signature   sha256=<hex HMAC-SHA256(secret, text)>

    text = "chat>aerostator" \\n METHOD \\n path with query, as sent \\n timestamp \\n sha256 hex of the body

The query names the person (``person`` = the ``sub`` of the single sign-in), the agent acting for that person (``agent``, optional) and a
random ``n`` that is never accepted twice, so all of it is under the signature; a call with a body carries ``n``
there.  The signature says only that the CHAT asked; what the person may read is decided by the same rules as on the site
(``development/access.py``).

The secret is ``MOTRES_CHAT_CALLS_SECRET``: its own, not the one of the regions nor of the event stream.  Not set: every route is a 404.
"""
from __future__ import annotations

import contextlib
import hashlib
import hmac
import logging
import os
import re
import threading
import time
from typing import Any, Dict, Iterator, Mapping, Optional

log = logging.getLogger(__name__)

H_TS = "X-Aerostator-Timestamp"
H_SIG = "X-Aerostator-Signature"
DIRECTION = "chat>aerostator"
SKEW_S = 300
#: a secret shorter than this is a mistake in the env file and counts as not set
SECRET_MIN = 32
#: the numbers seen live in this process: a call signed before it started may have been used already, two seconds are left for the clocks
_STARTED = time.time()
_START_SLACK_S = 2.0

_N = re.compile(r"[A-Za-z0-9_-]{16,64}")
_AGENT_MAX = 80
_SEEN: Dict[str, float] = {}
_SEEN_LOCK = threading.Lock()
_SEEN_MAX = 20000


class Refused(Exception):
    """``status`` and the ``code`` the chat translates (``{"error": code}``)."""

    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status, self.code = status, code


def secret() -> str:
    value = os.environ.get("MOTRES_CHAT_CALLS_SECRET", "").strip()
    if value and len(value) < SECRET_MIN:
        log.error("chat calls: MOTRES_CHAT_CALLS_SECRET is shorter than %d characters - the routes stay closed", SECRET_MIN)
        return ""
    return value


def reset_seen() -> None:
    with _SEEN_LOCK:
        _SEEN.clear()


def signature(key: str, method: str, target: str, ts: str, body_sha256: str) -> str:
    text = "\n".join((DIRECTION, method.upper(), target, ts, body_sha256)).encode("utf-8")
    return "sha256=" + hmac.new(key.encode("utf-8"), text, hashlib.sha256).hexdigest()


async def read_body(request: Any, limit: int) -> bytes:
    """The body of a call, never more than ``limit`` bytes of it: it is read before anybody knows who sent it.  404 while no secret is
    set, 413 ``too_large``."""
    if not secret():
        raise Refused(404, "not_found")
    declared = request.headers.get("content-length") or ""
    if declared.isdigit() and int(declared) > limit:
        raise Refused(413, "too_large")
    raw = bytearray()
    async for part in request.stream():
        raw += part
        if len(raw) > limit:
            raise Refused(413, "too_large")
    return bytes(raw)


def verify(method: str, target: str, headers: Mapping[str, str], n: str, body: bytes = b"", *, now: Optional[float] = None) -> None:
    """Raises ``Refused``: 404 while no secret is set, else 401 ``stale`` / ``bad_signature`` / ``replay``.  ``n`` is remembered only
    after a valid signature, so a stranger cannot use up a real one."""
    key = secret()
    if not key:
        raise Refused(404, "not_found")
    ts, sig = headers.get(H_TS) or "", headers.get(H_SIG) or ""
    want = signature(key, method, target, ts, hashlib.sha256(body).hexdigest())
    if not hmac.compare_digest(sig.encode("utf-8"), want.encode("utf-8")):
        raise Refused(401, "bad_signature")
    t = time.time() if now is None else now
    if not re.fullmatch(r"[0-9]{1,12}", ts) or abs(t - int(ts)) > SKEW_S or int(ts) < _STARTED - _START_SLACK_S:
        raise Refused(401, "stale")
    if not _N.fullmatch(n or ""):
        raise Refused(422, "bad_request")
    with _SEEN_LOCK:
        for k in [k for k, until in _SEEN.items() if until < t]:
            del _SEEN[k]
        if n in _SEEN:
            raise Refused(401, "replay")
        if len(_SEEN) >= _SEEN_MAX:
            raise Refused(429, "too_many")
        _SEEN[n] = int(ts) + SKEW_S + 1


def clean_agent(label: Optional[str]) -> str:
    """The agent's name for the log rows; "" = the person asks."""
    if label is None:
        return ""
    if not label.strip() or len(label) > _AGENT_MAX or not label.isprintable():
        raise Refused(422, "bad_request")
    return label.strip()


def person(sub: str) -> Dict[str, Any]:
    """The account behind ``sub`` as a signed-in caller ({uid, email, role}), by the rules of the single sign-in: it exists, is enabled,
    is a person with a confirmed address, and its home is here."""
    from motor_ai_sim import users
    try:
        email = users.email_of_account_id(sub)
    except users.StoreUnavailable as e:
        raise Refused(503, "unavailable") from e
    return person_at(email or "")


def person_at(email: str) -> Dict[str, Any]:
    """The same for somebody the chat knows only by the address Google has confirmed (no single sign-in yet)."""
    from motor_ai_sim import auth, oidc, users
    try:
        rec = oidc._account(email) if email else None
    except oidc.ElsewhereError:
        rec = None
    except (oidc.Unavailable, users.StoreUnavailable) as e:
        raise Refused(503, "unavailable") from e
    user = auth.agent_user_for(email) if rec else None
    if not user:
        raise Refused(403, "no_person")
    return user


@contextlib.contextmanager
def acting(user: Dict[str, Any], agent: str) -> Iterator[None]:
    """An agent reads with the rights of an agent of this person (no internal documents, no prices), a person with his own."""
    from motor_ai_sim import auth
    if not agent:
        yield
        return
    with auth.use_agent_user(user):
        yield


def trace(agent: str) -> Dict[str, str]:
    """What the log rows of a file say in addition to the person."""
    return {"via": "chat", **({"agent": agent} if agent else {})}


def target_of(request: Any) -> str:
    """Path and query of a request exactly as sent."""
    raw = request.scope.get("raw_path") or str(request.scope.get("path") or "").encode("utf-8")
    query = request.scope.get("query_string") or b""
    return (raw + (b"?" + query if query else b"")).decode("latin-1")
