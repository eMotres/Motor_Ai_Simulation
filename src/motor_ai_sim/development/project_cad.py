"""The parametric models of a development project, opened in the embedded SolidCraft editor (prototype, owner 2026-12-28).

``/api/projects/{project_id}/cad/models``:

* a model has ONE permanent id and may stand in several projects; its versions and its queue belong to the model, not to a project;
* the versions are the files of the model editor (``routes.cad_editor``: same layout, same functions) in a folder of their own; a stored version
  is never rewritten and never deleted;
* a save is ALWAYS a new draft, made with the write right of that model (``cad_write_right``) and from its newest version;
* ``published`` is a mark on one version.  Only an administrator moves it, no version changes with it.

Two rights, decided here on the server for every call: ``may_view`` (the list, who is editing, the history) and ``may_edit`` (the source text of
the model, the write right, a save). Whoever may only view never receives the parameters.

Catalogue models stay in the general editor until an administrator explicitly
adopts one. Adoption copies every validated version here and marks the old
editable identity as moved; the original version bytes remain untouched.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
import shutil
import time
import zipfile
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse

from motor_ai_sim import json_store
from motor_ai_sim.development import cad_write_right as write_right
from motor_ai_sim.development import access, members, models, store
from motor_ai_sim.development import project_model3d as PM
from motor_ai_sim.routes import cad_editor as CE
from motor_ai_sim.safe_paths import request_path

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/projects", tags=["development-cad"])

#: The single role switch for editing project CAD. Widen only after the owner decides.
EDITOR_ROLES = frozenset({"admin"})

#: The editor takes at most 16 MiB of JSON in one call, and the design travels in it as a JSON string: with its quotes escaped.  A version is
#: measured the same way, so that whatever is stored here can be opened again.
MAX_JSON = 16 * 1024 * 1024 - 4 * 1024
MAX_REQUEST = MAX_JSON + 64 * 1024
MAX_MODELS = 200
_TITLE_MAX = 120
_HEADERS = CE._HEADERS


# ── who may ───────────────────────────────────────────────────────────────────

def _admin(user: dict) -> bool:
    return access.is_staff(user) and str(user.get("role") or "").lower() == "admin"


def _person(user: dict) -> bool:
    from motor_ai_sim import auth
    return not auth.solve_exempt_account(str(user.get("email") or user.get("uid") or ""))


def work_visible(user: dict, project: dict, row: dict) -> bool:
    """The extra model restriction; callers also enforce their existing project/route access."""
    if row.get("for_work") is not True:
        return True
    if access.is_staff(user):
        return True
    from motor_ai_sim import users
    account = users.get_user(PM._email(user))
    return (bool(account) and not account.get("disabled")
            and str(account.get("role") or "").lower() != "oem"
            and str(user.get("role") or "").lower() != "oem"
            and access.membership(PM._email(user), project) == "engineer")


def default_for_work(project: dict) -> bool:
    return any(m.get("role") in {"owner", "customer"} and not access.is_staff_email(members.address(m))
               for m in members.effective(project))


def may_view(user: dict, project: dict, row: dict | None = None) -> bool:
    """Every authorized project reader, except factory and agent accounts."""
    return (bool(user) and str(user.get("role") or "").lower() != "oem"
            and _person(user) and not access._agent_call() and access.can_view(user, project)
            and (row is None or work_visible(user, project, row)))


def may_edit(user: dict, project: dict) -> bool:
    """The one server-side editor role switch, also subject to project access."""
    return may_view(user, project) and str(user.get("role") or "").lower() in EDITOR_ROLES


def _open(request: Request, project_id: str, *, edit: bool = False, admin: bool = False) -> tuple[dict, dict]:
    user, project, _role, _staff = PM._context(request, project_id)
    if not may_view(user, project):
        raise HTTPException(status_code=404, detail="Not found")
    model_id = request.path_params.get("model_id")
    if model_id:
        try:
            _path, row = _model(project_id, model_id)
        except HTTPException:
            raise HTTPException(404, "Not found") from None
        if not may_view(user, project, row):
            raise HTTPException(status_code=404, detail="Not found")
    number = request.path_params.get("number")
    if model_id and number is not None and not request_path(request).endswith(("/assembly", "/whole")):
        if _assembly.hidden_work_part(request, project_id, model_id, int(number)):
            raise HTTPException(404, "No 3-D view")
    if edit and not may_edit(user, project):
        raise HTTPException(status_code=403, detail="Editing permission is required")
    if admin and not _admin(user):
        raise HTTPException(status_code=403, detail="Only an administrator does this")
    return user, project


# ── storage ───────────────────────────────────────────────────────────────────

def _root() -> Path:
    return CE._models().parent / "project_models"


def _files_root() -> Path:
    return CE._models().parent / "project_files"


def _main_job(p: Path, number: int) -> tuple:
    """The build whose view the project shows.  A model that serves several lengths of a motor (``configs``) is shown at its main one."""
    row = json_store.read_json(p / "model.json", None) or {}
    name = "v%04d.sc" % number
    configs = CE.solidcraft_queue.configs_of(row)
    return (p.name, name, row["config"], configs[row["config"]]) if configs else (p.name, name)


def _all() -> list[dict]:
    root = _root()
    rows = [(p.name, json_store.read_json(p / "model.json", None)) for p in sorted(root.iterdir())
            if p.is_dir() and not p.is_symlink() and (p / "model.json").is_file() and not (p / "model.json").is_symlink()] if root.is_dir() else []
    return [r for name, r in rows if isinstance(r, dict) and r.get("id") == name and isinstance(r.get("id"), str)
            and CE._ID.fullmatch(r["id"]) and r["id"].startswith("prj-")
            and isinstance(r.get("projects"), list)]


def _versions(p: Path) -> list[Path]:
    versions = CE._versions(p)
    if not versions or any(v.is_symlink() or v.with_suffix(".meta.json").is_symlink() for v in versions):
        raise HTTPException(status_code=404, detail="Version not found")
    return versions


def _model(project_id: str, model_id: str) -> tuple[Path, dict]:
    """The folder and record of a model that stands in THIS project; every other id is 404."""
    if CE._ID.fullmatch(model_id or "") and model_id.startswith("prj-"):
        p = _root() / model_id
        if p.is_symlink() or not p.is_dir() or (p / "model.json").is_symlink():
            raise HTTPException(status_code=404, detail="Model not found")
        row = json_store.read_json(p / "model.json", None)
        if isinstance(row, dict) and row.get("id") == model_id and isinstance(row.get("projects"), list) and project_id in row["projects"]:
            return p, row
    raise HTTPException(status_code=404, detail="Model not found")


def _adoption_text(path: Path) -> bytes:
    """Convert one general version to a bounded, self-contained project design."""
    if path.is_symlink() or path.with_suffix(".meta.json").is_symlink():
        raise HTTPException(404, "Version not found")
    if zipfile.is_zipfile(path):
        try:
            with zipfile.ZipFile(path) as archive:
                names = archive.namelist()
                info = archive.getinfo("document.json") if names.count("document.json") == 1 else None
                if (info is None or len(names) != len(set(names))
                        or any(name.startswith("/") or "\\" in name or ".." in name.split("/") for name in names)
                        or info.file_size > CE.MAX_DESIGN or (info.external_attr >> 16) & 0o170000 == 0o120000):
                    raise ValueError("archive must contain a bounded document.json")
                with archive.open("document.json") as stream:
                    raw = stream.read(CE.MAX_DESIGN + 1)
        except (OSError, ValueError, zipfile.BadZipFile, RuntimeError, NotImplementedError) as exc:
            raise HTTPException(422, "Invalid model archive") from exc
    else:
        if path.stat().st_size > CE.MAX_DESIGN:
            raise HTTPException(413, "design exceeds 16 MiB")
        raw = path.read_bytes()
    if len(raw) > CE.MAX_DESIGN:
        raise HTTPException(413, "design exceeds 16 MiB")
    try:
        return _design(raw.decode("utf-8"))
    except UnicodeDecodeError as exc:
        raise HTTPException(422, "Invalid model design") from exc


def adopt(project_id: str, entry: str, user: dict) -> dict:
    """Validate every source version, stage copies, mark the move, then expose the destination."""
    source, original = CE._model(entry)
    _root().mkdir(parents=True, exist_ok=True)
    with CE._model_lock(_root()), CE._model_lock(source):
        if source.is_symlink() or (source / "model.json").is_symlink():
            raise HTTPException(404, "Model not found")
        original_bytes = (source / "model.json").read_bytes()
        original = CE._model(entry)[1]
        if original.get("moved_to"):
            target = original["moved_to"]
            try:
                p, row = CE._project_model(target)
            except HTTPException:
                raise HTTPException(409, {"moved_to": target})
            if project_id in row.get("projects", []):
                return _model_row(p, row, user)
            raise HTTPException(409, {"moved_to": target})
        raw_versions = list(source.glob("v[0-9][0-9][0-9][0-9].sc"))
        versions = CE._versions(source)
        if (not versions or len(versions) != len(raw_versions)
                or any(v.is_symlink() or v.with_suffix(".meta.json").is_symlink() for v in raw_versions)):
            raise HTTPException(422, "Invalid model history")
        # Validate all sources before writing even the first destination version.
        from motor_ai_sim.cad import profile_lock
        summaries = []
        prior_names = set()
        prior_doc = None
        for index, version in enumerate(versions):
            content = _adoption_text(version)
            old_meta = CE._meta(version)
            comparison = {"changes": [], "warnings": []}
            try:
                doc = profile_lock.parse_design(content)
                locked = profile_lock.locked_model(original, doc) or (prior_doc is not None and profile_lock.locked_model(original, prior_doc))
                if locked and prior_doc is not None:
                    comparison = profile_lock.compare(original, prior_doc, doc)
                    provenance = old_meta.get("profile_unlock")
                    if comparison["changes"] and (not isinstance(provenance, dict) or
                                                  not all(provenance.get(k) for k in ("who", "when", "reason", "values"))):
                        raise HTTPException(409, profile_lock.refusal([(d["key"], d.get("old"), d.get("new"))
                                                                         for d in comparison["changes"]]))
            except profile_lock.ProfileLockError as exc:
                raise HTTPException(409, "Model source profile cannot be read: %s" % exc) from exc
            meta = {
                "author": old_meta.get("author", ""), "note": old_meta.get("note", ""),
                "at": old_meta.get("at") or CE._row(version, index == 0)["at"],
                "format": "json", "sha256": hashlib.sha256(content).hexdigest(),
                "based_on": versions[index - 1].name if index else None,
            }
            if old_meta.get("returned_to") in prior_names:
                meta["returned_to"] = old_meta["returned_to"]
            if locked:
                try:
                    status = CE._profile_status(original, doc, source)
                except profile_lock.ProfileLockError as exc:
                    raise HTTPException(409, "Model source profile cannot be read: %s" % exc) from exc
                meta["profile_differs_from_catalogue"] = status["differs"]
                if status["since_first"]:
                    meta["profile_since_first"] = status["since_first"]
                if status["warnings"]:
                    meta["profile_warnings"] = status["warnings"]
                if isinstance(old_meta.get("profile_unlock"), dict):
                    meta["profile_unlock"] = old_meta["profile_unlock"]
            summaries.append((version.name, meta["sha256"], meta))
            prior_names.add(version.name)
            prior_doc = doc
        if sum(project_id in r["projects"] for r in _all()) >= MAX_MODELS:
            raise HTTPException(409, "This project has the largest number of models already")
        row = {"id": "prj-" + secrets.token_hex(8), "title": original["title"],
               "projects": [project_id], "published": None, "for_work": default_for_work(store.get_project(project_id) or {})}
        if original.get("die"):                                 # a motor of the catalogue keeps its place in Geometry and its lengths
            row.update({k: original[k] for k in ("die", "config", "configs") if k in original})
        p = _root() / row["id"]
        p.mkdir(parents=True)
        marked = False
        try:
            for index, (name, digest, meta) in enumerate(summaries):
                content = _adoption_text(source / name)
                if hashlib.sha256(content).hexdigest() != digest:
                    raise HTTPException(409, "Model source changed during adoption")
                CE._atomic((p / name).with_suffix(".meta.json"), json.dumps(meta, ensure_ascii=False).encode("utf-8"))
                CE._atomic(p / name, content)
            for name, _digest, version_meta in summaries:
                provenance = version_meta.get("profile_unlock")
                if isinstance(provenance, dict) and all(provenance.get(k) for k in ("who", "when", "reason", "values")):
                    try:
                        CE._profile_audit(p, row, {**provenance, "version": name, "model_id": row["id"],
                                                   "state": "authorized_import_attempt"})
                    except Exception as exc:
                        raise HTTPException(503, "The imported profile audit could not be written; the model was not adopted") from exc
            json_store.atomic_write_json(source / "model.json", {**original, "moved_to": row["id"]})
            marked = True
            json_store.atomic_write_json(p / "model.json", row)
        except BaseException:
            if marked:
                CE._atomic(source / "model.json", original_bytes)
            shutil.rmtree(p, ignore_errors=True)
            raise
        _audit(project_id, user, "cad.adopt", row["id"], {"entry": entry, "versions": len(summaries)})
        return _model_row(p, row, user)


@router.post("/{project_id}/cad/models/adopt")
async def adopt_model(request: Request, project_id: str):
    user, _project = _open(request, project_id, admin=True)
    entry = (await _body(request)).get("entry")
    if not isinstance(entry, str) or not CE._ID.fullmatch(entry) or entry.startswith("prj-"):
        raise HTTPException(404, "Model not found")
    return JSONResponse(await run_in_threadpool(adopt, project_id, entry, user), headers=_HEADERS)


def _version_file(p: Path, number: int) -> Path:
    if not 1 <= number <= 9999:
        raise HTTPException(status_code=404, detail="Version not found")
    path = CE._file(p, "v%04d.sc" % number)
    if path.is_symlink() or path.with_suffix(".meta.json").is_symlink():
        raise HTTPException(status_code=404, detail="Version not found")
    return path


def _version_row(p: Path, row: dict, path: Path) -> dict:
    out = CE._row(path, False)
    based = out["based_on"]
    result = {"number": out["number"], "at": out["at"], "author": out["author"], "note": out["note"], "size": out["size"],
              "based_on": int(based[1:5]) if based else None, "state": "published" if row.get("published") == out["number"] else "draft"}
    if "profile_differs" in out:
        result["profile_differs"] = out["profile_differs"]
    return result


def _model_row(p: Path, row: dict, user: dict) -> dict:
    right = write_right.status(row["id"])
    version = CE._row(_versions(p)[-1], False)
    result = {"id": row["id"], "title": row["title"], "version": version["number"], "published": row.get("published"),
              "projects": len(row["projects"]), "for_work": row.get("for_work") is True, "right": {**right, "mine": right["editor"] == PM._email(user)}}
    if "profile_differs" in version:
        result["profile_differs"] = version["profile_differs"]
    return result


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
    return HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)})


# ── the models ────────────────────────────────────────────────────────────────

@router.get("/{project_id}/cad/models")
def list_models(request: Request, project_id: str):
    user, project = _open(request, project_id)
    seen = [r for r in _all() if project_id in r["projects"] and may_view(user, project, r)]
    # The page opens the first one: an assembly stands before its own parts.
    seen.sort(key=lambda r: not CE._meta(_versions(_root() / r["id"])[-1]).get("parts"))
    rows = [_model_row(_root() / r["id"], r, user) for r in seen]
    can_edit = may_edit(user, project)
    if can_edit:
        from motor_ai_sim.development import profile_unlock
        for row, model in zip(rows, seen):
            p = _root() / model["id"]
            current = profile_unlock.current(p, user, str(model.get("die") or model.get("title") or ""),
                                             "v%04d.sc" % row["version"], "die" if model.get("die") else "model")
            row["profile"] = {"unlock_expires_at": current["expires_at"] if current else None}
    return JSONResponse({"models": rows, "can_edit": can_edit, "can_publish": _admin(user)}, headers=_HEADERS)


@router.post("/{project_id}/cad/models")
async def create_model(request: Request, project_id: str):
    """``title``, ``text`` (the design as the editor exports it), ``note``.  The first version is a draft like every other."""
    user, _project = _open(request, project_id, edit=True)
    body = await _body(request)
    title, note = _title(body.get("title")), CE._line(body.get("note"), CE.MAX_NOTE, "note")
    content = await run_in_threadpool(_design, body.get("text"))

    return JSONResponse(await run_in_threadpool(create, project_id, user, title, content, note), headers=_HEADERS)


def create(project_id: str, user: dict, title: str, content: bytes, note: str, author: str | None = None) -> dict:
    """One creation path for the page and agent bridge; the root lock serializes the cap."""
    _root().mkdir(parents=True, exist_ok=True)
    with CE._model_lock(_root()):
        project = store.get_project(project_id) if store.valid_id(project_id) else None
        if project is None:
            raise HTTPException(404, "Project not found")
        from motor_ai_sim import display_state
        if (project.get("status") in {"closed", "archived"} or project.get("archived") is True
                or display_state.effective("project", display_state.object_key("project", project_id=project_id),
                                           project.get("status"))["state"] == "archived"):
            raise HTTPException(409, "The project is archived")
        if sum(project_id in r["projects"] for r in _all()) >= MAX_MODELS:
            raise HTTPException(409, "This project has the largest number of models already")
        row = {"id": "prj-" + secrets.token_hex(8), "title": title, "projects": [project_id], "published": None,
               "for_work": default_for_work(project)}
        p = _root() / row["id"]
        p.mkdir()
        try:
            meta = {**_meta(user, note, content), "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "based_on": None}
            if author is not None:
                meta["author"] = author
            from motor_ai_sim.cad import profile_lock
            try:
                first_doc = profile_lock.parse_design(content)
                if profile_lock.locked_model(row, first_doc):
                    state = CE._profile_status(row, first_doc)
                    meta["profile_differs_from_catalogue"] = state["differs"]
                    if state["warnings"]:
                        meta["profile_warnings"] = state["warnings"]
            except profile_lock.ProfileLockError as exc:
                raise HTTPException(422, str(exc)) from exc
            CE._atomic(p / "v0001.meta.json", json.dumps(meta, ensure_ascii=False).encode("utf-8"))
            CE._atomic(p / "v0001.sc", content)
            json_store.atomic_write_json(p / "model.json", row)
        except BaseException:
            shutil.rmtree(p, ignore_errors=True)
            raise
    _audit(project_id, user, "cad.create", row["id"], {"title": title, "sha256": meta["sha256"]})
    return _model_row(p, row, user)


def rename(p: Path, user: dict, value: Any, allowed=lambda: None) -> dict:
    """The title of a stored model, for the page and for the agents' bridge; the caller has checked the right, ``allowed`` asks it again
    under the lock.  Nothing but the title changes; every project that shows the model gets the line in its history."""
    if isinstance(value, str) and any(ord(ch) < 32 or 127 <= ord(ch) < 160 for ch in value):
        raise HTTPException(422, "title contains control characters")
    title, old = _title(value), []

    def change(doc: dict) -> None:
        old.append(doc["title"])
        doc["title"] = title
    with json_store.lock_for(p / "model.json"):              # one thread may take it twice (``file_lock.StoreLock``)
        allowed()
        row = json_store.read_json_strict(p / "model.json", None)
        if not isinstance(row, dict) or not isinstance(row.get("projects"), list):
            raise HTTPException(404, "Not found")
        if row["title"] != title:
            row = _edit_record(p, change)
    for project_id in dict.fromkeys(row["projects"]) if old else ():
        _audit(project_id, user, "cad.rename", row["id"], {"old_title": old[0], "new_title": title})
    return row


@router.patch("/{project_id}/cad/models/{model_id}")
async def set_visibility(request: Request, project_id: str, model_id: str):
    user, _project = _open(request, project_id)
    body = await _body(request)
    if set(body) == {"for_work"}:
        _open(request, project_id, admin=True)
        if not isinstance(body["for_work"], bool):
            raise HTTPException(422, "Send for_work as a boolean")
        p, _row = _model(project_id, model_id)
        def mark(doc: dict) -> None:
            doc["for_work"] = body["for_work"]
        row = await run_in_threadpool(_edit_record, p, mark)
        await run_in_threadpool(_audit, project_id, user, "cad.visibility", model_id, {"for_work": row["for_work"]})
    elif set(body) == {"title"}:
        _open(request, project_id, edit=True)
        p, _row = _model(project_id, model_id)
        row = await run_in_threadpool(rename, p, user, body["title"])
    else:
        raise HTTPException(422, "Send exactly for_work or title")
    return JSONResponse(_model_row(p, row, user), headers=_HEADERS)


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

    def link() -> dict:
        _root().mkdir(parents=True, exist_ok=True)
        with CE._model_lock(_root()):
            if (other not in _model(project_id, model_id)[1]["projects"]
                    and sum(other in r["projects"] for r in _all()) >= MAX_MODELS):
                raise HTTPException(409, "This project has the largest number of models already")
            return _edit_record(p, add)
    row = await run_in_threadpool(link)
    await run_in_threadpool(_audit, other, user, "cad.add", model_id, {"title": row["title"]})
    return JSONResponse(_model_row(p, row, user), headers=_HEADERS)


@router.get("/{project_id}/cad/models/{model_id}/versions")
def list_versions(request: Request, project_id: str, model_id: str):
    _open(request, project_id)
    p, row = _model(project_id, model_id)
    return JSONResponse({"versions": [_version_row(p, row, v) for v in reversed(_versions(p))]}, headers=_HEADERS)


@router.get("/{project_id}/cad/models/{model_id}/versions/{number}")
def read_version(request: Request, project_id: str, model_id: str, number: int):
    """The design text for the editor: the whole parametric source, so only who may edit gets it, and it is traced like a download."""
    user, _project = _open(request, project_id, edit=True)
    _model(project_id, model_id)                             # a model of another project is not found, with or without a turn
    return _in_turn(request, model_id, user, lambda: _read_version(request, project_id, model_id, number, user))


@router.post("/{project_id}/cad/models/{model_id}/versions/{number}/packed")
def packed_version(request: Request, project_id: str, model_id: str, number: int):
    """The address, good for two minutes, of the same design with its finished bodies, which opens faster.  It is the design source as well:
    the same right, the same trace as ``read_version``.  404: open the text."""
    user, _project = _open(request, project_id, edit=True)
    _model(project_id, model_id)
    return _in_turn(request, model_id, user, lambda: _packed_version(request, project_id, model_id, number, user))


@router.post("/{project_id}/cad/models/{model_id}/versions/{number}/whole")
def whole_version(request: Request, project_id: str, model_id: str, number: int):
    """Return a short lived ticket for the verified, recursively complete assembly."""
    user, _project = _open(request, project_id, edit=True)
    _model(project_id, model_id)
    return _in_turn(request, model_id, user, lambda: _whole_version(request, project_id, model_id, number, user))


def _whole_version(request: Request, project_id: str, model_id: str, number: int, user: dict):
    try:
        p, row, source, _content, source_sha = _source(project_id, model_id, number)
    except HTTPException:
        raise HTTPException(status_code=404, detail="Whole assembly is unavailable") from None
    from motor_ai_sim.development import project_cad_assembly as assembly
    meta = CE._meta(source)
    if "parts" not in meta:
        raise HTTPException(status_code=404, detail="No whole assembly of this version")
    try:
        assembly._parts(source, generic=True)
    except HTTPException:
        raise HTTPException(status_code=404, detail="Whole assembly is unavailable") from None

    # Resolve every descendant before looking at the build.  The response stays generic
    # so a caller cannot learn which project or model is hidden from them.
    pinned: list[dict] = []
    def visit(ref: dict, ancestors: set[str], depth: int, count: list[int]) -> None:
        if depth > assembly.MAX_DEPTH or (depth and count[0] >= assembly.MAX_INSTANCES):
            raise HTTPException(status_code=404, detail="Whole assembly is unavailable")
        found = assembly._resolved(request, ref, generic=True)
        if found is None or ref["model_id"] in ancestors:
            raise HTTPException(status_code=404, detail="Whole assembly is unavailable")
        child_path = found[3]
        child_meta = CE._meta(child_path)
        if depth:
            count[0] += 1
            pinned.append({"project_id": ref["project_id"], "model_id": ref["model_id"], "version": ref["version"],
                           "sha256": child_meta.get("sha256"), "assembly_sha256": child_meta.get("assembly_sha256")})
        for child in assembly._parts(child_path, generic=True):
            visit(child, ancestors | {ref["model_id"]}, depth + 1, count)
    root = {"project_id": project_id, "model_id": model_id, "version": number,
            "place": {"position_mm": [0, 0, 0], "rotation_deg": [0, 0, 0]}}
    try:
        visit(root, set(), 0, [0])
    except HTTPException as error:
        if error.status_code != 404:
            raise HTTPException(status_code=404, detail="Whole assembly is unavailable")
        raise

    files = CE._models().parent / "project_files"
    try:
        folder = CE.solidcraft_queue.folder(files, model_id, "v%04d.sc" % number)
    except ValueError:
        raise HTTPException(status_code=404, detail="No whole assembly of this version")
    if files.is_symlink() or not folder.resolve().is_relative_to(files.resolve()):
        raise HTTPException(status_code=404, detail="No whole assembly of this version")
    record_path, whole_path = folder / "whole.json", folder / "whole.sc"
    try:
        if record_path.is_symlink() or not record_path.is_file() or not record_path.resolve().is_relative_to(folder.resolve()):
            raise ValueError
        record = json.loads(record_path.read_text(encoding="utf-8"))
        if not isinstance(record, dict):
            raise ValueError
        state = record.get("state")
        if state in {"building", "failed"}:
            code = "whole_building" if state == "building" else "whole_failed"
            raise HTTPException(status_code=404, detail={"code": code, "message": "No whole assembly of this version"})
        recorded_pins = record.get("pins")
        normalized = [{"project_id": x.get("project_id"), "model_id": x.get("model_id"), "version": x.get("version"),
                       "sha256": x.get("sha256"), "assembly_sha256": x.get("assembly_sha256")}
                      for x in recorded_pins] if isinstance(recorded_pins, list) else None
        if (normalized != pinned or not CE.solidcraft_queue.SC.same_program(record.get("program")) or
                record.get("packing_revision") != CE.solidcraft_queue.SC.WHOLE_PACKING_REVISION):
            raise ValueError
        if record.get("assembly_sha256") != meta.get("assembly_sha256") or record.get("source_sha256") != source_sha:
            raise ValueError
        if state != "done" or whole_path.is_symlink() or not whole_path.is_file():
            raise ValueError
        data = whole_path.read_bytes()
        if hashlib.sha256(data).hexdigest() != record.get("sha256"):
            raise ValueError
    except HTTPException:
        raise
    except (OSError, ValueError, TypeError, AttributeError):
        raise HTTPException(status_code=404, detail="No whole assembly of this version")
    raw_name = record.get("name") if isinstance(record.get("name"), str) else ""
    safe_name = "%s.sc" % (re.sub(r"[^A-Za-z0-9._-]+", "_", raw_name or row["title"]).strip("._-")[:90] or "assembly")
    address = CE._new_ticket(model_id, safe_name, lambda held: CE._atomic(held, data),
                             access_record={"email": PM._email(user), "project_id": project_id, "version": number})
    PM._trace(request, user, project_id, {"id": model_id, "name": "%s v%d" % (row["title"], number),
                                          "sha256": source_sha, "size": len(data)}, "project_cad_source")
    return JSONResponse({"title": row["title"], **_version_row(p, row, source), "path": address,
                         "name": raw_name or row["title"],
                         "packed_sha256": hashlib.sha256(data).hexdigest(),
                         "packed_size": len(data)}, headers=_HEADERS)


def _in_turn(request: Request, model_id: str, user: dict, job):
    """Reading for the editor.  Who may edit also looks without a turn (owner 2026-12-29: the design shows at once, and an open page keeps nobody
    from writing); a ticket that is given must be the current one.  Writing always needs the turn."""
    ticket = request.headers.get("x-cad-ticket", "")
    if not ticket:
        return job()
    try:
        with write_right.reading(model_id, PM._email(user), ticket):
            return job()
    except write_right.RightLost:
        raise HTTPException(status_code=403, detail="A current editing turn is required")


def _packed_version(request: Request, project_id: str, model_id: str, number: int, user: dict):
    p, row, path, _content, sha = _source(project_id, model_id, number)
    made = CE.packed_ticket(model_id, path.name, sha, access_record={"email": PM._email(user), "project_id": project_id, "version": number})
    if made is None:
        state = CE.solidcraft_queue.packed_state(_root(), CE._models().parent / "project_files", model_id, path.name)
        raise HTTPException(status_code=404, detail={"code": "packed_" + state, "message": "No packed file of this version"})
    address, own, packed_sha256 = made
    size = (CE._ticket_path() / (address.split("/")[-2] + ".sc")).stat().st_size
    PM._trace(request, user, project_id, {"id": model_id, "name": "%s v%d" % (row["title"], number), "sha256": sha, "size": size},
              "project_cad_source")
    return JSONResponse({"title": row["title"], **_version_row(p, row, path), "path": address, "name": own,
                         "sha256": sha, "packed_sha256": packed_sha256, "packed_size": size}, headers=_HEADERS)


def _source(project_id: str, model_id: str, number: int) -> tuple[Path, dict, Path, bytes, str]:
    p, row = _model(project_id, model_id)
    path = _version_file(p, number)
    content, sha = path.read_bytes(), CE._meta(path).get("sha256")
    if hashlib.sha256(content).hexdigest() != sha:
        raise HTTPException(status_code=500, detail="The stored version is damaged; nothing was opened")
    return p, row, path, content, sha


def _read_version(request: Request, project_id: str, model_id: str, number: int, user: dict):
    p, row, path, content, sha = _source(project_id, model_id, number)
    PM._trace(request, user, project_id, {"id": model_id, "name": "%s v%d" % (row["title"], number), "sha256": sha, "size": len(content)},
              "project_cad_source")
    return JSONResponse({"title": row["title"], **_version_row(p, row, path), "format": "json", "text": content.decode("utf-8")}, headers=_HEADERS)


@lru_cache(maxsize=256)
def _digest_for_identity(path: str, device: int, inode: int, size: int, mtime_ns: int, ctime_ns: int) -> str:
    """Avoid rereading large unchanged views on every status poll."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _digest(path: Path) -> str:
    stat = path.stat()
    return _digest_for_identity(str(path), stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)


