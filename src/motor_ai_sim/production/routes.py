"""Caller routes for the production module: ``/api/production/*``.

Contract: docs/PRODUCTION_MODULE_DESIGN.md section 5 and
web/src/modules/production/api.ts.
"""
from __future__ import annotations

import copy
import functools
import logging
import os
import secrets
import tempfile
import zipfile
import hashlib
import datetime
import re
import unicodedata
from typing import Any, Dict, Optional
from pathlib import Path, PurePosixPath
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response, StreamingResponse

from motor_ai_sim import auth, file_retention, json_store, model3d, users
from motor_ai_sim.production import bom_xlsx, categories, costs_write, store, models, access, unread, project_link, revision_alert, remarks, superseded_links, spec_config
from motor_ai_sim.production import scope
from motor_ai_sim.waiting import in_waiting_thread
from motor_ai_sim.production.access import (
    require_member, require_member_with_full_view,
    require_editor, require_editor_with_full_view,
    require_proposer_or_editor,
    require_procurement_editor, require_schedule_editor_or_oem,
)

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/production", tags=["production"])


#: BOM lists of one production (owner 2026-10-19): the motor BOM (default, bom.json / costs.json) and a separate TOOLING / FIXTURES order list
#: (bom_tooling.json / costs_tooling.json) with the same rows, columns, prices and statuses.  ``?list=tooling`` selects it.  The tooling list is
#: ordered as a whole: its quantities are totals (the "per motor" column is the quantity, the order quantity is 1), so no price is multiplied
#: by the number of motors.  Prices stay behind the same cost-access rule as the motor BOM.
LISTS = {"": ("bom.json", "costs.json"), "tooling": ("bom_tooling.json", "costs_tooling.json")}


def _list_name(request: Request) -> str:
    v = str(request.query_params.get("list") or "").strip().lower()
    if v in ("", "motor"):
        return ""
    if v in LISTS:
        return v
    raise HTTPException(status_code=422, detail="list must be 'motor' or 'tooling'")


def _bom_file(list_name: str) -> str:
    return LISTS[list_name][0]


def _costs_file(list_name: str) -> str:
    return LISTS[list_name][1]


def _list_order_qty(production: dict, list_name: str) -> int:
    """Quantity the per-motor numbers are multiplied by: the production's order quantity, or 1 for the tooling list."""
    return 1 if list_name else max(0, int(production.get("order_quantity") or 0))


def _price_rows(list_name: str, bom_rows: list, cost_rows: list) -> list:
    """Cost rows as the summary should add them up.  Motor list: ``unit_price`` is the cost of the line PER MOTOR (the summary multiplies by the
    order quantity).  Tooling list: ``unit_price`` is the price of ONE piece, the line costs price x quantity, and the order quantity is 1."""
    if not list_name:
        return cost_rows
    qty = {str(b.get("part_id")): (1 if models.is_per_order(b) else max(0, int(b.get("qty_per_motor") or 1))) for b in bom_rows if isinstance(b, dict)}
    out = []
    for r in cost_rows:
        r2 = dict(r) if isinstance(r, dict) else r
        if isinstance(r2, dict) and r2.get("unit_price") is not None and r2.get("part_id") in qty:
            try:
                r2["unit_price"] = float(r2["unit_price"]) * qty[r2["part_id"]]
            except (ValueError, TypeError):
                pass
        out.append(r2)
    return out


def _email(user: dict) -> str:
    return str(user.get("email") or "").strip().lower()


def _is_admin(user: dict) -> bool:
    return bool(user.get("role") == "admin")


def _now() -> str:
    return models._now()


def _production_list_for(email: str, is_admin: bool) -> list[dict]:
    root = store.production_root()
    out = []
    if not root.is_dir():
        return out
    for d in sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")):
        for c in sorted(p for p in d.iterdir() if p.is_dir() and not p.name.startswith(".")):
            p = c / "production.json"
            if not p.is_file():
                continue
            rec = store._read_json(p, default={})
            if not isinstance(rec, dict) or not rec.get("die"):
                continue
            if is_admin or models.is_member(email, rec) is not None:
                out.append(_with_product_revision(spec_config.public(rec)))
    return out


def _project_productions_for(email: str, have: set) -> list[dict]:
    """The productions of the motors linked to the projects ``email`` is a member of (``project_link``): read-only,
    marked ``access: "project"``, without the member list and the cost flag.  Our staff only: a customer-side member gets none."""
    if not project_link.is_staff_account(email):
        return []
    try:
        from motor_ai_sim.development import store as DS
        projects = DS.list_projects()
    except Exception:                                       # noqa: BLE001 - no development store
        return []
    out = []
    for project in projects:
        if project_link.viewer_role(email, project) is None:
            continue
        for link in project.get("linked_motors") or []:
            if not isinstance(link, dict):
                continue
            die, config = str(link.get("die") or ""), str(link.get("config") or "")
            if not die or not config:
                continue
            try:
                rec = access.load_production(die, config)
            except ValueError:
                continue
            if not isinstance(rec, dict) or not rec.get("die") or (rec.get("die"), rec.get("config")) in have:
                continue
            have.add((rec.get("die"), rec.get("config")))
            out.append({**_with_product_revision(project_link.viewer_header(rec)), "access": "project",
                        "project_id": str(project.get("id") or "")})
    return out


def _with_product_revision(rec: dict) -> dict:
    """The production tells which PRODUCT revision of the motor it is for ("Rev A"; ``motor_revisions``, owner 2026-10-27).  The
    key is absent for a motor with no product revision.  Not to be confused with the production's own revisions (1.4, 1.5 ...)."""
    try:
        from motor_ai_sim import motor_revisions
        info = motor_revisions.label_for(str(rec.get("die") or ""), str(rec.get("config") or ""))
    except Exception:                                       # noqa: BLE001 - a label never breaks the page
        info = None
    return {**rec, "product_revision": info} if info else rec


def _touch(die: str, config: str) -> None:
    def mut(d):
        if not isinstance(d, dict):
            d.update(models.normalize_production({}, die, config))
        d["updated_at"] = _now()
    store.mutate_file(die, config, "production.json", mut)


def _audit(who: str, die: str, config: str, action: str, entity: str, entity_id: str, snapshot: Optional[dict] = None):
    store.append_audit(die, config, models.audit_entry(who, action, entity, entity_id, snapshot))


@router.get("")
def list_productions(request: Request):
    user = auth.resolve_user(request.headers.get("authorization"))
    if user is None:
        raise HTTPException(status_code=401, detail="Sign in required.")
    email = _email(user)
    rows = _production_list_for(email, _is_admin(user))
    if not _is_admin(user):
        rows += _project_productions_for(email, {(r.get("die"), r.get("config")) for r in rows})
    started = unread.since()
    for rec in rows:
        if rec.get("access") == "project":
            rec["unread_messages"] = 0                       # a viewer's list carries no thread counts
            rec["open_remarks"] = 0
            continue
        if not _is_admin(user) and scope.member_categories(email, rec) is not None:
            # a category-scoped supplier: the production itself and his own row, counts of his parts' threads only (scope.py)
            sc = scope.for_member(rec["die"], rec["config"], email, rec)
            try:
                can_open = access.full_view_denial(request, user, rec) is None
                mine = sc.threads(unread.threads_with_unread(rec["die"], rec["config"], email)) if can_open else []
            except Exception:                               # noqa: BLE001
                mine = []
            head = scope.header(rec, email)
            rec.clear()
            rec.update(head, unread_messages=sum(int(t.get("unread") or 0) for t in mine), open_remarks=remarks.open_count(mine))
            continue
        # a badge never breaks the list; an OEM member without the NDA cannot open the threads, so sees no count either
        try:
            can_open = access.full_view_denial(request, user, rec) is None
            seen = (lambda t, _rec=rec: scope.order_thread_visible(user, _rec, t))      # another supplier's order thread is not counted
            rec["unread_messages"] = unread.production_count(rec["die"], rec["config"], email, started, seen) if can_open else 0
            rec["open_remarks"] = remarks.open_count([t for t in store.load_file(rec["die"], rec["config"], "threads.json").get("threads", [])
                                                      if isinstance(t, dict) and seen(t)]) if can_open else 0
        except Exception:                                   # noqa: BLE001
            log.warning("unread count failed for %s/%s", rec.get("die"), rec.get("config"), exc_info=True)
            rec["unread_messages"] = 0
            rec["open_remarks"] = 0
    for rec in rows:
        rec["designation"] = _list_designation(rec)
        # the confirmation counts (owner 2026-12-17: who has seen / agreed / disagreed / not answered), staff only, when switched on
        if rec.get("access") != "project" and (_is_admin(user) or access.can_edit(email, rec, False)):
            try:
                from motor_ai_sim.production import confirmations as CF
                stored = access.load_production(rec["die"], rec["config"]) or {}   # the list row is the public record: no settings in it
                badge = CF.list_badge(rec["die"], rec["config"], stored)
                if badge is not None:
                    rec["confirm"] = badge
            except Exception:                               # noqa: BLE001 - a badge never breaks the list
                log.warning("confirmation badge failed for %s/%s", rec.get("die"), rec.get("config"), exc_info=True)
    return {"productions": rows}


from motor_ai_sim.workspace import shared_first as _shared_first  # noqa: E402 - beside its only user

#: the list's designations: (die file, mtime, configuration file, mtime, revision store mtime) -> (computed at, designation).  One designation
#: costs ~0.4 s (it reads the die, the configuration and the material library), the list asks for every row on every call (coordinator
#: 2026-12-17: 4-6 s for 16 rows); an edit of either file or of the revisions changes the key, the material library is caught by the age.
_DESIGNATION_CACHE: Dict[tuple, tuple] = {}
_DESIGNATION_MAX_AGE_S = 600.0


def _mtime_ns(path) -> Optional[int]:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


@_shared_first()
def _list_designation(rec: dict) -> str:
    """The motor designation the motor page and the datasheet show (``CIANO28 80_12 60R4SY``), first in a list row (owner 2026-12-17:
    a factory user looks for the motor by that name, not by the die / configuration keys); "" for a non-motor production or when it
    cannot be computed - the keys stay beside it, a list row never breaks.  The motor is the one the production's specification shows
    (``spec_config.spec_motor``, as the motor sheet), read through the catalog layers like every catalog read."""
    if (rec.get("product_type") or "motor") != "motor":
        return ""
    try:
        import time
        from motor_ai_sim import motor_designation, motor_revisions
        from motor_ai_sim.routes import family
        die, config = spec_config.spec_motor(rec, str(rec["die"]), str(rec["config"]))
        die_file, cfg_file = family._die_file(die), family._cfg_file(die, config)
        key = (str(die_file), _mtime_ns(die_file), str(cfg_file), _mtime_ns(cfg_file), _mtime_ns(motor_revisions._file()))
        if key[1] is None or key[3] is None:
            return ""                                       # not in the catalog under this name: nothing to compute
        now = time.monotonic()
        hit = _DESIGNATION_CACHE.get(key)
        if hit is not None and now - hit[0] < _DESIGNATION_MAX_AGE_S:
            return hit[1]
        value = motor_designation.display_designation(motor_designation.for_motor(die, config))
        if len(_DESIGNATION_CACHE) > 4096:
            _DESIGNATION_CACHE.clear()
        _DESIGNATION_CACHE[key] = (now, value)
        return value
    except Exception:                                       # noqa: BLE001
        return ""


# ── procurement & project schedule helpers ───────────────────────────────────

def _placed_quantities(die: str, config: str, list_name: str) -> Dict[str, int]:
    """``{part_id: pieces}`` in the placed orders (ordered / paid) of one list."""
    from motor_ai_sim.production import order, order_bom
    out: Dict[str, int] = {}
    for o in order.list_orders(die, config):
        if o.get("status") in order_bom.PLACED and (o.get("list") or "") == (list_name or ""):
            for ln in o.get("lines") or []:
                out[str(ln.get("part_id"))] = out.get(str(ln.get("part_id")), 0) + int(ln.get("qty") or 0)
    return out


def _get_procurement_data(die: str, config: str, production: dict, today: Optional[str] = None,
                          list_name: str = "", orders_readable: bool = False) -> tuple[list[dict], dict]:
    """The procurement rows of a list and their summary.  Shop orders are joined for reading only, never stored in ``procurement.json``;
    ``orders_readable``: the caller reads the orders, so the rows carry the shop orders' numbers and shops."""
    bom = store.load_file(die, config, _bom_file(list_name))
    bom_rows = bom.get("rows", [])
    parts_data = store.load_file(die, config, "parts.json")
    parts = parts_data.get("parts", [])
    parts_map = {p["id"]: p for p in parts if isinstance(p, dict) and p.get("id")}

    proc_data = store.load_file(die, config, "procurement.json")
    proc_rows = proc_data.get("rows", [])
    proc_map = {r["part_id"]: r for r in proc_rows if isinstance(r, dict) and r.get("part_id")}

    sched_data = store.load_file(die, config, "schedule.json")
    phases = sched_data.get("phases", [])
    assembly_phase = next((p for p in phases if p.get("key") == "assembly" or p.get("id") == "assembly"), None)
    assembly_planned_start = assembly_phase.get("planned_start") if assembly_phase else None

    order_qty = _list_order_qty(production, list_name)

    # We want a row for every part in BOM (or parts list if BOM is empty; never for the tooling list: it names its parts)
    target_part_ids = []
    if bom_rows or list_name:
        for br in bom_rows:
            pid = str(br.get("part_id") or "")
            if pid and pid not in target_part_ids:
                target_part_ids.append(pid)
    else:
        for p in parts:
            pid = str(p.get("id") or "")
            if pid and pid not in target_part_ids:
                target_part_ids.append(pid)

    from motor_ai_sim.production import shop_orders
    bought = shop_orders.covering(die, config)
    placed = _placed_quantities(die, config, list_name) if bought else {}

    enriched_rows = []
    for pid in target_part_ids:
        bom_row = next((br for br in bom_rows if br.get("part_id") == pid), None)
        part = parts_map.get(pid)
        raw_row = proc_map.get(pid, {"part_id": pid})
        enriched = models.enrich_procurement_row(
            raw_row,
            bom_row=bom_row,
            part=part,
            order_quantity=order_qty,
            default_need_by=assembly_planned_start,
            today=today,
        )
        if pid in bought:
            bom_need = models.enrich_procurement_row({"part_id": pid}, bom_row=bom_row, part=part, order_quantity=order_qty)["qty_needed"]
            enriched = models.join_shop_orders(enriched, bought[pid], placed.get(pid, 0), bom_need, readable=orders_readable)
        enriched_rows.append(enriched)

    # tooling and set-up are lines of the order, not parts the assembly waits for: they stay in the rows, not in the counts
    service = _service_ids(die, config, list_name)
    summary = models.compute_readiness_summary([r for r in enriched_rows if str(r.get("part_id")) not in service], assembly_planned_start=assembly_planned_start)
    return enriched_rows, summary


def _get_schedule_data(die: str, config: str, production: dict, today: Optional[str] = None) -> dict:
    sched_data = store.load_file(die, config, "schedule.json")
    phases = list(sched_data.get("phases") or [])
    if not phases:
        phases = [dict(p) for p in models.DEFAULT_SCHEDULE_PHASES]
    else:
        phases = [models.normalize_schedule_phase(p) for p in phases]

    milestones = list(sched_data.get("milestones") or [])
    if not milestones:
        milestones = [dict(m) for m in models.DEFAULT_MILESTONES]
    else:
        milestones = [models.normalize_milestone(m) for m in milestones]

    baseline = sched_data.get("baseline") or {}

    proc_rows, proc_summary = _get_procurement_data(die, config, production, today=today)
    ready_for_assembly = proc_summary.get("ready_for_assembly", False)

    # Ordering phase actual dates derived when not set
    phases = models.derive_ordering_phase(phases, proc_rows, ready_for_assembly)
    milestones = models.update_auto_milestones(milestones, phases, proc_rows, ready_for_assembly)

    enriched_phases = models.compute_critical_path_and_slack(phases)
    return {
        "phases": enriched_phases,
        "tasks": enriched_phases,
        "milestones": milestones,
        "baseline": baseline,
        "procurement_summary": proc_summary,
    }


@router.get("/{die}/timeline")
def get_die_timeline(request: Request, die: str, today: Optional[str] = None):
    user = auth.resolve_user(request.headers.get("authorization"))
    if user is None:
        raise HTTPException(status_code=401, detail="Sign in required.")
    caller_email = _email(user)
    is_admin = _is_admin(user)

    root = store.production_root()
    die_dir = root / store._safe_slug(die)
    if not die_dir.is_dir():
        return {"die": die, "productions": []}

    productions_out = []
    for c in sorted(p for p in die_dir.iterdir() if p.is_dir() and not p.name.startswith(".")):
        prod_file = c / "production.json"
        if not prod_file.is_file():
            continue
        prod = store._read_json(prod_file, default={})
        if not isinstance(prod, dict) or not prod.get("die"):
            continue

        role = models.is_member(caller_email, prod)
        if not is_admin and role is None:
            continue
        if not is_admin and scope.member_categories(caller_email, prod) is not None:
            continue                                        # a category-scoped supplier gets no die timeline (every part, every row)
        if role == "oem" and not is_admin:
            identity = auth.caller_identity(request.headers.get("authorization"))
            rec = access._user_rec(identity.get("id") or "")
            if not model3d.can_download(identity, rec):
                continue

        config_name = str(prod.get("config") or c.name)
        rows, summary = _get_procurement_data(die, config_name, prod, today=today)
        sched = _get_schedule_data(die, config_name, prod, today=today)
        productions_out.append({
            "config": config_name,
            "title": prod.get("title"),
            "order_quantity": prod.get("order_quantity", 0),
            "status": prod.get("status", "active"),
            "procurement": {
                "rows": rows,
                "summary": summary,
            },
            "schedule": sched,
        })

    return {"die": die, "productions": productions_out}


@router.get("/{die}/{config}")
def get_production(request: Request, die: str, config: str):
    user, production, role, viewer = access.require_reader(request, die, config)
    if viewer is not None:
        # a member of the project that links this motor: the header only, read-only (project_link)
        return {**_with_product_revision(project_link.viewer_header(production)), "access": "project",
                "project_id": viewer["project_id"]}
    if scope.is_scoped(user, production):
        return scope.header(_with_product_revision(spec_config.public(production)), _email(user))
    return {**_with_product_revision(spec_config.public(production)), "can_order_and_price": access.can_order_and_price(user, production), "cost_view": access.cost_view(user, production)}


# ── shared links: who may open a production's page, and how a stranger asks ─────

def _access_request_title(die: str, config: str) -> str:
    import re
    clean = lambda v: re.sub(r"[^\w .\-]", "_", str(v))[:48]                    # noqa: E731 - names come from the URL
    return "Production access: %s / %s" % (clean(die), clean(config))


def _has_open_access_request(email: str, title: str) -> bool:
    from motor_ai_sim import ticket_store as T
    return any(r.get("title") == title and (r.get("status") or "open") in ("open", "in_progress")
               for r in T.list_for(email))


@router.get("/{die}/{config}/access")
def my_access(request: Request, die: str, config: str):
    """What the caller may do with a shared link to this production - and NOTHING else about it.

    The answer for a stranger is the same whether the production exists or not and carries no name, title or count
    (the page behind the link must not confirm what is there).  Opening a link grants nothing: ``member`` only when the
    account is on the production's member list (or an admin), exactly the rule every other route applies."""
    user = access.require_signed_in(request)
    production = access.load_production(die, config)
    admin = access.is_admin(user)
    role = models.is_member(_email(user), production) if production else None
    if production is not None and (admin or role is not None):
        out = {"access": "member", "role": role or "admin",
               "can_share": bool(admin or role == "owner"), "factory": role == "oem" and not admin}
        if not admin and scope.member_categories(_email(user), production) is not None:
            out["scope"] = {"categories": sorted(scope.member_categories(_email(user), production))}
        return out
    if production is not None and project_link.viewer_context(_email(user), die, config) is not None:
        # a member of the project that links this motor reads the production (no share, no factory view)
        return {"access": "member", "role": project_link.VIEWER, "can_share": False, "factory": False}
    title = _access_request_title(die, config)
    return {"access": "none", "requested": _has_open_access_request(_email(user), title)}


@router.post("/{die}/{config}/request_access")
def request_access(request: Request, die: str, config: str):
    """A signed-in stranger asks the team for access: one 'account' ticket in the admin inbox (the existing support path).
    Nothing is granted and nothing is sent; asking twice files one ticket; the answer never says whether the production
    exists."""
    from motor_ai_sim import ticket_store as T
    user = access.require_signed_in(request)
    email = _email(user)
    production = access.load_production(die, config)
    if production is not None and (access.is_admin(user) or models.is_member(email, production) is not None):
        return {"ok": True, "already_member": True}
    title = _access_request_title(die, config)
    if not _has_open_access_request(email, title):
        try:
            T.create(email, "account", title,
                     "Asked for access through a shared link to the documents of this production. "
                     "Grant a role under Admin > Production access, or decline.",
                     context={"source": "production_share_link"})
        except T.TicketError as e:
            raise HTTPException(status_code=e.status, detail=str(e))
    return {"ok": True, "already_member": False}


# ── parts ────────────────────────────────────────────────────────────────────

def _with_line_quantity(die: str, config: str, parts: list) -> list:
    """The parts with the quantity of their LINE in the list (motor list first, then tooling): the number that is ordered, priced and printed.
    The part record holds one of its own from the day it was made, and an edit of the list never reached it.  A per-order line says so
    (``per_order`` + ``fixed_qty``, 0 per motor); a part in no list (an assembly) keeps its own number."""
    from motor_ai_sim.production import order_bom
    lines = order_bom.part_lines(die, config)

    def one(p: Any) -> Any:
        row = (lines.get(str(p.get("id"))) or (False, None))[1] if isinstance(p, dict) else None
        if row is None:
            return p
        if models.is_per_order(row):
            return {**p, "qty_per_motor": 0, "per_order": True, "fixed_qty": models.fixed_qty(row)}
        return {**p, "qty_per_motor": max(0, int(row.get("qty_per_motor") or 1))}
    return [one(p) for p in parts]


def _whole_quantity(value: Any) -> int:
    """A quantity as it was typed on the part: a whole number from 0.  Anything else is refused, never stored."""
    try:
        number = float("nan") if isinstance(value, bool) else float(str(value).strip())
    except (TypeError, ValueError):
        number = float("nan")
    if not 0 <= number <= 1_000_000 or number != int(number):
        raise HTTPException(status_code=422, detail="qty_per_motor: a whole number from 0")
    return int(number)


def _quantity_sent(die: str, config: str, part_id: str, value: Any) -> tuple:
    """What a quantity sent with a part means: ``(the number for the part's record or None, (tooling list?, new quantity of its line) or None)``.
    Refused: a line that has one quantity for the whole order (it belongs to the list), no quantity at all, and the number of an old part record
    that no longer agrees with the list (a page opened before the list was changed would take the list back without anybody seeing it)."""
    from motor_ai_sim.production import order_bom
    qty = _whole_quantity(value)
    tooling, row = order_bom.part_lines(die, config).get(part_id) or (False, None)
    if row is None:
        return qty, None
    record = next((p for p in store.load_file(die, config, "parts.json").get("parts", []) or [] if isinstance(p, dict) and p.get("id") == part_id), {})
    try:
        old: Optional[int] = int(float(record.get("qty_per_motor")))
    except (TypeError, ValueError):
        old = None
    if models.is_per_order(row):
        if qty not in (0, old):
            raise HTTPException(status_code=422, detail="qty_per_motor: this line has one quantity for the whole order; change it in the parts list")
        return None, None
    now = max(0, int(row.get("qty_per_motor") or 1))
    if qty == now:
        return qty, None
    if qty < 1:
        raise HTTPException(status_code=422, detail="qty_per_motor: a whole number from 1; a part that is not needed is taken off the list")
    if qty == old:
        raise HTTPException(status_code=409, detail="The parts list says %d per motor for this part, its old record %d. Reload the page and "
                                                    "change the quantity in the parts list." % (now, old))
    return qty, (tooling, qty)


