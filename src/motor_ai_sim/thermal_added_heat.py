"""Validation and cache identity for fixed heat sources added to one duty.

Each source is whole-machine watts. The thermal field converts it to a sector
source exactly once; names are reporting metadata and do not affect physics.
"""
from __future__ import annotations

import math
from typing import Any, Dict, Iterable, List, Mapping, Tuple

# End A is the front and end B the rear in this model's bearing convention.
# A seat place enters the holder node next to the bearing; a rim place enters
# the holder's outer rim, the node its coolant jacket and its pads share.
SEAT_ENDS = {"bearing_cover_front": "A", "bearing_cover_rear": "B"}
RIM_ENDS = {"holder_rim_front": "A", "holder_rim_rear": "B"}
PLACES = ("housing", "shaft", *SEAT_ENDS, *RIM_ENDS)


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


def steady_only_rows(value: Any) -> Tuple[List[Mapping[str, Any]], bool]:
    """Positive rows a steady map alone can carry, and whether one is a rim.

    The networks behind time to limit, duty cycle and continuous rating reduce
    the bearing holder on the assumption that it has no source of its own.
    """
    rows = [e for e in (value or ())
            if (e.get("into") in SEAT_ENDS or e.get("into") in RIM_ENDS)
            and float(e.get("W") or 0.0) > 0.0]
    return rows, any(e.get("into") in RIM_ENDS for e in rows)


def named_budget(value: Any) -> List[Dict[str, Any]]:
    """Stable report rows with escaped-at-rendering names and explicit place."""
    return [{"name": e["name"], "added_heat_W": round(float(e["W"]), 6),
             "into": e["into"]}
            for e in normalize_added_heat(value) if float(e["W"]) > 0.0]
