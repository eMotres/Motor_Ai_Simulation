"""Value-based geometry gate for the fast repeated-cell search.

This is deliberately a small, dependency-free policy layer.  CAD symmetry is
preserved by the listed feature families; unknown non-neutral values remain a
hard refusal so a newly added CAD knob cannot silently enter the shortcut.
"""
from __future__ import annotations

from numbers import Real
from typing import Any, Mapping, Optional
import math

# Public schema coverage.  Keep this explicit: adding a geometry_schema field
# without deciding its fast-search semantics must fail the policy test.
KNOWN_KEYS = frozenset({
    "stator_diameter", "core_thickness", "slot_height", "tooth_width", "tooth2_width",
    "cut_width", "slot_hs", "slot_width", "air_gap", "motor_length", "insulation_thickness",
    "wire_width", "wire_height", "wire_spacing_x", "wire_spacing_y", "wire_bore_margin",
    "num_wires_per_slot", "wire_parallel", "wire_split", "wire_omit", "k_end_by_turns",
    "stator_fillet_r", "stator_fillet_r1", "stator_outer_notches", "rotor_house_height",
    "rotor_hole", "rotor_fill_r", "shaft_height", "shaft_diameter", "magnet_height",
    "magnet_down_height", "magnet_fill_down", "magnet_fill_up", "magnet_fill_radius",
    "magnet_width", "magnet_chamfer", "pocket_corner_r", "magnet_up_gap",
    "magnet_flat", "magnet_pocket_clearance", "rotor_rib_root_fillet_r", "sleeve_thickness",
    "magnet_lamination", "magnet_lamination_tan", "num_seg", "num_slots_per_segment",
    "num_poles_per_segment", "num_slots", "num_poles", "angle_slot", "slot_pitch",
    "angle_pole", "pole_pitch", "shaft_inner_radius", "pocket_follows_chamfer",
    "magnet_heel", "magnet_chamfer_bottom", "stator_outer_radius", "stator_inner_radius",
    "rotor_outer_radius", "rotor_inner_radius",
})

_SYMMETRIC = frozenset(KNOWN_KEYS - {"wire_omit", "magnet_flat", "k_end_by_turns"})
_BOOLEAN_VALUE_KEYS = frozenset({"stator_outer_notches", "magnet_flat", "k_end_by_turns",
                                 "pocket_follows_chamfer", "magnet_heel"})

def _neutral(value: Any) -> bool:
    if value is None or value == "":
        return True
    if isinstance(value, bool):
        return not value
    if isinstance(value, Real):
        return math.isfinite(float(value)) and float(value) == 0.0
    return False

def geometry_refusal(geo: Mapping[str, Any]) -> Optional[str]:
    """Return a reason when ``geo`` cannot reuse the repeated-cell shortcut."""
    if not isinstance(geo, Mapping):
        return "geometry is not a mapping"
    for key, value in geo.items():
        if key not in KNOWN_KEYS:
            if not _neutral(value):
                return f"unknown geometry key {key}={value!r} has a non-neutral value"
            continue
        if isinstance(value, bool):
            if key not in _BOOLEAN_VALUE_KEYS:
                return f"geometry key {key}={value!r} has an invalid boolean value"
        elif value is not None and value != "":
            try:
                number = float(value)
            except (TypeError, ValueError):
                return f"geometry key {key}={value!r} is not a finite numeric value"
            if not math.isfinite(number):
                return f"geometry key {key}={value!r} is not a finite numeric value"
            if key in ("magnet_lamination", "magnet_lamination_tan") and number < 0.0:
                return f"geometry key {key}={value!r} must be a nonnegative slice length"
        if key in _SYMMETRIC:
            continue
        if _neutral(value):
            continue
        if key == "k_end_by_turns":
            continue  # end-winding factor only; no cross-section change
        if key == "magnet_flat":
            continue  # centered flat pocket/magnet is drawn as a mirrored pair
        if key == "wire_omit":
            continue  # _strip_columns_row mirrors column indices on the -x slot side
        return f"geometry key {key}={value!r} is not proven mirror-symmetric"
    return None
