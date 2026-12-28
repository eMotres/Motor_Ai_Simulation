"""The parametric models of a development project, opened in the embedded SolidCraft editor (prototype, owner 2026-12-28).

``/api/projects/{project_id}/cad/models``:

* a model has ONE permanent id and may stand in several projects; its versions and its queue belong to the model, not to a project;
* the versions are the files of the model editor (``routes.cad_editor``: same layout, same functions) in a folder of their own; a stored version
  is never rewritten and never deleted;
* a save is ALWAYS a new draft, made with the write right of that model (``cad.write_right``) and from its newest version;
* ``published`` is a mark on one version.  Only an administrator moves it, no version changes with it.

Two rights, decided here on the server for every call: ``may_view`` (the list, who is editing, the history) and ``may_edit`` (the source text of
the model, the write right, a save).  Whoever may only view never receives the parameters.  Until the owner opens the prototype everybody but an
administrator gets 404 (``ENGINEERS_ALLOWED``: a constant of the code, no setting and nothing a request can send).

Catalogue motors stay in the folder of the model editor and are not copied here.
"""
from __future__ import annotations

import hashlib
import json
import logging
import secrets
import shutil
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from motor_ai_sim import json_store
from motor_ai_sim.cad import write_right
from motor_ai_sim.development import access, models, store
from motor_ai_sim.development import project_model3d as PM
from motor_ai_sim.routes import cad_editor as CE

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/projects", tags=["development-cad"])

#: Opened to engineers only on the owner's own word (2026-12-28).
ENGINEERS_ALLOWED = False

#: The editor takes at most 16 MiB of JSON in one call, and the design travels in it as a JSON string: with its quotes escaped.  A version is
#: measured the same way, so that whatever is stored here can be opened again.
MAX_JSON = 16 * 1024 * 1024 - 4 * 1024
MAX_REQUEST = MAX_JSON + 64 * 1024
MAX_MODELS = 200
_TITLE_MAX = 120
_HEADERS = CE._HEADERS


# ── who may ───────────────────────────────────────────────────────────────────

def _admin(user: dict) -> bool:
    return access.is_engineer(user) and str(user.get("role") or "").lower() == "admin"


def _person(user: dict) -> bool:
    from motor_ai_sim import auth
    return not auth.solve_exempt_account(str(user.get("email") or user.get("uid") or ""))


def may_view(user: dict, project: dict) -> bool:
    """An administrator; after the prototype is opened, MOTRES staff (a person, never an agent account)."""
    return _admin(user) or (ENGINEERS_ALLOWED and access.is_staff(user) and _person(user) and access.can_view(user, project))


def may_edit(user: dict, project: dict) -> bool:
    """An administrator; after the prototype is opened, staff who are owner or engineer IN this project."""
    return _admin(user) or (may_view(user, project)
                            and access.membership(str(user.get("email") or ""), project) in ("owner", "engineer"))


def _open(request: Request, project_id: str, *, edit: bool = False, admin: bool = False) -> tuple[dict, dict]:
    user, project, _role, _staff = PM._context(request, project_id)
    if not may_view(user, project):
        raise HTTPException(status_code=404, detail="Not found")
    if edit and not may_edit(user, project):
        raise HTTPException(status_code=403, detail="Only the engineers of this project open the source of its models")
    if admin and not _admin(user):
        raise HTTPException(status_code=403, detail="Only an administrator does this")
    return user, project


# ── storage ───────────────────────────────────────────────────────────────────

def _root() -> Path:
    return CE._models().parent / "project_models"


def _all() -> list[dict]:
    root = _root()
    rows = [json_store.read_json(p / "model.json", None) for p in sorted(root.iterdir()) if p.is_dir()] if root.is_dir() else []
    return [r for r in rows if isinstance(r, dict) and isinstance(r.get("projects"), list)]


