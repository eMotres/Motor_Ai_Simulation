"""``/api/take`` - take a catalogue motor, see who holds what, release it (owner 2026-11-30; the registry is ``motor_ai_sim.takes``).

A take records WHO holds the motor, since WHEN, for WHAT, and what the catalogue copy looked like at that moment; it then LOADS that motor into the
taker's own workspace (geometry, winding, materials, operating point - what the editor's load does, in one server call), so an ``activate`` without a
load cannot leave another machine live.  Nothing in the catalogue files changes.  The write guard that reads the registry is
``routes.family._take_guard`` (called by ``_require_die_write``).

PARK and RESUME (owner 2026-12-25): between two commands of a session no account is occupied.  ``/take/{id}/park`` moves the take off its account - what the workspace
holds and the working copy does not (unsaved edits, operating point, mesh, cooling fields) goes into the take's record, the workspace is released - and
``/take/{id}/resume`` puts it back under the same id on whichever account of our own asks.  Report, approval and save work on a parked take as they are.

A motor is TAKEN by our own side only: administrators, engineers and agent accounts (owner 2026-12-24).  A take that exists works on for whoever holds it."""
from __future__ import annotations

import contextlib
import hashlib
import logging
import os
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel

from motor_ai_sim import auth as _auth
from motor_ai_sim import take_promote as _tp
from motor_ai_sim import takes as _tk
from motor_ai_sim import workspace as _ws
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
    #: load the motor into the taker's workspace (default).  False only records the take.  One behaviour for every account: see ``workspace_state``
    load: bool = True
    #: the caller's explicit answer to 409 ``unsaved_work``: replace the machine (and its unsaved edits) that is live in the workspace
    replace: bool = False
    #: the caller's explicit answer to 409 ``parked``: take the motor although a parked take holds unfinished work on it
    over_parked: bool = False


class ParkRequest(BaseModel):
    reason: str = ""


class ResumeRequest(BaseModel):
    #: the session's name; empty = the one the take already carries
    label: str = ""
    #: the caller's explicit answer to 409 ``unsaved_work``
    replace: bool = False
    #: the caller's explicit answer to 409 ``catalog_changed``: resume to READ the working copy and its results; the motor is not loaded and cannot be saved any more
    accept_changes: bool = False
    #: discard the last workspace overlay and load only the saved working copy
    drop_live: bool = False
    #: resume without loading a motor; the kept workspace record remains on the take
    load: bool = True


class SettingRequest(BaseModel):
    name: str
    value: Any = None


class LimitRequest(BaseModel):
    account: str
    limit: Optional[int] = None


def is_approver(ident: str) -> bool:
    """May this account approve design changes and set the take limits / switch?  The named list ``settings.approvers`` of the registry (today: the owner
    only); when it is not set, every administrator of the server (``auth``'s own definition)."""
    ident = (ident or "").strip().lower()
    names = _tk.setting("approvers", None)
    if isinstance(names, list) and names:
        return ident in [str(n).strip().lower() for n in names]
    return bool(ident) and (ident in _auth._ADMIN_EMAILS or ident == _auth.ADMIN_OWNER)


def require_approver(authorization: Optional[str] = Header(default=None)) -> dict:
    who = _fam._who_of_header(authorization)
    ident = _fam._who_ident(who) or _auth.caller_identity(authorization).get("id", "")
    if not who.get("is_admin") or not is_approver(ident):
        raise HTTPException(403, detail="Only an approver account sets take limits and switches.")
    return {"email": ident}


def _refuse(e: _tk.TakeError):
    return HTTPException(e.status, detail={"code": e.code, "message": str(e), **e.extra})


def _edited_keys(live_geo: Dict[str, Any], stored_geo: Dict[str, Any]) -> list:
    out = []
    for k, v in (live_geo or {}).items():
        sv = (stored_geo or {}).get(k)
        if v is None or sv is None:
            continue
        try:
            if abs(float(v) - float(sv)) > 1e-9 * max(1.0, abs(float(sv))):
                out.append(k)
        except (TypeError, ValueError):
            if v != sv:
                out.append(k)
    return sorted(out)


def workspace_state(die: str, cfg: str, authorization: Optional[str]) -> Dict[str, Any]:
    """What the taker's workspace holds, against the motor being taken: ``kind`` = ``empty`` | ``same`` | ``other``, and ``edited`` = the live geometry keys that
    differ from the CATALOGUE copy of the machine the workspace's context names (conservative: a derived key that differs counts as an edit)."""
    ctx = _fam._read_ctx() or {}
    cd, cc = str(ctx.get("die") or ""), str(ctx.get("config") or "")
    if not cd:
        return {"kind": "empty", "edited": []}
    kind = "same" if (cd, cc) == (die, cfg) else "other"
    try:
        stored = _fam.payload(cd, cc, None, authorization).get("geometry") or {}
        live = _fam._plain(_fam._live_cfg().get("geometry")) or {}
        edited = _edited_keys(live, stored)
    except Exception:                                           # noqa: BLE001 - cannot tell = say there is something to lose
        log.debug("take: workspace state unreadable", exc_info=True)
        edited = ["?"]
    stale = False
    if kind == "same" and ctx.get("design_sig"):
        try:                                                    # the motor was changed in the catalogue since this workspace loaded it
            stale = str(ctx["design_sig"]) != _fam.catalog_design_sig(die, cfg)
        except Exception:                                       # noqa: BLE001 - cannot tell = not stale (the old behaviour)
            stale = False
    return {"kind": kind, "edited": edited, "context": {"die": cd, "config": cc}, "stale": stale}


