"""Every requirement of a project's specification beside the value computed for a motor: met, not met, and by how much.

The rules are those of the report's requirements table (``report_customer``): the same reading of the specification, the same duty for a
requirement, the same tolerances and limits.  The values are the ones the project page shows for the duty (``comparison``).

Nothing is guessed.  A value nobody computed is ``not_computed``, a requirement the customer left open is a plain figure without a verdict
(``open``), and a figure of the bare active part is never called "met" where the requirement is about the complete motor.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Mapping, Optional, Sequence

from motor_ai_sim import report_customer as RC
from motor_ai_sim.development import models as M

MET, NOT_MET, NOT_COMPUTED, OPEN = "met", "not_met", "not_computed", "open"
GROUPS = ("points", "supply", "thermal")

_num = RC._num


def _value(draft: Mapping[str, Any], field: str) -> Any:
    fields = draft.get("fields") if isinstance(draft.get("fields"), Mapping) else {}
    return M._active_value(fields, field)


def _part(draft: Mapping[str, Any], field: str, key: str) -> Optional[float]:
    v = _value(draft, field)
    return _num(v.get(key)) if isinstance(v, Mapping) else None


def _row(rid: str, group: str, kind: str, op: str, want: Optional[float], unit: str, **vars_: Any) -> Dict[str, Any]:
    return {"id": rid, "group": group, "kind": kind, "op": op, "required": want, "unit": unit,
            "vars": {k: v for k, v in vars_.items() if v is not None}}


def _points(draft: Mapping[str, Any]) -> List[Dict[str, Any]]:
    out = []
    for i, p in enumerate(M.key_points_effective(dict(draft))):
        t, n = _num(p.get("torque_Nm")), _num(p.get("speed_rpm"))
        if t is None or n is None:
            continue
        dur = p.get("duration_s")
        out.append({"id": str(p.get("row_id") or i), "name": str(p.get("name") or "").strip(), "torque": abs(t), "rpm": n,
                    "continuous": dur == M.CONTINUOUS, "seconds": None if dur == M.CONTINUOUS else _num(dur)})
    return out


def requirements(draft: Optional[Mapping[str, Any]], source: str = "") -> Dict[str, Any]:
    """``{"source", "rows"}``: the requirements of one specification draft, in the order of the page.  No rows: nothing is stated."""
    draft = dict(draft or {})
    req = RC.requirements_from_draft(draft, source)
    points = _points(draft)
    rows: List[Dict[str, Any]] = []
    if not points and not any(k in req for k in ("battery", "overspeed_rpm")):
        return {"source": source, "rows": []}
    for p in points:
        rows.append(_row("torque:" + p["id"], "points", "torque", "ge", p["torque"], "N·m", point=p["name"], rpm=p["rpm"]))
    ov = _num(req.get("overspeed_rpm"))
    if ov is not None:
        rows.append(_row("max_speed", "points", "max_speed", "ge", ov, "rpm"))
    if points:
        rows.append(_row("efficiency", "points", "efficiency", "ge", _num(_value(draft, "1_7")), "%"))
        rows.append(_row("ripple", "points", "ripple", "le", _part(draft, "1_8", "torque_ripple_pct_pkpk"), "%"))
    cog = _part(draft, "1_8", "cogging_torque_Nm")
    if cog is not None:
        rows.append(_row("cogging", "points", "cogging", "le", cog, "N·m"))
    batt = req.get("battery") if isinstance(req.get("battery"), Mapping) else {}
    if _num(batt.get("v_min")) is not None:
        rows.append(_row("line_voltage", "supply", "line_voltage", "lt", _num(batt.get("v_min")), "V"))
    for key, kind in (("continuous_Arms", "current_cont"), ("peak_Arms", "current_peak")):
        amps = _part(draft, "2_6", key)
        if amps is not None:
            rows.append(_row(kind, "supply", kind, "le", amps, "A"))
    for p in points:
        if p["continuous"]:
            rows.append(_row("held:" + p["id"], "thermal", "held_cont", "ge", p["torque"], "N·m", point=p["name"], rpm=p["rpm"]))
        elif p["seconds"] is not None:
            rows.append(_row("held:" + p["id"], "thermal", "held_time", "ge", p["seconds"], "s", point=p["name"], rpm=p["rpm"]))
    amb = _num(req.get("ambient_max_c"))
    if amb is not None:
        rows.append(_row("ambient", "thermal", "ambient_" + str(req.get("thermal_medium") or "air"), "ge", amb, "°C"))
    if ov is not None:
        rows.append(_row("overspeed", "thermal", "overspeed", "ge", _sf_accept(), "", rpm=ov))
    for field, key, kind, unit in (("4_1", "outer_diameter_mm", "diameter", "mm"), ("4_1", "length_mm", "length", "mm"),
                                   ("4_2", "active_mass_kg", "mass_active", "kg"), ("4_2", "complete_mass_kg", "mass_complete", "kg")):
        want = _part(draft, field, key)
        if want is not None:
            rows.append(_row(kind, "thermal", kind, "le", want, unit))
    if points:                                       # the specification has no field for it: the figure is shown, not judged (owner 2026-12-26)
        rows.append(_row("power_mass", "thermal", "power_mass", "ge", None, "kW/kg"))
    # the torque and speed a row belongs to travel with it: the judge looks the duty up by them
    by_id = {p["id"]: p for p in points}
    for r in rows:
        p = by_id.get(r["id"].split(":", 1)[1]) if ":" in r["id"] else None
        if p:
            r["_point"] = p
    return {"source": source, "rows": rows, "_points": points}


def _sf_accept() -> float:
    from motor_ai_sim.report import SF_ACCEPT
    return float(SF_ACCEPT)


# ---------------------------------------------------------------------------
# one motor against the rows
# ---------------------------------------------------------------------------

def _cell(state: str, value: Optional[float] = None, *, delta: Optional[float] = None, delta_unit: str = "%", **more: Any) -> Dict[str, Any]:
    out: Dict[str, Any] = {"state": state}
    if value is not None:
        out["value"] = value
    if delta is not None:
        out["delta"], out["delta_unit"] = delta, delta_unit
    out.update({k: v for k, v in more.items() if v is not None})
    return out


def _judge(row: Mapping[str, Any], got: Optional[float], *, absolute: bool = False, **more: Any) -> Dict[str, Any]:
    want = _num(row.get("required"))
    if got is None:
        return _cell(NOT_COMPUTED, **more)
    if want is None:
        return _cell(OPEN, got, **more)
    if row["op"] == "ge":
        ok = got >= want * (1.0 - RC.TORQUE_TOL_REL)
    else:
        ok = got < want if row["op"] == "lt" else got <= want
    delta = (got - want) if absolute else ((got - want) / want * 100.0 if want else None)
    return _cell(MET if ok else NOT_MET, got, delta=delta, delta_unit="abs" if absolute else "%", **more)


def _torque(pt: Mapping[str, Any]) -> Optional[float]:
    t = _num((pt.get("comparison") or {}).get("torque_nm"))
    # a motor whose shaft is driven delivers a negative torque and meets no positive requirement; a generator is judged by magnitude
    return abs(t) if t is not None and str((pt.get("operating_point") or {}).get("mode") or "").startswith("gen") else t


def _rpm(pt: Mapping[str, Any]) -> Optional[float]:
    return _num((pt.get("comparison") or {}).get("rpm")) or _num((pt.get("operating_point") or {}).get("rpm"))


def _at(points: Sequence[Mapping[str, Any]], want: Mapping[str, Any]) -> Optional[Mapping[str, Any]]:
    """The duty solved at the speed of the requirement whose torque is nearest to it (``report_customer.match_duty``)."""
    at = [p for p in points if RC._close(_rpm(p), want["rpm"]) and _torque(p) is not None]
    return min(at, key=lambda p: abs(_torque(p) - want["torque"])) if at else None


def judge(spec: Mapping[str, Any], motor: Mapping[str, Any]) -> Dict[str, Any]:
    """``{"cells": {row id: cell}, "met", "not_met", "not_computed", "mass_kg", "diameter_mm", "stack_mm"}`` of one motor.

    ``motor``: ``points`` (the page's own result rows, each with ``stored`` = the duty's stored records, ``steps`` and
    ``mass_active_kg`` of its run), ``diameter_mm``,
    ``stack_mm``, ``winding_c`` and ``winding_peak_c`` (the limits the report judges at)."""
    pts = [p for p in motor.get("points") or [] if isinstance(p, Mapping)]
    wanted = list(spec.get("_points") or [])
    cells: Dict[str, Dict[str, Any]] = {}
    for row in spec.get("rows") or []:
        cells[row["id"]] = _one(row, pts, wanted, motor)
    asked = {r["id"] for r in spec.get("rows") or [] if r.get("required") is not None}       # a row without a requirement is no open question
    count = {s: sum(1 for k, c in cells.items() if k in asked and c["state"] == s) for s in (MET, NOT_MET, NOT_COMPUTED)}
    return {"cells": cells, **count, "mass_kg": _mass(pts, True) or _mass(pts, False), "diameter_mm": _num(motor.get("diameter_mm")), "stack_mm": _num(motor.get("stack_mm"))}


def _mass(pts: Sequence[Mapping[str, Any]], full: bool) -> Optional[float]:
    """The mass of the complete motor (every part of its CAD list weighed), or of the active part."""
    if full:
        vals = [_num(c.get("mass_kg")) for c in (p.get("comparison") or {} for p in pts) if c.get("mass_partial") is False]
    else:
        vals = [_num(p.get("mass_active_kg")) or (_num(c.get("mass_kg")) if c.get("mass_partial") else None)
                for p, c in ((p, p.get("comparison") or {}) for p in pts)]
    vals = [v for v in vals if v is not None]
    return max(vals) if vals else None


def _one(row: Mapping[str, Any], pts: Sequence[Mapping[str, Any]], wanted: Sequence[Mapping[str, Any]], motor: Mapping[str, Any]) -> Dict[str, Any]:
    kind, want = row["kind"], row.get("_point")
    pt = _at(pts, want) if want else None
    duty = str(pt.get("duty")) if pt else None
    if kind == "torque":
        return _judge(row, _torque(pt) if pt else None, duty=duty)
    if kind == "max_speed":
        top = max(((_rpm(p), str(p.get("duty"))) for p in pts if p.get("has_result") and _rpm(p) is not None), default=(None, None))
        # no computed point as fast as that says nothing about the motor: it was not computed there
        if top[0] is None or top[0] < _num(row["required"]) - max(RC.RPM_ABS_TOL, RC.RPM_REL_TOL * _num(row["required"])):
            return _cell(NOT_COMPUTED, reason="speed_not_computed")
        return _cell(MET, top[0], duty=top[1])
    if kind == "efficiency":
        found = [(e, str(p.get("duty"))) for w in wanted if w["torque"] > 0 for p in (_at(pts, w),) if p
                 for e in (_num((p.get("comparison") or {}).get("efficiency_pct")),) if e is not None]
        low = min(found, default=(None, None))
        return _judge(row, low[0], absolute=True, duty=low[1])
    if kind == "ripple":
        cont = _continuous(wanted)
        p = _at(pts, cont) if cont else None
        got = _num((p.get("comparison") or {}).get("ripple_pct")) if p else None
        steps = _num(p.get("steps")) if p else None
        return _judge(row, got, absolute=True, duty=str(p.get("duty")) if p else None,
                      note="ripple_not_final" if got is not None and steps is not None and steps < 96 else None)
    if kind == "power_mass":
        return _power_mass(pts, wanted)
    if kind == "cogging":
        vals = [_num((p.get("comparison") or {}).get("cogging_pkpk_nm")) for p in pts if not (p.get("comparison") or {}).get("cogging_stale")]
        return _judge(row, next((v for v in vals if v is not None), None))
    if kind == "line_voltage":
        top = max(((v, str(p.get("duty"))) for p in pts for v in (_num((p.get("comparison") or {}).get("v_line_peak_v")),) if v is not None),
                  default=(None, None))
        return _judge(row, top[0], duty=top[1])
    if kind in ("current_cont", "current_peak"):
        group = [w for w in wanted if w["continuous"] == (kind == "current_cont")]
        found = [(i, str(p.get("duty"))) for w in group for p in (_at(pts, w),) if p
                 for i in (_num((p.get("operating_point") or {}).get("current_arms")),) if i is not None]
        top = max(found, default=(None, None))
        return _judge(row, top[0], duty=top[1])
    if kind == "held_cont":
        blk = RC._s1_block({"res": pt.get("stored") or {}}) if pt else None
        if not blk:
            return _cell(NOT_COMPUTED, duty=duty)
        lim, own = _num((blk.get("limits_c") or {}).get("winding")), _num(motor.get("winding_c"))
        t, _basis = RC._s1_torque(blk, want["rpm"])
        if t is None or (own is not None and not RC._same_limit(lim, own)):
            return _cell(NOT_COMPUTED, duty=duty, reason=None if t is None else "other_limit")
        return _judge(row, t, duty=duty, limit_c=lim)
    if kind == "held_time":
        t, lim, src = RC._s2_time({"res": pt.get("stored") or {}}) if pt else (None, None, "")
        own = _num(motor.get("winding_peak_c")) or _num(motor.get("winding_c"))
        if t is None or (own is not None and not RC._same_limit(lim, own)):
            return _cell(NOT_COMPUTED, duty=duty, reason=None if t is None else "other_limit")
        return _judge(row, t, duty=duty, limit_c=lim, note="preliminary" if "preliminary estimate" in src else None)
    if kind.startswith("ambient_"):
        maps = [(p.get("stored") or {}).get("thermal") for p in pts]
        got = RC.medium_temperatures({"thermal_medium": kind[len("ambient_"):]}, maps)
        if not got:
            return _cell(NOT_COMPUTED, reason="coolant_not_stated" if kind != "ambient_air" and any(maps) else None)
        return _cell(MET if min(got) >= _num(row["required"]) - 0.5 else NOT_MET, min(got), delta=min(got) - _num(row["required"]), delta_unit="abs")
    if kind == "overspeed":
        cols = [{"res": p.get("stored") or {}} for p in pts]
        _words, sf = RC.overspeed_cell(cols, _num(row["vars"].get("rpm")))
        return _judge(row, sf, absolute=True, note="no_friction" if sf is not None and "friction" in _words else None)
    if kind == "diameter":
        return _active_part(row, _num(motor.get("diameter_mm")))
    if kind == "length":
        return _active_part(row, _num(motor.get("stack_mm")))
    if kind == "mass_active":
        return _judge(row, _mass(pts, False))
    if kind == "mass_complete":
        full = _mass(pts, True)
        return _judge(row, full) if full is not None else _active_part(row, _mass(pts, False))
    return _cell(NOT_COMPUTED)


def _power_mass(pts: Sequence[Mapping[str, Any]], wanted: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """Power per mass at the continuous point and at the highest of the others, on ONE mass: the complete motor's when it is known, else
    the active part's, and then the cell says so.  The figures are those of the duty table (power and mass of the duty)."""
    cont = _continuous(wanted)
    peak = max((w for w in wanted if w is not cont and not w["continuous"]), key=lambda w: w["torque"], default=None)
    got = [_at(pts, w) if w else None for w in (cont, peak)]
    comp = [(p.get("comparison") or {}) if p else {} for p in got]
    full = _mass(pts, True)
    out = []
    for c in comp:
        w, kg = _num(c.get("power_w")), full or _num(c.get("mass_kg"))
        out.append(abs(w) / kg / 1000.0 if w is not None and kg else None)
    if out == [None, None]:
        return _cell(NOT_COMPUTED)
    cell = _cell(OPEN, note=None if full else "active_part_only")
    cell["value"], cell["value2"] = out
    return cell


