"""Strength of any part (Simulations > Mechanical > Any part): static stress and natural modes of a STEP.  The calculation is in
``motor_ai_sim.structural``; the runs belong to a project (``structural/runs.py`` has the rights).  Served by the compute worker (``roles.py``).

    GET    /api/structural/{project}/sources               the STEP files this caller may compute on
    POST   /api/structural/{project}/upload                one more STEP (multipart: file, revision)
    POST   /api/structural/{project}/geometry              {kind, id, bodies?} -> {key, status}: read it (a short job)
    GET    /api/structural/{project}/geometry/{key}        its state, then bodies and faces
    GET    /api/structural/{project}/geometry/{key}/surface.bin
    GET    /api/structural/{project}/runs                  the list, each marked outdated when its STEP changed
    POST   /api/structural/{project}/runs                  {geometry, setup, name} -> {id, status}
    GET    /api/structural/{project}/runs/{run}            state, set-up, result
    GET    /api/structural/{project}/runs/{run}/fields.bin, /report.pdf
    POST   /api/structural/{project}/runs/{run}/stop
    POST   /api/structural/{project}/runs/{run}/match      {geometry} -> the picked faces on another revision
    PATCH  /api/structural/{project}/runs/{run}            {name, archived, internal, excitation}: a new excitation of a finished run (409 otherwise) is
                                                           computed again from the stored modes, with no new FEM
"""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse

from motor_ai_sim import jobs as _jobs
from motor_ai_sim.development import access, project_model3d
from motor_ai_sim.development.project_uploads import bounded_form
from motor_ai_sim.structural import runs

router = APIRouter(prefix="/api/structural", tags=["structural"])
_NO_STORE = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}


def _caller(request: Request, project_id: str) -> runs.Caller:
    user, project, role = access.require_project(request, project_id)
    if str(user.get("role") or "").lower() == "oem":
        raise HTTPException(404, "Project not found")           # the factory has Production, never the project's calculations
    return runs.Caller(user, project, role, request.headers.get("authorization"))


def _seen(request: Request, c: runs.Caller, source: dict, what: str) -> None:
    """A customer who looks at the shape of a part is written into the traced log, like a view of the 3-D model itself."""
    if not c.staff:
        row = {"id": source.get("id"), "name": source.get("name"), "revision": source.get("revision"), "sha256": source.get("sha256"), "size": source.get("size")}
        project_model3d._trace(request, c.user, c.id, row, "project_structural_" + what)


def _queued(fn, *a):
    try:
        return fn(*a)
    except (_jobs.ComputeNotHere, _jobs.WorkerDraining) as ex:
        raise HTTPException(503, str(ex), headers={"Retry-After": "30"})


@router.get("/{project_id}/sources")
def get_sources(request: Request, project_id: str) -> Dict[str, Any]:
    c = _caller(request, project_id)
    return {"sources": runs.sources(c), "can_edit": c.can_edit, "max_bytes": runs.MAX_BYTES}


@router.post("/{project_id}/upload")
async def upload(request: Request, project_id: str) -> Dict[str, Any]:
    c = _caller(request, project_id)
    c.require_edit()
    form = await bounded_form(request, runs.MAX_BYTES)
    try:
        f = form.get("file")
        if f is None or isinstance(f, str):
            raise HTTPException(400, "No file uploaded")
        return await run_in_threadpool(runs.add_upload, c, f.file, f.filename or "part.step", str(form.get("revision") or ""))
    finally:
        await form.close()


@router.post("/{project_id}/geometry")
def read_step(request: Request, project_id: str, body: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
    c = _caller(request, project_id)
    return _queued(runs.start_reading, c, str(body.get("kind") or ""), str(body.get("id") or ""), body.get("bodies"))


@router.get("/{project_id}/geometry/{key}")
def get_geometry(request: Request, project_id: str, key: str) -> Dict[str, Any]:
    return runs.reading(_caller(request, project_id), key)


@router.get("/{project_id}/geometry/{key}/surface.bin")
def get_surface(request: Request, project_id: str, key: str):
    c = _caller(request, project_id)
    p, source = runs.surface_path(c, key)
    _seen(request, c, source, "view")
    return FileResponse(p, media_type="application/octet-stream", headers=_NO_STORE)


@router.get("/{project_id}/runs")
def get_runs(request: Request, project_id: str, archived: bool = False) -> Dict[str, Any]:
    return runs.list_runs(_caller(request, project_id), archived)


@router.post("/{project_id}/runs")
def post_run(request: Request, project_id: str, body: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
    c = _caller(request, project_id)
    return _queued(runs.start_run, c, str(body.get("geometry") or ""), body.get("setup"), str(body.get("name") or ""), body.get("internal"))


@router.get("/{project_id}/runs/{run_id}")
def get_run(request: Request, project_id: str, run_id: str) -> Dict[str, Any]:
    return runs.get_run(_caller(request, project_id), run_id)


@router.get("/{project_id}/runs/{run_id}/fields.bin")
def get_fields(request: Request, project_id: str, run_id: str):
    c = _caller(request, project_id)
    p, row = runs.run_file(c, run_id, "fields.bin")
    _seen(request, c, row["source"], "view")
    return FileResponse(p, media_type="application/octet-stream", headers=_NO_STORE)


@router.get("/{project_id}/runs/{run_id}/report.pdf")
def get_report(request: Request, project_id: str, run_id: str):
    c = _caller(request, project_id)
    p, row = runs.run_file(c, run_id, "report.pdf")
    _seen(request, c, row["source"], "report")
    return FileResponse(p, media_type="application/pdf", filename="Strength_%s.pdf" % run_id, headers=_NO_STORE)


@router.post("/{project_id}/runs/{run_id}/stop")
def stop_run(request: Request, project_id: str, run_id: str) -> Dict[str, Any]:
    return runs.stop_run(_caller(request, project_id), run_id)


@router.post("/{project_id}/runs/{run_id}/match")
def match_run(request: Request, project_id: str, run_id: str, body: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
    return runs.match(_caller(request, project_id), run_id, str(body.get("geometry") or ""))


@router.patch("/{project_id}/runs/{run_id}")
def patch_run(request: Request, project_id: str, run_id: str, body: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
    return runs.patch_run(_caller(request, project_id), run_id, body)
