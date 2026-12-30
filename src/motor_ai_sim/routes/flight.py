"""Flight (Simulation menu): one run = vehicle + mission -> time histories and a summary.  Pure compute on stored data, nothing is
written.  Staff only (engineer or admin, the Gears page's check): analytic, no FEM, one run is capped at 40 000 steps (~20 s, measured 0.4-0.5 ms/step); computes nothing the other tiers need.

    GET  /api/flight/template   a vehicle + mission template (frame numbers are PLACEHOLDERS, marked as such)
    POST /api/flight/run        {vehicle, mission} -> the run (series + summary)
"""
from __future__ import annotations

from typing import Any, Dict
import json
import math
from pathlib import Path
from functools import lru_cache

from typing import Optional

from fastapi import APIRouter, Body, Depends, Header, HTTPException

from motor_ai_sim.flight import sim
from motor_ai_sim.flight.models import FlightError
from motor_ai_sim.routes.gears import require_staff     # the Gears page's own staff check (engineer or admin)

router = APIRouter(prefix="/api/flight", tags=["flight"])


def _positive_voltage(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        value = float(value)
    except OverflowError:
        return None
    return value if math.isfinite(value) and value > 0 else None


def _model_voltage(model: Any) -> Optional[float]:
    voltage = model.get("voltage") if isinstance(model, dict) else None
    return _positive_voltage(voltage.get("v_dc_grid")) if isinstance(voltage, dict) else None


@lru_cache(maxsize=256)
def _cached_model_voltage(path: str, mtime_ns: int, size: int) -> Optional[float]:
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    return _model_voltage(doc)


def _entry_map_voltage(die: Any, config: Any) -> Optional[float]:
    """Read only the scalar map voltage. The final existing model layer wins, as in load_model."""
    try:
        from motor_ai_sim import propeller_s1 as s1
        d, c = s1._safe_name(die), s1._safe_name(config)
        found = None
        for root in s1.model_dirs():
            path = root / d / f"{c}.json"
            if path.is_file():
                found = path
        if found is None:
            return None
        path = found.resolve()
        stat = path.stat()
        return _cached_model_voltage(str(path), stat.st_mtime_ns, stat.st_size)
    except Exception:  # noqa: BLE001 - optional picker metadata must not hide the options page
        return None


def template() -> Dict[str, Any]:
    return {
        "vehicle": {"schema": "flight-vehicle-1", "name": "template",
                    "frame": {"layout": "quad_x", "arm_m": 0.12, "mass_kg": 0.5, "inertia_kgm2": [0.004, 0.004, 0.007],
                              "drag_area_m2": 0.01, "rotor_inertia_kgm2": 2.0e-6},
                    "frame_source": {k: "placeholder" for k in sim.FRAME_KEYS},
                    "motor": {"kind": "s1", "die": "", "config": ""}, "propeller": {"id": ""},
                    "battery": {"chemistry": "lipo", "cells_s": 4, "capacity_ah": 2.0},
                    "controller": {"i_bw_hz": 1000.0, "avionics_W": 5.0}, "environment": {"temp_c": 15.0, "altitude_m": 0.0}},
        "mission": {"schema": "flight-mission-1", "duration_s": 5.0, "dt_s": 0.002,
                    "trajectory": {"kind": "hover", "position": [0.0, 0.0, 1.0]}, "initial": {"tilt_deg": 0.0}},
        "note": "every frame number above is a placeholder until the source field says measured or cad",
    }


@router.get("/options")
def get_options(authorization: Optional[str] = Header(default=None), _staff: Dict[str, Any] = Depends(require_staff)) -> Dict[str, Any]:
    """The pickers: motors that have a stored S1 model (what the caller may see), selectable propellers, battery chemistries, the limits."""
    from motor_ai_sim import propeller as pp
    from motor_ai_sim import propeller_mission as pm
    from motor_ai_sim import propeller_mission_api as pma
    from motor_ai_sim.routes import propellers as rp
    # every motor the Mission tab can fly: a stored S1 model, a model estimated from the catalogue card, or one estimated from the stored duties
    from motor_ai_sim.applications import config_applications
    from motor_ai_sim.routes import family as fam

    def application(m: Dict[str, Any]) -> Optional[str]:
        """The classification of the motor's configuration: its ``applications`` list (the existing field that says what a configuration is FOR).
        ``"propeller"`` = a drone motor, ``"other"`` = it lists other applications only, ``None`` = not set (or no configuration behind the entry).
        Never guessed from a name.  A future catalog-wide class field is read here first when it exists."""
        if not (m.get("die") and m.get("config")):
            return None
        apps = config_applications(fam.config_doc(str(m["die"]), str(m["config"])))[0]
        return None if not apps else ("propeller" if "propeller" in apps else "other")

    def problem(m: Dict[str, Any]) -> Optional[str]:
        """Why a run would refuse this motor (the same conditions the run checks), so the picker can grey it with the reason."""
        if m.get("reason"):
            return str(m["reason"])
        if m.get("kind") == pm.KIND_DUTIES:
            from motor_ai_sim import duty_results as dr
            duties = dr.get(m["die"], m["config"])
            return pm.duties_problem(pm.duty_points(duties)) if duties else "no stored duties for this configuration"
        return None

    rows = [m for m in pma.motor_entries(rp._mission_cards(authorization), rp._mission_access(authorization))
            if m.get("kind") in (pm.KIND_S1, pm.KIND_ESTIMATE, pm.KIND_DUTIES)]
    apps = [application(m) for m in rows]
    keep = [(m, a) for m, a in zip(rows, apps) if a != "other"]                # only a configuration that lists other applications and not propeller is left out
    keep.sort(key=lambda x: (x[1] != "propeller", str(x[0].get("name") or "").casefold()))
    motors = [{"die": m.get("die"), "config": m.get("config"), "card_id": m.get("id"), "name": m["name"], "kind": m["kind"], "label": m.get("label"),
               "I_max_A": m.get("I_max_A"), "application": a, "unusable": problem(m),
               "map_bus_v": _entry_map_voltage(m.get("die"), m.get("config")) if m.get("kind") == pm.KIND_S1 else None} for m, a in keep]
    props = [{"id": p.id, "model": p.model, "diameter_mm": round(p.diameter_m * 1000.0, 1)} for p in pp.list_propellers() if p.selectable]
    return {"motors": motors, "propellers": props, "chemistries": pm.CHEMISTRIES, "max_steps": sim.API_MAX_STEPS,
            "frame_keys": list(sim.FRAME_KEYS),
            "motor_filter": {"field": "configuration applications", "propeller": apps.count("propeller"), "not_set": apps.count(None), "left_out": apps.count("other")}, "model": sim.MODEL_VERSION, "note": sim.NOTE}


@router.get("/template")
def get_template(_staff: Dict[str, Any] = Depends(require_staff)) -> Dict[str, Any]:
    return template()


def _resolve_motor(vehicle: Any, authorization: Optional[str]) -> Any:
    """``motor: {kind: "mission", die, config, card_id?, source?}`` -> the model the Mission tab would use for it (S1 / estimate / duties), with the
    caller's visibility; the run then carries its label.  Other motor kinds pass as they are."""
    if not isinstance(vehicle, dict) or not isinstance(vehicle.get("motor"), dict) or vehicle["motor"].get("kind") != "mission":
        return vehicle
    from motor_ai_sim import propeller_mission as pm
    from motor_ai_sim import propeller_mission_api as pma
    from motor_ai_sim.routes import propellers as rp
    mo = vehicle["motor"]
    pick = {"card_id": mo.get("card_id")} if mo.get("card_id") else {"die": str(mo.get("die") or ""), "config": str(mo.get("config") or "")}
    if mo.get("source") == "duties" or mo.get("motor_kind") == pm.KIND_DUTIES:
        pick["source"] = "duties"
    try:
        raw, info = pma.resolve_motor({"motor": pick}, rp._mission_cards(authorization), rp._mission_access(authorization))
    except pm.MissionError as exc:
        raise FlightError("motor: %s" % exc)
    new = {k: v for k, v in mo.items() if k in ("v_ref",)}
    if "v_ref" not in new:
        v_map = _model_voltage(raw)
        if v_map is not None:
            new["v_ref"] = v_map
    return {**vehicle, "motor": {"kind": "s1_raw", "model": raw, "model_kind": info.get("kind"), "name": info.get("name"), **new}}


@router.post("/run")
def run(body: Dict[str, Any] = Body(...), authorization: Optional[str] = Header(default=None), _staff: Dict[str, Any] = Depends(require_staff)) -> Dict[str, Any]:
    try:
        body = {**body, "vehicle": _resolve_motor(body.get("vehicle"), authorization)}
        return sim.simulate(body.get("vehicle"), body.get("mission"), max_steps=sim.API_MAX_STEPS)
    except FlightError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


# ---- batch runs: a mission longer than the request cap is a job of the queue (kind ``flight``) ----------------------------------------------------

def _runs_call(fn, *a, **kw):
    from motor_ai_sim import jobs as _jobs
    from motor_ai_sim.flight import runs
    try:
        return fn(*a, **kw)
    except runs.RunProblem as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail)
    except FlightError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except (_jobs.ComputeNotHere, _jobs.WorkerDraining) as exc:
        raise HTTPException(status_code=503, detail=str(exc), headers={"Retry-After": "30"})
    except _jobs.JobCancelled:
        raise HTTPException(status_code=499, detail="the run was stopped while it waited in the queue")


