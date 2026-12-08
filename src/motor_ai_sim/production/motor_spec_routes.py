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
    table["notes"] = motor_spec.build_notes(table)
    table["revision"] = str((production or {}).get("current_revision") or "1.0")
    table["generated_at"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    return table


def _catalog_motor(die: str, config: str):
    """``(cfg_path, cfg_doc)`` of the production's own catalog motor.  The production link is the permission for this ONE motor: the catalog grants are not
    asked here (the caller already passed the production gate), and only the die / configuration of the URL is read."""
    import yaml
    from pathlib import Path
    from motor_ai_sim.routes import family
    try:
        path = Path(str(family._cfg_file(family._check_name(die, "die"), family._check_name(config, "configuration"))))
    except HTTPException:
        raise HTTPException(status_code=404, detail="The catalog motor of this production was not found.")
    if not path.is_file():
        raise HTTPException(status_code=404, detail="The catalog motor of this production was not found.")
    doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return path, doc if isinstance(doc, dict) else {}


@router.get("/{die}/{config}/motor_view")
def get_motor_view(request: Request, die: str, config: str, response: Response):
    """What is STORED for the production's motor, in the shape the Configure page reads (``/api/motor-view``), read only."""
    access.require_member_with_full_view(request, die, config)
    from motor_ai_sim.development import motors
    response.headers["Cache-Control"] = "no-store"
    path, doc = _catalog_motor(die, config)
    return motors.motor_view_for(die, config, path, doc, request.headers.get("authorization"))


@router.get("/{die}/{config}/motor_view/{duty}/field/{kind}")
def get_motor_view_field(request: Request, die: str, config: str, duty: str, kind: str, response: Response):
    access.require_member_with_full_view(request, die, config)
    from motor_ai_sim.development import motor_view
    response.headers["Cache-Control"] = "no-store"
    _path, doc = _catalog_motor(die, config)
    if duty not in {str(d.get("name")) for d in doc.get("duties", []) if isinstance(d, dict)}:
        raise HTTPException(status_code=404, detail="Duty not found")
    payload = motor_view.field_payload(die, config, duty, kind)
    if payload is None:
        raise HTTPException(status_code=404, detail="Not computed")
    return motor_view.with_build_verdict(payload, die, doc, duty)


@router.get("/{die}/{config}/motor_spec")
def get_motor_spec(request: Request, die: str, config: str):
    _user, production = access.require_member_with_full_view(request, die, config)
    return _table(die, config, production)


@router.get("/{die}/{config}/motor_spec.xlsx")
def get_motor_spec_xlsx(request: Request, die: str, config: str):
    user, production = access.require_member_with_full_view(request, die, config)
    table = _table(die, config, production)
    data = motor_spec_xlsx.build_workbook(table)
    store.append_audit(die, config, models.audit_entry(
        str(user.get("email") or "").strip().lower(), "download", "motor_spec_xlsx", "motor_spec", {}))
    return Response(content=data, media_type=motor_spec_xlsx.XLSX_MEDIA_TYPE,
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(motor_spec_xlsx.file_name(table))}"})