@router.get("/{die}/{config}/parts")
def list_parts(request: Request, die: str, config: str):
    user, production = require_member_with_full_view(request, die, config)
    data = store.load_file(die, config, "parts.json")
    docs = (store.load_file(die, config, "documents.json") or {}).get("documents", [])
    stale, internal_ok = models.stale_file_ids(docs), _sees_internal(user, production)
    sc = scope.for_request(user, production, die, config)
    parts = data.get("parts", []) if sc is None else sc.rows(data.get("parts", []), "id")
    if sc is not None:
        docs = [d for d in docs if isinstance(d, dict) and sc.doc_visible(d)]
    out = [models.resolve_part_files(p, docs, stale, internal_ok) if isinstance(p, dict) else p for p in parts]
    out = [{**p, "kind": models.part_kind(p["kind"]) or p["kind"]} if isinstance(p, dict) and p.get("kind") else p for p in out]
    out = _with_line_quantity(die, config, out)
    return dict(data, parts=out if sc is None else [sc.part_view(p) for p in out if isinstance(p, dict)])


@router.post("/{die}/{config}/parts")
async def create_part(request: Request, die: str, config: str):
    user, _production = require_editor_with_full_view(request, die, config)
    return await in_waiting_thread(add_part, user, _production, die, config, _list_name(request), await _json_or_form(request))


def add_part(user: dict, _production: dict, die: str, config: str, list_name: str, body: dict, via: str = "") -> dict:
    """The save of ``create_part``.  ``via``: who wrote it for the person (the assistant), for the audit."""
    part = models.normalize_part(body)
    # Do not machine-translate part names: canonical English is kept or pending
    part["description"] = models.ensure_translated(part["description"])
    part["material_i18n"] = models.ensure_i18n_translated(part["material_i18n"])
    part["spec_i18n"] = models.ensure_i18n_translated(part["spec_i18n"])
    part["material"] = part["material_i18n"]["zh"]
    part["spec"] = part["spec_i18n"]["zh"]
    store.mutate_file(die, config, "parts.json", lambda d: d.setdefault("parts", []).append(part))
    if part.get("kind") != "assembly":
        # a new part is a BOM line at once (owner 2026-10-18: "Add part" created a part the BOM table never showed)
        oq = _list_order_qty(_production or {}, list_name)
        qty = float(part.get("qty_per_motor") or 1)
        row = {"part_id": part["id"], "qty_per_motor": qty, "order_total": qty * oq}
        if not list_name and categories.is_service_part(part):           # tooling and set-up are paid once per order
            row = {"part_id": part["id"], "qty_per_motor": 0, "order_total": 1, "per_order": True, "fixed_qty": 1}

        def _add_row(d):
            rows = d.setdefault("rows", [])
            if not any(r.get("part_id") == part["id"] for r in rows):
                rows.append(row)
        store.mutate_file(die, config, _bom_file(list_name), _add_row)
    _touch(die, config)
    _audit(_email(user), die, config, "create", "part", part["id"], {"part": part, **({"via": via} if via else {})})
    return part


@router.patch("/{die}/{config}/parts/{part_id}")
async def update_part(request: Request, die: str, config: str, part_id: str):
    """The fields of a part.  Its quantity per motor is the one of its line in the list: a change here changes the line, with its order total
    and the piece price kept, exactly like the same change in the table (``save_bom``)."""
    user, production = require_editor_with_full_view(request, die, config)
    return await in_waiting_thread(write_part, user, production, die, config, part_id, await _json_or_form(request))


def write_part(user: dict, _production: dict, die: str, config: str, part_id: str, body: dict, via: str = "") -> dict:
    """The save of ``update_part``.  ``via``: who wrote it for the person (the assistant), for the audit."""
    record_qty, line_change = _quantity_sent(die, config, part_id, body["qty_per_motor"]) if "qty_per_motor" in body else (None, None)
    in_both = {}                                                 # the translator answers in seconds: it is asked before the file is locked
    for k in ("material", "spec"):
        if k in body or k + "_i18n" in body:
            in_both[k] = models.ensure_i18n_translated(models.normalize_i18n_dict(body.get(k + "_i18n", body.get(k)), default_zh=str(body.get(k) or "")))
    if "description" in body:
        in_both["description"] = models.ensure_translated(models.normalize_bilingual(body["description"]))

    def mut(d):
        parts = d.setdefault("parts", [])
        for i, p in enumerate(parts):
            if isinstance(p, dict) and p.get("id") == part_id:
                # merge allowed scalar fields, replace bilingual objects
                updated = dict(p)
                for k in ("kind", "qty_per_motor", "optional_step", "revision", "parent_id"):
                    if k in body:
                        if k == "parent_id":
                            val = str(body[k]).strip() if body[k] is not None and str(body[k]).strip() else None
                            if val != part_id:
                                updated["parent_id"] = val
                        elif k == "kind":
                            updated[k] = models.part_kind(body[k])
                            if updated[k] is None:
                                raise HTTPException(status_code=422, detail="kind: one of %s" % ", ".join(models.PART_KINDS))
                        elif k == "qty_per_motor":
                            if record_qty is not None:
                                updated[k] = record_qty
                        elif k == "optional_step":
                            updated[k] = models.normalize_part({"optional_step": body[k]}).get("optional_step")      # {file_id, name?} only
                        else:
                            updated[k] = body[k]
                if "category" in body:                           # a chosen category; null takes it off (the proposal shows again)
                    if body["category"] is None:
                        updated.pop("category", None)
                    elif categories.normalize(body["category"]):
                        updated["category"] = categories.normalize(body["category"])
                    else:
                        raise HTTPException(status_code=422, detail="category: one of %s or null" % ", ".join(categories.known_ids()))
                if "coating" in body:                            # free text, English and Chinese; empty takes it off
                    pair = models._text_pair(body["coating"])
                    if pair:
                        updated["coating"] = pair
                    else:
                        updated.pop("coating", None)
                if "thickness_mm" in body:
                    try:
                        thickness = float(body["thickness_mm"]) if body["thickness_mm"] not in (None, "") else None
                    except (TypeError, ValueError):
                        raise HTTPException(status_code=422, detail="thickness_mm: a number above 0 (mm) or empty")
                    if thickness is None:
                        updated.pop("thickness_mm", None)
                    elif 0 < thickness <= 100:
                        updated["thickness_mm"] = round(thickness, 4)
                    else:
                        raise HTTPException(status_code=422, detail="thickness_mm: a number above 0 and up to 100 (mm)")
                if "magnetisation" in body:
                    text = str(body["magnetisation"] or "").strip()[:200]
                    if text:
                        updated["magnetisation"] = text
                    else:
                        updated.pop("magnetisation", None)
                for k in ("material", "spec"):
                    if k in in_both:
                        updated[k + "_i18n"], updated[k] = in_both[k], in_both[k]["zh"]
                if "name" in body:
                    updated["name"] = models.normalize_bilingual(body["name"])
                if "description" in in_both:
                    updated["description"] = in_both["description"]
                if "drawing_files" in body:
                    links = models.normalize_part({"drawing_files": body["drawing_files"]}).get("drawing_files", [])
                    # ONE current file per slot (owner 2026-12-04): the newest link of a kind replaces the earlier one
                    updated["drawing_files"], replaced = models.one_per_slot(links)
                    replaced_links[:] = [(r, next(k for k in updated["drawing_files"] if models.file_slot(k.get("name")) == models.file_slot(r.get("name")))) for r in replaced]
                parts[i] = updated
                return
        raise HTTPException(status_code=404, detail="Part not found")

    replaced_links: list = []
    store.mutate_file(die, config, "parts.json", mut)
    if replaced_links:
        superseded_links.archive_replaced(die, config, replaced_links)
    if line_change is not None:
        list_name = "tooling" if line_change[0] else ""
        order_qty, before, after = _list_order_qty(_production or {}, list_name), [], []

        def set_line(d):
            rows = [r for r in d.get("rows", []) or [] if isinstance(r, dict)]
            before[:] = [dict(r) for r in rows]
            for r in rows:
                if str(r.get("part_id")) == part_id and not models.is_per_order(r):
                    r.update(qty_per_motor=line_change[1], order_total=line_change[1] * order_qty)
            after[:] = [dict(r) for r in rows]
        store.mutate_file(die, config, _bom_file(list_name), set_line)
        _quantities_changed(die, config, list_name, before, after, _email(user))
    if categories.is_service(categories.normalize(body.get("category"))):
        # now a service of the order: its BOM line is per order, its price the order's total (the cost of the order does not change)
        turned = costs_write.to_per_order(die, config, part_id, _list_order_qty(_production or {}, ""))
        if turned:
            from motor_ai_sim.production import order_bom
            order_bom.link(die, config, False, [part_id], _email(user), "line_per_order")      # a placed order's price: now the order's line total
            _audit(_email(user), die, config, "update", "bom_line_per_order", part_id, turned)
    _touch(die, config)
    _audit(_email(user), die, config, "update", "part", part_id, {"patch": body, **({"via": via} if via else {})})
    parts = _with_line_quantity(die, config, store.load_file(die, config, "parts.json").get("parts", []))
    for p in parts:
        if p.get("id") == part_id:
            return p
    raise HTTPException(status_code=404, detail="Part not found")


def _part_references(die: str, config: str, part_id: str, parts: list) -> Dict[str, list]:
    """Where a part is still used: its BOM lines (motor and tooling lists, with their position), the orders that hold it (any not cancelled),
    and its child parts.  Deleting a part must never leave any of these pointing at nothing (owner 2026-12-17: 14 "Unknown part" BOM lines
    and raw ids in Make order after parts were deleted)."""
    from motor_ai_sim.production import order as _O
    bom = []
    for list_name, (bom_file, _costs) in LISTS.items():
        for i, r in enumerate(store.load_file(die, config, bom_file).get("rows", []) or []):
            if isinstance(r, dict) and str(r.get("part_id")) == part_id:
                bom.append({"list": list_name or "motor", "position": i + 1})
    orders = [{"number": o.get("number") or o.get("id"), "status": o.get("status")} for o in _O.list_orders(die, config)
              if o.get("status") != "cancelled" and any(str(ln.get("part_id")) == part_id for ln in o.get("lines") or [] if isinstance(ln, dict))]
    children = [str(p.get("id")) for p in parts if isinstance(p, dict) and str(p.get("parent_id") or "") == part_id]
    return {"bom": bom, "orders": orders, "children": children}


@router.delete("/{die}/{config}/parts/{part_id}")
def delete_part(request: Request, die: str, config: str, part_id: str, with_bom: bool = False):
    """Delete a part, never leaving a reference to it behind.  Refused (409, with the list) while an order that is not cancelled holds it or
    a part sits under it.  Its BOM lines (and their cost rows) go WITH it only when asked (``?with_bom=1``); otherwise they are listed and the
    delete is refused, so nothing is removed from a BOM without the editor saying so."""
    user, _production = require_editor_with_full_view(request, die, config)
    parts = store.load_file(die, config, "parts.json").get("parts", []) or []
    if not any(isinstance(p, dict) and p.get("id") == part_id for p in parts):
        raise HTTPException(status_code=404, detail="Part not found")
    refs = _part_references(die, config, part_id, parts)
    if refs["orders"] or refs["children"]:
        raise HTTPException(status_code=409, detail={
            "code": "part_in_use", "orders": refs["orders"], "children": refs["children"], "bom": refs["bom"],
            "message": "This part is in an order or has parts under it; cancel the order or move its parts first."})
    if refs["bom"] and not with_bom:
        raise HTTPException(status_code=409, detail={
            "code": "part_in_bom", "bom": refs["bom"],
            "message": "This part has BOM lines; delete it together with its BOM lines, or remove them first."})

    def mut(d):
        before = list(d.get("parts", []))
        d["parts"] = [p for p in before if not (isinstance(p, dict) and p.get("id") == part_id)]
        if len(d["parts"]) == len(before):
            raise HTTPException(status_code=404, detail="Part not found")

    store.mutate_file(die, config, "parts.json", mut)
    removed = _drop_bom_lines(die, config, {part_id}) if refs["bom"] else []
    _touch(die, config)
    _audit(_email(user), die, config, "delete", "part", part_id, {"bom_lines_removed": removed})
    return {"bom_lines_removed": removed}


def _drop_bom_lines(die: str, config: str, part_ids: set) -> list:
    """Remove the BOM lines (both lists) and their cost rows of ``part_ids``; returns ``[{list, part_id}]``."""
    removed: list = []
    for list_name, (bom_file, costs_file) in LISTS.items():
        def mut_bom(d, _ln=list_name):
            rows = d.get("rows", []) or []
            keep = [r for r in rows if not (isinstance(r, dict) and str(r.get("part_id")) in part_ids)]
            removed.extend({"list": _ln or "motor", "part_id": str(r.get("part_id"))} for r in rows
                           if isinstance(r, dict) and str(r.get("part_id")) in part_ids)
            d["rows"] = keep

        def mut_costs(d):
            d["rows"] = [r for r in (d.get("rows", []) or []) if not (isinstance(r, dict) and str(r.get("part_id")) in part_ids)]
        if any(isinstance(r, dict) and str(r.get("part_id")) in part_ids for r in store.load_file(die, config, bom_file).get("rows", []) or []):
            store.mutate_file(die, config, bom_file, mut_bom)
            store.mutate_file(die, config, costs_file, mut_costs)
    return removed


@router.post("/{die}/{config}/bom/remove-missing")
def remove_missing_bom_lines(request: Request, die: str, config: str):
    """Repair: lines left behind by deletes made before the part delete refused them.  Removed: the BOM lines (motor and tooling lists) and
    the cost rows (both cost files, independently of the BOM - where the BOM was already cleaned by hand the cost rows were still there)
    whose ``part_id`` is NON-EMPTY and names no existing part.  A row without a ``part_id`` is left alone (no current writer makes one:
    ``models.normalize_bom_rows`` drops it on every BOM save, the Excel and package imports always set it; an older row is not guessed at).
    Lines of existing parts are untouched.  Answers ``{removed, bom_lines_removed, cost_rows_removed}``."""
    user, _production = require_editor_with_full_view(request, die, config)
    known = {str(p.get("id")) for p in store.load_file(die, config, "parts.json").get("parts", []) or [] if isinstance(p, dict)}

    def _gone(r) -> bool:
        pid = r.get("part_id") if isinstance(r, dict) else None
        return isinstance(pid, (str, int)) and str(pid).strip() != "" and str(pid) not in known

    removed: list = []
    cost_rows = 0
    for list_name, (bom_file, costs_file) in LISTS.items():
        if any(_gone(r) for r in store.load_file(die, config, bom_file).get("rows", []) or []):
            def mut_bom(d, _ln=list_name):
                rows = d.get("rows", []) or []
                removed.extend({"list": _ln or "motor", "part_id": str(r.get("part_id"))} for r in rows if _gone(r))
                d["rows"] = [r for r in rows if not _gone(r)]
            store.mutate_file(die, config, bom_file, mut_bom)
        n = sum(1 for r in store.load_file(die, config, costs_file).get("rows", []) or [] if _gone(r))
        if n:
            def mut_costs(d):
                d["rows"] = [r for r in (d.get("rows", []) or []) if not _gone(r)]
            store.mutate_file(die, config, costs_file, mut_costs)
            cost_rows += n
    if removed or cost_rows:
        _touch(die, config)
        _audit(_email(user), die, config, "delete", "bom_lines_of_missing_parts", "bom",
               {"removed": removed, "cost_rows_removed": cost_rows})
    return {"removed": removed, "bom_lines_removed": len(removed), "cost_rows_removed": cost_rows}


@router.get("/{die}/{config}/assembly")
def get_assembly(request: Request, die: str, config: str):
    user, production = require_member_with_full_view(request, die, config)
    parts_data = store.load_file(die, config, "parts.json")
    parts = parts_data.get("parts", [])
    ptype = models.product_type_of(production)
    tree = models.build_assembly_tree(parts, ptype)
    from motor_ai_sim.production import access
    costs = store.load_file(die, config, "costs.json") if access.can_view_costs(user, production) else {}
    cost_rollup = models.compute_assembly_costs(parts, costs, store.load_file(die, config, _bom_file("")).get("rows", []), _list_order_qty(production, "")) if costs else {}
    return {
        "tree": tree,
        "parts": models.ensure_default_assembly(parts, die, config) if ptype == "motor" else parts,
        "costs": cost_rollup,
    }


@router.post("/{die}/{config}/assembly/default")
def apply_default_assembly(request: Request, die: str, config: str):
    user, _production = require_editor_with_full_view(request, die, config)
    if models.product_type_of(_production) != "motor":
        raise HTTPException(status_code=422, detail="the default motor sub-assemblies apply to a motor production only")
    def mut(d):
        parts = d.get("parts", [])
        d["parts"] = models.ensure_default_assembly(parts, die, config)
    store.mutate_file(die, config, "parts.json", mut)
    _touch(die, config)
    _audit(_email(user), die, config, "update", "assembly", "default_tree", {})
    parts = store.load_file(die, config, "parts.json").get("parts", [])
    return {"parts": parts, "tree": models.build_assembly_tree(parts)}


# ── BOM ──────────────────────────────────────────────────────────────────────

def _service_ids(die: str, config: str, list_name: str) -> set:
    """The lines of the motor list that are no components (tooling, set-up).  The tooling list is one flat order list: nothing is split there."""
    return set() if list_name else categories.service_part_ids(store.load_file(die, config, "parts.json").get("parts"))


@router.get("/{die}/{config}/bom")
def get_bom(request: Request, die: str, config: str):
    user, production = require_member_with_full_view(request, die, config)
    list_name = _list_name(request)
    bom_data = store.load_file(die, config, _bom_file(list_name))
    rows = list(bom_data.get("rows", []))
    from motor_ai_sim.production import access
    sc = scope.for_request(user, production, die, config)
    if sc is not None:
        rows = sc.rows(rows)                                # a category-scoped supplier: the lines of his parts only, never a cost
    if not access.can_view_costs(user, production):
        # OEM members do not receive cost fields at all (strip them server-side)
        cleaned = [
            {
                "part_id": str(r.get("part_id") or ""),
                "qty_per_motor": max(0, int(r.get("qty_per_motor") or 1)) if not models.is_per_order(r) else 0,
                "order_total": max(0, int(r.get("order_total") or 0)),
                **({"per_order": True, "fixed_qty": models.fixed_qty(r)} if models.is_per_order(r) else {}),
            }
            for r in rows if isinstance(r, dict)
        ]
        return {"rows": cleaned} if sc is not None else _with_spec({"rows": cleaned}, production, die, config)

    costs = store.load_file(die, config, _costs_file(list_name))
    cost_map = {r["part_id"]: r for r in costs.get("rows", []) if isinstance(r, dict) and r.get("part_id")}
    order_qty = _list_order_qty(production, list_name)

    enriched_rows = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        pid = str(r.get("part_id") or "")
        per_order = models.is_per_order(r)
        row_dict = {
            "part_id": pid,
            "qty_per_motor": max(0, int(r.get("qty_per_motor") or 1)) if not per_order else 0,
            "order_total": max(0, int(r.get("order_total") or 0)),
            **({"per_order": True, "fixed_qty": models.fixed_qty(r)} if per_order else {}),
        }
        crow = cost_map.get(pid)
        if crow and crow.get("unit_price") is not None:
            try:
                up = float(crow["unit_price"])
                row_dict["unit_price"] = up
                row_dict["line_total"] = round(up if per_order else up * (row_dict["qty_per_motor"] if list_name else order_qty), 2)    # a per-order price is the whole line
            except (ValueError, TypeError):
                row_dict["unit_price"] = None
                row_dict["line_total"] = None
        else:
            row_dict["unit_price"] = None
            row_dict["line_total"] = None
        row_dict["currency"] = str(crow.get("currency") or "CNY") if crow else "CNY"
        row_dict["note"] = crow.get("note") if crow else None
        enriched_rows.append(row_dict)

    summary = models.compute_cost_summary(
        enriched_rows,
        _price_rows(list_name, rows, costs.get("rows", [])),
        costs.get("extras", []),
        costs.get("margin_pct", 0.0),
        order_qty,
        assembly=None if list_name else costs.get("assembly_cost"),
        service_ids=_service_ids(die, config, list_name),
    )
    return _with_spec(access.costs_for_caller(user, production, {
        "rows": enriched_rows,
        "costs": costs,
        "summary": summary,
    }), production, die, config)


def _quantities_changed(die: str, config: str, list_name: str, before: list, after: list, who: str) -> tuple:
    """What follows a change of the list's quantities, wherever it was made (the table, a part's card): the piece price of a priced line is kept,
    a line whose price comes from a placed order is brought in line with the order, and both are recorded.  Returns ``(rescaled, linked)``."""
    from motor_ai_sim.production import order_bom
    rescaled = [] if list_name else costs_write.rescale_for_qty(die, config, before, after)
    linked = order_bom.link(die, config, bool(list_name), order_bom.lines_changed(before, after), who, "bom_quantity")
    for ch in linked:
        known = next((r for r in rescaled if r["part_id"] == ch["part_id"]), None)
        if known:
            known.update(new={"unit_price": ch["new"]["unit_price"]}, currency=ch["new"]["currency"], piece_price=ch["new"]["piece_price"])
    _audit(who, die, config, "update", "bom", "bom" + (":" + list_name if list_name else ""), {"rows": after})
    if rescaled:
        _audit(who, die, config, "update", "costs_rescale", "costs", {"why": "quantity per motor changed; the piece price is kept",
                                                                      "changes": rescaled})
    return rescaled, linked


def _with_spec(out: dict, production: dict, die: str, config: str) -> dict:
    """The BOM names the specification configuration when it is not the as-built one (``spec_config``); no key otherwise."""
    spec = spec_config.block_for(production, die, config)
    if spec is not None and isinstance(out, dict):
        out["spec"] = spec
    return out


@router.put("/{die}/{config}/bom")
async def save_bom(request: Request, die: str, config: str):
    """The list's rows.  Motor list: a priced part whose quantity per motor changes keeps its PIECE price and its stored per-motor price follows
    (``costs_write.rescale_for_qty``, owner 2026-12-16); the answer's ``rescaled`` lists those lines so the page can say the line price changed.  A changed
    or added line whose price comes from a placed order is brought in line with the order (``order_bom``)."""
    user, _production = require_editor_with_full_view(request, die, config)
    list_name = _list_name(request)
    body = await _json_or_form(request)
    rows = body.get("rows") if isinstance(body, dict) else []
    parts = store.load_file(die, config, "parts.json").get("parts", [])
    part_ids = {p.get("id") for p in parts if isinstance(p, dict)}
    before = (store.load_file(die, config, _bom_file(list_name)) or {}).get("rows", [])
    if not list_name and isinstance(rows, list):              # a tooling / set-up line is always per order on the motor list
        service = categories.service_part_ids(parts)
        rows = [{**{k: v for k, v in r.items() if k != "order_total"}, "per_order": True} if isinstance(r, dict) and str(r.get("part_id")) in service
                and r.get("per_order") is not True else r for r in rows]
    rows, ignored = _complete_bom_rows(rows, before, _list_order_qty(_production, list_name))
    cleaned = models.normalize_bom_rows(rows, part_ids)
    store.save_file(die, config, _bom_file(list_name), {"rows": cleaned})
    rescaled, linked = _quantities_changed(die, config, list_name, before, cleaned, _email(user))
    _touch(die, config)
    out: Dict[str, Any] = {"rescaled": rescaled}
    if linked:
        out["from_order"] = [{"part_id": ch["part_id"], "unit_price": ch["new"]["unit_price"], "currency": ch["new"]["currency"]} for ch in linked]
    # a row sent back as GET /bom gave it is no mistake: its derived line_total is never reported, and its cost-row keys (unit_price,
    # currency, note) only when they DIFFER from the stored cost row - those are saved with PUT /costs, not here (2026-12-17)
    changed = _cost_keys_changed(body.get("rows") if isinstance(body, dict) else [], die, config, list_name)
    ignored = (ignored - _GET_ECHO_KEYS) | changed
    if ignored:
        out["ignored_fields"] = sorted(ignored)               # keys a BOM row does not store
        if ignored & _COST_ROW_KEYS:
            out["ignored_hint"] = "unit_price, currency and note belong to the line's cost row: save them with PUT /costs"
    return out


#: keys GET /bom adds to a row from the cost row (and the derived line_total)
_COST_ROW_KEYS = frozenset({"unit_price", "currency", "note"})
_GET_ECHO_KEYS = _COST_ROW_KEYS | {"line_total"}


