"""``/api/config-as-built``: mark ONE configuration of a shared die as BUILT - visible, read only (``motor_ai_sim.config_as_built``).

* ``GET  ""``                 every as-built configuration (``?die=`` one die), with who / when / why
* ``GET  /{die}/{cfg}``       its state and its history
* ``PUT  /{die}/{cfg}``       ``{"as_built": true | false, "reason"}``: set or clear it (a reason is required both ways)

A verified signed-in admin only; SHARED-catalog configurations only (404 for a missing one, 409 for another layer).  Allowed while a
project or a Production record links the configuration.  Every change is a history row in the store (same write) and an admin-audit
entry.  The listings and cards carry ``as_built`` (flag and date; who and why for admins); nothing here changes who may SEE a motor.
"""
from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from motor_ai_sim import config_as_built as CAB
from motor_ai_sim.routes import config_archive as _RCA
from motor_ai_sim.routes import family as F

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/config-as-built", tags=["config-as-built"])


class AsBuiltRequest(BaseModel):
    as_built: bool
    reason: str = Field(..., max_length=CAB.REASON_MAX)


def _admin(w: dict) -> str:
    return F._require_verified_admin(w) or "local-dev"


def _unavailable(exc: Exception) -> HTTPException:
    log.error("config_as_built: store cannot be read (%s)", exc)
    return HTTPException(503, detail={"code": "as_built_unavailable",
                                      "message": "The as-built store cannot be read right now; nothing was changed"})


@router.get("")
def list_as_built(die: Optional[str] = None, w: dict = Depends(F.require_catalog_write)):
    _admin(w)
    try:
        return {"configs": CAB.listing(F._check_name(die, "die") if die else None)}
    except CAB.AsBuiltUnavailable as exc:
        raise _unavailable(exc)


@router.get("/{die}/{cfg}")
def as_built_state(die: str, cfg: str, w: dict = Depends(F.require_catalog_write)):
    _admin(w)
    die, cfg = _RCA._existing(die, cfg)
    try:
        return {"die": die, "config": cfg, "as_built": CAB.record(die, cfg), "history": CAB.history(die, cfg)}
    except CAB.AsBuiltUnavailable as exc:
        raise _unavailable(exc)


@router.put("/{die}/{cfg}")
def put_as_built(die: str, cfg: str, req: AsBuiltRequest, w: dict = Depends(F.require_catalog_write)):
    from motor_ai_sim import admin_audit as _AA
    by = _admin(w)
    reason = " ".join(str(req.reason or "").split())
    if not reason:
        raise HTTPException(422, detail="a reason is required")
    with CAB.lock(), CAB.writes_allowed():                  # the one bypass of the write guard: this route and its history row
        die, cfg = _RCA._existing(die, cfg)
        try:
            if req.as_built:
                try:
                    rec = CAB.set_as_built(die, cfg, by=by, reason=reason)
                except ValueError as exc:
                    raise HTTPException(409, detail={"code": "already_as_built", "message": str(exc)})
            else:
                if not CAB.clear_as_built(die, cfg, by=by, reason=reason):
                    raise HTTPException(404, detail=f"'{die}/{cfg}' is not as built")
                rec = None
        except CAB.AsBuiltUnavailable as exc:
            raise _unavailable(exc)
    _AA.record(by, "config.as_built" if req.as_built else "config.as_built_clear", f"{die}/{cfg}", details={"reason": reason})
    log.warning("config_as_built: '%s/%s' %s by %s (%s)", die, cfg, "set" if req.as_built else "cleared", by, reason)
    return {"ok": True, "die": die, "config": cfg, "as_built": rec}
