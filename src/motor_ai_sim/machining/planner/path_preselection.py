"""Certify and cache selected-route milling path times before route scoring.

The caller supplies a fingerprint that includes the exact safe-tip map and
route-dependent stock/holding context. A cache entry cannot be used for a
different envelope merely because tool and setup names match.
"""
from __future__ import annotations

import copy
import math
from typing import Any, Callable, Mapping


class UncertifiedPath(ValueError):
    """No material-equivalent, safe milling path was available for a row."""


def motion_feeds(rates: Mapping[str, Any], cutting_feed_mm_min: float) -> dict[str, Any]:
    """Resolve labelled motion assumptions without the legacy rapid fraction."""
    cut = _nonnegative(cutting_feed_mm_min, "cutting feed")
    motion = rates.get("path_motion") or {}
    if cut <= 0 or not isinstance(motion, Mapping):
        raise UncertifiedPath("positive cutting feed and path_motion rates are required")
    rapid = _nonnegative(motion.get("rapid_mm_min"), "rapid_mm_min")
    plunge = motion.get("plunge_mm_min")
    if plunge is None:
        fraction = _nonnegative(motion.get("plunge_feed_fraction"), "plunge_feed_fraction")
        plunge = cut * fraction
    else:
        plunge = _nonnegative(plunge, "plunge_mm_min")
    if rapid <= 0 or plunge <= 0:
        raise UncertifiedPath("rapid and plunge rates must be positive")
    return {"feed_mm_min": cut, "plunge_feed_mm_min": plunge,
            "rapid_mm_min": rapid,
            "motion_rate_source": str(motion.get("source") or "assumed path-planning motion rates")}


def _nonnegative(value: Any, name: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise UncertifiedPath(f"{name} is missing or invalid") from exc
    if not math.isfinite(number) or number < 0:
        raise UncertifiedPath(f"{name} must be finite and nonnegative")
    return number


def certified_fields(plan: Mapping[str, Any]) -> dict[str, Any]:
    """Small operation fields suitable for scoring and the public table.

    A plan without an accepted chosen strategy is rejected. Timing is always
    taken from analytical primitives, never area/volume MRR estimates.
    """
    name = plan.get("strategy")
    candidates = plan.get("strategy_candidates")
    if plan.get("certified") is not True:
        raise UncertifiedPath("path lacks a full-profile safe/material certificate")
    if not isinstance(name, str) or not name or not isinstance(candidates, list):
        raise UncertifiedPath("chosen strategy or candidate comparison missing")
    chosen_axis = plan.get("strategy_axis")
    if chosen_axis is not None and chosen_axis not in ("X", "Y"):
        raise UncertifiedPath("unsupported strategy axis")
    chosen = next((row for row in candidates
                   if isinstance(row, dict) and row.get("strategy") == name
                   and row.get("axis") == chosen_axis and row.get("accepted") is True), None)
    if chosen is None:
        raise UncertifiedPath("chosen strategy did not pass material and tip checks")
    timing = plan.get("path_time", plan.get("timing"))
    if not isinstance(timing, dict):
        raise UncertifiedPath("analytical path timing missing")
    cut = _nonnegative(timing.get("cutting_minutes"), "cutting_minutes")
    plunge = _nonnegative(timing.get("plunge_minutes"), "plunge_minutes")
    rapid = _nonnegative(timing.get("rapid_minutes"), "rapid_minutes")
    total = _nonnegative(timing.get("total_minutes"), "total_minutes")
    path_length = _nonnegative(timing.get("path_length_mm"), "path_length_mm")
    cut_length = _nonnegative(timing.get("cutting_length_mm"), "cutting_length_mm")
    plunge_length = _nonnegative(timing.get("plunge_length_mm"), "plunge_length_mm")
    rapid_length = _nonnegative(timing.get("rapid_length_mm"), "rapid_length_mm")
    if abs(total-(cut+plunge+rapid)) > 1e-8*max(1., total):
        raise UncertifiedPath("motion durations do not add to path time")
    if abs(path_length-(cut_length+plunge_length+rapid_length)) > 1e-8*max(1., path_length):
        raise UncertifiedPath("motion lengths do not add to path length")
    if abs(_nonnegative(chosen.get("minutes"), "chosen candidate minutes")-total) > 1e-8*max(1., total):
        raise UncertifiedPath("chosen candidate time disagrees with analytical path")
    public_candidates = []
    for row in candidates:
        if not isinstance(row, dict) or not isinstance(row.get("strategy"), str):
            raise UncertifiedPath("candidate record malformed")
        raw_minutes = row.get("minutes")
        minutes = (None if raw_minutes is None and row.get("accepted") is not True else
                   _nonnegative(raw_minutes, "candidate minutes"))
        axis = row.get("axis")
        if axis is not None and axis not in ("X", "Y"):
            raise UncertifiedPath("unsupported candidate axis")
        public_candidates.append({"strategy": row["strategy"], "minutes": minutes,
                                  "accepted": row.get("accepted") is True,
                                  **({"axis": axis} if axis is not None else {}),
                                  **({"reason": str(row["reason"])} if row.get("reason") else {})})
    return {"strategy": name, "strategy_candidates": public_candidates,
            **({"strategy_axis": chosen_axis} if chosen_axis is not None else {}),
            "cutting_min": cut, "plunge_min": plunge, "rapid_min": rapid,
            "path_length_mm": path_length, "cutting_length_mm": cut_length,
            "plunge_length_mm": plunge_length, "rapid_length_mm": rapid_length,
            "path_time_certified": True,
            "cutting_time_source": "certified checker-map path length and motion feeds"}


class PathPlanCache:
    """Cache only plans keyed by a caller-proved full geometric fingerprint."""

    def __init__(self) -> None:
        self._plans: dict[str, dict[str, Any]] = {}

    def fields(self, fingerprint: str, build: Callable[[], Mapping[str, Any]]) -> dict[str, Any]:
        if not isinstance(fingerprint, str) or len(fingerprint) < 32:
            raise UncertifiedPath("full safe-map/route fingerprint required")
        if fingerprint not in self._plans:
            fields = certified_fields(build())
            self._plans[fingerprint] = fields
        return copy.deepcopy(self._plans[fingerprint])