def _load_into_workspace(die: str, cfg: str, who: dict, authorization: Optional[str], live: Optional[dict] = None) -> Dict[str, Any]:
    """What the editor's load does, in-process: geometry + winding in ONE change, every material, the operating point, then the family context.
    ``live`` = what a parked take kept of its last workspace (``_live_record``): it is laid over the stored motor."""
    live = live or {}
    from motor_ai_sim.routes import geometry as _geo
    from motor_ai_sim.routes import simulation as _sim
    from motor_ai_sim import api as _api
    p = _fam.payload(die, cfg, None, authorization)
    sim = dict(p.get("sim") or {})
    wnd = {**_payload_winding(p), **(live.get("winding") or {})}
    # The context FIRST, as the editor's load does: the geometry lock check reads the ACTIVE die, so with another (locked) die still active the canonical
    # geometry of the taken motor was refused with 423 "geometry is locked" (first real take, 2026-11-30).  Once the taken motor is the active one, its own
    # canonical values pass every lock.
    _fam.activate(_fam.Activate(die=die, config=cfg, cancel_running=False), who)
    _geo.load_machine(_geo.MachineLoadModel(geometry={**p["geometry"], **(live.get("geometry") or {})}, winding=wnd), None)
    for part, mat in {**(p.get("materials") or {}), **(live.get("materials") or {})}.items():
        if mat:
            _api.update_material(_api.MaterialAssignment(part=part, material=mat))
    sp = {"max_current": sim.get("current_a"), "rpm": sim.get("rpm"), "frequency": sim.get("frequency"), "phase_offset_deg": sim.get("gamma_deg"),
          "mode": sim.get("mode"), "connection": sim.get("connection"), "star_delta": sim.get("star_delta") or "star"}
    sp = {k: v for k, v in sp.items() if v is not None}
    d = sim.get("daxis_deg")
    sp["daxis_deg"] = d if isinstance(d, (int, float)) else ""
    sp.update(live.get("simulation") or {})
    _sim.update_sim_config(_sim.SimConfigPatch(**sp))
    if live.get("mesh"):
        _api.update_mesh_config(_api.MeshConfigPatch(**live["mesh"]))
    return _fam.live_target_problems(die, cfg)


@router.post("/take")
def take_motor(req: TakeRequest, authorization: str = Header(default=None), _w: dict = Depends(_fam.require_catalog_write)):
    die, cfg = _fam._check_name(req.die, "die"), _fam._check_name(req.config, "configuration")
    ident = _fam._who_ident(_w)
    if not ident:
        raise HTTPException(401, detail="Sign in required.")
    if not _own_side(_w):                                  # asked before the motor: the answer is the same for every name
        raise HTTPException(403, detail={
            "code": "take_staff_only",
            "message": "Only MOTRES administrators, engineers and agent accounts take a catalogue motor. Your own changes need no take: they are saved as your copy."})
    try:
        _fam._require_die_access(die, authorization, cfg)
    except HTTPException as e:
        if e.status_code != 404:
            raise
        raise HTTPException(404, detail="No such motor: %s / %s." % (die, cfg))   # a hidden motor answers like a missing one (config-visibility sweep)
    if not _fam._die_file(die).is_file() or not _fam._cfg_file(die, cfg).is_file():
        raise HTTPException(404, detail="No such motor: %s / %s." % (die, cfg))
    scope = req.scope if req.scope in ("config", "die") else "config"
    _clean_owed(ident)
    fp = _fam.catalog_fingerprint(die, cfg, scope)
    # ONE behaviour for every account: the taken motor is loaded, EXCEPT that unsaved edits are never replaced silently.
    state = workspace_state(die, cfg, authorization) if req.load else {"kind": "skipped", "edited": []}
    if state["kind"] == "other" and state["edited"] and not req.replace:
        raise HTTPException(409, detail={
            "code": "unsaved_work", "context": state.get("context"), "edited": state["edited"][:20],
            "message": "This workspace holds unsaved work on %s / %s. Save or discard it first, or send replace: true to load the taken motor over it."
                       % (state["context"]["die"], state["context"]["config"])})
    # The workspace holds THIS motor, but an OLDER version of it than the catalogue's (the die or the configuration was changed since it was loaded): what differs from the
    # catalogue is not the taker's edits.  replace: true reloads the catalogue's motor; without it the answer says so instead of keeping the old values as "edits".
    stale = bool(state.get("stale")) and bool(state["edited"])
    if stale and not req.replace:
        raise HTTPException(409, detail={
            "code": "workspace_older_than_catalogue", "context": state.get("context"), "edited": state["edited"][:20],
            "message": "This workspace holds an OLDER version of %s / %s than the catalogue (the motor was changed after it was loaded here): the differing keys are "
                       "not your edits. Send replace: true to reload the motor from the catalogue (anything you changed here is lost)." % (die, cfg)})
    try:
        t = _tk.create(die, cfg, scope, ident, req.label or os.environ.get("MOTRES_TAKE_LABEL", ""), req.purpose, fp, over_parked=req.over_parked)
    except _tk.TakeError as e:
        raise _refuse(e)
    from motor_ai_sim import duty_results as _dr
    seeded = _dr.seed_take_ledger(t)                       # the holder's working copy of the stored results (his layer; everybody else keeps reading the catalogue)
    # ... and of the die files: an admin's saves would otherwise land in the shared die, an agent account's in a workspace copy the take never sees
    files = _tk.seed_yaml_layer(t) if ((_w.get("is_admin") and _w.get("user")) or _auth.solve_exempt_account(ident)) else 0
    live = None
    kept = req.load and state["kind"] == "same" and bool(state["edited"]) and not stale
    if req.load and not kept:
        rtok = _tk.set_request_take_id(t["id"])            # the load works INSIDE the take: what it writes (the die sync of the loaded geometry) lands in the layer
        try:
            live = _load_into_workspace(die, cfg, {**_w, "take_id": t["id"]}, authorization)
            _tk.update(t["id"], loaded=True, live_behind=None)
            t["loaded"] = True
        except Exception as exc:                       # noqa: BLE001 - a take whose motor did not load is not kept
            _tk.release(t["id"], ident, True, "load failed: %s" % (getattr(exc, "detail", None) or exc))
            _tk.discard_layer(t["id"])
            raise
        finally:
            _tk.reset_request_take_id(rtok)
    elif kept:
        # the workspace already holds THIS motor with edits: it stays as it is, and the edited keys are the starting working copy
        _tk.update(t["id"], loaded=True, working_keys=state["edited"])
        t["loaded"] = True
    return {"take": _tk.view(t), "fingerprint": fp, "live": live, "kept_workspace": kept, "edited": state["edited"], "layer": {"configurations_copied": seeded, "files_copied": files}}