def _verified_view(p: Path, model_id: str, number: int) -> tuple[Path, dict]:
    """Serve a view only while its finished manifest binds the exact source and GLB."""
    source = _version_file(p, number)
    root = _files_root().resolve()
    try:
        job = _main_job(p, number)
        base = CE.solidcraft_queue.folder(_files_root(), *job[:3])
    except ValueError:
        raise HTTPException(status_code=404, detail="View not ready")
    manifest_path = base / "manifest.json"
    if (base.is_symlink() or manifest_path.is_symlink() or not manifest_path.resolve().is_relative_to(root)
            or (CE.solidcraft_queue.read_state(_files_root(), *job) or {}).get("state") != "done"):
        raise HTTPException(status_code=404, detail="View not ready")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        view = base / "view.glb"
        if view.is_symlink() or not view.is_file() or not view.resolve().is_relative_to(root):
            raise ValueError("no view")
        source_hash = _digest(source)
        view_hash = _digest(view)
        file_row = manifest["files"]["view.glb"]
        if manifest.get("state") == "empty":
            raise ValueError("empty manifest has no view")
        if (source_hash != CE._meta(source).get("sha256") or source_hash != manifest["model_sha256"]
                or view_hash != file_row["sha256"] or view.stat().st_size != file_row["bytes"]):
            raise ValueError("hash mismatch")
        return view, manifest
    except (OSError, ValueError, KeyError, TypeError):
        raise HTTPException(status_code=404, detail="View not ready")


