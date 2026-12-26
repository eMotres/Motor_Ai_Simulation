"""How long the body of a request without a sign-in may be.

The addresses that answer without a sign-in (``auth.anonymous_allowed``) take short messages; a body is read and parsed as a
whole before the route sees it.  So a longer one is answered 413 here, before anybody reads it.  A signed-in caller keeps the
size the web server allows: a long conversation is sent whole.

Not looked at here: an uploaded file (multipart goes to a temporary file as it arrives), and the channels that read the raw
bytes themselves, after a token or up to a limit of their own.
"""
from __future__ import annotations

import json
import logging
from typing import Optional

log = logging.getLogger(__name__)

#: A question to the help chat with its last answers is a few kilobytes.
MAX_OPEN_BODY = 256 * 1024
#: The other region relays one mail with its attachments, or one question (``regions/relay.py``: 2 MiB of mail).
MAX_PEER_BODY = 4 * 1024 * 1024
_PEER = "/api/peer/"
_OWN_LIMIT = ("/api/nodes/", "/api/integrations/chat/")


class _TooLong(Exception):
    pass


def _header(scope, name: bytes) -> str:
    return next((v.decode("latin-1") for k, v in scope.get("headers") or () if k.lower() == name), "")


def limit_for(scope) -> Optional[int]:
    """The number of bytes this request may carry, or None: not limited here."""
    from motor_ai_sim.auth import anonymous_allowed
    method, path = str(scope.get("method") or ""), str(scope.get("path") or "")
    if method in ("GET", "HEAD", "OPTIONS") or not path.startswith("/api/") or not anonymous_allowed(path, method):
        return None
    if path.startswith(_PEER):
        return MAX_PEER_BODY
    if path.startswith(_OWN_LIMIT) or _header(scope, b"content-type").strip().lower().startswith("multipart/form-data"):
        return None
    return MAX_OPEN_BODY


def _signed_in(scope) -> bool:
    from motor_ai_sim import auth
    authorization = _header(scope, b"authorization")
    return bool(authorization) and (auth.resolve_user(authorization) is not None or auth._has_service_token(authorization))


async def _refuse(scope, send, limit: int) -> None:
    log.warning("body limit: refused %s %s (over %d bytes)", scope.get("method"), str(scope.get("path") or "")[:60], limit)
    body = json.dumps({"detail": f"The request is too large: at most {limit // 1024} KB here.", "code": "http.413",
                       "params": {}}).encode("utf-8")
    await send({"type": "http.response.start", "status": 413,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
                            (b"connection", b"close")]})
    await send({"type": "http.response.body", "body": body})


class OpenBodyLimitMiddleware:
    """Pure ASGI: 413 for a body over ``limit_for``, by its declared length or counted as it arrives."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        limit = limit_for(scope) if scope.get("type") == "http" else None
        if limit is None:
            await self.app(scope, receive, send)
            return
        declared = _header(scope, b"content-length")
        if declared.isdigit():
            if int(declared) > limit and not _signed_in(scope):
                await _refuse(scope, send, limit)
            else:
                await self.app(scope, receive, send)
            return
        read, over, started = 0, False, False

        async def counted():
            nonlocal read, over
            message = await receive()
            if message.get("type") == "http.request":
                read += len(message.get("body") or b"")
                if read > limit and not _signed_in(scope):
                    over = True
                    raise _TooLong
            return message

        async def noted(message):
            nonlocal started
            if over and not started:
                return                                          # the route's own answer to a body it could not read
            started = started or message.get("type") == "http.response.start"
            await send(message)

        try:
            await self.app(scope, counted, noted)
        except Exception:                                       # noqa: BLE001 - what became of _TooLong on its way out
            if not over or started:
                raise
        if over and not started:
            await _refuse(scope, send, limit)


def install(app) -> None:
    """Inside CORS, outside the role gate and everything that may read the body."""
    app.add_middleware(OpenBodyLimitMiddleware)
