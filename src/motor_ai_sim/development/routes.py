from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import math
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from motor_ai_sim import auth, platform_agreement, project_auto_archive, users
from motor_ai_sim.development import access, members, models, self_service, spec_proposals, store, unread
from motor_ai_sim.development.motors import _metric_projection
from motor_ai_sim.development.quote_routes import quote_shared
from motor_ai_sim.development.timeline_routes import timeline_ready
from motor_ai_sim.development import thread_audit, thread_moved
from motor_ai_sim.development.project_uploads import flush_events, queue_event

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/projects", tags=["development-projects"])


def _email(user: dict) -> str:
    return str(user.get("email") or "").strip().lower()


def _author(email: str) -> dict:
    email = str(email or "").strip().lower()
    rec = users.get_user(email) if email else None
    name = str((rec or {}).get("name") or "")
    if "@" in name or email and email in name.lower():
        name = ""
    return {"author_id": hashlib.sha256(email.encode("utf-8")).hexdigest()[:20], "author_display_name": name}


def _customer_legacy_s1(value: Any) -> dict | None:
    if not isinstance(value, dict):
        return None
    answer = {}
    if value.get("status") in ("filled", "not_known_yet", "missing"):
        answer["status"] = value["status"]
    old_value = value.get("value")
    if isinstance(old_value, dict):
        allowed = {"torque_Nm", "speed_rpm", "input_power_W", "output_power_W"}
        safe_value = {}
        for key, item in old_value.items():
            if key not in allowed:
                continue
            if isinstance(item, dict):
                bounds = {name: bound for name, bound in item.items() if name in ("minimum", "maximum")
                          and (bound is None or isinstance(bound, (int, float)) and not isinstance(bound, bool)
                               and math.isfinite(float(bound)))}
                if bounds:
                    safe_value[key] = bounds
            elif item is None or isinstance(item, (int, float)) and not isinstance(item, bool) and math.isfinite(float(item)):
                safe_value[key] = item
        answer["value"] = safe_value
    return answer or None


def _customer_migration_issues(value: Any) -> list[dict]:
    allowed = {
        "s1_range_collapsed_to_maxima": {"1_4"},
        "legacy_power_semantics_preserved": {"1_4.input_power_W", "1_4.output_power_W"},
        "s1_maximum_missing": {"1_4"},
    }
    result = []
    if not isinstance(value, list):
        return result
    for issue in value:
        if not isinstance(issue, dict) or issue.get("code") not in allowed:
            continue
        field = issue.get("field")
        if field not in allowed[issue["code"]]:
            continue
        result.append({"code": issue["code"], "field": field})
    return result


def _customer_spec(value: dict) -> dict:
    out = copy.deepcopy(value)
    if "author_email" in out:
        out.update(_author(out.pop("author_email")))
    draft = out.get("draft")
    if isinstance(draft, dict):
        provenance = draft.get("provenance") if isinstance(draft.get("provenance"), dict) else {}
        def safe_row_map(item: dict) -> list[dict]:
            mappings = item.get("mission_row_index_map", [])
            if not isinstance(mappings, list):
                return []
            return [{"legacy_index": mapping["legacy_index"], "row_id": mapping["row_id"]}
                    for mapping in mappings
                    if isinstance(mapping, dict)
                    and isinstance(mapping.get("legacy_index"), int)
                    and not isinstance(mapping.get("legacy_index"), bool)
                    and mapping["legacy_index"] >= 0
                    and isinstance(mapping.get("row_id"), str)
                    and 0 < len(mapping["row_id"]) <= 128]
        safe_migrations = [
            {"from_schema_version": 1, "to_schema_version": 2,
             "source_revision": item.get("source_revision"),
             "legacy_1_4": _customer_legacy_s1(item.get("legacy_1_4")),
             "mission_row_index_map": safe_row_map(item),
             "acknowledged": bool(item.get("acknowledged")),
             "issues": _customer_migration_issues(item.get("issues", []))}
            for item in provenance.get("schema_migrations", [])
            if isinstance(item, dict) and item.get("from_schema_version") == 1
        ]
        draft["provenance"] = {"schema_migrations": safe_migrations} if safe_migrations else {}
    return out


def _spec_submitted(project_id: str):
    """The newest submitted specification version as ``{version, at}`` (``at`` = ISO UTC stamp), or None.  One small index file; it is a
    derived marker (the stored status is untouched): the web shows stage "spec" + this as "Specification submitted", and an automatic
    calculation launcher can find newly submitted specifications by it."""
    try:
        versions = store.load_json(project_id, "spec/index.json", {"versions": []}).get("versions") or []
        latest = max((v for v in versions if isinstance(v, dict) and isinstance(v.get("version"), int)),
                     key=lambda v: v["version"], default=None)
        if not latest:
            return None
        at = None
        try:
            t = datetime.fromisoformat(str(latest.get("created_at")).replace("Z", "+00:00"))
            at = (t.replace(tzinfo=timezone.utc) if t.tzinfo is None else t.astimezone(timezone.utc)).isoformat()
        except (TypeError, ValueError):
            pass
        return {"version": latest["version"], "at": at}
    except Exception:                                       # noqa: BLE001 - a marker never breaks the list
        return None


def _summary(project: dict, user: dict) -> dict:
    role = access.membership(_email(user), project)
    engineer = access.is_engineer(user) or role in ("owner", "engineer")
    draft = store.load_json(project["id"], "draft.json", {"draft": {"fields": {}, "mission_profile": [], "mission_profile_status": "missing", "production": {}, "provenance": {}}, "revision": 0})
    projection = {k: copy.deepcopy(v) for k, v in project.items() if k not in ("notes", "pending_invites", "cover", "pending_audit", "nda_waived")}
    projection["linked_motors"] = copy.deepcopy(access.visible_motor_links(user, project))      # a trial variant is staff's
    from motor_ai_sim.development import project_tree as TREE
    TREE.apply(projection, TREE.shown(project, store.get_project, lambda parent: access.can_view(user, parent)))
    cover = project.get("cover")
    projection["cover_version"] = cover.get("version") if isinstance(cover, dict) else None     # the image: GET /{id}/cover
    if not engineer:
        owner = projection.get("owner_engineer")
        if owner:
            projection["owner_engineer"] = _author(owner)["author_display_name"]
        projection.pop("project_motor_grants", None)
        projection.pop("grant_removal_candidates", None)
    if not access.is_staff(user):
        projection.pop("motor_history", None)       # the link ledger names every trial variant, unlinked ones too
    if not access.is_engineer(user):
        # who holds a project grant, by address: a grant exists only for an account, so these ledgers are staff's
        projection.pop("project_motor_grants", None)
        projection.pop("grant_removal_candidates", None)
    projection["can_edit"] = bool(engineer)
    projection["can_edit_spec"] = access.can_edit_spec(user, project)
    projection["can_manage_prices"] = access.can_manage_prices(user, project)        # the capability the price switches follow
    projection["can_post_internal"] = access.is_staff(user)                          # the capability of the "Internal (staff only)" switch
    # the shared quote (owner 2026-11-03): only a flag here, never its numbers; it lives in GET /{id}/quote
    projection["quote_shared"] = quote_shared(user, project)
    # the project timeline (owner 2026-11-03): only a flag here; plan and forecast live in GET /{id}/timeline
    projection["timeline_ready"] = timeline_ready(user, project)
    projection["completeness"] = models.completeness(draft.get("draft", {}))
    projection["spec_submitted"] = _spec_submitted(project["id"])
    moved = thread_moved.moved_to(project)
    if moved is not None:                # the cut-over freeze: only then the key, and only the link
        projection[thread_moved.KEY] = {"url": moved}
    if access.is_staff(user):            # the legacy internal notes field (kept as the migration backup; the page shows them as thread messages) are MOTRES staff's: a customer who owns the project never gets them (owner 2026-11-06)
        projection["notes"] = project.get("notes", "")
    # Only expose the current caller's member record to customers.
    if not access.is_engineer(user):
        projection["members"] = [m for m in members.effective(project) if members.address(m) == _email(user)]
    # the price switches (owner 2026-11-22): a project owner or an admin manages them, so they get the minimal list the Members dialog
    # needs - address, role, flag - for the members AND the pending invites; never the notes or the grant ledgers.  Which of them are
    # still invites is for staff, as in the answer to an invitation: anybody else gets one list in the order of the addresses
    if access.can_manage_prices(user, project):
        projection["member_switches"] = [
            {"email": str(m.get("email") or "").lower(), "role": m.get("role"), "pending": pending,
             "sees_prices": m.get("role") == "owner" or m.get("sees_prices") is True}
            for pending, rows in ((False, members.own(project)), (True, project.get("pending_invites", [])))
            for m in rows if isinstance(m, dict) and m.get("email")]
        if not access.is_staff(user):
            projection["member_switches"] = sorted(({k: v for k, v in m.items() if k != "pending"} for m in projection["member_switches"]),
                                                   key=lambda m: m["email"])
    return projection


def _with_unread(summary: dict, user: dict, started) -> dict:
    """Add ``unread_messages``: the project-thread messages this user has not read yet."""
    try:
        summary["unread_messages"] = len(unread.unread_ids(str(summary.get("id") or ""), _email(user), started=started, user=user))
    except Exception:                                       # noqa: BLE001 - a badge never breaks the list
        log.warning("unread count failed for %s", summary.get("id"), exc_info=True)
        summary["unread_messages"] = 0
    return summary


def _find_project_id(project_id: str):
    if not store.valid_id(project_id):
        raise HTTPException(status_code=404, detail="Project not found")


def _safe_comparison(value: Any) -> dict:
    result = _metric_projection(value)
    if not isinstance(value, dict):
        return result
    temperatures = value.get("temperatures_c")
    if isinstance(temperatures, dict):
        import math
        temperature_names = {"coil", "coils", "stator", "rotor", "magnet", "magnets",
                             "bearing", "bearings", "winding", "windings", "ambient",
                             "housing", "stator_core", "rotor_core", "sleeve", "liner",
                             "insulation", "enamel", "slot_fill", "gap_air", "pocket_air",
                             "shaft", "coolant"}
        numeric = {str(name): number for name, number in temperatures.items()
                   if str(name).casefold() in temperature_names
                   and isinstance(number, (int, float)) and not isinstance(number, bool)
                   and math.isfinite(float(number))}
        if numeric:
            result["temperatures_c"] = numeric
    for key in ("line_peak_physical", "demag", "loss_total_partial", "mass_partial"):
        if isinstance(value.get(key), bool):
            result[key] = value[key]
    for key in ("line_peak_provenance", "line_peak_source", "line_peak_reason"):
        item = value.get(key)
        if isinstance(item, str) and len(item) <= 48 and item.replace(".", "").replace("_", "").isalnum():
            result[key] = item
    return result


def _fingerprint(value: Any) -> str | None:
    if value is None:
        return None
    try:
        encoded = json.dumps(value, sort_keys=True, separators=(",", ":"),
                             ensure_ascii=True, default=str).encode("utf-8")
        if len(encoded) > 16384:
            return None
    except (TypeError, ValueError):
        return None
    return hashlib.sha256(encoded).hexdigest()


def _safe_provenance(value: Any, *, default_source: str | None = None) -> dict:
    """Keep a small provenance witness; never persist geometry or solver payloads."""
    value = value if isinstance(value, dict) else {}
    source = value.get("source") or value.get("result_provenance") or default_source
    source = str(source)[:64] if isinstance(source, str) else ""
    explicit_kind = value.get("kind")
    if explicit_kind not in {"estimate", "solve", "unknown"}:
        explicit_kind = "estimate" if source == "configure_interpolation" else (
            "solve" if source in {"fem", "solver", "simulation", "solve"} else "unknown")
    out = {"kind": explicit_kind}
    if source:
        out["source"] = source
    for key in ("run_id", "revision", "solver_version"):
        item = value.get(key)
        if isinstance(item, (str, int)) and not isinstance(item, bool):
            out[key] = str(item)[:64]
    for key in ("input_fingerprint", "geometry_fingerprint", "materials_fingerprint"):
        item = value.get(key)
        if isinstance(item, str) and re.fullmatch(r"[0-9a-fA-F]{64}", item):
            out[key] = item.lower()
        elif item is not None:
            digest = _fingerprint(item)
            if digest:
                out[key] = digest
    for key, source_key in (("geometry_fingerprint", "geometry"),
                            ("materials_fingerprint", "materials")):
        if key not in out and isinstance(value.get(source_key), (dict, list)):
            digest = _fingerprint(value[source_key])
            if digest:
                out[key] = digest
    return out


