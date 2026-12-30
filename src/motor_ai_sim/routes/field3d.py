"""3-D field runs of the motor in work (main tab "3D" > Simulation).

``POST   /api/static3d/runs/plan``            what a run would be: inputs from 2-D, presets, expected time and memory, problems, which stored runs are outdated
``POST   /api/static3d/runs``                 start one (a process of its own, through the job queue)
``POST   /api/static3d/runs/mesh``            the mesh and the winding of such a run without solving it, seconds; its id is read like that of a run
``GET    /api/static3d/runs?die=&config=``    the runs of a motor
``GET    /api/static3d/runs/progress``        the run in work
``POST   /api/static3d/runs/{id}/cancel``     stop it
``GET    /api/static3d/runs/{id}``            one run with its tables beside the stored 2-D result
``GET    /api/static3d/runs/{id}/mesh.bin | coil.bin | field.bin?state=&field=``
``DELETE /api/static3d/runs/{id}``

Rights: those of the motor's 2-D results.  A run of a motor the caller may not see is answered like a run that does not exist.
The runs are those of the caller's own workspace; an administrator also reads the finished ones of the agent accounts (``ran_by``), and only reads them.
"""
from __future__ import annotations

import logging
import math
import os
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field

from motor_ai_sim import jobs as _JOBS, progress as _PROG, workspace as _WSP
from motor_ai_sim.field3d import compare as C, daxis as DX, engine as E, inputs as I, library_print, runner as R, settings as S, store as ST
from motor_ai_sim.field3d.pack import coil_block, field_block, mesh_block
from motor_ai_sim.field3d.run_format import MESH_ONLY, Run
from motor_ai_sim.routes._validation import parse_geo_override, parse_mat_override

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/static3d/runs", tags=["static3d"])
KIND = "static3d.run"
MESH_KIND = "static3d.mesh"
NOT_FOUND = "3-D run not found"


def _seed() -> Dict[str, Any]:
    return {"status": "idle", "run_id": "", "stage": "", "fraction": 0.0, "text": "", "started": None, "elapsed_s": 0.0, "error": None, "cancel": False,
            "expected_s": None, "memory_gb": None, "die": None, "config": None}


_state = _PROG.RunStateMap("static3d.run", _seed)
_lock = threading.RLock()
_current = _WSP.ws_map("static3d.run_current", 4)
#: one mesh at a time in a workspace: a second request waits for it, and mostly finds its own mesh ready
_meshing = _WSP.ws_map("static3d.mesh_lock", 4)
#: a mesh takes seconds; one that is not there after this is not waited for
MESH_HOURS = 0.1
BUSY = ("queued", "running")


# ── rights ──

def _motor(die: str, config: str, authorization: Optional[str]) -> Tuple[str, str]:
    """The names, after the gate of the 2-D results; both empty = a machine that is not in the catalogue."""
    if not die and not config:
        return "", ""
    from motor_ai_sim.routes.motor_view import _motor as gate
    d, c, _path, _doc = gate(die, config, authorization)
    return d, c


def _is_admin() -> bool:
    from motor_ai_sim.motor_access import catalog_access
    return bool(catalog_access(None).get("is_admin"))


def _of_motor(die: Optional[str], config: Optional[str]) -> List[Run]:
    own = ST.of_motor(die, config)
    return ST.newest_first([*own, *ST.agents_of_motor(die, config)]) if _WSP.is_verified_admin_request() else own


def _run(run_id: str) -> Run:
    from motor_ai_sim.motor_access import hidden_for_request
    try:
        run = ST.open_of_agent(run_id) if ST.is_of_agent(run_id) and _WSP.is_verified_admin_request() else ST.open_run(run_id)
    except KeyError:
        raise HTTPException(404, detail=NOT_FOUND) from None
    i = run.doc.get("inputs") or {}
    if i.get("die") and i.get("config"):
        hidden = hidden_for_request(str(i["die"]), str(i["config"]))
    else:                                                    # no name, no gate to ask: outside a workspace of one's own only an administrator sees it
        hidden = not _WSP.layering() and not _is_admin()
    if hidden:
        raise HTTPException(404, detail=NOT_FOUND)
    return run


# ── what a run would be ──

