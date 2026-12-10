"""``/api/config-as-built``: mark ONE configuration of a shared die as BUILT - visible, read only (``motor_ai_sim.config_as_built``).

* ``GET  ""``                 every as-built configuration (``?die=`` one die), with who / when / why
* ``GET  /{die}/{cfg}``       its state and its history
* ``PUT  /{die}/{cfg}``       ``{"as_built": true | false, "reason", "pin"?}``: set or clear it (a reason is required both ways); ``pin`` pins first
* ``POST /{die}/{cfg}/pin``   ``{"reason"}``: pin the RESOLVED build into the configuration (every die value it does not state, its effective
                              bend radius / overhang), after proving the resolved build is unchanged - also on a configuration that is already
                              as built; it is how a later die sheet change reaches the other configurations and not this one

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
    pin: bool = False            # with ``as_built: true``: pin the resolved build first (the die's values the configuration does not state), atomically


class PinRequest(BaseModel):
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


def _plan_pin(die: str, cfg: str) -> tuple:
    """``(new configuration document or None, what is pinned)`` - computed, NOT written.  The die's values the configuration does not state go into its
    ``geometry_overrides`` (the die's own typed coil values and its effective lead dimension included), its effective bend radius / overhang into
    ``coil_overrides``.  The RESOLVED build must be identical or this refuses (409).  Only what the die STATES is pinned: a sheet default the die never
    stated, and the mechanical part materials (no per-configuration consumer), stay protected by the guard itself (a change is refused)."""
    from motor_ai_sim import coil_build as CB
    from motor_ai_sim.geometry.motor_geometry import is_compared_geometry_input
    d = F._load_yaml(F._die_file(die), "die")
    c = F._load_yaml(F._cfg_file(die, cfg), "configuration")
    before = CAB.resolved_build_sig(d, c, die, cfg)
    ov = dict(c.get("geometry_overrides") or {})
    pinned = {}
    for k, v in (d.get("geometry") or {}).items():
        if v is None or ov.get(k) is not None or not is_compared_geometry_input(k, d.get("geometry") or {}):
            continue
        ov[k] = v
        pinned[k] = v
    full = CAB.merge_for_pin(d, {**c, "geometry_overrides": ov})
    coil_before = CB.coil_parameters(full, die=die, config=cfg, cad_overrides=c.get("cad_overrides") or {}, coil_overrides=c.get("coil_overrides") or {})
    if ov.get("coil_lead_total") is None:                      # the lead rule's result is frozen as a typed value (a later change of the rule cannot move it)
        ov["coil_lead_total"] = round(float(coil_before["coil_lead_total"]), 6)
        pinned["coil_lead_total"] = ov["coil_lead_total"]
    co = dict(c.get("coil_overrides") or {})
    for k in CB.CONFIG_COIL_KEYS:
        if co.get(k) is None:
            co[k] = round(float(coil_before[k]), 6)
            pinned["coil_overrides." + k] = co[k]
    if not pinned:
        return None, {}
    new = dict(c)
    new["geometry_overrides"] = ov
    new["coil_overrides"] = co
    if CAB.resolved_build_sig(d, new, die, cfg) != before:
        raise HTTPException(409, detail={"code": "pin_would_change_the_build",
                                         "message": "pinning the resolved values would change the built configuration; nothing was written"})
    return new, pinned


def _write_pin(die: str, cfg: str, new: dict) -> bytes:
    """Write the planned pin (caller holds the ordered lock and the bypass); returns the OLD bytes for a rollback."""
    p = F._cfg_file(die, cfg)
    old = p.read_bytes()
    F._save_yaml(p, new, history_note="pinned")
    return old


def _restore(die: str, cfg: str, old: bytes) -> None:
    import os
    p = F._cfg_file(die, cfg)
    tmp = p.with_suffix(".rollback")
    tmp.write_bytes(old)
    os.replace(tmp, p)


@router.put("/{die}/{cfg}")
def put_as_built(die: str, cfg: str, req: AsBuiltRequest, w: dict = Depends(F.require_catalog_write)):
    from motor_ai_sim import admin_audit as _AA
    by = _admin(w)
    reason = " ".join(str(req.reason or "").split())
    if not reason:
        raise HTTPException(422, detail="a reason is required")
    pinned: dict = {}
    try:
        with CAB.ordered_lock(), CAB.writes_allowed():          # the one bypass of the write guard: this route and its history row
            die, cfg = _RCA._existing(die, cfg)
            try:
                rec = None
                if req.as_built:
                    state = CAB.record(die, cfg)                # a damaged / lost store refuses here (503), BEFORE anything is written
                    if state is not None:
                        raise HTTPException(409, detail={"code": "already_as_built", "message": f"'{die}/{cfg}' is as built already"})
                    old = None
                    new = None
                    if req.pin:
                        new, pinned = _plan_pin(die, cfg)       # computed first: a refusal writes nothing
                        if new is not None:
                            old = _write_pin(die, cfg, new)
                    try:
                        rec = CAB.set_as_built(die, cfg, by=by, reason=reason)
                    except BaseException:
                        if old is not None:                     # the mark failed: the configuration goes back to the bytes it had
                            _restore(die, cfg, old)
                        raise
                else:
                    if not CAB.clear_as_built(die, cfg, by=by, reason=reason):
                        raise HTTPException(404, detail=f"'{die}/{cfg}' is not as built")
            except CAB.AsBuiltUnavailable as exc:
                raise _unavailable(exc)
    except CAB.ProtectionLockUnavailable as exc:
        raise HTTPException(503, detail={"code": "as_built_unavailable", "message": str(exc)})
    _AA.record(by, "config.as_built" if req.as_built else "config.as_built_clear", f"{die}/{cfg}",
               details={"reason": reason, **({"pinned": sorted(pinned)} if pinned else {})})
    log.warning("config_as_built: '%s/%s' %s by %s (%s)", die, cfg, "set" if req.as_built else "cleared", by, reason)
    return {"ok": True, "die": die, "config": cfg, "as_built": rec, **({"pinned": sorted(pinned)} if pinned else {})}


@router.post("/{die}/{cfg}/pin")
def pin_as_built(die: str, cfg: str, req: PinRequest, w: dict = Depends(F.require_catalog_write)):
    from motor_ai_sim import admin_audit as _AA
    by = _admin(w)
    reason = " ".join(str(req.reason or "").split())
    if not reason:
        raise HTTPException(422, detail="a reason is required")
    try:
        with CAB.ordered_lock(), CAB.writes_allowed():
            die, cfg = _RCA._existing(die, cfg)
            try:
                CAB.record(die, cfg)                                # a damaged / lost store refuses (503) before anything is planned
            except CAB.AsBuiltUnavailable as exc:
                raise _unavailable(exc)
            new, pinned = _plan_pin(die, cfg)
            if new is not None:
                _write_pin(die, cfg, new)
    except CAB.ProtectionLockUnavailable as exc:
        raise HTTPException(503, detail={"code": "as_built_unavailable", "message": str(exc)})
    _AA.record(by, "config.as_built_pin", f"{die}/{cfg}", details={"reason": reason, "keys": sorted(pinned)})
    return {"ok": True, "die": die, "config": cfg, "pinned": sorted(pinned)}
