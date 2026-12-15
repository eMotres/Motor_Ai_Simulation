"""The BUILT conductor of a configuration (owner 2026-12-15, through the coordinator): a motor computed with a rectangular conductor may
be built with round wire of the SAME copper area, and what the site, the designation and the factory papers show is what is built.

``built_conductor: {shape: round, diameter_mm: 0.50, set_by, set_at, history: [...]}`` in the configuration document.  It is a LABEL
only: the stored model (``wire_width`` x ``wire_height``), every result, every build signature and every fingerprint are untouched (the
key is outside the geometry, the winding and the materials those read).  It is accepted only when the modelled conductor is
rectangular (width != height) and the round wire's copper area equals the modelled one within :data:`AREA_TOL`; a marker that no longer
matches (the modelled wire changed after it was set) is not applied and reads as ``invalid`` - never silently shown.

Where it shows: the designation (``...R...`` instead of ``...F...``, ``motor_designation.display_designation``), the production motor
specification (a round-wire diameter row instead of width and height), the motor test sheet and the catalog row, each with the line
"computed with an equal-area rectangular conductor a x b mm"."""
from __future__ import annotations

import math
from typing import Any, Dict, Mapping, Optional, Tuple

KEY = "built_conductor"
SHAPES = ("round",)
AREA_TOL = 0.01


def _num(v: Any) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) and x > 0 else None


def modelled(geo: Mapping[str, Any]) -> Optional[Tuple[float, float]]:
    """(width, height) of the modelled conductor in mm, or None when not stated."""
    w, h = _num((geo or {}).get("wire_width")), _num((geo or {}).get("wire_height"))
    return (w, h) if w and h else None


def round_area(d: float) -> float:
    return math.pi * d * d / 4.0


def check(shape: Any, diameter: Any, geo: Mapping[str, Any]) -> Dict[str, Any]:
    """``{shape, diameter_mm}`` when it is allowed for this geometry, else ``ValueError`` in words."""
    if str(shape or "") not in SHAPES:
        raise ValueError("shape: %s" % " | ".join(SHAPES))
    d = _num(diameter)
    if d is None or d > 10.0:
        raise ValueError("diameter_mm: the bare diameter in mm (above 0, at most 10)")
    wh = modelled(geo)
    if wh is None:
        raise ValueError("the configuration states no modelled conductor (wire_width x wire_height)")
    w, h = wh
    if abs(w - h) < 1e-9:
        raise ValueError("the modelled conductor is already round (square in the model): nothing to mark")
    a_round, a_rect = round_area(d), w * h
    if abs(a_round - a_rect) > AREA_TOL * a_rect:
        raise ValueError("copper area: round %.4f mm2 vs modelled %g x %g = %.4f mm2 (%.1f %%); allowed within %g %%"
                         % (a_round, w, h, a_rect, 100.0 * (a_round - a_rect) / a_rect, AREA_TOL * 100))
    return {"shape": str(shape), "diameter_mm": round(d, 4)}


def read(cfg_doc: Mapping[str, Any], geo: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """The marker that APPLIES now: ``{shape, diameter_mm, model_w, model_h, valid: True}``; ``{valid: False, reason}`` for a stored
    marker that no longer matches the modelled conductor; None when there is none."""
    raw = (cfg_doc or {}).get(KEY)
    if not isinstance(raw, Mapping) or not raw.get("shape"):
        return None
    try:
        ok = check(raw.get("shape"), raw.get("diameter_mm"), geo)
    except ValueError as exc:
        return {"valid": False, "reason": str(exc)}
    w, h = modelled(geo)
    return {**ok, "model_w": w, "model_h": h, "valid": True}


def _mm(x: float) -> str:
    return ("%.3f" % x).rstrip("0").rstrip(".")


def note(marker: Mapping[str, Any]) -> Dict[str, str]:
    """The visible line beside every place that shows the built wire."""
    d, w, h = marker["diameter_mm"], marker["model_w"], marker["model_h"]
    return {"en": "Built with round wire Ø%s mm; computed with an equal-area rectangular conductor %s x %s mm"
                  % (_mm(d), _mm(w), _mm(h)),
            "zh": "实际使用圆线 Ø%s mm；按等截面积的矩形导体 %s x %s mm 计算" % (_mm(d), _mm(w), _mm(h))}