class PlanRequest(BaseModel):
    die: str = ""
    config: str = ""
    duty: str = ""
    #: the values of the 2-D side, exactly as the 2-D run button sends them
    point: Dict[str, Any] = Field(default_factory=dict)
    geo: Optional[str] = None
    mat: Optional[str] = None
    #: ``None`` = the preset ``preset``
    settings: Optional[Dict[str, Any]] = None
    preset: str = "quick"


def _plan(req: PlanRequest, authorization: Optional[str]) -> Dict[str, Any]:
    die, config = _motor(req.die, req.config, authorization)
    override = parse_geo_override(req.geo)
    geo, mats = I.geometry(override), I.materials(parse_mat_override(req.mat))
    problems: List[Dict[str, Any]] = []
    try:
        machine = S.machine_of(geo)
        inputs = I.block({**req.point, "die": die, "config": config, "duty": req.duty}, geo, mats)
    except I.InputError as e:
        raise HTTPException(422, detail={"error": str(e), "problems": [e.problem]}) from e
    except ValueError as e:
        raise HTTPException(422, detail={"error": str(e), "problems": [S.problem("geometry", "geometry", str(e))]}) from e
    fp2 = I.machine_print(override, mats)
    two_d = C.stored_2d(inputs, fp2, geo)
    if inputs.get("daxis_deg") is None and two_d.get("daxis_deg") is not None:
        inputs["daxis_deg"] = I._plain(two_d["daxis_deg"])
    if inputs.get("daxis_deg") is None:
        axis = DX.known(override, inputs.get("connection"))
        if axis is not None:
            inputs["daxis_deg"] = round(axis, 4)
    foreign = None
    if inputs.get("daxis_deg") is not None:                  # typed, or of a 2-D run: the 3-D winding stands on today's slots
        here, foreign = DX.in_these_slots(inputs["daxis_deg"], override, inputs.get("connection"))
        inputs["daxis_deg"] = I._plain(round(here, 4))
    caps = E.capabilities()
    presets = {n: _deliverable(p, caps) for n, p in S.presets(machine["od_mm"], machine["gap_mm"], machine["slots"], machine["poles"]).items()}
    if req.settings is None and req.preset not in presets:
        raise HTTPException(422, detail={"error": "unknown preset", "problems": [S.problem("preset", "choice", "unknown preset %r" % req.preset)]})
    raw = dict(presets[req.preset]) if req.settings is None else dict(req.settings)
    est, lim = None, S.limits(str(raw.get("solve_type")))
    try:
        settings = S.validate(raw)
        if settings.get("solve_type") == "coupled":
            # The bearing snapshot is server-owned, never a request override.
            settings["coupled"].pop("bearings", None)
            if "thermal_settings" not in settings["coupled"]:
                try:
                    settings["coupled"]["thermal_settings"] = _coupled_cooling(inputs, authorization)
                except (ValueError, KeyError) as exc:
                    problems.append(S.problem("coupled.thermal_settings", "unavailable", str(exc)))
            if not settings["coupled"].get("thermal_settings") and not any(p["field"] == "coupled.thermal_settings" for p in problems):
                problems.append(S.problem("coupled.thermal_settings", "no_cooling", "no cooling is stored for this motor: choose it on the page Thermal 2D and save the motor"))
            if inputs.get("die") and inputs.get("config"):
                settings["coupled"]["bearings"] = _coupled_bearings(inputs)
            snapshot, limit_problems = _coupled_limits(settings["coupled"].get("limits"), inputs, mats, authorization,
                                                       settings["coupled"]["solve_to"])
            settings["coupled"]["limits"] = snapshot
            problems += limit_problems
            if not E.coupled_available():
                problems.append(S.problem("solve_type", "not_delivered", "the prepared 3-D field source for coupled runs is not installed"))
            problems += E.not_delivered({**settings, "solve_type": "period"}, caps)
        else:
            problems += E.not_delivered(settings, caps)
        input_kind = "period" if settings["solve_type"] == "coupled" else settings["solve_type"]
        problems += [e.problem for e in I.ready(inputs, input_kind, geo)]
        if foreign is not None and settings["solve_type"] in S.AXIS_OF_2D:
            problems.append(S.problem("daxis_deg", "foreign_axis", "the d axis of the 2-D side, %.4g deg, is another motor's: this one has it at %.4g deg; clear the field"
                                      % (inputs["daxis_deg"], foreign), value=inputs["daxis_deg"], own=foreign))
        engine = caps["cost"].get("period" if settings["solve_type"] == "coupled" else settings["solve_type"])
        if engine:
            est = S.estimate(machine, settings, engine, ST.measured(caps["cost"], caps.get("version")))
            if inputs.get("daxis_deg") is None and settings["solve_type"] in S.AXIS_OF_2D:
                axis_s = round(ST.axis_seconds() or DX.SECONDS)
                est = {**est, "daxis_s": axis_s, **({"seconds": est["seconds"] + axis_s} if est.get("seconds") is not None else {})}
            problems += S.too_large(est, lim)
    except S.SettingsError as e:
        settings, problems = raw, problems + e.problems
    return {"inputs": inputs, "override": override, "geometry": geo, "materials": mats, "machine": machine, "machine_print": fp2, "settings": settings,
            "preset": S.preset_of(settings, presets), "presets": presets, "capabilities": caps, "limits": lim, "estimate": est, "problems": problems, "two_d": two_d}