@router.post("/runs")
def start_batch_run(body: Dict[str, Any] = Body(...), authorization: Optional[str] = Header(default=None), _staff: Dict[str, Any] = Depends(require_staff)) -> Dict[str, Any]:
    """Submit a mission of up to ``sim.MAX_STEPS`` steps as a job; poll ``GET /runs/{id}``."""
    from motor_ai_sim.flight import runs

    def go():
        veh = _resolve_motor(body.get("vehicle"), authorization)
        return runs.start_run(veh, body.get("mission"))
    return _runs_call(go)


@router.get("/runs")
def list_batch_runs(_staff: Dict[str, Any] = Depends(require_staff)) -> Dict[str, Any]:
    from motor_ai_sim.flight import runs
    return _runs_call(runs.list_runs)


@router.get("/runs/{run_id}")
def get_batch_run(run_id: str, _staff: Dict[str, Any] = Depends(require_staff)) -> Dict[str, Any]:
    from motor_ai_sim.flight import runs
    return _runs_call(runs.get_run, run_id)


@router.post("/runs/{run_id}/stop")
def stop_batch_run(run_id: str, _staff: Dict[str, Any] = Depends(require_staff)) -> Dict[str, Any]:
    from motor_ai_sim.flight import runs
    return _runs_call(runs.stop_run, run_id)


@router.delete("/runs/{run_id}")
def delete_batch_run(run_id: str, _staff: Dict[str, Any] = Depends(require_staff)) -> Dict[str, Any]:
    from motor_ai_sim.flight import runs
    return _runs_call(runs.delete_run, run_id)