# ── parking ──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

@contextlib.contextmanager
def _as_account(account: str):
    """Work in ``account``'s workspace and as that account: an administrator parks somebody else's take, a resume parks the take of a blocked account."""
    from motor_ai_sim import users as _users
    role = "admin" if account in _auth._ADMIN_EMAILS else str((_users.get_user(account) or {}).get("role") or "")
    who = {"id": account, "is_admin": role == "admin", "role": role, **({"solve_exempt": True} if _users.is_agent(account) else {})}
    with _ws.use_workspace(_ws.workspace_for_identity(account)), _ws.use_caller(who):
        yield


@contextlib.contextmanager
def _in_take(take_id: str):
    tok = _tk.set_request_take_id(take_id)
    try:
        yield
    finally:
        _tk.reset_request_take_id(tok)


def _loaded_here(t: dict) -> Optional[tuple]:
    """``(die, config)`` loaded in this workspace when the take covers it, or None.  A whole-motor take may have any configuration of its die loaded."""
    ctx = _fam._read_ctx() or {}
    cd, cc = str(ctx.get("die") or ""), str(ctx.get("config") or "")
    return (cd, cc) if cd and _tk.covers(t, cd, cc) else None


def _sheet_snapshot(path) -> Optional[tuple]:
    """Capture effective values only for the loaded configuration affected by this save."""
    t = _tk.take_of_request()
    if not t or path.parent.name != t["die"]:
        return None
    if str(getattr(_ws.workspace(), "email", "") or "").lower() != str(t["holder"]).lower():
        return None
    here = _loaded_here(t)
    if here is None or here[0] != path.parent.name or (path.name != "die.yaml" and path.stem != here[1]):
        return None
    die, cfg = here
    live = _fam._live_cfg()
    w = _known(live.get("winding"), ("connection", "layers", "phases", "set1_paths", "set_neutrals"))
    actual = {"geometry": _fam._plain(live.get("geometry")) or {},
              "materials": _fam._plain(live.get("materials")) or {}, "winding": w}
    p = _fam.payload(die, cfg, None, None)
    return t["id"], {"die": die, "config": cfg}, actual, _effective_sheet(p)


def _effective_sheet(p: dict) -> dict:
    return {"geometry": p.get("geometry") or {}, "materials": p.get("materials") or {}, "winding": _payload_winding(p)}


def _payload_winding(p: dict) -> dict:
    w = p.get("winding") or {}
    sim = p.get("sim") or {}
    six = int(w.get("phases") or 3) == 6
    winding = {"connection": sim.get("connection") or w.get("connection"), "layers": w.get("layers"), "phases": 6 if six else 3}
    if six:
        winding.update({"set1_paths": str(w.get("set1_paths") or ""), "set_neutrals": str(w.get("set_neutrals") or "isolated")})
    return {k: v for k, v in winding.items() if v is not None}


def _sheet_saved(snapshot: tuple) -> None:
    take_id, context, actual, before = snapshot
    after = _effective_sheet(_fam.payload(context["die"], context["config"], None, None))
    _tk.merge_live_behind(take_id, context, before, after, actual)


def _live_changed() -> None:
    """Best-effort invalidation after a persisted live edit."""
    try:
        account = _tk.current_account()
        # Snapshot marks before reading the live config so a concurrent sheet
        # save cannot have its newer mark erased by this older observation.
        if not account:
            return
        candidates = [row for row in (_tk.read().get("active") or [])
                      if str(row.get("holder") or "").lower() == account and
                      row.get("live_behind")]
        if not candidates:
            return
        ws_email = str(getattr(_ws.workspace(), "email", "") or "").strip().lower()
        if ws_email != account:
            return
        ctx = _fam._read_ctx() or {}
        context = {"die": str(ctx.get("die") or ""), "config": str(ctx.get("config") or "")}
        if not context["die"] or not context["config"]:
            return
        observed = {row.get("id"): {s: dict((row.get("live_behind") or {}).get(s) or {})
                                    for s in ("geometry", "materials", "winding")}
                    for row in candidates
                    if (row.get("live_behind") or {}).get("context") == context and
                    _tk.covers(row, context["die"], context["config"])}
        if not observed:
            return
        live = _fam._live_cfg()
        actual = {
            "geometry": _fam._plain(live.get("geometry")) or {},
            "materials": _fam._plain(live.get("materials")) or {},
            "winding": _known(live.get("winding"), ("connection", "layers", "phases", "set1_paths", "set_neutrals")),
        }
        _tk.prune_live_behind(account, context, actual, observed)
    except Exception:
        log.warning("take: live-behind mark pruning failed", exc_info=True)


def _known(block: Any, fields) -> dict:
    return {k: v for k, v in (_fam._plain(block) or {}).items() if k in fields and v is not None}