def _resolved_catalog_scope(die: str, config: str) -> dict:
    """Canonicalize one catalog identity while preserving unavailable origins."""
    if not die or not config:
        return {"kind": "catalog", "die": die[:160], "config": config[:120],
                "grant_key": f"{die[:160]}/{config[:120]}"}
    try:
        from motor_ai_sim.routes import family
        from motor_ai_sim.development.motors import _canonical_entry_name
        entries = family._iter_die_entries()
        match = next((entry for entry in entries
                      if str(entry.get("layer") or "") in {"shared", "published"}
                      and (_canonical_entry_name(entry).casefold() == die.casefold()
                           or str(entry.get("name") or "").casefold() == die.casefold())), None)
        if match is not None:
            canonical = _canonical_entry_name(match)
            alias = str(match.get("name") or "")
            directory = Path(str(match.get("dir") or "")).resolve()
            if Path(str(family._die_dir(alias))).resolve() != directory:
                match = None
            path = directory / f"{config}.yaml"
        if match is not None:
            if path.is_file():
                return {"kind": "catalog", "die": canonical, "config": config,
                        "grant_key": f"{canonical}/{config}"}
            # Keep the catalog origin through a deleted/unavailable source.
            return {"kind": "catalog", "die": canonical, "config": config,
                    "grant_key": f"{canonical}/{config}"}
    except Exception:
        pass
    return {"kind": "catalog", "die": die[:160], "config": config[:120],
            "grant_key": f"{die[:160]}/{config[:120]}"}


def _catalog_origin(machine: dict, supplied: Any = None, *,
                    allow_unresolved_claim: bool = False) -> dict:
    """Resolve origin from the machine; a client scope may only corroborate it."""
    supplied = supplied if isinstance(supplied, dict) else {}
    machine_die = str(machine.get("die_name") or "").strip()
    machine_config = str(machine.get("config_name") or "").strip()
    supplied_catalog = supplied.get("kind") == "catalog"
    supplied_die = str(supplied.get("die") or "").strip() if supplied_catalog else ""
    supplied_config = str(supplied.get("config") or "").strip() if supplied_catalog else ""

    if machine_die or machine_config:
        origin = _resolved_catalog_scope(machine_die, machine_config)
        if supplied_catalog:
            claimed = _resolved_catalog_scope(supplied_die, supplied_config)
            equivalent = (str(origin.get("die") or "").casefold()
                          == str(claimed.get("die") or "").casefold()
                          and str(origin.get("config") or "") == str(claimed.get("config") or ""))
            if not equivalent:
                # Only admins may use a persisted scope to resolve an older
                # alias/canonical ambiguity after the source disappears.
                # Engineers need a frozen machine identity that is already
                # canonical, so a forged legacy machine A + scope B cannot
                # borrow engineer B's grant.
                if (allow_unresolved_claim and not _catalog_source_exists(origin)
                        and supplied_config == machine_config
                        and supplied_die and supplied.get("grant_key") == f"{supplied_die}/{supplied_config}"):
                    return {"kind": "catalog", "die": supplied_die,
                            "config": supplied_config,
                            "grant_key": f"{supplied_die}/{supplied_config}"}
                # Legacy forged/malformed rows fail closed on every read.
                return {"kind": "catalog", "die": "", "config": "", "grant_key": ""}
        return origin
    if supplied_catalog:
        # A restored detached workspace has no catalog names of its own. Keep
        # its previously persisted stable origin so resaving cannot weaken it.
        return _resolved_catalog_scope(supplied_die, supplied_config)
    return {"kind": "project"}


def _catalog_source_exists(origin: dict) -> bool:
    """Whether the frozen origin still has an exact catalog config file."""
    try:
        from motor_ai_sim.routes import family
        from motor_ai_sim.development.motors import _canonical_entry_name
        die, config = str(origin.get("die") or ""), str(origin.get("config") or "")
        if not die or not config:
            return False
        for entry in family._iter_die_entries():
            if (str(entry.get("layer") or "") not in {"shared", "published"}
                    or _canonical_entry_name(entry).casefold() != die.casefold()):
                continue
            directory = Path(str(entry.get("dir") or "")).resolve()
            # Existence is a property of the canonical catalog entry itself.
            # An ordinary workspace shadow may make its alias non-actionable,
            # but it does not turn the published source into a deleted archive.
            # Keep the source-present path active so `_catalog_visible` applies
            # the ordinary shadow and grant checks and fails closed.
            if (directory / f"{config}.yaml").is_file():
                return True
        return False
    except Exception:
        # An inspection failure is not evidence that the source was removed;
        # keep the ordinary visibility path authoritative.
        return True


def _catalog_visible(request: Request, origin: dict) -> bool:
    if origin.get("kind") != "catalog":
        return True
    try:
        from motor_ai_sim import motor_access
        from motor_ai_sim.routes import family
        from motor_ai_sim.development.motors import _canonical_entry_name, _ordinary_alias_for_canonical
        die, config = str(origin.get("die") or ""), str(origin.get("config") or "")
        alias = _ordinary_alias_for_canonical(family, die)
        if not alias:
            return False
        entry = next((item for item in family._iter_die_entries()
                      if str(item.get("name") or "") == alias
                      and _canonical_entry_name(item).casefold() == die.casefold()), None)
        if not entry:
            return False
        path = Path(str(entry.get("dir"))) / f"{config}.yaml"
        if not path.is_file():
            return False
        authorization = request.headers.get("authorization")
        family._require_die_access(alias, authorization, config)
        return bool(path.is_file() and motor_access.config_visible(
            motor_access.catalog_access(authorization),
            alias, config, path, layer=entry.get("layer")))
    except Exception:
        return False


def _snapshot_catalog_visible(request: Request, user: dict, origin: dict) -> bool:
    """Apply ordinary source checks, with narrow recovery for a missing archive source."""
    if origin.get("kind") != "catalog":
        return True
    # If the source is still present, ordinary identity, visibility, and grant
    # checks remain authoritative, including hidden published-name shadows.
    if _catalog_source_exists(origin):
        return _catalog_visible(request, origin)
    die, config = str(origin.get("die") or ""), str(origin.get("config") or "")
    if (not die or not config
            or origin.get("grant_key") != f"{die}/{config}"):
        return False
    role = str(user.get("role") or "").strip().lower()
    if role == "admin":
        return True
    if role != "engineer":
        return False
    try:
        from motor_ai_sim import motor_access
        authorization = request.headers.get("authorization")
        grants = motor_access.catalog_access(authorization).get("configs") or frozenset()
        return motor_access.config_grant_key(die, config) in grants
    except Exception:
        return False


def _safe_results(results: Any) -> list[dict]:
    if not isinstance(results, list):
        return []
    allowed_kinds = {"thermal", "rotor_stress", "modes", "critical_speeds",
                     "coupled", "em", "duty_cycle", "duty"}
    safe = []
    for item in results:
        if not isinstance(item, dict):
            continue
        row = {}
        if isinstance(item.get("duty"), str):
            row["duty"] = item["duty"][:120]
        if isinstance(item.get("has_result"), bool):
            row["has_result"] = item["has_result"]
        point = item.get("operating_point") if isinstance(item.get("operating_point"), dict) else {}
        row["operating_point"] = {k: point[k] for k in ("rpm", "current_arms", "gamma_deg")
                                   if isinstance(point.get(k), (int, float)) and not isinstance(point.get(k), bool)
                                   and __import__("math").isfinite(float(point[k]))}
        if point.get("mode") in ("motor", "generator"):
            row["operating_point"]["mode"] = point["mode"]
        row["electromagnetic"] = _metric_projection(item.get("electromagnetic"))
        stored = item.get("stored_results") if isinstance(item.get("stored_results"), dict) else {}
        row["stored_results"] = {str(name): _metric_projection(value) for name, value in stored.items()
                                  if str(name).casefold() in allowed_kinds and isinstance(value, dict)}
        raw_comparison = item.get("comparison") if isinstance(item.get("comparison"), dict) else {}
        row["comparison"] = _safe_comparison(raw_comparison)
        default_source = item.get("result_provenance")
        if not isinstance(default_source, str):
            default_source = raw_comparison.get("result_provenance")
        row["provenance"] = _safe_provenance(item.get("provenance"),
                                              default_source=default_source)
        safe.append(row)
    return safe


@router.get("/{project_id}/snapshots")
def list_snapshots(request: Request, project_id: str):
    user, project, role = access.require_project(request, project_id)
    from motor_ai_sim.development.motors import _key
    shown = [m for m in access.visible_motor_links(user, project) if isinstance(m, dict)]
    trials = {_key(str(m.get("die") or ""), str(m.get("config") or "")) for m in project.get("linked_motors") or []
              if isinstance(m, dict) and m not in shown}            # the history of a trial variant is staff's like the variant
    rows = []
    for item in store.list_snapshots(project_id):
        machine = item.get("machine") if isinstance(item.get("machine"), dict) else {}
        origin = _catalog_origin(machine, item.get("access_scope"),
                                 allow_unresolved_claim=str(user.get("role") or "").lower() == "admin")
        if not _snapshot_catalog_visible(request, user, origin):
            continue
        if trials & {_key(str(origin.get("die") or ""), str(origin.get("config") or "")),
                     _key(str(machine.get("die_name") or ""), str(machine.get("config_name") or ""))}:
            continue
        public = {k: item.get(k) for k in ("id", "created_at", "author_id", "author_display_name", "note", "source")}
        if not public.get("author_display_name"):
            public["author_display_name"] = ""
        from motor_ai_sim.development.motors import _motor_dimensions_docs
        dimensions = _motor_dimensions_docs(machine.get("die") or {}, machine.get("configuration") or {})
        public.update({"die": machine.get("die_name"), "config": machine.get("config_name"),
                       "label": machine.get("label") or "Configuration history", **dimensions})
        results = _safe_results(item.get("results"))
        public.update({"kind": "history", "results": results})
        rows.append(public)
    return {"snapshots": rows}



def _readable_project(request: Request, project_id: str):
    _find_project_id(project_id)
    user, project, role = access.require_project(request, project_id)
    project_auto_archive.visit(user, project)
    return user, project, role


@router.get("/schema")
def get_schema(request: Request):
    access.require_signed_in(request)
    raw_version = request.query_params.get("version")
    if raw_version is None:
        return models.schema()
    if raw_version not in ("1", "2"):
        raise HTTPException(status_code=422, detail="version must be 1 or 2")
    return models.schema(int(raw_version))


@router.get("")
def list_projects(request: Request):
    user = access.require_signed_in(request)
    visible = [p for p in store.list_projects() if access.can_view(user, p)]
    started = unread.since()
    return {"projects": [_with_unread(_summary(p, user), user, started) for p in visible]}


@router.get("/membership")
def project_membership(request: Request):
    """Cheap navigation gate: consult one index, never enumerate project docs."""
    user = access.require_signed_in(request)
    return {"has_projects": bool(store.membership_projects(_email(user)))}


@router.post("")
async def create_project(request: Request):
    """Any signed-in account opens a project (owner 2026-10-30).  Staff (admin / engineer) may name the id, the status and the
    members; every other account gets a project of its own: it is the project OWNER, the id comes from the title, the status is
    "spec", and the number of open projects it owns is limited (``self_service``)."""
    user = access.require_signed_in(request)
    platform_agreement.require_accepted(user)       # starting a development (428 until the company accepted; staff exempt)
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Expected JSON object")
    return _summary(create_project_for(user, body), user)


def _require_data_agreement(user: dict) -> None:
    """A customer sees the Platform Agreement (AI training on FREE data) before a project starts and before its specification goes to us,
    owner 2026-11-05: MOTRES runs the simulations for now, so the gate at a job start alone would never reach a customer.  Same switch,
    same 428 and same dialog as the simulation gate; staff and MOTRES's own accounts are never gated."""
    platform_agreement.require_agreement_at_simulation(_email(user), user.get("role") or "")


