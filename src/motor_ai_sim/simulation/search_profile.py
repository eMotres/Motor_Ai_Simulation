"""Explicit candidate-only static search scope and magnet-card diagnostic."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import math

_SEARCH = ContextVar("fast2d_magnetostatic_search", default=False)


@contextmanager
def search_scope(enabled: bool):
    """Keep the search physics choice local to one candidate evaluation."""
    token = _SEARCH.set(enabled is True)
    try:
        yield
    finally:
        _SEARCH.reset(token)


def search_enabled() -> bool:
    return _SEARCH.get() is True


def static_card_screen(magnets, h_worst, temperature_c):
    """Report each element's lowest H against its assigned card knee.

    A static field has no proven bound on the coupled-field working point.
    Consequently this diagnostic never certifies or rejects a candidate.
    """
    if temperature_c is None or not math.isfinite(float(temperature_c)):
        raise ValueError("assigned magnet card has no known run temperature")
    points = []
    for magnet in magnets:
        knee = float(magnet["knee_shown"])
        for index in magnet["idx"]:
            h = float(h_worst[int(index)])
            if not all(math.isfinite(v) for v in (h, knee)):
                raise ValueError("static magnet screen has a nonfinite working point or knee")
            points.append({"element": int(index), "magnet_tag": int(magnet["tag"]),
                           "worst_H_Apm": h, "knee_H_Apm": knee,
                           "margin_Apm": h - knee})
    if not points:
        raise ValueError("static magnet screen has no assigned magnet elements")
    worst = min(points, key=lambda point: point["margin_Apm"])
    return {"status": "needs_full_validation", "reject_candidate": False,
            "basis": "pristine magnetostatic fields; no coupled eddy or Br ratchet",
            "positions_checked": 8, "magnet_temp_c": float(temperature_c),
            "below_static_knee_count": sum(p["margin_Apm"] < 0 for p in points),
            "min_margin_Apm": worst["margin_Apm"],
            "worst_element": worst, "per_element": points}
