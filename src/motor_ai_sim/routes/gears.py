"""Gear and gearbox routes - /api/gears (stage 2 of the gear module; staff only, no storage).

    POST /api/gears/evaluate    one operating point or a duty spectrum (operation "point" | "spectrum")
    POST /api/gears/assembly    outline description of the chain (outline_once / outline_stride shrink the payload)
    POST /api/gears/pose        every member's placement at input_angle_deg
    POST /api/gears/template    plain editor fields -> a COMPLETE canonical GearboxRequest record (built by the core constructors)
    POST /api/gears/step        zip: one STEP file per different gear, the gear table and the placement table (?unit=&revision=)
    GET  /api/gears/catalogues  the four lists below in one answer
    GET  /api/gears/catalogues/{materials|lubricants|bearings|presets}

The body of every POST is the schema-v1 ``GearboxRequest`` record (``GearboxRequest.to_dict()``); the answer is the schema-v1
``GearboxResponse`` record, unchanged (``result.passed`` and ``result.pass_reasons`` are the core's, never recomputed here).
The route fixes the operation: a body that omits ``operation`` gets the route's, a body that names another one is refused.
A body the core rejects answers 422 with ``{"detail": {"error": "validation", "errors": [{"path", "code", "message"}]}}``;
``path`` is the RFC 6901 pointer of the offending field (``/stages/0/gear1/z``).

Access: MOTRES staff (engineer or admin) only - the simulation is closed to clients.  Nothing here reads or writes a store.
The calculation is a screening estimate; see docs/gear_module/CORE_API_AND_LIMITATIONS.md for what the answer does not cover.
"""
from __future__ import annotations

import logging
import re
import tempfile
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, Response

from motor_ai_sim import auth as _auth
from motor_ai_sim.gears import (DutyBin, DutySpectrum, FieldValidationError, GearBearingSpec, GearSpec, GearboxRequest,
                                CarrierSpec, KeyOrSplineSpec, PairStageSpec, PlanetPinSpec, PlanetaryStageSpec, RingRimFixationSpec, ShaftSectionSpec, list_bearing_catalogue,
                                list_lubricant_catalogue, list_material_catalogue, list_preset_catalogue)

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/gears", tags=["gears"])

# Belt for RoleGateMiddleware: the same tier as the dependency below (engineer or admin), for every method.
for _method in ("GET", "POST"):
    if (_method, "/api/gears", "engineer") not in _auth._GATED_PREFIX:
        _auth._GATED_PREFIX.append((_method, "/api/gears", "engineer"))


def require_staff(authorization: Optional[str] = Header(default=None)) -> Dict[str, Any]:
    """Dependency: engineer or admin account (MOTRES staff); anonymous 401, other roles 403."""
    is_admin, user = _auth._is_admin_caller(authorization)
    if not _auth.AUTH_ENFORCE and not _auth._ADMIN_EMAILS:
        return user or {"uid": "local-dev", "email": None, "role": "admin"}
    if user is None and not is_admin:
        raise HTTPException(status_code=401, detail="Sign in to use this feature.")
    role = "admin" if is_admin else (user.get("role") if user else "anon")
    if _auth._ROLE_RANK.get(role, -1) < _auth._ROLE_RANK["engineer"]:
        raise HTTPException(status_code=403, detail="The gear module is open to MOTRES staff only.")
    return user or {"uid": "local-dev", "email": None, "role": role}


def _invalid(errors) -> HTTPException:
    return HTTPException(status_code=422, detail={"error": "validation", "errors": errors})


def _run(body: Any, operation: str):
    if not isinstance(body, dict):
        raise _invalid([dict(path="", code="invalid_value", message="Expected a JSON object")])
    data = dict(body)
    named = data.setdefault("operation", operation)
    if named != operation:
        raise _invalid([dict(path="/operation", code="invalid_value",
                             message=f"This route computes operation {operation!r}, not {named!r}")])
    try:
        return GearboxRequest.from_dict(data).execute().to_dict()
    except FieldValidationError as exc:
        raise _invalid([exc.to_dict()])
    except (ValueError, TypeError, KeyError) as exc:
        # A legacy low-level constructor error without a pointer: the whole request is named.
        raise _invalid([dict(path="", code="invalid_value", message=str(exc))])