def _model(project_id: str, model_id: str) -> tuple[Path, dict]:
    """The folder and record of a model that stands in THIS project; every other id is 404."""
    if CE._ID.fullmatch(model_id or "") and model_id.startswith("prj-"):
        p = _root() / model_id
        row = json_store.read_json(p / "model.json", None)
        if isinstance(row, dict) and row.get("id") == model_id and project_id in (row.get("projects") or []):
            return p, row
    raise HTTPException(status_code=404, detail="Model not found")


def _version_file(p: Path, number: int) -> Path:
    if not 1 <= number <= 9999:
        raise HTTPException(status_code=404, detail="Version not found")
    return CE._file(p, "v%04d.sc" % number)


def _version_row(p: Path, row: dict, path: Path) -> dict:
    out = CE._row(path, False)
    based = out["based_on"]
    return {"number": out["number"], "at": out["at"], "author": out["author"], "note": out["note"], "size": out["size"],
            "based_on": int(based[1:5]) if based else None, "state": "published" if row.get("published") == out["number"] else "draft"}


def _model_row(p: Path, row: dict, user: dict) -> dict:
    right = write_right.status(row["id"])
    return {"id": row["id"], "title": row["title"], "version": CE._row(CE._versions(p)[-1], False)["number"], "published": row.get("published"),
            "projects": len(row["projects"]), "right": {**right, "mine": right["editor"] == PM._email(user)}}


def _edit_record(p: Path, mutator) -> dict:
    return json_store.mutate_json(p / "model.json", mutator, default={})


def _audit(project_id: str, user: dict, action: str, model_id: str, details: dict) -> None:
    """The project's history.  The version itself already names its author, time and base, so a failing log is said, not undone."""
    try:
        store.append_audit(project_id, PM._email(user), action, "cad", model_id, details)
    except OSError:
        log.exception("project cad: history row not written (%s %s)", action, model_id)


# ── requests ──────────────────────────────────────────────────────────────────

async def _body(request: Request) -> dict:
    total, chunks = 0, []
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_REQUEST:
            raise HTTPException(status_code=413, detail="The design is larger than 16 MiB")
        chunks.append(chunk)
    try:
        body = json.loads(b"".join(chunks) or b"{}")
    except (UnicodeDecodeError, ValueError, RecursionError):
        body = None
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="The request must be a JSON object")
    return body


def _title(value: Any) -> str:
    try:
        title = models.clean_document_label(value, _TITLE_MAX, "title")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    if not title:
        raise HTTPException(status_code=422, detail="title is required")
    return title


def _ticket(body: dict) -> str:
    ticket = body.get("ticket")
    if not isinstance(ticket, str) or not 20 <= len(ticket) <= 100:
        raise HTTPException(status_code=422, detail="ticket is required")
    return ticket


