"""The parametric models of a development project, opened in the embedded SolidCraft editor (prototype, owner 2026-12-28).

``/api/projects/{project_id}/cad/models``:

* a model holds versions; a stored version is never rewritten and never deleted;
* a save is ALWAYS a new draft and names the version it was made from: a second window cannot cover somebody's work unseen (409);
* ``published`` is a mark on one version.  Only an administrator moves it, no file changes with it.

Reading a model means receiving its whole parametric source (the editor needs the text), so there is no reader outside MOTRES staff.
``may_read`` / ``may_edit`` decide for every call, here on the server.  Until the owner opens the prototype everybody but an administrator
gets 404 (``ENGINEERS_ALLOWED``: a constant of the code, no setting and nothing a request can send).

Catalogue motors keep their one store (``routes.cad_editor``) and are not copied here.
"""
from __future__ import annotations

import hashlib
import json
import secrets
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from motor_ai_sim.development import access, models, store
from motor_ai_sim.development import project_model3d as PM
from motor_ai_sim.development.project_uploads import flush_events, queue_event

router = APIRouter(prefix="/api/projects", tags=["development-cad"])

#: Opened to engineers only on the owner's own word (2026-12-28).
ENGINEERS_ALLOWED = False

INDEX = "cad/models.json"
FILES_DIR = "cad/files"
#: The editor takes at most 16 MiB of JSON in one call, and the design travels in it as a JSON string: with its quotes escaped.  A version is
#: measured the same way, so that whatever is stored here can be opened again.
MAX_JSON = 16 * 1024 * 1024 - 4 * 1024
MAX_REQUEST = MAX_JSON + 64 * 1024
MAX_MODELS = 200
MAX_VERSIONS = 2000
_TITLE_MAX = 120
_NOTE_MAX = 200
_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


# ── who may ───────────────────────────────────────────────────────────────────

def _admin(user: dict) -> bool:
    return access.is_engineer(user) and str(user.get("role") or "").lower() == "admin"


def _person(user: dict) -> bool:
    from motor_ai_sim import auth
    return not auth.solve_exempt_account(str(user.get("email") or user.get("uid") or ""))


def may_read(user: dict, project: dict) -> bool:
    """An administrator; after the prototype is opened, MOTRES staff (a person, never an agent account)."""
    return _admin(user) or (ENGINEERS_ALLOWED and access.is_staff(user) and _person(user) and access.can_view(user, project))


def may_edit(user: dict, project: dict) -> bool:
    """An administrator; after the prototype is opened, staff who are owner or engineer IN this project."""
    return _admin(user) or (may_read(user, project)
                            and access.membership(str(user.get("email") or ""), project) in ("owner", "engineer"))


def _open(request: Request, project_id: str, *, edit: bool = False) -> tuple[dict, dict]:
    user, project, _role, _staff = PM._context(request, project_id)
    if not may_read(user, project):
        raise HTTPException(status_code=404, detail="Not found")
    if edit and not may_edit(user, project):
        raise HTTPException(status_code=403, detail="Only the engineers of this project change its models")
    return user, project


# ── storage ───────────────────────────────────────────────────────────────────

def _rows(project_id: str) -> list[dict]:
    doc = store.load_json(project_id, INDEX, {"models": []})
    rows = doc.get("models") if isinstance(doc, dict) else None
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def _find(rows: list[dict], model_id: str) -> dict:
    for row in rows:
        if row.get("id") == model_id:
            return row
    raise HTTPException(status_code=404, detail="Model not found")


def _version(row: dict, number: int) -> dict:
    for v in row["versions"]:
        if v["number"] == number:
            return v
    raise HTTPException(status_code=404, detail="Version not found")


def _version_row(row: dict, v: dict) -> dict:
    return {**{k: v[k] for k in ("number", "at", "author", "note", "based_on", "size", "sha256")},
            "state": "published" if row.get("published") == v["number"] else "draft"}


def _model_row(row: dict) -> dict:
    return {"id": row["id"], "title": row["title"], "version": row["versions"][-1]["number"], "published": row.get("published")}


def _file(project_id: str, file_id: str):
    if not store.valid_file_id(file_id):
        raise HTTPException(status_code=404, detail="Version not found")
    return store.path_for(project_id) / FILES_DIR / file_id