def _coupled_limits(raw: Optional[Dict[str, Any]], inputs: Dict[str, Any], mats: Dict[str, Any], authorization: Optional[str], mode: str) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Freeze this request's temperature cards before the queued child starts."""
    from motor_ai_sim import winding_limit as wl
    from motor_ai_sim import coupled_time_to_limit as ttl
    from motor_ai_sim.material_context import get_request_materials, set_request_materials
    from motor_ai_sim.applications import config_applications, default_application
    from motor_ai_sim.routes.motor_view import _motor as motor_doc

    named = bool(inputs.get("die") and inputs.get("config"))
    doc = motor_doc(inputs["die"], inputs["config"], authorization)[3] if named else {}
    applications, application_error = config_applications(doc)
    problems = [S.problem("coupled.limits.application", "invalid", application_error)] if application_error else []
    winding = wl.for_solve(inputs)
    peak = wl.peak_for_solve(inputs)
    previous_materials = get_request_materials()
    try:
        set_request_materials(mats)
        magnet, _ = ttl.magnet_card_limit((mats.get("assignment") or {}).get("magnet"))
    finally:
        set_request_materials(previous_materials)
    values = {"winding_continuous_c": winding, "winding_peak_c": peak,
              "magnet_c": magnet, "application": default_application(applications)}
    origin = {"winding_continuous_c": "configuration", "winding_peak_c": "configuration",
              "magnet_c": "magnet_card", "application": "configuration"}
    for key, supplied in (raw or {}).items():
        if key in ("application", "origin") or supplied is None:
            continue
        value, error = wl.validate(supplied, key) if key != "magnet_c" else (None, None)
        if key == "magnet_c":
            try:
                value = float(supplied) if supplied is not None and not isinstance(supplied, bool) else None
            except (TypeError, ValueError):
                value = None
            if value is None or not math.isfinite(value) or not -100 <= value <= 500:
                error = "magnet limit must be a finite temperature between -100 and 500 C"
        if error:
            problems.append(S.problem("coupled.limits." + key, "outside", error))
            continue
        values[key], origin[key] = value, "request"
    if values["magnet_c"] is not None and magnet is not None and values["magnet_c"] > magnet:
        values["magnet_c"], origin["magnet_c"] = magnet, "magnet_card_clamp"
    if values["winding_peak_c"] is None:
        values["winding_peak_c"] = values["winding_continuous_c"]
        origin["winding_peak_c"] = origin["winding_continuous_c"]
    if mode == "continuous" and values["winding_continuous_c"] is None and values["magnet_c"] is None:
        problems.append(S.problem("coupled.limits", "missing", "continuous current needs a winding or magnet temperature limit"))
    values["origin"] = origin
    return values, problems


