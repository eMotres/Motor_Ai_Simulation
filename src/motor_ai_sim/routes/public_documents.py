"""``GET /api/public/documents?motor=<sku>`` and ``GET /api/public/documents/{id}/file``: the manuals, declarations and datasheets of the public site.

Anonymous and read-only (GET / HEAD; ``auth._PUBLIC_DOCUMENT_PATH``), rate-limited per IP like ``routes/public_motors.py``.  What is public is the business of
``production/public_documents.py``; an unknown id and one that is not public (any more) get the same 404."""
from __future__ import annotations

import threading
import time
from typing import Dict, List, Tuple

from fastapi import APIRouter, HTTPException, Request, Response

from motor_ai_sim.client_ip import bucket as _counted
from motor_ai_sim.production import public_documents as PD
from motor_ai_sim.routes.support import client_ip

router = APIRouter(prefix="/api/public/documents", tags=["public"])

WINDOW_S = 600.0
#: requests per IP and window; the site's own server asks for many visitors, so the list is wider
MAX_HITS = {"list": 300, "file": 120}

_lock = threading.Lock()
_hits: Dict[Tuple[str, str], List[float]] = {}


def reset_limits() -> None:
    """Forget every counter (tests)."""
    with _lock:
        _hits.clear()


def _charge(what: str, request: Request) -> None:
    now, key = time.time(), (what, _counted(client_ip(request)) or "?")
    with _lock:
        hits = [t for t in _hits.get(key, ()) if now - t < WINDOW_S]
        over = len(hits) >= MAX_HITS[what]
        if not over:
            hits.append(now)
        _hits[key] = hits
        if len(_hits) > 5000:                                   # pragma: no cover
            for k in [k for k, v in _hits.items() if not v or now - v[-1] > WINDOW_S]:
                _hits.pop(k, None)
    if over:
        raise HTTPException(429, detail="Too many requests - try again in a few minutes.", headers={"Retry-After": str(int(WINDOW_S))})


@router.api_route("", methods=["GET", "HEAD"])
def list_public_documents(request: Request, response: Response, motor: str = ""):
    """The public documents of one shop SKU; an unknown SKU and one without documents both answer ``[]``."""
    _charge("list", request)
    response.headers["Cache-Control"] = "no-cache"              # a document taken down is gone at once
    return PD.public_list(motor)


@router.api_route("/{public_id}/file", methods=["GET", "HEAD"])
def get_public_document(request: Request, public_id: str):
    _charge("file", request)
    found = PD.public_file(public_id)
    if found is None:
        raise HTTPException(404, detail="Not found", headers={"Cache-Control": "no-store"})
    data, name, sha = found
    headers = {"ETag": '"%s"' % sha, "Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"}
    asked = {t.strip().removeprefix("W/") for t in (request.headers.get("if-none-match") or "").split(",")}
    if headers["ETag"] in asked or "*" in asked:
        return Response(status_code=304, headers=headers)
    return Response(data, media_type="application/pdf", headers={**headers, "Content-Disposition": 'inline; filename="%s"' % name})