def files_state(p: Path, model_id: str, number: int) -> dict:
    """Sanitized build status; callers must authorize the project's model first."""
    _version_file(p, number)
    try:
        state = CE.solidcraft_queue.read_state(_files_root(), *_main_job(p, number)) or {"state": "waiting", "message": ""}
    except ValueError:
        log.error("project cad: configs of %s are written wrongly", model_id)
        state = {"state": "failed"}
    out = {"state": state.get("state", "waiting"),
           "message": "The view could not be built" if state.get("state") == "failed" else ""}
    for key in ("started_at", "finished_at"):
        if key in state: out[key] = state[key]
    if state.get("state") == "done":
        try:
            source = _version_file(p, number)
            job = _main_job(p, number)
            base = CE.solidcraft_queue.folder(_files_root(), *job[:3])
            manifest_path = base / "manifest.json"
            root = _files_root().resolve()
            if base.is_symlink() or manifest_path.is_symlink() or not manifest_path.resolve().is_relative_to(root):
                raise ValueError("unsafe manifest")
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if not isinstance(manifest, dict):
                raise ValueError("invalid manifest")
            if manifest.get("state") == "empty":
                digest = CE.solidcraft_queue.assembly_sha_for(source)
                if (digest is None or manifest.get("assembly_sha256") != digest
                        or manifest.get("model_sha256") != _digest(source)
                        or manifest.get("model_sha256") != CE._meta(source).get("sha256")
                        or manifest.get("schema") != CE.solidcraft_queue.SC.FILES_SCHEMA
                        or not CE.solidcraft_queue.SC.same_program(manifest.get("program"))
                        or manifest.get("parameters") != (job[3] if len(job) > 3 else {})
                        or manifest.get("files") != {}):
                    raise ValueError("empty manifest mismatch")
                out["empty"] = True
                out["built_at"] = manifest.get("built_at")
                return out
            _, manifest = _verified_view(p, model_id, number)
            out["view_sha256"] = manifest["files"]["view.glb"]["sha256"]
            out["built_at"] = manifest.get("built_at")
        except (OSError, ValueError, KeyError, TypeError, HTTPException):
            out = {"state": "lost", "message": "The view is temporarily unavailable"}
    return out