def _live_record(t: dict, authorization: Optional[str]) -> Optional[dict]:
    """What this workspace holds of the taken motor and the working copy does not: edited keys that are not saved, the operating point, the mesh settings, the
    account's cooling fields for the motor.  None = the workspace holds another machine or none."""
    from motor_ai_sim import api as _api
    from motor_ai_sim import thermal_settings as _ths
    from motor_ai_sim.geometry.motor_geometry import ALL_DERIVED_GEOMETRY_NAMES
    from motor_ai_sim.routes import geometry as _geo
    from motor_ai_sim.routes import simulation as _sim
    here = _loaded_here(t)
    if here is None:
        return None
    die, cfg = here
    live = _fam._live_cfg()
    geo = {k: v for k, v in (_fam._plain(live.get("geometry")) or {}).items() if v is not None and k not in ALL_DERIVED_GEOMETRY_NAMES}      # the load computes those
    geo = {k: v for k, v in geo.items() if not _geo.check_unknown_geometry_keys({k: v})}
    try:
        p = _fam.payload(die, cfg, None, authorization)
    except Exception:                                           # noqa: BLE001 - cannot compare = keep the whole machine
        log.warning("take %s: the working copy of %s / %s is unreadable at the park", t.get("id"), die, cfg, exc_info=True)
        p = {}
    stored, mats = p.get("geometry") or {}, p.get("materials") or {}
    edited = set(_edited_keys(geo, stored))
    marks = t.get("live_behind") or {}
    if marks.get("context") != {"die": die, "config": cfg}:
        marks = {}
    behind = []
    def kept(section, values):
        old = marks.get(section) or {}
        out = {}
        for key, value in values.items():
            if key in old and value == old[key]:
                behind.append(f"{section}.{key}")
            else:
                out[key] = value
        return out
    # A stale winding connection is mirrored in the simulation panel; exclude
    # that mirror only when it still equals the marked value.
    sim = {"daxis_deg": "", **_known(live.get("simulation"), _sim.SimConfigPatch.model_fields)}
    old_connection = (marks.get("winding") or {}).get("connection")
    if old_connection is not None and sim.get("connection") == old_connection:
        sim.pop("connection", None)
        behind.append("simulation.connection")
    entry = _ths._entry_of(t["holder"])
    motor = _ths._motor_key(die, cfg)
    return {"context": {"die": die, "config": cfg},
            "geometry": kept("geometry", {k: v for k, v in geo.items() if k in edited or stored.get(k) is None}),
            "materials": kept("materials", {k: v for k, v in (_fam._plain(live.get("materials")) or {}).items() if isinstance(v, str) and v and v != mats.get(k) and k in _api._ASSIGNABLE_PARTS}),
            "winding": kept("winding", _known(live.get("winding"), ("connection", "layers", "phases", "set1_paths", "set_neutrals"))),
            "simulation": sim,      # no angle set = the automatic one
            "mesh": _known(live.get("mesh"), _api.MeshConfigPatch.model_fields),
            "thermal": {"motor": motor, "record": (entry.get("by_motor") or {}).get(motor),
                        **({"settings": entry.get("settings"), "source": entry.get("source")} if (entry.get("motor") or motor) == motor else {})},
            "problems": _fam.live_target_problems(die, cfg)["diffs"],
            **({"behind": sorted(behind)} if behind else {})}


def _restore_thermal(account: str, rec: Optional[dict]) -> None:
    """The cooling fields of a resumed take, into the panel memory of the account that resumes it."""
    from motor_ai_sim.routes import panel_settings as _ps
    if not rec or not (rec.get("record") or rec.get("settings")):
        return
    with _ps._LOCK:
        d = _ps._load()
        e = d.setdefault("thermal", {}).setdefault(account, {})
        if rec.get("record"):
            e.setdefault("by_motor", {})[rec["motor"]] = rec["record"]
        if rec.get("settings"):
            e.update(settings=rec["settings"], motor=rec["motor"], source=rec.get("source"))
        e["rev"] = int(e.get("rev") or 0) + 1
        _ps._save(d)


def _clean_owed(account: str) -> None:
    """Take the motor of a parked take out of the account's workspace.  The registry owes it since the write that parked the take, so whatever happened in between
    the next take / resume / park of this account does it.  A workspace that holds another machine by now is left alone."""
    from motor_ai_sim.file_lock import store_lock
    if not _tk.owed_cleanup(account):
        return
    with store_lock(_tk.path().with_name("takes_cleanup.json")):
        owed = _tk.owed_cleanup(account)
        if not owed:
            return
        t = _tk.find(owed["take"])
        if t is None or t.get("status") == "parked" or t.get("holder") != account:   # resumed here in the meantime: the load is wanted
            with _as_account(account):
                ctx = _fam._read_ctx() or {}
                if ctx.get("die") == owed["die"] and ((t or {}).get("scope") == "die" or ctx.get("config") == owed["config"]):
                    _fam.release_context("take parked", account)
        _tk.cleanup_done(account, owed["take"])


def _park(t: dict, by: str, is_admin: bool, reason: str, authorization: Optional[str] = None, force: bool = False) -> dict:
    """Park ``t`` (see the module text).  A job of the taken motor that still runs in the workspace belongs to the take: 409 ``job_running`` unless ``force``."""
    if t.get("holder") != by and not is_admin:
        raise _tk.TakeError("not_holder", "Only the holder or an administrator parks a take.", status=403)
    _clean_owed(t["holder"])
    if t.get("status") != "parked":
        with _as_account(t["holder"]), _in_take(t["id"]):
            here = _loaded_here(t)
            jobs = _fam._jobs_running_here() if here else []
            if jobs and not force:
                raise _tk.TakeError("job_running", "%d job(s) of this motor still run in the workspace: park the take when they are done, or cancel them." % len(jobs),
                                    extra={"jobs": jobs})
            live = _live_record(t, authorization)
        # A take resumed without loading keeps the record from its last workspace.
        keep = {} if live is None and t.get("live") else {"live": live}
        if live is not None and (live.get("behind") or t.get("behind")):
            keep["behind"] = live.get("behind") or []
        t = _tk.park(t["id"], by, is_admin, reason, loaded=False, **keep)
        _clean_owed(t["holder"])
    return t