@router.post("/evaluate")
def evaluate(body: Any = Body(...), _staff: Dict[str, Any] = Depends(require_staff)) -> Dict[str, Any]:
    """Point (default) or spectrum evaluation; ``operation`` must be "point" or "spectrum" when given."""
    operation = body.get("operation") if isinstance(body, dict) else None
    if operation not in (None, "point", "spectrum"):
        raise _invalid([dict(path="/operation", code="invalid_value",
                             message="evaluate computes 'point' or 'spectrum'; use /assembly or /pose")])
    if operation is None:
        operation = "spectrum" if isinstance(body, dict) and body.get("spectrum") is not None else "point"
    return _run(body, operation)


@router.post("/assembly")
def assembly(body: Any = Body(...), _staff: Dict[str, Any] = Depends(require_staff)) -> Dict[str, Any]:
    return _run(body, "assembly")


@router.post("/pose")
def pose(body: Any = Body(...), _staff: Dict[str, Any] = Depends(require_staff)) -> Dict[str, Any]:
    return _run(body, "pose")


@router.post("/step")
def step(body: Any = Body(...), unit: str = Query("", max_length=60), revision: str = Query("A", max_length=10),
         _staff: Dict[str, Any] = Depends(require_staff)) -> Response:
    """The gears of the request's chain as STEP files in one zip (``gears/step_export.py``).  Nothing is stored."""
    from motor_ai_sim.cadquery_geometry import cadquery_probe
    from motor_ai_sim.gears import step_export

    if not isinstance(body, dict):
        raise _invalid([dict(path="", code="invalid_value", message="Expected a JSON object")])
    usable, reason = cadquery_probe()
    if not usable:
        raise HTTPException(status_code=503, detail=f"The CAD kernel is not available: {reason}")
    try:
        request = GearboxRequest.from_dict({**body, "operation": "assembly"})
        with tempfile.TemporaryDirectory(prefix="gear-step-") as tmp:
            files = step_export.gear_files(request.stages, through_bore_mm=request.through_bore_mm)
            data = step_export.zip_bytes(step_export.write_step_files(files, Path(tmp), unit=unit, revision=revision))
    except FieldValidationError as exc:
        raise _invalid([exc.to_dict()])
    except (ValueError, TypeError, KeyError) as exc:
        raise _invalid([dict(path="", code="invalid_value", message=str(exc))])
    name = "_".join(x for x in ("Gears", re.sub(r"[^A-Za-z0-9.\-]+", "_", unit).strip("_"), "3d",
                                "rev" + (re.sub(r"[^A-Za-z0-9.\-]+", "", revision) or "A")) if x)
    return Response(data, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}.zip"'})


_CATALOGUES = {"materials": list_material_catalogue, "lubricants": list_lubricant_catalogue,
               "bearings": list_bearing_catalogue, "presets": list_preset_catalogue}


@router.get("/catalogues")
def catalogues(_staff: Dict[str, Any] = Depends(require_staff)) -> Dict[str, Any]:
    return {name: fn() for name, fn in _CATALOGUES.items()}


@router.get("/catalogues/{name}")
def catalogue(name: str, _staff: Dict[str, Any] = Depends(require_staff)) -> Dict[str, Any]:
    fn = _CATALOGUES.get(name)
    if fn is None:
        raise HTTPException(status_code=404, detail={"error": f"unknown catalogue {name!r}", "catalogues": sorted(_CATALOGUES)})
    return {name: fn()}


# ---------------------------------------------------------------------------------------------------- template
# The decoder wants complete canonical records (derived metric_availability included), so a client never writes request JSON
# by hand: it sends plain fields here and gets the record back, ready for /evaluate, /assembly or /pose.  Nothing is stored.

_PLANETARY_ROLES = ("sun", "planet", "planet2", "ring")
_PAIR_ROLES = ("gear1", "gear2")
_REQUEST_FIELDS = ("operation", "request_id", "name", "lubricant", "input_speed_rpm", "torque_Nm", "torque_at",
                   "power_direction", "temp_C", "preset_name", "housing_area_m2", "h_conv_W_m2K", "input_shaft_mm",
                   "output_shaft_mm", "input_angle_deg", "outline_stride", "outline_once", "through_bore_mm")
