import json

from fastapi import APIRouter, Depends, HTTPException, Request
from motor_ai_sim import auth
from motor_ai_sim.development import grant_cleanup, models, store
from motor_ai_sim.development import motors as development_motors

router = APIRouter(prefix="/api/admin/projects", tags=["admin-development"])


def _email(user: dict) -> str:
    return str(user.get("email") or "").strip().lower()


def _drain(admin_user: dict) -> None:
    """The stale "grants may need review" rows go by themselves (owner 2026-10-27): an idempotent pass over the stored
    candidates before they are shown.  Never fails the read."""
    try:
        grant_cleanup.drain_all(actor=_email(admin_user))
    except Exception:                                        # noqa: BLE001
        pass


@router.get("")
def admin_list(admin_user: dict = Depends(auth.require_admin)):
    _drain(admin_user)
    projects = []
    for project in store.list_projects():
        draft = store.load_json(project["id"], "draft.json", {"draft": {}})
        activity = _last_activity(project)
        projects.append({**project,
                         "completeness": models.completeness(draft.get("draft", {})),
                         "motors": list(project.get("linked_motors") or []),
                         "last_activity": activity,
                         "grant_removal_candidates": list(project.get("grant_removal_candidates") or [])})
    return {"projects": projects}


def _last_activity(project: dict) -> str | None:
    audit_path = store.path_for(project["id"]) / "audit.jsonl"
    latest = None
    try:
        for line in audit_path.read_text(encoding="utf-8").splitlines():
            try:
                event = json.loads(line)
                timestamp = event.get("time") if isinstance(event, dict) else None
                if timestamp and (latest is None or str(timestamp) > str(latest)):
                    latest = timestamp
            except (ValueError, TypeError):
                continue
    except OSError:
        pass
    return latest or project.get("updated_at") or project.get("created_at")


@router.post("")
async def admin_create(request: Request, admin_user: dict = Depends(auth.require_admin)):
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Expected JSON object")
    # The id is never typed (owner 2026-11-11): an explicit id is still accepted (scripts), otherwise it comes from the title.
    requested_id = str(body.get("id") or "").strip().lower()
    if requested_id and not store.valid_id(requested_id):
        raise HTTPException(status_code=422, detail="id must be a lowercase slug")
    if not requested_id and not str(body.get("title") or "").strip():
        raise HTTPException(status_code=422, detail="title is required")
    from motor_ai_sim.development import self_service
    ids = iter([requested_id]) if requested_id else self_service.candidate_ids(str(body.get("title") or ""))
    project = None
    for project_id in ids:
        try:
            project = models.project_record(project_id, body, _email(admin_user))
            store.create_project(project)
            break
        except FileExistsError:
            if requested_id:
                raise HTTPException(status_code=409, detail="Project already exists")
            project = None
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
    if project is None:
        raise HTTPException(status_code=409, detail="Could not find a free project id")
    project_id = project["id"]
    store.save_json(project_id, "draft.json", {"draft": {"fields": {}, "mission_profile": [], "mission_profile_status": "missing", "production": {}, "provenance": {}}, "revision": 0, "version": None})
    store.append_audit(project_id, _email(admin_user), "create", "project", project_id, {})
    return project


@router.post("/{project_id}/members")
async def admin_add_member(project_id: str, request: Request,
                           admin_user: dict = Depends(auth.require_admin)):
    from motor_ai_sim.development import routes as project_routes
    # Preserve the stage-1 transaction, grant ledger, rollback and audit behavior.
    return await project_routes.add_member(request, project_id)


@router.delete("/{project_id}/members")
async def admin_remove_member(project_id: str, request: Request, email: str,
                              admin_user: dict = Depends(auth.require_admin)):
    from motor_ai_sim.development import routes as project_routes
    return await project_routes.remove_member(request, project_id, email)


@router.put("/{project_id}/chat")
def admin_chat_link(project_id: str, body: dict, admin_user: dict = Depends(auth.require_admin)):
    """``{"linked": true | false}``: may the chat server ask for the files of this project (routes/chat_integration.py).  Default off."""
    if set(body) != {"linked"} or not isinstance(body["linked"], bool):
        raise HTTPException(status_code=422, detail='Send {"linked": true | false}')
    if store.get_project(project_id) is None:
        raise HTTPException(status_code=404, detail="Project not found")
    store.mutate_project(project_id, lambda project: project.update(chat_linked=body["linked"]))
    store.append_audit(project_id, _email(admin_user), "chat.link" if body["linked"] else "chat.unlink", "project", project_id)
    return {"linked": body["linked"]}


@router.put("/{project_id}/nda_waiver")
def admin_nda_waiver(project_id: str, body: dict, admin_user: dict = Depends(auth.require_admin)):
    """``{"email": ..., "waived": true | false}``: a member works in this one project without an NDA (``project_model3d.nda_waived``)."""
    from motor_ai_sim.development import members, project_model3d
    if set(body) != {"email", "waived"} or not isinstance(body["email"], str) or not isinstance(body["waived"], bool):
        raise HTTPException(status_code=422, detail='Send {"email": "...", "waived": true | false}')
    email, key = body["email"].strip().lower(), project_model3d.NDA_WAIVED
    project = store.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    if body["waived"] and not any(members.address(m) == email for m in members.own(project)):
        raise HTTPException(status_code=422, detail="Only for a member of this project")

    def change(doc: dict) -> None:
        doc[key] = sorted({*(doc.get(key) or []), email} if body["waived"] else {*(doc.get(key) or [])} - {email})
    store.mutate_project(project_id, change)
    store.append_audit(project_id, _email(admin_user), "nda.waive" if body["waived"] else "nda.require", "member", email)
    return {"email": email, "waived": body["waived"]}


@router.post("/{project_id}/motors")
async def admin_link_motor(project_id: str, request: Request,
                           admin_user: dict = Depends(auth.require_admin)):
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Expected JSON object")
    linked = development_motors.link_motor(project_id, body.get("die", ""), body.get("config", ""), request)
    store.append_audit(project_id, _email(admin_user), "motor.link", "motor",
                       f"{linked['die']}/{linked['config']}")
    return {"motor": linked}


@router.delete("/{project_id}/motors")
def admin_unlink_motor(project_id: str, die: str, config: str,
                       admin_user: dict = Depends(auth.require_admin)):
    project = store.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    development_motors.unlink_motor(project_id, die, config, actor=_email(admin_user))
    store.append_audit(project_id, _email(admin_user), "motor.unlink", "motor", f"{die}/{config}")
    return {"ok": True}


@router.get("/{project_id}/grant-removal-candidates")
def admin_grant_removal_candidates(project_id: str,
                                   admin_user: dict = Depends(auth.require_admin)):
    _drain(admin_user)
    project = store.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return {"candidates": list(project.get("grant_removal_candidates") or [])}
