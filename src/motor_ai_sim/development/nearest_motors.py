"""The motors of the catalog nearest to a project's specification: the ones that fit, the lightest first, then the ones that nearly fit,
the closest first, each with what is missing (the Link motor dialog, staff only).

Saved results only, nothing is computed.  One row per motor: its duty that comes closest to the asked values.  A value nobody computed is
named as such and never counts as a fit.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Mapping, Optional, Sequence

from motor_ai_sim import report_customer as RC
from motor_ai_sim.development import requirement_check as RQ

#: a motor further away than this on one value is not "nearly", unless fewer than NEARLY_MIN are closer
NEARLY_PCT, NEARLY_MIN = 50.0, 4
#: the cooling modes of a stored thermal result that answer a cooling medium of the specification
COOLING = {"air": ("air", "robotics"), "liquid": ("liquid",)}
LIMITS = ("torque_nm", "speed_rpm", "voltage_v", "diameter_mm", "length_mm", "mass_kg")

_num = RQ._num


def asked_from(spec: Mapping[str, Any], cooling: Optional[str]) -> Dict[str, Any]:
    """The values the dialog opens with, from the requirements of the specification (``requirement_check.requirements``)."""
    want = {r["kind"]: _num(r.get("required")) for r in spec.get("rows") or []}
    point = RQ._continuous(spec.get("_points") or []) or max(spec.get("_points") or [], key=lambda p: p["torque"], default=None)
    return {"torque_nm": point["torque"] if point else None, "speed_rpm": point["rpm"] if point else None,
            "continuous": bool(point and point["continuous"]),
            "voltage_v": want.get("line_voltage"), "diameter_mm": want.get("diameter"), "length_mm": want.get("length"),
            "mass_kg": want.get("mass_complete") or want.get("mass_active"), "cooling": cooling if cooling in COOLING else None}


def _against(asked: Mapping[str, Any], motor: Mapping[str, Any], point: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """One saved duty against the asked values; None for a duty without a computed torque and speed, or one that brakes the shaft."""
    comp = point.get("comparison") or {}
    torque, rpm = RQ._torque(point), RQ._rpm(point)
    if torque is None or rpm is None or torque <= 0:
        return None
    kg = _num(comp.get("mass_kg"))
    power = _num(comp.get("power_w"))
    row = {"duty": str(point.get("duty") or ""), "torque_nm": torque, "speed_rpm": rpm, "power_w": abs(power) if power is not None else None,
           "efficiency_pct": _num(comp.get("efficiency_pct")), "ripple_pct": _num(comp.get("ripple_pct")),
           "ripple_final": (_num(point.get("steps")) or 96) >= 96, "voltage_v": _num(comp.get("v_line_peak_v")),
           "diameter_mm": _num(motor.get("diameter_mm")), "length_mm": _num(motor.get("stack_mm")), "mass_kg": kg,
           "mass_active_only": kg is not None and comp.get("mass_partial") is not False,
           "kw_per_kg": abs(power) / kg / 1000.0 if power is not None and kg else None, "cooling": point.get("cooling")}
    missing: List[Dict[str, Any]] = []
    for key in LIMITS:
        need, have = _num(asked.get(key)), row[key]
        if need is None or need <= 0:
            continue
        if have is None:
            missing.append({"what": key, "unknown": True})
            continue
        off = (have - need) / need * 100.0
        if key == "torque_nm":
            row["torque_margin_pct"] = off
            bad = have < need * (1.0 - RC.TORQUE_TOL_REL)
        elif key == "speed_rpm":
            bad = have < need and not RC._close(have, need)
        else:                                                   # the battery voltage is a limit the line voltage has to stay below
            bad = have >= need if key == "voltage_v" else have > need
        if bad:
            missing.append({"what": key, "off_pct": off})
    if asked.get("cooling") in COOLING and row["cooling"] not in COOLING[asked["cooling"]]:
        missing.append({"what": "cooling", "unknown": True} if not row["cooling"] else {"what": "cooling", "is": row["cooling"]})
    if asked.get("continuous"):
        if point.get("short_time_s"):
            missing.append({"what": "short_time", "seconds": point["short_time_s"]})
        elif not point.get("lasts"):
            missing.append({"what": "short_time", "unknown": True})
    return {**row, "missing": missing}


def _candidates(asked: Mapping[str, Any], points: Sequence[Mapping[str, Any]]) -> List[Mapping[str, Any]]:
    """The duties that may answer: for a continuous requirement the ones shown to last, else the rated one.  The peak of a motor nobody
    computed the heating of never stands for its continuous torque."""
    if not asked.get("continuous"):
        return list(points)
    return [p for p in points if p.get("lasts")] or [p for p in points if p.get("rated")] or list(points)


def _distance(row: Mapping[str, Any]) -> tuple:
    """How far a row is from the asked values: another cooling or a point that does not last is a different motor, so it comes after every
    difference in per cent; then the largest difference, then the values nobody computed, then the mass: complete motors first, the bare
    active part of a motor is not lighter than another motor's whole."""
    miss = row["missing"]
    other = sum(1 for m in miss if "is" in m or "seconds" in m)
    worst = max((abs(m["off_pct"]) for m in miss if "off_pct" in m), default=0.0)
    kg = row.get("mass_kg")
    return other, round(worst, 6), sum(1 for m in miss if m.get("unknown")), bool(row.get("mass_active_only")), kg if kg is not None else math.inf


def nearest(asked: Mapping[str, Any], motors: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """``{"fits", "nearly"}``.  ``motors``: ``diameter_mm``, ``stack_mm``, ``points`` (result rows of the project page, each with ``steps``,
    ``cooling``, ``lasts``, ``short_time_s`` and ``rated``), every other key is carried into the row."""
    rows = []
    for m in motors:
        found = [r for r in (_against(asked, m, p) for p in _candidates(asked, m.get("points") or [])) if r]
        if found:
            rows.append({**{k: v for k, v in m.items() if k not in ("points", "stack_mm")}, **min(found, key=_distance)})
    rows.sort(key=_distance)
    fits, rest = [r for r in rows if not r["missing"]], [r for r in rows if r["missing"]]
    near = [r for r in rest if _distance(r)[0] == 0 and _distance(r)[1] <= NEARLY_PCT]
    return {"fits": fits, "nearly": near if len(near) >= NEARLY_MIN else rest[:NEARLY_MIN]}