def _mail_who(project: dict, user: dict) -> str:
    """Whose project a staff mail is about, for its subject: the company given with the project, the account's company, else its e-mail."""
    company = project.get("customer_org") or (platform_agreement.company_of(_email(user)) or {}).get("name")
    return " ".join(str(company or _email(user)).split())[:80]


def _notify_staff(subject: str, project_id: str, user: dict) -> None:
    """One internal mail when a customer opens a project or submits a specification, so no request waits for the daily report.  Staff's own
    actions send nothing, and mail trouble never blocks the customer.  Both callers also send the owner's decision mail
    (``owner_decision_mail``), so this one leaves only when the staff address is another person's."""
    if access.is_engineer(user):
        return
    try:
        from motor_ai_sim import auth_email as E, nda
        from motor_ai_sim.development import owner_decision_mail
        to = nda.admin_address()
        if not to or to.strip().lower() == owner_decision_mail.owner_address().strip().lower():
            return                                          # the same person gets the decision mail of this very event
        project = store.get_project(project_id) or {}
        body = "\n".join((subject, "", f"Project: {project.get('title') or project_id}", f"Company: {project.get('customer_org') or '-'}",
                          f"Account: {_email(user)}", "", f"{E.app_url()}/projects/{project_id}/specification", ""))
        mail_subject = f"[AeroStator] {subject}: {project.get('title') or project_id}, {_mail_who(project, user)}"
        from motor_ai_sim.digest import notices
        if notices.enabled():
            notices.enqueue(to, "project-admin", mail_subject, body, project_id=project_id,
                            identity=f"staff:{subject}:{project_id}:{body}", valid={"project_id": project_id})
        else:
            E.send(to, mail_subject, body, kind="project-admin")
    except Exception:                                       # noqa: BLE001 - never block the customer
        log.warning("project mail to staff failed for %s", project_id, exc_info=True)


def create_project_for(user: dict, body: dict, *, audit_details: dict | None = None, auto_named: bool = False) -> dict:
    """The work of ``POST /api/projects`` for a resolved caller (the web session, or an MCP agent acting for its owner -
    ``spec_order.create_order``): the stored project record.  Raises ``HTTPException`` (428 agreement, 429 limit, 422, 409)."""
    staff = access.is_engineer(user)
    from motor_ai_sim.development import project_type as PT
    try:  # the project type: staff choose it here (a customer's project is a motor project; the other types are internal)
        kind = PT.parse(body.get(PT.KEY)) if staff and not auto_named else None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    from motor_ai_sim.development import project_tree as TREE
    try:                                                # staff may create a project as a part of another one
        parent = TREE.parse(body.get(TREE.KEY)) if staff and not auto_named else ""
        if parent:
            TREE.check("", parent, store.list_projects())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    if staff and auto_named:
        # the assistant creates the project for staff too: named like a customer's, then from its specification
        body = {"title": self_service.NEW_PROJECT_TITLE, "customer_org": body.get("customer_org")}
    platform_agreement.require_accepted(user)
    _require_data_agreement(user)
    if not staff:
        # a customer cannot choose the members, the status or the engineer in charge
        # nor the name: we name the project from its specification (owner 2026-11-07)
        body = {"title": self_service.NEW_PROJECT_TITLE, "customer_org": body.get("customer_org")}
        if self_service.limit_reached(user):
            limit = self_service.limit_of(user)          # this account's own limit (default or admin override)
            raise HTTPException(status_code=429, detail={
                "code": self_service.LIMIT_CODE, "limit": limit,
                "message": f"You can have up to {limit} open projects; close one to open another."})
    requested_id = str(body.get("id") or "").strip().lower()
    if requested_id and not store.valid_id(requested_id):
        raise HTTPException(status_code=422, detail="id must be a lowercase slug")
    if requested_id:
        ids = iter([requested_id])
    else:
        ids = self_service.candidate_ids(str(body.get("title") or "") if staff and not auto_named
                                         else self_service.new_project_seed())
    project = None
    for project_id in ids:
        try:
            project = models.project_record(project_id, body, _email(user))
            if not staff or auto_named:
                project["auto_title"] = True
                project["owner_engineer"] = ""           # nobody is in charge yet; Motres staff see every project and pick it up
            if kind:
                PT.apply(project, kind)                 # a motor project carries no key: byte-identical to before
            TREE.apply(project, parent)                 # a main project carries no key either
            store.create_project(project)
            break
        except FileExistsError:
            project = None                              # taken (or lost a race): the next suffix, or 409 for a named id
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
    if project is None:
        raise HTTPException(status_code=409, detail="Project already exists")
    project_id = project["id"]
    store.save_json(project_id, "draft.json", {"draft": {"schema_version": 2, "fields": {}, "mission_profile": [], "mission_profile_status": "missing", "production": {}, "provenance": {}}, "schema_version": 2, "revision": 0, "version": None, "updated_at": project["created_at"]})
    # the audit row is what the owner's daily report lists ("project created by the customer")
    store.append_audit(project_id, _email(user), "create", "project", project_id,
                       ({} if staff else {"self_service": True}) | dict(audit_details or {})
                       | ({} if PT.is_motor(project) else {PT.KEY: PT.of(project)}))
    _notify_staff("New customer project", project_id, user)
    from motor_ai_sim.development import owner_decision_mail      # the owner's own decision mail (owner 2026-12-10); never raises
    owner_decision_mail.project_created(user, project_id, project)
    return project


@router.get("/{project_id}")
def get_project(request: Request, project_id: str):
    _, project, _ = _readable_project(request, project_id)
    user = access.require_signed_in(request)
    store.append_audit(project_id, _email(user), "read", "project", project_id, {})
    return _with_unread(_summary(project, user), user, unread.since())


@router.patch("/{project_id}")
async def update_project(request: Request, project_id: str):
    user, project, role = access.require_project(request, project_id, edit=True)
    return write_project(user, project_id, project, role, await request.json())


def write_project(user: dict, project_id: str, project: dict, role: str | None, body: dict, via: str = "") -> dict:
    """The save of ``update_project``; the caller let the person in as an editor of this project.  ``via``: who wrote it for the person (the assistant), for the audit."""
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Expected JSON object")
    allowed = {"title", "customer_org", "owner_engineer", "status", "notes", "project_type", "parent_project"}
    if set(body) - allowed:
        raise HTTPException(status_code=422, detail="Unsupported project fields")
    from motor_ai_sim.development import project_type as PT
    type_from = PT.of(project)
    if PT.KEY in body:
        # the type swaps the whole specification form: a global admin only (coordinator 2026-11-23)
        if not PT.is_admin(user):
            raise HTTPException(status_code=403, detail="Admin access required for the project type")
        try:
            kind = PT.parse(body.pop(PT.KEY)) or PT.MOTOR
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
    else:
        kind = None
    from motor_ai_sim.development import project_tree as TREE
    parent = None
    if TREE.KEY in body:                                # where the project hangs in the tree: MOTRES staff's
        if not access.is_engineer(user):
            raise HTTPException(status_code=403, detail="Engineer access required for the parent project")
        try:
            parent = TREE.parse(body.pop(TREE.KEY))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
    from motor_ai_sim.development import status_change_allowed
    if "status" in body and (not (access.is_engineer(user) or role in ("owner", "engineer"))
                             or not status_change_allowed(access.is_engineer(user), str(project.get("status") or "spec"),
                                                          str(body["status"]))):
        # the stage of a project is MOTRES staff's; a customer owner may only close his own open project (owner 2026-11-06)
        raise HTTPException(status_code=403, detail="Engineer access required for status changes")
    if "notes" in body and not access.is_staff(user):
        raise HTTPException(status_code=403, detail="Engineer access required for notes")
    if "owner_engineer" in body and not access.is_engineer(user):
        raise HTTPException(status_code=403, detail="Admin or engineer access required")
    if "title" in body and not access.is_engineer(user):
        raise HTTPException(status_code=403, detail="Engineer access required for the project name")
    for key in ("title", "customer_org", "owner_engineer", "notes"):
        if key in body and not isinstance(body[key], str):
            raise HTTPException(status_code=422, detail=f"{key} must be text")
    if "title" in body and not body["title"].strip():
        raise HTTPException(status_code=422, detail="title cannot be empty")

    def mutate(d):
        d.update(body)
        if "title" in body:
            d["auto_title"] = False                     # a name staff gave stays
        if kind is not None:
            PT.apply(d, kind)
        if parent is not None:
            TREE.apply(d, parent)
        d["updated_at"] = models.now()
    from motor_ai_sim.development.motors import transaction
    with transaction():
        if parent:
            try:
                TREE.check(project_id, parent, store.list_projects())
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc))
        store.mutate_project(project_id, mutate)
    changed = sorted(body) + ([PT.KEY] if kind is not None else []) + ([TREE.KEY] if parent is not None else [])
    store.append_audit(project_id, _email(user), "update", "project", project_id,
                       {"fields": sorted(changed)} | ({PT.KEY: {"from": type_from, "to": kind}} if kind is not None else {}) | ({"via": via} if via else {}))
    return _summary(store.get_project(project_id), user)


def _draft_wrapper(project_id: str) -> dict:
    return store.load_json(project_id, "draft.json", {"draft": {"fields": {}, "mission_profile": [], "mission_profile_status": "missing", "production": {}, "provenance": {}}, "revision": 0, "version": None})


def _versions(project_id: str) -> list[dict]:
    return [{k: v for k, v in item.items() if k != "draft"}
            for item in _versions_full(project_id)]


@router.get("/{project_id}/spec")
def get_spec(request: Request, project_id: str):
    user, _, _ = _readable_project(request, project_id)
    versions = _versions(project_id)
    wrapper = _draft_wrapper(project_id)
    store.append_audit(project_id, _email(user), "read", "spec_draft", "draft", {})
    stored_draft = wrapper.get("draft", {"fields": {}, "mission_profile": [], "mission_profile_status": "missing", "production": {}, "provenance": {}})
    schema_version = wrapper.get("schema_version", stored_draft.get("schema_version", 1))
    if int(schema_version) >= 2:
        stored_draft = models.lift_legacy_depth(stored_draft)  # a 3_1 depth shows as the 3_6 immersion depth; nothing is lost
        stored_draft = models.with_defaults(stored_draft)  # prototypes = 1 until the customer changes it (counted as filled)
        try:  # a free-text controller that IS a catalogue entry is linked to it; no other value is touched
            from motor_ai_sim.inverter import controller_catalog
            stored_draft = controller_catalog.link_catalog_controller(stored_draft)
        except Exception:  # noqa: BLE001 - an unreadable catalogue must never hide the specification
            pass
    shown = _customer_spec({"draft": stored_draft})["draft"] if not access.is_engineer(user) else copy.deepcopy(stored_draft)
    fills = spec_proposals.live_fills(wrapper)        # values the assistant filled and the user has not changed since
    if fills:
        shown.setdefault("provenance", {})["assistant_fills"] = fills
    elif isinstance(shown.get("provenance"), dict):
        shown["provenance"].pop("assistant_fills", None)
    return {"draft": shown,
            "revision": wrapper.get("revision", 0), "version": wrapper.get("version"), "schema_version": schema_version,
            "schema": models.schema(int(schema_version)), "completeness": models.completeness(wrapper.get("draft", {})), "versions": [_customer_spec(v) for v in versions],
            "submitted": _submitted_state(project_id, wrapper)}


@router.post("/{project_id}/spec/migration/preview")
async def preview_spec_migration(request: Request, project_id: str):
    user, _, _ = access.require_spec_editor(request, project_id)
    wrapper = _draft_wrapper(project_id)
    draft = wrapper.get("draft", {})
    version = int(wrapper.get("schema_version", draft.get("schema_version", 1)))
    if version >= 2:
        raise HTTPException(status_code=409, detail="Specification already uses schema version 2")
    from motor_ai_sim.development import migrations
    preview = migrations.preview_v1_to_v2(draft, source_revision=int(wrapper.get("revision", 0)))
    if not access.is_engineer(user):
        preview = copy.deepcopy(preview)
        preview["draft"] = _customer_spec({"draft": preview["draft"]})["draft"]
    return {"preview": preview, "revision": wrapper.get("revision", 0)}


