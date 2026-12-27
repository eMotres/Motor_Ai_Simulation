"""What the flow calculation was held against, and whether an order lies inside of it.

Two tables.  ``AREA`` is the kind of flow: how fast, how narrow, how much of a vortex.  Outside of it the flow itself may be another one, so such an order is refused.  ``SHAPES`` and ``PATTERNS``
are the motors that were really calculated and looked at: another length, slot or number of poles is the same kind of flow, so it is calculated, but nobody has compared it before, and it is
called "not checked" before the order and beside every number of the result.

The solver has the same tables.  It refuses by its own, one per cent later, because it takes the viscosity of the air from another formula; here it is decided before anything is ordered, so
that the reason stands beside the settings.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Mapping, Optional

from .compared import AREA, OUTSIDE, PATTERNS, ROUNDING, SHAPES
from .compared import SLOWEST as SLOWEST_RPM

FIELD = {"clearance": "motor", "surface": "rpm", "air": "air_speed_ms", "reynolds": "rpm", "taylor": "rpm", "mach": "rpm"}
_WORDS = {"clearance": "clearance %s mm (checked %g to %g)", "surface": "rotor surface %s m/s (checked %g to %g)", "air": "air speed %s m/s (checked %g to %g)", "reynolds": "Reynolds number of the gap %s (checked %g to %g)",
          "taylor": "Taylor number of the gap %s (checked %g to %g)", "mach": "Mach number of the rotor surface %s (checked %g to %g)"}
_DIGITS = {"clearance": 2, "mach": 2, "opening": 1, "mouth": 1, "recess": 2}


def geometry(die: Mapping[str, Any], cfg: Mapping[str, Any]) -> Dict[str, Any]:
    """Dimensions of the configuration as the drawing engine takes them."""
    from motor_ai_sim.geometry.motor_geometry import merge_outer_notches, refresh_derived_geometry
    own = cfg.get("geometry_overrides") or {}
    return refresh_derived_geometry(merge_outer_notches({**(die.get("geometry") or {}), **own}, own))


def gap_air_c(today: Mapping[str, Any], inlet_c: float, is_open: bool) -> float:
    """Temperature that the properties of the air in the gap are taken at (the rule of the solver): between the surfaces of rotor and stator, with open ends nearer to the air that comes in."""
    got = {t.get("part"): t["mean_c"] if t.get("mean_c") is not None else t.get("max_c") for t in today.get("temperatures") or []}
    winding, magnet = got.get("winding"), got.get("magnet")
    stator = got.get("stator")
    if stator is None:
        stator = inlet_c + (60.0 if winding is None else 0.85 * (winding - inlet_c))
    magnet = inlet_c + 40.0 if magnet is None else magnet
    rotor = magnet if got.get("rotor") is None else got["rotor"]
    mid = 0.5 * (min(rotor, magnet) + stator)
    return 0.35 * inlet_c + 0.65 * mid if is_open else mid


def numbers(geo: Mapping[str, Any], settings: Mapping[str, Any], today: Mapping[str, Any]) -> Optional[Dict[str, float]]:
    """The quantities of ``AREA`` for one order; ``None`` = the stored motor does not say how wide its gap is."""
    from motor_ai_sim.simulation import cooling_models as cm
    try:
        r, bore = 1e-3 * float(geo["rotor_outer_radius"]), 1e-3 * float(geo["stator_inner_radius"])
    except (KeyError, TypeError, ValueError):
        return None
    if not 0.0 < r < bore:
        return None
    gap, omega, wash = bore - r, float(settings["rpm"]) * math.pi / 30.0, float(settings["air_speed_ms"])
    at = gap_air_c(today, float(settings["air_temp_c"]), wash > 0.0)
    nu, tip = cm.air_properties(at).nu, omega * r
    return {"clearance": 1e3 * gap, "surface": tip, "air": wash, "reynolds": tip * gap / nu, "taylor": omega ** 2 * 0.5 * (r + bore) * gap ** 3 / nu ** 2, "mach": math.hypot(tip, wash) / math.sqrt(1.4 * 287.05 * (at + 273.15))}


def _shown(key: str, value: float, low: float, high: float) -> str:
    """With as few digits as still lie outside of the table: 7.7 beside "8 to 54", not 8."""
    text = ""
    for n in range(_DIGITS.get(key, 0), 7):
        text = "%.*f" % (n, value)
        if not low <= float(text) <= high:
            break
    return text


def outside(have: Mapping[str, float], is_open: bool) -> List[Dict[str, Any]]:
    """``[{"key", "value", "low", "high", "shown"}]`` of what lies outside, ``shown`` = the value as text; empty = the order is inside."""
    return [{"key": k, "value": have[k], "low": lo, "high": hi, "shown": _shown(k, have[k], lo, hi)} for k, (lo, hi) in AREA["open" if is_open else "closed"].items() if not lo - 1e-6 <= have[k] <= hi + 1e-6]      # 12.0 - 11.75 mm is 0.2499999


def _count(v: Any) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def poles_in_flow(slots: int, poles: int, is_open: bool) -> int:
    """The rule of the solver: two slots (all, with an odd number of them) and as many whole poles as come nearest; a closed gap keeps the true ones."""
    if not is_open:
        return poles
    parts = slots // 2 if slots % 2 == 0 else slots
    return parts * max(1, round(poles / parts))


def not_compared(shape: Mapping[str, Any], is_open: bool) -> List[Dict[str, Any]]:
    """What of this motor nobody has calculated and looked at before; empty = nothing.  ``shape``: lengths in clearances (``mouth`` may be two of them) and ``slots``, ``poles``,
    ``poles_in_flow``, of a whole motor also ``around``; what it does not say is not judged here.  ``[{"key", "value", "low", "high", "shown"}]`` and ``[{"key": "pattern", "slots", "poles", "flow", "checked"}]``."""
    kind, out = "open" if is_open else "closed", []
    for k, (lo, hi) in {**SHAPES[kind], **{k: v for k, v in OUTSIDE.items() if k in shape}}.items():
        have = [v for v in (_count(x) for x in (shape.get(k) if isinstance(shape.get(k), (list, tuple)) else [shape.get(k)])) if v is not None]
        bad = [v for v in have if not (1.0 - ROUNDING) * lo <= v <= (1.0 + ROUNDING) * hi]
        if bad:
            v = max(bad, key=lambda x: max(lo - x, x - hi))
            out.append({"key": k, "value": v, "low": lo, "high": hi, "shown": _shown(k, v, lo, hi)})
    slots, poles, flow = (_count(shape.get(k)) for k in ("slots", "poles", "poles_in_flow"))
    if None not in (slots, poles, flow) and PATTERNS[kind].get((int(slots), int(poles))) != flow:
        out.append({"key": "pattern", "slots": int(slots), "poles": int(poles), "flow": int(flow), "checked": sorted([a, b] for a, b in PATTERNS[kind])})
    return out


def stored_shape(geo: Mapping[str, Any], is_open: bool) -> Dict[str, Any]:
    """As much of ``not_compared`` as the stored numbers of a motor say; its slot openings and recesses are measured on the drawing, by the solver."""
    try:
        gap, slots, poles = float(geo["stator_inner_radius"]) - float(geo["rotor_outer_radius"]), int(geo["num_slots"]), int(geo["num_poles"])
        return {"stack": float(geo["motor_length"]) / gap, "slots": slots, "poles": poles, "poles_in_flow": poles_in_flow(slots, poles, is_open)}
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return {}


def hints(die: Mapping[str, Any], cfg: Mapping[str, Any], settings: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """What the person who orders should know beforehand: ``[{"code", ...}]``.  None of it forbids the order."""
    is_open = settings["air_speed_ms"] > 0
    shape = stored_shape(geometry(die, cfg), is_open)
    out, new = [], not_compared(shape, is_open)
    if new:
        out.append({"code": "not_compared", "parts": new})
    if shape and shape["poles_in_flow"] != shape["poles"] and not any(p["key"] == "pattern" for p in new):
        out.append({"code": "poles", "poles": shape["poles"], "flow": shape["poles_in_flow"]})
    if settings.get("coupled") and settings.get("fineness") == "coarse":
        out.append({"code": "preview"})
    return [*out, {"code": "shape_later"}]                   # what is measured on the drawing (see ``stored_shape``) nobody knows yet


def problems(die: Mapping[str, Any], cfg: Mapping[str, Any], settings: Mapping[str, Any], today: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """Why this order is not calculated, in one line; empty = it is.  The settings are numbers inside of their own limits already."""
    from .settings import problem
    if settings["rpm"] < SLOWEST_RPM:
        return [problem("rpm", "standing", "the rotor has to turn: the checked cases begin at %g rpm" % SLOWEST_RPM, low=SLOWEST_RPM)]
    geo = geometry(die, cfg)
    if float(geo.get("sleeve_thickness") or 0.0) > 0.0:
        return [problem("motor", "sleeve", "a rotor with a sleeve is not calculated yet: none of the checked cases has one")]
    have, is_open = numbers(geo, settings, today), settings["air_speed_ms"] > 0
    if have is None:
        return [problem("motor", "no_gap", "the stored motor does not say how wide its air gap is")]
    out = outside(have, is_open)
    return [problem(FIELD[out[0]["key"]], "area", "not calculated, outside of the checked cases: " + "; ".join(_WORDS[p["key"]] % (p["shown"], p["low"], p["high"]) for p in out), parts=out)] if out else []