def _coupled_cooling(inputs: Dict[str, Any], authorization: Optional[str]) -> Dict[str, Any]:
    """Freeze the named motor and duty cooling before this run joins the queue."""
    from motor_ai_sim.thermal_settings import motor_thermal_settings
    from motor_ai_sim.duty_thermal_settings import overlay_duty_thermal_settings
    from motor_ai_sim.routes.family import config_duties

    die, config, duty = (str(inputs.get(k) or "") for k in ("die", "config", "duty"))
    saved, _source = motor_thermal_settings(authorization, die or None, config or None)
    cooling = dict(saved)
    if die and config and duty:
        duty_entry = next((entry for entry in config_duties(die, config)
                           if isinstance(entry, dict) and str(entry.get("name") or "") == duty), {})
        cooling = overlay_duty_thermal_settings(cooling, duty_entry)
    return cooling


def _coupled_bearings(inputs: Dict[str, Any]) -> Dict[str, Any]:
    """Freeze the named bearing assignment alongside the cooling snapshot."""
    from motor_ai_sim import mech_losses
    die, config = (str(inputs.get(k) or "") for k in ("die", "config"))
    if not (die and config):
        return {"assignment": None, "die": None, "config": None, "named": False}
    assignment, resolved_die, resolved_config = mech_losses.machine_bearings(die, config)
    return {"assignment": assignment, "die": resolved_die, "config": resolved_config,
            "named": bool(assignment)}


def _deliverable(preset: Dict[str, Any], caps: Dict[str, Any]) -> Dict[str, Any]:
    """A preset with the choices this version of the solver has: the wish when it can be had, else the first it offers."""
    out = dict(preset)
    for k, have in (("solve_type", "solve_types"), ("coil_model", "coil_models"), ("element_order", "element_orders"), ("symmetry", "symmetries")):
        if out[k] not in caps[have] and caps[have]:
            out[k] = caps[have][-1]
    return out


def _outdated(run: Run, plan: Dict[str, Any]) -> List[Dict[str, Any]]:
    d = run.doc
    if d.get("older"):
        return []                                            # listed only when its geometry is the one in work
    changes = I.changes(d.get("inputs") or {}, plan["inputs"], d.get("geometry"), plan["geometry"], str(d.get("solve_type")))
    if not any(c["key"] in ("material", "own_cards") for c in changes) and library_print.changed(d.get("library")):
        changes.append({"key": "own_cards", "from": None, "to": None, "unit": ""})   # the same names, other numbers on a card of the library
    if str(d.get("solve_type")) == "coupled":
        old = (d.get("settings") or {}).get("coupled") or {}
        new = (plan.get("settings") or {}).get("coupled") or {}
        for key in ("bearings", "thermal_settings"):
            if old.get(key) != new.get(key):
                changes.append({"key": key, "from": None, "to": None, "unit": ""})
    return changes


def _public_settings(settings: Dict[str, Any], authorization: Optional[str] = None) -> Dict[str, Any]:
    """Keep the solve snapshot private while showing only permitted construction."""
    from motor_ai_sim.construction_privacy import may_see_full_construction
    public = dict(settings)
    coupled = public.get("coupled")
    if isinstance(coupled, dict) and isinstance(coupled.get("bearings"), dict):
        public["coupled"] = dict(coupled)
        if not may_see_full_construction(authorization):
            public["coupled"].pop("bearings", None)
    return public


@router.post("/plan")
def plan(req: PlanRequest, response: Response, authorization: str = Header(default=None)):
    response.headers["Cache-Control"] = "no-store"
    p = _plan(req, authorization)
    runs = _of_motor(p["inputs"].get("die"), p["inputs"].get("config"))
    rows = [{**ST.row(r), "changes": _outdated(r, p)} for r in runs]
    if _WSP.layering() or _is_admin():
        rows += [{**ST.row(r), "changes": []} for r in ST.older([_print_2d(req)])]
    return {k: (_public_settings(p[k], authorization) if k == "settings" else p[k]) for k in ("inputs", "settings", "preset", "presets", "capabilities", "limits", "estimate", "problems")} | {
        "machine": p["machine"], "runs": rows, "two_d": {k: v for k, v in p["two_d"].items() if k != "numbers"}}


def _print_2d(req: PlanRequest) -> str:
    """The name the older tab files its solves under: geometry and materials in work."""
    from motor_ai_sim.routes import static3d
    try:
        return str(static3d._machine_fingerprint(I.geometry(parse_geo_override(req.geo)), I.materials(parse_mat_override(req.mat))["assignment"]))
    except Exception:                                        # noqa: BLE001 - then no older solve can be said to belong here
        return ""