def _cost_keys_changed(rows: Any, die: str, config: str, list_name: str) -> set:
    """The cost-row keys sent with a BOM row whose value differs from what GET /bom would have given (that change is NOT saved here)."""
    if not isinstance(rows, list):
        return set()
    stored = {str(c.get("part_id")): c for c in (store.load_file(die, config, _costs_file(list_name)) or {}).get("rows", []) or []
              if isinstance(c, dict)}
    out: set = set()
    for r in rows:
        if not isinstance(r, dict):
            continue
        c = stored.get(str(r.get("part_id"))) or {}
        if "unit_price" in r:
            try:
                same = (r["unit_price"] is None and c.get("unit_price") is None) or \
                    float(r["unit_price"]) == float(c.get("unit_price"))          # type: ignore[arg-type]
            except (TypeError, ValueError):
                same = False
            if not same:
                out.add("unit_price")
        if "currency" in r and str(r["currency"] or "") != str((c.get("currency") or "CNY") if c else "CNY"):
            out.add("currency")
        if "note" in r and (str(r["note"] or "").strip() or None) != (c.get("note") or None):
            out.add("note")
    return out


#: what one BOM row stores (models.normalize_bom_rows)
_BOM_ROW_KEYS = frozenset({"part_id", "qty_per_motor", "order_total", "per_order", "fixed_qty"})


def _complete_bom_rows(rows: Any, stored: list, order_qty: int) -> tuple:
    """A row sent without ``order_total`` gets ``qty_per_motor x order quantity`` (it used to become 0); a per-order row sent without
    ``fixed_qty`` keeps the stored one.  ``per_order`` keeps its meaning (absent = off: the web turns it off by leaving it out).  Returns
    ``(rows, ignored keys)``: keys a BOM row does not store are reported, never silently taken for stored (2026-12-17: a row "note" and
    every order total were lost)."""
    if not isinstance(rows, list):
        return rows, set()
    by_id = {str(r.get("part_id")): r for r in stored or [] if isinstance(r, dict)}
    out, ignored = [], set()
    for r in rows:
        if not isinstance(r, dict):
            out.append(r)
            continue
        ignored |= set(r) - _BOM_ROW_KEYS
        row = {k: r[k] for k in _BOM_ROW_KEYS if k in r}
        old = by_id.get(str(r.get("part_id"))) or {}
        if row.get("per_order") is True:
            if "fixed_qty" not in row and "order_total" not in row and old.get("fixed_qty"):
                row["fixed_qty"] = old["fixed_qty"]
        elif "order_total" not in row:
            try:
                per = max(0, int(row.get("qty_per_motor") or 1))
            except (TypeError, ValueError):
                per = 1
            row["order_total"] = per * max(0, int(order_qty or 0))
        out.append(row)
    return out, ignored


@router.patch("/{die}/{config}/order-quantity")
async def set_order_quantity(request: Request, die: str, config: str):
    """Editors: the production's order quantity (``{"order_quantity": N}``, a whole number from 0).  The motor list's per-motor rows get
    their order totals again (per-order rows keep their fixed quantity; the tooling list is per order and does not follow it).  Audited."""
    user, _production = require_editor_with_full_view(request, die, config)
    body = await _json_or_form(request)
    qty = body.get("order_quantity") if isinstance(body, dict) else None
    if isinstance(qty, bool) or not isinstance(qty, int) or not 0 <= qty <= 1_000_000:
        raise HTTPException(status_code=422, detail="order_quantity must be a whole number from 0")
    return write_order_quantity(user, die, config, qty)


def write_order_quantity(user: dict, die: str, config: str, qty: int, via: str = "") -> dict:
    """The save of ``set_order_quantity``.  ``via``: who wrote it for the person (the assistant), for the audit."""
    old: Dict[str, Any] = {}

    def mut(d):
        old["qty"] = d.get("order_quantity")
        d["order_quantity"] = qty
        d["updated_at"] = _now()
    store.mutate_file(die, config, "production.json", mut)

    def mut_bom(d):
        for r in d.get("rows", []) or []:
            if isinstance(r, dict) and not models.is_per_order(r):
                r["order_total"] = max(0, int(r.get("qty_per_motor") or 0)) * qty
    store.mutate_file(die, config, _bom_file(""), mut_bom)
    _touch(die, config)
    _audit(_email(user), die, config, "update", "order_quantity", f"{die}/{config}", {"old": old.get("qty"), "new": qty, **({"via": via} if via else {})})
    return {"order_quantity": qty, "previous": old.get("qty")}


@router.get("/{die}/{config}/bom.xlsx")
def export_bom_xlsx(request: Request, die: str, config: str):
    """The list as Excel.  Editors: the prices included, and it imports back unchanged (with no rows yet it is the empty template).  The factory (a member who
    is not an editor, behind the NDA gate): the rows it sees on screen with the file names of the drawing and the STEP, in English and Chinese, and no price
    of any kind (owner 2026-12-02)."""
    user, _production = require_member_with_full_view(request, die, config)
    list_name = _list_name(request)
    if not access.can_edit(str(user.get("email") or ""), _production, access.is_admin(user)):
        files = {o["part_id"]: o["files"] for o in _part_files(die, config, user, _production, list_name)}
        x_parts = store.load_file(die, config, "parts.json").get("parts", [])
        x_rows = store.load_file(die, config, _bom_file(list_name)).get("rows", [])
        sc = scope.for_request(user, _production, die, config)
        if sc is not None:                                  # a category-scoped supplier: his parts only
            x_parts, x_rows = sc.rows(x_parts, "id"), sc.rows(x_rows)
        data = bom_xlsx.build_factory_workbook(x_parts, x_rows, files, list_name,
                                               spec_block=None if sc is not None else spec_config.block_for(_production, die, config))
        _audit(_email(user), die, config, "download", "bom_xlsx_factory", "bom" + (":" + list_name if list_name else ""), {})
        name = f"{die}_{config}_{list_name or 'BOM'}_factory.xlsx"
        return Response(content=data, media_type=bom_xlsx.XLSX_MEDIA_TYPE,
                        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})
    costs_doc = store.load_file(die, config, _costs_file(list_name)) or {}
    asm = None if list_name or not access.can_view_costs(user, _production) else models.normalize_assembly_cost(costs_doc.get("assembly_cost"))
    data = bom_xlsx.build_workbook(store.load_file(die, config, "parts.json").get("parts", []),
                                   store.load_file(die, config, _bom_file(list_name)).get("rows", []),
                                   costs_doc.get("rows", []), list_name, assembly=asm, order_qty=_list_order_qty(_production, list_name),
                                   spec_block=spec_config.block_for(_production, die, config))
    _audit(_email(user), die, config, "download", "bom_xlsx", "bom" + (":" + list_name if list_name else ""), {})
    name = f"{die}_{config}_{list_name or 'BOM'}.xlsx"
    return Response(content=data, media_type=bom_xlsx.XLSX_MEDIA_TYPE,
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


@router.put("/{die}/{config}/members/{email}/rights")
async def set_member_rights(request: Request, die: str, config: str, email: str):
    """``{"rights": ["orders_prices"]}`` for ONE member of the production - the factory's (OEM) member the owner names (an engineer only as a named exception):
    granted or withdrawn by the production's owner or an admin (audited).  The owner and the admins have the right without being listed; the right is never given
    by role."""
    user, production = access.require_member_with_full_view(request, die, config)
    if not (access.is_admin(user) or access.is_member(str(user.get("email") or ""), production) == "owner"):
        raise HTTPException(status_code=403, detail="Only the production owner or an admin grants rights.")
    body = await request.json()
    raw = (body or {}).get("rights") if isinstance(body, dict) else None
    if not isinstance(raw, list) or any(r not in models.MEMBER_RIGHTS for r in raw):
        raise HTTPException(status_code=422, detail="rights: a list of %s." % ", ".join(models.MEMBER_RIGHTS))
    target = email.strip().lower()
    role = access.is_member(target, production)
    if role not in ("oem", "engineer"):
        raise HTTPException(status_code=422, detail="Only a member of the production who is not its owner is granted a right (the owner and the admins have it already).")
    rights = models.clean_rights(raw, role)

    def put(d):
        for m in d.get("members") or []:
            if isinstance(m, dict) and str(m.get("email") or "").strip().lower() == target:
                if rights:
                    m["rights"] = rights
                else:
                    m.pop("rights", None)
        d["updated_at"] = models._now()
    store.mutate_file(die, config, "production.json", put)
    _audit(_email(user), die, config, "update", "member_rights", target, {"rights": rights})
    return {"email": target, "rights": rights}


@router.post("/{die}/{config}/bom/import")
async def import_bom_xlsx(request: Request, die: str, config: str):
    """Multipart ``file`` (.xlsx).  Without ``plan_id``: the preview, nothing is written.  With the ``plan_id`` of that preview: apply it."""
    user, production = require_editor_with_full_view(request, die, config)
    if not access.can_edit_costs(user, production):
        raise HTTPException(status_code=403, detail="Editor access required")
    list_name = _list_name(request)
    _check_upload_length(request, user, bom_xlsx.MAX_FILE_BYTES)
    form = await request.form()
    uploaded = form.get("file")
    if uploaded is None or not hasattr(uploaded, "read"):
        raise HTTPException(status_code=400, detail="No file uploaded")
    data = await uploaded.read(bom_xlsx.MAX_FILE_BYTES + 1)
    if not data:
        raise HTTPException(status_code=400, detail="Empty file")
    # the file is parsed and translated off the event loop: a long BOM must not stall the other requests
    return await run_in_threadpool(_import_bom_file, user, production, die, config, list_name, data,
                                   str(uploaded.filename or "BOM.xlsx"), str(form.get("plan_id") or ""))


def _import_bom_file(user: dict, production: dict, die: str, config: str, list_name: str, data: bytes, filename: str, plan_id: str) -> dict:
    from motor_ai_sim.production import order_bom
    who = _email(user)
    bom_file, costs_file = _bom_file(list_name), _costs_file(list_name)
    bom_before = store.load_file(die, config, bom_file).get("rows", [])
    costs_before = store.load_file(die, config, costs_file)
    plan = bom_xlsx.build_plan(
        bom_xlsx.parse_workbook(data), store.load_file(die, config, "parts.json").get("parts", []), bom_before,
        store.load_file(die, config, _bom_file("" if list_name else "tooling")).get("rows", []),
        costs_before.get("rows", []), list_name, order_bom.locks(die, config, bool(list_name)))
    if not plan_id:
        return bom_xlsx.public_plan(plan)
    if plan_id != plan["plan_id"]:
        raise HTTPException(status_code=409, detail={"code": "stale_preview", "message": "The BOM or the file changed after the preview; upload the file again."})
    if plan["errors"]:
        raise HTTPException(status_code=422, detail={"code": "bom_file_errors", "message": "The file has errors; nothing was applied."})
    if not plan["summary"]["new"] and not plan["summary"]["update"]:
        return bom_xlsx.public_plan(plan)

    texts = bom_xlsx.translate_texts(plan)
    part_events: list = []

    def _mutate_parts(d: dict) -> None:                     # returns None: the store would save a returned value as the file
        part_events.extend(bom_xlsx.apply_to_parts(d, plan, texts, die, config))
    store.mutate_file(die, config, "parts.json", _mutate_parts)
    store.mutate_file(die, config, bom_file, lambda d: bom_xlsx.apply_to_bom(d, plan, _list_order_qty(production, list_name)))
    costs_changed = bom_xlsx.changes_costs(plan)
    if costs_changed:
        store.mutate_file(die, config, costs_file, lambda d: bom_xlsx.apply_to_costs(d, plan))
    order_bom.link(die, config, bool(list_name), order_bom.lines_changed(bom_before, store.load_file(die, config, bom_file).get("rows", [])), who, "bom_quantity")

    # the file as uploaded stays with the production; internal, because it may carry prices the factory never sees
    file_id = secrets.token_urlsafe(16)
    store.save_uploaded_file(die, config, file_id, data)
    doc = models.normalize_document({"internal": True}, file_id, who, filename)
    store.mutate_file(die, config, "documents.json", lambda d: d.setdefault("documents", []).append(doc))
    _touch(die, config)

    source = {"source": "excel", "document": doc["id"]}
    list_key = ":" + list_name if list_name else ""
    _audit(who, die, config, "create", "document", doc["id"], {"doc": doc})
    for action, part_id, snapshot in part_events:
        _audit(who, die, config, action, "part", part_id, {**snapshot, **source})
    _audit(who, die, config, "update", "bom", "bom" + list_key,
           {"rows": store.load_file(die, config, bom_file).get("rows", []), "before": bom_before, **source})
    if costs_changed:
        _audit(who, die, config, "update", "costs", "costs" + list_key,
               {"costs": store.load_file(die, config, costs_file), "before": costs_before, **source})
    return {**bom_xlsx.public_plan(plan), "applied": True, "document_id": doc["id"]}


# ── costs ────────────────────────────────────────────────────────────────────

@router.get("/{die}/{config}/costs")
def get_costs(request: Request, die: str, config: str):
    user, production = require_member_with_full_view(request, die, config)
    from motor_ai_sim.production import access
    if not access.can_view_costs(user, production):
        raise HTTPException(status_code=403, detail="Cost access restricted")

    list_name = _list_name(request)
    costs = store.load_file(die, config, _costs_file(list_name))
    bom = store.load_file(die, config, _bom_file(list_name))
    bom_rows = bom.get("rows", [])
    order_qty = _list_order_qty(production, list_name)

    cost_map = {r["part_id"]: r for r in costs.get("rows", []) if isinstance(r, dict) and r.get("part_id")}
    from motor_ai_sim.production import order_bom
    held = order_bom.locks(die, config, bool(list_name)) if access.can_see_order_prices(user, production) else {}
    rows_out = []
    for br in bom_rows:
        if not isinstance(br, dict):
            continue
        pid = str(br.get("part_id") or "")
        crow = cost_map.get(pid)
        if crow:
            nr = models.normalize_cost_row(crow)
            nr["part_id"] = pid
            src = costs_write.source_of_row(crow)             # where the price comes from, while the row still holds that price
            if src:
                nr["price_source"] = src
            rows_out.append(nr)
        else:
            rows_out.append({"part_id": pid, "unit_price": None, "currency": "CNY", "note": None})
        if pid in held:
            rows_out[-1]["order_lock"] = held[pid]            # a placed order holds the part: its price is changed in that order only

    summary = models.compute_cost_summary(
        bom_rows,
        _price_rows(list_name, bom_rows, rows_out),
        costs.get("extras", []),
        costs.get("margin_pct", 0.0),
        order_qty,
        assembly=None if list_name else costs.get("assembly_cost"),
        service_ids=_service_ids(die, config, list_name),
    )
    return access.costs_for_caller(user, production, {
        "rows": rows_out,
        "extras": costs.get("extras", []),
        "assembly_cost": None if list_name else models.normalize_assembly_cost(costs.get("assembly_cost")),
        "margin_pct": float(costs.get("margin_pct", 0.0)),
        "summary": summary,
    })


@router.put("/{die}/{config}/costs")
async def save_costs(request: Request, die: str, config: str):
    """Motor list: ``unit_price`` is the price of the line PER MOTOR (piece price x qty_per_motor), not the price of one piece; tooling list: the price of one
    piece.  A row may send ``piece_price`` instead: it is converted with the part's quantity per motor (``costs_write.resolve_piece_prices``); a row whose
    ``unit_price`` and ``piece_price`` disagree, a per-order line and a part outside the list are refused (422).  The price of a part that a placed order
    holds comes from the order: another price or currency for it is refused (409 ``price_from_order``), a row that leaves ``unit_price`` out keeps it."""
    from motor_ai_sim.production import order_bom
    user, production = require_member_with_full_view(request, die, config)
    from motor_ai_sim.production import access
    if not access.can_edit_costs(user, production):
        raise HTTPException(status_code=403, detail={"code": "order_right_required", "message": "Changing prices needs the orders and prices right of this production."})

    list_name = _list_name(request)
    body = await _json_or_form(request)
    try:
        if isinstance(body, dict) and isinstance(body.get("rows"), list) and any(isinstance(r, dict) and r.get("piece_price") is not None for r in body["rows"]):
            bom_now = (store.load_file(die, config, _bom_file(list_name)) or {}).get("rows", [])
            body = {**body, "rows": costs_write.resolve_piece_prices(body["rows"], bom_now, bool(list_name))}
        if isinstance(body, dict):
            body = {**body, "rows": order_bom.keep_locked(die, config, bool(list_name), body.get("rows") or [])}
        costs = models.normalize_costs(body)
    except order_bom.PriceLocked as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc), "parts": exc.parts})
    except ValueError as exc:                    # an unknown currency or a piece price that cannot be converted is refused loudly, never stored or summed
        raise HTTPException(status_code=422, detail=str(exc))
    for extra in costs["extras"]:
        extra["name"] = await in_waiting_thread(models.ensure_translated, extra["name"])
    stored_before = store.load_file(die, config, _costs_file(list_name)) or {}
    if list_name or not isinstance(body, dict) or "assembly_cost" not in body:
        costs["assembly_cost"] = None if list_name else models.normalize_assembly_cost(stored_before.get("assembly_cost"))   # an older client / the tooling list never wipes it
    if access.cost_view(user, production) != access.COST_VIEW_FULL:        # the holder of the orders right (the factory's member) keeps our margin as it is stored: he never sets it
        costs["margin_pct"] = float((store.load_file(die, config, _costs_file(_list_name(request))) or {}).get("margin_pct") or 0.0)

    # a row the user saved unchanged keeps its price source (the cost sheet does not send it); a price typed over it drops it
    kept = {r.get("part_id"): r for r in (store.load_file(die, config, _costs_file(list_name)) or {}).get("rows", []) if isinstance(r, dict)}
    for r in costs["rows"]:
        was = kept.get(r.get("part_id"))
        src = costs_write.source_of_row(was or {})
        if src and was.get("unit_price") == r.get("unit_price") and was.get("currency") == r.get("currency"):
            r["price_source"] = src
    store.save_file(die, config, _costs_file(list_name), costs)
    _touch(die, config)
    _audit(_email(user), die, config, "update", "costs", "costs" + (":" + list_name if list_name else ""), {"costs": costs})

    bom = store.load_file(die, config, _bom_file(list_name))
    bom_rows = bom.get("rows", [])
    order_qty = _list_order_qty(production, list_name)
    summary = models.compute_cost_summary(
        bom_rows,
        _price_rows(list_name, bom_rows, costs["rows"]),
        costs["extras"],
        costs["margin_pct"],
        order_qty,
        assembly=costs.get("assembly_cost"),
        service_ids=_service_ids(die, config, list_name),
    )
    return access.costs_for_caller(user, production, {
        **costs,
        "summary": summary,
    })


@router.put("/{die}/{config}/assembly-cost")
async def save_assembly_cost(request: Request, die: str, config: str):
    """The production's ONE assembly cost per motor (owner 2026-12-01): ``{"amount": 38.5, "currency": "CNY", "note": "..."}``; ``{"amount": null}`` clears it.
    Whoever may change prices (the holder of the orders-and-prices right, the owner, an admin) writes it, with the same 403 as a BOM price; the change is audited
    with the value before and after.  It is a purchase-side number: the factory's cost-only view shows it as a cost, the margin and the selling price stay hidden."""
    user, production = require_member_with_full_view(request, die, config)
    from motor_ai_sim.production import access
    if not access.can_edit_costs(user, production):
        raise HTTPException(status_code=403, detail={"code": "order_right_required", "message": "Changing prices needs the orders and prices right of this production."})
    body = await _json_or_form(request)
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="assembly cost: an object {amount, currency, note} is expected")
    new = write_assembly_cost(user, die, config, body)
    costs = store.load_file(die, config, "costs.json") or {}
    bom_rows = store.load_file(die, config, "bom.json").get("rows", [])
    order_qty = _list_order_qty(production, "")
    summary = models.compute_cost_summary(bom_rows, _price_rows("", bom_rows, costs.get("rows", [])), costs.get("extras", []), costs.get("margin_pct", 0.0),
                                          order_qty, assembly=new, service_ids=_service_ids(die, config, ""))
    return access.costs_for_caller(user, production, {"assembly_cost": new, "summary": summary})


def write_assembly_cost(user: dict, die: str, config: str, body: dict, via: str = "") -> Optional[dict]:
    """The save of ``save_assembly_cost``.  ``via``: who wrote it for the person (the assistant), for the audit."""
    stored = store.load_file(die, config, "costs.json") or {}
    if not body.get("currency"):
        body = {**body, "currency": costs_write.sheet_currency(stored)}
    try:
        new = models.normalize_assembly_cost(body, strict=True)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    before = models.normalize_assembly_cost(stored.get("assembly_cost"))

    def put(d):
        d["assembly_cost"] = new
    store.mutate_file(die, config, "costs.json", put)
    _touch(die, config)
    _audit(_email(user), die, config, "update", "assembly_cost", "assembly_cost", {"before": before, "after": new, **({"via": via} if via else {})})
    return new


def write_piece_prices(user: dict, die: str, config: str, tooling: bool, items: list, via: str = "") -> list:
    """The prices of single parts typed for the BOM: ``items`` = ``[{part_id, piece_price, currency}]`` (a line
    of the whole order: ``unit_price``, the price of the line).  The rest of the cost sheet stays as it is; the price of
    a part that a placed order holds is refused (``order_bom.PriceLocked``), like in ``save_costs``.  Returns the changes (``costs_write.apply_cost_rows``)."""
    from motor_ai_sim.production import order_bom
    order_bom.refuse_locked(die, config, tooling, [i["part_id"] for i in items])
    bom_now = (store.load_file(die, config, _bom_file("tooling" if tooling else "")) or {}).get("rows", [])
    changes = costs_write.apply_cost_rows(die, config, tooling, [{**r, "source": {}} for r in costs_write.resolve_piece_prices(items, bom_now, tooling)])
    _touch(die, config)
    _audit(_email(user), die, config, "update", "costs", "costs" + (":tooling" if tooling else ""), {"changes": changes, **({"via": via} if via else {})})
    return changes


# ── procurement & project timeline ───────────────────────────────────────────

@router.get("/{die}/{config}/procurement")
def get_procurement(request: Request, die: str, config: str, today: Optional[str] = None):
    user, production = require_member_with_full_view(request, die, config)
    rows, summary = _get_procurement_data(die, config, production, today=today, list_name=_list_name(request),
                                          orders_readable=access.can_read_orders(user, production))
    return {"rows": rows, "summary": summary}


@router.put("/{die}/{config}/procurement/{part_id}")
async def save_procurement_line(request: Request, die: str, config: str, part_id: str):
    user, production = require_procurement_editor(request, die, config)
    body = await _json_or_form(request)
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="Request body must be a JSON object.")
    return write_procurement_line(user, die, config, part_id, body)


def write_procurement_line(user: dict, die: str, config: str, part_id: str, body: dict, via: str = "") -> dict:
    """The save of ``save_procurement_line``: ``body`` is the whole line.  ``via``: who wrote it for the person (the assistant), for the audit."""
    body["part_id"] = part_id

    normalized = models.normalize_procurement_line(body)
    normalized["part_id"] = part_id
    normalized["updated_by"] = _email(user)
    normalized["updated_at"] = _now()

    old_row = None
    def mut(data: dict):
        nonlocal old_row
        rows = data.setdefault("rows", [])
        found = False
        for i, r in enumerate(rows):
            if isinstance(r, dict) and r.get("part_id") == part_id:
                old_row = dict(r)
                rows[i] = normalized
                found = True
                break
        if not found:
            rows.append(normalized)

    store.mutate_file(die, config, "procurement.json", mut)
    _touch(die, config)
    _audit(_email(user), die, config, "update", "procurement", part_id, {"old": old_row, "new": normalized, **({"via": via} if via else {})})
    return {"row": normalized}


@router.get("/{die}/{config}/schedule")
def get_schedule(request: Request, die: str, config: str, today: Optional[str] = None):
    user, production = require_member_with_full_view(request, die, config)
    return _get_schedule_data(die, config, production, today=today)


@router.put("/{die}/{config}/schedule")
async def save_schedule(request: Request, die: str, config: str):
    user, production, is_full_editor = access.require_schedule_editor_or_oem(request, die, config)
    body = await _json_or_form(request)
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="Request body must be a JSON object.")
    return write_schedule(user, production, die, config, body, is_full_editor)