def _put_file(project_id: str, content: bytes) -> str:
    from motor_ai_sim.private_files import chmod_private
    store.ensure_writable()
    file_id = secrets.token_urlsafe(16)
    path = _file(project_id, file_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(content)
    chmod_private(path)
    return file_id


def _new_version(number: int, file_id: str, content: bytes, user: dict, note: str) -> dict:
    return {"number": number, "file": file_id, "size": len(content), "sha256": hashlib.sha256(content).hexdigest(), "at": PM._now(),
            "author": PM._email(user), "note": note, "based_on": number - 1 or None}


def _change(project_id: str, mutator) -> Any:
    """``mutator(rows, doc)`` under the lock of the index; its audit row is written with the change."""
    result: dict = {}

    def apply(doc: dict) -> None:
        result["value"] = mutator(doc.setdefault("models", []), doc)

    store.mutate_json(project_id, INDEX, apply, default={"models": []})
    return result["value"]


def _flush(project_id: str) -> None:
    try:
        flush_events(project_id, INDEX)
    except OSError:
        raise HTTPException(status_code=503, detail="Audit log unavailable; try again later.")


def _flush_after(project_id: str) -> None:
    try:
        flush_events(project_id, INDEX)
    except Exception:                                       # noqa: BLE001 - the row stays pending, the next call writes it
        PM.log.exception("project cad: audit row left pending")


def _store_with_file(project_id: str, content: bytes, mutator) -> dict:
    """Write the file, then its row; without the row the file goes again (nobody has seen it)."""
    _flush(project_id)
    file_id = _put_file(project_id, content)
    try:
        out = _change(project_id, lambda rows, doc: mutator(rows, doc, file_id))
    except BaseException:
        _file(project_id, file_id).unlink(missing_ok=True)
        raise
    _flush_after(project_id)
    return out


# ── requests ──────────────────────────────────────────────────────────────────

async def _body(request: Request) -> dict:
    total, chunks = 0, []
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_REQUEST:
            raise HTTPException(status_code=413, detail="The design is larger than 16 MiB")
        chunks.append(chunk)
    try:
        body = json.loads(b"".join(chunks))
    except (UnicodeDecodeError, ValueError, RecursionError):
        body = None
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="The request must be a JSON object")
    return body


def _label(value: Any, limit: int, what: str) -> str:
    if value is not None and not isinstance(value, str):
        raise HTTPException(status_code=422, detail="%s must be text" % what)
    try:
        return models.clean_document_label(value or "", limit, what)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


def _design(text: Any) -> bytes:
    from motor_ai_sim.routes.cad_editor import _check_design
    content = _check_design(text)
    if len(json.dumps(text, ensure_ascii=False).encode("utf-8")) > MAX_JSON:
        raise HTTPException(status_code=413, detail="The design is larger than 16 MiB")
    # A linked design file is named in the text and is not in it: its source could not be read again from here.
    links = json.loads(text).get("links")
    if links:
        rows = links.values() if isinstance(links, dict) else links if isinstance(links, list) else ()
        names = sorted({str(x["path"])[:200] for x in rows if isinstance(x, dict) and x.get("path")})
        raise HTTPException(status_code=422, detail="This design links to other design files (%s); a project model holds everything in itself"
                            % (", ".join(names[:10]) or "without a name"))
    return content