def _changes_since(t: dict) -> dict:
    """What changed in the catalogue motor since the take, ``{"files": [...], "results": [...]}``; empty = nothing."""
    out: dict = {}
    if _fam.catalog_fingerprint(t["die"], t["config"], t.get("scope") or "config") != t.get("fingerprint"):
        base, sd = (_tk.layer_manifest(t["id"]).get("baseline")) or {}, _tp._shared_die(str(t["die"]))
        mine = sorted({*base, *(p.name for p in sd.glob("*.yaml"))}) if t.get("scope") == "die" else ["die.yaml", "%s.yaml" % t["config"]]
        out["files"] = [n for n in mine if (hashlib.sha256((sd / n).read_bytes()).hexdigest() if (sd / n).is_file() else None) != base.get(n)]
    results = sorted({c for code, _m, extra in _tp.plan(t)["problems"] if code == "catalog_changed" for c in extra.get("configs") or []})
    if results:
        out["results"] = results
    return out


@contextlib.contextmanager
def _layer_files_kept(t: dict):
    """The YAML documents of the working copy are byte for byte the same after the block: loading a motor writes its die back (the sheet sync), and a
    resume changes nothing in the take."""
    d = _tk.dies_layer_dir(t["id"])                                 # with the history copies such a write leaves
    was = {p.relative_to(d): p.read_bytes() for p in d.rglob("*.yaml")}
    try:
        yield
    finally:
        for p in list(d.rglob("*.yaml")):
            if p.relative_to(d) not in was:
                p.unlink()
        for name, data in was.items():
            if not (d / name).is_file() or (d / name).read_bytes() != data:
                (d / name).parent.mkdir(parents=True, exist_ok=True)
                tmp = (d / name).with_suffix(".tmp")
                tmp.write_bytes(data)
                os.replace(tmp, d / name)


@router.post("/take/{take_id}/park")
def park_take(take_id: str, req: ParkRequest, authorization: str = Header(default=None), _w: dict = Depends(_fam.require_catalog_write)):
    """Take the motor off the account and keep the work (the holder, or an administrator)."""
    t = _tk.find(take_id)
    if t is None:
        raise HTTPException(404, detail={"code": "not_found", "message": "No such active take."})
    try:
        t = _park(t, _fam._who_ident(_w), bool(_w.get("is_admin")), req.reason, authorization)
    except _tk.TakeError as e:
        raise _refuse(e)
    return {"parked": _tk.view(t), "behind": t.get("behind") or []}


@router.post("/take/{take_id}/resume")
def resume_take(take_id: str, req: ResumeRequest, authorization: str = Header(default=None), _w: dict = Depends(_fam.require_catalog_write)):
    """Go on with a parked take, on any account of our own: the caller becomes its holder, the id stays, the motor is loaded from the working copy with what the last
    workspace held of it.  Refusals: ``held_by`` (resumed already, or the motor is taken), ``take_limit``, ``unsaved_work`` (this workspace), ``catalog_changed``."""
    ident = _fam._who_ident(_w)
    if not _own_side(_w):
        raise HTTPException(403, detail={"code": "take_staff_only", "message": "Only MOTRES administrators, engineers and agent accounts resume a take."})
    t = _tk.find(take_id)
    if t is None:
        raise HTTPException(404, detail={"code": "not_found", "message": "No such parked take."})
    _fam._require_die_access(t["die"], authorization, t["config"])
    from motor_ai_sim import users as _users
    try:
        if t.get("status") != "parked" and (_users.get_user(t["holder"]) or {}).get("disabled"):
            t = _park(t, ident, True, "the account of its holder is blocked", authorization, force=True)
        _clean_owed(ident)
        changed = _changes_since(t) if t.get("status") == "parked" else {}
        if changed and not req.accept_changes:
            raise _tk.TakeError("catalog_changed", "The catalogue copy of %s / %s changed since it was taken (%s): this take cannot be saved any more. Read its report, then discard it and "
                                "take the motor again; accept_changes: true resumes it for reading, without loading the motor."
                                % (t["die"], t["config"], "; ".join("%s: %s" % (k, ", ".join(v) or "?") for k, v in changed.items())), extra={"changed": changed, "take": _tk.view(t)})
        load = req.load and t.get("status") == "parked" and not changed
        state = workspace_state(t["die"], t["config"], authorization) if load else {"edited": []}
        if state["edited"] and not req.replace:
            raise _tk.TakeError("unsaved_work", "This workspace holds unsaved work on %s / %s. Save or discard it first, or send replace: true to load the resumed motor over it."
                                % (state["context"]["die"], state["context"]["config"]), extra={"context": state["context"], "edited": state["edited"][:20]})
        t = _tk.resume(take_id, ident, req.label)
    except _tk.TakeError as e:
        raise _refuse(e)
    live = None
    if load:
        original = {k: t.get(k) for k in ("live", "behind", "live_behind")}
        kept = {} if req.drop_live else (original["live"] or {})
        at = ((original["live"] or {}).get("context") or {"die": t["die"], "config": t["config"]})
        try:
            with _in_take(take_id), _layer_files_kept(t):
                live = _load_into_workspace(at["die"], at["config"], {**_w, "take_id": take_id}, authorization, live=kept)
            _restore_thermal(ident, kept.get("thermal"))
            _tk.update(take_id, loaded=True, live=None, live_behind=None)
            t["loaded"] = True
        except Exception as exc:                                # noqa: BLE001 - a take whose motor did not load goes back as it was, with what it kept
            _tk.park(take_id, ident, True, "resume failed: %s" % (getattr(exc, "detail", None) or exc), **original)
            _clean_owed(ident)
            if isinstance(exc, HTTPException) and 400 <= exc.status_code < 500 and original["live"]:
                raise HTTPException(exc.status_code, detail={"code": "live_not_loadable",
                    "message": "The kept live values cannot be loaded with this working copy. Resume with drop_live: true or load: false.",
                    "reason": exc.detail}) from exc
            raise
    return {"take": _tk.view(t), "fingerprint": t.get("fingerprint"), "live": live, "catalog_changed": changed or None,
            "behind": t.get("behind") or []}