_BEARING_SLOTS = ("planet_bearing", "input_bearing", "output_bearing",
                  "bearing_1a", "bearing_1b", "bearing_2a", "bearing_2b")


def planet_bearing_default(z: int, m_n_mm: float, x: float = 0., hf_star: float = 1.25) -> Optional[str]:
    """Largest core-rateable catalogue bearing whose OD fits in the planet: OD <= root diameter - 3 module (1.5 m rim each side).

    Not the preset default: the only card that fits the humanoid-joint planets (OD 5 mm) is overloaded (the core rates it failed),
    so the preset carries no bearings and the engineer picks them; bearings.planet_bearing = "auto" asks for this rule."""
    max_od = m_n_mm * (z + 2. * x - 2. * hf_star) - 3. * m_n_mm
    fits = [b for b in list_bearing_catalogue() if b["core_supported"] and b["D_mm"] <= max_od]
    return max(fits, key=lambda b: (b["D_mm"], b["d_mm"]))["name"] if fits else None


def _humanoid_default() -> Dict[str, Any]:
    """The humanoid-joint starting point: two planetary stages, 12.884:1 (9.8 N*m at 247 rpm out)."""
    def stage(name, zs, zp, zr, n, b):
        return {"kind": "planetary", "name": name, "n_planets": n,
                "gears": {"sun": {"z": zs, "m_n_mm": .5, "b_mm": b, "tooth_thickness_allowance_mm": .02},
                          "planet": {"z": zp, "m_n_mm": .5, "b_mm": b, "tooth_thickness_allowance_mm": .02},
                          "ring": {"z": zr, "m_n_mm": .5, "b_mm": b, "tooth_thickness_allowance_mm": .02}}}
    return {"preset_name": "humanoid_robot_joint", "lubricant": "ROBOT_GREASE_NLGI1_PAO", "name": "joint",
            "input_speed_rpm": 3182., "torque_Nm": 9.8, "torque_at": "output",
            "stages": [stage("s1", 40, 32, 104, 3, 10.), stage("s2", 38, 30, 98, 4, 12.)]}


_PART_SLOTS = {"planet_pin": PlanetPinSpec, "carrier": CarrierSpec, "ring_rim_fixation": RingRimFixationSpec, "input_shaft_section": ShaftSectionSpec,
               "output_shaft_section": ShaftSectionSpec, "key_or_spline_in": KeyOrSplineSpec, "key_or_spline_out": KeyOrSplineSpec,
               "shaft1_section": ShaftSectionSpec, "shaft2_section": ShaftSectionSpec, "key_or_spline_1": KeyOrSplineSpec, "key_or_spline_2": KeyOrSplineSpec,
               # a bearing that is not a catalogue card, sent back as a full object (an opened record is saved as it was)
               "planet_bearing": GearBearingSpec, "input_bearing": GearBearingSpec, "output_bearing": GearBearingSpec, "bearing_1a": GearBearingSpec, "bearing_1b": GearBearingSpec,
               "bearing_2a": GearBearingSpec, "bearing_2b": GearBearingSpec}


