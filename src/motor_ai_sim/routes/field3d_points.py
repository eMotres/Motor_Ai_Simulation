"""Administrator-adopted 3-D results beside the catalogue's stored duty results."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from pydantic import BaseModel, Field

from motor_ai_sim import auth, duty_results
from motor_ai_sim.auth import require_admin
from motor_ai_sim.development.access import is_staff
from motor_ai_sim.field3d import point_results
from motor_ai_sim.routes import family
from motor_ai_sim.routes.field3d import _motor

router = APIRouter(prefix="/api/static3d/points", tags=["static3d"])


class AdoptPoint(BaseModel):
    die: str
    config: str
    duty: str
    kind: str
    run: dict[str, Any]
    thermal: dict[str, Any] | None = None
    missing: list[str] = Field(default_factory=list)
    limits: dict[str, float] = Field(default_factory=dict)
    equivalent: str | None = None
    release: str | int | None = None
    note: str = ""
    assumed: list[dict[str, Any]] = Field(default_factory=list)


def _catalogue(die: str, config: str, authorization: str | None) -> tuple[str, str, dict, dict]:
    die, config = _motor(die, config, authorization)
    cfg_doc = family.config_doc(die, config)
    if not die or not config or cfg_doc is None:
        raise HTTPException(404, detail="Motor not found")
    return die, config, family._die_doc_for_sig(die), cfg_doc


def _duty(cfg_doc: dict, name: str) -> dict:
    duty = next((d for d in cfg_doc.get("duties", []) if isinstance(d, dict) and d.get("name") == name), None)
    if duty is None:
        raise HTTPException(404, detail="Duty not found")
    return duty


@router.get("")
def get_points(die: str, config: str, response: Response, authorization: str | None = Header(default=None)):
    response.headers["Cache-Control"] = "no-store"
    die, config, die_doc, cfg_doc = _catalogue(die, config, authorization)
    user = auth.resolve_user(authorization)
    if not (is_staff(user) or auth.solve_exempt_account(str((user or {}).get("email") or ""))):
        return {"rows": [], "can_write": False}
    return {"rows": point_results.view(die, config, die_doc, cfg_doc),
            "can_write": bool(is_staff(user) and auth.caller_identity(authorization)["is_admin"])}


@router.post("")
def adopt_point(body: AdoptPoint, authorization: str | None = Header(default=None), _admin: dict = Depends(require_admin)):
    die, config, die_doc, cfg_doc = _catalogue(body.die, body.config, authorization)
    duty = _duty(cfg_doc, body.duty)
    try:
        stored_cooling = point_results.catalogue_cooling(duty_results.get(die, config).get(body.duty)) if body.kind in ("coupled", "body") else None
        entry = point_results.form_entry(body.run, body.thermal, kind=body.kind, missing=body.missing,
                                         limits=body.limits, note=body.note, equivalent=body.equivalent,
                                         die_doc=die_doc, cfg_doc=cfg_doc, duty=duty, stored_cooling=stored_cooling,
                                         assumed=body.assumed)
    except point_results.MotorDiffers as exc:
        raise HTTPException(409, detail={"code": "motor_differs", "differs": exc.differs}) from exc
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    entry["adopted_utc"] = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    entry["adopted_by"] = _admin.get("email") or _admin.get("uid")
    if body.release is not None:
        entry["solver"]["release"] = " ".join(str(body.release).split())[:100]
    try:
        replaced = point_results.put(die, config, body.duty, entry)
    except point_results.StoreUnreadable as exc:
        raise HTTPException(500, detail=str(exc)) from exc
    return {"ok": True, "replaced": replaced,
            "entry": {k: v for k, v in entry.items() if k not in {"geometry", "history", "inputs"}}}


@router.delete("")
def remove_point(die: str, config: str, duty: str, authorization: str | None = Header(default=None), _admin: dict = Depends(require_admin)):
    die, config, die_doc, cfg_doc = _catalogue(die, config, authorization)
    stored_name = point_results.resolve_name(die, config, duty, die_doc, cfg_doc)
    try:
        removed = point_results.remove(die, config, stored_name)
    except point_results.StoreUnreadable as exc:
        raise HTTPException(500, detail=str(exc)) from exc
    if not removed:
        raise HTTPException(404, detail="3-D point result not found")
    return {"ok": True}
