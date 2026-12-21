"""The productions of a project's linked motors (owner 2026-11-02) and of its linked productions (owner 2026-12-14).

``GET /api/projects/{project_id}/productions``: one entry per linked motor that has a Production record (a project can
link several motors - M1, G1, G2 - so several entries).  A motor production has no manual link; the link IS the project's
``linked_motors`` (``production.project_link``).  A production that is NOT a catalog motor (electronics, an assembly: the
thrust stand's control unit, meters and the stand itself) is linked by hand: the project's ``linked_productions``
(``[{die, config, status, linked_at, linked_by}]``, ``POST`` / ``DELETE /productions/link``), one project per production.

Each entry tells what the CALLER would see when it opens that production in the Production module, with the same rules
the production routes apply:

* a production member (owner / engineer / oem) and a global admin: their own production view;
* any other project member who is OUR STAFF (global account role, ``project_link.viewer_role``): the derived read-only
  ``viewer`` - visible (not internal) documents, customer-visible threads, the tests;
* a project member who is not our staff (the customer side: project ``owner`` / ``engineer`` / ``customer``): NO entry at
  all, not even the production's name (owner 2026-12-15: the customer sees only the timeline);
* nothing about costs, the member list, parts or factory-only threads ever leaves here.

Global engineers who are not project members see the project (``development.access``) but get no derived production
access: the entry then names the production with ``access: "none"`` and no counts.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from motor_ai_sim.development import access

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/projects/{project_id}", tags=["development-productions"])

#: readiness numbers a project member may see (procurement rows themselves stay in Production: suppliers, dates, notes)
_READINESS_KEYS = ("parts_total_count", "parts_received_count", "received_pct", "late_count", "ready_for_assembly")


def _readiness(die: str, config: str, production: dict) -> Optional[Dict[str, Any]]:
    try:
        from motor_ai_sim.production import routes as PR
        _rows, summary = PR._get_procurement_data(die, config, production)
    except Exception:                                       # noqa: BLE001 - a summary never breaks the project page
        log.debug("project productions: no readiness for %s/%s", die, config, exc_info=True)
        return None
    if not isinstance(summary, dict) or not summary.get("parts_total_count"):
        return None
    return {k: summary.get(k) for k in _READINESS_KEYS}


def _tests(die: str, config: str) -> Dict[str, Any]:
    from motor_ai_sim.motor_tests import store as MTS
    try:
        doc = MTS.load(die, config) if MTS.exists(die, config) else {}
    except ValueError:
        doc = {}
    return doc if isinstance(doc, dict) else {}


def _entry(user: dict, project: dict, link: dict) -> Optional[Dict[str, Any]]:
    from motor_ai_sim.production import access as PA
    from motor_ai_sim.production import models as PM
    from motor_ai_sim.production import project_link
    from motor_ai_sim.production import store as PS
    die, config = str(link.get("die") or ""), str(link.get("config") or "")
    try:
        production = PA.load_production(die, config) if die and config else None
    except ValueError:
        production = None
    if not isinstance(production, dict) or not production.get("die"):
        return None
    p_die, p_cfg = str(production.get("die")), str(production.get("config") or config)
    email = str(user.get("email") or "")
    admin = PA.is_admin(user)
    prod_role = PM.is_member(email, production)
    proj_role = project_link.viewer_role(email, project)
    if prod_role is None and not admin and not project_link.is_staff_account(email):
        return None                                         # the customer side: no entry, no hint (timeline only)
    from motor_ai_sim.production import scope as PSC
    if not admin and PSC.member_categories(email, production) is not None:
        return None                                         # a category-scoped supplier: his parts are in Production, no project counts
    if prod_role is not None:
        role = prod_role
    elif admin:
        role = "admin"
    elif proj_role is not None:
        role = project_link.VIEWER
    else:
        role = None
    title = production.get("title") if isinstance(production.get("title"), dict) else {}
    out: Dict[str, Any] = {
        "die": p_die, "config": p_cfg, "linked_die": die, "linked_config": config,
        "status_in_project": str(link.get("status") or "current"),
        "title": {"en": str(title.get("en") or ""), "zh": str(title.get("zh") or "")},
        "revision": str(production.get("current_revision") or ""),
        "status": str(production.get("status") or "active"),
        "access": "none" if role is None else ("project" if role == project_link.VIEWER else "member"),
        "role": role,
    }
    spec = production.get("spec_config")
    if isinstance(spec, str) and spec and spec != p_cfg:      # the configuration the specification shows ("current"); the link stays as built
        out["spec_config"] = spec
    try:
        from motor_ai_sim import motor_revisions
        info = motor_revisions.label_for(p_die, p_cfg)
        if info:
            out["product_revision"] = info
    except Exception:                                       # noqa: BLE001
        pass
    if role is None:
        return out
    docs = (PS.load_file(p_die, p_cfg, "documents.json") or {}).get("documents", [])
    sees_internal = role in ("admin", "owner", "engineer")
    out["documents"] = len([d for d in docs if isinstance(d, dict)]) if sees_internal \
        else len(project_link.visible_documents(docs))
    threads = [t for t in (PS.load_file(p_die, p_cfg, "threads.json") or {}).get("threads", []) if isinstance(t, dict)]
    if role == project_link.VIEWER:
        threads = [t for t in threads if project_link.customer_visible_thread(t)]
    elif not sees_internal:
        from motor_ai_sim.production import models as PM
        threads = [t for t in threads if not PM.is_restricted_thread(t)]   # an order / private thread is counted for our side only
    out["discussions"] = len(threads)
    tests_doc = _tests(p_die, p_cfg)
    viewer_ctx = {"project_id": str(project.get("id") or ""), "project_role": proj_role}
    if role != project_link.VIEWER or project_link.viewer_sees_tests(viewer_ctx, tests_doc):
        tests = [t for t in tests_doc.get("tests") or [] if isinstance(t, dict)]
        by_kind: Dict[str, int] = {}
        for t in tests:
            k = str(t.get("kind") or "")
            by_kind[k] = by_kind.get(k, 0) + 1
        out["tests"] = {"count": len(tests), "by_kind": by_kind}
    readiness = _readiness(p_die, p_cfg, production)
    if readiness is not None:
        out["readiness"] = readiness
    return out


@router.get("/productions")
def project_productions(project_id: str, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    user, project, _role = access.require_project(request, project_id)
    out = []
    seen = set()
    rows = [(link, "motor") for link in project.get("linked_motors") or []] + \
        [(link, "production") for link in project.get("linked_productions") or []]
    for link, via in rows:
        if not isinstance(link, dict):
            continue
        try:
            entry = _entry(user, project, link)
        except Exception:                                   # noqa: BLE001 - one broken production never hides the rest
            log.warning("project %s: production of %s/%s unreadable", project_id, link.get("die"), link.get("config"),
                        exc_info=True)
            continue
        if entry is None or (entry["die"], entry["config"]) in seen:
            continue
        seen.add((entry["die"], entry["config"]))
        entry["linked_via"] = via                # "production": linked by hand, may be unlinked here
        out.append(entry)
    return {"productions": out}


# -- linking a production that is not a catalog motor (owner 2026-12-14, the thrust stand) --------------------------------

class ProductionRef(BaseModel):
    die: str
    config: str


def _key(die: Any, config: Any) -> tuple:
    from motor_ai_sim.production import project_link
    return project_link._norm(die), project_link._norm(config)


def _may_link(user: dict, production: dict) -> bool:
    """A global admin, or the production's owner / engineer: linking shows the production to the project's members."""
    from motor_ai_sim.production import access as PA
    from motor_ai_sim.production import models as PM
    return PA.is_admin(user) or PM.is_member(str(user.get("email") or ""), production) in ("owner", "engineer")


def _linked_elsewhere(project_id: str, die: str, config: str) -> Optional[str]:
    from motor_ai_sim.development import store
    from motor_ai_sim.production import project_link
    for p in store.list_projects():
        if str(p.get("id") or "") != project_id and project_link.is_linked(p, die, config):
            return str(p.get("title") or p.get("id") or "")
    return None


def _all_productions() -> list:
    from motor_ai_sim.production.admin_routes import _production_list_admin
    return _production_list_admin()


@router.get("/productions/linkable")
def linkable_productions(project_id: str, request: Request, response: Response):
    """The productions this caller may link here: not catalog motors, not linked to any project yet."""
    response.headers["Cache-Control"] = "no-store"
    user, project, _role = access.require_project(request, project_id, edit=True)
    from motor_ai_sim.development import store
    from motor_ai_sim.production import project_link
    taken = [p for p in store.list_projects()]
    out = []
    for rec in _all_productions():
        die, cfg = str(rec.get("die") or ""), str(rec.get("config") or "")
        if (rec.get("product_type") or "motor") == "motor" or rec.get("status") == "archived" or not _may_link(user, rec):
            continue
        if any(project_link.is_linked(p, die, cfg) for p in taken):
            continue
        title = rec.get("title") if isinstance(rec.get("title"), dict) else {}
        out.append({"die": die, "config": cfg, "product_type": rec.get("product_type"),
                    "title": {"en": str(title.get("en") or ""), "zh": str(title.get("zh") or "")}})
    return {"productions": out}


@router.post("/productions/link")
def link_production(project_id: str, req: ProductionRef, request: Request):
    from fastapi import HTTPException
    from motor_ai_sim.development import store
    from motor_ai_sim.development.models import now
    from motor_ai_sim.production import access as PA
    user, project, _role = access.require_project(request, project_id, edit=True)
    die, cfg = str(req.die or "").strip(), str(req.config or "").strip()
    try:
        production = PA.load_production(die, cfg) if die and cfg else None
    except ValueError:
        production = None
    if not isinstance(production, dict) or not production.get("die"):
        raise HTTPException(status_code=404, detail="Production not found")
    if (production.get("product_type") or "motor") == "motor":
        raise HTTPException(status_code=422, detail="a motor production belongs to the project that links its motor")
    if not _may_link(user, production):
        raise HTTPException(status_code=403, detail="only an admin or the production's owner / engineer may link it")
    die, cfg = str(production["die"]), str(production.get("config") or cfg)
    other = _linked_elsewhere(project_id, die, cfg)
    if other is not None:
        raise HTTPException(status_code=409, detail=f"this production is already linked to the project '{other}'")
    actor = str(user.get("email") or "").strip().lower()
    row = {"die": die, "config": cfg, "status": "current", "linked_at": now(), "linked_by": actor}

    def add(doc):
        rows = [r for r in doc.get("linked_productions") or [] if isinstance(r, dict)]
        if not any(_key(r.get("die"), r.get("config")) == _key(die, cfg) for r in rows):
            rows.append(row)
        doc["linked_productions"] = rows
        doc["updated_at"] = now()
    store.mutate_project(project_id, add)
    store.append_audit(project_id, actor, "production.link", "production", f"{die}/{cfg}")
    return {"production": {"die": die, "config": cfg}}


@router.delete("/productions/link")
def unlink_production(project_id: str, die: str, config: str, request: Request):
    from fastapi import HTTPException
    from motor_ai_sim.development import store
    from motor_ai_sim.development.models import now
    user, project, _role = access.require_project(request, project_id, edit=True)
    from motor_ai_sim.production import access as PA
    from motor_ai_sim.production import project_link
    if not (PA.is_admin(user) or project_link.is_staff_account(str(user.get("email") or ""))):
        # the customer side never sees a production, so it cannot unlink one either (and learns nothing from the answer)
        raise HTTPException(status_code=404, detail="This production is not linked to the project")
    rows = [r for r in project.get("linked_productions") or [] if isinstance(r, dict)]
    if not any(_key(r.get("die"), r.get("config")) == _key(die, config) for r in rows):
        raise HTTPException(status_code=404, detail="This production is not linked to the project")

    def drop(doc):
        doc["linked_productions"] = [r for r in doc.get("linked_productions") or []
                                     if not (isinstance(r, dict) and _key(r.get("die"), r.get("config")) == _key(die, config))]
        doc["updated_at"] = now()
    store.mutate_project(project_id, drop)
    actor = str(user.get("email") or "").strip().lower()
    store.append_audit(project_id, actor, "production.unlink", "production", f"{die}/{config}")
    return {"ok": True}


# GET /api/projects/{id}/spec/existing-sizes: the public sizes the specification form offers (owner 2026-11-25)
from motor_ai_sim.development.spec_sizes import router as _spec_sizes_router  # noqa: E402
router.include_router(_spec_sizes_router)