def _own_side(who: dict) -> bool:
    """Our own side: administrators, engineers and agent accounts."""
    from motor_ai_sim import users as _users
    rank = _auth._ROLE_RANK.get(str((who.get("user") or {}).get("role") or ""), -1)
    return bool(who.get("is_admin") or rank >= _auth._ROLE_RANK["engineer"] or _users.is_agent(_fam._who_ident(who)))


def _shown(takes: list, who: dict) -> list:
    """The takes this account is told of: our own side all of them, anybody else those of the motors he may see - the take of a hidden motor is not
    there for him, like the motor itself."""
    from motor_ai_sim import motor_access as _ma
    if _own_side(who):
        return takes
    acc = _ma.catalog_access(who.get("authorization"))
    return [t for t in takes if _ma.may_see_config(acc, str(t.get("die")), str(t.get("config") or ""))]


@router.get("/takes")
def list_takes(_w: dict = Depends(_fam.require_catalog_write)):
    """Every active take of a motor the caller may see: who holds it, since when, for what (a held motor must be explainable)."""
    doc = _tk.read()
    ident = _fam._who_ident(_w)
    can = bool(_w.get("is_admin")) and is_approver(ident)
    req = _tk.take_of_request()
    # ``account`` / ``request_take``: what the server sees for THIS request - the account behind the credential and the take the X-Take-Id selects (null without the
    # header): the one place a session can check that its header is read the way it expects
    out = {"takes": [_tk.view(t) for t in _shown(_tk.active(), _w)], "can_manage": can, "me": ident, "account": _tk.current_account(), "request_take": req["id"] if req else None,
           "parked": [_tk.view(t) for t in _shown(_tk.parked(), _w)]}      # held by no account: they wait to be resumed
    if can:                                                    # what the admin page edits: the switch, the approver list, the per-account limits
        out.update({"settings": {"enforce": _tk.setting("enforce", "agents"), "approvers": _tk.setting("approvers", None)},
                    "limits": doc.get("limits") or {}, "default_limit": _tk.DEFAULT_TAKE_LIMIT})
    return out


@router.get("/takes/workspace")
def my_workspace(authorization: Optional[str] = Header(default=None), _w: dict = Depends(_fam.require_catalog_write)):
    """What THIS account's workspace holds that a take would refuse to replace (409 ``unsaved_work``): the machine in the workspace and its edited keys.
    Read-only; ``unsaved`` is False for an empty workspace or one without edits.  Lets a launcher choose a clean account before a session takes a motor."""
    _clean_owed(_fam._who_ident(_w))
    st = workspace_state("", "", authorization)
    ctx = st.get("context") or {}
    return {"unsaved": bool(st["edited"]), "context": {"die": ctx.get("die"), "config": ctx.get("config")} if ctx else None, "edited": st["edited"][:20]}


@router.get("/take/{take_id}")
def get_take(take_id: str, _w: dict = Depends(_fam.require_catalog_write)):
    t = next((x for x in _shown(_tk.active() + _tk.parked(), _w) if x.get("id") == take_id), None)
    if t is None:
        raise HTTPException(404, detail="No such active take.")
    drift = _fam.catalog_fingerprint(t["die"], t["config"], t.get("scope") or "config") != t.get("fingerprint")
    return {"take": _tk.view(t), "catalog_changed": drift}


@router.get("/take/{take_id}/check")
def check_take(take_id: str, _w: dict = Depends(_fam.require_catalog_write)):
    """Is this take ready for work?  ``ready`` = the catalogue copy is unchanged since the take AND the machine loaded in this workspace is the taken motor
    (``live.ok``; the same test the write guard and #974 use), so a session does not write its own guards.  The holder (or an administrator) asks; the live
    machine is the CALLER's workspace, so ask from the account that holds the take."""
    t = _open_take(take_id)
    if t.get("status") == "parked" and _acts_for(t, _w):
        return {"take": _tk.view(t), "catalog_changed": bool(_changes_since(t)), "live": None, "ready": False, "parked": True, "mine": False, "layer_changes": _tk.layer_changes(t["id"])}
    ident = _fam._who_ident(_w)
    if t.get("holder") != ident and not _w.get("is_admin"):
        raise HTTPException(403, detail={"code": "not_holder", "message": "Only the holder or an administrator checks a take."})
    changed = _fam.catalog_fingerprint(t["die"], t["config"], t.get("scope") or "config") != t.get("fingerprint")
    live = _fam.live_target_problems(t["die"], t["config"])
    return {"take": _tk.view(t), "catalog_changed": changed, "live": live, "ready": bool(live["ok"]) and not changed,
            "mine": t.get("holder") == ident, "layer_changes": _tk.layer_changes(t["id"])}


@router.delete("/take/{take_id}")
def release_take(take_id: str, reason: str = "", _w: dict = Depends(_fam.require_catalog_write)):
    """The holder releases it (a discard: the catalogue is untouched), or an administrator does - audited either way.  A parked take is resumed first."""
    _hidden_parked(_tk.find(take_id), _w)
    try:
        t = _tk.release(take_id, _fam._who_ident(_w), bool(_w.get("is_admin")), reason)
    except _tk.TakeError as e:
        raise _refuse(e)
    _tk.discard_layer(take_id)                                # a discard / an administrator's release: the holder's layer goes, the catalogue was never touched
    return {"released": _tk.view({**t, "status": "released"})}