@router.post("/{project_id}/spec/migration/apply")
async def apply_spec_migration(request: Request, project_id: str):
    user, _, _ = access.require_spec_editor(request, project_id)
    body = await request.json()
    if not isinstance(body, dict) or isinstance(body.get("revision"), bool) or not isinstance(body.get("revision"), int):
        raise HTTPException(status_code=422, detail="revision must be an integer")
    expected = body["revision"]
    acknowledge = body.get("acknowledge_point", False)
    if not isinstance(acknowledge, bool):
        raise HTTPException(status_code=422, detail="acknowledge_point must be boolean")
    from motor_ai_sim import json_store
    from motor_ai_sim.development import migrations
    path = store._file(project_id, "draft.json")
    ensure = getattr(store, "ensure_writable", None)
    if ensure:
        try:
            ensure()
        except OSError as exc:
            raise HTTPException(status_code=503, detail="Project store is read-only") from exc
    result = {}
    no_op = False
    with json_store.lock_for(path):
        current = json_store.read_json(path, {"draft": {}, "revision": 0, "schema_version": 1})
        draft = current.get("draft", {})
        current_version = int(current.get("schema_version", draft.get("schema_version", 1)))
        if current_version >= 2:
            records = draft.get("provenance", {}).get("schema_migrations", [])
            already_applied = any(isinstance(item, dict) and item.get("from_schema_version") == 1
                                  and item.get("source_revision") == expected
                                  and item.get("source_sha256") == body.get("source_sha256")
                                  for item in records) and int(current.get("revision", 0)) == expected + 1
            if already_applied:
                result.update(current)
                no_op = True
            else:
                raise HTTPException(status_code=409, detail="Specification already uses schema version 2")
        if result:
            pass
        elif int(current.get("revision", 0)) != expected:
            raise HTTPException(status_code=409, detail={"message": "Draft changed; request a new migration preview", "revision": current.get("revision", 0)})
        if result:
            pass
        else:
            preview = migrations.preview_v1_to_v2(draft, source_revision=expected)
            if body.get("source_sha256") != preview["source_sha256"]:
                raise HTTPException(status_code=409, detail="Draft differs from migration preview")
            try:
                migrated = migrations.apply_acknowledgement(preview, acknowledge)
                normalized = models.normalize_draft(migrated)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc))
            current.update({"draft": normalized, "schema_version": 2, "revision": expected + 1, "updated_at": models.now()})
            json_store.atomic_write_json(path, current)
            result.update(current)
    if not no_op:
        store.append_audit(project_id, _email(user), "migrate", "spec_draft", "draft", {"from_schema_version": 1, "to_schema_version": 2, "revision": result["revision"]})
    response_draft = result["draft"] if access.is_engineer(user) else _customer_spec({"draft": result["draft"]})["draft"]
    return {"draft": response_draft, "revision": result["revision"], "schema_version": 2, "completeness": models.completeness(result["draft"])}


def _controller_authors(doc: dict, user: dict) -> dict:
    """Staff see who saved by address; every other member a display name only, as for the motor specification (``_author``).
    The stored files keep the full attribution."""
    if access.is_engineer(user):
        return doc
    out = copy.deepcopy(doc)
    if out.get("updated_by"):
        out["updated_by"] = _author(out["updated_by"])["author_display_name"]
    for row in out.get("history") or []:
        if isinstance(row, dict) and row.get("by"):
            row["by"] = _author(row["by"])["author_display_name"]
    return out


def _controller_project(project: dict) -> None:
    from motor_ai_sim.development import project_type as PT
    if PT.of(project) != PT.CONTROLLER:
        raise HTTPException(status_code=404, detail="This is not a controller project")


@router.get("/{project_id}/controller-spec")
def get_controller_spec(request: Request, project_id: str):
    """The controller specification of a controller project, its schema and the last changes (newest first)."""
    from motor_ai_sim.development import controller_spec as CS
    user, project, _ = _readable_project(request, project_id)
    _controller_project(project)
    doc = store.load_json(project_id, CS.FILE, None) or CS.empty()
    doc = {**doc, "fields": CS.stored(doc.get("fields"))}  # an earlier one-value answer reads into its column
    path = store.path_for(project_id) / CS.HISTORY
    history = []
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines()[-50:]:
            try:
                history.append(json.loads(line))
            except ValueError:
                continue
    return _controller_authors({**doc, "schema": CS.schema(), "history": history[::-1], "can_edit": access.can_edit_spec(user, project),
                                "can_edit_results": access.is_engineer(user)}, user)


@router.put("/{project_id}/controller-spec")
async def put_controller_spec(request: Request, project_id: str):
    """Save the whole ``fields`` map at ``revision`` (409 when somebody saved in between); the change is recorded field by field.
    The requirements (Specification tab) are changed by the project owner and admins, the model / measured results (Controller sim
    tab) by MOTRES staff (owner 2026-11-23); a save that touches a side the caller may not change is refused whole (403)."""
    user, project, _ = _readable_project(request, project_id)
    _controller_project(project)
    if not any(_controller_may(user, project).values()):
        raise HTTPException(status_code=403, detail="Only the project owner or an admin can edit the specification")
    return save_controller_spec_for(user, project, await request.json())


def _controller_may(user: dict, project: dict) -> dict[str, bool]:
    return {"requirements": access.can_edit_spec(user, project), "results": access.is_engineer(user)}


def save_controller_spec_for(user: dict, project: dict, body: Any, *, audit_details: dict | None = None) -> dict:
    """The work of ``PUT /{id}/controller-spec`` for a resolved caller; the help assistant's card saves through here too."""
    from motor_ai_sim.development import controller_spec as CS
    project_id, may = project["id"], _controller_may(user, project)
    if not isinstance(body, dict) or set(body) - {"fields", "revision"}:
        raise HTTPException(status_code=400, detail="Expected {fields, revision}")
    try:
        fields = CS.normalize(body.get("fields"))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    expected = body.get("revision")
    out: dict = {}

    def edit(doc):
        if not doc:
            doc.update(CS.empty())
        if not isinstance(expected, int) or isinstance(expected, bool) or expected != int(doc.get("revision") or 0):
            raise HTTPException(status_code=409, detail={"message": "The controller specification changed; reload it",
                                                          "revision": doc.get("revision") or 0})
        before = CS.stored(doc.get("fields"))
        out["changes"] = CS.changes(before, fields)
        refused = sorted(side for side in CS.change_scope(before, fields) if not may[side])
        if refused:
            raise HTTPException(status_code=403, detail=("Only the project owner or an admin can change the requirements"
                                                         if "requirements" in refused else
                                                         "Only MOTRES engineers and admins enter model and measured results"))
        if not out["changes"]:
            return
        doc.update(fields=fields, revision=int(doc.get("revision") or 0) + 1, updated_at=models.now(), updated_by=_email(user),
                   schema_version=CS.schema()["schema_version"])
    doc = store.mutate_json(project_id, CS.FILE, edit, default={})
    if out["changes"]:
        store.append_jsonl(project_id, CS.HISTORY, {"revision": doc["revision"], "at": doc["updated_at"], "by": _email(user),
                                                    "changes": out["changes"]})
        store.append_audit(project_id, _email(user), "update", "controller_spec", "controller_spec",
                           {"revision": doc["revision"], "fields": [c["field"] for c in out["changes"]]} | dict(audit_details or {}))
    # the normalized fields on EVERY answer, a no-op save too (its stored file may still hold an earlier shape; Astra on #834)
    return _controller_authors({**doc, "fields": fields, "changed": [c["field"] for c in out["changes"]]}, user)


def _typed_kind(project: dict) -> str:
    """The data-file specification of a propeller / other project (``typed_spec``); 404 for every other type."""
    from motor_ai_sim.development import project_type as PT
    from motor_ai_sim.development import typed_spec as TS
    kind = PT.of(project)
    if kind not in TS.KINDS:
        raise HTTPException(status_code=404, detail="This project has no propeller or other specification")
    return kind


def _typed_answer(kind: str, doc: dict, values: dict) -> dict:
    from motor_ai_sim.development import typed_spec as TS
    return {**doc, "kind": kind, "fields": values, "checks": TS.checks(kind, values), "completeness": TS.completeness(kind, values)}


@router.get("/{project_id}/type-spec")
def get_type_spec(request: Request, project_id: str):
    """The specification of a propeller or other project (owner 2026-12-13): the answers, the schema, the cross-field checks, what
    is answered of the required fields and the last changes (newest first)."""
    from motor_ai_sim.development import typed_spec as TS
    user, project, _ = _readable_project(request, project_id)
    kind = _typed_kind(project)
    doc = store.load_json(project_id, TS.file_name(kind), None) or TS.empty(kind)
    path = store.path_for(project_id) / TS.history_name(kind)
    history = []
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines()[-50:]:
            try:
                history.append(json.loads(line))
            except ValueError:
                continue
    return _controller_authors({**_typed_answer(kind, doc, TS.stored(kind, doc.get("fields"))), "schema": TS.schema(kind),
                                "history": history[::-1], "can_edit": access.can_edit_spec(user, project)}, user)


@router.put("/{project_id}/type-spec")
async def put_type_spec(request: Request, project_id: str):
    """Save the whole ``fields`` map at ``revision`` (409 when somebody saved in between), the project owner and admins only (the
    rule of every specification); the change is recorded field by field in the history and the audit."""
    user, project, _ = _readable_project(request, project_id)
    _typed_kind(project)
    _typed_right(user, project)
    return save_type_spec_for(user, project, await request.json())


def _typed_right(user: dict, project: dict) -> None:
    if not access.can_edit_spec(user, project):
        raise HTTPException(status_code=403, detail="Only the project owner or an admin can edit the specification")


def save_type_spec_for(user: dict, project: dict, body: Any, *, audit_details: dict | None = None) -> dict:
    """The work of ``PUT /{id}/type-spec`` for a resolved caller; the help assistant's card saves through here too."""
    from motor_ai_sim.development import typed_spec as TS
    project_id, kind = project["id"], _typed_kind(project)
    _typed_right(user, project)
    if not isinstance(body, dict) or set(body) - {"fields", "revision"}:
        raise HTTPException(status_code=400, detail="Expected {fields, revision}")
    try:
        values = TS.normalize(kind, body.get("fields"))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    expected = body.get("revision")
    out: dict = {}

    def edit(doc):
        if not doc:
            doc.update(TS.empty(kind))
        if not isinstance(expected, int) or isinstance(expected, bool) or expected != int(doc.get("revision") or 0):
            raise HTTPException(status_code=409, detail={"message": "The specification changed; reload it", "revision": doc.get("revision") or 0})
        out["changes"] = TS.changes(kind, TS.stored(kind, doc.get("fields")), values)
        if not out["changes"]:
            return
        doc.update(fields=values, revision=int(doc.get("revision") or 0) + 1, updated_at=models.now(), updated_by=_email(user),
                   schema_version=TS.schema(kind)["schema_version"])
    doc = store.mutate_json(project_id, TS.file_name(kind), edit, default={})
    if out["changes"]:
        store.append_jsonl(project_id, TS.history_name(kind), {"revision": doc["revision"], "at": doc["updated_at"], "by": _email(user),
                                                               "changes": out["changes"]})
        store.append_audit(project_id, _email(user), "update", f"{kind}_spec", f"{kind}_spec",
                           {"revision": doc["revision"], "fields": [c["field"] for c in out["changes"]]} | dict(audit_details or {}))
    return _controller_authors({**_typed_answer(kind, doc, values), "changed": [c["field"] for c in out["changes"]]}, user)


@router.get("/{project_id}/controller-sim")
def get_controller_sim(request: Request, project_id: str):
    """The board revisions and test results of a controller project (Controller sim tab); every project member reads them."""
    from motor_ai_sim.development import controller_sim as SIM
    user, project, _ = _readable_project(request, project_id)
    _controller_project(project)
    doc = store.load_json(project_id, SIM.FILE, None) or SIM.empty()
    return _controller_authors({**doc, "can_edit": access.is_engineer(user)}, user)


