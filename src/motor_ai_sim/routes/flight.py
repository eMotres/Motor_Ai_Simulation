"""Flight (Simulation menu): one run = vehicle + mission -> time histories and a summary.  Pure compute on stored data, nothing is
written.  Staff only (engineer or admin, the Gears page's check): analytic, no FEM, one run is seconds; computes nothing the other tiers need.

    GET  /api/flight/template   a vehicle + mission template (frame numbers are PLACEHOLDERS, marked as such)
    POST /api/flight/run        {vehicle, mission} -> the run (series + summary)
"""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Body, Depends, HTTPException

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


@router.get("/template")
def get_template(_staff: Dict[str, Any] = Depends(require_staff)) -> Dict[str, Any]:
    return template()


@router.post("/run")
def run(body: Dict[str, Any] = Body(...), _staff: Dict[str, Any] = Depends(require_staff)) -> Dict[str, Any]:
    try:
        return sim.simulate(body.get("vehicle"), body.get("mission"))
    except FlightError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