def _build_stage(i: int, raw: Any):
    path = "/stages/" + str(i)
    if not isinstance(raw, dict):
        raise FieldValidationError(path, "Expected an object")
    data = dict(raw)
    kind = data.pop("kind", "planetary")
    gears_in = data.pop("gears", {}) or {}
    bearings_in = data.pop("bearings", {}) or {}
    roles = _PLANETARY_ROLES if kind in ("planetary", "compound_planetary") else _PAIR_ROLES
    gears = {}
    for role, spec in gears_in.items():
        if role not in roles:
            raise FieldValidationError(path + "/gears/" + str(role), "Unknown gear role for this stage kind", "unknown_field")
        if spec is None:
            continue
        if not isinstance(spec, dict):
            raise FieldValidationError(path + "/gears/" + role, "Expected an object")
        spec = dict(spec)
        if role == "ring" or (role == "gear2" and kind == "internal_pair"):
            spec["is_internal"] = True
        try:
            gears[role] = GearSpec(**spec)
        except FieldValidationError as exc:
            raise FieldValidationError(path + "/gears/" + role + exc.path, exc.message, exc.code) from exc
        except (TypeError, ValueError) as exc:
            raise FieldValidationError(path + "/gears/" + role, str(exc)) from exc
    for slot, name in bearings_in.items():
        if slot not in _BEARING_SLOTS:
            raise FieldValidationError(path + "/bearings/" + str(slot), "Unknown bearing slot", "unknown_field")
        if name == "auto" and slot == "planet_bearing" and "planet" in gears:
            g = gears["planet"]
            name = planet_bearing_default(g.z, g.m_n_mm, g.x, g.hf_star)   # largest catalogue card that fits; None leaves it empty
        if name:
            try:
                data[slot] = GearBearingSpec.from_library(name)
            except (KeyError, ValueError) as exc:
                raise FieldValidationError(path + "/bearings/" + slot, str(exc), "unknown_reference") from exc
    for slot, cls in _PART_SLOTS.items():                                         # the construction fields (owner 2026-11-30): plain objects -> their spec classes
        if isinstance(data.get(slot), dict):
            try:
                data[slot] = cls(**data[slot])
            except FieldValidationError as exc:
                raise FieldValidationError(path + "/" + slot + exc.path, exc.message, exc.code) from exc
            except (TypeError, ValueError) as exc:
                raise FieldValidationError(path + "/" + slot, str(exc)) from exc
    try:
        if kind in ("planetary", "compound_planetary"):
            if kind == "compound_planetary" and "planet2" not in gears:
                raise FieldValidationError(path + "/gears/planet2", "A compound planetary stage needs planet2", "missing_field")
            return PlanetaryStageSpec(**gears, **data)
        return PairStageSpec(**gears, kind="spur_pair" if kind == "pair" else kind, **data)
    except FieldValidationError:
        raise
    except (TypeError, ValueError) as exc:
        raise FieldValidationError(path, str(exc)) from exc


def build_template(body: Dict[str, Any]) -> Dict[str, Any]:
    body = dict(body or {})
    if "stages" not in body:
        body = {**_humanoid_default(), **body}
    unknown = sorted(set(body) - set(_REQUEST_FIELDS) - {"stages", "spectrum"})
    if unknown:
        raise FieldValidationError("/" + unknown[0], "Unknown field", "unknown_field")
    stages_in = body["stages"]
    if not isinstance(stages_in, list) or not stages_in:
        raise FieldValidationError("/stages", "Expected non-empty stage list")
    kwargs = {k: body[k] for k in _REQUEST_FIELDS if k in body}
    sp = body.get("spectrum")
    if sp is not None:
        if not isinstance(sp, dict) or not isinstance(sp.get("bins"), list) or not sp["bins"]:
            raise FieldValidationError("/spectrum/bins", "Expected non-empty bin list")
        sp = dict(sp)
        try:
            bins = [DutyBin(**b) for b in sp.pop("bins")]
            kwargs["spectrum"] = DutySpectrum(bins, **sp)
        except FieldValidationError:
            raise
        except (TypeError, ValueError) as exc:
            raise FieldValidationError("/spectrum", str(exc)) from exc
        kwargs.setdefault("operation", "spectrum")
    stages = [_build_stage(i, s) for i, s in enumerate(stages_in)]
    return GearboxRequest(stages, **kwargs).to_dict()


@router.get("/part_tree")
def part_tree(_staff: Dict[str, Any] = Depends(require_staff)) -> Dict[str, Any]:
    """The gearbox's share of THE part tree (``motor_ai_sim.part_tree``): the one tree of the motor and the gearbox, so the Gears 3-D view and the whole-actuator view agree."""
    from motor_ai_sim import part_tree as PT
    return PT.gearbox_tree()


@router.post("/template")
def template(body: Any = Body(default=None), _staff: Dict[str, Any] = Depends(require_staff)) -> Dict[str, Any]:
    """Plain fields (an empty body gives the humanoid-joint default) -> complete canonical GearboxRequest record."""
    if body is not None and not isinstance(body, dict):
        raise _invalid([dict(path="", code="invalid_value", message="Expected a JSON object")])
    try:
        return build_template(body or {})
    except FieldValidationError as exc:
        raise _invalid([exc.to_dict()])
    except (ValueError, TypeError, KeyError) as exc:
        raise _invalid([dict(path="", code="invalid_value", message=str(exc))])