# ── start, progress, cancel ──

def _live() -> Optional[Dict[str, Any]]:
    rid = str(_current.get("run_id") or "")
    return _state.for_run(rid) if rid else None


def _asked(req: PlanRequest, authorization: Optional[str]) -> Tuple[Dict[str, Any], str]:
    """The plan of a run and the motor file it was made from.  A file that is saved while the plan is made would leave a run whose checks are of one motor and
    whose winding is of another; the solver gets this very text, however long the run waits for its turn."""
    for _ in range(4):
        text = I.motor_file()
        p = _plan(req, authorization)
        if I.motor_file() == text:
            return p, text
    raise HTTPException(409, detail="the motor was changed while the run was being prepared; start it again")


def _spec(p: Dict[str, Any], motor: str, run_id: str) -> Dict[str, Any]:
    """What the solving process gets."""
    head = {"run_id": run_id, "created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "preset": p["preset"], "solve_type": p["settings"]["solve_type"],
            "machine": p["machine"], "machine_print": p["machine_print"], "cost_engine": p["capabilities"]["cost"].get(p["settings"]["solve_type"])}
    return {"head": head, "inputs": p["inputs"], "settings": p["settings"], "override": p["override"], "geometry": p["geometry"], "materials": p["materials"], "motor_file": motor}


#: what a mesh depends on beside the motor
_OF_A_MESH = ("solve_type", "symmetry", "h_gap_mm", "h_solid_mm", "h_end_mm", "h_stack_mm", "h_winding_mm", "n_thin", "air_radial", "air_axial")


@router.post("/mesh")
def mesh(req: PlanRequest, authorization: str = Header(default=None)):
    """The mesh and the winding that :func:`start` would solve on, made the same way and not solved.  The answer is that of ``GET /{id}``, and ``/{id}/mesh.bin`` and
    ``/{id}/coil.bin`` hold it for the page; a mesh that was made before is there at once.  A point of operation is not needed."""
    p, motor = _asked(req, authorization)
    wrong = [q for q in p["problems"] if q["field"] in S.RULES or q["field"] in S.CHOICES or q["field"] == "cells"]
    if wrong:
        raise HTTPException(422, detail={"error": wrong[0]["text"], "problems": wrong})
    from motor_ai_sim.simulation.static3d.rotation import ring_steps
    i, s = p["inputs"], p["settings"]
    mid = ST.mesh_id({"geometry": p["geometry"], "materials": p["materials"], "motor": [i.get("die"), i.get("config")], "winding": {k: i.get(k) for k in (*I.WINDING, "connection")},
                      "sizes": {k: s[k] for k in _OF_A_MESH}, "steps": ring_steps(s["n_angles"] if s["solve_type"] == "period" else 0), "solver": [p["capabilities"].get("version"), os.environ.get("MOTRES_BUILD_ID")]})      # another release makes its own
    with _lock:
        one_at_a_time = _meshing.setdefault("lock", threading.Lock())
    with one_at_a_time:
        if not (ST.meshes_dir() / mid).is_dir():
            ST.tidy_meshes()
            try:
                with _JOBS.admit(MESH_KIND, priority=_JOBS.Priority.FIELD, target={"die": i.get("die"), "config": i.get("config")}):
                    R.run(ST.meshes_dir() / mid, {**_spec(p, motor, mid), "only": MESH_ONLY}, lambda q: None, lambda: False, limits={**p["limits"], "hours": MESH_HOURS})
            except R.RunFailed as e:
                from motor_ai_sim.geometry_validation import slot_mouth_infeasibility
                warn = slot_mouth_infeasibility(p["geometry"])          # a winding that does not fit is said in the words of the Geometry page
                raise HTTPException(422, detail={"error": str(e), "problems": [S.problem("mesh", "mesh", str(e), why=str(e))], "warnings": [warn] if warn else []}) from e
    return one(mid, Response())


