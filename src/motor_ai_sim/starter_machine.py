"""The machine a new workspace opens with: the made-up demonstration motor of the open data set.

A workspace needs a complete ``motor_config.yaml`` before anything can be drawn or solved.  What the file says about the FORM (the
parameter schema, the groups, the mesh settings) comes from the server's own configuration; everything it says about a MOTOR comes from
here, so a new account starts on a machine that is nobody's.

The numbers are ``data/open/dies/Demo 80 · 24s-28p servo`` (die + L25).  They are written out because the runtime image does not ship
``data/``; ``tests/test_starter_machine.py`` holds the two together.
"""
from __future__ import annotations

import copy
import hashlib
import math
from typing import Any, Dict, Mapping, Optional

GEOMETRY: Dict[str, Any] = {
    "stator_diameter": 80, "slot_height": 8.0, "core_thickness": 3.3, "num_seg": 4, "num_slots_per_segment": 6, "num_poles_per_segment": 7,
    "air_gap": 0.5, "tooth_width": 6.5, "tooth2_width": 2.4, "cut_width": 4.0, "insulation_thickness": 0.2, "wire_width": 2.2,
    "wire_height": 0.65, "wire_spacing_x": 0.1, "wire_spacing_y": 0.13, "num_wires_per_slot": 9.0, "wire_split": 1, "slot_hs": 0.13,
    "magnet_height": 10.0, "rotor_house_height": 1.0, "shaft_height": 4.0, "magnet_fill_down": 0.9, "magnet_fill_up": 0.5,
    "magnet_fill_radius": 1.5, "magnet_up_gap": 1.3, "rotor_hole": 0.6, "magnet_down_height": 1.3, "magnet_lamination": 0,
    "stator_fillet_r": 0.0, "stator_fillet_r1": 0.0, "rotor_fill_r": 0.3, "motor_length": 25, "shaft_diameter": 5,
}
#: 24 slots, single layer: four coils a phase, all in series.
WINDING: Dict[str, Any] = {"n_coils_per_phase": 4, "connection": "4S", "n_parallel": 1, "n_series": 4, "layers": 1}
MATERIALS: Dict[str, str] = {
    "stator_core": "B15AHV950M", "slot": "copper", "air_gap": "air", "in_band": "air", "out_band": "air", "rotor_core": "B15AHV950M",
    "magnet": "N52UH_150C", "shaft": "Aluminium_6061", "slot_insulation": "Nomex", "wire_insulation": "polyimide",
}
_PEAK_A = round(40.0 * math.sqrt(2.0), 3)               # the demo duty "rated": 40 A rms, 3000 rpm, 10 degrees
SIMULATION: Dict[str, Any] = {
    "max_current": _PEAK_A, "current_a": _PEAK_A, "rpm": 3000.0, "frequency": 700.0, "gamma_deg": 10.0, "phase_offset_deg": 10.0,
    "connection": "4S", "end_winding_factor": 1.3, "drive": "current", "v_phase_peak": 30.0, "v_delta_deg": 0.0, "mode": "motor",
}
#: Taken from the server's configuration: they describe the form, not a motor.
FORM_KEYS = ("derived_params", "geometry_schema", "parameter_groups", "sweep_whitelist", "mesh")
#: Solver settings a person may keep; every other simulation key belongs to a machine or its operating point.
SETTING_KEYS = ("steps_per_period", "demag", "coil_temp_c", "eddy", "rotor_eddy", "torque_filter")


#: sha256 of the files a new workspace used to get.  The server's own file has changed since, so an untouched copy no longer equals it.
FORMER_FILES = frozenset({
    "c7bff3d4d5f597c0a0c4017a78f19b82ed365331dabd8e1c9805e9881dd36724",  # private-data-ok: digest of a former starter file
    "17d6989c80e669a169140519a3327a02002ef115b38ca71aab697e9f7d781b7f",  # private-data-ok: digest of a former starter file
})


def is_former(raw: bytes) -> bool:
    return hashlib.sha256(raw).hexdigest() in FORMER_FILES


def document(server: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """The whole ``motor_config.yaml`` of a new workspace.  Only the named keys pass from ``server``: a key added there later stays out
    until somebody lists it here."""
    from motor_ai_sim.geometry.motor_geometry import fresh_derived_values
    server = server or {}
    sim = server.get("simulation") if isinstance(server.get("simulation"), Mapping) else {}
    # with the derived fields (radii, counts, pitches, slot width): a later write refreshes only those the file already carries, and the
    # solver sizes its mesh by the slot width it finds there
    out: Dict[str, Any] = {"geometry": {**GEOMETRY, **fresh_derived_values(GEOMETRY)}}
    out.update({k: copy.deepcopy(server[k]) for k in FORM_KEYS if k in server})
    out.update(materials=dict(MATERIALS), custom_materials={}, winding=dict(WINDING),
               simulation={**{k: sim[k] for k in SETTING_KEYS if k in sim}, **SIMULATION})
    return out

