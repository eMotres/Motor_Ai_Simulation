"""Flight (Simulation menu): one run = vehicle + mission -> time histories and a summary.  Pure compute on stored data, nothing is
written.  Staff only (engineer or admin, the Gears page's check): analytic, no FEM, one run is capped at 40 000 steps (~20 s, measured 0.4-0.5 ms/step); computes nothing the other tiers need.

    GET  /api/flight/template   a vehicle + mission template (frame numbers are PLACEHOLDERS, marked as such)
    POST /api/flight/run        {vehicle, mission} -> the run (series + summary)
"""
from __future__ import annotations

from typing import Any, Dict

from typing import Optional

from fastapi import APIRouter, Body, Depends, Header, HTTPException

from motor_ai_sim.flight import sim
from motor_ai_sim.flight.models import FlightError
from motor_ai_sim.routes.gears import require_staff     # the Gears page's own staff check (engineer or admin)

router = APIRouter(prefix="/api/flight", tags=["flight"])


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
    motors = [{"die": m["die"], "config": m["config"], "name": m["name"], "I_max_A": m.get("I_max_A")}
              for m in pma.motor_entries(rp._mission_cards(authorization), rp._mission_access(authorization)) if m.get("kind") == pm.KIND_S1]
    props = [{"id": p.id, "model": p.model, "diameter_mm": round(p.diameter_m * 1000.0, 1)} for p in pp.list_propellers() if p.selectable]
    return {"motors": motors, "propellers": props, "chemistries": pm.CHEMISTRIES, "max_steps": sim.API_MAX_STEPS,
            "frame_keys": list(sim.FRAME_KEYS), "model": sim.MODEL_VERSION, "note": sim.NOTE}


@router.get("/template")
def get_template(_staff: Dict[str, Any] = Depends(require_staff)) -> Dict[str, Any]:
    return template()


@router.post("/run")
def run(body: Dict[str, Any] = Body(...), _staff: Dict[str, Any] = Depends(require_staff)) -> Dict[str, Any]:
    try:
        return sim.simulate(body.get("vehicle"), body.get("mission"), max_steps=sim.API_MAX_STEPS)
    except FlightError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