def _number(value: Any, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 9999:
        raise HTTPException(status_code=422, detail="%s must be a version number" % what)
    return value


def _design(text: Any) -> bytes:
    content = CE._check_design(text)
    if len(json.dumps(text, ensure_ascii=False).encode("utf-8")) > MAX_JSON:
        raise HTTPException(status_code=413, detail="The design is larger than 16 MiB")
    # A linked design is named in the text, its source is not in it.  Refused until a version names the stored revision of every link.
    links = json.loads(text).get("links")
    if links:
        rows = links.values() if isinstance(links, dict) else links if isinstance(links, list) else ()
        names = sorted({str(x["path"])[:200] for x in rows if isinstance(x, dict) and x.get("path")})
        raise HTTPException(status_code=422, detail="This design links to other design files (%s); a project model holds everything in itself"
                            % (", ".join(names[:10]) or "without a name"))
    return content


def _meta(user: dict, note: str, content: bytes) -> dict:
    return {"author": PM._email(user), "note": note, "format": "json", "sha256": hashlib.sha256(content).hexdigest()}


def _lost(exc: write_right.RightLost) -> HTTPException:
    return HTTPException(status_code=409, detail={"code": "write_right", "message": str(exc)})


# ── the models ────────────────────────────────────────────────────────────────

@router.get("/{project_id}/cad/models")
def list_models(request: Request, project_id: str):
    user, project = _open(request, project_id)
    rows = [_model_row(_root() / r["id"], r, user) for r in _all() if project_id in r["projects"]]
    return JSONResponse({"models": rows, "can_edit": may_edit(user, project), "can_publish": _admin(user)}, headers=_HEADERS)


@router.post("/{project_id}/cad/models")
async def create_model(request: Request, project_id: str):
    """``title``, ``text`` (the design as the editor exports it), ``note``.  The first version is a draft like every other."""
    user, _project = _open(request, project_id, edit=True)
    body = await _body(request)
    title, note = _title(body.get("title")), CE._line(body.get("note"), CE.MAX_NOTE, "note")
    content = await run_in_threadpool(_design, body.get("text"))

    def run() -> dict:
        if sum(project_id in r["projects"] for r in _all()) >= MAX_MODELS:
            raise HTTPException(status_code=409, detail="This project has the largest number of models already")
        row = {"id": "prj-" + secrets.token_hex(8), "title": title, "projects": [project_id], "published": None}
        p = _root() / row["id"]
        p.mkdir(parents=True)
        try:
            meta = {**_meta(user, note, content), "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "based_on": None}
            CE._atomic(p / "v0001.meta.json", json.dumps(meta, ensure_ascii=False).encode("utf-8"))
            CE._atomic(p / "v0001.sc", content)
            json_store.atomic_write_json(p / "model.json", row)          # last: a folder without it is no model
        except BaseException:
            shutil.rmtree(p, ignore_errors=True)                         # its own new folder, which nobody has seen
            raise
        _audit(project_id, user, "cad.create", row["id"], {"title": title, "sha256": meta["sha256"]})
        return _model_row(p, row, user)

    return JSONResponse(await run_in_threadpool(run), headers=_HEADERS)


@router.post("/{project_id}/cad/models/{model_id}/projects")
async def add_to_project(request: Request, project_id: str, model_id: str):
    """An administrator shows the same model in a second project (``project_id``): no copy, the same id, the same queue."""
    user, _project = _open(request, project_id, admin=True)
    p, _row = _model(project_id, model_id)
    other = (await _body(request)).get("project_id")
    if not isinstance(other, str) or not store.valid_id(other) or store.get_project(other) is None:
        raise HTTPException(status_code=404, detail="Project not found")

    def add(doc: dict) -> None:
        if other not in doc["projects"]:
            doc["projects"].append(other)

    row = await run_in_threadpool(_edit_record, p, add)
    await run_in_threadpool(_audit, other, user, "cad.add", model_id, {"title": row["title"]})
    return JSONResponse(_model_row(p, row, user), headers=_HEADERS)


@router.get("/{project_id}/cad/models/{model_id}/versions")
def list_versions(request: Request, project_id: str, model_id: str):
    _open(request, project_id)
    p, row = _model(project_id, model_id)
    return JSONResponse({"versions": [_version_row(p, row, v) for v in reversed(CE._versions(p))]}, headers=_HEADERS)


@router.get("/{project_id}/cad/models/{model_id}/versions/{number}")
def read_version(request: Request, project_id: str, model_id: str, number: int):
    """The design text for the editor: the whole parametric source, so it needs the edit right and is traced like a download."""
    user, _project = _open(request, project_id, edit=True)
    p, row = _model(project_id, model_id)
    path = _version_file(p, number)
    content, sha = path.read_bytes(), CE._meta(path).get("sha256")
    if hashlib.sha256(content).hexdigest() != sha:
        raise HTTPException(status_code=500, detail="The stored version is damaged; nothing was opened")
    PM._trace(request, user, project_id, {"id": model_id, "name": "%s v%d" % (row["title"], number), "sha256": sha, "size": len(content)},
              "project_cad_source")
    return JSONResponse({"title": row["title"], **_version_row(p, row, path), "format": "json", "text": content.decode("utf-8")}, headers=_HEADERS)


# ── the write right ───────────────────────────────────────────────────────────

@router.get("/{project_id}/cad/models/{model_id}/right")
def right_status(request: Request, project_id: str, model_id: str):
    """Who is editing and how many wait, with the newest version: what everybody else looks at."""
    user, _project = _open(request, project_id)
    p, row = _model(project_id, model_id)
    out = _model_row(p, row, user)
    return JSONResponse({**out["right"], "version": out["version"], "published": out["published"]}, headers=_HEADERS)


@router.post("/{project_id}/cad/models/{model_id}/right")
async def right_take(request: Request, project_id: str, model_id: str):
    """Without ``ticket``: a new place in the queue.  With it: the sign of life (``changed``: the design was changed since the last one).
    ``version`` is the newest one, which an editor whose turn has come opens first."""
    user, _project = _open(request, project_id, edit=True)
    p, _row = _model(project_id, model_id)
    body = await _body(request)
    who = PM._email(user)
    try:
        if "ticket" in body:
            out = await run_in_threadpool(lambda: write_right.renew(model_id, who, _ticket(body), changed=body.get("changed") is True))
        else:
            out = await run_in_threadpool(write_right.take, model_id, who)
    except write_right.RightLost as exc:
        raise _lost(exc)
    return JSONResponse({**out, "version": CE._row(CE._versions(p)[-1], False)["number"]}, headers=_HEADERS)


@router.post("/{project_id}/cad/models/{model_id}/right/release")
async def right_release(request: Request, project_id: str, model_id: str):
    user, _project = _open(request, project_id, edit=True)
    _model(project_id, model_id)
    ticket = _ticket(await _body(request))
    await run_in_threadpool(write_right.release, model_id, PM._email(user), ticket)
    return JSONResponse({"ok": True}, headers=_HEADERS)


# ── save and publish ──────────────────────────────────────────────────────────

@router.put("/{project_id}/cad/models/{model_id}")
async def save_draft(request: Request, project_id: str, model_id: str):
    """``ticket``, ``based_on`` (the newest version), ``text``, ``note``: a new draft, and the write right is free for the next one.
    ``right`` says who has it now: whoever goes on working learns at once that somebody else's turn has come."""
    user, _project = _open(request, project_id, edit=True)
    p, row = _model(project_id, model_id)
    body = await _body(request)
    ticket, based_on, note = _ticket(body), _number(body.get("based_on"), "based_on"), CE._line(body.get("note"), CE.MAX_NOTE, "note")
    content = await run_in_threadpool(_design, body.get("text"))

    def run() -> dict:
        with write_right.writing(model_id, PM._email(user), ticket), CE._model_lock(p):
            versions = CE._versions(p)
            newest = CE._row(versions[-1], False)["number"]
            if based_on != newest:
                raise HTTPException(status_code=409, detail={"code": "version", "version": newest,
                                                             "message": "Version %d was saved in the meantime; open it first" % newest})
            out = CE._store(p, versions, versions[-1].name, content, _meta(user, note, content))
        saved = _version_row(p, row, p / out["version"])
        _audit(project_id, user, "cad.save", model_id, {"version": saved["number"], "based_on": based_on, "note": note})
        return {**saved, "right": write_right.status(model_id)}

    try:
        return JSONResponse(await run_in_threadpool(run), headers=_HEADERS)
    except write_right.RightLost as exc:
        raise _lost(exc)


@router.post("/{project_id}/cad/models/{model_id}/publish")
async def publish(request: Request, project_id: str, model_id: str):
    """An administrator marks one version as the published one (``version``)."""
    user, _project = _open(request, project_id, admin=True)
    p, _row = _model(project_id, model_id)
    number = _number((await _body(request)).get("version"), "version")
    _version_file(p, number)
    before: dict = {}

    def mark(doc: dict) -> None:
        before["version"] = doc.get("published")
        doc["published"] = number

    row = await run_in_threadpool(_edit_record, p, mark)
    await run_in_threadpool(_audit, project_id, user, "cad.publish", model_id, {"version": number, "before": before["version"]})
    return JSONResponse(_model_row(p, row, user), headers=_HEADERS)
