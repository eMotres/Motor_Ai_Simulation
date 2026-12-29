"""Assembly pins for project CAD models.

An assembly version owns its source file and records immutable references to
other project model versions.  Child source files and rendered files remain in
their own project model folders.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from motor_ai_sim.development import cad_write_right as write_right
from motor_ai_sim.development import project_model3d as PM
from motor_ai_sim.routes import cad_editor as CE

router = APIRouter(tags=["development-cad-assembly"])

MAX_DIRECT_PARTS = 64
MAX_DEPTH = 16
MAX_INSTANCES = 256
_REF_KEYS = frozenset({"project_id", "model_id", "version", "place"})
_PLACE_KEYS = frozenset({"position_mm", "rotation_deg"})
_GENERIC_INVALID = "Assembly metadata is invalid"


def _pc():
    """Import the project CAD module only after route modules are loaded."""
    from motor_ai_sim.development import project_cad as PC

    return PC


def _invalid() -> HTTPException:
    return HTTPException(status_code=500, detail=_GENERIC_INVALID)


def _bad_part(message: str = "Invalid assembly part reference") -> HTTPException:
    return HTTPException(status_code=422, detail=message)


def _finite_triplet(value: Any, field: str, *, generic: bool) -> list[float]:
    if not isinstance(value, list) or len(value) != 3:
        raise _invalid() if generic else _bad_part("%s must contain three finite numbers" % field)
    out: list[float] = []
    for item in value:
        try:
            valid = not isinstance(item, bool) and isinstance(item, (int, float)) and math.isfinite(float(item))
        except (OverflowError, ValueError):
            valid = False
        if not valid:
            raise _invalid() if generic else _bad_part("%s must contain three finite numbers" % field)
        out.append(float(item))
    return out


def _place(value: Any, *, generic: bool) -> dict:
    if not isinstance(value, dict) or set(value) != _PLACE_KEYS:
        raise _invalid() if generic else _bad_part("place must contain position_mm and rotation_deg")
    return {"position_mm": _finite_triplet(value["position_mm"], "position_mm", generic=generic),
            "rotation_deg": _finite_triplet(value["rotation_deg"], "rotation_deg", generic=generic)}


def _reference(value: Any, *, generic: bool) -> dict:
    if not isinstance(value, dict) or set(value) != _REF_KEYS:
        raise _invalid() if generic else _bad_part()
    project_id, model_id, version = value["project_id"], value["model_id"], value["version"]
    if (not isinstance(project_id, str) or not project_id or not CE._ID.fullmatch(project_id)
            or not isinstance(model_id, str) or not CE._ID.fullmatch(model_id) or not model_id.startswith("prj-")
            or isinstance(version, bool) or not isinstance(version, int) or not 1 <= version <= 9999):
        raise _invalid() if generic else _bad_part()
    return {"project_id": project_id, "model_id": model_id, "version": version,
            "place": _place(value["place"], generic=generic)}


def parts_digest(source_sha256: str, parts: list[dict]) -> str:
    """Bind assembly pins and placement to the exact source revision."""
    canonical = json.dumps(parts, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(source_sha256.encode("ascii") + b"\0" + canonical).hexdigest()


def _parts(path: Path, *, generic: bool) -> list[dict]:
    PC = _pc()
    meta = CE._meta(path)
    try:
        if not isinstance(meta.get("sha256"), str) or PC._digest(path) != meta["sha256"]:
            raise ValueError("source hash mismatch")
    except (OSError, ValueError):
        raise _invalid() if generic else _bad_part("The referenced model version is damaged")
    value = meta.get("parts", [])
    if not isinstance(value, list):
        raise _invalid() if generic else _bad_part("parts must be a list")
    if "parts" in meta and meta.get("assembly_sha256") != parts_digest(meta["sha256"], value):
        raise _invalid() if generic else _bad_part("The referenced assembly metadata is damaged")
    if len(value) > MAX_DIRECT_PARTS:
        raise _invalid() if generic else _bad_part("parts may contain at most %d direct references" % MAX_DIRECT_PARTS)
    return [_reference(item, generic=generic) for item in value]


def _visible_project(request: Request, project_id: str) -> tuple[dict, dict] | None:
    """Return the normal project context, or hide the project from this caller."""
    try:
        user, project, _role, _staff = PM._context(request, project_id)
        return (user, project) if _pc().may_view(user, project) else None
    except HTTPException:
        return None


def _resolved(request: Request, ref: dict, *, generic: bool) -> tuple[dict, dict, Path, Path] | None:
    """Resolve an accessible exact model version without exposing hidden data."""
    visible = _visible_project(request, ref["project_id"])
    if visible is None:
        return None
    _user, project = visible
    PC = _pc()
    try:
        model_path, model = PC._model(ref["project_id"], ref["model_id"])
        if not PC.may_view(_user, project, model):
            return None
        version_path = PC._version_file(model_path, ref["version"])
    except (HTTPException, OSError, ValueError, TypeError):
        raise _invalid() if generic else _bad_part("The referenced model version was not found")
    return project, model, model_path, version_path


def hidden_work_part(request: Request, project_id: str, model_id: str, number: int) -> bool:
    """Keep legacy partial scenes, but disclose none of a scene containing a hidden work model."""
    count = [0]
    def visit(pid: str, mid: str, version: int, ancestors: set[str]) -> bool:
        if mid in ancestors or len(ancestors) > MAX_DEPTH or count[0] > MAX_INSTANCES:
            raise _invalid()
        PC = _pc()
        context = _visible_project(request, pid)
        try:
            p, row = PC._model(pid, mid)
            if row.get("for_work") is True and (context is None or not PC.may_view(context[0], context[1], row)):
                return True
            source = PC._version_file(p, version)
            for ref in (_parts(source, generic=True) if "parts" in CE._meta(source) else []):
                count[0] += 1
                if visit(ref["project_id"], ref["model_id"], ref["version"], ancestors | {mid}):
                    return True
        except (HTTPException, OSError, ValueError, TypeError):
            if context is None:
                return True
            raise
        return False
    return visit(project_id, model_id, number, set())


def _safe_files(path: Path, model_id: str, version: int) -> dict:
    """Return only the sanitized render state, even when a worker file is absent."""
    try:
        return _pc().files_state(path, model_id, version)
    except (HTTPException, OSError, ValueError, KeyError, TypeError):
        return {"state": "lost", "message": "The view is temporarily unavailable"}


def _newer(path: Path, version: int) -> int | None:
    try:
        versions = _pc()._versions(path)
        latest = CE._row(versions[-1], False)["number"] if versions else version
    except (HTTPException, OSError, ValueError, KeyError, TypeError):
        raise _invalid()
    return latest if latest > version else None


def _direct_part(request: Request, ref: dict) -> dict | None:
    found = _resolved(request, ref, generic=True)
    if found is None:
        return None
    project, model, _path, _version_path = found
    return {**ref, "project_title": project.get("title", ""), "title": model.get("title", ""),
            "newer_version": _newer(_path, ref["version"])}


def _scene(request: Request, ref: dict, ancestors: set[str], depth: int, count: list[int]) -> dict:
    found = _resolved(request, ref, generic=True)
    if found is None:
        return {"restricted": True}
    project, model, model_path, version_path = found
    if ref["model_id"] in ancestors or depth > MAX_DEPTH:
        raise _invalid()
    if depth:
        count[0] += 1
        if count[0] > MAX_INSTANCES:
            raise _invalid()
    children: list[dict] = []
    restricted = False
    for raw in _parts(version_path, generic=True):
        child = _reference(raw, generic=True)
        if _visible_project(request, child["project_id"]) is None:
            restricted = True
            continue
        if child["model_id"] in ancestors | {ref["model_id"]} or depth >= MAX_DEPTH:
            raise _invalid()
        rendered = _scene(request, child, ancestors | {ref["model_id"]}, depth + 1, count)
        if set(rendered) == {"restricted"}:
            restricted = True
            continue
        if rendered["restricted"]:
            restricted = True
        children.append(rendered)
    files = _safe_files(model_path, ref["model_id"], ref["version"])
    return {"project_id": ref["project_id"], "model_id": ref["model_id"], "version": ref["version"],
            "title": model.get("title", ""), "place": ref["place"],
            "files": files, "children": children, "restricted": restricted,
            "complete": files["state"] == "done" and not restricted and all(child["complete"] for child in children)}


def _validate_for_write(request: Request, parts: list[Any], root_model_id: str) -> list[dict]:
    if not isinstance(parts, list):
        raise _bad_part("parts must be a list")
    if len(parts) > MAX_DIRECT_PARTS:
        raise _bad_part("parts may contain at most %d direct references" % MAX_DIRECT_PARTS)
    count = [0]

    def visit(raw: Any, ancestors: set[str], depth: int) -> dict:
        ref = _reference(raw, generic=False)
        if ref["model_id"] in ancestors:
            raise _bad_part("assembly parts may not contain cycles")
        if depth > MAX_DEPTH:
            raise _bad_part("assembly nesting is too deep")
        found = _resolved(request, ref, generic=False)
        if found is None:
            raise HTTPException(status_code=403, detail="The referenced project is not accessible")
        count[0] += 1
        if count[0] > MAX_INSTANCES:
            raise _bad_part("assembly contains too many instances")
        _project, _model, _model_path, version_path = found
        nested = _parts(version_path, generic=False)
        for child in nested:
            visit(child, ancestors | {ref["model_id"]}, depth + 1)
        return ref

    return [visit(raw, {root_model_id}, 1) for raw in parts]


@router.get("/{project_id}/cad/models/{model_id}/versions/{number}/assembly")
def read_assembly(request: Request, project_id: str, model_id: str, number: int):
    """Return a recursively filtered scene of one immutable assembly version."""
    PC = _pc()
    _user, _project = PC._open(request, project_id)
    model_path, model = PC._model(project_id, model_id)
    version_path = PC._version_file(model_path, number)
    if hidden_work_part(request, project_id, model_id, number):
        return JSONResponse({"parts": [], "restricted": True,
                             "scene": {"project_id": project_id, "model_id": model_id, "version": number,
                                       "title": model.get("title", ""),
                                       "place": {"position_mm": [0, 0, 0], "rotation_deg": [0, 0, 0]},
                                       "files": {"state": "lost", "message": "The view is temporarily unavailable"},
                                       "children": [], "restricted": True, "complete": False}}, headers=PC._HEADERS)
    refs = _parts(version_path, generic=True)
    direct = [row for ref in refs if (row := _direct_part(request, ref)) is not None]
    root_ref = {"project_id": project_id, "model_id": model_id, "version": number,
                "place": {"position_mm": [0, 0, 0], "rotation_deg": [0, 0, 0]}}
    scene = _scene(request, root_ref, set(), 0, [0])
    return JSONResponse({"parts": direct, "scene": scene, "restricted": scene["restricted"]}, headers=PC._HEADERS)


@router.put("/{project_id}/cad/models/{model_id}/parts")
async def write_parts(request: Request, project_id: str, model_id: str):
    """Pin accessible child versions in a new parent draft and consume the turn."""
    PC = _pc()
    user, _project = PC._open(request, project_id, edit=True)
    model_path, model = PC._model(project_id, model_id)
    body = await PC._body(request)
    ticket = PC._ticket(body)
    based_on = PC._number(body.get("based_on"), "based_on")
    note = CE._line(body.get("note"), CE.MAX_NOTE, "note")
    normalized = await run_in_threadpool(_validate_for_write, request, body.get("parts"), model_id)

    def run() -> dict:
        who = PM._email(user)
        with write_right.writing(model_id, who, ticket), CE._model_lock(model_path):
            versions = PC._versions(model_path)
            newest = CE._row(versions[-1], False)["number"]
            if based_on != newest:
                raise HTTPException(status_code=409, detail={"code": "version", "version": newest,
                                                             "message": "Version %d was saved in the meantime; open it first" % newest})
            # Access and nested pins may have changed since request parsing.
            _validate_for_write(request, normalized, model_id)
            source = versions[-1]
            source_meta = CE._meta(source)
            try:
                content = source.read_bytes()
                sha = source_meta["sha256"]
                if not isinstance(sha, str) or hashlib.sha256(content).hexdigest() != sha:
                    raise ValueError("source hash mismatch")
            except (OSError, KeyError, TypeError, ValueError):
                raise HTTPException(status_code=409, detail="The base version cannot be read safely; nothing was saved")
            fmt = source_meta.get("format")
            if fmt not in ("json", "sc"):
                fmt = CE._format(source, source == versions[0])
            meta = {"author": who, "note": note, "format": fmt, "sha256": sha, "parts": normalized,
                    "assembly_sha256": parts_digest(sha, normalized)}
            out = CE._store(model_path, versions, source.name, content, meta, user)
        saved = PC._version_row(model_path, model, model_path / out["version"])
        PC._audit(project_id, user, "cad.parts", model_id, {"version": saved["number"], "based_on": based_on,
                                                              "parts": len(normalized), "note": note})
        return {**saved, "right": write_right.status(model_id)}

    try:
        return JSONResponse(await run_in_threadpool(run), headers=PC._HEADERS)
    except write_right.RightLost as exc:
        raise PC._lost(exc)