@router.put("/{project_id}/controller-sim")
async def put_controller_sim(request: Request, project_id: str):
    """Save ``{revisions, tests, revision}`` (409 when stale); MOTRES staff only (global engineer / admin)."""
    from motor_ai_sim.development import controller_sim as SIM
    user, project, _ = _readable_project(request, project_id)
    _controller_project(project)
    if not access.is_engineer(user):
        raise HTTPException(status_code=403, detail="Only MOTRES engineers and admins enter revisions and test results")
    body = await request.json()
    if not isinstance(body, dict) or "revision" not in body:
        raise HTTPException(status_code=400, detail="Expected {revisions, tests, revision}")
    expected = body.pop("revision")
    try:
        records = SIM.normalize(body)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    out: dict = {}

    def edit(doc):
        if not doc:
            doc.update(SIM.empty())
        if not isinstance(expected, int) or isinstance(expected, bool) or expected != int(doc.get("revision") or 0):
            raise HTTPException(status_code=409, detail={"message": "The records changed; reload them", "revision": doc.get("revision") or 0})
        out["changed"] = [k for k in ("revisions", "tests") if (doc.get(k) or []) != records[k]]
        if out["changed"]:
            doc.update(records, revision=int(doc.get("revision") or 0) + 1, updated_at=models.now(), updated_by=_email(user))
    doc = store.mutate_json(project_id, SIM.FILE, edit, default={})
    if out["changed"]:
        store.append_audit(project_id, _email(user), "update", "controller_sim", "controller_sim",
                           {"revision": doc["revision"], "parts": out["changed"]})
    return _controller_authors({**doc, "can_edit": True, "changed": out["changed"]}, user)


@router.put("/{project_id}/spec")
async def put_spec(request: Request, project_id: str):
    user, _, _ = access.require_spec_editor(request, project_id)
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Expected JSON object")
    saved = save_spec_for(user, project_id, body, tolerant=True)
    response_draft = saved["draft"] if access.is_engineer(user) else _customer_spec({"draft": saved["draft"]})["draft"]
    return {"draft": response_draft, "revision": saved["revision"], "version": saved.get("version"), "schema_version": saved.get("schema_version", 1),
            "completeness": models.completeness(saved["draft"]), "rejected": saved.get("rejected", []),
            "project_title": saved.get("project_title")}


def _normalize_tolerant(raw: Any, version: int, stored: dict, tolerant: bool) -> tuple[dict, list[dict]]:
    """``models.normalize_draft`` that, when ``tolerant``, does not let one bad value block the whole save: an answer the schema
    refuses (``load_inertia_kg_m2: value outside allowed range``) is put back to what is already stored for that field (or left out),
    the rest is saved, and the refusals come back as ``[{field, path, message}]`` so the page can show each at its own field.
    Only top-level answers can be set aside; any other fault (the mission table, the draft shape) still raises."""
    rejected: list[dict] = []
    work = copy.deepcopy(raw)
    for _ in range(24):
        try:
            return models.normalize_draft(work, schema_version=version), rejected
        except ValueError as exc:
            message = str(exc)
            head = re.match(r"[A-Za-z0-9_]+", message)
            field_id = head.group(0) if head else ""
            area = next((k for k in ("fields", "production") if isinstance(work, dict) and isinstance(work.get(k), dict) and field_id in work[k]), None)
            if not tolerant or area is None or any(item["field"] == field_id for item in rejected):
                raise
            path, _, text = message.partition(": ")
            kept = (stored.get(area) or {}).get(field_id) if isinstance(stored, dict) else None
            if kept is None:
                del work[area][field_id]
            else:
                work[area][field_id] = copy.deepcopy(kept)
            rejected.append({"field": field_id, "path": path if text else field_id, "message": text or message})
    raise ValueError("too many invalid fields")


def save_spec_for(user: dict, project_id: str, body: dict, *, audit_details: dict | None = None, tolerant: bool = False) -> dict:
    """The work of ``PUT /{id}/spec`` for a resolved caller: normalise ``body["draft"]`` and save it under the optimistic
    ``body["revision"]``.  Returns the saved draft wrapper; raises ``HTTPException`` (403 not the spec editor, 409 stale
    revision / schema, 422 invalid draft).  The MCP order tools (``spec_order``) write through here."""
    user, _, _ = access.spec_editor_for(user, project_id)
    try:
        raw_revision = body.get("revision")
        if isinstance(raw_revision, bool) or not isinstance(raw_revision, int):
            raise ValueError("revision must be an integer")
        expected = raw_revision
        if expected < 0:
            raise ValueError("revision must be non-negative")
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    result = {"saved": None}
    def mutate(current):
        current_revision = int(current.get("revision", 0))
        if current_revision != expected:
            result["conflict"] = current_revision
            return
        persisted_version = int(current.get("schema_version", current.get("draft", {}).get("schema_version", 1)))
        try:
            requested_version = int(body.get("schema_version", persisted_version))
        except (ValueError, TypeError):
            result["validation_error"] = "schema_version must be 1 or 2"
            return
        if requested_version != persisted_version:
            result["version_conflict"] = persisted_version
            return
        try:
            draft, result["rejected"] = _normalize_tolerant(body.get("draft"), persisted_version, current.get("draft", {}), tolerant)
        except (ValueError, TypeError) as exc:
            result["validation_error"] = str(exc)
            return
        if not access.is_engineer(user):
            draft["provenance"] = copy.deepcopy(current.get("draft", {}).get("provenance", {}))
        else:                                             # the page only ever sees a trimmed copy of the assistant's fills: keep the stored one
            kept = (current.get("draft", {}).get("provenance") or {}).get("assistant_fills")
            prov = draft.setdefault("provenance", {})
            prov.pop("assistant_fills", None)
            if kept:
                prov["assistant_fills"] = copy.deepcopy(kept)
        draft["schema_version"] = persisted_version
        current.update({"draft": draft, "schema_version": persisted_version, "revision": current_revision + 1, "updated_at": models.now()})
        result["saved"] = copy.deepcopy(current)
    store.mutate_json(project_id, "draft.json", mutate, default={"draft": {"fields": {}, "mission_profile": [], "mission_profile_status": "missing", "production": {}, "provenance": {}}, "revision": 0, "version": None})
    if result.get("conflict") is not None:
        raise HTTPException(status_code=409, detail={"message": "Draft changed; reload before saving", "revision": result["conflict"]})
    if result.get("version_conflict") is not None:
        raise HTTPException(status_code=409, detail={"message": "Draft schema changed; reload and migrate", "schema_version": result["version_conflict"]})
    if result.get("validation_error") is not None:
        raise HTTPException(status_code=422, detail=result["validation_error"])
    saved = result["saved"]
    self_service.refresh_title(project_id, saved.get("draft") or {})
    store.append_audit(project_id, _email(user), "autosave", "spec_draft", "draft",
                       {"revision": saved["revision"]} | ({"rejected": [item["field"] for item in result["rejected"]]} if result.get("rejected") else {})
                       | dict(audit_details or {}))
    saved["rejected"] = result.get("rejected", [])                  # the answer to the caller only: never written to draft.json
    saved["project_title"] = (store.get_project(project_id) or {}).get("title")   # likewise: the name this save may just have given it
    return saved


@router.post("/{project_id}/spec/submit")
async def submit_spec(request: Request, project_id: str):
    user, _, _ = access.require_spec_editor(request, project_id)
    platform_agreement.require_accepted(user)       # submitting the specification starts the development (428 until accepted)
    body = await request.json()
    raw_revision = body.get("revision") if isinstance(body, dict) else None
    submitted = submit_spec_for(user, project_id, raw_revision)
    return {"version": submitted["version"]["version"], "spec": _customer_spec(submitted["version"]),
            "revision": submitted["current"]["revision"],
            "completeness": models.completeness(submitted["version"]["draft"]),
            "unchanged": bool(submitted.get("unchanged")), "submitted_at": submitted["version"].get("created_at")}


def _spec_content(draft: Any) -> str:
    """What makes two drafts the same specification: everything but the provenance bookkeeping."""
    content = copy.deepcopy(draft) if isinstance(draft, dict) else {}
    content.pop("provenance", None)
    return json.dumps(content, sort_keys=True, ensure_ascii=False)


def _latest_version_record(project_id: str) -> dict | None:
    version_dir = store.path_for(project_id) / "spec"
    numbers = [int(m.group(1)) for file in version_dir.glob("v*.json") if (m := re.fullmatch(r"v(\d+)\.json", file.name))]
    return store.load_json(project_id, f"spec/v{max(numbers)}.json", None) if numbers else None


def _submitted_state(project_id: str, wrapper: dict) -> dict | None:
    """The newest submitted version and whether the working draft still equals it (``None`` = never submitted)."""
    latest = _latest_version_record(project_id)
    if not isinstance(latest, dict):
        return None
    try:
        same = _spec_content(latest.get("draft")) == _spec_content(models.normalize_draft(
            wrapper.get("draft", {}), schema_version=int(wrapper.get("schema_version", wrapper.get("draft", {}).get("schema_version", 1)))))
    except (ValueError, TypeError):
        same = False
    return {"version": latest.get("version"), "submitted_at": latest.get("created_at"), "unchanged": same}


def submit_spec_for(user: dict, project_id: str, raw_revision: Any, *, audit_details: dict | None = None) -> dict:
    """The work of ``POST /{id}/spec/submit`` for a resolved caller: freeze the draft at ``raw_revision`` into the next
    specification version.  Returns ``{version: <version record>, current: <draft wrapper>}``; raises ``HTTPException``
    (403, 428 agreement, 409 stale revision, 422 incomplete with ``errors`` + ``completeness``)."""
    user, _, _ = access.spec_editor_for(user, project_id)
    platform_agreement.require_accepted(user)
    _require_data_agreement(user)
    extra = dict(audit_details or {})
    if isinstance(raw_revision, bool) or not isinstance(raw_revision, int) or raw_revision < 0:
        raise HTTPException(status_code=422, detail="revision must be a non-negative integer")
    expected = raw_revision
    path = store._file(project_id, "draft.json")
    from motor_ai_sim import json_store
    submitted = {}
    ensure = getattr(store, "ensure_writable", None)
    if ensure:
        try: ensure()
        except OSError as exc: raise HTTPException(status_code=503, detail="Project store is read-only") from exc
    store.append_audit(project_id, _email(user), "submit_attempt", "spec_draft", "draft", {"revision": expected} | extra)
    with json_store.lock_for(path):
        current = json_store.read_json(path, {"draft": {"fields": {}, "mission_profile": [], "mission_profile_status": "missing", "production": {}, "provenance": {}}, "revision": 0, "version": None})
        if int(current.get("revision", 0)) != expected:
            raise HTTPException(status_code=409, detail={"message": "Draft changed; reload before submitting", "revision": current.get("revision", 0)})
        try:
            draft = models.normalize_draft(current.get("draft", {}), schema_version=int(current.get("schema_version", current.get("draft", {}).get("schema_version", 1))))
        except ValueError as exc:
            store.append_audit(project_id, _email(user), "submit_rejected", "spec_draft", "draft", {"revision": expected, "reason": str(exc)} | extra)
            raise HTTPException(status_code=422, detail={"message": "Stored specification is invalid", "errors": [{"field": "draft", "message": str(exc)}]})
        errors = models.validation_errors(draft)
        if errors:
            store.append_audit(project_id, _email(user), "submit_rejected", "spec_draft", "draft", {"revision": expected, "errors": errors} | extra)
            sim_open = any(e.get("simulation") for e in errors)
            raise HTTPException(status_code=422, detail={"message": ("Specification lacks data needed for the simulation" if sim_open
                                                                     else "Specification is incomplete"), "errors": errors,
                                                         "completeness": models.completeness(draft)})
        latest = _latest_version_record(project_id)
        if isinstance(latest, dict) and _spec_content(latest.get("draft")) == _spec_content(draft):
            # nothing changed since the last submitted version: no new version, no second mail to staff (owner 2026-11-06)
            store.append_audit(project_id, _email(user), "submit_unchanged", "spec_version", str(latest.get("version")), {"revision": expected} | extra)
            return {"version": latest, "current": current, "unchanged": True}
        index = store.load_json(project_id, "spec/index.json", {"versions": []})
        versions = index.get("versions", [])
        version_dir = store.path_for(project_id) / "spec"
        existing_numbers = [int(m.group(1)) for file in version_dir.glob("v*.json") if (m := re.fullmatch(r"v(\d+)\.json", file.name))]
        number = max([int(v.get("version", 0)) for v in versions] + existing_numbers, default=0) + 1
        version = models.version_record(number, _email(user), copy.deepcopy(draft), source_revision=expected)
        version_path = store._file(project_id, f"spec/v{number}.json")
        if version_path.exists():
            raise HTTPException(status_code=409, detail="Specification version already exists; retry")
        json_store.atomic_write_json(version_path, version)
        versions.append({k: v for k, v in version.items() if k != "draft"})
        json_store.atomic_write_json(store._file(project_id, "spec/index.json"), {"versions": versions})
        current["version"] = number
        current["revision"] = int(current.get("revision", 0)) + 1
        current["updated_at"] = models.now()
        json_store.atomic_write_json(path, current)
        store.append_audit(project_id, _email(user), "submit", "spec_version", str(number),
                           {"revision": expected, "completeness": models.completeness(draft)} | extra)
        submitted.update({"version": version, "current": current})
    if not submitted.get("unchanged"):
        _notify_staff(f"Specification v{submitted['version']['version']} submitted", project_id, user)
        # the submitter's own confirmation (owner 2026-11-12): customers and staff alike, never blocks the submit
        from motor_ai_sim.development import spec_confirmation
        spec_confirmation.notify_submitter(user, project_id, submitted["version"], store.get_project(project_id) or {})
        # the owner-queue decision (owner 2026-11-25): every new version, customer or staff; never raises
        from motor_ai_sim import owner_queue_events
        owner_queue_events.spec_submitted(user, project_id, submitted["version"], store.get_project(project_id) or {})
        # one mail addressed To the owner, reading as a decision (owner 2026-12-10); never raises
        from motor_ai_sim.development import owner_decision_mail
        owner_decision_mail.spec_submitted(user, project_id, submitted["version"], store.get_project(project_id) or {})
    return submitted