@router.get("/{project_id}/cad/models/{model_id}/versions/{number}/files")
def version_files(request: Request, project_id: str, model_id: str, number: int):
    _open(request, project_id)
    p, _row = _model(project_id, model_id)
    return JSONResponse(files_state(p, model_id, number), headers=_HEADERS)


@router.get("/{project_id}/cad/models/{model_id}/versions/{number}/view.glb")
def version_view(request: Request, project_id: str, model_id: str, number: int):
    _open(request, project_id)
    p, _row = _model(project_id, model_id)
    _version_file(p, number)
    path, _ = _verified_view(p, model_id, number)
    return FileResponse(path, media_type="model/gltf-binary", headers={**_HEADERS, "Cache-Control": "no-store"})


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
    return JSONResponse({**out, "version": CE._row(_versions(p)[-1], False)["number"]}, headers=_HEADERS)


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
            versions = _versions(p)
            newest = CE._row(versions[-1], False)["number"]
            if based_on != newest:
                raise HTTPException(status_code=409, detail={"code": "version", "version": newest,
                                                             "message": "Version %d was saved in the meantime; open it first" % newest})
            meta = _meta(user, note, content)
            # Assembly pins live in version metadata; a plain geometry save keeps them.
            previous_meta = CE._meta(versions[-1])
            if "parts" in previous_meta:
                previous_parts = _assembly._parts(versions[-1], generic=True)
                meta["parts"] = previous_parts
                meta["assembly_sha256"] = _assembly.parts_digest(meta["sha256"], previous_parts)
            out = CE._store(p, versions, versions[-1].name, content, meta, user)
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


# The assembly router has no prefix; inherit this router's /api/projects once.
from motor_ai_sim.development import project_cad_assembly as _assembly  # noqa: E402

router.include_router(_assembly.router)