def _number(value: Any, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise HTTPException(status_code=422, detail="%s must be a version number" % what)
    return value


# ── routes ────────────────────────────────────────────────────────────────────

@router.get("/{project_id}/cad/models")
def list_models(request: Request, project_id: str):
    user, project = _open(request, project_id)
    return JSONResponse({"models": [_model_row(r) for r in _rows(project_id)], "can_edit": may_edit(user, project),
                         "can_publish": _admin(user)}, headers=_HEADERS)


@router.post("/{project_id}/cad/models")
async def create_model(request: Request, project_id: str):
    """``title``, ``text`` (the design as the editor exports it), ``note``.  The first version is a draft like every other."""
    user, _project = _open(request, project_id, edit=True)
    body = await _body(request)
    title, note = _label(body.get("title"), _TITLE_MAX, "title"), _label(body.get("note"), _NOTE_MAX, "note")
    if not title:
        raise HTTPException(status_code=422, detail="title is required")
    content = await run_in_threadpool(_design, body.get("text"))

    def add(rows: list, doc: dict, file_id: str) -> dict:
        if len(rows) >= MAX_MODELS:
            raise HTTPException(status_code=409, detail="This project has the largest number of models already")
        row = {"id": secrets.token_urlsafe(12), "title": title, "published": None,
               "versions": [_new_version(1, file_id, content, user, note)]}
        rows.append(row)
        queue_event(doc, PM._email(user), "cad.create", "cad", row["id"], {"title": title, "sha256": row["versions"][0]["sha256"]})
        return _model_row(row)

    return JSONResponse(await run_in_threadpool(_store_with_file, project_id, content, add), headers=_HEADERS)


@router.get("/{project_id}/cad/models/{model_id}/versions")
def list_versions(request: Request, project_id: str, model_id: str):
    _open(request, project_id)
    row = _find(_rows(project_id), model_id)
    return JSONResponse({"versions": [_version_row(row, v) for v in reversed(row["versions"])]}, headers=_HEADERS)


@router.get("/{project_id}/cad/models/{model_id}/versions/{number}")
def read_version(request: Request, project_id: str, model_id: str, number: int):
    """The design text for the editor.  It is the source of the model, so the read is traced like a download."""
    user, _project = _open(request, project_id)
    row = _find(_rows(project_id), model_id)
    v = _version(row, number)
    try:
        content = _file(project_id, v["file"]).read_bytes()
    except OSError:
        raise HTTPException(status_code=404, detail="Version not found")
    if hashlib.sha256(content).hexdigest() != v["sha256"]:
        raise HTTPException(status_code=500, detail="The stored version is damaged; nothing was opened")
    PM._trace(request, user, project_id, {"id": v["file"], "name": "%s v%d" % (row["title"], number), "sha256": v["sha256"], "size": v["size"]},
              "project_cad_source")
    return JSONResponse({"title": row["title"], **_version_row(row, v), "format": "json", "text": content.decode("utf-8")}, headers=_HEADERS)


@router.put("/{project_id}/cad/models/{model_id}")
async def save_draft(request: Request, project_id: str, model_id: str):
    """``based_on`` (the newest version), ``text``, ``note``: a new draft.  The published version stays what it is."""
    user, _project = _open(request, project_id, edit=True)
    _find(_rows(project_id), model_id)
    body = await _body(request)
    based_on, note = _number(body.get("based_on"), "based_on"), _label(body.get("note"), _NOTE_MAX, "note")
    content = await run_in_threadpool(_design, body.get("text"))

    def add(rows: list, doc: dict, file_id: str) -> dict:
        row = _find(rows, model_id)
        newest = row["versions"][-1]["number"]
        if based_on != newest:
            raise HTTPException(status_code=409, detail="Version %d was saved in the meantime; open it first" % newest)
        if newest >= MAX_VERSIONS:
            raise HTTPException(status_code=409, detail="This model has the largest number of versions already")
        v = _new_version(newest + 1, file_id, content, user, note)
        row["versions"].append(v)
        queue_event(doc, PM._email(user), "cad.save", "cad", model_id, {"version": v["number"], "based_on": based_on, "sha256": v["sha256"], "note": note})
        return _version_row(row, v)

    return JSONResponse(await run_in_threadpool(_store_with_file, project_id, content, add), headers=_HEADERS)


@router.post("/{project_id}/cad/models/{model_id}/publish")
async def publish(request: Request, project_id: str, model_id: str):
    """An administrator marks one version as the published one (``version``)."""
    user, _project = _open(request, project_id)
    if not _admin(user):
        raise HTTPException(status_code=403, detail="Only an administrator publishes a model")
    number = _number((await _body(request)).get("version"), "version")

    def mark(rows: list, doc: dict) -> dict:
        row = _find(rows, model_id)
        _version(row, number)
        before = row.get("published")
        if before != number:
            row["published"] = number
            queue_event(doc, PM._email(user), "cad.publish", "cad", model_id, {"version": number, "before": before})
        return _model_row(row)

    def run() -> dict:
        _flush(project_id)
        out = _change(project_id, mark)
        _flush_after(project_id)
        return out

    return JSONResponse(await run_in_threadpool(run), headers=_HEADERS)
