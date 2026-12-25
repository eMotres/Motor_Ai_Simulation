"""Routes of the mass-production checklist (owner 2026-11-23).  Mounted by ``api.py`` next to the production router.

Read: every production member who may see the production (the factory behind the NDA gate included) and global admins.  Write (a status
and its evidence): the production's owner / engineer, the factory (``oem`` role) and global admins.  A project viewer has neither.
Not exposed through MCP.  Every status change is written to the production's audit log."""
from __future__ import annotations

from typing import Any, Optional
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from motor_ai_sim.production import access, checklist, checklist_xlsx, models, scope, spec_config, store

router = APIRouter(prefix="/api/production", tags=["production"])


def _email(user: dict) -> str:
    return str(user.get("email") or "").strip().lower()


def _internal_ok(user: dict, production: dict) -> bool:
    """Our internal documents are not shown to the factory."""
    return access.is_admin(user) or models.is_member(_email(user), production) != "oem"


def _with_spec(data: dict, production: dict, die: str, config: str) -> dict:
    """The checklist names the specification configuration when it is not the as-built one (``spec_config``); no key otherwise."""
    spec = spec_config.block_for(production, die, config)
    if spec is not None:
        data["spec"] = spec
    return data


def _scoped(data: dict, user: dict, production: dict, die: str, config: str) -> dict:
    """A category-scoped supplier (``scope.py``): the items of his parts only (``part:<id>``), their counts recomputed; no spec block."""
    sc = scope.for_request(user, production, die, config)
    if sc is None:
        return data
    items = [_item_view(it, sc, production, die, config, _email(user))
             for it in data.get("items") or [] if str(it.get("key") or "").startswith("part:") and sc.has_part(str(it["key"])[5:])]
    return {k: v for k, v in data.items() if k != "spec"} | {"items": items, "stats": checklist.stats(items)}


def _item_view(item: dict, sc, production: dict, die: str, config: str, me: str) -> dict:
    """One checklist item for a scoped supplier: its evidence only when the evidence document is his (else none, note included), and
    other people as role labels (scope.people)."""
    out = dict(item)
    ev = out.get("evidence") if isinstance(out.get("evidence"), dict) else None
    if ev is not None:
        docs = {str(d.get("id")): d for d in (store.load_file(die, config, "documents.json") or {}).get("documents") or [] if isinstance(d, dict)}
        d = docs.get(str(ev.get("doc_id") or ""))
        if not (d is not None and sc.doc_visible(d)):
            out["evidence"] = None
    return scope.people(out, production, me)


def _can_write(user: dict, production: dict) -> bool:
    return access.is_admin(user) or models.is_member(_email(user), production) in ("owner", "engineer", "oem")


@router.get("/{die}/{config}/checklist")
def get_checklist(request: Request, die: str, config: str):
    user, production = access.require_member_with_full_view(request, die, config)
    data = _scoped(_with_spec(checklist.build(die, config, include_internal=_internal_ok(user, production)), production, die, config),
                   user, production, die, config)
    data["can_edit"] = _can_write(user, production)
    data["statuses"] = list(checklist.STATUSES)
    return data


@router.put("/{die}/{config}/checklist")
async def put_checklist_status(request: Request, die: str, config: str):
    """Body ``{key, status, evidence?: {doc_id, note}}``: set the status of one item (the item must be in the current list)."""
    user, production = access.require_member_with_full_view(request, die, config)
    if not _can_write(user, production):
        raise HTTPException(status_code=403, detail="Editor or factory access required.")
    try:
        body = await request.json()
    except ValueError:
        body = None
    return write_status(user, production, die, config, body)


def write_status(user: dict, production: dict, die: str, config: str, body: Any, via: str = "") -> dict:
    """The save of ``put_checklist_status``.  ``via``: who wrote it for the person (the assistant), for the audit."""
    try:
        update = checklist.validate_update(body)
        sc = scope.for_request(user, production, die, config)
        if sc is not None:
            key, ev = str(update.get("key") or ""), update.get("evidence") or {}
            docs = {str(d.get("id")): d for d in (store.load_file(die, config, "documents.json") or {}).get("documents") or [] if isinstance(d, dict)}
            if not (key.startswith("part:") and sc.has_part(key[5:])):
                raise ValueError("unknown_item")
            if update.get("has_evidence") and ev.get("doc_id") and not (str(ev["doc_id"]) in docs and sc.doc_visible(docs[str(ev["doc_id"])])):
                raise ValueError("unknown_document")
        done = checklist.set_status(die, config, _email(user), update, include_internal=_internal_ok(user, production))
    except ValueError as e:
        reason = str(e)
        if reason == "unknown_item":
            raise HTTPException(status_code=404, detail="Checklist item not found.")
        raise HTTPException(status_code=422, detail="Unknown evidence document." if reason == "unknown_document" else reason)
    store.append_audit(die, config, models.audit_entry(
        _email(user), "update", "checklist", update["key"],
        {"from": done["before"], "to": update["status"], "evidence": update["evidence"] if update["has_evidence"] else None, **({"via": via} if via else {})}))
    sc = scope.for_request(user, production, die, config)
    return done["item"] if sc is None else _item_view(done["item"], sc, production, die, config, _email(user))


@router.get("/{die}/{config}/checklist.xlsx")
def export_checklist_xlsx(request: Request, die: str, config: str):
    """The checklist as Excel (EN + 中文): an export only, there is no upload that changes requirements."""
    user, production = access.require_member_with_full_view(request, die, config)
    data = _scoped(_with_spec(checklist.build(die, config, include_internal=_internal_ok(user, production)), production, die, config),
                   user, production, die, config)
    payload = checklist_xlsx.build_workbook(data, production.get("title"))
    store.append_audit(die, config, models.audit_entry(_email(user), "download", "checklist_xlsx", "checklist", {}))
    name = f"{die}_{config}_checklist.xlsx"
    return Response(content=payload, media_type=checklist_xlsx.XLSX_MEDIA_TYPE,
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})