@router.post("", status_code=202)
def start(req: PlanRequest, authorization: str = Header(default=None)):
    p, motor = _asked(req, authorization)
    if p["problems"]:
        raise HTTPException(422, detail={"error": p["problems"][0]["text"], "problems": p["problems"]})
    run_id, i = ST.new_id(), p["inputs"]
    spec = _spec(p, motor, run_id)
    with _lock:
        live = _live()
        if live is not None and live.get("status") in BUSY:
            raise HTTPException(409, detail="a 3-D run is already in work")
        ST.drop_unfinished()
        with _PROG.use_run(run_id, route="static3d.run", owner=_JOBS.current_owner()):
            _state.update(_seed(), status="queued", run_id=run_id, started=time.time(), expected_s=(p["estimate"] or {}).get("seconds"), die=i.get("die"), config=i.get("config"))
        _current["run_id"] = run_id

    def work() -> None:
        try:
            with _JOBS.admit(KIND, priority=_JOBS.Priority.DUTY, run_id=run_id, target={"die": i.get("die"), "config": i.get("config"), "duty": i.get("duty")}):
                _solve(run_id, spec)
        except _JOBS.JobCancelled:
            _set(run_id, status="cancelled")
        except Exception as e:                               # noqa: BLE001 - already in the state and in the job list
            log.warning("3-D run %s: %s", run_id, e)

    _WSP.bind_thread(work, daemon=True, name="static3d-run").start()
    return {"run_id": run_id, "estimate": p["estimate"]}


def _set(run_id: str, **values: Any) -> None:
    with _lock:
        st = _state.for_run(run_id)
        if st is not None:
            st.update(values)


def _cancelled(run_id: str) -> bool:
    with _lock:
        st = _state.for_run(run_id)
        if st is not None and st.get("cancel"):
            return True
    return bool(_JOBS.is_cancelled(run_id))


def _solve(run_id: str, spec: Dict[str, Any]) -> None:
    if _cancelled(run_id):
        raise _JOBS.JobCancelled(run_id)
    _set(run_id, status="running", solving=time.time(), stage="mesh")
    try:
        if spec["settings"]["solve_type"] == "coupled":
            on_progress = lambda p: _set(run_id, **{k: p[k] for k in ("stage", "fraction", "text", "memory_gb", "pass", "passes", "temperatures_C") if k in p})
        else:
            on_progress = lambda p: _set(run_id, **{k: p.get(k) for k in ("stage", "fraction", "text", "memory_gb")})
        R.run(ST.runs_dir() / run_id, spec, on_progress, lambda: _cancelled(run_id))
    except R.RunCancelled:
        _set(run_id, status="cancelled")
        raise _JOBS.JobCancelled(run_id) from None
    except Exception as e:
        _set(run_id, status="error", error=str(e))
        raise
    _set(run_id, status="done", stage="done", fraction=1.0)
    if spec["settings"]["solve_type"] != "coupled":
        ST.tidy()


@router.get("/progress")
def run_progress(response: Response, run_id: str = ""):
    response.headers["Cache-Control"] = "no-store"
    with _lock:
        st = _state.for_run(run_id) if run_id else _live()
        st = dict(st) if st else _seed()
    if run_id and not st.get("run_id"):
        return {**_seed(), "status": "unknown", "run_id": run_id}
    if st.get("die") and st.get("config"):
        from motor_ai_sim.motor_access import hidden_for_request
        if hidden_for_request(str(st["die"]), str(st["config"])):
            return {**_seed(), "status": "unknown", "run_id": run_id}
    now = time.time()
    if st["status"] in BUSY:
        st["elapsed_s"] = round(now - float(st.get("solving") or now), 1)
        st["left_s"] = _left(st)
        if st["status"] == "queued":
            q = _JOBS.queue()
            rec = q.status(st["run_id"])
            st["queue"] = rec.public() if rec is not None else None
            st["after_another"] = rec is not None and q.held_back(rec)              # one 3-D run at a time on the server; whose it is is not said
    return {k: v for k, v in st.items() if k not in ("cancel", "solving")}


def _left(st: Dict[str, Any]) -> Optional[float]:
    """From the part that is done once that says something, before that from the estimate."""
    f, t = float(st.get("fraction") or 0.0), float(st["elapsed_s"])
    if f > 0.15 and t > 20:
        return round(t * (1 - f) / f)
    return round(max(float(st["expected_s"]) - t, 0.0)) if st.get("expected_s") else None