@router.get("/{project_id}/spec/versions")
def list_spec_versions(request: Request, project_id: str):
    user, _, _ = _readable_project(request, project_id)
    versions = _versions_full(project_id)
    store.append_audit(project_id, _email(user), "read", "spec_versions", "", {})
    return {"versions": [{k: v for k, v in item.items() if k != "draft"} for item in versions] if access.is_engineer(user) else [_customer_spec({k: v for k, v in item.items() if k != "draft"}) for item in versions]}


@router.get("/{project_id}/spec/versions/{number}")
def get_spec_version(request: Request, project_id: str, number: int):
    user, _, _ = _readable_project(request, project_id)
    versions = _versions_full(project_id)
    for item in versions:
        if int(item.get("version", -1)) == number:
            store.append_audit(project_id, _email(user), "read", "spec_version", str(number), {})
            projected = item if access.is_engineer(user) else _customer_spec(item)
            projected["schema_version"] = int(item.get("schema_version", item.get("draft", {}).get("schema_version", 1)))
            projected["schema"] = models.schema(projected["schema_version"])
            if isinstance(projected.get("draft"), dict):
                projected["draft"] = models.upgrade_legacy_values(projected["draft"])  # display only; the stored version is untouched
            return projected
    raise HTTPException(status_code=404, detail="Specification version not found")


def _versions_full(project_id: str) -> list[dict]:
    from motor_ai_sim import json_store
    with json_store.lock_for(store._file(project_id, "draft.json")):
        return _versions_full_locked(project_id)


def _versions_full_locked(project_id: str) -> list[dict]:
    index = store.load_json(project_id, "spec/index.json", {"versions": []})
    indexed = {int(x.get("version", 0)): x for x in index.get("versions", [])}
    version_dir = store.path_for(project_id) / "spec"
    for file in version_dir.glob("v*.json"):
        match = re.fullmatch(r"v(\d+)\.json", file.name)
        if not match:
            continue
        number = int(match.group(1))
        if number not in indexed:
            version = store.load_json(project_id, f"spec/{file.name}", None)
            if isinstance(version, dict) and int(version.get("version", -1)) == number:
                indexed[number] = {k: v for k, v in version.items() if k != "draft"}
    normalized_index = [indexed[n] for n in sorted(indexed) if n > 0]
    if normalized_index != index.get("versions", []):
        store.save_json(project_id, "spec/index.json", {"versions": normalized_index})
    out = []
    for entry in normalized_index:
        number = int(entry.get("version", 0))
        version = store.load_json(project_id, f"spec/v{number}.json", None)
        if isinstance(version, dict):
            out.append(version)
    if out:
        latest = out[-1]
        source_revision = latest.get("source_revision")
        if isinstance(source_revision, int):
            def recover_draft(current: dict) -> None:
                if (int(current.get("revision", 0)) == source_revision and
                        current.get("draft") == latest.get("draft")):
                    current["version"] = int(latest["version"])
                    current["revision"] = source_revision + 1
                    current["updated_at"] = latest.get("created_at", models.now())
            store.mutate_json(project_id, "draft.json", recover_draft, default={})
    return out


def _read_jsonl(project_id: str, name: str) -> list[dict]:
    path = store._file(project_id, name)
    if not path.is_file(): return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            item = __import__("json").loads(line)
            if isinstance(item, dict): out.append(item)
        except ValueError:
            continue
    return out


def _visible_events(user: dict, project: dict, rows: list) -> list:
    """The thread rows ``user`` may see: price-restricted messages (and every reply to one) only for who sees prices NOW, no author
    exception; the resolution events of a hidden message go with it (their existence would show it); a visible message never names a
    parent the caller cannot see."""
    real = [m for m in rows if m.get("kind") != "resolution"]
    shown = access.visible_messages(user, project, real)
    ids = {str(m.get("id")) for m in shown}
    out = []
    for m in rows:
        m = thread_audit.strip(m)
        if m.get("kind") == "resolution":
            if str(m.get("resolves_id") or "") in ids:
                out.append(m)
        elif str(m.get("id")) in ids:
            if m.get("reply_to") and str(m["reply_to"]) not in ids:
                m = {k: v for k, v in m.items() if k != "reply_to"}
            out.append(m)
    return out


@router.get("/{project_id}/thread")
def get_thread(request: Request, project_id: str):
    user, project, _ = _readable_project(request, project_id)
    thread_audit.flush(project_id)                            # pending audit intents of earlier changes
    messages = _visible_events(user, project, _read_jsonl(project_id, "thread.jsonl"))
    store.append_audit(project_id, _email(user), "read", "thread", "", {})
    unread_set = set(unread.unread_ids(project_id, _email(user), messages=unread.thread_messages(project_id), user=user))
    resolutions = {}
    for event in messages:
        if event.get("kind") == "resolution" and event.get("resolves_id"):
            resolutions[str(event["resolves_id"])] = event
    projected = []
    for message in messages:
        if message.get("kind") == "resolution":
            continue
        item = dict(message)
        resolution = resolutions.get(str(item.get("id")))
        item["resolved"] = bool(resolution.get("resolved", True)) if resolution is not None else False
        item["unread"] = str(item.get("id")) in unread_set
        if resolution:
            item["resolved_at"] = resolution.get("created_at")
            item["resolved_by"] = resolution.get("resolved_by")
        projected.append(_customer_spec(item))
    return {"messages": projected, "unread": len(unread_set)}


@router.post("/{project_id}/thread/read")
async def mark_thread_read(request: Request, project_id: str):
    """The user has seen the thread up to message ``up_to`` (the newest when omitted).  Called by the page when the thread is
    shown - never by the list or the counts endpoints."""
    user, _, _ = _readable_project(request, project_id)
    thread_audit.flush(project_id)
    try:
        body = await request.json()
    except ValueError:
        body = {}
    up_to = body.get("up_to") if isinstance(body, dict) else None
    if up_to is not None and not isinstance(up_to, str):
        raise HTTPException(status_code=422, detail="up_to must be a message id")
    try:
        last = unread.mark_read(project_id, _email(user), up_to, user=user)
    except KeyError:
        raise HTTPException(status_code=404, detail="Thread message not found")
    return {"last_read_id": last, "unread": len(unread.unread_ids(project_id, _email(user), user=user))}


@router.post("/{project_id}/thread")
async def post_thread(request: Request, project_id: str):
    user, project, _ = _readable_project(request, project_id)
    moved = thread_moved.moved_to(project)
    if moved is not None:
        raise HTTPException(status_code=409, detail=thread_moved.refusal(moved))
    body = await request.json()
    text = str(body.get("text") or "").strip() if isinstance(body, dict) else ""
    if not text or len(text) > 10000:
        raise HTTPException(status_code=422, detail="text must contain 1 to 10000 characters")
    field_ref = body.get("field_ref")
    if field_ref is not None and not isinstance(field_ref, str):
        raise HTTPException(status_code=422, detail="field_ref must be text")
    row_id = body.get("row_id")
    version = body.get("version")
    revision = body.get("revision")
    if row_id is not None and (not isinstance(row_id, str) or len(row_id) > 128):
        raise HTTPException(status_code=422, detail="row_id must be text")
    if version is not None and (isinstance(version, bool) or not isinstance(version, int) or version < 1):
        raise HTTPException(status_code=422, detail="version must be a positive integer")
    if revision is not None and (isinstance(revision, bool) or not isinstance(revision, int) or revision < 0):
        raise HTTPException(status_code=422, detail="revision must be a non-negative integer")
    restricted = body.get("price_restricted", False)
    if not isinstance(restricted, bool):
        raise HTTPException(status_code=422, detail="price_restricted must be true or false")
    staff_only = body.get("staff_only", False)
    if not isinstance(staff_only, bool):
        raise HTTPException(status_code=422, detail="staff_only must be true or false")
    if staff_only and not access.is_staff(user):
        raise HTTPException(status_code=403, detail="Only MOTRES staff can post an internal message")
    reply_to = body.get("reply_to")
    if reply_to is not None:
        if not isinstance(reply_to, str) or len(reply_to) > 128:
            raise HTTPException(status_code=422, detail="reply_to must be a message id")
        parent = next((m for m in access.visible_messages(user, project, unread.thread_messages(project_id)) if m.get("id") == reply_to), None)
        if parent is None:
            raise HTTPException(status_code=404, detail="Thread message not found")
        restricted = restricted or bool(parent.get("price_restricted"))      # a reply inside a restricted message stays restricted
        staff_only = staff_only or bool(parent.get("staff_only"))            # a staff reply inside an internal message stays internal
    if restricted and not (access.can_manage_prices(user, project)
                           or (reply_to is not None and parent.get("price_restricted"))):
        raise HTTPException(status_code=403, detail="Only the project owner or MOTRES staff can mark a message price-restricted")
    message = {"id": __import__("secrets").token_urlsafe(12), "author_email": _email(user),
               "created_at": datetime.now(timezone.utc).isoformat(), "text": text, "field_ref": field_ref,
               "row_id": row_id, "version": version, "revision": revision}
    if reply_to is not None:
        message["reply_to"] = reply_to
    if restricted:
        message["price_restricted"] = True                  # absent = not restricted: stored messages and payloads stay as they were
    if staff_only:
        message["staff_only"] = True                        # absent = visible to the whole project
    message["audit_intent"] = thread_audit.make_intent(_email(user), "post", message["id"],
                                                       {"field_ref": field_ref, **({"price_restricted": True} if restricted else {}),
                                                        **({"staff_only": True} if staff_only else {})})
    store.append_jsonl(project_id, "thread.jsonl", message)    # the change and its audit intent commit in this one append
    thread_audit.flush(project_id)
    message = thread_audit.strip(message)
    notify_project_members(project_id, message)
    return _customer_spec(message)


