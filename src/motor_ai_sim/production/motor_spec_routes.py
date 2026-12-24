"""Routes of the motor specification table (owner 2026-12-08).  Mounted by ``api.py`` next to the production router.

Read only, for every production member who may see the production (the factory behind the NDA gate included) and global admins; a project
viewer sees the production header only and gets no table.  The table is built from the linked catalog motor at request time: nothing is stored,
nothing is uploaded, no price is in it."""
from __future__ import annotations

import datetime
from typing import Any, Dict
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response

from motor_ai_sim import auth
from motor_ai_sim.workspace import shared_first
from motor_ai_sim.production import access, internal_text, models, motor_spec, motor_spec_xlsx, spec_config, store

router = APIRouter(prefix="/api/production", tags=["production"])


def _coupled_of(stored: Dict[str, Any]) -> Dict[str, Any]:
    """``{duty: its stored coupled record}``: which duty is continuous (the rated one) is read from it, in the table and on the test sheet alike."""
    return {k: v.get("coupled") for k, v in stored.items() if isinstance(v, dict) and isinstance(v.get("coupled"), dict)}


@shared_first()                     # every member reads the catalog as saved (workspace.shared_first)
def _table(die: str, config: str, production: dict) -> Dict[str, Any]:
    """The table of the production's SPECIFICATION configuration (``spec_config.spec_motor``; the URL's own by default).  ``config`` is the
    as-built configuration of the URL; when the shown one differs the table carries ``spec`` (and the Excel file a line) naming both."""
    from motor_ai_sim import cogging, duty_results
    from motor_ai_sim.routes import family
    as_built = config
    die, config = spec_config.spec_motor(production, die, config)
    try:
        die_doc = family._load_yaml(family._die_file(die), "die")
        cfg_doc = family._load_yaml(family._cfg_file(die, config), "configuration")
    except HTTPException:
        raise HTTPException(status_code=404, detail="The catalog motor of this production was not found.")
    try:
        stored = duty_results.get(die, config) or {}
    except Exception:                                           # noqa: BLE001 - no result store: the yaml duties still speak
        stored = {}
    coupled = _coupled_of(stored)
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
    from motor_ai_sim import voltage_3d
    table = motor_spec.build_table(die=die, config=config, die_doc=die_doc, cfg_doc=cfg_doc, coupled=coupled,
                                   mech_by_duty=stored, mass_info=mass, build_sigs=sigs,
                                   k_flux=voltage_3d.config_k_flux(die_doc, cfg_doc))
    try:
        from motor_ai_sim import motor_designation
        table["designation"] = motor_designation.display_designation(motor_designation.for_motor(die, config))
    except Exception:                                           # noqa: BLE001
        table["designation"] = ""
    table["notes"] = motor_spec.build_notes(table)
    table["revision"] = str((production or {}).get("current_revision") or "1.0")
    table["generated_at"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    spec = spec_config.spec_block(die, as_built, config)
    if spec is not None:
        table["spec"] = spec
    return table


@shared_first()                     # every member reads the catalog as saved (workspace.shared_first)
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
    """What is STORED for the production's motor, in the shape the Configure page reads (``/api/motor-view``), read only.  The factory gets
    it without our internal notes (``internal_text``)."""
    _user, production = access.require_member_with_full_view(request, die, config)
    from motor_ai_sim.development import motors
    response.headers["Cache-Control"] = "no-store"
    sdie, scfg = spec_config.spec_motor(production, die, config)
    path, doc = _catalog_motor(sdie, scfg)
    with shared_first():
        view = motors.motor_view_for(sdie, scfg, path, doc, request.headers.get("authorization"))
    spec = spec_config.spec_block(sdie, config, scfg)
    if spec is not None and isinstance(view, dict):
        view["spec"] = spec
    return internal_text.for_factory(_user, production, view)


@router.get("/{die}/{config}/motor_view/{duty}/field/{kind}")
def get_motor_view_field(request: Request, die: str, config: str, duty: str, kind: str, response: Response):
    _user, production = access.require_member_with_full_view(request, die, config)
    from motor_ai_sim.development import motor_view
    response.headers["Cache-Control"] = "no-store"
    sdie, scfg = spec_config.spec_motor(production, die, config)
    _path, doc = _catalog_motor(sdie, scfg)
    if duty not in {str(d.get("name")) for d in doc.get("duties", []) if isinstance(d, dict)}:
        raise HTTPException(status_code=404, detail="Duty not found")
    with shared_first():
        payload = motor_view.field_payload(sdie, scfg, duty, kind)
        if payload is None:
            raise HTTPException(status_code=404, detail="Not computed")
        verdict = motor_view.with_build_verdict(payload, sdie, doc, duty)
    return internal_text.for_factory(_user, production, verdict)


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


# ── the motor test sheet (owner 2026-12-15: the specification of every motor carries what the factory tests) ─────────────

@shared_first()                     # every member reads the catalog as saved (workspace.shared_first)
def _test_sheet(die: str, config: str, production: dict) -> Dict[str, Any]:
    """The test sheet of the production's SPECIFICATION configuration, built at request time like the table (nothing stored).
    404 for a production that is not a motor (a controller, an assembly, the thrust stand)."""
    from motor_ai_sim import cogging, duty_results, materials
    from motor_ai_sim.motor_tests import model_source
    from motor_ai_sim.production import motor_test_sheet
    from motor_ai_sim.routes import family
    if models.product_type_of(production) != "motor":
        raise HTTPException(status_code=404, detail="The motor test sheet applies to motor productions only.")
    settings = _sheet_settings(die, config)                    # the PRODUCTION's choice, read before the spec motor is resolved
    die, config = spec_config.spec_motor(production, die, config)
    try:
        die_doc = family._load_yaml(family._die_file(die), "die")
        cfg_doc = family._load_yaml(family._cfg_file(die, config), "configuration")
    except HTTPException:
        raise HTTPException(status_code=404, detail="The catalog motor of this production was not found.")
    try:
        stored = duty_results.get(die, config) or {}
    except Exception:                                           # noqa: BLE001 - no result store: the yaml duties still speak
        stored = {}
    try:
        library = materials._load() or {}
    except Exception:                                           # noqa: BLE001 - no magnet cards: no Br scaling, said on the sheet
        library = {}
    try:
        end3d = model_source.resolve_end3d(die_doc, cfg_doc)
    except Exception:                                           # noqa: BLE001 - no passport: EMF / Kv shown missing, never 2-D
        end3d = None
    model = model_source.from_docs(die_doc, cfg_doc, stored, library, end3d=end3d)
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
    table = motor_spec.build_table(die=die, config=config, die_doc=die_doc, cfg_doc=cfg_doc, coupled=_coupled_of(stored), mech_by_duty=stored,
                                   mass_info=mass, build_sigs=sigs)
    rated = (table.get("duties") or {}).get("optimal") or (table.get("duties") or {}).get("peak") or {}
    rated_doc = next((d for d in (cfg_doc.get("duties") or []) if isinstance(d, dict) and d.get("name") == rated.get("name")), {})
    try:
        from motor_ai_sim import motor_designation
        d_out = motor_designation.for_motor(die, config)
        designation = motor_designation.display_designation(d_out)
        built_note = (d_out.get("built") or {}).get("note")
    except Exception:                                           # noqa: BLE001
        designation, built_note = "", None
    sheet = motor_test_sheet.build_sheet(die=die, config=config, cfg_doc=cfg_doc, die_doc=die_doc, production=production,
                                         model=model, build_sigs=sigs, mass_info=mass,
                                         rated_rpm=rated_doc.get("rpm") if isinstance(rated_doc, dict) else None,
                                         designation=designation, settings=settings)
    if built_note:                                              # built with round wire of the modelled area (built_conductor)
        sheet["winding_lines"] = [built_note] + list(sheet.get("winding_lines") or [])
    sheet["revision"] = str((production or {}).get("current_revision") or "1.0")
    sheet["generated_at"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    return sheet


SHEET_SETTINGS_FILE = "test_sheet.json"


def _sheet_settings(die: str, config: str) -> Dict[str, Any]:
    """The production's rows-off / notes setting of the test sheet (``motor_test_sheet.clean_settings``); none stored = every row.
    A stored value that no longer reads is refused loudly (503), never silently widened to all ten rows."""
    from motor_ai_sim.production import motor_test_sheet
    doc = store.load_file(die, config, SHEET_SETTINGS_FILE) or {}
    try:
        return motor_test_sheet.clean_settings({"off": doc.get("off"), "notes": doc.get("notes")})
    except ValueError as exc:
        raise HTTPException(status_code=503, detail="The stored test sheet setting of this production does not read: %s" % exc)


@router.get("/{die}/{config}/motor_test_sheet/settings")
def get_motor_test_sheet_settings(request: Request, die: str, config: str):
    """The standard rows (id + text), which are off, the notes, whether the caller may change them and - for editors - the history."""
    from motor_ai_sim.production import motor_test_sheet
    user, production = access.require_member_with_full_view(request, die, config)
    if models.product_type_of(production) != "motor":
        raise HTTPException(status_code=404, detail="The motor test sheet applies to motor productions only.")
    can = access.can_edit(str(user.get("email") or ""), production, access.is_admin(user))
    out: Dict[str, Any] = {**_sheet_settings(die, config), "rows": list(motor_test_sheet.STANDARD_ROWS),
                           "note_max": motor_test_sheet.NOTE_MAX, "can_edit": can}
    if can:
        out["history"] = list((store.load_file(die, config, SHEET_SETTINGS_FILE) or {}).get("history") or [])
    return out


@router.put("/{die}/{config}/motor_test_sheet/settings")
async def put_motor_test_sheet_settings(request: Request, die: str, config: str):
    """Body ``{off: [row ids], notes: {row id: text}}``.  The production's owner and engineers and the admins (``can_edit``); the
    factory reads the sheet, it does not choose its rows.  The value and its history row (who, when, old -> new) are one write;
    the audit log gets the change."""
    from motor_ai_sim.production import motor_test_sheet
    user, production = access.require_editor_with_full_view(request, die, config)
    if models.product_type_of(production) != "motor":
        raise HTTPException(status_code=404, detail="The motor test sheet applies to motor productions only.")
    try:
        body = await request.json()
    except Exception:                                           # noqa: BLE001
        body = None
    try:
        new = motor_test_sheet.clean_settings(body)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    who = str(user.get("email") or "").strip().lower()
    old = _sheet_settings(die, config)

    def put(d):
        d["off"], d["notes"] = new["off"], new["notes"]
        d.setdefault("history", []).append({"at": models._now(), "by": who, "old": old, "new": new})
    if new != old:
        store.mutate_file(die, config, SHEET_SETTINGS_FILE, put)
        store.append_audit(die, config, models.audit_entry(who, "update", "motor_test_sheet_settings", "motor_test_sheet",
                                                           {"old": old, "new": new}))
    return {**new, "changed": new != old}


@router.get("/{die}/{config}/motor_test_sheet")
def get_motor_test_sheet(request: Request, die: str, config: str):
    _user, production = access.require_member_with_full_view(request, die, config)
    return _test_sheet(die, config, production)


def _sheet_file(request: Request, die: str, config: str, kind: str) -> Response:
    from motor_ai_sim.production import motor_test_sheet_export as X
    user, production = access.require_member_with_full_view(request, die, config)
    sheet = _test_sheet(die, config, production)
    if kind == "pdf":
        try:
            data, media, name = X.build_pdf(sheet), X.PDF_MEDIA_TYPE, X.file_name(sheet, "pdf")
        except Exception as exc:                                # noqa: BLE001 - no font / ReportLab: the Excel file still works
            raise HTTPException(status_code=503, detail="The PDF of the test sheet cannot be made here: %s" % exc)
    else:
        data, media, name = X.build_workbook(sheet), X.XLSX_MEDIA_TYPE, X.file_name(sheet, "xlsx")
    store.append_audit(die, config, models.audit_entry(
        str(user.get("email") or "").strip().lower(), "download", "motor_test_sheet_" + kind, "motor_test_sheet", {}))
    return Response(content=data, media_type=media, headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


@router.get("/{die}/{config}/motor_test_sheet.xlsx")
def get_motor_test_sheet_xlsx(request: Request, die: str, config: str):
    return _sheet_file(request, die, config, "xlsx")


@router.get("/{die}/{config}/motor_test_sheet.pdf")
def get_motor_test_sheet_pdf(request: Request, die: str, config: str):
    return _sheet_file(request, die, config, "pdf")


# ── which configuration the specification shows (spec_config; admin only to set) ─────────────────────────────────────────────

@router.get("/{die}/{config}/spec_config")
def get_spec_config(request: Request, die: str, config: str):
    """The stored spec configuration (null = the URL's own), the one shown now, and - for editors and admins - the history of changes."""
    user, production = access.require_member_with_full_view(request, die, config)
    value = spec_config.stored_value(production)
    out: Dict[str, Any] = {"die": die, "as_built": config, "spec_config": value, "current": value or config}
    if access.can_edit(str(user.get("email") or ""), production, access.is_admin(user)):
        out["history"] = spec_config.history(production)
    return out


@router.put("/{die}/{config}/spec_config")
async def put_spec_config(request: Request, die: str, config: str, admin_user: dict = Depends(auth.require_admin)):
    """Body ``{config: <configuration of the same die> | null, reason}``.  Admin only; refuses another die's, a missing or an archived
    configuration; the value and its history row are one write; the audit log gets the change."""
    if access.load_production(die, config) is None:
        raise HTTPException(status_code=404, detail="Production not found.")
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict) or "config" not in body:
        raise HTTPException(status_code=422, detail="Body {config: <name> | null, reason} expected.")
    target = body.get("config")
    if isinstance(target, dict):                         # {die, config}: only the production's own die is accepted
        if str(target.get("die") or die) != die:
            raise HTTPException(status_code=422, detail="The specification configuration must be a configuration of die '%s'." % die)
        target = target.get("config")
    if body.get("die") not in (None, "", die):
        raise HTTPException(status_code=422, detail="The specification configuration must be a configuration of die '%s'." % die)
    who = str(admin_user.get("email") or "").strip().lower()
    done = spec_config.set_spec_config(die, config, target, by=who, reason=str(body.get("reason") or ""))
    store.append_audit(die, config, models.audit_entry(who, "update", "spec_config", f"{die}/{config}",
                                                       {"from": done["old"], "to": done["spec_config"], "reason": done["row"]["reason"]}))
    return {"die": die, "as_built": config, "spec_config": done["spec_config"], "current": done["spec_config"] or config, "row": done["row"]}
