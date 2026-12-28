"""Apply saved duty heat fields over a motor's current thermal settings.

Duty thermal settings intentionally contain only the fields that belong to a
duty.  Cooling mode, ambient and the rest of the boundary stay motor-owned.
"""
from __future__ import annotations

import json
from typing import Any, Dict, Mapping


def overlay_duty_thermal_settings(settings: Mapping[str, Any],
                                  duty_entry: Mapping[str, Any]) -> Dict[str, Any]:
    """Return settings with a saved duty's new heat inputs applied.

    Missing heat/arm values mean zero for this duty, while an omitted heat path
    keeps the motor's resolved path.
    Detailed source validation remains in ``thermal_settings.cooling_fields``.
    """
    out = dict(settings)
    has_snapshot = "thermal_settings" in duty_entry
    snapshot = duty_entry.get("thermal_settings")
    if has_snapshot and snapshot is not None and not isinstance(snapshot, dict):
        raise ValueError("saved duty thermal_settings must be an object")
    snapshot = snapshot or {}

    heat = snapshot.get("addedHeat")
    if heat is None and "addedHeat" not in snapshot:
        out["addedHeat"] = "[]"
    elif isinstance(heat, str):
        out["addedHeat"] = heat
    else:
        out["addedHeat"] = json.dumps(heat, separators=(",", ":"))
    out["armGWPerK"] = snapshot.get("armGWPerK", "0")
    out["armTempC"] = snapshot.get("armTempC", "")
    if "heatPath" in snapshot:
        out["heatPath"] = snapshot["heatPath"]
    return out
