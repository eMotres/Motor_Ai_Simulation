"""Compact, local-coordinate milling motion primitives (schema version 1).

Each primitive is a JSON object with kind line|arc|helix, motion
cut|rapid|plunge, start_mm and end_mm [x,y,z], and level (axial pass index).
Arcs and helices additionally carry center_xy_mm and signed sweep_rad. A cut
arc/helix may carry contact_radius_mm for wall-surface feed correction. A cut
line approximating a curved contour may carry feed_factor (centre/surface).
Lengths are analytical; samples are solely for collision and display checks.
"""
from __future__ import annotations

import math
from numbers import Real
from typing import Any, Mapping, Sequence

SCHEMA_VERSION = 1
MOTIONS = frozenset(("cut", "rapid", "plunge"))
KINDS = frozenset(("line", "arc", "helix"))


def _finite(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise ValueError(f"{name} must be a number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite")
    return number


def _point(value: Any, name: str, dimensions: int) -> tuple[float, ...]:
    if not isinstance(value, (list, tuple)) or len(value) != dimensions:
        raise ValueError(f"{name} must contain {dimensions} coordinates")
    return tuple(_finite(v, name) for v in value)


def validate_primitive(primitive: Mapping[str, Any]) -> None:
    kind, motion = primitive.get("kind"), primitive.get("motion")
    if kind not in KINDS or motion not in MOTIONS:
        raise ValueError("unsupported path kind or motion")
    start = _point(primitive.get("start_mm"), "start_mm", 3)
    end = _point(primitive.get("end_mm"), "end_mm", 3)
    level = primitive.get("level")
    if isinstance(level, bool) or not isinstance(level, int) or level < 0:
        raise ValueError("level must be a nonnegative integer")
    if kind == "line":
        if "center_xy_mm" in primitive or "sweep_rad" in primitive:
            raise ValueError("line must not carry circular geometry")
    else:
        center = _point(primitive.get("center_xy_mm"), "center_xy_mm", 2)
        sweep = _finite(primitive.get("sweep_rad"), "sweep_rad")
        if abs(sweep) < 1e-12:
            raise ValueError("circular sweep must be nonzero")
        radius = math.hypot(start[0]-center[0], start[1]-center[1])
        end_radius = math.hypot(end[0]-center[0], end[1]-center[1])
        if radius <= 0 or abs(end_radius-radius) > max(1e-6, radius*1e-6):
            raise ValueError("circular endpoints require the same positive radius")
        angle = math.atan2(start[1]-center[1], start[0]-center[0])+sweep
        if math.hypot(center[0]+radius*math.cos(angle)-end[0],
                      center[1]+radius*math.sin(angle)-end[1]) > max(1e-5, radius*1e-5):
            raise ValueError("sweep does not end at end_mm")
        if kind == "arc" and abs(end[2]-start[2]) > 1e-8:
            raise ValueError("arc must remain at one axial height; use helix")
    if "contact_radius_mm" in primitive:
        if motion != "cut" or kind == "line" or _finite(primitive["contact_radius_mm"], "contact_radius_mm") <= 0:
            raise ValueError("contact radius requires a cut arc/helix and positive radius")
    if "feed_factor" in primitive:
        if (motion != "cut" or kind != "line" or "contact_radius_mm" in primitive or
                _finite(primitive["feed_factor"], "feed_factor") <= 0):
            raise ValueError("feed factor requires a cut line and positive finite factor")


def primitive_length_mm(primitive: Mapping[str, Any]) -> float:
    validate_primitive(primitive)
    start, end = primitive["start_mm"], primitive["end_mm"]
    dz = end[2]-start[2]
    if primitive["kind"] == "line":
        length = math.dist(start, end)
    else:
        center = primitive["center_xy_mm"]
        radius = math.hypot(start[0]-center[0], start[1]-center[1])
        length = math.hypot(radius*primitive["sweep_rad"], dz)
    if not math.isfinite(length):
        raise ValueError("path length must be finite")
    return length


def sample_primitive(primitive: Mapping[str, Any], pitch_mm: float,
                     *, max_points: int = 200_000) -> list[list[float]]:
    """Include both ends; XY chord and XYZ travel never exceed half a cell."""
    length = primitive_length_mm(primitive)
    pitch = _finite(pitch_mm, "pitch_mm")
    if pitch <= 0 or max_points < 2:
        raise ValueError("positive pitch and max_points >= 2 required")
    start, end = primitive["start_mm"], primitive["end_mm"]
    n = max(1, math.ceil(length/(pitch/2)))
    if primitive["kind"] != "line":
        center = primitive["center_xy_mm"]
        radius = math.hypot(start[0]-center[0], start[1]-center[1])
        chord_angle = 2*math.asin(min(1., pitch/(4*radius)))
        n = max(n, math.ceil(abs(primitive["sweep_rad"])/chord_angle))
    if n+1 > max_points:
        raise ValueError("path sampling point cap exceeded")
    if primitive["kind"] == "line":
        return [[start[k]+(end[k]-start[k])*i/n for k in range(3)] for i in range(n+1)]
    center, sweep = primitive["center_xy_mm"], primitive["sweep_rad"]
    radius = math.hypot(start[0]-center[0], start[1]-center[1])
    angle0 = math.atan2(start[1]-center[1], start[0]-center[0])
    points = [[center[0]+radius*math.cos(angle0+sweep*i/n),
               center[1]+radius*math.sin(angle0+sweep*i/n),
               start[2]+(end[2]-start[2])*i/n] for i in range(n+1)]
    points[0] = list(start)
    points[-1] = list(end)
    return points


def evaluate_path(primitives: Sequence[Mapping[str, Any]], pitch_mm: float,
                  *, max_points: int = 200_000) -> list[dict[str, Any]]:
    """Validated ordered samples with motion and level; no timing approximation."""
    result: list[dict[str, Any]] = []
    remaining = max_points
    previous = None
    for primitive in primitives:
        points = sample_primitive(primitive, pitch_mm, max_points=remaining)
        if previous is not None and math.dist(previous, points[0]) > 1e-6:
            raise ValueError("path primitives must join at explicit endpoints")
        remaining -= len(points)
        result.append({"motion": primitive["motion"], "level": primitive["level"], "points_mm": points})
        previous = points[-1]
    return result


def compact_path(primitives: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    previous = None
    for primitive in primitives:
        validate_primitive(primitive)
        if previous is not None and math.dist(previous, primitive["start_mm"]) > 1e-6:
            raise ValueError("path primitives must join at explicit endpoints")
        previous = primitive["end_mm"]
    return {"schema_version": SCHEMA_VERSION, "primitives": list(primitives)}
