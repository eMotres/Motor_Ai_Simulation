"""What the chat server asks AeroStator, server to server, never from a browser; the signature is ``chat_calls``.

    POST /api/integrations/chat/people/status    are these accounts still in order, and from when on do old sign-ins and keys not count
                                                 (``sign_on_people``; docs/OPENID_CONNECT.md)
"""
from __future__ import annotations

import json
from typing import Any, Dict

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from motor_ai_sim import chat_calls as CC

PREFIX = "/api/integrations/chat"
router = APIRouter(prefix=PREFIX, tags=["chat-integration"], include_in_schema=False)

_NO_STORE = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
_MAX_PEOPLE = 200
#: 200 ids of 128 characters are about 26 KB
_MAX_BODY = 64 * 1024


def _refusal(e: CC.Refused) -> JSONResponse:
    return JSONResponse({"error": e.code}, status_code=e.status, headers=_NO_STORE)


def _body(raw: bytes) -> Dict[str, Any]:
    try:
        d = json.loads(raw)
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


@router.post("/people/status")
async def people_status(request: Request):
    try:
        raw = await CC.read_body(request, _MAX_BODY)
        d = _body(raw)
        n, subs = d.get("n"), d.get("subs")
        CC.verify("POST", CC.target_of(request), request.headers, n if isinstance(n, str) else "", raw)
        if set(d) != {"n", "subs"} or not isinstance(subs, list) or len(subs) > _MAX_PEOPLE \
                or not all(isinstance(s, str) and 0 < len(s) <= 128 for s in subs):
            raise CC.Refused(422, "bad_request")
        return JSONResponse({"people": await run_in_threadpool(_status, subs)}, headers=_NO_STORE)
    except CC.Refused as e:
        return _refusal(e)


def _status(subs: list) -> Dict[str, Dict[str, Any]]:
    from motor_ai_sim import oauth, sign_on_people, users
    try:
        return sign_on_people.status("chat", subs)
    except (oauth.OAuthError, users.StoreUnavailable) as e:
        raise CC.Refused(503, "unavailable") from e
