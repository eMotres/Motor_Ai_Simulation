"""Validation and cache identity for fixed heat sources added to one duty.

Each source is whole-machine watts. The thermal field converts it to a sector
source exactly once; names are reporting metadata and do not affect physics.
"""
from __future__ import annotations

import math
from typing import Any, Dict, Iterable, List, Mapping, Tuple

PLACES = ("housing", "shaft", "bearing_cover_front", "bearing_cover_rear")


def normalize_added_heat(value: Any) -> List[Dict[str, Any]]:
    """Return validated named sources, preserving user order for reporting."""
    if value in (None, ""):
        return []
    if not isinstance(value, (list, tuple)):
        raise ValueError("added_heat must be a list of {name, W, into} entries")
    out: List[Dict[str, Any]] = []
    for i, raw in enumerate(value):
        if not isinstance(raw, Mapping):
            raise ValueError("added_heat[%d] must be an object" % i)
        name = str(raw.get("name") or "").strip()
        if not name:
            raise ValueError("added_heat[%d].name is required" % i)
        place = str(raw.get("into") or "").strip().lower()
        if place not in PLACES:
            raise ValueError("added heat %r has unknown destination %r" % (name, place))
        try:
            watts = float(raw.get("W"))
        except (TypeError, ValueError):
            raise ValueError("added heat %r must have finite watts >= 0" % name)
        if not math.isfinite(watts) or watts < 0.0:
            raise ValueError("added heat %r must have finite watts >= 0" % name)
        out.append({"name": name, "W": watts, "into": place})
    total = 0.0
    for row in out:
        total += float(row["W"])
        if not math.isfinite(total):
            raise ValueError("added heat %r makes the total non-finite" % row["name"])
    return out


def active_heat_key(value: Any) -> Tuple[Any, ...]:
    """Physical cache suffix; absent and zero sources append nothing."""
    entries = normalize_added_heat(value)
    positive = tuple(sorted((e["into"], float(e["W"]))
                            for e in entries if float(e["W"]) > 0.0))
    return (("added_heat", positive) if positive else ())


def by_place(value: Any) -> Dict[str, float]:
    """Whole-machine watts by destination."""
    out = {p: 0.0 for p in PLACES}
    for entry in normalize_added_heat(value):
        out[entry["into"]] += float(entry["W"])
    return out


def named_budget(value: Any) -> List[Dict[str, Any]]:
    """Stable report rows with escaped-at-rendering names and explicit place."""
    return [{"name": e["name"], "added_heat_W": round(float(e["W"]), 6),
             "into": e["into"]}
            for e in normalize_added_heat(value) if float(e["W"]) > 0.0]
