"""``recorded: false`` in the answer of a request whose filing the take rule refused (owner 2026-11-30: a refused result must not be silent).

``duty_results.record`` never raises - the solve that made the result is a success - so the caller used to believe the result was stored.  A refused filing
notes itself on the request (``run_recording.note_not_recorded``); this middleware, around every request, turns the note into
  * ``recorded: false`` and ``not_recorded: {code: take_required | held_by, message, holder, label, purpose, motor}`` in a JSON-object answer, and
  * the headers ``X-Not-Recorded: <code>`` and ``X-Not-Recorded-Holder`` (the web client shows its line from the header, without reading the body).
A request with no refusal is passed through untouched and unbuffered; only an answer that carries a refusal is buffered to be completed.  The list is the same
object in the threadpool thread and in a queued job (the context is copied by reference), so a result filed by a worker for a request that waits is covered too.
"""
from __future__ import annotations

import json
from typing import Any

from motor_ai_sim import run_recording as _rr


class NotRecordedMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        token = _rr.begin_not_recorded()
        held: dict[str, Any] = {"start": None, "buffer": [], "active": False}

        async def wrapped(message):
            kind = message.get("type")
            if kind == "http.response.start":
                notes = _rr.not_recorded()
                headers = [(k, v) for k, v in message.get("headers", [])]
                if notes:
                    first = notes[0]
                    headers.append((b"x-not-recorded", str(first.get("code") or "").encode("latin-1", "replace")))
                    headers.append((b"x-not-recorded-holder", str(first.get("holder") or "").encode("latin-1", "replace")))
                    is_json = any(k.lower() == b"content-type" and b"json" in v.lower() for k, v in headers)
                    if is_json and int(message.get("status", 200)) < 300:
                        held["start"] = {**message, "headers": headers}
                        held["active"] = True
                        return
                    await send({**message, "headers": headers})
                    return
                await send(message)
                return
            if kind == "http.response.body" and held["active"]:
                held["buffer"].append(message.get("body", b""))
                if message.get("more_body"):
                    return
                body = b"".join(held["buffer"])
                notes = _rr.not_recorded()
                try:
                    doc = json.loads(body)
                    if isinstance(doc, dict):
                        doc["recorded"] = False
                        doc["not_recorded"] = notes[0]
                        if len(notes) > 1:
                            doc["not_recorded_all"] = notes
                        body = json.dumps(doc, ensure_ascii=False).encode("utf-8")
                except ValueError:
                    pass
                start = held["start"]
                start["headers"] = [(k, v) for k, v in start["headers"] if k.lower() != b"content-length"] + [(b"content-length", str(len(body)).encode())]
                await send(start)
                await send({"type": "http.response.body", "body": body})
                held["active"] = False
                return
            await send(message)

        try:
            await self.app(scope, receive, wrapped)
        finally:
            _rr.end_not_recorded(token)
