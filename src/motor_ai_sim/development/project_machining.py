"""Project machining results and selection.

This API reads worker artifacts only. CAD and numerical dependencies remain in
the separate machining worker process.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

from motor_ai_sim.development import access
from motor_ai_sim.development import project_cad as CAD
from motor_ai_sim.development import project_model3d as PM
from motor_ai_sim.machining.parts import normalize, part_id
from motor_ai_sim.machining.storage import atomic_json, public_part, read_json
from motor_ai_sim.machining.worker import canonical_hash

router = APIRouter(prefix="/api/projects", tags=["development-machining"])
VERSION = re.compile(r"v[0-9]{4}")
PART = re.compile(r"[0-9a-f]{20}")
GENERATION = re.compile(r"[0-9a-f]{32}")


def _json(value: dict) -> JSONResponse:
    return JSONResponse(value, headers=CAD._HEADERS)


async def _body(request: Request) -> dict:
    total, chunks = 0, []
    async for chunk in request.stream():
        total += len(chunk)
        if total > 1024 * 1024:
            raise HTTPException(413, "Machining request is too large")
        chunks.append(chunk)
    try:
        value = json.loads(b"".join(chunks) or b"{}")
    except (ValueError, UnicodeDecodeError, RecursionError):
        value = None
    if not isinstance(value, dict):
        raise HTTPException(400, "A JSON object is required")
    return value


def _base() -> Path:
    return CAD._files_root().parent / "machining"


def _safe_output(path: Path) -> Path:
    root = _base()
    try:
        relative = path.relative_to(root)
    except ValueError:
        raise HTTPException(404, "Not found") from None
    current = root
    if current.is_symlink():
        raise HTTPException(404, "Not found")
    for segment in relative.parts:
        current = current / segment
        if current.is_symlink():
            raise HTTPException(404, "Not found")
    return path


def _context(request: Request, project_id: str, model_id: str | None = None, *, edit: bool = False):
    user, project, *_ = PM._context(request, project_id)
    role = access.membership(PM._email(user), project)
    if (str(user.get("role") or "").lower() in {"oem", "agent"} or access._agent_call()
            or not CAD.may_view(user, project) or not (access.is_staff(user) or role == "engineer")):
        raise HTTPException(404, "Not found")
    model = None
    if model_id is not None:
        # _model validates the identifier, project association and symlink boundary.
        path, model = CAD._model(project_id, model_id)
        if not CAD.may_view(user, project, model):
            raise HTTPException(404, "Not found")
    if edit and not CAD.may_edit(user, project):
        raise HTTPException(403, "Editing permission is required")
    return user, project, model


def _version(project_id: str, model_id: str, version: str) -> Path:
    if not VERSION.fullmatch(version):
        raise HTTPException(404, "Version not found")
    model_path, _ = CAD._model(project_id, model_id)
    CAD._version_file(model_path, int(version[1:]))
    return _safe_output(_base() / model_id / version)


def _result(path: Path) -> dict:
    row = read_json(path / "result.json")
    state = read_json(path / "state.json", {})
    if not isinstance(row, dict) or state.get("state") != "ready" or row.get("state") != "ready":
        raise HTTPException(409, "Machining check has not finished")
    return _validate_result(row)


def _validate_result(row: dict) -> dict:
    digest = row.get("result_sha256")
    if digest != canonical_hash({k: v for k, v in row.items() if k != "result_sha256"}):
        raise HTTPException(409, "Machining result does not match its stored hash")
    return row


def _part_path(version_path: Path, result: dict, part: str, filename: str) -> Path:
    generation = result.get("generation")
    if not isinstance(generation, str) or not GENERATION.fullmatch(generation):
        raise HTTPException(404, "Part generation not found")
    return _safe_output(version_path / "generations" / generation / "parts" / part / filename)


def _assert_requested_hash(request: Request, result: dict) -> None:
    requested = request.query_params.get("result_sha256")
    if requested is not None and requested != result.get("result_sha256"):
        raise HTTPException(409, "Machining result changed; reload this version")


def _public_model(project_id: str, user: dict, project: dict, model: dict) -> dict:
    model_id = model["id"]
    try:
        versions = CAD._versions(CAD._root() / model_id)
    except HTTPException as error:
        if error.status_code != 404:
            raise
        versions = []
    if not versions:
        return {"model_id": model_id, "title": model.get("title", model_id), "version": None,
                "state": "waiting", "parts": [], "display_version": None,
                "last_finished_version": None, "result_sha256": None}
    latest = versions[-1].stem
    folder = _safe_output(_base() / model_id)
    newest_state = read_json(folder / latest / "state.json", {"state": "waiting"})
    if newest_state.get("state") == "running":
        state = "running"
    else:
        state = newest_state.get("state", "waiting")
    finished = None
    failed_attempt = None
    for candidate in sorted(folder.glob("v[0-9][0-9][0-9][0-9]"), reverse=True) if folder.is_dir() else []:
        if candidate.is_symlink():
            continue
        try:
            stored = read_json(candidate / "result.json")
            finished = stored if isinstance(stored, dict) and stored.get("state") in {"ready", "failed", "no_parts"} else None
            if finished is None:
                continue
            if finished.get("state") in {"ready", "no_parts"}:
                break
            if failed_attempt is None:
                failed_attempt = finished
            finished = None
        except HTTPException:
            continue
    from motor_ai_sim.machining.catalogue import snapshot, digest
    current_revision = digest(snapshot(_base()))
    latest_result = read_json(folder / latest / "result.json", {})
    if state == "ready" and latest_result.get("catalogue_revision") != current_revision:
        state = "waiting"
    selections = normalize(read_json(_safe_output(folder / "parts.json")))
    from motor_ai_sim.machining.parts import METALS
    parts = []
    for name, choice in selections.items():
        parts.append({"id": part_id(name), "name": name, **choice,
                      "material_known": bool(METALS.search(choice["material"]))})
    display = finished or failed_attempt
    if display:
        summaries = {part.get("id"): part for part in display.get("parts", [])}
        parts = [{**summaries.get(part["id"], {}), **part} for part in parts]
    row = {"model_id": model_id, "title": model.get("title", model_id),
           "version": int(latest[1:]), "state": state, "parts": parts,
           "last_finished_version": finished.get("version") if finished and finished.get("state") in {"ready", "no_parts"} else None,
           "display_version": display.get("version") if display else None,
           "last_attempt_version": failed_attempt.get("version") if failed_attempt else (finished.get("version") if finished else None),
           "result_sha256": display.get("result_sha256") if display else None,
           "common_cutters": display.get("common_cutters", []) if display else [],
           "common_tool_count": display.get("common_tool_count") if display else None,
           "common_tool_pieces": display.get("common_tool_pieces") if display else None}
    # A failed retry can retain the last ready result. Its failure belongs to
    # state.json (or attempt.json), not to the result displayed above.
    if state in {"failed", "too_large", "waiting", "no_parts"}:
        detail = newest_state.get("error") or newest_state.get("reason")
        if not detail and state in {"failed", "no_parts"}:
            attempt = read_json(folder / latest / "attempt.json", {})
            detail = attempt.get("error") if isinstance(attempt, dict) else None
        if not detail and state == "failed":
            current_result = read_json(folder / latest / "result.json", {})
            detail = current_result.get("error") if isinstance(current_result, dict) else None
        if detail:
            row["error" if state == "failed" else "reason"] = str(detail)
    return public_part(row, access.sees_prices(user, project))


@router.get("/{project_id}/machining")
async def list_machining(request: Request, project_id: str):
    user, project, _ = _context(request, project_id)
    return _json({"can_view": True, "can_edit": CAD.may_edit(user, project),
            "models": [_public_model(project_id, user, project, model) for model in CAD._all()
                       if project_id in model.get("projects", []) and CAD.may_view(user, project, model)]})


def _tool_view(catalogue: dict, user: dict, project: dict) -> dict:
    from motor_ai_sim.machining.catalogue import digest
    return {"catalogue": public_part(catalogue, access.sees_prices(user, project)),
            "revision": digest(catalogue), "can_edit": CAD.may_edit(user, project),
            "can_see_money": access.sees_prices(user, project)}


@router.get("/{project_id}/machining/tools")
async def get_tools(request: Request, project_id: str):
    from motor_ai_sim.machining.catalogue import snapshot
    user, project, _ = _context(request, project_id)
    _safe_output(_base() / "tools.json")
    return _json(_tool_view(snapshot(_base()), user, project))


@router.put("/{project_id}/machining/tools")
async def put_tools(request: Request, project_id: str):
    from motor_ai_sim import json_store
    from motor_ai_sim.machining.catalogue import snapshot, validate, digest
    user, project, _ = _context(request, project_id, edit=True)
    body = await _body(request)
    path = _safe_output(_base() / "tools.json")
    with json_store.lock_for(path):
        current = snapshot(_base())
        if body.get("revision") != digest(current):
            raise HTTPException(409, "Tools changed; reload the catalogue")
        try:
            candidate = validate(body.get("catalogue"))
        except (ValueError, TypeError) as error:
            raise HTTPException(422, str(error)) from None
        if not access.sees_prices(user, project):
            old = {r["id"]: r for r in current["tools"]}
            for row in candidate["tools"]:
                if row.get("price") is not None:
                    raise HTTPException(403, "Price permission is required")
                if "price" in old.get(row["id"], {}):
                    row["price"] = old[row["id"]]["price"]
        atomic_json(path, {"revision": digest(candidate), "catalogue": candidate})
    # Readers derive stale status from the revision; do not race the worker's
    # state.json writes. The serial worker discovers stale stored versions.
    return _json(_tool_view(candidate, user, project))


@router.get("/{project_id}/machining/{model_id}/parts")
async def get_parts(request: Request, project_id: str, model_id: str):
    _context(request, project_id, model_id)
    return _json({"parts": normalize(read_json(_safe_output(_base() / model_id / "parts.json")))})


@router.put("/{project_id}/machining/{model_id}/parts")
async def put_parts(request: Request, project_id: str, model_id: str):
    _context(request, project_id, model_id, edit=True)
    body = await _body(request)
    parts = normalize(body.get("parts"))
    if not parts:
        raise HTTPException(422, "Parts list is required")
    atomic_json(_safe_output(_base() / model_id / "parts.json"), parts)
    return _json({"parts": parts})


@router.post("/{project_id}/machining/{model_id}/check")
async def request_check(request: Request, project_id: str, model_id: str):
    _context(request, project_id, model_id, edit=True)
    body = await _body(request)
    number = CAD._number(body.get("version"), "version")
    path = _version(project_id, model_id, "v%04d" % number)
    marker = path.parent / ("request-v%04d" % number)
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("requested\n", encoding="utf-8")
    atomic_json(path / "state.json", {"state": "waiting", "version": number})
    return _json({"state": "waiting", "version": number})


@router.get("/{project_id}/machining/{model_id}/{version}/verdict")
async def verdict(request: Request, project_id: str, model_id: str, version: str):
    _context(request, project_id, model_id)
    path = _version(project_id, model_id, version)
    state = read_json(path / "state.json", {})
    if not isinstance(state, dict):
        state = {}
    out = {"version": int(version[1:]), "state": state.get("state", "waiting")}
    if state.get("error"):
        out["error"] = str(state["error"])
    if state.get("reason"):
        out["reason"] = str(state["reason"])
    if out["state"] in {"ready", "failed", "no_parts"}:
        result = read_json(path / "result.json", {})
        if out["state"] == "failed" and (not isinstance(result, dict) or result.get("state") != "failed"):
            result = read_json(path / "attempt.json", {})
    else:
        result = {}
    if isinstance(result, dict):
        parts = result.get("parts")
        if isinstance(parts, list):
            out["parts"] = [{"verdict": p.get("verdict"), "issue_count": p.get("issue_count", 0)}
                            for p in parts if isinstance(p, dict)]
        if result.get("error") and "error" not in out:
            out["error"] = str(result["error"])
    from motor_ai_sim.machining.catalogue import snapshot, digest
    if out["state"] == "ready" and result.get("catalogue_revision") != digest(snapshot(_base())):
        out["state"] = "waiting"
        out["reason"] = "Tools changed"
    return _json(out)


@router.get("/{project_id}/machining/{model_id}/{version}/{part}/scene.glb")
async def scene(request: Request, project_id: str, model_id: str, version: str, part: str):
    _context(request, project_id, model_id)
    path = _version(project_id, model_id, version)
    stored = read_json(path / "result.json")
    row = _validate_result(stored) if isinstance(stored, dict) and stored.get("state") in {"ready", "failed"} else _result(path)
    _assert_requested_hash(request, row)
    if not PART.fullmatch(part) or not any(p.get("id") == part and p.get("state") == "ready" for p in row.get("parts", [])):
        raise HTTPException(404, "Part not found")
    scene_path = _part_path(path, row, part, "scene.glb")
    if scene_path.is_symlink() or not scene_path.is_file():
        raise HTTPException(404, "Scene not found")
    return FileResponse(scene_path, media_type="model/gltf-binary", headers=CAD._HEADERS)


@router.get("/{project_id}/machining/{model_id}/{version}/{part}/process.json")
async def machining_process(request: Request, project_id: str, model_id: str, version: str, part: str):
    user, project, _ = _context(request, project_id, model_id)
    path = _version(project_id, model_id, version)
    stored = read_json(path / "result.json")
    row = _validate_result(stored) if isinstance(stored, dict) and stored.get("state") in {"ready", "failed"} else _result(path)
    _assert_requested_hash(request, row)
    if not PART.fullmatch(part) or not any(p.get("id") == part and p.get("state") == "ready" for p in row.get("parts", [])):
        raise HTTPException(404, "Part not found")
    record_path = _part_path(path, row, part, "part.json")
    record = read_json(record_path)
    if not isinstance(record, dict) or record.get("id") != part or record.get("version") != row.get("version"):
        raise HTTPException(404, "Part not found")
    _part_path(path, row, part, "process.json")
    from motor_ai_sim.machining.process.artifact import read_artifact
    try:
        raw = read_artifact(record_path.parent, record.get("process", {}))
    except (OSError, ValueError, TypeError) as error:
        raise HTTPException(404, "Machining animation unavailable; run a new check") from error
    return _json(public_part(json.loads(raw), access.sees_prices(user, project)))


@router.get("/{project_id}/machining/{model_id}/{version}/{part}")
async def part_machining(request: Request, project_id: str, model_id: str, version: str, part: str):
    user, project, _ = _context(request, project_id, model_id)
    path = _version(project_id, model_id, version)
    stored = read_json(path / "result.json")
    row = _validate_result(stored) if isinstance(stored, dict) and stored.get("state") in {"ready", "failed"} else _result(path)
    _assert_requested_hash(request, row)
    if not PART.fullmatch(part) or not any(p.get("id") == part and p.get("state") == "ready" for p in row.get("parts", [])):
        raise HTTPException(404, "Part not found")
    record_path = _part_path(path, row, part, "part.json")
    if record_path.is_symlink():
        raise HTTPException(404, "Part not found")
    record = read_json(record_path)
    if not isinstance(record, dict) or record.get("id") != part or record.get("version") != row.get("version"):
        raise HTTPException(404, "Part not found")
    return _json(public_part(record, access.sees_prices(user, project)))
