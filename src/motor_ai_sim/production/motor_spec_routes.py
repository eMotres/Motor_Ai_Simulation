"""Routes of the motor specification table (owner 2026-12-08).  Mounted by ``api.py`` next to the production router.

Read only, for every production member who may see the production (the factory behind the NDA gate included) and global admins; a project
viewer sees the production header only and gets no table.  The table is built from the linked catalog motor at request time: nothing is stored,
nothing is uploaded, no price is in it."""
from __future__ import annotations

import datetime
from typing import Any, Dict
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from motor_ai_sim.production import access, models, motor_spec, motor_spec_xlsx, store

router = APIRouter(prefix="/api/production", tags=["production"])


def _table(die: str, config: str, production: dict) -> Dict[str, Any]:
    from motor_ai_sim import cogging, duty_results
    from motor_ai_sim.routes import family
    try:
        die_doc = family._load_yaml(family._die_file(die), "die")
        cfg_doc = family._load_yaml(family._cfg_file(die, config), "configuration")
    except HTTPException:
        raise HTTPException(status_code=404, detail="The catalog motor of this production was not found.")
    try:
        stored = duty_results.get(die, config) or {}
    except Exception:                                           # noqa: BLE001 - no result store: the yaml duties still speak
        stored = {}
    coupled = {k: v.get("coupled") for k, v in stored.items() if isinstance(v, dict) and isinstance(v.get("coupled"), dict)}
    mass = None
    try:
        from motor_ai_sim.modules import motor_mass
        fm = motor_mass.full_mass(die, config, dies_dir=family._die_dir(die).parent)
        mass = {"full_kg": fm.total_kg, "active_kg": fm.active_kg, "partial": fm.partial}
    except Exception:                                           # noqa: BLE001 - a mass hiccup leaves the active mass
        mass = None
    try:
        sigs = cogging.current_build_sigs(die_doc, cfg_doc)
    except Exception:                                           # noqa: BLE001 - no signature: every stamp reads as older
        sigs = ()
    table = motor_spec.build_table(die=die, config=config, die_doc=die_doc, cfg_doc=cfg_doc, coupled=coupled,
                                   mech_by_duty=stored, mass_info=mass, build_sigs=sigs)
    try:
        from motor_ai_sim import motor_designation
        table["designation"] = motor_designation.for_motor(die, config).get("designation") or ""
    except Exception:                                           # noqa: BLE001
        table["designation"] = ""
    table["revision"] = str((production or {}).get("current_revision") or "1.0")
    table["generated_at"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    return table


def _configure_open(request: Request, die: str, config: str) -> bool:
    """May this account open the catalog motor in Configure?  The catalog's own rule (a grant, a published die or a public configuration): a production
    membership gives no catalog access, so the factory's account may not."""
    from motor_ai_sim.routes import family
    try:
        family._require_die_access(die, request.headers.get("authorization"), config)
        return True
    except HTTPException:
        return False
    except Exception:                                           # noqa: BLE001 - unknown: no link
        return False


@router.get("/{die}/{config}/motor_spec")
def get_motor_spec(request: Request, die: str, config: str):
    _user, production = access.require_member_with_full_view(request, die, config)
    table = _table(die, config, production)
    table["configure_open"] = _configure_open(request, die, config)
    return table


@router.get("/{die}/{config}/motor_spec.xlsx")
def get_motor_spec_xlsx(request: Request, die: str, config: str):
    user, production = access.require_member_with_full_view(request, die, config)
    table = _table(die, config, production)
    data = motor_spec_xlsx.build_workbook(table)
    store.append_audit(die, config, models.audit_entry(
        str(user.get("email") or "").strip().lower(), "download", "motor_spec_xlsx", "motor_spec", {}))
    return Response(content=data, media_type=motor_spec_xlsx.XLSX_MEDIA_TYPE,
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(motor_spec_xlsx.file_name(table))}"})