@router.post("/{run_id}/cancel")
def cancel(run_id: str):
    try:
        _JOBS.cancel_run(run_id)
    except _JOBS.NotOwner:
        raise HTTPException(403, detail="that run belongs to another account") from None
    _set(run_id, cancel=True)
    return {"cancelled": True, "run_id": run_id}


# ── the stored runs ──

def _settled_bearing_c(thermal: Dict[str, Any]) -> Optional[float]:
    """Read the final bearing seat with the same rule as the coupled loop."""
    field = thermal.get("field")
    if not isinstance(field, dict):
        return None
    from motor_ai_sim import mech_losses

    found = mech_losses.bearing_temp_from_map(field)
    if not isinstance(found, (tuple, list)) or not found:
        return None
    value = found[0]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _answer_with_settled_bearing(doc: Dict[str, Any], thermal: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Add presentation metadata without changing the saved run or sidecar."""
    if thermal is None:
        return doc
    solver = doc.get("solver")
    solver = dict(solver) if isinstance(solver, dict) else {}
    settled = solver.get("settled")
    settled = dict(settled) if isinstance(settled, dict) else {}
    settled["bearing_temp_c"] = _settled_bearing_c(thermal)
    solver["settled"] = settled
    return {**doc, "solver": solver}


@router.get("")
def runs(response: Response, die: str = "", config: str = "", authorization: str = Header(default=None)):
    response.headers["Cache-Control"] = "no-store"
    d, c = _motor(die, config, authorization)
    if not d and not _WSP.layering() and not _is_admin():
        return {"runs": []}
    return {"runs": [ST.row(r) for r in _of_motor(d or None, c or None)]}


@router.get("/{run_id}")
def one(run_id: str, response: Response):
    response.headers["Cache-Control"] = "no-store"
    r = _run(run_id)
    d = r.doc
    thermal = ST.validate_coupled(r.folder, d) if d.get("solve_type") == "coupled" else None
    two_d = C.stored_2d(d.get("inputs") or {}, d.get("machine_print"), d.get("geometry")) if not d.get("older") else {"missing": "no_duty"}
    answer = {**{k: (_public_settings(v) if k == "settings" and isinstance(v, dict) else v) for k, v in d.items() if k not in ("files", "machine_print", "library")}, **({"thermal": thermal} if thermal is not None else {}), "run_id": r.id, "link": ST.link(r), "has_coil": r.has_coil(),
            "states": [{**{k: v for k, v in s.items() if k not in ("file", "names")}, "fields": r.fields(n)} for n, s in enumerate(d.get("states") or [])],
            "tables": C.tables(d, two_d), "bytes": ST.size(r)}
    return _answer_with_settled_bearing(answer, thermal)


@router.delete("/{run_id}")
def remove(run_id: str):
    _run(run_id)
    try:
        ST.delete(run_id)
    except PermissionError as e:
        raise HTTPException(409, detail=str(e)) from e
    return {"deleted": run_id}


def _binary(request: Request, tag: str, make: Any) -> Response:
    """A finished run never changes, so the browser keeps the block and asks only whether it still may see it."""
    headers = {"Cache-Control": "private, no-cache", "ETag": '"%s"' % tag}
    if request.headers.get("if-none-match") == headers["ETag"]:
        return Response(status_code=304, headers=headers)
    body = make()
    if body is None:
        raise HTTPException(404, detail="not in this run")
    return Response(content=body, media_type="application/octet-stream", headers=headers)


@router.get("/{run_id}/mesh.bin")
def mesh_bin(run_id: str, request: Request):
    r = _run(run_id)
    return _binary(request, "%s-mesh" % r.id, lambda: mesh_block(r))


@router.get("/{run_id}/coil.bin")
def coil_bin(run_id: str, request: Request):
    r = _run(run_id)
    return _binary(request, "%s-coil" % r.id, lambda: coil_block(r))


@router.get("/{run_id}/field.bin")
def field_bin(run_id: str, request: Request, field: str = "B", state: int = 0):
    r = _run(run_id)
    if field not in r.fields(state):
        raise HTTPException(404, detail="not in this run")
    return _binary(request, "%s-%d-%s" % (r.id, state, field), lambda: field_block(r, state, field))