def write_schedule(user: dict, production: dict, die: str, config: str, body: dict, is_full_editor: bool, via: str = "") -> dict:
    """The save of ``save_schedule``.  ``via``: who wrote it for the person (the assistant), for the audit."""
    existing_sched = store.load_file(die, config, "schedule.json")
    existing_phases = list(existing_sched.get("phases") or [])
    if not existing_phases:
        existing_phases = [dict(p) for p in models.DEFAULT_SCHEDULE_PHASES]
    else:
        existing_phases = [models.normalize_schedule_phase(p) for p in existing_phases]

    existing_milestones = list(existing_sched.get("milestones") or [])
    if not existing_milestones:
        existing_milestones = [dict(m) for m in models.DEFAULT_MILESTONES]
    else:
        existing_milestones = [models.normalize_milestone(m) for m in existing_milestones]

    existing_baseline = existing_sched.get("baseline") or {}

    if not is_full_editor:
        # OEM member: may only set actual_start, actual_end, and status of ordering, assembly, testing
        ALLOWED_OEM_PHASES = {"ordering", "assembly", "testing"}

        # OEM cannot edit baseline
        if "baseline" in body and body["baseline"] != existing_baseline:
            raise HTTPException(status_code=403, detail="OEM members cannot edit schedule baseline.")
        # OEM cannot edit milestones
        if "milestones" in body and body["milestones"] != existing_milestones:
            raise HTTPException(status_code=403, detail="OEM members cannot edit milestones.")

        incoming_phases = body.get("phases") or body.get("tasks") or []
        if not isinstance(incoming_phases, list):
            raise HTTPException(status_code=422, detail="Phases must be a list.")

        phase_lookup = {p["id"]: p for p in existing_phases}
        phase_key_lookup = {p.get("key", p["id"]): p for p in existing_phases}

        for inc in incoming_phases:
            if not isinstance(inc, dict):
                continue
            inc_id = str(inc.get("id") or inc.get("key") or "")
            target = phase_lookup.get(inc_id) or phase_key_lookup.get(inc_id)
            if not target:
                continue
            target_key = target.get("key") or target.get("id")
            if target_key not in ALLOWED_OEM_PHASES:
                # Disallow modifying non-allowed phases
                for forbidden_field in ("actual_start", "actual_end", "status", "planned_start", "planned_end", "depends_on", "title", "percent_complete", "owner_role", "note"):
                    if forbidden_field in inc and inc[forbidden_field] != target.get(forbidden_field):
                        raise HTTPException(
                            status_code=403,
                            detail=f"OEM members may not modify phase '{target_key}'. Only Ordering, Assembly, and Testing actuals may be edited.",
                        )
            else:
                # Disallow modifying planned_start, planned_end, depends_on, title, owner_role
                for forbidden_field in ("planned_start", "planned_end", "depends_on", "title", "owner_role"):
                    if forbidden_field in inc and inc[forbidden_field] != target.get(forbidden_field):
                        raise HTTPException(
                            status_code=403,
                            detail=f"OEM members cannot modify {forbidden_field} on phase '{target_key}'.",
                        )
                # Apply allowed updates: actual_start, actual_end, status
                if "actual_start" in inc:
                    target["actual_start"] = models.validate_iso_date(inc["actual_start"], "actual_start") or ""
                if "actual_end" in inc:
                    target["actual_end"] = models.validate_iso_date(inc["actual_end"], "actual_end") or ""
                if "status" in inc:
                    st = str(inc["status"] or "").strip()
                    if st in ("not_started", "in_progress", "done", "blocked"):
                        target["status"] = st
                if "percent_complete" in inc:
                    try:
                        target["percent_complete"] = max(0, min(100, int(inc["percent_complete"] or 0)))
                    except (ValueError, TypeError):
                        pass

        saved_phases = existing_phases
        saved_milestones = existing_milestones
        saved_baseline = existing_baseline
        action = "schedule_oem_update"
    else:
        # Full editor
        raw_phases = body.get("phases") or body.get("tasks")
        if raw_phases is not None:
            saved_phases = [models.normalize_schedule_phase(p) for p in raw_phases if isinstance(p, dict)]
        else:
            saved_phases = existing_phases

        raw_milestones = body.get("milestones")
        if raw_milestones is not None:
            saved_milestones = [models.normalize_milestone(m) for m in raw_milestones if isinstance(m, dict)]
        else:
            saved_milestones = existing_milestones

        saved_baseline = body.get("baseline") if "baseline" in body else existing_baseline
        action = "schedule_update"

    models.detect_cycle(saved_phases)
    store.save_file(die, config, "schedule.json", {
        "phases": saved_phases,
        "milestones": saved_milestones,
        "baseline": saved_baseline,
    })
    _touch(die, config)
    _audit(_email(user), die, config, action, "schedule", "schedule", {"phases": saved_phases, "milestones": saved_milestones, **({"via": via} if via else {})})
    return _get_schedule_data(die, config, production)


@router.post("/{die}/{config}/schedule/baseline")
def freeze_schedule_baseline(request: Request, die: str, config: str):
    user, _production = require_editor_with_full_view(request, die, config)
    sched_data = store.load_file(die, config, "schedule.json")
    phases = sched_data.get("phases") or list(models.DEFAULT_SCHEDULE_PHASES)
    milestones = sched_data.get("milestones") or list(models.DEFAULT_MILESTONES)

    baseline = {
        "phases": [
            {
                "id": p["id"],
                "key": p.get("key"),
                "planned_start": p.get("planned_start", ""),
                "planned_end": p.get("planned_end", ""),
            }
            for p in phases if isinstance(p, dict)
        ],
        "milestones": [
            {
                "id": m["id"],
                "date": m.get("date", ""),
            }
            for m in milestones if isinstance(m, dict)
        ],
        "frozen_at": _now(),
        "frozen_by": _email(user),
    }

    sched_data["baseline"] = baseline
    store.save_file(die, config, "schedule.json", sched_data)
    _touch(die, config)
    _audit(_email(user), die, config, "freeze_baseline", "schedule", "baseline", {"baseline": baseline})
    return {"baseline": baseline}


# ── process ──────────────────────────────────────────────────────────────────

def _render_process_document(die: str, config: str, lang: str) -> str:
    return _process_document_context(die, config, lang)[-1]


def _process_document_context(die: str, config: str, lang: str):
    from motor_ai_sim.production import process_steps as PS
    prod = access.load_production(die, config) or {}
    parts = (store.load_file(die, config, "parts.json") or {}).get("parts") or []
    steps = PS.view(store.load_file(die, config, "assembly_process.json"), parts,
                    models.product_type_of(prod))["steps"]
    sections = (store.load_file(die, config, "process.json") or {}).get("sections") or []
    html_doc = PS.document_html(steps, sections, "%s %s" % (die, config), prod.get("current_revision"), lang)
    return prod, parts, steps, sections, html_doc


