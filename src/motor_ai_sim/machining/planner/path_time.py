"""Analytical cutter-centre timing for compact milling primitives."""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from motor_ai_sim.machining.process.strategy_path import primitive_length_mm


def _feed(value: float, name: str) -> float:
    value = float(value)
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be finite and positive")
    return value


def _centre_feed(primitive: Mapping[str, Any], surface_feed_mm_min: float) -> float:
    if "feed_factor" in primitive:
        return surface_feed_mm_min * float(primitive["feed_factor"])
    contact_radius = primitive.get("contact_radius_mm")
    if contact_radius is None:
        return surface_feed_mm_min
    center, start = primitive["center_xy_mm"], primitive["start_mm"]
    radius = math.hypot(start[0]-center[0], start[1]-center[1])
    sweep = abs(float(primitive["sweep_rad"]))
    dz = float(primitive["end_mm"][2])-float(start[2])
    # Match the 3-D helix speed at the contact wall. For a level circle this
    # reduces exactly to Fcentre = Fsurface * Rcentre / Rcontact.
    return surface_feed_mm_min * math.hypot(radius*sweep, dz) / math.hypot(float(contact_radius)*sweep, dz)


def time_path(primitives: Sequence[Mapping[str, Any]], feed_mm_min: float,
              plunge_feed_mm_min: float, rapid_mm_min: float) -> dict[str, Any]:
    """Return exact lengths/minutes and cumulative motion times in input order.

    Surface feed applies at the contact wall. An arc or helix cutter-centre
    feed equals surface feed times centre radius / contact radius at a constant
    level; a helix uses the corresponding ratio of 3-D helical lengths. No
    arbitrary cap is imposed on outer-wall paths; machine limits remain the
    caller's job.
    """
    feed = _feed(feed_mm_min, "feed_mm_min")
    plunge = _feed(plunge_feed_mm_min, "plunge_feed_mm_min")
    rapid = _feed(rapid_mm_min, "rapid_mm_min")
    lengths = {"cut": 0., "plunge": 0., "rapid": 0.}
    durations = {"cut": 0., "plunge": 0., "rapid": 0.}
    records = []
    previous = None
    elapsed = 0.
    for primitive in primitives:
        length = primitive_length_mm(primitive)
        if previous is not None and math.dist(previous, primitive["start_mm"]) > 1e-6:
            raise ValueError("path primitives must join at explicit endpoints")
        motion = primitive["motion"]
        rate = rapid if motion == "rapid" else plunge if motion == "plunge" else _centre_feed(primitive, feed)
        if not math.isfinite(rate) or rate <= 0:
            raise ValueError("corrected cutter-centre feed must be finite and positive")
        minutes = length/rate
        lengths[motion] += length
        durations[motion] += minutes
        records.append({"motion": motion, "level": primitive["level"], "length_mm": length,
                        "feed_mm_min": rate, "minutes": minutes,
                        "start_min": elapsed, "end_min": elapsed+minutes})
        elapsed += minutes
        if not math.isfinite(elapsed):
            raise ValueError("path duration must be finite")
        previous = primitive["end_mm"]
    return {"cutting_length_mm": lengths["cut"], "plunge_length_mm": lengths["plunge"],
            "rapid_length_mm": lengths["rapid"], "path_length_mm": sum(lengths.values()),
            "cutting_minutes": durations["cut"], "plunge_minutes": durations["plunge"],
            "rapid_minutes": durations["rapid"], "total_minutes": elapsed,
            "records": records}


def path_at_minutes(primitives: Sequence[Mapping[str, Any]], records: Sequence[Mapping[str, Any]],
                    minutes: float) -> list[float]:
    """Exact cutter position at a cumulative timestamp from time_path."""
    if len(primitives) != len(records) or not primitives:
        raise ValueError("primitives and timing records must have equal nonzero length")
    minute = float(minutes)
    if not math.isfinite(minute):
        raise ValueError("minutes must be finite")
    if minute <= 0:
        return list(primitives[0]["start_mm"])
    if minute >= float(records[-1]["end_min"]):
        return list(primitives[-1]["end_mm"])
    for primitive, record in zip(primitives, records):
        if minute > float(record["end_min"]):
            continue
        span = float(record["minutes"])
        fraction = 1. if span <= 0 else max(0., min(1., (minute-float(record["start_min"]))/span))
        start, end = primitive["start_mm"], primitive["end_mm"]
        if primitive["kind"] == "line":
            return [start[k]+(end[k]-start[k])*fraction for k in range(3)]
        center = primitive["center_xy_mm"]
        radius = math.hypot(start[0]-center[0], start[1]-center[1])
        angle = math.atan2(start[1]-center[1], start[0]-center[0])+primitive["sweep_rad"]*fraction
        return [center[0]+radius*math.cos(angle), center[1]+radius*math.sin(angle),
                start[2]+(end[2]-start[2])*fraction]
    return list(primitives[-1]["end_mm"])
