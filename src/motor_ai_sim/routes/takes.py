"""``/api/take`` - take a catalogue motor, see who holds what, release it (owner 2026-11-30; the registry is ``motor_ai_sim.takes``).

A take records WHO holds the motor, since WHEN, for WHAT, and what the catalogue copy looked like at that moment; it then LOADS that motor into the
taker's own workspace (geometry, winding, materials, operating point - what the editor's load does, in one server call), so an ``activate`` without a
load cannot leave another machine live.  Nothing in the catalogue files changes.  The write guard that reads the registry is
``routes.family._take_guard`` (called by ``_require_die_write``)."""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel

from motor_ai_sim import auth as _auth
from motor_ai_sim import takes as _tk
from motor_ai_sim.routes import family as _fam

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["take"])


class TakeRequest(BaseModel):
    die: str
    config: str
    purpose: str = ""
    #: the session's name (informational: the ACCOUNT is what is checked)
    label: str = ""
    #: ``config`` = this configuration only; ``die`` = the whole die (a change of the sheet blocks every configuration of it)
    scope: str = "config"
    #: load the motor into the taker's workspace (default); False only records the take
    load: bool = True


class LimitRequest(BaseModel):
    account: str
    limit: Optional[int] = None


def _refuse(e: _tk.TakeError):
    return HTTPException(e.status, detail={"code": e.code, "message": str(e), **e.extra})


def _load_into_workspace(die: str, cfg: str, who: dict, authorization: Optional[str]) -> Dict[str, Any]:
    """What the editor's load does, in-process: geometry + winding in ONE change, every material, the operating point, then the family context."""
    from motor_ai_sim.routes import geometry as _geo
    from motor_ai_sim.routes import simulation as _sim
    from motor_ai_sim import api as _api
    p = _fam.payload(die, cfg, None, authorization)
    w = dict(p.get("winding") or {})
    six = int(w.get("phases") or 3) == 6
    sim = dict(p.get("sim") or {})
    wnd = {"connection": sim.get("connection") or w.get("connection"), "layers": w.get("layers"), "phases": 6 if six else 3}
    if six:
        wnd.update({"set1_paths": str(w.get("set1_paths") or ""), "set_neutrals": str(w.get("set_neutrals") or "isolated")})
    wnd = {k: v for k, v in wnd.items() if v is not None}
    _geo.load_machine(_geo.MachineLoadModel(geometry=dict(p["geometry"]), winding=wnd), None)
    for part, mat in (p.get("materials") or {}).items():
        if mat:
            _api.update_material(_api.MaterialAssignment(part=part, material=mat))
    sp = {"max_current": sim.get("current_a"), "rpm": sim.get("rpm"), "frequency": sim.get("frequency"), "phase_offset_deg": sim.get("gamma_deg"),
          "mode": sim.get("mode"), "connection": sim.get("connection"), "star_delta": sim.get("star_delta") or "star"}
    sp = {k: v for k, v in sp.items() if v is not None}
    d = sim.get("daxis_deg")
    sp["daxis_deg"] = d if isinstance(d, (int, float)) else ""
    _sim.update_sim_config(_sim.SimConfigPatch(**sp))
    _fam.activate(_fam.Activate(die=die, config=cfg, cancel_running=False), who)
    return _fam.live_target_problems(die, cfg)


@router.post("/take")
def take_motor(req: TakeRequest, authorization: str = Header(default=None), _w: dict = Depends(_fam.require_catalog_write)):
    die, cfg = _fam._check_name(req.die, "die"), _fam._check_name(req.config, "configuration")
    ident = _fam._who_ident(_w)
    if not ident:
        raise HTTPException(401, detail="Sign in required.")
    _fam._require_die_access(die, authorization, cfg)
    if not _fam._die_file(die).is_file() or not _fam._cfg_file(die, cfg).is_file():
        raise HTTPException(404, detail="No such motor: %s / %s." % (die, cfg))
    is_agent = _auth.solve_exempt_account(ident)
    fp = _fam.catalog_fingerprint(die, cfg, req.scope if req.scope in ("config", "die") else "config")
    try:
        t = _tk.create(die, cfg, req.scope, ident, req.label, req.purpose, fp, is_agent)
    except _tk.TakeError as e:
        raise _refuse(e)
    live = None
    if req.load:
        try:
            live = _load_into_workspace(die, cfg, _w, authorization)
            _tk.update(t["id"], loaded=True)
            t["loaded"] = True
        except Exception as exc:                       # noqa: BLE001 - a take whose motor did not load is not kept
            _tk.release(t["id"], ident, True, "load failed: %s" % (getattr(exc, "detail", None) or exc))
            raise
    return {"take": _tk.view(t), "fingerprint": fp, "live": live}


@router.get("/takes")
def list_takes(_w: dict = Depends(_fam.require_catalog_write)):
    """Every active take: who holds which motor, since when, for what.  Open to every signed-in account (a held motor must be explainable)."""
    return {"takes": [_tk.view(t) for t in _tk.active()]}


@router.get("/take/{take_id}")
def get_take(take_id: str, _w: dict = Depends(_fam.require_catalog_write)):
    t = next((x for x in _tk.active() if x.get("id") == take_id), None)
    if t is None:
        raise HTTPException(404, detail="No such active take.")
    drift = _fam.catalog_fingerprint(t["die"], t["config"], t.get("scope") or "config") != t.get("fingerprint")
    return {"take": _tk.view(t), "catalog_changed": drift}


@router.delete("/take/{take_id}")
def release_take(take_id: str, reason: str = "", _w: dict = Depends(_fam.require_catalog_write)):
    """The holder releases it (a discard: the catalogue is untouched), or an administrator does - audited either way."""
    try:
        t = _tk.release(take_id, _fam._who_ident(_w), bool(_w.get("is_admin")), reason)
    except _tk.TakeError as e:
        raise _refuse(e)
    return {"released": _tk.view({**t, "status": "released"})}


@router.put("/takes/limit")
def set_take_limit(req: LimitRequest, _a=Depends(_auth.require_admin)):
    """An administrator sets how many motors one account may hold at once (``limit`` null / 0 = back to the default: 1 for an agent account)."""
    who = str((_a or {}).get("email") or (_a or {}).get("uid") or "admin")
    return {"limits": _tk.set_limit(req.account.strip().lower(), req.limit, who)}