def _continuous(wanted: Sequence[Mapping[str, Any]]) -> Optional[Mapping[str, Any]]:
    return max((w for w in wanted if w["continuous"]), key=lambda w: w["torque"], default=None) or _longest(wanted)


def _longest(wanted: Sequence[Mapping[str, Any]]) -> Optional[Mapping[str, Any]]:
    timed = [w for w in wanted if w["seconds"] is not None]
    return max(timed, key=lambda w: w["seconds"]) if timed else None


def _active_part(row: Mapping[str, Any], got: Optional[float]) -> Dict[str, Any]:
    """The requirement is about the complete motor, the figure is the active part's: too large already is "not met"; smaller proves nothing yet."""
    if got is None:
        return _cell(NOT_COMPUTED)
    want = _num(row["required"])
    if got > want:
        return _cell(NOT_MET, got, delta=(got - want) / want * 100.0 if want else None, note="active_part")
    return _cell(OPEN, got, note="active_part")


def rank(check: Mapping[str, Any]) -> tuple:
    """The best motor first: the most requirements met, then the fewest not met, then the lightest.  A motor nobody computed yet has
    nothing "not met" either, so that count alone would put it first."""
    m = check.get("mass_kg")
    return (-(check.get(MET) or 0), check.get(NOT_MET) or 0, m if isinstance(m, (int, float)) and math.isfinite(m) else math.inf)


def public(spec: Mapping[str, Any]) -> Dict[str, Any]:
    """The rows without the judge's own keys."""
    return {"source": spec.get("source") or "", "rows": [{k: v for k, v in r.items() if not k.startswith("_")} for r in spec.get("rows") or []]}