@router.post("/{project_id}/thread/{message_id}/resolve")
async def resolve_thread_message(request: Request, project_id: str, message_id: str):
    user, project, _ = access.require_project(request, project_id)
    messages = _visible_events(user, project, _read_jsonl(project_id, "thread.jsonl"))
    target = next((m for m in messages if m.get("id") == message_id and m.get("kind") != "resolution"), None)
    if target is None:                                       # unknown AND hidden answer the same, before any other check
        raise HTTPException(status_code=404, detail="Thread message not found")
    if not access.can_edit_spec(user, project):
        raise HTTPException(status_code=403, detail="Verified project member access required to resolve discussion")
    moved = thread_moved.moved_to(project)
    if moved is not None:
        raise HTTPException(status_code=409, detail=thread_moved.refusal(moved))
    body = await request.json()
    if not isinstance(body, dict) or not isinstance(body.get("resolved"), bool):
        raise HTTPException(status_code=422, detail="resolved boolean required")
    existing = next((m for m in reversed(messages) if m.get("kind") == "resolution" and m.get("resolves_id") == message_id), None)
    if existing and bool(existing.get("resolved")) == body["resolved"]:
        return {"id": message_id, "resolved": body["resolved"], "resolved_at": existing.get("created_at")}
    if not body["resolved"] and not existing:
        return {"id": message_id, "resolved": False}
    event = {"id": __import__("secrets").token_urlsafe(12), "kind": "resolution", "resolves_id": message_id,
             "resolved": body["resolved"], "resolved_by": _author(_email(user))["author_display_name"],
             "author_email": _email(user), "created_at": datetime.now(timezone.utc).isoformat()}
    event["audit_intent"] = thread_audit.make_intent(_email(user), "project_thread_resolved" if body["resolved"] else "project_thread_reopened",
                                                     message_id, {"resolved": body["resolved"]})
    store.append_jsonl(project_id, "thread.jsonl", event)
    thread_audit.flush(project_id)
    return {"id": message_id, "resolved": body["resolved"], "resolved_at": event["created_at"]}


@router.put("/{project_id}/thread/moved")
async def set_thread_moved(request: Request, project_id: str, admin_user: dict = Depends(auth.require_admin)):
    """Freeze this project's thread for the cut-over: posts and resolves refuse with the link, the page shows it.  Global admin."""
    if store.get_project(project_id) is None:
        raise HTTPException(status_code=404, detail="Project not found")
    body = await request.json()
    try:
        url = thread_moved.valid_url(body.get("url") if isinstance(body, dict) else None)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    value = {"url": url, "at": models.now()}
    store.mutate_project(project_id, lambda p: p.__setitem__(thread_moved.KEY, value))
    store.append_audit(project_id, _email(admin_user), "update", "thread_moved", project_id, {"url": url})
    return value


@router.delete("/{project_id}/thread/moved")
def clear_thread_moved(project_id: str, admin_user: dict = Depends(auth.require_admin)):
    """Lift this project's freeze (the rollback); the global link, when set, still applies."""
    project = store.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    if thread_moved.KEY not in project:
        raise HTTPException(status_code=404, detail="Thread is not marked as moved")
    removed = {}
    store.mutate_project(project_id, lambda p: removed.update(p.pop(thread_moved.KEY, None) or {}))
    store.append_audit(project_id, _email(admin_user), "delete", "thread_moved", project_id, {"url": removed.get("url")})
    return {"thread_moved": None, "frozen_globally": thread_moved.moved_to({}) is not None}


def _release_member_grants(project: dict, project_id: str, email: str, reason: str, actor: str) -> None:
    """Take back the motor grants the project made for ``email`` and save the project's ledger.  The membership is already
    committed; a fault here only leaves ledger rows that the next ``grant_cleanup.drain_all`` settles."""
    try:
        from motor_ai_sim.development import grant_cleanup
        from motor_ai_sim.development.motors import _key
        for motor in project.get("linked_motors", []):
            if isinstance(motor, dict):
                grant_cleanup.release_motor_grants(project, _key(motor.get("die", ""), motor.get("config", "")),
                                                   reason=reason, emails={email}, actor=actor)
        def ledger(doc: dict) -> None:                      # only the ledgers, never the whole document (a concurrent change survives)
            for key in ("project_motor_grants", "grant_removal_candidates", "motor_history"):
                if key in project:
                    doc[key] = project[key]
                else:
                    doc.pop(key, None)
        store.mutate_project(project_id, ledger)
    except Exception:                                       # noqa: BLE001
        log.warning("project %s: motor grants of %s not released", project_id, email, exc_info=True)


def _undo_member_change(project_id: str, email: str, before: dict, updated: dict, extra=None) -> None:
    """Undo ONE membership operation after its index write failed: only what the operation changed (this address's member and invite
    entries, the audit events it queued, the ledger rows ``extra`` fixes) is put back, against the CURRENT document under the project
    lock; a concurrent flag switch or its audit intent is never replaced by an old snapshot."""
    mine = {str(e.get("event_id")) for e in updated.get("pending_audit", []) if isinstance(e, dict)} - \
        {str(e.get("event_id")) for e in before.get("pending_audit", []) if isinstance(e, dict)}

    def undo(doc: dict) -> None:
        for key in ("members", "pending_invites"):
            kept = [m for m in doc.get(key, []) if str(m.get("email") or "").lower() != email]
            kept += [copy.deepcopy(m) for m in before.get(key, []) if str(m.get("email") or "").lower() == email]
            doc[key] = kept
        if mine:
            present = {str(e.get("event_id")) for e in doc.get("pending_audit", [])}
            if mine - present:                              # a concurrent flush already wrote the row: it cannot be retracted, so say so
                queue_event(doc, email, "sees_prices_undone", "member", email, {"reason": "membership_update_failed"})
            left = [e for e in doc.get("pending_audit", []) if str(e.get("event_id")) not in mine]
            if left:
                doc["pending_audit"] = left
            else:
                doc.pop("pending_audit", None)
        if extra is not None:
            extra(doc)
        doc["updated_at"] = models.now()
    store.mutate_project(project_id, undo)
    try:
        store.sync_membership_index(project_id, updated.get("members", []), before.get("members", []))
    except Exception:                                       # noqa: BLE001
        log.error("project %s: membership index of %s not restored", project_id, email, exc_info=True)


def _flush_price_audit(project_id: str) -> None:
    """Write the price-grant audit events that were committed WITH the membership change.  A failing append leaves them pending in
    the project (the change stands, the row is written by the next call), it never undoes or blocks the change."""
    try:
        flush_events(project_id, "project.json")
    except Exception as exc:                                # noqa: BLE001
        log.error("project %s: price audit row left pending (%s); written by the next call", project_id, exc)


def _apply_member(project_id: str, email: str, role: str, sees_prices: bool | None = None, *, actor: dict | None = None, claim: bool = False) -> tuple[dict, bool]:
    """Add or re-role `email` on a project: a member when the account exists, else a pending invite.
    Returns (entry, account_found). Shared by POST /members and by the sign-in invite claim.

    ``sees_prices`` (owner 2026-11-22): None keeps what the member (or the pending invite) already carries, True / False sets it;
    an owner never carries the flag (owners always see prices) and it is stored only when true.

    ``actor`` (the caller of POST /members, None for the sign-in invite claim): the price grant of the address is compared BEFORE and
    AFTER under the lock; a change of it (a flag switched, an owner made or demoted, an owner re-posted as customer) needs
    ``access.can_manage_prices`` (403 otherwise), and the change is queued as an audit event written with the membership change."""
    entry = {"email": email, "role": role}
    # ``claim``: the sign-in claim of a pending invite.  The invite is re-read and CONSUMED inside the mutation: role and flag come from
    # the CURRENT invite (never from a copy read earlier), and an invite revoked meanwhile is not claimed at all.
    from motor_ai_sim.development.motors import transaction, _sync_grants, _mark_removal_candidates, _key, MOTOR_GRANT_ROLES
    with transaction(), users._LOCK:
        account = users.get_user(email)
        if account and account.get("disabled"):
            account = None
        seen: dict = {}

        def commit(doc: dict) -> None:
            nonlocal role, sees_prices
            # EVERYTHING is decided against the CURRENT document, under the project file's own lock (the one PATCH sees_prices
            # mutates under): authorization, old / new comparison, membership edits and the audit outbox
            if not doc.get("id"):
                raise HTTPException(status_code=404, detail="Project not found")
            project = copy.deepcopy(doc)
            if claim:
                invite = next((m for m in project.get("pending_invites", []) if isinstance(m, dict)
                               and str(m.get("email") or "").lower() == email), None)
                if invite is None or not account:
                    seen["unclaimed"] = True
                    return                                  # nothing changes: the invite is gone (or has no account yet)
                role = str(invite.get("role") or "customer")
                sees_prices = invite.get("sees_prices") is True
            seen["before"] = copy.deepcopy(doc)
            seen["project"] = project
            old_entry = next((m for m in [*project.get("members", []), *project.get("pending_invites", [])]
                              if str(m.get("email") or "").lower() == email), None)
            old_role = str((old_entry or {}).get("role") or "").lower() or None
            want_prices = sees_prices
            if want_prices is None:
                want_prices = any(m.get("sees_prices") is True for m in [*project.get("members", []), *project.get("pending_invites", [])]
                                  if str(m.get("email") or "").lower() == email)
            entry.clear()
            entry.update({"email": email, "role": role})
            if want_prices and role != "owner":
                entry["sees_prices"] = True
            old_grant, new_grant = access.holds_price_grant(old_entry), access.holds_price_grant(entry)
            # entering OR leaving the owner role changes who may grant prices, whatever the price Boolean says (Astra round 2)
            owner_change = (old_role == "owner") != (role == "owner")
            if actor is not None and (old_grant != new_grant or owner_change) and not access.can_manage_prices(actor, project):
                raise HTTPException(status_code=403, detail="Only a project owner or MOTRES staff sets who sees the prices")
            seen["old_role"] = old_role
            updated = copy.deepcopy(project)
            if old_grant != new_grant or owner_change:
                queue_event(updated, str((actor or {}).get("email") or email).strip().lower(), "sees_prices", "member", email,
                            {"from": old_grant, "to": new_grant, "role": role, "old_role": old_role})
            updated["members"] = [m for m in updated.get("members", []) if m.get("email", "").lower() != email]
            if account:
                updated["pending_invites"] = [m for m in updated.get("pending_invites", []) if m.get("email", "").lower() != email]
                updated["members"].append(entry)
            else:
                updated.setdefault("pending_invites", [])
                updated["pending_invites"] = [m for m in updated["pending_invites"] if m.get("email") != email]
                updated["pending_invites"].append({**entry, "created_at": models.now()})
            updated["updated_at"] = models.now()
            seen["updated"] = updated
            if account and role in MOTOR_GRANT_ROLES:
                for motor in updated.get("linked_motors", []):
                    if isinstance(motor, dict):
                        _sync_grants(updated, _key(motor.get("die", ""), motor.get("config", "")),
                                     f"{motor.get('die', '')}/{motor.get('config', '')}", {email})
            doc.update(updated)

        try:
            store.mutate_project(project_id, commit)
            if seen.get("unclaimed"):
                return {}, False
            project, updated = seen["project"], seen["updated"]
            store.sync_membership_index(project_id, project.get("members", []), updated.get("members", []))
        except Exception:
            # Membership metadata rolls back, while grants already added remain
            # and are reported for manual cleanup.
            if "updated" not in seen:                       # refused or failed before anything was decided: nothing to undo
                raise
            restored = copy.deepcopy(seen["before"])
            updated = seen["updated"]
            for motor_key, grants in (updated.get("project_motor_grants") or {}).items():
                prior = (restored.get("project_motor_grants") or {}).get(motor_key, {})
                old_emails = set(prior.get("emails", [])) if isinstance(prior, dict) else set(prior)
                emails = set(grants.get("emails", [])) if isinstance(grants, dict) else set(grants)
                inserted = emails - old_emails
                if inserted:
                    grant = grants.get("grant_key", "") if isinstance(grants, dict) else ""
                    restored.setdefault("project_motor_grants", {})[motor_key] = {
                        "grant_key": grant, "emails": sorted(old_emails | emails)}
                    candidate = {"project_motor_grants": {motor_key: {"grant_key": grant, "emails": sorted(inserted)}}}
                    _mark_removal_candidates(candidate, motor_key, reason="membership_update_failed")
                    restored.setdefault("grant_removal_candidates", []).extend(candidate.get("grant_removal_candidates", []))

            def ledger_fix(doc: dict) -> None:              # the grant ledgers only; the grants themselves stay and are reported
                for key in ("project_motor_grants", "grant_removal_candidates"):
                    if key in restored:
                        doc[key] = restored[key]
            _undo_member_change(project_id, email, seen["before"], seen["updated"], ledger_fix)
            raise
        old_role = seen.get("old_role")
        if not (account and role in MOTOR_GRANT_ROLES) and old_role in MOTOR_GRANT_ROLES:
            # the member no longer gets the project's motors: the grants the project made for them go too (owner
            # 2026-10-27) - after the membership is committed, so a failed change never costs anyone access
            _release_member_grants(updated, project_id, email, "customer_membership_changed", "member change")
    _flush_price_audit(project_id)
    return entry, bool(account)