def _process_step_images(die: str, config: str, user: dict, production: dict,
                         parts: list[dict], steps: list[dict]) -> dict[int, list[dict]]:
    """Resolve only authorized, existing image IDs associated with process steps."""
    blocked_ids = _blocked_file_ids(user, production, die, config)
    docs = (store.load_file(die, config, "documents.json") or {}).get("documents", [])
    docs = [d for d in docs if isinstance(d, dict)]
    # A document row is authoritative for selection, even if a part also repeats
    # its file ID as a legacy drawing alias. Only unrepresented legacy drawings
    # may use the raw part drawing fallback below.
    document_file_ids = {str(d.get("file_id")) for d in docs if d.get("file_id")}
    docs = [d for d in docs if _file_download_allowed(
        str(d.get("file_id") or ""), die, config, user, production, blocked_ids)]
    superseded_file_ids = models.stale_file_ids(docs)
    part_by_id = {str(p.get("id")): p for p in parts if isinstance(p, dict) and p.get("id")}
    out: dict[int, list[dict]] = {}

    def add(step_num: int, file_id: Any, name: Any) -> None:
        file_id = str(file_id or "")
        filename = str(name or file_id)
        if Path(filename).suffix.lower() not in {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tif", ".tiff"}:
            return
        if not _file_download_allowed(file_id, die, config, user, production, blocked_ids):
            return
        existing = out.setdefault(step_num, [])
        if any(item["file_id"] == file_id for item in existing):
            return
        try:
            path = store.read_uploaded_file(die, config, file_id)
            if path is None or not path.is_file():
                return
        except OSError:
            return
        existing.append({"file_id": file_id, "path": path, "name": filename})

    for index, step in enumerate(steps):
        number = int(step.get("n") or 0) or index + 1
        resolved_parts = {str(p.get("id")) for p in step.get("parts_resolved") or [] if p.get("id")}
        doc_refs = {str(ref) for ref in step.get("documents") or []}
        current_names: set[str] = set()
        # Match AssemblyProcess.stepDocsOf: current drawings are unscoped docs
        # explicitly selected by document ID or linked to a resolved part.
        # Step photos are a separate view, so retain only their explicit step link.
        for doc in docs:
            name = doc.get("name") or doc.get("filename")
            if models.is_superseded(doc) or doc.get("archived"):
                continue
            is_step_photo = doc.get("step_id") == step.get("id")
            is_current_step_doc = (not doc.get("step_id") and
                                   (doc.get("id") in doc_refs or
                                    (doc.get("part_id") and str(doc.get("part_id")) in resolved_parts)))
            if is_step_photo or (is_current_step_doc and str(name or "") not in current_names):
                if is_current_step_doc:
                    current_names.add(str(name or ""))
                add(number, doc.get("file_id"), name)
        for part_id in resolved_parts:
            part = part_by_id.get(part_id) or {}
            for drawing in part.get("drawing_files", []) or []:
                if (isinstance(drawing, dict) and drawing.get("kind") == "png" and
                        not models.is_superseded({"name": drawing.get("name")}) and
                        str(drawing.get("file_id") or "") not in document_file_ids and
                        str(drawing.get("file_id") or "") not in superseded_file_ids):
                    part_value = part.get("name")
                    part_name = (str(part_value.get("en") or part_value.get("zh") or "Part")
                                 if isinstance(part_value, dict) else str(part_value or "Part"))
                    add(number, drawing.get("file_id"), drawing.get("name") or (part_name + ".png"))
    return out

@router.get("/{die}/{config}/process")
def get_process(request: Request, die: str, config: str):
    require_member_with_full_view(request, die, config)
    return store.load_file(die, config, "process.json")


@router.get("/{die}/{config}/process_document")
def get_process_document(request: Request, die: str, config: str, lang: str = "en", download: bool = False):
    """The process document generated from assembly/test steps; `download=true` returns an A4 PDF."""
    user, production = require_member_with_full_view(request, die, config)
    lang = "zh" if lang in ("zh", "zh-CN") else "en"
    prod, parts, steps, _sections, doc = _process_document_context(die, config, lang)
    headers = {}
    if download:
        from motor_ai_sim.production import process_pdf as PDF
        fd, temp_name = tempfile.mkstemp(prefix="production-process-", suffix=".pdf")
        os.close(fd)
        temp_path = Path(temp_name)
        try:
            images = _process_step_images(die, config, user, production, parts, steps)
            PDF.render_process_pdf(doc, temp_path, step_images=images, lang=lang)
            pdf_size = temp_path.stat().st_size
            if pdf_size > MAX_PRODUCTION_ZIP_BYTES:
                raise PDF.ProcessPdfLimitError("The process PDF exceeds the 256 MiB limit.")
        except PDF.ProcessPdfUnavailable as exc:
            temp_path.unlink(missing_ok=True)
            raise HTTPException(status_code=503, detail="Process PDF is unavailable: %s" % exc)
        except PDF.ProcessPdfLimitError as exc:
            temp_path.unlink(missing_ok=True)
            raise HTTPException(status_code=413, detail=str(exc))
        except PDF.ProcessPdfRenderError as exc:
            temp_path.unlink(missing_ok=True)
            raise HTTPException(status_code=500, detail=str(exc))
        except Exception:
            temp_path.unlink(missing_ok=True)
            raise
        try:
            import datetime as dt
            from motor_ai_sim import model3d as M
            identity = {**user, "id": _email(user) or str(user.get("id") or "")}
            rec = users.get_user(identity["id"]) or {}
            basis = M.nda_basis(identity, rec)
            who_for = M.recipient_of(identity, rec, basis)
            now = dt.datetime.now(dt.timezone.utc)
            try:
                from motor_ai_sim.client_ip import from_request
                ip = from_request(request)
            except Exception:  # noqa: BLE001
                ip = "?"
            pdf_hash = hashlib.sha256()
            with temp_path.open("rb") as fh:
                for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                    pdf_hash.update(chunk)
            revision = str(prod.get("current_revision") or prod.get("revision") or "")
            ascii_slug = lambda value: re.sub(r"[^A-Za-z0-9_.-]+", "_", str(value)).strip("._-") or "production"
            filename = "%s_%s_process_%s.pdf" % (ascii_slug(die), ascii_slug(config), lang)
            unicode_filename = "%s_%s_process_%s.pdf" % (
                _zip_component(die, "production"), _zip_component(config, "production"), lang)
            M.log_download(dict(download_id=M.new_download_id(now), user=identity["id"], email=who_for["email"],
                                name=M.customer_name(identity, rec), role=user.get("role"), company=who_for["company"],
                                nda=basis["type"] != "internal", nda_basis=basis, die=die, config=config,
                                motor_id="%s/%s" % (die, config), kind="production_process_pdf",
                                file=unicode_filename, source_file=None,
                                revision=revision, file_count=1, sha256=pdf_hash.hexdigest(), bytes=pdf_size, ip=ip,
                                user_agent=request.headers.get("user-agent", "")[:300]))
            _audit(_email(user), die, config, "download", "process_document_pdf", revision,
                   {"revision": revision, "lang": lang, "file_count": 1, "bytes": pdf_size})
            headers = {"Content-Disposition": 'attachment; filename="%s"; filename*=UTF-8\'\'%s' %
                       (filename, quote(unicode_filename, safe="")), "Cache-Control": "no-store",
                       "Content-Length": str(pdf_size)}

            def stream_pdf():
                try:
                    with temp_path.open("rb") as fh:
                        while True:
                            chunk = fh.read(1024 * 1024)
                            if not chunk:
                                break
                            yield chunk
                finally:
                    temp_path.unlink(missing_ok=True)
            iterator = stream_pdf()
            return _TempFileStreamingResponse(iterator, archive_path=temp_path, archive_iterator=iterator,
                                              media_type="application/pdf", headers=headers)
        except OSError as ex:
            temp_path.unlink(missing_ok=True)
            log.error("production: process PDF download log not writable (%s) - download refused", ex)
            raise HTTPException(status_code=503, detail="Download log unavailable; try again later.")
        except Exception:
            temp_path.unlink(missing_ok=True)
            raise
    return Response(content=doc.encode("utf-8"), media_type="text/html; charset=utf-8", headers=headers)


@router.put("/{die}/{config}/process")
async def save_process(request: Request, die: str, config: str):
    user, _production = require_editor_with_full_view(request, die, config)
    body = await _json_or_form(request)
    sections = body.get("sections") if isinstance(body, dict) else []
    if not isinstance(sections, list):
        sections = []
    cleaned = [models.normalize_process_section(s) for s in sections]
    for sec in cleaned:
        sec["title"] = await in_waiting_thread(models.ensure_translated, sec["title"])
        sec["body"] = await in_waiting_thread(models.ensure_translated, sec["body"])
    store.save_file(die, config, "process.json", {"sections": cleaned})
    _touch(die, config)
    _audit(_email(user), die, config, "update", "process", "process", {"sections": cleaned})
    return {}


# ── documents / files ────────────────────────────────────────────────────────

def _sees_internal(user: dict, production: dict) -> bool:
    """Internal documents are ours: hidden from the factory (an OEM member)."""
    from motor_ai_sim.production import access
    return access.is_admin(user) or models.is_member(_email(user), production) != "oem"


def _internal_file_ids(die: str, config: str) -> set:
    return {d.get("file_id") for d in (store.load_file(die, config, "documents.json") or {}).get("documents", [])
            if d.get("internal")}


def _is_order_document(d: dict) -> bool:
    """An invoice or another document attached to an order: internal and price-restricted, written by the orders routes (``order_id`` / ``kind``)."""
    return bool(d.get("order_id") or d.get("kind") in ("invoice", "order_document"))


def _hidden_doc(user: dict, production: dict, d: dict) -> bool:
    """Is this document hidden from this caller?  Internal documents are ours and are hidden from the factory (an OEM member) - except the order documents
    (invoices, payment proofs, order attachments) for the member who holds the orders right: he handles those orders and must see their papers."""
    if not d.get("internal") or _sees_internal(user, production):
        return False
    from motor_ai_sim.production import access
    return not (_is_order_document(d) and access.can_order_and_price(user, production))


def _blocked_file_ids(user: dict, production: dict, die: str, config: str) -> set:
    """The file ids this caller may not read (the internal documents hidden from him, see :func:`_hidden_doc`)."""
    if _sees_internal(user, production):
        return set()
    docs = (store.load_file(die, config, "documents.json") or {}).get("documents", [])
    return {d.get("file_id") for d in docs if isinstance(d, dict) and _hidden_doc(user, production, d)}


def _file_download_allowed(file_id: str, die: str, config: str, user: dict, production: dict,
                           blocked_file_ids: Optional[set] = None) -> bool:
    """Shared per-file rule for direct and bundled downloads."""
    if not store.valid_file_id(file_id):
        return False
    from motor_ai_sim.production import offers
    if file_id in offers.quotation_file_ids(die, config):
        return False                                        # a supplier's quotation: only through the offers routes, never a production file
    sc = scope.for_request(user, production, die, config)
    if sc is not None and not sc.has_file(file_id):
        return False                                        # a category-scoped supplier: only the files of his parts (scope.py)
    if sc is None and file_id in scope.hidden_order_files(die, config, user, production):
        return False                                        # an attachment of an order thread he may not read (another supplier's quotation)
    if blocked_file_ids is None:
        blocked_file_ids = _blocked_file_ids(user, production, die, config)
    return file_id not in blocked_file_ids


def _with_public_marks(request: Request, user: dict, die: str, config: str, documents: list) -> list:
    """The documents with their mark of the public site: for the admin on the web only, nobody else learns of it here."""
    from motor_ai_sim.production import public_document_routes, public_documents
    return public_documents.with_marks(die, config, documents) if public_document_routes.is_web_admin(request, user) else documents


@router.get("/{die}/{config}/documents")
def list_documents(request: Request, die: str, config: str):
    user, production, _role, viewer = access.require_reader(request, die, config)
    data = store.load_file(die, config, "documents.json") or {"documents": []}
    if request.query_params.get("view") == "archive":                  # the Archive: what is no longer current - editors only, the factory never sees it
        if viewer is not None or not access.can_edit(str(user.get("email") or ""), production, access.is_admin(user)):
            raise HTTPException(status_code=403, detail={"code": "editor_required", "message": "The archive is for editors."})
        return dict(data, documents=_with_public_marks(request, user, die, config, [d for d in data.get("documents", []) if models.is_stale_doc(d)]))
    if request.query_params.get("archived") != "1":                    # ONLY the current files, for everybody: not archived, not replaced (owner 2026-12-02); the file and the row stay
        data = dict(data, documents=[d for d in data.get("documents", []) if not models.is_stale_doc(d)])
    if viewer is not None:
        return dict(data, documents=project_link.visible_documents(data.get("documents", [])))
    data = dict(data, documents=_with_public_marks(request, user, die, config, data.get("documents", [])))
    if not _sees_internal(user, production):
        data = dict(data, documents=[d for d in data.get("documents", []) if not _hidden_doc(user, production, d)])
    sc = scope.for_request(user, production, die, config)
    if sc is not None:
        # his rows only, each through the file rule (a replacement that is not his, other people as labels: scope.Scope.doc_view)
        data = dict(data, documents=[sc.doc_view(d, production, _email(user))
                                     for d in data.get("documents", []) if isinstance(d, dict) and sc.doc_visible(d)])
    return data


@router.put("/{die}/{config}/files/{file_id}/share")
async def share_file(request: Request, die: str, config: str, file_id: str):
    """Body ``{categories: [category ids] | null}``: share ONE file with suppliers limited to those part categories (scope.py), or take the
    share off (null / []).  For a file their own parts use but that is also linked elsewhere (a General upload later linked, a historical
    revision row without a part, a part shared by two categories): ambiguous files stay denied until an editor shares them here.  Editors
    only; an internal document is never shared this way; the change is audited old -> new."""
    from motor_ai_sim.production import categories
    user, production = require_editor_with_full_view(request, die, config)
    if not store.valid_file_id(file_id) or store.read_uploaded_file(die, config, file_id) is None:
        raise HTTPException(status_code=404, detail="File not found")
    body = await request.json()
    raw = (body or {}).get("categories") if isinstance(body, dict) else None
    if raw is not None and (not isinstance(raw, list) or any(categories.normalize(str(c).strip().lower()) is None for c in raw)):
        raise HTTPException(status_code=422, detail="categories: a list of %s, or null" % ", ".join(categories.known_ids()))
    docs = [d for d in (store.load_file(die, config, "documents.json") or {}).get("documents") or [] if isinstance(d, dict)]
    new = [c for c in categories.known_ids() if c in {categories.normalize(str(x).strip().lower()) for x in (raw or [])}]
    if new and any(d.get("file_id") == file_id and d.get("internal") for d in docs):
        raise HTTPException(status_code=422, detail="An internal document is not shared with suppliers.")     # clearing one is always allowed
    legacy = sorted({str(c) for d in docs if d.get("file_id") == file_id and isinstance(d.get("for_categories"), list) for c in d["for_categories"]})
    additive = bool((body or {}).get("add")) if isinstance(body, dict) else False
    seen: dict = {}

    def put(d):
        files = d.setdefault("files", {})
        seen["old"] = list(files[file_id]) if file_id in files else legacy      # what was in force: the file share, else the legacy row mark
        # "add": the per-member "Share with him" adds his categories to what is in force; a plain write replaces it (also with [] = clear)
        final = [c for c in categories.known_ids() if c in set(seen["old"]) | set(new)] if additive else new
        files[file_id] = final                                                 # authoritative, also when empty: a legacy mark never revives
        seen["new"] = final
    store.mutate_file(die, config, scope.SHARES_FILE, put)
    _audit(_email(user), die, config, "update", "file_share", file_id, {"effective_old": seen.get("old"), "effective_new": seen.get("new")})
    return {"file_id": file_id, "categories": seen.get("new")}


@router.patch("/{die}/{config}/documents/{doc_id}")
async def patch_document(request: Request, die: str, config: str, doc_id: str):
    """Editors mark a document internal (hidden from the factory) or not, move it between Documents and Certification
    (``section``: ``"certification"`` | ``null``) and set its certification ``group`` label and ``cert_status``; ``topic`` (one of
    :data:`models.DOCUMENT_TOPICS`, or ``null`` to go back to the derived topic) files it under a topic of the Documents tab."""
    user, _production = require_editor_with_full_view(request, die, config)
    return write_document(user, die, config, doc_id, await request.json())


def write_document(user: dict, die: str, config: str, doc_id: str, body: dict, via: str = "") -> dict:
    """The save of ``patch_document``.  ``via``: who wrote it for the person (the assistant), for the audit."""
    if not isinstance(body, dict) or not any(k in body for k in ("internal", "section", "group", "cert_status", "topic", "kind", "name")):
        raise HTTPException(status_code=400, detail="name, internal, section, group, cert_status, topic or kind expected")
    new_name = _clean_file_name(body["name"]) if "name" in body else None
    if body.get("kind") not in (None, "invoice"):                                          # null takes the invoice mark off
        raise HTTPException(status_code=422, detail="kind: 'invoice' or null expected")
    if "topic" in body and body["topic"] is not None and body["topic"] not in models.DOCUMENT_TOPICS:     # null clears; "" is refused
        raise HTTPException(status_code=422, detail="topic: %s or null expected" % " | ".join(models.DOCUMENT_TOPICS))
    if "internal" in body and not isinstance(body.get("internal"), bool):
        raise HTTPException(status_code=400, detail="internal: true | false expected")
    if body.get("section") not in (None, "", *models.DOCUMENT_SECTIONS):
        raise HTTPException(status_code=422, detail="section: 'certification' or null expected")
    if body.get("cert_status") is not None and body.get("cert_status") not in models.CERT_STATUSES:
        raise HTTPException(status_code=422, detail="cert_status: %s expected" % " | ".join(models.CERT_STATUSES))
    found = {}

    def mut(d):
        for doc in d.get("documents", []):
            if doc.get("id") != doc_id:
                continue
            if new_name is not None and new_name != doc.get("name"):
                old = str(doc.get("name") or "")
                if PurePosixPath(new_name.lower()).suffix != PurePosixPath(old.lower()).suffix:
                    raise HTTPException(status_code=422, detail={"code": "extension_changed", "message": "name: the extension stays '%s' - only the name changes." % (PurePosixPath(old).suffix or "(none)")})
                doc["previous_names"] = ([*(doc.get("previous_names") or []), old])[-20:]
                doc["name"] = new_name
                found["rename"] = {"from": old, "to": new_name, "file_id": doc.get("file_id")}
            if "kind" in body:
                if body["kind"] == "invoice":
                    if models.is_certification(doc):
                        raise HTTPException(status_code=422, detail="a certification document is not an invoice")
                    doc.update(kind="invoice", internal=True, price_restricted=True)
                else:
                    doc.pop("kind", None)
                    doc.pop("price_restricted", None)
            if "internal" in body:
                if doc.get("kind") == "invoice" and body["internal"] is False:
                    raise HTTPException(status_code=422, detail="an invoice stays internal; take the invoice mark off first")
                doc["internal"] = body["internal"]
            if "topic" in body:
                if body.get("topic"):
                    doc["topic"] = body["topic"]
                else:
                    doc.pop("topic", None)
            if "section" in body:
                if body.get("section"):
                    doc.update(models.normalize_certification_fields({
                        "section": "certification",
                        "group": body["group"] if "group" in body else doc.get("group"),
                        "cert_status": body["cert_status"] if body.get("cert_status") else doc.get("cert_status")}))
                else:      # back to the normal Documents list
                    for k in ("section", "group", "cert_status"):
                        doc.pop(k, None)
            elif models.is_certification(doc):
                if "group" in body:
                    doc["group"] = models.normalize_certification_fields({"section": "certification", "group": body["group"]})["group"]
                if body.get("cert_status"):
                    doc["cert_status"] = body["cert_status"]
            elif "group" in body or body.get("cert_status"):
                raise HTTPException(status_code=422, detail="group and cert_status belong to a certification document")
            found["doc"] = doc
    with store.rename_scope(die, config):
        store.mutate_file(die, config, "documents.json", mut)
    if not found:
        raise HTTPException(status_code=404, detail="Document not found")
    if found.get("rename"):
        _sync_part_file_name(die, config, found["rename"]["file_id"], found["rename"]["to"])
    _audit(_email(user), die, config, "update", "document", doc_id,
           {**{k: body[k] for k in ("internal", "section", "group", "cert_status", "topic", "kind") if k in body}, **({"rename": {"from": found["rename"]["from"], "to": found["rename"]["to"]}} if found.get("rename") else {}), **({"via": via} if via else {})})
    if found.get("rename"):
        _touch(die, config)
    return found["doc"]


def _clean_file_name(value: Any) -> str:
    """A file name as typed: no folder, no control characters or ``<>:"|?*``, at most 180 characters, never empty."""
    name = str(value or "").replace("\\", "/").split("/")[-1]
    name = "".join(c for c in name if unicodedata.category(c) != "Cc" and c not in '<>:"|?*').strip()[:180].strip()
    if not name or name.startswith(".") or not PurePosixPath(name).suffix:
        raise HTTPException(status_code=422, detail={"code": "bad_name", "message": "name: a file name with its extension."})
    return name


def _sync_part_file_name(die: str, config: str, file_id: Any, name: str) -> None:
    """The name is copied into the part that points at the file (``drawing_files`` and ``optional_step``): the same file, the same name everywhere."""
    fid = str(file_id or "")
    if not fid:
        return

    def mut(d):
        for p in d.get("parts", []):
            if not isinstance(p, dict):
                continue
            for f in p.get("drawing_files") or []:
                if isinstance(f, dict) and str(f.get("file_id")) == fid:
                    f["name"] = name
            step = p.get("optional_step")
            if isinstance(step, dict) and str(step.get("file_id")) == fid:
                step["name"] = name
    store.mutate_file(die, config, "parts.json", mut)


def _relink_changes(parts: list, docs: list) -> list:
    """What moving the parts' stale links to their current documents would change: ``[{part_id, what, from, to}]`` (``what`` = ``drawing`` | ``model``).  A link
    is stale when its file is archived or replaced; the replacement is the newest current, factory-visible document of the part with that kind of file
    (``models.replacement_file``).  No replacement: the link is left as it is."""
    stale = models.stale_file_ids(docs)
    out: list = []
    for p in parts:
        if not isinstance(p, dict):
            continue
        pid = str(p.get("id"))
        have = {str(f.get("file_id")) for f in p.get("drawing_files") or [] if isinstance(f, dict)}
        for f in p.get("drawing_files") or []:
            if isinstance(f, dict) and str(f.get("file_id")) in stale:
                rep = models.replacement_file(pid, docs, models.file_ext(f.get("name")) or ("pdf" if f.get("kind") == "pdf" else "png"), include_internal=False)
                if rep is not None:
                    out.append({"part_id": pid, "what": "drawing", "from": f.get("name"), "to": rep.get("name"), "from_id": f.get("file_id"), "to_id": rep["file_id"], "have": str(rep["file_id"]) in have})
        step = p.get("optional_step")
        if isinstance(step, dict) and str(step.get("file_id")) in stale:
            rep = models.replacement_file(pid, docs, "step", include_internal=False)
            if rep is not None:
                out.append({"part_id": pid, "what": "model", "from": step.get("name") or step.get("file_id"), "to": rep.get("name"), "from_id": step.get("file_id"), "to_id": rep["file_id"], "have": False})
    return out


def _relink_parts(die: str, config: str, apply: bool = True) -> list:
    """Move the stale links of the parts (a drawing, the model) to the current replacement documents (owner 2026-12-02: after the old files are archived the
    preview must show the new ones).  For a RELEASED file this moves the part's pointer only (``store.relink_scope``): the file, its bytes and its document row stay
    and the revisions keep the file ids they released.  Returns what was (or would be) changed."""
    docs = (store.load_file(die, config, "documents.json") or {}).get("documents", [])
    changes = _relink_changes((store.load_file(die, config, "parts.json") or {}).get("parts", []), docs)
    if not (apply and changes):
        return changes
    by = {(c["part_id"], c["what"], c["from_id"]): c for c in changes}

    def mut(d):
        for p in d.get("parts", []):
            if not isinstance(p, dict):
                continue
            pid = str(p.get("id"))
            files = []
            for f in p.get("drawing_files") or []:
                c = by.get((pid, "drawing", f.get("file_id"))) if isinstance(f, dict) else None
                if c is None:
                    files.append(f)
                elif not c["have"] and c["to_id"] not in {x.get("file_id") for x in files}:
                    files.append({**f, "file_id": c["to_id"], "name": c["to"], "kind": models.link_kind(c["to"], f.get("kind"))})
                # else: the replacement is already linked - the stale link just goes
            p["drawing_files"] = files
            step = p.get("optional_step")
            c = by.get((pid, "model", step.get("file_id"))) if isinstance(step, dict) else None
            if c is not None:
                p["optional_step"] = {"file_id": c["to_id"], "name": c["to"]}
    with store.relink_scope(die, config):
        store.mutate_file(die, config, "parts.json", mut)
    return changes


@router.post("/{die}/{config}/parts/relink")
async def relink_parts(request: Request, die: str, config: str):
    """Editors: move the drawing / model links of the parts that point at archived or replaced files to the part's current documents.  A dry run unless
    ``{"apply": true}``.  Nothing is deleted; the old files stay in the Archive."""
    user, _production = require_editor_with_full_view(request, die, config)
    try:
        body = await request.json()
    except ValueError:
        body = {}
    apply = isinstance(body, dict) and body.get("apply") is True
    changes = _relink_parts(die, config, apply)
    if apply and changes:
        _audit(_email(user), die, config, "update", "parts", "relink", {"changes": [{k: c[k] for k in ("part_id", "what", "from", "to")} for c in changes]})
        _touch(die, config)
    return {"applied": bool(apply and changes), "count": len(changes), "changes": [{k: c[k] for k in ("part_id", "what", "from", "to")} for c in changes]}


_ARCHIVE_CLASS = {"pdf": "pdf", "step": "3d", "stp": "3d", "dxf": "dxf"}


@router.post("/{die}/{config}/documents/archive-replaced")
async def archive_replaced_documents(request: Request, die: str, config: str):
    """One-off clean-up for editors (owner 2026-12-02): every INTERNAL file of a part that a current, factory-visible file of the same part and the same kind of file
    (pdf / 3d = step, stp / dxf) replaces goes to the Archive.  Body ``{"apply": true}`` does it; without it (the default) it only lists what it would do.  Internal
    documents with no replacement, invoices, order papers, certification files and assembly-step pictures are never touched.  Nothing is deleted."""
    user, _production = require_editor_with_full_view(request, die, config)
    try:
        body = await request.json()
    except ValueError:
        body = {}
    apply = isinstance(body, dict) and body.get("apply") is True
    docs = [d for d in (store.load_file(die, config, "documents.json") or {}).get("documents", []) if isinstance(d, dict)]

    def klass(d: dict) -> Optional[str]:
        return _ARCHIVE_CLASS.get(PurePosixPath(str(d.get("name") or "").lower()).suffix.lstrip("."))

    plan: list = []
    for d in docs:
        if (not d.get("internal") or not d.get("part_id") or d.get("step_id") or d.get("kind") or d.get("order_id") or models.is_certification(d)
                or models.is_stale_doc(d) or klass(d) is None):
            continue
        keep = [c for c in docs if c is not d and c.get("part_id") == d.get("part_id") and not c.get("internal") and not c.get("step_id")
                and not models.is_stale_doc(c) and klass(c) == klass(d)]
        if keep:
            plan.append({"doc_id": d.get("id"), "part_id": d.get("part_id"), "name": d.get("name"), "replaced_by": keep[-1].get("name")})
    if apply and plan:
        by = {p["doc_id"]: p for p in plan}

        def mut(data):
            for doc in data.get("documents", []):
                p = by.get(doc.get("id"))
                if p:
                    doc.update(archived=True, archived_at=_now(), archived_by=_email(user), archive_reason=("older file, replaced by %s" % p["replaced_by"])[:300])
        store.mutate_file(die, config, "documents.json", mut)
        for p in plan:
            _audit(_email(user), die, config, "update", "document", str(p["doc_id"]), {"archived": True, "reason": "older file, replaced by %s" % p["replaced_by"]})
        relinked = _relink_parts(die, config)                   # a part that pointed at an archived file now points at its replacement
        if relinked:
            _audit(_email(user), die, config, "update", "parts", "relink", {"changes": [{k: c[k] for k in ("part_id", "what", "from", "to")} for c in relinked]})
        _touch(die, config)
    return {"applied": bool(apply and plan), "count": len(plan), "documents": plan}


@router.post("/{die}/{config}/documents/{doc_id}/archive")
async def archive_document(request: Request, die: str, config: str, doc_id: str):
    """Take a wrongly uploaded document out of the lists (owner 2026-11-30: a trial invoice could not be removed).  Nothing is deleted: the row stays with ``archived``,
    the reason, who and when, the file stays on disk, the audit says it.  Body ``{"reason": "..."}`` (required).  Editors and the holder of the orders-and-prices right
    (the same people who may read an invoice); a released file stays protected by the store's own rule.  ``{"restore": true}`` brings it back."""
    user, production = require_member_with_full_view(request, die, config)
    if not (access.can_edit(user["email"], production, access.is_admin(user)) or access.can_edit_costs(user, production)):
        raise HTTPException(status_code=403, detail={"code": "editor_required", "message": "Archiving a document needs editor access or the orders and prices right."})
    body = await request.json()
    return write_document_archive(user, production, die, config, doc_id, body if isinstance(body, dict) else {})


def write_document_archive(user: dict, production: dict, die: str, config: str, doc_id: str, body: dict, via: str = "") -> dict:
    """The save of ``archive_document``.  ``via``: who wrote it for the person (the assistant), for the audit."""
    restore = body.get("restore") is True
    reason = str(body.get("reason") or "").strip()[:300]
    if not restore and len(reason) < 3:
        raise HTTPException(status_code=422, detail="reason: say why the document is archived (3 characters or more)")
    found: dict = {}

    def mut(d):
        for doc in d.get("documents", []):
            if doc.get("id") != doc_id:
                continue
            if doc.get("kind") == "invoice" and not access.can_edit_costs(user, production):
                raise HTTPException(status_code=403, detail={"code": "order_right_required", "message": "An invoice is archived by those who may read it."})
            if restore:
                file_retention.refuse_restore(doc)
                for k in ("archived", "archived_at", "archived_by", "archive_reason"):
                    doc.pop(k, None)
            else:
                doc.update(archived=True, archived_at=_now(), archived_by=_email(user), archive_reason=reason)
            found["doc"] = dict(doc)
    store.mutate_file(die, config, "documents.json", mut)
    if not found:
        raise HTTPException(status_code=404, detail="Document not found")
    _audit(_email(user), die, config, "update", "document", doc_id, {"archived": not restore, "reason": reason, **({"via": via} if via else {})})
    if not restore:
        relinked = _relink_parts(die, config)                   # a part that pointed at this file now points at its current replacement document
        if relinked:
            _audit(_email(user), die, config, "update", "parts", "relink", {"changes": [{k: c[k] for k in ("part_id", "what", "from", "to")} for c in relinked]})
    _touch(die, config)
    return found["doc"]


#: What a member may upload, per file and per production (the shape of the project documents, development/documents.py).  A
#: bench video is about 80 MB, so a production holds about sixty of them.  Staff get a larger file and no production quota, and
#: their files do not use up the members' quota: our videos must not stop the factory from sending a photo.
UPLOAD_MEMBER_FILE_MAX_BYTES = 200 * 1024 * 1024
UPLOAD_MEMBER_PRODUCTION_MAX_BYTES = 5 * 1024 * 1024 * 1024
UPLOAD_STAFF_FILE_MAX_BYTES = 2 * 1024 * 1024 * 1024
_UPLOAD_CHUNK = 1024 * 1024
#: The file types a member may upload, by extension.  Wide on purpose (owner 2026-10-17: the factory sends photos, test reports,
#: anything it needs); what stays out is what a browser or a computer would run: pages, scripts, programs, SVG.
UPLOAD_EXTENSIONS = frozenset((
    # documents, tables, measurements
    "pdf doc docx odt rtf txt md xls xlsx xlsm xlsb ods csv tsv ppt pptx odp json xml yaml yml log dat mat tdms lvm wfm isf h5 "
    # pictures
    "jpg jpeg png gif webp bmp tif tiff heic heif avif "
    # video and sound
    "mp4 m4v mov webm avi mkv wmv mpg mpeg 3gp mts m2ts wav mp3 m4a "
    # CAD
    "step stp iges igs stl dxf dwg sat x_t x_b f3d f3z fcstd sldprt sldasm slddrw ipt iam prt asm catpart catproduct 3mf obj glb gltf "
    # electronics: KiCad, other PCB tools, Gerber, drill, pick and place
    "kicad_pro kicad_pcb kicad_sch kicad_sym kicad_mod kicad_dru kicad_prl pcbdoc schdoc brd sch net ipc "
    "gbr ger gtl gbl gts gbs gto gbo gtp gbp gko gm1 gm2 g1 g2 g3 g4 drl xln exc pos cpl bom "
    # archives
    "zip 7z rar tar gz tgz bz2 xz"
).split())


def _is_upload_staff(user: dict) -> bool:
    return str(user.get("role") or "") in ("admin", "engineer")


def _member_upload_bytes(die: str, config: str) -> int:
    """The bytes of this production's files that count against the members' quota: every file except a document staff uploaded."""
    staff_files, roles = set(), {}
    for row in (store.load_file(die, config, "documents.json") or {}).get("documents", []):
        email = str(row.get("uploader_email") or "").strip().lower()
        if email not in roles:
            roles[email] = str((users.get_user(email) or {}).get("role") or "") if email else ""
        if roles[email] in ("admin", "engineer"):
            staff_files.add(row.get("file_id"))
    total = 0
    for path in store.file_dir(die, config).iterdir():
        if path.name not in staff_files and path.is_file():
            total += path.stat().st_size
    return total


def _check_upload_length(request: Request, user: dict, limit: int = 0) -> None:
    """Refuse a body that is too large by its own account, before it is parsed into a temporary file (``limit``: the route's own)."""
    try:
        declared = int(request.headers.get("content-length") or 0)
    except ValueError:
        declared = 0
    limit = limit or (UPLOAD_STAFF_FILE_MAX_BYTES if _is_upload_staff(user) else UPLOAD_MEMBER_FILE_MAX_BYTES)
    if declared > limit + 2 * _UPLOAD_CHUNK:
        raise HTTPException(status_code=413, detail="The file is larger than %d MB" % (limit // (1024 * 1024)))


async def _store_upload(user: dict, die: str, config: str, uploaded: Any) -> str:
    """Stream one uploaded file to the production's files, within the caller's limits; returns its file id."""
    limit = UPLOAD_STAFF_FILE_MAX_BYTES
    if not _is_upload_staff(user):
        if PurePosixPath(str(uploaded.filename or "").replace(chr(92), "/")).suffix[1:].lower() not in UPLOAD_EXTENSIONS:
            raise HTTPException(status_code=415, detail="This file type is not accepted. Send documents, tables, pictures, "
                                                        "videos, CAD or PCB files, or a zip of them.")
        used = await run_in_threadpool(_member_upload_bytes, die, config)
        if used >= UPLOAD_MEMBER_PRODUCTION_MAX_BYTES:
            raise HTTPException(status_code=413, detail="The production's file storage is full")
        limit = min(UPLOAD_MEMBER_FILE_MAX_BYTES, UPLOAD_MEMBER_PRODUCTION_MAX_BYTES - used)
    file_id = secrets.token_urlsafe(16)

    def chunks():
        while True:
            block = uploaded.file.read(_UPLOAD_CHUNK)
            if not block:
                return
            yield block

    try:
        await run_in_threadpool(store.save_uploaded_stream, die, config, file_id, chunks(), limit)
    except ValueError as exc:
        if str(exc) == "too_large":
            raise HTTPException(status_code=413, detail="The file is larger than the allowed %d MB" % (limit // (1024 * 1024)))
        if str(exc) == "empty":
            raise HTTPException(status_code=400, detail="Empty file")
        raise HTTPException(status_code=400, detail="Invalid upload")
    return file_id


@router.post("/{die}/{config}/documents")
async def upload_document(request: Request, die: str, config: str):
    # every member may upload (owner 2026-10-17: the factory sends photos, test reports, anything it needs;
    # we sort the documents out ourselves).  Design data (parts / BOM / process) stays editor-only.
    user, _production = require_member_with_full_view(request, die, config)
    _check_upload_length(request, user)
    form = await request.form()
    uploaded = form.get("file")
    if uploaded is None or isinstance(uploaded, str):
        raise HTTPException(status_code=400, detail="No file uploaded")
    part_id = form.get("part_id")
    if part_id and not isinstance(part_id, str):
        part_id = str(part_id)
    sc = scope.for_request(user, _production, die, config)
    if sc is not None and (not sc.has_part(part_id) or form.get("step_id") or form.get("section") or form.get("kind")):
        raise scope.not_found()                             # a category-scoped supplier uploads to one of his parts, nothing else
    step_id = form.get("step_id")
    step_id = str(step_id).strip()[:40] if step_id else None
    if step_id and not all(c.isalnum() or c in "-_" for c in step_id):
        raise HTTPException(status_code=422, detail="bad step id")
    raw = {"step_id": step_id}
    section = str(form.get("section") or "").strip().lower()
    if section:
        if section not in models.DOCUMENT_SECTIONS:
            raise HTTPException(status_code=422, detail="section: 'certification' expected")
        # certification drafts are staff work: owner / engineer / admin only, internal unless said otherwise
        if not access.can_edit(user["email"], _production, access.is_admin(user)):
            raise HTTPException(status_code=403, detail="Editor access required.")
        cert_status = str(form.get("cert_status") or "draft").strip().lower()
        if cert_status not in models.CERT_STATUSES:
            raise HTTPException(status_code=422, detail="cert_status: %s expected" % " | ".join(models.CERT_STATUSES))
        internal = str(form.get("internal") or "true").strip().lower() not in ("0", "false", "no", "off")
        raw.update(section=section, group=str(form.get("group") or ""), cert_status=cert_status, internal=internal)
    kind = str(form.get("kind") or "").strip().lower()
    if kind and (kind != "invoice" or section):
        raise HTTPException(status_code=422, detail="kind: 'invoice' expected (not with a certification section)")
    # stored only after every check above: a refused request leaves no file that nothing refers to
    file_id = await _store_upload(user, die, config, uploaded)
    doc = models.normalize_document(raw, file_id, _email(user), str(uploaded.filename or "unnamed"),
                                    part_id if part_id else None)
    if kind:
        # a factory invoice (owner 2026-11-30): ours and about money - internal (hidden from the factory and project viewers on every
        # read path) and price-restricted; only who passes can_edit_costs reads it or its proposal (production/invoice.py)
        doc.update(kind="invoice", internal=True, price_restricted=True)
    store.mutate_file(die, config, "documents.json", lambda d: d.setdefault("documents", []).append(doc))
    _touch(die, config)
    _audit(_email(user), die, config, "create", "document", doc["id"], {"doc": doc})
    return doc


def _authorized_file(request: Request, die: str, config: str, file_id: str):
    """The caller and the stored path of one production file, after the SAME checks for every way of reading it (download, 3-D view):
    a member (the factory with its NDA), an admin, or a project viewer (only the files of visible documents, and only with the NDA);
    an internal document stays hidden from the factory.  404 for anything else."""
    user, production, _role, viewer = access.require_reader(request, die, config)
    if viewer is not None:
        # a project viewer: only the files of visible documents and of customer-visible threads, and only with the NDA
        if not store.valid_file_id(file_id) or file_id not in project_link.viewer_file_ids(die, config):
            raise HTTPException(status_code=404, detail="File not found")
        denial = access.viewer_download_denial(request)
        if denial is not None:
            raise HTTPException(status_code=403, detail=denial, headers={"code": "nda_required"})
    elif not _file_download_allowed(file_id, die, config, user, production):
        raise HTTPException(status_code=404, detail="File not found")
    path = store.read_uploaded_file(die, config, file_id)
    if path is None:
        for d in (store.load_file(die, config, "documents.json") or {}).get("documents", []):
            if isinstance(d, dict) and d.get("file_id") == file_id:
                file_retention.refuse_removed(d)            # an old version removed by the retention rule: said plainly, not "not found"
        raise HTTPException(status_code=404, detail="File not found")
    return user, production, path


def _trace_file_read(request: Request, user: dict, die: str, config: str, file_id: str, name: str, data: bytes,
                     kind: str = "production_file", extra: Optional[dict] = None) -> None:
    """Log one read of a production file in the traced model3d download log (who, company, NDA basis, sha256, IP) and in the production
    audit.  A log that cannot be written refuses the read (503), exactly as for a download."""
    import datetime
    from motor_ai_sim import model3d as M
    # the download log names the account by its e-mail: the production identity carries it as `email`, model3d reads `id`
    ident = {**user, "id": _email(user) or str(user.get("id") or "")}
    rec = users.get_user(ident["id"]) or {}
    basis = M.nda_basis(ident, rec)
    who_for = M.recipient_of(ident, rec, basis)
    now = datetime.datetime.now(datetime.timezone.utc)
    try:
        from motor_ai_sim.client_ip import from_request
        ip = from_request(request)
    except Exception:                                       # noqa: BLE001
        ip = "?"
    try:
        M.log_download(dict(download_id=M.new_download_id(now), user=ident["id"], email=who_for["email"],
                            name=M.customer_name(ident, rec), role=user.get("role"), company=who_for["company"],
                            nda=basis["type"] != "internal", nda_basis=basis, die=die, config=config,
                            motor_id="%s/%s" % (die, config), kind=kind, file=name, source_file=file_id,
                            sha256=M.sha256_bytes(data), bytes=len(data), ip=ip,
                            user_agent=request.headers.get("user-agent", "")[:300], **(extra or {})))
    except OSError as ex:
        log.error("production: download log not writable (%s) - read refused", ex)
        raise HTTPException(status_code=503, detail="Download log unavailable; try again later.")
    _audit(_email(user), die, config, "download" if kind in ("production_file", "order_package") else "view", "document", file_id, {"file": name})


def _superseded_document(die: str, config: str, file_id: str) -> Optional[dict]:
    return next((d for d in (store.load_file(die, config, "documents.json").get("documents") or [])
                 if isinstance(d, dict) and d.get("file_id") == file_id and models.is_superseded(d)), None)


def _superseded_warning(request: Request, doc: dict):
    """409 for the app (JSON, code ``file.superseded``: the UI asks the person and repeats with ``?confirm=1``) and a small bilingual page
    for a browser that opened the link itself."""
    import html as _html
    from motor_ai_sim.api_errors import ApiError
    by = doc.get("superseded_by") if isinstance(doc.get("superseded_by"), dict) else {}
    name, new, rev = str(doc.get("name") or ""), str(by.get("name") or ""), str(by.get("revision") or "")
    msg = ("'%s' is SUPERSEDED%s%s. Parts must not be made to a superseded drawing. Download it only to look at it."
           % (name, (" by '%s'" % new) if new else "", (" (revision %s)" % rev) if rev else ""))
    if "text/html" in (request.headers.get("accept") or ""):
        e = _html.escape
        body = ("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
                "<title>Superseded file / 已作废的文件</title><body style='font-family:sans-serif;max-width:640px;margin:3em auto;padding:0 1em'>"
                "<h2 style='color:#b45309'>SUPERSEDED / 已作废</h2><p><b>%s</b> is superseded%s%s.<br>Parts must not be made to a superseded drawing.</p>"
                "<p><b>%s</b> 已作废%s%s。<br>不得按已作废的图纸制造零件。</p>"
                "<p><a href='?confirm=1'>Download anyway (to look only) / 仍然下载（仅供查看）</a></p></body>"
                % (e(name), (" by <b>%s</b>" % e(new)) if new else "", (" (revision %s)" % e(rev)) if rev else "",
                   e(name), ("，由 <b>%s</b> 取代" % e(new)) if new else "", ("（版本 %s）" % e(rev)) if rev else ""))
        return Response(content=body, status_code=409, media_type="text/html; charset=utf-8", headers={"Cache-Control": "no-store"})
    raise ApiError(409, "file.superseded", msg, {"file": name, "replaced_by": new, "revision": rev})


@router.get("/{die}/{config}/files/{file_id}")
def download_file(request: Request, die: str, config: str, file_id: str):
    """Download one production file.  Logged in the SAME traced download log as the full 3-D / STEP files
    (model3d.log_download: who, company, NDA basis, sha256, IP) plus the production audit."""
    from motor_ai_sim import model3d as M
    user, _production, path = _authorized_file(request, die, config, file_id)
    old = _superseded_document(die, config, file_id)
    sc = scope.for_request(user, _production, die, config)
    if old is not None and sc is not None:
        by = old.get("superseded_by") if isinstance(old.get("superseded_by"), dict) else {}
        if not sc.has_file(by.get("file_id")):                          # the replacement is not his: no name, no id
            old = {k: v for k, v in old.items() if k != "superseded_by"}
    if old is not None and request.query_params.get("confirm") != "1":
        return _superseded_warning(request, old)                    # a superseded file is never handed out without a warning first
    data = path.read_bytes()
    name = _original_name(die, config, file_id) or file_id
    _trace_file_read(request, user, die, config, file_id, name, data)
    safe = M.ascii_text(name, 120).replace('"', "") or file_id
    from urllib.parse import quote
    return Response(content=data, media_type="application/octet-stream",
                    headers={"Content-Disposition": "attachment; filename=\"%s\"; filename*=UTF-8''%s" % (safe, quote(name)),
                             "Cache-Control": "no-store"})


@router.get("/{die}/{config}/files/{file_id}/model.glb")
async def step_file_view(request: Request, die: str, config: str, file_id: str):
    """The 3-D view of a STEP file of this production (owner 2026-11-12: tooling parts are shown, not only linked).

    The STEP is converted to GLB once (production/step_glb.py) and the result is cached in ``viewcache/`` next to the files.  The
    caller needs exactly what the STEP download needs (``_authorized_file``), the read is traced like a download, and nothing is
    served without a signed-in account.  A file that is not a STEP is refused (422)."""
    from motor_ai_sim.production import step_glb
    user, _production, path = _authorized_file(request, die, config, file_id)
    if path.stat().st_size > step_glb.MAX_STEP_BYTES:
        raise HTTPException(status_code=413, detail="This STEP file is too large for the 3-D view; download it instead.")
    with path.open("rb") as fh:
        head = fh.read(64)
    if not step_glb.looks_like_step(head):
        raise HTTPException(status_code=422, detail="This file is not a STEP file.")
    name = _original_name(die, config, file_id) or file_id
    await run_in_threadpool(_trace_file_read, request, user, die, config, file_id, name, path.read_bytes(), "production_step_view")
    cache_dir = store.path_for(die, config) / "viewcache"
    try:
        return await run_in_threadpool(functools.partial(step_glb.view_response, request, path, file_id, cache_dir, labels=False))
    except step_glb.StepConversionError as ex:
        raise HTTPException(status_code=ex.status, detail=ex.detail)


#: file kinds the part-files view knows, by extension (anything else stays a plain document in the Documents tab)
_VIEW_KIND = {".pdf": "pdf", ".png": "image", ".jpg": "image", ".jpeg": "image", ".webp": "image", ".gif": "image",
              ".step": "step", ".stp": "step"}
_VIEW_ORDER = {"pdf": 0, "image": 1, "step": 2}


def _part_files(die: str, config: str, user: dict, production: dict, list_name: str) -> list[dict]:
    """The drawings (PDF, picture) and the STEP of every part of one BOM list, for the caller: the part's own ``drawing_files`` and
    ``optional_step`` plus the documents tagged with the part, each file once, the superseded ones left out, and only what the caller
    may download (an internal document is hidden from the factory) and what is on disk."""
    bom_rows = (store.load_file(die, config, _bom_file(list_name)) or {}).get("rows", [])
    parts = {str(p.get("id")): p for p in (store.load_file(die, config, "parts.json") or {}).get("parts", []) if isinstance(p, dict)}
    docs = [d for d in (store.load_file(die, config, "documents.json") or {}).get("documents", []) if isinstance(d, dict)]
    blocked = set() if _sees_internal(user, production) else _internal_file_ids(die, config)
    sup_ids = models.stale_file_ids(docs)                  # archived or replaced: not a current file
    out: list[dict] = []
    for row in bom_rows:
        pid = str(row.get("part_id") or "")
        part = parts.get(pid)
        if part is None or any(o["part_id"] == pid for o in out):
            continue
        found: dict[str, dict] = {}

        def add(file_id: Any, name: Any, forced: Optional[str] = None) -> None:
            fid = str(file_id or "")
            if not fid or fid in found or fid in sup_ids or not _file_download_allowed(fid, die, config, user, production, blocked):
                return
            nm = str(name or _original_name(die, config, fid) or "")
            if models.is_superseded({"name": nm}):
                return
            kind = forced or _VIEW_KIND.get(PurePosixPath(nm.lower()).suffix)
            if kind is None or store.read_uploaded_file(die, config, fid) is None:
                return
            found[fid] = {"file_id": fid, "name": nm or fid, "kind": kind}

        rpart = models.resolve_part_files(part, docs, sup_ids, _sees_internal(user, production))       # one source: the part's own link, else its current document
        for d in (rpart.get("drawing_files") or []):
            if isinstance(d, dict) and not d.get("stale"):      # the part's current drawings (archived / replaced ones are stale)
                add(d.get("file_id"), d.get("name"), "pdf" if d.get("kind") == "pdf" else None)
        step = rpart.get("optional_step")
        if isinstance(step, dict) and not step.get("stale"):
            add(step.get("file_id"), step.get("name"), "step")
        for d in docs:
            if str(d.get("part_id") or "") == pid and not d.get("step_id"):
                add(d.get("file_id"), d.get("name") or d.get("filename"))
        # the same drawing can be stored twice (the part and a document row): keep the first of each kind and name
        seen_names: set = set()
        files = []
        for f in sorted(found.values(), key=lambda f: _VIEW_ORDER[f["kind"]]):
            key = (f["kind"], f["name"])
            if key not in seen_names:
                seen_names.add(key)
                files.append(f)
        out.append({"part_id": pid, "files": files})
    return out


@router.get("/{die}/{config}/part_files")
def get_part_files(request: Request, die: str, config: str):
    """Per part of the BOM list (``?list=tooling`` for the tooling order list): its drawings and STEP file, ready for the viewer
    (owner 2026-11-12: the Tooling tab shows them).  A STEP opens in 3-D at ``files/<file_id>/model.glb``."""
    user, production = access.require_member_with_full_view(request, die, config)
    out = _part_files(die, config, user, production, _list_name(request))
    sc = scope.for_request(user, production, die, config)
    return {"parts": out if sc is None else sc.rows(out)}


def _original_name(die: str, config: str, file_id: str) -> Optional[str]:
    """The uploader's file name of a document or a message attachment (None when unknown)."""
    for d in (store.load_file(die, config, "documents.json") or {}).get("documents", []):
        if d.get("file_id") == file_id or d.get("id") == file_id:
            return d.get("name") or d.get("filename")
    for t in (store.load_file(die, config, "threads.json") or {}).get("threads", []):
        for m in t.get("messages", []):
            for a in m.get("attachments", []) or []:
                if a.get("file_id") == file_id:
                    return a.get("name")
    return None


class _Utf8ZipInfo(zipfile.ZipInfo):
    """Force the UTF-8 language flag for every member, including ASCII names."""
    def _encodeFilenameFlags(self):
        return self.filename.encode("utf-8"), self.flag_bits | 0x800


class _TempFileStreamingResponse(StreamingResponse):
    """Ensure staged archives are removed even if ASGI send fails before iteration."""
    def __init__(self, *args, archive_path: Path, archive_iterator, **kwargs):
        super().__init__(*args, **kwargs)
        self.archive_path = archive_path
        self.archive_iterator = archive_iterator

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            try:
                self.archive_iterator.close()
            except (OSError, RuntimeError):
                pass
            iterator = getattr(self, "body_iterator", None)
            close = getattr(iterator, "aclose", None)
            if close is not None:
                try:
                    await close()
                except RuntimeError:
                    # The task group may still be unwinding the iterator after a send failure.
                    pass
            try:
                self.archive_path.unlink(missing_ok=True)
            except OSError:
                log.warning("production: could not remove staged archive %s", self.archive_path)


MAX_PRODUCTION_ZIP_BYTES = 256 * 1024 * 1024
MAX_PRODUCTION_ZIP_FILES = 5000


def _zip_component(value: str, fallback: str = "document", max_bytes: int = 180) -> str:
    """Make a readable ZIP component that cannot escape its folder."""
    value = str(value or "").replace("\\", "/").split("/")[-1]
    value = "".join(c for c in value if unicodedata.category(c) != "Cc" and c not in '<>:"|?*')
    value = value.strip(" .")
    stem = value.split(".", 1)[0].rstrip(" ").casefold()
    if stem in {"con", "prn", "aux", "nul", *("com%d" % n for n in range(1, 10)), *("lpt%d" % n for n in range(1, 10))}:
        value = "_" + value
    if not value:
        return fallback
    stem, ext = os.path.splitext(value)
    ext_bytes = ext.encode("utf-8")
    if len(ext_bytes) >= max_bytes:
        # Keep a useful suffix even for malformed names with a huge extension.
        ext = ext[:max_bytes // 2]
        while len(ext.encode("utf-8")) > max_bytes // 2:
            ext = ext[:-1]
        stem = ""
    stem_budget = max(0, max_bytes - len(ext.encode("utf-8")))
    encoded = stem.encode("utf-8")[:stem_budget]
    while True:
        try:
            stem = encoded.decode("utf-8")
            break
        except UnicodeDecodeError:
            encoded = encoded[:-1]
    return (stem + ext) or fallback


def _unique_zip_name(folder: str, name: str, used: set[str]) -> str:
    base = _zip_component(name)
    path = "%s/%s" % (folder, base)
    if path.casefold() not in used:
        used.add(path.casefold())
        return path
    idx = 2
    while True:
        suffix = " (%d)" % idx
        base = _zip_component(name, max_bytes=180 - len(suffix.encode("utf-8")))
        stem, ext = os.path.splitext(base)
        path = "%s/%s%s%s" % (folder, stem or base, suffix, ext)
        if path.casefold() not in used:
            break
        idx += 1
    used.add(path.casefold())
    return path


class _NoProcess(Exception):
    """The ZIP of a category-scoped supplier carries no process document."""


def _archive_candidates(die: str, config: str, user: dict, production: dict) -> list[dict]:
    """Resolve only files reachable from the module's existing downloadable views.  A category-scoped supplier: the rows are filtered
    to his BEFORE a file's name is chosen (a name can come from a hidden row)."""
    sc = scope.for_request(user, production, die, config)
    can_see_internal = _sees_internal(user, production)
    blocked_file_ids = set() if can_see_internal else _internal_file_ids(die, config)
    candidates: dict[str, dict] = {}

    def add(file_id: Any, name: Any, folder: str) -> None:
        file_id = str(file_id or "")
        if not _file_download_allowed(file_id, die, config, user, production, blocked_file_ids):
            return
        # The same uploaded file can be referenced in a document row and a part drawing.
        if file_id not in candidates:
            candidates[file_id] = {"file_id": file_id, "name": str(name or file_id), "folder": folder}

    docs = (store.load_file(die, config, "documents.json") or {}).get("documents", [])
    superseded_ids = models.stale_file_ids(docs)      # a replaced or archived file is not bundled
    blocked_file_ids = blocked_file_ids | superseded_ids
    for doc in docs:
        if isinstance(doc, dict) and (sc is None or sc.doc_visible(doc)):
            name = doc.get("name") or doc.get("filename") or _original_name(die, config, str(doc.get("file_id") or ""))
            folder = "process" if doc.get("step_id") else ("parts-BOM" if doc.get("part_id") else "documents")
            add(doc.get("file_id"), name, folder)

    for thread in (store.load_file(die, config, "threads.json") or {}).get("threads", []):
        if not isinstance(thread, dict) or (sc is not None and not sc.his_thread(thread)) or not scope.order_thread_visible(user, production, thread):
            continue
        for message in thread.get("messages", []) or []:
            if not isinstance(message, dict):
                continue
            for attachment in message.get("attachments", []) or []:
                if isinstance(attachment, dict):
                    add(attachment.get("file_id"), attachment.get("name"), "documents")

    parts = (store.load_file(die, config, "parts.json") or {}).get("parts", [])
    for part in parts:
        if not isinstance(part, dict) or (sc is not None and not sc.has_part(part.get("id"))):
            continue
        part_name_value = part.get("name")
        part_name = (str(part_name_value.get("en") or part_name_value.get("zh") or "")
                     if isinstance(part_name_value, dict) else str(part_name_value or ""))
        rpart = models.resolve_part_files(part, docs, superseded_ids, can_see_internal)
        for index, drawing in enumerate(rpart.get("drawing_files", []) or [], 1):
            if isinstance(drawing, dict) and not drawing.get("stale"):
                suffix = ".pdf" if drawing.get("kind") == "pdf" else ".png"
                fallback = "%s drawing %d%s" % (_zip_component(part_name, "Part"), index, suffix)
                add(drawing.get("file_id"), drawing.get("name") or fallback, "drawings")
        optional = rpart.get("optional_step")
        if isinstance(optional, dict) and not optional.get("stale"):
            add(optional.get("file_id"), optional.get("name") or "%s optional step.step" % _zip_component(part_name, "Part"), "drawings")
    return list(candidates.values())


@router.get("/{die}/{config}/documents.zip")
def download_documents_zip(request: Request, die: str, config: str, lang: str = "en"):
    """Download all production files visible to this caller in one streamed ZIP.

    The process PDF follows the requested page language; HTML is used only when
    the PDF renderer or its CJK font is unavailable and the manifest says so.
    Costs JSON is not a downloadable file today; internal document rows remain hidden
    from OEM members independently of the shared-cost setting.
    """
    if lang not in ("en", "zh", "zh-CN"):
        raise HTTPException(status_code=422, detail="lang must be 'en' or 'zh'")
    lang = "zh" if lang in ("zh", "zh-CN") else "en"
    user, production = require_member_with_full_view(request, die, config)
    revision = str(production.get("current_revision") or "1.0")
    candidates = _archive_candidates(die, config, user, production)
    include_process = not scope.is_scoped(user, production)      # a category-scoped supplier: his parts' files only, no process document
    resolved: list[dict] = []
    missing: list[str] = []
    missing_seen: set[str] = set()
    total_source_bytes = 0
    for candidate in candidates:
        try:
            path = store.read_uploaded_file(die, config, candidate["file_id"])
            size = path.stat().st_size if path is not None else None
        except OSError:
            path, size = None, None
        if path is None or size is None:
            missing_name = candidate["folder"] + "/" + _zip_component(candidate["name"])
            if missing_name not in missing_seen:
                missing.append(missing_name)
                missing_seen.add(missing_name)
            continue
        total_source_bytes += size
        resolved.append({**candidate, "path": path, "size": size})

    if total_source_bytes > MAX_PRODUCTION_ZIP_BYTES:
        raise HTTPException(status_code=413, detail="Production documents exceed the 256 MiB ZIP limit.")
    # Two generated entries are always present: one process document and MANIFEST.txt.
    if len(resolved) + 2 > MAX_PRODUCTION_ZIP_FILES:
        raise HTTPException(status_code=413, detail="Production ZIP exceeds the %d entry limit." % MAX_PRODUCTION_ZIP_FILES)

    fd, temp_name = tempfile.mkstemp(prefix="production-documents-", suffix=".zip")
    os.close(fd)
    temp_path = Path(temp_name)
    generated_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
    used: set[str] = set()
    manifest_rows: list[str] = []
    written_count = 0
    archive_bytes = 0
    try:
        process_html = b""
        process_payload_path: Optional[Path] = None
        process_payload_size, process_payload_is_pdf, process_entry_name = 0, False, ""
        process_fallback_note = ""
        if include_process:
            prod, parts, steps, _sections, process_html_text = _process_document_context(die, config, lang)
            process_html = process_html_text.encode("utf-8")
        from motor_ai_sim.production import process_pdf as PDF
        with tempfile.TemporaryDirectory(prefix="production-process-zip-") as work_dir:
            process_payload_path = Path(work_dir) / "process.pdf" if include_process else None
            try:
                if not include_process:
                    raise _NoProcess()
                images = _process_step_images(die, config, user, production, parts, steps)
                PDF.render_process_pdf(process_html_text, process_payload_path, step_images=images, lang=lang)
                process_payload_size = process_payload_path.stat().st_size
                process_entry_name = "%s_%s_process_%s.pdf" % (die, config, lang)
                process_payload_is_pdf = True
            except _NoProcess:
                pass
            except PDF.ProcessPdfUnavailable as exc:
                process_payload_path = None
                process_payload_size = len(process_html)
                process_entry_name = "%s_%s_process_%s.html" % (die, config, lang)
                process_payload_is_pdf = False
                process_fallback_note = "Process PDF renderer or CJK font unavailable; HTML included instead."
            except PDF.ProcessPdfLimitError as exc:
                raise HTTPException(status_code=413, detail=str(exc)) from exc
            except PDF.ProcessPdfRenderError as exc:
                raise HTTPException(status_code=500, detail=str(exc)) from exc
            total_source_bytes += process_payload_size
            if total_source_bytes > MAX_PRODUCTION_ZIP_BYTES:
                raise HTTPException(status_code=413, detail="Production documents exceed the 256 MiB ZIP limit.")

            with zipfile.ZipFile(temp_path, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as zf:
                for item in resolved:
                    archive_name = _unique_zip_name(item["folder"], item["name"], used)
                    try:
                        with item["path"].open("rb") as source, zf.open(_Utf8ZipInfo(archive_name), "w") as target:
                            item_bytes = 0
                            while True:
                                chunk = source.read(1024 * 1024)
                                if not chunk:
                                    break
                                archive_bytes += len(chunk)
                                item_bytes += len(chunk)
                                if archive_bytes + process_payload_size > MAX_PRODUCTION_ZIP_BYTES:
                                    raise HTTPException(status_code=413, detail="Production documents exceed the 256 MiB ZIP limit.")
                                target.write(chunk)
                        written_count += 1
                        manifest_rows.append("OK\t%s\t%d bytes" % (archive_name, item_bytes))
                    except FileNotFoundError:
                        if archive_name not in missing_seen:
                            missing.append(archive_name)
                            missing_seen.add(archive_name)
                process_name = _unique_zip_name("process", process_entry_name, used) if include_process else ""
                if not include_process:
                    pass
                elif process_payload_is_pdf and process_payload_path is not None:
                    process_entry_bytes = 0
                    with process_payload_path.open("rb") as source, zf.open(_Utf8ZipInfo(process_name), "w") as target:
                        while True:
                            chunk = source.read(1024 * 1024)
                            if not chunk:
                                break
                            process_entry_bytes += len(chunk)
                            archive_bytes += len(chunk)
                            if archive_bytes > MAX_PRODUCTION_ZIP_BYTES:
                                raise HTTPException(status_code=413, detail="Production documents exceed the 256 MiB ZIP limit.")
                            target.write(chunk)
                    written_count += 1
                    manifest_rows.append("OK\t%s\t%d bytes" % (process_name, process_entry_bytes))
                else:
                    zf.writestr(_Utf8ZipInfo(process_name), process_html)
                    written_count += 1
                    archive_bytes += len(process_html)
                    manifest_rows.append("OK\t%s\t%d bytes" % (process_name, len(process_html)))
                    manifest_rows.append("NOTE\t%s" % process_fallback_note)
                for name in missing:
                    manifest_rows.append("MISSING\t%s" % name)
                manifest = "Production documents\nRevision: %s\nGenerated (UTC): %s\nLanguage: %s\nFiles included: %d\nBytes included: %d\n\n%s\n" % (
                    revision, generated_at, lang, written_count, archive_bytes, "\n".join(manifest_rows))
                zf.writestr(_Utf8ZipInfo("MANIFEST.txt"), manifest.encode("utf-8"))
        archive_size = temp_path.stat().st_size
        if archive_size > MAX_PRODUCTION_ZIP_BYTES:
            raise HTTPException(status_code=413, detail="Production ZIP exceeds the 256 MiB archive limit.")
        archive_sha256 = hashlib.sha256()
        with temp_path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                archive_sha256.update(chunk)
        import datetime as dt
        from motor_ai_sim import model3d as M
        identity = {**user, "id": _email(user) or str(user.get("id") or "")}
        rec = users.get_user(identity["id"]) or {}
        basis = M.nda_basis(identity, rec)
        who_for = M.recipient_of(identity, rec, basis)
        now = dt.datetime.now(dt.timezone.utc)
        try:
            from motor_ai_sim.client_ip import from_request
            ip = from_request(request)
        except Exception:  # noqa: BLE001
            ip = "?"
        try:
            M.log_download(dict(download_id=M.new_download_id(now), user=identity["id"], email=who_for["email"],
                                name=M.customer_name(identity, rec), role=user.get("role"), company=who_for["company"],
                                nda=basis["type"] != "internal", nda_basis=basis, die=die, config=config,
                                motor_id="%s/%s" % (die, config), kind="production_archive",
                                file="%s_rev%s_documents.zip" % (die, revision), source_file=None,
                                revision=revision, file_count=written_count,
                                sha256=archive_sha256.hexdigest(), bytes=archive_size, ip=ip,
                                user_agent=request.headers.get("user-agent", "")[:300]))
        except OSError as ex:
            log.error("production: archive download log not writable (%s) - download refused", ex)
            raise HTTPException(status_code=503, detail="Download log unavailable; try again later.")
        _audit(_email(user), die, config, "download", "documents_zip", revision,
               {"revision": revision, "file_count": written_count, "bytes": archive_size})
    except Exception:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise

    def stream_and_cleanup():
        try:
            with temp_path.open("rb") as fh:
                while True:
                    chunk = fh.read(1024 * 1024)
                    if not chunk:
                        break
                    yield chunk
        finally:
            temp_path.unlink(missing_ok=True)

    ascii_slug = lambda value: re.sub(r"[^A-Za-z0-9_.-]+", "_", str(value)).strip("._-") or "production"
    filename = "%s_%s_rev%s_documents.zip" % (ascii_slug(die), ascii_slug(config), ascii_slug(revision))
    unicode_filename = "%s_%s_rev%s_documents.zip" % (
        _zip_component(die, "production"), _zip_component(config, "production"), _zip_component(revision, "1.0"))
    disposition = 'attachment; filename="%s"; filename*=UTF-8\'\'%s' % (filename, quote(unicode_filename, safe=""))
    archive_iterator = stream_and_cleanup()
    return _TempFileStreamingResponse(archive_iterator, archive_path=temp_path, archive_iterator=archive_iterator,
                                      media_type="application/zip",
                                      headers={"Content-Disposition": disposition, "Cache-Control": "no-store",
                                               "Content-Length": str(archive_size)})


# ── threads / messages ───────────────────────────────────────────────────────

#: one message or proposal, in each of the two languages; the discussion of a project has the same
MAX_MESSAGE = 10_000


def _check_message(text: dict) -> None:
    if any(len(str(text.get(lang) or "")) > MAX_MESSAGE for lang in models.LANGS):
        raise HTTPException(status_code=422, detail="text: at most %d characters" % MAX_MESSAGE)


def _thread_out(user: dict, production: dict, die: str, config: str, thread: Any) -> Any:
    """A thread as a category-scoped supplier reads it: attachments through the file rule, then other people as role labels."""
    sc = scope.for_request(user, production, die, config)
    if sc is None or not isinstance(thread, dict):
        return thread
    return scope.people(sc.thread_view(thread), production, _email(user))


def _people(user: dict, production: dict, value: Any) -> Any:
    """For a category-scoped supplier: other people's addresses become role labels (scope.people); unchanged for everybody else."""
    return scope.people(value, production, _email(user)) if scope.is_scoped(user, production) else value


def _scoped_thread(user: dict, production: dict, die: str, config: str, thread_id: str) -> None:
    """404 when a category-scoped supplier names a thread that is not one of his parts' (or his orders') threads, and for anybody else an
    order thread he may not read (``scope.order_thread_visible``)."""
    sc = scope.for_request(user, production, die, config)
    if sc is not None and not sc.has_thread(thread_id):
        raise scope.not_found()
    t = _find_thread(die, config, thread_id)
    if isinstance(t, dict) and not scope.order_thread_visible(user, production, t):
        raise scope.not_found()


def author_names(emails: Any) -> dict:
    """``{email: {"name": ...}}`` for the given authors: the display name of the ACCOUNT (what the person typed when registering, or Google's profile name; owner
    2026-12-03 - no other source).  Nothing for an account with no usable name (the page then shows the part of the address before the @).  Only the asked
    addresses are answered."""
    out: dict = {}
    for e in sorted({str(x or "").strip().lower() for x in emails if x}):
        rec = users.get_user(e)
        name = "" if rec is None or rec.get("kind") == "agent" else users.clean_person_name(rec.get("name"), e)
        if name:
            out[e] = {"name": name}
    return out


@router.get("/{die}/{config}/threads")
def list_threads(request: Request, die: str, config: str):
    user, _production, _role, viewer = access.require_reader(request, die, config)
    try:                                                    # remarks of an older production get their numbers once (saved); a failure never breaks the list
        if remarks.assign_numbers(store.load_file(die, config, "threads.json")):
            def number_them(d):
                remarks.assign_numbers(d)                   # returns a bool: a returned value would become the new content of threads.json

            store.mutate_file(die, config, "threads.json", number_them)
    except Exception:                                       # noqa: BLE001
        log.warning("numbering the remarks of %s/%s failed", die, config, exc_info=True)
    # each thread carries ``unread`` (count) and ``unread_ids`` (the messages to highlight) for the caller
    threads = unread.threads_with_unread(die, config, _email(user))
    sc = scope.for_request(user, _production, die, config) if viewer is None else None
    if sc is not None:
        threads = sc.threads(threads)                       # a category-scoped supplier: his parts' threads (and his orders' threads) only
    else:
        threads = [t for t in threads if scope.order_thread_visible(user, _production, t)]     # another supplier's order thread is not listed
    if viewer is not None:
        # a project viewer reads only the threads an editor opened to the customer; the rest is factory-only
        threads = [t for t in threads if project_link.customer_visible_thread(t)]
        # the viewer gets no parts list: a part thread names its part itself (the name only)
        names = {p.get("id"): p.get("name") for p in store.load_file(die, config, "parts.json").get("parts", [])
                 if isinstance(p, dict)}
        threads = [{**t, "part_name": names.get(t.get("part_id"))} if t.get("part_id") else t for t in threads]
    # the people's names for the authors of the threads returned (a viewer: of the visible threads only - the addresses are the ones its messages already carry)
    threads = [{**t, "names": author_names([m.get("author_email") for m in t.get("messages") or [] if isinstance(m, dict)])} for t in threads]
    sc = scope.for_request(user, _production, die, config) if viewer is None else None
    return {"threads": [_thread_out(user, _production, die, config, t) for t in threads] if sc is not None else threads}


@router.patch("/{die}/{config}/threads/{thread_id}")
async def patch_thread(request: Request, die: str, config: str, thread_id: str):
    """Editors open a thread to the members of the project that links this motor (``customer_visible``) or close it
    again (factory-only, the default)."""
    user, _production = require_editor_with_full_view(request, die, config)
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict) or not isinstance(body.get("customer_visible"), bool):
        raise HTTPException(status_code=422, detail="customer_visible: true | false expected")
    if body["customer_visible"] and models.is_restricted_thread(_find_thread(die, config, thread_id)):
        raise HTTPException(status_code=422, detail="An order or private thread stays between us and that party; it is never opened to the customer.")
    flag = bool(body["customer_visible"])
    found = {}

    def mut(d):
        for t in d.get("threads", []):
            if isinstance(t, dict) and t.get("id") == thread_id:
                t["customer_visible"] = flag
                found["thread"] = t
    store.mutate_file(die, config, "threads.json", mut)
    if not found:
        raise HTTPException(status_code=404, detail="Thread not found")
    _audit(_email(user), die, config, "update", "thread", thread_id, {"customer_visible": flag})
    return found["thread"]


@router.post("/{die}/{config}/threads/{thread_id}/read")
async def mark_thread_read(request: Request, die: str, config: str, thread_id: str):
    """The user has seen the thread up to message ``up_to`` (the newest when omitted).  Called by the page when the thread is
    shown - never by the list or the counts endpoints."""
    user, _production, _role, viewer = access.require_reader(request, die, config)
    _scoped_thread(user, _production, die, config, thread_id)
    if viewer is not None and not any(t.get("id") == thread_id and project_link.customer_visible_thread(t)
                                      for t in store.load_file(die, config, "threads.json").get("threads", [])
                                      if isinstance(t, dict)):
        raise HTTPException(status_code=404, detail="Thread not found")
    try:
        body = await request.json()
    except ValueError:
        body = {}
    up_to = body.get("up_to") if isinstance(body, dict) else None
    if up_to is not None and not isinstance(up_to, str):
        raise HTTPException(status_code=422, detail="up_to must be a message id")
    try:
        last = unread.mark_read(die, config, thread_id, _email(user), up_to)
    except KeyError:
        raise HTTPException(status_code=404, detail="Thread message not found")
    if last is None:
        raise HTTPException(status_code=404, detail="Thread not found")
    if viewer is not None:
        # never a count over the factory-only threads
        return {"last_read_id": last, "unread": sum(len(unread.thread_unread_ids(die, config, t, _email(user)))
                                                     for t in store.load_file(die, config, "threads.json").get("threads", [])
                                                     if project_link.customer_visible_thread(t))}
    sc = scope.for_request(user, _production, die, config)
    if sc is not None:                                      # a scoped supplier: the count of his parts' threads only
        return {"last_read_id": last, "unread": sum(int(t.get("unread") or 0) for t in sc.threads(unread.threads_with_unread(die, config, _email(user))))}
    return {"last_read_id": last, "unread": unread.production_count(die, config, _email(user), None, lambda t: scope.order_thread_visible(user, _production, t))}


@router.post("/{die}/{config}/threads")
async def create_thread(request: Request, die: str, config: str):
    user, _production = require_member_with_full_view(request, die, config)
    body = await _json_or_form(request)
    part_id = body.get("part_id") if isinstance(body, dict) else None
    sc = scope.for_request(user, _production, die, config)
    if sc is not None and not sc.has_part(part_id):
        raise scope.not_found()                             # a category-scoped supplier opens threads on his parts only
    # one thread per part and one general: a page holding an old list reuses the thread instead of hiding messages in a second one
    made: dict = {}

    def mut(d):
        rows = d.setdefault("threads", [])
        for row in rows:
            if isinstance(row, dict) and not models.is_restricted_thread(row) and (row.get("part_id") or None) == (part_id or None):     # an order or private thread is never the part's / General
                made["thread"] = row
                return
        made["thread"] = models.normalize_thread({"part_id": part_id})
        made["new"] = True
        rows.append(made["thread"])

    store.mutate_file(die, config, "threads.json", mut)
    thread = made["thread"]
    if made.get("new"):
        _touch(die, config)
        _audit(_email(user), die, config, "create", "thread", thread["id"], {"thread": thread})
    return _thread_out(user, _production, die, config, thread)


@router.post("/{die}/{config}/threads/{thread_id}/messages")
async def post_message(request: Request, die: str, config: str, thread_id: str):
    user, _production = require_member_with_full_view(request, die, config)
    _scoped_thread(user, _production, die, config, thread_id)
    text: Optional[dict] = None
    attachments: list[dict] = []
    src_lang = "en"
    reply_to: Optional[str] = None
    new_state: Optional[str] = None
    fixed_in: Optional[str] = None

    content_type = request.headers.get("content-type") or ""
    if "multipart/form-data" in content_type:
        _check_upload_length(request, user)
        form = await request.form()
        text_raw = form.get("text")
        if isinstance(text_raw, str):
            try:
                import json as _json
                text = _json.loads(text_raw)
            except Exception:                               # noqa: BLE001
                text = None
        src_lang = str(form.get("src_lang") or "en")
        reply_to = str(form.get("reply_to") or "") or None
        new_state, fixed_in = str(form.get("state") or "") or None, str(form.get("fixed_in") or "") or None
        for val in form.getlist("files"):                   # every picked file, not the last value of the key
            if not hasattr(val, "read"):
                continue
            name = str(val.filename or "attachment")
            try:
                file_id = await _store_upload(user, die, config, val)
            except HTTPException as exc:                    # name the file; the message is not posted half-attached
                raise HTTPException(status_code=exc.status_code, detail="%s: %s" % (name, exc.detail))
            attachments.append({"file_id": file_id, "name": name})
    else:
        body = await _json_or_form(request)
        if isinstance(body, dict):
            text = body.get("text")
            src_lang = str(body.get("src_lang") or "en")
            reply_to = str(body.get("reply_to") or "") or None
            new_state, fixed_in = str(body.get("state") or "") or None, str(body.get("fixed_in") or "") or None

    if not isinstance(text, dict):
        raise HTTPException(status_code=400, detail="Message text required")
    _check_message(text)
    if new_state is not None:
        if new_state not in remarks.STATES:
            raise HTTPException(status_code=422, detail="state: one of %s" % ", ".join(remarks.STATES))
        if not reply_to:
            raise HTTPException(status_code=422, detail="state: a state is set with an answer to a remark (reply_to)")
        if new_state == "rejected" and not any(str(text.get(k) or "").strip() for k in ("en", "zh")):
            raise HTTPException(status_code=422, detail="reason_required: a rejected remark needs the reason in the answer")
        # the revision named in fixed_in is checked AFTER the caller is authorised (below, as in the state route)

    message = models.normalize_message({
        "author_email": _email(user),
        "src_lang": src_lang,
        "text": text,
        "attachments": attachments,
        "reply_to": reply_to,
    })
    message["text"] = await in_waiting_thread(models.ensure_translated, message["text"])      # the translator answers in seconds: never in the loop that serves everybody

    def mut(d):
        for t in d.setdefault("threads", []):
            if isinstance(t, dict) and t.get("id") == thread_id:
                if reply_to and not any(isinstance(m, dict) and m.get("id") == reply_to for m in t.get("messages", [])):
                    raise HTTPException(status_code=422, detail="reply_to: no such message in this thread")
                remarks.assign_numbers(d)                   # remarks written before numbers existed get theirs now (one-off, saved with this write)
                if remarks.is_remark(message):
                    message["number"] = remarks.next_number(d)     # under the lock of threads.json: two writers never get the same number
                notice = None
                if new_state is not None:                   # the answer and the new state of its remark are one write
                    remark = remarks.root_of(t.get("messages", []), reply_to)
                    if remark is None or not remarks.is_remark(remark):
                        raise HTTPException(status_code=422, detail="reply_to: not an answer to a remark")
                    if not remarks.may_set(new_state, is_editor=access.can_edit(_email(user), _production, _is_admin(user)), actor=_email(user), remark=remark):
                        raise HTTPException(status_code=403, detail="Only the production's editors set a remark's state; its author may reopen it.")
                    sc_m = scope.for_request(user, _production, die, config)
                    if sc_m is not None and fixed_in and fixed_in not in sc_m.visible_revisions:
                        raise scope.not_found()             # a scoped supplier names only a revision that touches his parts
                    _check_fixed_in(die, config, new_state, fixed_in)
                    notice = remarks.apply_state(t, remark, new_state, _email(user), fixed_in)
                t.setdefault("messages", []).append(message)
                if notice is not None:
                    t["messages"].append(notice)
                return
        raise HTTPException(status_code=404, detail="Thread not found")

    store.mutate_file(die, config, "threads.json", mut)
    _touch(die, config)
    _audit(_email(user), die, config, "create", "thread_message", message["id"], {"thread_id": thread_id})
    return _thread_out(user, _production, die, config, _find_thread(die, config, thread_id))


def _check_fixed_in(die: str, config: str, state: str, fixed_in: Optional[str]) -> None:
    """``fixed_in`` names a revision of this production and goes with the state ``fixed`` only."""
    if not fixed_in:
        return
    if state != "fixed":
        raise HTTPException(status_code=422, detail="fixed_in: only with the state fixed")
    if fixed_in not in {str(r.get("number")) for r in store.load_file(die, config, "revisions.json").get("revisions", []) if isinstance(r, dict)}:
        raise HTTPException(status_code=422, detail="fixed_in: no such revision")


@router.put("/{die}/{config}/threads/{thread_id}/messages/{message_id}/state")
async def set_remark_state(request: Request, die: str, config: str, thread_id: str, message_id: str):
    """``{"state": "open|accepted|fixed|rejected|answered", "fixed_in": "<revision>"?}`` without a text.  Editors set any state except ``rejected`` (that one needs the
    reason: send it as an answer with ``state``); the author of the remark may reopen it.  Writes a system line under the remark and an audit row."""
    user, production = require_member_with_full_view(request, die, config)
    _scoped_thread(user, production, die, config, thread_id)
    body = await request.json()
    new = str((body or {}).get("state") or "") if isinstance(body, dict) else ""
    return write_remark_state(user, production, die, config, thread_id, message_id, new, str(body.get("fixed_in") or "") or None)


def write_remark_state(user: dict, production: dict, die: str, config: str, thread_id: str, message_id: str, new: str, fixed_in: Optional[str], via: str = "") -> dict:
    """The new state of one remark; the thread was opened to ``user`` before (``_scoped_thread``).  ``via``: who wrote it for the person (the assistant)."""
    if new not in remarks.STATES:
        raise HTTPException(status_code=422, detail="state: one of %s" % ", ".join(remarks.STATES))
    if new == "rejected":
        raise HTTPException(status_code=422, detail="reason_required: a rejected remark needs the reason in the answer")
    actor, done = _email(user), {}
    # authorise BEFORE validating the revision named in fixed_in (a refused caller learns nothing about the revisions)
    pre = next((m for t in store.load_file(die, config, "threads.json").get("threads", []) if isinstance(t, dict) and t.get("id") == thread_id
                for m in t.get("messages", []) if isinstance(m, dict) and m.get("id") == message_id), None)
    if pre is None or not remarks.is_remark(pre):
        raise HTTPException(status_code=404, detail="Remark not found")
    if not remarks.may_set(new, is_editor=access.can_edit(actor, production, _is_admin(user)), actor=actor, remark=pre):
        raise HTTPException(status_code=403, detail="Only the production's editors set a remark's state; its author may reopen it.")
    sc = scope.for_request(user, production, die, config)
    if sc is not None and fixed_in and not any(isinstance(r, dict) and str(r.get("number")) == fixed_in and sc.revision_touches(r)
                                               for r in store.load_file(die, config, "revisions.json").get("revisions", [])):
        raise scope.not_found()                             # a scoped supplier names only a revision that touches his parts
    _check_fixed_in(die, config, new, fixed_in)

    def mut(d):
        for t in d.get("threads", []):
            if isinstance(t, dict) and t.get("id") == thread_id:
                remark = next((m for m in t.get("messages", []) if isinstance(m, dict) and m.get("id") == message_id), None)
                if remark is None or not remarks.is_remark(remark):
                    raise HTTPException(status_code=404, detail="Remark not found")
                if not remarks.may_set(new, is_editor=access.can_edit(actor, production, _is_admin(user)), actor=actor, remark=remark):
                    raise HTTPException(status_code=403, detail="Only the production's editors set a remark's state; its author may reopen it.")
                notice = remarks.apply_state(t, remark, new, actor, fixed_in)
                if notice is not None:
                    t["messages"].append(notice)
                    done["change"], done["notice"] = notice["state_change"], notice["id"]
                return
        raise HTTPException(status_code=404, detail="Thread not found")
    store.mutate_file(die, config, "threads.json", mut)
    if done:
        _touch(die, config)
        _audit(actor, die, config, "update", "remark_state", message_id, {"thread_id": thread_id, **done["change"], **({"via": via} if via else {})})
        _audit(actor, die, config, "create", "thread_message", done["notice"], {"thread_id": thread_id, **({"via": via} if via else {})})      # the digest reads the thread messages
    return _thread_out(user, production, die, config, _find_thread(die, config, thread_id))


def _find_thread(die: str, config: str, thread_id: str) -> dict:
    for t in store.load_file(die, config, "threads.json").get("threads", []):
        if isinstance(t, dict) and t.get("id") == thread_id:
            return t
    raise HTTPException(status_code=404, detail="Thread not found")


# ── proposals ────────────────────────────────────────────────────────────────

@router.get("/{die}/{config}/proposals")
def list_proposals(request: Request, die: str, config: str):
    user, production = require_member_with_full_view(request, die, config)
    data = store.load_file(die, config, "proposals.json")
    sc = scope.for_request(user, production, die, config)
    return data if sc is None else dict(data, proposals=_people(user, production, sc.rows(data.get("proposals") or [])))


@router.post("/{die}/{config}/proposals")
async def create_proposal(request: Request, die: str, config: str):
    user, production = require_member_with_full_view(request, die, config)
    is_admin = _is_admin(user)
    if not models.is_member(_email(user), production) and not is_admin:
        raise HTTPException(status_code=404, detail="Production not found")
    body = await _json_or_form(request)
    part_id = body.get("part_id") if isinstance(body, dict) else None
    sc = scope.for_request(user, production, die, config)
    if sc is not None and not sc.has_part(part_id):
        raise scope.not_found()
    text = body.get("text") if isinstance(body, dict) else {}
    if not isinstance(text, dict):
        raise HTTPException(status_code=400, detail="Proposal text required")
    _check_message(text)
    proposal = models.normalize_proposal({
        "part_id": part_id,
        "author_email": _email(user),
        "text": text,
    })
    proposal["text"] = await in_waiting_thread(models.ensure_translated, proposal["text"])
    store.mutate_file(die, config, "proposals.json", lambda d: d.setdefault("proposals", []).append(proposal))
    _touch(die, config)
    _audit(_email(user), die, config, "create", "proposal", proposal["id"], {"proposal": proposal})
    return _people(user, production, proposal)


async def _decide_proposal(request: Request, die: str, config: str, proposal_id: str, action: str):
    user, _production = require_editor_with_full_view(request, die, config)
    body = await _json_or_form(request)
    note = body.get("note") if isinstance(body, dict) else None
    if note is not None and not isinstance(note, dict):
        note = None
    noted = await in_waiting_thread(models.ensure_translated, models.normalize_bilingual(note)) if note else None

    def mut(d):
        for p in d.setdefault("proposals", []):
            if isinstance(p, dict) and p.get("id") == proposal_id:
                if p.get("status") == "implemented":                 # its revision is published: a second click must not publish another one
                    raise HTTPException(status_code=409, detail="This proposal is implemented already (revision %s)." % (p.get("linked_revision") or "-"))
                p["status"] = action
                p["resolved_at"] = _now()
                p["decision_note"] = noted
                if action == "implemented":
                    p["linked_revision"] = _publish_revision_from_proposal(die, config, user, p)
                return
        raise HTTPException(status_code=404, detail="Proposal not found")

    store.mutate_file(die, config, "proposals.json", mut)
    _touch(die, config)
    _audit(_email(user), die, config, action, "proposal", proposal_id, {"note": note})
    proposals = store.load_file(die, config, "proposals.json").get("proposals", [])
    for p in proposals:
        if p.get("id") == proposal_id:
            return p
    raise HTTPException(status_code=404, detail="Proposal not found")


@router.post("/{die}/{config}/proposals/{proposal_id}/accept")
async def accept_proposal(request: Request, die: str, config: str, proposal_id: str):
    return await _decide_proposal(request, die, config, proposal_id, "accepted")


@router.post("/{die}/{config}/proposals/{proposal_id}/reject")
async def reject_proposal(request: Request, die: str, config: str, proposal_id: str):
    return await _decide_proposal(request, die, config, proposal_id, "rejected")


@router.post("/{die}/{config}/proposals/{proposal_id}/implement")
async def implement_proposal(request: Request, die: str, config: str, proposal_id: str):
    return await _decide_proposal(request, die, config, proposal_id, "implemented")


# ── revisions ────────────────────────────────────────────────────────────────

@router.get("/{die}/{config}/revisions")
def list_revisions(request: Request, die: str, config: str):
    user, production = require_member_with_full_view(request, die, config)
    data = store.load_file(die, config, "revisions.json")
    sc = scope.for_request(user, production, die, config)
    if sc is None:
        return data
    return {"revisions": [sc.revision(r, _email(user)) for r in data.get("revisions") or [] if isinstance(r, dict) and sc.revision_touches(r)]}


def _revision_inputs(body: Any) -> tuple:
    """(summary, changes, supersedes) of a publish / preview request, normalized; 400 for a malformed one."""
    summary = body.get("summary") if isinstance(body, dict) else {}
    changes = body.get("changes") if isinstance(body, dict) else []
    supersedes = (body.get("supersedes") if isinstance(body, dict) else None) or []
    if not isinstance(summary, dict):
        raise HTTPException(status_code=400, detail="Revision summary required")
    if not isinstance(changes, list):
        changes = []
    if not isinstance(supersedes, list) or not all(isinstance(x, dict) for x in supersedes):
        raise HTTPException(status_code=400, detail="supersedes must be a list of {old_doc_id, new_doc_id}")
    summary_norm = models.ensure_translated(models.normalize_bilingual(summary))
    changes_norm = []
    for c in changes:
        n = models.ensure_translated(models.normalize_bilingual(c))
        if isinstance(c, dict) and c.get("part_id"):
            n["part_id"] = str(c["part_id"])[:60]
        changes_norm.append(n)
    return summary_norm, changes_norm, supersedes


def _urgent_flag(body: Any) -> bool:
    """"Urgent: mail now" of a publish / preview request (default off): only an explicit true counts."""
    if not isinstance(body, dict):
        return False
    v = body.get("urgent")
    return v is True or str(v).strip().lower() in ("1", "true", "yes", "on")


def _require_change_line(changes: list, supersedes: list) -> None:
    """A revision that replaces a file needs at least one change line saying what changed (owner 2026-11-15)."""
    if supersedes and not any(models.bilingual_has_text(c) for c in changes):
        raise ValueError("A revision that replaces a file needs at least one change line saying what changed and why.")


def _revision_files(die: str, config: str, existing: list, supersedes: list, *, number: str) -> dict:
    """The files a revision brings: ``new`` (non-internal documents uploaded since the previous revision, or all of them for the first),
    ``superseded`` (old file -> the new one that replaces it), ``released`` (every non-internal document now) and ``released_files`` (the
    file ids the store guard protects from now on: a change to any of them needs a revision).  A pair is either
    ``{old_doc_id, new_doc_id}`` (two documents) or ``{part_id, old_file_id, new_file_id, new_name}`` (a drawing / STEP of a part).
    Raises ValueError with a plain sentence for a bad pair."""
    docs = [d for d in (store.load_file(die, config, "documents.json").get("documents") or []) if isinstance(d, dict)]
    parts = {p.get("id"): p for p in (store.load_file(die, config, "parts.json").get("parts") or []) if isinstance(p, dict)}
    by_id = {d.get("id"): d for d in docs}
    last = max((str(r.get("date") or "") for r in existing if isinstance(r, dict)), default="")
    sup_rows, replaced_old = [], set()

    def once(key: str, label: str) -> None:
        if key in replaced_old:
            raise ValueError("supersedes: %s is replaced twice" % label)
        replaced_old.add(key)

    for pair in supersedes:
        if "old_file_id" in pair:
            part = parts.get(str(pair.get("part_id")))
            old_id, new_id, new_name = str(pair.get("old_file_id")), str(pair.get("new_file_id")), str(pair.get("new_name") or "").strip()
            if part is None or old_id not in store._part_file_ids(part):
                raise ValueError("supersedes: file %r is not a drawing or STEP of part %r" % (old_id, pair.get("part_id")))
            if not new_name or old_id == new_id or not store.valid_file_id(new_id) or store.read_uploaded_file(die, config, new_id) is None:
                raise ValueError("supersedes: the new file %r must be an uploaded file with a name, different from the old one" % new_id)
            once(old_id, old_id)
            old_name = next((str(x.get("name") or "") for x in part.get("drawing_files") or [] if isinstance(x, dict) and str(x.get("file_id")) == old_id), "") \
                or next((str(d.get("name")) for d in docs if d.get("file_id") == old_id), "") or _original_name(die, config, old_id) or old_id
            sup_rows.append({"doc_id": None, "file_id": old_id, "name": old_name, "version": models.file_version(old_name), "part_id": part.get("id"),
                             "replaced_by": {"doc_id": None, "file_id": new_id, "name": new_name, "version": models.file_version(new_name)}})
            continue
        old, new = by_id.get(str(pair.get("old_doc_id"))), by_id.get(str(pair.get("new_doc_id")))
        if old is None or new is None or old is new:
            raise ValueError("supersedes: both documents must exist and differ (old %r, new %r)" % (pair.get("old_doc_id"), pair.get("new_doc_id")))
        if models.is_superseded(old):
            raise ValueError("supersedes: %s is already superseded" % old.get("name"))
        once(str(old.get("id")), str(old.get("name")))
        sup_rows.append({"doc_id": old.get("id"), "file_id": old.get("file_id"), "name": old.get("name"),
                         "version": models.file_version(old.get("name")), "part_id": old.get("part_id"),
                         "replaced_by": {"doc_id": new.get("id"), "file_id": new.get("file_id"), "name": new.get("name"),
                                         "version": models.file_version(new.get("name"))}})
    old_docs = {r["doc_id"] for r in sup_rows if r.get("doc_id")}
    new_rows = [{"doc_id": d.get("id"), "file_id": d.get("file_id"), "name": d.get("name"), "version": models.file_version(d.get("name")),
                 "part_id": d.get("part_id")}
                for d in docs if not d.get("internal") and not models.is_stale_doc(d)           # an archived or replaced document never enters a revision
                and (not last or str(d.get("uploaded_at") or "") > last) and d.get("id") not in old_docs]
    new_rows += [{"doc_id": None, "file_id": r["replaced_by"]["file_id"], "name": r["replaced_by"]["name"], "version": r["replaced_by"]["version"],
                  "part_id": r["part_id"]} for r in sup_rows if not r.get("doc_id")]
    released = [d.get("id") for d in docs if not d.get("internal") and not models.is_stale_doc(d)]
    return {"new": new_rows, "superseded": sup_rows, "released": released,
            "released_files": sorted(store.current_protected_file_ids(die, config) | {r["replaced_by"]["file_id"] for r in sup_rows if not r.get("doc_id")})}


@router.post("/{die}/{config}/revisions/preview")
async def preview_revision(request: Request, die: str, config: str):
    """The exact mail the publish would send and who gets it - nothing is written or sent (owner rule: he sees the final text and the
    recipients first; publishing is sending)."""
    user, production = require_editor_with_full_view(request, die, config)
    body = await _json_or_form(request)
    summary, changes, supersedes = await in_waiting_thread(_revision_inputs, body)
    existing = store.load_file(die, config, "revisions.json").get("revisions", [])
    number = models.next_revision_number(existing)
    try:
        _require_change_line(changes, supersedes)
        files = _revision_files(die, config, existing, supersedes, number=number)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    revision = models.normalize_revision({"number": number, "author_email": _email(user), "summary": summary, "changes": changes, "files": files})
    return revision_alert.preview(die, config, production, revision, urgent=_urgent_flag(body))


@router.post("/{die}/{config}/revisions")
async def publish_revision(request: Request, die: str, config: str):
    user, _production = require_editor_with_full_view(request, die, config)
    body = await _json_or_form(request)
    summary_norm, changes_norm, supersedes = await in_waiting_thread(_revision_inputs, body)
    try:
        return await run_in_threadpool(_publish_revision, die, config, user, summary_norm, changes_norm, supersedes=supersedes,
                                       urgent=_urgent_flag(body))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.post("/{die}/{config}/revisions/{rev_number}/ack")
async def ack_revision(request: Request, die: str, config: str, rev_number: str):
    user, _production = require_member_with_full_view(request, die, config)
    sc = scope.for_request(user, _production, die, config)
    if sc is not None and not any(isinstance(r, dict) and str(r.get("number")) == rev_number and sc.revision_touches(r)
                                  for r in store.load_file(die, config, "revisions.json").get("revisions", [])):
        raise scope.not_found()

    def mut(d):
        for r in d.setdefault("revisions", []):
            if isinstance(r, dict) and str(r.get("number")) == rev_number:
                acks = r.setdefault("acknowledgements", [])
                acks = [a for a in acks if not (isinstance(a, dict) and a.get("email") == _email(user))]
                acks.append({"email": _email(user), "time": _now()})
                r["acknowledgements"] = acks
                return
        raise HTTPException(status_code=404, detail="Revision not found")

    store.mutate_file(die, config, "revisions.json", mut)
    _touch(die, config)
    _audit(_email(user), die, config, "ack_revision", "revision", rev_number, {})
    revisions = store.load_file(die, config, "revisions.json").get("revisions", [])
    for r in revisions:
        if str(r.get("number")) == rev_number:
            return r if sc is None else sc.revision(r, _email(user))
    raise HTTPException(status_code=404, detail="Revision not found")


def _publish_revision(die: str, config: str, user: dict, summary: dict, changes: list, *, supersedes: Optional[list] = None,
                      notify: bool = True, urgent: bool = False) -> dict:
    """Publish a revision.  Unless ``notify`` is False (tests of the bookkeeping only) the alert goes into the Discussion at once and the
    revision waits for the members' daily digest (owner 2026-11-19); only ``urgent`` ("urgent: mail now", default off) mails every member
    now (owner 2026-11-15 rule kept for a released drawing change).  The record is stored on the revision and in the audit.
    Marks the files it supersedes (kept, archived).  Server-side scripts and bulk tools publish through this function too.

    ALL OR NOTHING (owner 2026-12-04, after 1.6 of a live production was half written): everything is checked first (the pairs, the change line); the files
    are archived and the parts relinked, then the revision record and the current revision are written; if any of those writes fails, every file written so far
    is put back and the error is raised - no revision record is left behind.  Once the record exists nothing after it can fail the call: the alert is best effort
    (a failed alert is logged and audited, ``finish_publish`` completes it).

    ONE AT A TIME: from the number to the record a second publish of the same production waits, so two revisions never get one number and the files put back
    after a failure are never those of somebody else's revision.  The alert (mails) runs outside this lock."""
    with json_store.lock_for(store.path_for(die, config) / "revisions.flow"):
        existing = store.load_file(die, config, "revisions.json").get("revisions", [])
        number = models.next_revision_number(existing)
        _require_change_line(changes, supersedes or [])
        files = _revision_files(die, config, existing, supersedes or [], number=number)
        revision = models.normalize_revision({
            "number": number,
            "author_email": _email(user),
            "summary": summary,
            "changes": changes,
            "files": files,
        })
        if files["superseded"]:
            revision["order_files"] = "due"                      # the placed orders still hold the replaced files (below; finish_publish looks at it)
        snapshots = {name: copy.deepcopy(store.load_file(die, config, name)) for name in ("documents.json", "parts.json", "production.json")}
        try:
            if files["superseded"]:
                _mark_superseded(die, config, files["superseded"], number)
            store.mutate_file(die, config, "revisions.json", lambda d: d.setdefault("revisions", []).append(revision))
            store.mutate_file(die, config, "production.json", lambda d: d.update({"current_revision": number, "updated_at": _now()}))
        except BaseException:
            _roll_back_publish(die, config, number, snapshots)
            raise
    try:
        _touch(die, config)
        _audit(_email(user), die, config, "publish_revision", "revision", number, {"revision": revision})
    except Exception as exc:                                  # noqa: BLE001 - the record exists: never fail the call now
        logging.getLogger(__name__).warning("publish %s: touch / audit failed: %s", number, exc)
    if files["superseded"]:
        try:
            revision = {**revision, **_renew_order_files(die, config, revision, _email(user))}
        except Exception as exc:                              # noqa: BLE001 - the revision stays "due": finish_publish completes it
            logging.getLogger(__name__).warning("publish %s: files of the orders: %s", number, exc)
    if notify:
        try:
            alert = _deliver_alert(die, config, number, revision, _email(user), urgent)
            revision = {**revision, "alert": alert}
        except Exception as exc:                              # noqa: BLE001
            logging.getLogger(__name__).warning("publish %s: alert failed: %s", number, exc)
    return revision


def _renew_order_files(die: str, config: str, revision: dict, author: str) -> dict:
    """The placed orders take the files of the revision, the replaced ones go into their history (``order_files``); marks the revision as done."""
    from motor_ai_sim.production import order_files
    number = str(revision["number"])
    for order_id, found in order_files.on_revision(die, config, revision, author).items():
        _audit(author, die, config, "update", "order_files", order_id, {"revision": number, "changes": found})

    def done(d):
        for r in d.get("revisions", []):
            if isinstance(r, dict) and str(r.get("number")) == number:
                r["order_files"] = "done"
    store.mutate_file(die, config, "revisions.json", done)
    return {"order_files": "done"}


def _deliver_alert(die: str, config: str, number: str, revision: dict, author: str, urgent: bool) -> dict:
    """The standard alert of a published revision: the Discussion line, the digest (or the urgent mail), the record on the revision and its audit entry."""
    production = store.load_file(die, config, "production.json")
    alert = revision_alert.deliver(die, config, production, revision, author, urgent=urgent)

    def attach(d):                                   # returns None: json_store would take a return value as the new file content
        for r in d.get("revisions", []):
            if isinstance(r, dict) and str(r.get("number")) == number:
                r["alert"] = alert

    store.mutate_file(die, config, "revisions.json", attach)
    _audit(author, die, config, "revision_alert", "revision", number,
           {"recipients": alert["recipients"], "subject": alert["subject"], "thread_id": alert.get("thread_id"), "mode": alert.get("mode")})
    return alert


def _roll_back_publish(die: str, config: str, number: str, snapshots: dict) -> None:
    """Put the files of a failed publish back: the documents and parts as they were, the revision record taken out, the current revision as before.  Best effort per
    file (a failure here is logged, the original error is the one raised)."""
    log = logging.getLogger(__name__)

    def drop_record(d):
        d["revisions"] = [r for r in d.get("revisions", []) if not (isinstance(r, dict) and str(r.get("number")) == number)]

    try:
        store.mutate_file(die, config, "revisions.json", drop_record)
    except Exception as exc:                                  # noqa: BLE001
        log.error("rollback of %s: revision record: %s", number, exc)
    with store.revision_scope(die, config), store.relink_scope(die, config):
        for name in ("documents.json", "parts.json", "production.json"):
            try:
                store.save_file(die, config, name, snapshots[name])
            except Exception as exc:                          # noqa: BLE001
                log.error("rollback of %s: %s: %s", number, name, exc)


def _mark_superseded(die: str, config: str, rows: list, number: str) -> None:
    """Archive the replaced files as "superseded by ..." (kept, never deleted; downloads warn).  Opens the store's revision scope: this is
    the one place where a released file may be archived."""
    doc_rows = {r["doc_id"]: r for r in rows if r.get("doc_id")}
    part_rows = [r for r in rows if not r.get("doc_id")]
    with store.revision_scope(die, config):
        def mark(d):
            for doc in d.get("documents", []):
                r = doc_rows.get(doc.get("id")) if isinstance(doc, dict) else None
                if r:
                    doc["status"] = "superseded"
                    doc["archived_at"] = _now()
                    doc["superseded_by"] = {**r["replaced_by"], "revision": number}
            by_file = {r["file_id"]: r for r in part_rows}
            known = set()
            for doc in d.get("documents", []):      # a document row of the replaced file is archived too
                r = by_file.get(doc.get("file_id")) if isinstance(doc, dict) else None
                if r:
                    known.add(r["file_id"])
                    doc["status"], doc["archived_at"] = "superseded", doc.get("archived_at") or _now()
                    doc["superseded_by"] = {**r["replaced_by"], "revision": number}
            for r in part_rows:                     # a part's drawing leaves the part: keep it visible as a superseded document
                if r["file_id"] not in known:
                    doc = models.normalize_document({}, r["file_id"], "system/revision", r["name"], r.get("part_id"))
                    doc.update({"status": "superseded", "archived_at": _now(), "superseded_by": {**r["replaced_by"], "revision": number}})
                    d.setdefault("documents", []).append(doc)
        store.mutate_file(die, config, "documents.json", mark)
        repl = {str(r["file_id"]): {"file_id": str(r["replaced_by"]["file_id"]), "name": r["replaced_by"].get("name")} for r in rows if r.get("file_id") and r.get("replaced_by")}
        if repl and (store.load_file(die, config, "parts.json") or {}).get("parts"):   # no part keeps linking a file this revision supersedes (document pairs as well as a part's own file)
            def swap_links(d):
                superseded_links.swap(d, repl)               # returns None: a returned value (even an empty list) would become the new content of parts.json

            store.mutate_file(die, config, "parts.json", swap_links)


def _publish_revision_from_proposal(die: str, config: str, user: dict, proposal: dict) -> str:
    summary = proposal.get("text") or models._machine_fill("Implemented proposal", "en")
    revision = _publish_revision(die, config, user, summary, [])
    return revision["number"]


# ── translation helpers ──────────────────────────────────────────────────────

@router.post("/{die}/{config}/translate/retry")
async def retry_translation(request: Request, die: str, config: str):
    user, _production = require_member_with_full_view(request, die, config)
    ref = await _json_or_form(request)
    if not isinstance(ref, dict):
        raise HTTPException(status_code=400, detail="Translation reference required")
    if str(ref.get("entity") or "") == "thread":
        _scoped_thread(user, _production, die, config, str(ref.get("entity_id") or ""))     # nobody touches a thread he may not read
    made: dict = {}

    def ask(*what: Any) -> None:
        from motor_ai_sim.production import translate as T
        try:
            made[what] = T.translate_text(*what)
        except Exception:                               # noqa: BLE001 - the text stays pending
            pass
    await in_waiting_thread(_apply_translation, die, config, ref, translated=ask, write=_on_a_copy)     # the translator answers in seconds: it is asked first, while the file is free
    await run_in_threadpool(_apply_translation, die, config, ref, translated=lambda *what: made.get(what))
    _audit(_email(user), die, config, "translate_retry", ref.get("entity", ""), ref.get("entity_id", ""), {"ref": ref})
    return {}


@router.post("/{die}/{config}/translate/confirm")
async def confirm_translation(request: Request, die: str, config: str):
    user, _production = require_member_with_full_view(request, die, config)
    body = await _json_or_form(request)
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Translation reference required")
    lang = str(body.get("lang") or "en")
    text = body.get("text")
    if text is not None:
        text = str(text)
    ref = {k: body[k] for k in ("entity", "entity_id", "field", "message_id") if k in body}
    if text is not None and str(ref.get("entity") or "") in _DESIGN_ENTITIES:
        # supplying new text for a part / process / production / revision field is a DESIGN change: editors only
        # (an OEM proposes; confirming an existing machine translation without new text stays open to members)
        require_editor_with_full_view(request, die, config)
    if str(ref.get("entity") or "") == "thread":
        _scoped_thread(user, _production, die, config, str(ref.get("entity_id") or ""))     # nobody touches a thread he may not read
    _apply_translation(die, config, ref, lang=lang, text=text)
    _audit(_email(user), die, config, "translate_confirm", ref.get("entity", ""), ref.get("entity_id", ""), {"ref": ref, "lang": lang})
    return {}


_DESIGN_ENTITIES = frozenset({"production", "part", "process", "revision"})


def _on_a_copy(die: str, config: str, name: str, mut: Any) -> None:
    mut(copy.deepcopy(store.load_file(die, config, name)))


def _do_translate_or_confirm(bi: dict, translated: Any, lang: str, text: Optional[str]):
    """``translated``: on a retry, ``(text, its language, the other language) -> the translation``, None while there is none."""
    if not isinstance(bi, dict) or "src_lang" not in bi:
        raise HTTPException(status_code=400, detail="Field is not bilingual")
    if translated is not None:
        src_lang = bi.get("src_lang") or "en"
        other = "zh" if src_lang == "en" else "en"
        done = translated(bi[src_lang], src_lang, other) if src_lang in bi else None
        if done is not None:
            bi[other] = done
            bi.setdefault("status", {})[other] = "machine"
    else:
        if text is not None:
            bi[lang] = str(text)
            bi.setdefault("status", {})[lang] = "confirmed"
        elif bi.get("status", {}).get(lang) in ("machine", "pending") and bi.get(lang):
            bi.setdefault("status", {})[lang] = "confirmed"


def _apply_translation(die: str, config: str, ref: dict, *, translated: Any = None, lang: str = "en", text: Optional[str] = None, write: Any = None):
    write = write or store.mutate_file
    entity = str(ref.get("entity") or "")
    entity_id = str(ref.get("entity_id") or "")
    field = str(ref.get("field") or "")
    message_id = ref.get("message_id")

    if entity == "production":
        def mut(prod):
            bi = prod.get(field)
            _do_translate_or_confirm(bi, translated, lang, text)
        write(die, config, "production.json", mut)
    elif entity == "part":
        def mut(d):
            for p in d.setdefault("parts", []):
                if p.get("id") == entity_id:
                    bi = p.get(field)
                    _do_translate_or_confirm(bi, translated, lang, text)
                    return
            raise HTTPException(status_code=404, detail="Part not found")
        write(die, config, "parts.json", mut)
    elif entity == "process":
        def mut(d):
            for s in d.setdefault("sections", []):
                if s.get("id") == entity_id:
                    bi = s.get(field)
                    _do_translate_or_confirm(bi, translated, lang, text)
                    return
            raise HTTPException(status_code=404, detail="Process section not found")
        write(die, config, "process.json", mut)
    elif entity == "thread":
        def mut(d):
            for th in d.setdefault("threads", []):
                if th.get("id") == entity_id:
                    for msg in th.get("messages", []):
                        if msg.get("id") == message_id:
                            bi = msg.get(field)
                            _do_translate_or_confirm(bi, translated, lang, text)
                            return
                    raise HTTPException(status_code=404, detail="Message not found")
            raise HTTPException(status_code=404, detail="Thread not found")
        write(die, config, "threads.json", mut)
    elif entity == "proposal":
        def mut(d):
            for p in d.setdefault("proposals", []):
                if p.get("id") == entity_id:
                    bi = p.get(field)
                    _do_translate_or_confirm(bi, translated, lang, text)
                    return
            raise HTTPException(status_code=404, detail="Proposal not found")
        write(die, config, "proposals.json", mut)
    elif entity == "revision":
        def mut(d):
            for r in d.setdefault("revisions", []):
                if r.get("number") == entity_id:
                    head, _, idx = field.partition(".")
                    if idx:
                        items = r.get(head)
                        if not isinstance(items, list) or not idx.isdigit() or int(idx) >= len(items):
                            raise HTTPException(status_code=404, detail="Field not found")
                        bi = items[int(idx)]
                    else:
                        bi = r.get(field)
                    _do_translate_or_confirm(bi, translated, lang, text)
                    return
            raise HTTPException(status_code=404, detail="Revision not found")
        write(die, config, "revisions.json", mut)
    else:
        raise HTTPException(status_code=400, detail="Unknown entity")


async def _json_or_form(request: Request):
    ctype = request.headers.get("content-type") or ""
    if "multipart/form-data" in ctype:
        form = await request.form()
        return {k: form[k] for k in form}
    try:
        return await request.json()
    except Exception:                               # noqa: BLE001
        return {}


# -- assembly process (owner 2026-10-17: the Assembly tab shows the PROCESS, step by step) ------------------------------

@router.get("/{die}/{config}/assembly_process")
def get_assembly_process(request: Request, die: str, config: str):
    from motor_ai_sim.production import process_steps as PS
    access.require_member_with_full_view(request, die, config)          # the same NDA / full-view gate as the neighbouring reads
    parts = store.load_file(die, config, "parts.json").get("parts") or []
    ptype = models.product_type_of(access.load_production(die, config))
    # the templates the editor may start from (owner 2026-12-14) and the one shown while nothing is saved
    return dict(PS.view(store.load_file(die, config, "assembly_process.json"), parts, ptype),
                templates=PS.templates(), default_template=PS.DEFAULT_TEMPLATE.get(ptype, "motor"))


@router.put("/{die}/{config}/assembly_process")
async def save_assembly_process(request: Request, die: str, config: str):
    from motor_ai_sim.production import process_steps as PS
    user, _prod = access.require_editor(request, die, config)
    body = await _json_or_form(request)
    try:
        steps = PS.validate_steps((body or {}).get("steps"))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    old = store.load_file(die, config, "assembly_process.json")
    store.save_file(die, config, "assembly_process.json", {"steps": steps})
    _audit(_email(user), die, config, "update", "assembly_process", "steps",
           {"from": len(old.get("steps") or []), "to": len(steps)})
    parts = store.load_file(die, config, "parts.json").get("parts") or []
    return PS.view({"steps": steps}, parts)


@router.post("/{die}/{config}/assembly_process/template")
async def apply_assembly_process_template(request: Request, die: str, config: str):
    """Start the process from a template (owner 2026-12-14: a board-in-a-box or a stand must not begin from the controller's steps).
    Body ``{template, replace}``: the template's steps become the saved steps; saved steps are kept (409) unless ``replace`` is true."""
    from motor_ai_sim.production import process_steps as PS
    user, _prod = access.require_editor(request, die, config)
    body = await _json_or_form(request)
    template = str((body or {}).get("template") or "")
    if template not in PS.TEMPLATES:
        raise HTTPException(status_code=422, detail="template must be one of " + ", ".join(PS.TEMPLATES))
    old = store.load_file(die, config, "assembly_process.json")
    if (old or {}).get("steps") and not bool((body or {}).get("replace")):
        raise HTTPException(status_code=409, detail="this production already has saved steps; send replace: true to overwrite them")
    steps = PS.validate_steps(PS.template_steps(template))
    store.save_file(die, config, "assembly_process.json", {"steps": steps})
    _audit(_email(user), die, config, "update", "assembly_process", "template",
           {"template": template, "from": len((old or {}).get("steps") or []), "to": len(steps)})
    parts = store.load_file(die, config, "parts.json").get("parts") or []
    return PS.view({"steps": steps}, parts)