@router.put("/takes/settings")
def set_take_setting(req: SettingRequest, _a=Depends(require_approver)):
    """An approver sets ``enforce`` (``agents`` | ``all``: whose writes into an existing catalogue motor need a take) or ``approvers`` (the list of
    approver accounts)."""
    ok = (req.name == "enforce" and req.value in ("agents", "all")) or (
        req.name == "approvers" and isinstance(req.value, list) and req.value and all(isinstance(v, str) and "@" in v for v in req.value))
    if not ok:
        raise HTTPException(422, detail="settings: 'enforce' = 'agents' | 'all'; 'approvers' = a non-empty list of account e-mails.")
    return {"settings": _tk.set_setting(req.name, req.value, _a["email"])}


@router.put("/takes/limit")
def set_take_limit(req: LimitRequest, _a=Depends(require_approver)):
    """An administrator sets how many motors one account may hold at once (``limit`` null / 0 = back to the default, 1)."""
    return {"limits": _tk.set_limit(req.account.strip().lower(), req.limit, _a["email"])}


def _plan_view(plan: dict, who: dict) -> dict:
    """The plan of an asked rename for this caller.  A row names an account, a project or a production that follows the new name: our own side reads
    the rows, any other holder which stores follow."""
    if _own_side(who):
        return {"changes": plan.get("changes"), "manual": plan.get("manual")}
    return {part: [{"store": name} for name in dict.fromkeys(str(row.get("store") or "") for row in plan.get(part) or [])] for part in ("changes", "manual")}


def _open_take(take_id: str) -> dict:
    """An active or a parked take: its report, approval, rename and save need no account that holds it; its discard does (or an administrator)."""
    t = _tk.find(take_id)
    if t is None:
        raise HTTPException(404, detail={"code": "not_found", "message": "No such active take."})
    return t


def _acts_for(t: dict, _w: dict) -> bool:
    """Whether the caller may act on the take: its holder; a parked one has none, so any account of our own - the same that may resume it."""
    return _own_side(_w) if t.get("status") == "parked" else t.get("holder") == _fam._who_ident(_w)


def _hidden_parked(t: Optional[dict], _w: dict) -> None:
    """403 for an account that may not resume a parked take: "resume it first" is said to our own side only."""
    if t is not None and t.get("status") == "parked" and not _acts_for(t, _w):
        raise HTTPException(403, detail={"code": "not_holder", "message": "Only the holder or an administrator releases a take."})


def _holder_or_approver(t: dict, _w: dict) -> str:
    ident = _fam._who_ident(_w)
    if not _acts_for(t, _w) and not (_w.get("is_admin") and is_approver(ident)):
        raise HTTPException(403, detail={"code": "not_holder", "message": "Only the holder (or an approver) reads the report of a take."})
    return ident


class PromoteRequest(BaseModel):
    dry_run: bool = False


class ApproveRequest(BaseModel):
    hash: str


@router.get("/take/{take_id}/report")
def take_report(take_id: str, _w: dict = Depends(_fam.require_catalog_write)):
    """What this take changed, in a form the owner reads in the app: changed keys (die / configuration / materials), before / after of every stored result that changed,
    what a save would write and why it would be refused.  ``hash`` is what an approver approves."""
    t = _open_take(take_id)
    _holder_or_approver(t, _w)
    return _tp.report(t)


@router.post("/take/{take_id}/approve")
def approve_take(take_id: str, req: ApproveRequest, _a=Depends(require_approver)):
    """An approver's yes for the change list with this hash (owner only today: ``settings.approvers``)."""
    t = _open_take(take_id)
    try:
        return {"approval": _tp.approve(t, _a["email"], req.hash)}
    except _tk.TakeError as e:
        raise _refuse(e)


@router.post("/take/{take_id}/promote")
def promote_take(take_id: str, req: PromoteRequest, dry_run: Optional[str] = None, _w: dict = Depends(_fam.require_catalog_write)):
    """Save the take into the catalogue: its holder only (a parked take: any account of our own, without resuming it).  Writes only what the take covers and only the files
    that differ from the seed, after a history backup, atomically with a post-check; ``dry_run`` answers what it would do and what refuses it.  Refusals: ``not_holder``, ``needs_whole_motor_take`` / ``not_covered``, ``catalog_changed``,
    ``target_not_live``, ``approval_required``, ``post_check_failed`` (everything rolled back).  ``dry_run`` is read from the JSON body AND from the query (``?dry_run=1``, like the die rename route): either one asks
    for a dry run, so a dry run asked in the query can never save for real; a query value that is not a yes/no word is a 400."""
    t = _open_take(take_id)
    ident = _fam._who_ident(_w)
    if not _acts_for(t, _w):
        raise HTTPException(403, detail={"code": "not_holder", "message": "Only the holder saves a take into the catalogue."})
    parked = t.get("status") == "parked"
    other = _tk._clash(_tk.active(), t["die"], t["config"], t.get("scope") or "config") if parked else None
    if other is not None:
        raise HTTPException(409, detail={"code": "held_by", "take": _tk.view(other), "message": "%s / %s is held by %s now: a parked take is not saved under the work of another session."
                                                                                                % (t["die"], t["config"], other.get("label") or other.get("holder"))})
    dry = bool(req.dry_run)
    if dry_run is not None:
        word = dry_run.strip().lower()
        if word in ("1", "true", "yes", "on"):
            dry = True
        elif word not in ("0", "false", "no", "off", ""):
            raise HTTPException(400, detail={"code": "bad_dry_run", "message": "dry_run in the query must be 1/true or 0/false."})
    # nothing is loaded for a parked take: what counts is whether the workspace held the taken motor when it was parked
    live_ok = not (t.get("live") or {}).get("problems") if parked else bool(_fam.live_target_problems(t["die"], t["config"])["ok"])
    try:
        out = _tp.promote(t, ident, live_ok=live_ok, dry_run=dry)
    except _tk.TakeError as e:
        if parked and e.code == "target_not_live":
            e = _tk.TakeError(e.code, "The machine in the workspace was not the taken motor when this take was parked (%s): resume it and check it before the save."
                              % ", ".join(str(x) for x in t["live"]["problems"][:5]), extra=e.extra)
        raise _refuse(e)
    if out.get("rename_plan"):
        out["rename_plan"] = _plan_view(out["rename_plan"], _w)
    return out


