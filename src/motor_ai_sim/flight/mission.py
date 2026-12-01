"""Reference trajectories: a function of time returning the desired position, velocity, acceleration and heading vector b1d."""
from __future__ import annotations

import math
from typing import Any, Callable, Dict, Mapping

import numpy as np

from motor_ai_sim.flight.models import FlightError


def _vec(d: Mapping[str, Any], key: str, default=None):
    v = d.get(key, default)
    try:
        a = np.array([float(x) for x in v], dtype=float)
    except (TypeError, ValueError):
        raise FlightError("trajectory.%s must be 3 numbers" % key)
    if a.shape != (3,) or not np.all(np.isfinite(a)):
        raise FlightError("trajectory.%s must be 3 finite numbers" % key)
    return a


def _heading(psi: float) -> np.ndarray:
    return np.array([math.cos(psi), math.sin(psi), 0.0])


def build(tr: Mapping[str, Any]) -> Callable[[float], Dict[str, np.ndarray]]:
    kind = str(tr.get("kind") or "hover")
    yaw0 = math.radians(float(tr.get("yaw_deg", 0.0)))
    if kind == "hover":
        p = _vec(tr, "position", [0.0, 0.0, 1.0])
        return lambda t: {"x": p, "v": np.zeros(3), "a": np.zeros(3), "b1": _heading(yaw0)}
    if kind == "goto":
        p0, p1 = _vec(tr, "from", [0.0, 0.0, 1.0]), _vec(tr, "to", [1.0, 0.0, 1.0])
        t0, T = float(tr.get("t_start_s", 0.0)), float(tr.get("duration_s", 2.0))
        if T <= 0:
            raise FlightError("trajectory.duration_s must be positive")

        def goto(t):
            s = min(max((t - t0) / T, 0.0), 1.0)
            h, dh, ddh = 10 * s ** 3 - 15 * s ** 4 + 6 * s ** 5, (30 * s ** 2 - 60 * s ** 3 + 30 * s ** 4) / T, (60 * s - 180 * s ** 2 + 120 * s ** 3) / T ** 2
            d = p1 - p0
            inside = 0.0 < (t - t0) < T
            return {"x": p0 + h * d, "v": dh * d, "a": ddh * d if inside else np.zeros(3), "b1": _heading(yaw0)}
        return goto
    if kind == "helix":
        c = _vec(tr, "center", [0.0, 0.0, 1.0])
        a, b = float(tr.get("radius_x_m", 0.5)), float(tr.get("radius_y_m", 0.5))
        climb, period = float(tr.get("climb_rate_ms", 0.0)), float(tr.get("period_s", 6.0))
        hr = math.radians(float(tr.get("heading_rate_deg_s", 0.0)))
        if period <= 0:
            raise FlightError("trajectory.period_s must be positive")
        w = 2.0 * math.pi / period

        def helix(t):
            x = c + np.array([a * math.sin(w * t), b * (math.cos(w * t) - 1.0), climb * t])
            v = np.array([a * w * math.cos(w * t), -b * w * math.sin(w * t), climb])
            ac = np.array([-a * w * w * math.sin(w * t), -b * w * w * math.cos(w * t), 0.0])
            return {"x": x, "v": v, "a": ac, "b1": _heading(yaw0 + hr * t)}
        return helix
    raise FlightError("trajectory.kind %r unknown (hover | goto | helix)" % kind)