def claim_pending_invites(email: str) -> list[str]:
    """Turn every pending invite for `email` into a membership (called at sign-in with a VERIFIED address).

    Without this an invite to an address that had no account stayed pending forever (CR-HF-75, 2026-10-25).
    Only a verified address may claim: someone registering a stranger's address must not inherit the projects."""
    email = str(email or "").strip().lower()
    claimed: list[str] = []
    for project in store.list_projects():
        if not any(str(m.get("email", "")).lower() == email for m in project.get("pending_invites", [])):
            continue
        # only a hint: the invite is re-read and consumed inside the mutation (a revoked one is not claimed, whatever it said here)
        entry, found = _apply_member(project["id"], email, "customer", claim=True)
        if found and entry:
            store.append_audit(project["id"], email, "invite_claimed", "member", email, {"role": entry.get("role")})
            claimed.append(project["id"])
    return claimed


#: Notices one customer account may send a day; the member is added regardless, so the cap only stops mail (owner 2026-11-08).
_ADDED_NOTICE_DAY_MAX = 30
_added_notices: dict[tuple[str, str], int] = {}


#: A project name with an address or a telephone number in it is not repeated in the letter: the only link there is ours.
_CONTACT_IN_NAME = re.compile(r"(?i)://|@|[^\W_][.．][^\W\d_]{2,}|(?:\d[\s().+/-]*){7,}")


def _added_notice_text(project: dict, project_id: str, who: str, url: str) -> tuple[str, str]:
    """Subject and body of the notice to an address just added to a project, English then Chinese.  No prices, no promises."""
    title = " ".join(str(project.get("title") or project_id).split())[:120]
    named = not _CONTACT_IN_NAME.search(title)
    link = f"{url}/projects/{project_id}/specification"
    subject = "[AeroStator] You were added to a project / 您已被添加到项目" + (f": {title}" if named else "")
    body = "\n".join((
        "Hello,", "",
        f'{who} added you to the project "{title}" on AeroStator.' if named else f"{who} added you to a project on AeroStator.", "",
        f"Open it: {link}",
        "If you have no account yet, create one with this address and the project will be in your list.", "",
        "您好，", "",
        f"{who} 已将您添加到 AeroStator 项目“{title}”。" if named else f"{who} 已将您添加到 AeroStator 的一个项目。", "",
        f"打开项目：{link}",
        "如果您还没有账户，请用此邮箱注册，项目会出现在您的列表中。", "",
        "AeroStator support: support@aerostator.com", ""))
    return subject, body


def _notify_added_member(project_id: str, email: str, user: dict) -> None:
    """One notice when an address joins a project (owner 2026-11-08: it is in the project at once, and it is told).  The answer to the
    caller does not change, and mail trouble never blocks the add."""
    who = _email(user)
    if email == who:
        return
    from motor_ai_sim import users as _users
    try:
        if _users.is_agent(email):
            return
    except Exception:
        log.warning("member notice suppressed because recipient policy is unavailable")
        return
    try:
        can_mail_now = True
        if not access.is_engineer(user):
            day = (who, models.now()[:10])
            if _added_notices.get(day, 0) >= _ADDED_NOTICE_DAY_MAX:
                can_mail_now = False
            else:
                _added_notices[day] = _added_notices.get(day, 0) + 1
        from motor_ai_sim import auth_email as E
        subject, body = _added_notice_text(store.get_project(project_id) or {}, project_id, who, E.app_url())
        from motor_ai_sim.digest import notices
        if notices.enabled():
            if notices.claim_first_invitation(email) and can_mail_now:
                if not E.send(email, subject, body, kind="project-member"):
                    notices.enqueue(email, "project-member", subject, body, project_id=project_id,
                                    identity=f"member:{project_id}:{email}", valid={"project_id": project_id, "member": True})
            else:
                notices.enqueue(email, "project-member", subject, body, project_id=project_id,
                                identity=f"member:{project_id}:{email}", valid={"project_id": project_id, "member": True})
        else:
            if can_mail_now:
                E.send(email, subject, body, kind="project-member")
    except Exception:                                       # noqa: BLE001 - never block the add
        log.warning("member notice failed for %s", project_id, exc_info=True)


@router.post("/{project_id}/members")
async def add_member(request: Request, project_id: str):
    user, _, _ = access.require_project(request, project_id, edit=True)
    body = await request.json()
    email = str(body.get("email") or "").strip().lower() if isinstance(body, dict) else ""
    role = str(body.get("role") or "customer") if isinstance(body, dict) else "customer"
    if not 0 < len(email) <= 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or role not in members.ROLES:
        raise HTTPException(status_code=422, detail="Valid email and role required")
    before = store.get_project(project_id) or {}
    want_prices = body.get("sees_prices") if isinstance(body, dict) else None
    if want_prices is not None and not isinstance(want_prices, bool):
        raise HTTPException(status_code=422, detail="sees_prices must be true or false")
    known = any(str(m.get("email") or "").lower() == email for m in [*before.get("members", []), *before.get("pending_invites", [])])
    _flush_price_audit(project_id)
    entry, found = _apply_member(project_id, email, role, sees_prices=want_prices, actor=user)
    account = found
    store.append_audit(project_id, _email(user), "invite", "member", email,
                       {"role": role, "pending": not bool(account), **({"sees_prices": want_prices} if want_prices is not None else {})})
    if not known:
        _notify_added_member(project_id, email, user)
    answer = {"invited": True, "email": email, "role": role}
    if access.is_engineer(user):
        # staff already see members and pending invites side by side; for anybody else the answer is the same whether the
        # address has an account or not
        answer.update(member=entry if account else None, pending=not bool(account))
    return answer


@router.patch("/{project_id}/members/sees_prices")
async def set_member_sees_prices(request: Request, project_id: str):
    """A project owner or MOTRES staff (admin / global engineer) switches ONE member's ``sees_prices`` (owner 2026-11-22).  Owners always
    see prices and are not switchable; a pending invite carries the flag until it is claimed.  The audit row (who, for whom, old, new)
    is committed WITH the change, the old value read under the lock."""
    user, _, _ = access.require_project(request, project_id, edit=True)
    body = await request.json()
    email = str(body.get("email") or "").strip().lower() if isinstance(body, dict) else ""
    value = body.get("sees_prices") if isinstance(body, dict) else None
    if not email or not isinstance(value, bool):
        raise HTTPException(status_code=422, detail="email and sees_prices (true / false) required")
    _flush_price_audit(project_id)
    outcome: dict = {}

    def mutate(doc: dict) -> None:
        if not access.can_manage_prices(user, doc):
            outcome["status"] = 403
            return
        holders = [m for key in ("members", "pending_invites") for m in doc.get(key, [])
                   if isinstance(m, dict) and str(m.get("email") or "").lower() == email]
        if not holders:
            outcome["status"] = 404
            return
        if any(m.get("role") == "owner" for m in holders):
            outcome["status"] = 422
            return
        before = any(m.get("sees_prices") is True for m in holders)
        for m in holders:
            if value:
                m["sees_prices"] = True
            else:
                m.pop("sees_prices", None)
        if before != value:
            queue_event(doc, _email(user), "sees_prices", "member", email, {"from": before, "to": value})
        doc["updated_at"] = models.now()

    store.mutate_project(project_id, mutate)
    status = outcome.get("status")
    if status == 403:
        raise HTTPException(status_code=403, detail="Only a project owner or MOTRES staff sets who sees the prices")
    if status == 404:
        raise HTTPException(status_code=404, detail="Member not found")
    if status == 422:
        raise HTTPException(status_code=422, detail="A project owner always sees the prices")
    _flush_price_audit(project_id)
    return {"email": email, "sees_prices": value}


@router.delete("/{project_id}/members")
async def remove_member(request: Request, project_id: str, email: str):
    user, _, _ = access.require_project(request, project_id, edit=True)
    email = str(email or "").strip().lower()
    if not email:
        raise HTTPException(status_code=422, detail="Valid email required")
    from motor_ai_sim.development.motors import transaction, _mark_removal_candidates, _key
    with transaction(), users._LOCK:
        seen: dict = {}

        def commit(doc: dict) -> None:
            # decided against the CURRENT document under the project file's lock (the one PATCH sees_prices uses)
            if not doc.get("id"):
                raise HTTPException(status_code=404, detail="Project not found")
            project = copy.deepcopy(doc)
            seen["before"] = copy.deepcopy(doc)
            seen["project"] = project
            updated = copy.deepcopy(project)
            # removing somebody who holds the price grant (an owner, a flagged member or invite) is a permission change too
            holders = [m for key in ("members", "pending_invites") for m in project.get(key, [])
                       if isinstance(m, dict) and str(m.get("email") or "").lower() == email]
            if any(access.holds_price_grant(m) for m in holders):
                if not access.can_manage_prices(user, project):
                    raise HTTPException(status_code=403, detail="Only a project owner or MOTRES staff sets who sees the prices")
                queue_event(updated, _email(user), "sees_prices", "member", email, {"from": True, "to": False, "removed": True})
            previous_members = updated.get("members", [])
            updated["members"] = [m for m in previous_members if str(m.get("email") or "").lower() != email]
            updated["pending_invites"] = [m for m in updated.get("pending_invites", []) if str(m.get("email") or "").lower() != email]
            if len(updated["members"]) == len(previous_members) and len(updated["pending_invites"]) == len(project.get("pending_invites", [])):
                raise HTTPException(status_code=404, detail="Project member not found")
            updated["updated_at"] = models.now()
            seen["updated"] = updated
            doc.update(updated)

        try:
            store.mutate_project(project_id, commit)
            previous_members, updated = seen["project"].get("members", []), seen["updated"]
            store.sync_membership_index(project_id, previous_members, updated["members"])
        except Exception:
            if "updated" in seen:
                _undo_member_change(project_id, email, seen["before"], seen["updated"])
            raise
        # the grants the project made for this member leave with them (owner 2026-10-27), after the commit
        _release_member_grants(updated, project_id, email, "customer_membership_removed", _email(user))
    store.append_audit(project_id, _email(user), "remove", "member", email, {})
    _flush_price_audit(project_id)
    return {"ok": True}



def notify_project_members(project_id: str, message: dict) -> None:
    """Stage 1 notification hook. Stage 2 may deliver notifications here.  A staff-only message is never announced to project members
    (owner 2026-11-24): a delivery built on this hook must go through ``notification_recipients``."""
    return None


def notification_recipients(project: dict, message: dict) -> list[str]:
    """The project members (by address) who may be told about ``message``: every message-visibility mark is applied by ACCOUNT identity."""
    out = []
    for m in members.own(project):
        email = members.address(m)
        if not email:
            continue
        if message.get("staff_only") and not access.is_staff_email(email):
            continue
        if message.get("price_restricted") and not access.sees_prices_email(email, project):
            continue
        out.append(email)
    return out


# Documents of a project (production package files): /api/projects/{project_id}/documents*
from motor_ai_sim.development.documents import router as _documents_router  # noqa: E402
from motor_ai_sim.development.cover import router as _cover_router  # noqa: E402
router.include_router(_documents_router)
router.include_router(_cover_router)
from motor_ai_sim.development.order_requests import router as _order_requests_router  # noqa: E402
router.include_router(_order_requests_router)
from motor_ai_sim.development.agent_pending_routes import router as _agent_pending_router  # noqa: E402
router.include_router(_agent_pending_router)                # what an MCP agent prepared and the person confirms (agent_actions)
from motor_ai_sim.development.assistant_routes import router as _assistant_router  # noqa: E402
router.include_router(_assistant_router)                    # the cards of the assistant in a project: choose, confirm, close