class RenameRequest(BaseModel):
    name: str
    #: the configuration to rename; absent = the configuration of a configuration take
    config: Optional[str] = None


@router.post("/take/{take_id}/rename")
def take_rename(take_id: str, req: RenameRequest, _w: dict = Depends(_fam.require_catalog_write)):
    """Ask for a new NAME of a configuration as part of this take (owner 2026-11-30: «все должно быть записано по правилам»).  Nothing is renamed now: the name joins the
    change list and the hash an approver approves, and the rename is executed by the save of the take (``/promote``), after the files and results, by the one executor
    of a configuration rename (``config_move``: every store keyed by the pair follows, saved optimisation runs, production, CAD, projects, results, with a backup and
    a rollback).  The holder only; a configuration take renames its own configuration, a whole-motor take any configuration of the die.  Answers the plan (dry run)."""
    t = _open_take(take_id)
    ident = _fam._who_ident(_w)
    if not _acts_for(t, _w):
        raise HTTPException(403, detail={"code": "not_holder", "message": "Only the holder renames a configuration inside a take."})
    cfg = _fam._check_name(req.config, "configuration") if req.config else str(t.get("config") or "")
    if t.get("scope") != "die" and cfg != str(t.get("config")):
        raise HTTPException(409, detail={"code": "not_covered", "message": "This take covers configuration '%s' only; take the whole motor to rename '%s'." % (t.get("config"), cfg)})
    if not (_tk.dies_layer_dir(take_id) / str(t["die"]) / ("%s.yaml" % cfg)).is_file() and not (_tp._shared_die(str(t["die"])) / ("%s.yaml" % cfg)).is_file():
        raise HTTPException(404, detail={"code": "not_found", "message": "No configuration '%s' in %s." % (cfg, t["die"])})
    if not (_tp._shared_die(str(t["die"])) / ("%s.yaml" % cfg)).is_file():
        # a configuration that exists only in this take's layer is not in the catalogue yet: the rename executor works on catalogue configurations
        raise HTTPException(409, detail={"code": "new_in_this_take", "message": "'%s' is new in this take (not in the catalogue yet): create it under its final name - inside a take the name is kept as asked - or rename it after the save." % cfg})
    new = _fam.take_config_rename_check(str(t["die"]), cfg, req.name)
    from motor_ai_sim import config_move as _cm
    try:
        plan = _fam.take_config_rename(str(t["die"]), cfg, new, ident, dry=True)
    except _cm.MoveBlocked as exc:
        raise HTTPException(409, detail={"code": "rename_refused", "message": str(exc)})
    _tk.update(take_id, rename={"config": cfg, "to": new, "at": _tk._now(), "by": ident}, approval=None)
    _tk.audit("rename_asked", ident, take=take_id, die=t["die"], config=cfg, to=new)
    return {"rename": {"from": cfg, "to": new}, "plan": _plan_view(plan, _w), "needs_approval": True}


@router.delete("/take/{take_id}/rename")
def take_rename_clear(take_id: str, _w: dict = Depends(_fam.require_catalog_write)):
    """Withdraw the asked rename (the approval of the old change list falls with it)."""
    t = _open_take(take_id)
    if not _acts_for(t, _w):
        raise HTTPException(403, detail={"code": "not_holder", "message": "Only the holder withdraws a rename."})
    _tk.update(take_id, rename=None, approval=None)
    return {"rename": None}


@router.post("/take/{take_id}/discard")
def discard_take(take_id: str, _w: dict = Depends(_fam.require_catalog_write)):
    """Throw the working copy away (the holder, or an administrator): removes ``takes/<id>/`` only - the catalogue was never touched.  A parked take is resumed first."""
    t = _open_take(take_id)
    _hidden_parked(t, _w)
    ch = len(_tk.layer_changes(take_id))
    try:
        _tk.release(take_id, _fam._who_ident(_w), bool(_w.get("is_admin")), "discard")
    except _tk.TakeError as e:
        raise _refuse(e)
    _tk.discard_layer(take_id)
    return {"discarded": True, "take": _tk.view(t), "files_dropped": ch}


def recompute_reader(authorization: Optional[str] = Header(default=None)) -> dict:
    """READ access to the list of stale results: the admins and the agent accounts (a read only - no token is raised, no right is given)."""
    from motor_ai_sim import users as _users
    who = _fam._who_of_header(authorization)
    ident = _fam._who_ident(who) or _auth.caller_identity(authorization).get("id", "")
    if who.get("is_admin") or (ident and _users.is_agent(ident)):
        return who
    raise HTTPException(403, detail={"code": "not_allowed", "message": "The list of results to recompute is read by an agent account or an administrator."})


@router.get("/takes/recompute")
def recompute_list(die: str, _w: dict = Depends(recompute_reader)):
    """The stored results of a die a full recompute (through the job queue) replaces, each row naming WHY (``reason``): ``older_sheet`` (a whole-motor save changed the sheet and
    marked the row) and ``older_build`` (the result was solved on another build than the configuration's current one: an admin's sheet write, a wire or material change; no mark is set,
    the build stamp says it).  Both kinds are listed (2026-12-09: a die key changed through the admin route left every duty stale and this list empty)."""
    rows = [{**r, "reason": "older_sheet"} for r in _tp.older_sheet_rows(die)]
    return {"die": die, "rows": rows + _tp.stale_build_rows(die)}
