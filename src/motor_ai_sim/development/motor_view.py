"""Read-only view of what is STORED for a motor: one display system for every entry (owner 2026-10-26).

A motor opened from the Motors tab and a project motor opened from Development are the same motor and show the
same view.  When the motor has no full passport, Configure opens in a POINTS-LIMITED mode that shows only what the
stores keep per computed duty point:

* electromagnetic numbers (the duty's saved block, the kernel run's own numbers),
* thermal results (the settled temperatures, the S1 limit, the S2 times) - ``duty_results``,
* mechanical results (safety factor per part, the retention verdict, the largest displacement, the proof speed) -
  ``duty_results``,
* the field maps (|B|, loss density, demag, temperature, stress) - ``duty_fields``.

Everything here is a READ: nothing is solved, nothing is written, a missing kind is reported as missing (never as
zero), and every block names where it came from (``provenance``: when it was computed, which solver commit and app
version made it, the mesh).  Access is the caller's - the routes that serve these functions apply the ordinary motor
gate (and, for a project motor, the project membership gate) before anything is read.

Pure functions over the stores; no FastAPI imports, so the tests drive them directly.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

from motor_ai_sim import friction_note

#: Field kinds the viewer can draw (``duty_fields.KINDS`` minus ``modes``, which has its own gallery elsewhere).
FIELD_KINDS = ("em", "thermal", "rotor_stress")

#: Views each field kind offers, in menu order, when the arrays for them are stored.
EM_VIEWS = (("Bmag", "b_mag_per_tri"), ("Loss", "loss_dens_per_tri"), ("Demag", "demag_coef_per_tri"),
            ("Az", "a_z_per_node"))
THERMAL_VIEWS = (("temp", "temperature_per_node"), ("flux", "heat_flux_per_tri"))
MECH_VIEWS = (("disp", "u_mag_per_node"), ("vm", "vm_per_tri"), ("s1", "s_p1_per_tri"), ("sf", "sf_per_tri"))


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

def _num(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(float(value)) else None


def plain(value: Any, depth: int = 3) -> Any:
    """A JSON-safe copy keeping only finite numbers, booleans, short strings, small lists and nested dicts.

    The stored rows are allow-listed when they are written, and this is the second belt: nothing that is not plain
    data (and nothing deeper than ``depth``) leaves the server through the viewer.
    """
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(float(value)) else None
    if isinstance(value, str):
        return value[:300]
    if depth <= 0:
        return None
    if isinstance(value, dict):
        out = {}
        for k, v in list(value.items())[:80]:
            p = plain(v, depth - 1)
            if p is not None:
                out[str(k)[:60]] = p
        return out
    if isinstance(value, (list, tuple)):
        items = [plain(v, depth - 1) for v in list(value)[:60]]
        return [v for v in items if v is not None]
    return None


def _pick(src: Any, keys) -> Dict[str, Any]:
    if not isinstance(src, dict):
        return {}
    return {k: plain(src[k]) for k in keys if src.get(k) is not None and plain(src[k]) is not None}


def provenance(row: Any, field_meta: Any = None) -> Dict[str, Any]:
    """Where a stored block came from: when, which solver, which mesh.  Missing parts stay absent (never guessed)."""
    row = row if isinstance(row, dict) else {}
    fm = field_meta if isinstance(field_meta, dict) else {}
    solver = row.get("solver") if isinstance(row.get("solver"), dict) else (
        fm.get("solver") if isinstance(fm.get("solver"), dict) else {})
    mesh = row.get("mesh") if isinstance(row.get("mesh"), dict) else {}
    point = row.get("point") if isinstance(row.get("point"), dict) else {}
    out = {
        "computed_at": row.get("computed_at") or fm.get("computed_at"),
        "recorded_at": row.get("recorded_at") or fm.get("saved_at"),
        "code_version": solver.get("code_version"),
        "app_version": solver.get("version"),
        "image": solver.get("image"),
        "geometry_fingerprint": row.get("geometry_fingerprint") or fm.get("geometry_fingerprint"),
        "mesh_size_mm": _num(mesh.get("mesh_size_mm")) if _num(mesh.get("mesh_size_mm")) is not None
        else _num(point.get("mesh_size_mm")),
        "n_triangles": mesh.get("n_triangles") if isinstance(mesh.get("n_triangles"), (int, float))
        else fm.get("n_triangles"),
        "element_order": mesh.get("element_order") if mesh.get("element_order") is not None else point.get("order"),
    }
    return {k: plain(v) for k, v in out.items() if v is not None}


# ---------------------------------------------------------------------------
# thermal / mechanical blocks (from duty_results rows)
# ---------------------------------------------------------------------------

#: The solver change after which a stored rotor-stress answer is trusted: #422 (commit 5249508a) repaired the stalled
#: unilateral contact, so an answer computed before it was made by a superseded solver.
CONTACT_REPAIR_COMMIT = "5249508a"
CONTACT_REPAIR_AT = "2026-10-25T21:50:12+00:00"


def _when(row: Any):
    """When a stored row was computed (aware datetime; a naive stamp is read as UTC), or ``None``."""
    from datetime import datetime, timezone
    if not isinstance(row, dict):
        return None
    for key in ("computed_at", "recorded_at"):
        raw = row.get(key)
        if isinstance(raw, str) and raw:
            try:
                d = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            except ValueError:
                continue
            return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    return None


def solver_status(row: Any) -> str:
    """``current`` | ``superseded`` | ``unknown``: was this row made after the contact repair (#422)?

    A row carrying a solver stamp was written by a build that has the repair (the stamps came later). An unstamped row
    is judged by its date; with no date it is ``unknown`` - never presented as current.
    """
    from datetime import datetime
    if isinstance(row, dict) and isinstance(row.get("solver"), dict) and row["solver"].get("code_version"):
        return "current"
    when = _when(row)
    if when is None:
        return "unknown"
    return "superseded" if when < datetime.fromisoformat(CONTACT_REPAIR_AT) else "current"


def _is_limit_search(cp: Dict[str, Any]) -> bool:
    """A coupled row that answers 'where does this part reach its limit' (S1 search), not 'what does this duty settle at'."""
    from motor_ai_sim.duty_results import is_limit_search
    return is_limit_search(cp)


def limit_run_is_steady(row: Any) -> bool:
    """A run to the limits (``solve_to`` limits / continuous) that ended INSIDE every limit: its state is a steady one.

    Only a run that actually reached a limit (``mode`` ``limited``, or ``time_to_limit.within_limits`` false) is a limit
    state; a within-limits run settled (``reported_state`` steady) and its temperatures are the point's own.
    """
    if not isinstance(row, dict):
        return False
    tl = row.get("time_to_limit") if isinstance(row.get("time_to_limit"), dict) else {}
    if str(row.get("mode") or "").lower() == "limited" or tl.get("within_limits") is not True:
        return False
    return str(tl.get("reported_state") or row.get("mode") or "steady").lower() == "steady"


def _newest(*rows: Any) -> Optional[Dict[str, Any]]:
    """The newest of the given rows (None entries skipped); an undated row loses to a dated one."""
    from datetime import datetime, timezone
    floor = datetime.min.replace(tzinfo=timezone.utc)
    best = None
    for r in rows:
        if isinstance(r, dict) and r and (best is None or (_when(r) or floor) > (_when(best) or floor)):
            best = r
    return best


def _coupled_em(cp: Dict[str, Any]) -> Dict[str, Any]:
    """The electromagnetic numbers the COUPLED LOOP itself ended on (its own torque and losses at its own temperatures) - kept
    apart from the EM run's, which was made at a fixed winding temperature."""
    from motor_ai_sim.development import motors
    em = motors._metric_projection(cp.get("em") if isinstance(cp.get("em"), dict) else {})
    out = {}
    for name, keys in (("torque_nm", ("t_em_avg_nm", "t_em_nm", "t_avg_nm", "torque_avg_nm", "torque_nm")),
                       ("p_loss_total_w", ("p_loss_total_w", "loss_w")),
                       ("efficiency_pct", ("efficiency_pct", "efficiency_percent", "eta_pct"))):
        for k in keys:
            if _num(em.get(k)) is not None:
                out[name] = _num(em[k])
                break
    return out


# ---------------------------------------------------------------------------
# which stored records belong to a point (owner 2026-10-26)
# ---------------------------------------------------------------------------
#
# "I chose a concrete configuration; if it has no calculation, show nothing - only real results that belong to each point."
# A record filed under a duty is shown for that duty only when (1) it is the duty's OWN record (same die / configuration /
# duty - never a configuration-level "worst case" over other duties), (2) the operating point it was solved AT is the duty's
# (speed and phase current within a small tolerance), (3) it is not superseded by a solver repair or made for another machine
# print, and (4) its numbers are physically possible.  Anything else is left out of the view - not dimmed, not flagged - and
# only named in the duty's ``hidden_records`` list (for diagnostics, never drawn).

#: Speed and current tolerances of "the record was solved at the point's operating point".
RPM_REL_TOL, RPM_ABS_TOL = 0.01, 1.0
CURRENT_REL_TOL, CURRENT_ABS_TOL = 0.03, 0.5

#: Kinds whose operating point is checked.  The others (``em`` pointer, ``modes``, ``pwm``, ``controller``) are kept as filed.
_POINT_KINDS = ("thermal", "coupled", "coupled_limit", "rotor_stress", "duty_cycle", "em_run", "continuous_rating",
                "critical_speeds")
#: A limit search solves its own current (the S1 current IS its answer), so only its speed is compared.
_SPEED_ONLY_KINDS = ("coupled_limit", "rotor_stress", "continuous_rating", "critical_speeds")

#: The window a translated ``limited`` thermal map must stay in, and the floor of any single stored temperature.  A heavily
#: overloaded steady state may legitimately exceed the ceiling (that over-limit verdict is what S1 / S2 exist to show), so a
#: HIGH value never hides a record; only the ``limited`` map (an artefact of a level shift) is held to the ceiling.
T_FLOOR_C, T_CEIL_C = -80.0, 1500.0
_TEMP_SCALARS = ("T_min", "T_max", "coil_temp_c", "magnet_temp_c", "magnet_temp_max_c", "bearing_temp_c")


def _nums(*values: Any) -> List[float]:
    return [float(n) for n in (_num(x) for x in values) if n is not None]


def record_stamp(kind: str, row: Any) -> Dict[str, List[float]]:
    """The speeds and phase currents a stored row says it was solved at (``{"rpm": [...], "current": [...]}``)."""
    row = row if isinstance(row, dict) else {}
    pt = row.get("point") if isinstance(row.get("point"), dict) else {}
    nums = row.get("numbers") if isinstance(row.get("numbers"), dict) else {}
    em = row.get("em") if isinstance(row.get("em"), dict) else {}
    cr = row.get("continuous_rating") if isinstance(row.get("continuous_rating"), dict) else {}
    rpm = _nums(pt.get("rpm"), row.get("rpm"), nums.get("rpm"), row.get("rated_rpm"))
    if kind in ("coupled", "coupled_limit"):
        rpm += _nums(cr.get("rpm"))
    # a current stamp of 0 (or less) is "no current stated", not a zero-ampere point: unknown, never compared
    cur = [c for c in _nums(pt.get("I_phase_rms"), pt.get("current_arms"), nums.get("I_phase_rms_A"),
                            nums.get("I1_phase_rms_A"), em.get("I1_phase_rms_A")) if c > 0.0]
    return {"rpm": rpm, "current": cur}


def _close(a: float, b: float, rel: float, floor: float) -> bool:
    return abs(a - b) <= max(floor, rel * max(abs(a), abs(b)))


def operating_of(row: Any) -> Dict[str, Optional[float]]:
    """The operating point of a duty row (``motors._results``): speed and phase current as the duty states them."""
    op = row.get("operating_point") if isinstance(row, dict) and isinstance(row.get("operating_point"), dict) else {}
    return {"rpm": _num(op.get("rpm")), "current": _num(op.get("current_arms"))}


def belongs_to_point(kind: str, row: Any, op: Dict[str, Optional[float]], *, limit_search: bool = False) -> bool:
    """Was this stored row solved at the duty's operating point?

    Every identifying stamp the row carries must agree with the point; a row with no stamp at all cannot be tied to the
    point and does NOT belong (it is not guessed).  A point that states neither speed nor current has nothing to compare:
    everything filed under it stays.
    """
    rpm, cur = (op or {}).get("rpm"), (op or {}).get("current")
    if rpm is None and cur is None:
        return True
    stamp = record_stamp(kind, row)
    checks: List[bool] = []
    if rpm is not None and stamp["rpm"]:
        checks.append(any(_close(rpm, x, RPM_REL_TOL, RPM_ABS_TOL) for x in stamp["rpm"]))
    if cur is not None and stamp["current"] and kind not in _SPEED_ONLY_KINDS and not limit_search:
        checks.append(any(_close(cur, x, CURRENT_REL_TOL, CURRENT_ABS_TOL) for x in stamp["current"]))
    return bool(checks) and all(checks)


def impossible_temperature(row: Any) -> Optional[str]:
    """The offending value when a stored thermal row is a broken ``limited`` map, else ``None``.

    Only the ``limited`` thermal map is held to the whole window (-80 .. 1500 degC).  Any other row is never judged here:
    a high temperature is a real over-limit answer, and a single value below the floor is dropped by
    :func:`drop_impossible_values`, not the record.

    Seen 2026-10-26: a ``limited`` map (the last solved map TRANSLATED part by part onto the node temperatures of the
    limit instant, ``routes.thermal.rescale_map_to_nodes``) stored ``T_min = -147.4 degC``: a level shift cannot keep a
    cold part above ambient when the shift is as large as the runaway steady state is hot.
    """
    if not isinstance(row, dict) or str(row.get("state") or "").lower() != "limited":
        return None
    values = _nums(*[row.get(k) for k in _TEMP_SCALARS])
    comps = row.get("components") if isinstance(row.get("components"), dict) else {}
    for c in comps.values():
        if isinstance(c, dict):
            values += _nums(c.get("min"), c.get("avg"), c.get("max"))
    bad = [v for v in values if v < T_FLOOR_C or v > T_CEIL_C]
    return f"{(min(bad) if min(bad) < T_FLOOR_C else max(bad)):.1f}" if bad else None


def drop_impossible_values(row: Dict[str, Any]) -> Dict[str, Any]:
    """A copy of a stored row without its individual temperatures below the floor (a part colder than -80 degC is no
    result); every other number of the record - losses, torque, an over-limit temperature - stays."""
    out = dict(row)
    for k in _TEMP_SCALARS:
        v = _num(out.get(k))
        if v is not None and v < T_FLOOR_C:
            del out[k]
    comps = out.get("components")
    if isinstance(comps, dict):
        out["components"] = {n: c for n, c in comps.items()
                             if not (isinstance(c, dict) and any(v is not None and v < T_FLOOR_C
                                                                 for v in (_num(c.get("min")), _num(c.get("avg")), _num(c.get("max")))))}
    return out


def _geometry_status(rs: Dict[str, Any], duty_rows: Dict[str, Any]) -> str:
    """``match`` | ``differs`` | ``unknown``: the stress record's mesh-independent machine print against the newest
    electromagnetic / coupled / thermal record of the SAME duty (the v1 fingerprint moves with the mesh, so it is not compared)."""
    ref = None
    for kind in ("em_run", "coupled", "thermal"):
        row = duty_rows.get(kind)
        fp = row.get("geometry_fingerprint_v2") if isinstance(row, dict) else None
        w = _when(row)
        if fp and w and (ref is None or w > ref[0]):
            ref = (w, fp)
    mine = rs.get("geometry_fingerprint_v2")
    return "unknown" if not (mine and ref) else ("match" if mine == ref[1] else "differs")


def own_records(stored_duty: Any, op: Dict[str, Optional[float]]) -> Tuple[Dict[str, Any], List[Dict[str, str]]]:
    """The records of ONE duty that really belong to it: ``(kept, hidden)``.

    ``kept`` is the duty's stored dict without the rows left out; ``hidden`` names each row left out and why
    (``other_point`` | ``superseded`` | ``other_geometry`` | ``impossible_temperature``).
    """
    stored_duty = stored_duty if isinstance(stored_duty, dict) else {}
    kept: Dict[str, Any] = {}
    hidden: List[Dict[str, str]] = []
    for kind, row in stored_duty.items():
        if not isinstance(row, dict):
            kept[kind] = row
            continue
        if kind in _POINT_KINDS and not belongs_to_point(kind, row, op, limit_search=_is_limit_search(row)):
            hidden.append({"kind": str(kind), "reason": "other_point"})
            continue
        if kind in ("thermal", "coupled", "coupled_limit"):
            bad = impossible_temperature(row)
            if bad is not None:
                hidden.append({"kind": str(kind), "reason": "impossible_temperature", "value": bad})
                continue
            row = drop_impossible_values(row)
        kept[kind] = row
    rs = kept.get("rotor_stress")
    if isinstance(rs, dict) and rs:
        if solver_status(rs) == "superseded":
            hidden.append({"kind": "rotor_stress", "reason": "superseded"})
            del kept["rotor_stress"]
        elif _geometry_status(rs, kept) == "differs":
            hidden.append({"kind": "rotor_stress", "reason": "other_geometry"})
            del kept["rotor_stress"]
    return kept, hidden


def own_fields(rows: Any, op: Dict[str, Optional[float]], kept: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """The stored field maps of one duty that belong to it.

    The maps sit in the duty's OWN run folder (``runs/<configuration>/<duty>/fields``), so they are the duty's.  One is left
    out only when it states a speed (or current) that is not the point's - then ``hidden`` names the speeds, so the viewer can
    say WHY a tab is empty - or when its temperature range is impossible.  A map that states no speed at all is offered (it
    cannot be tied to the point, but nothing says it is another one); the stress map also belongs when the duty's own stress
    RECORD was kept (the record and the map are one run).  Nothing here looks at the mesh: the mesh size, the gap layers and
    the element count are mesh settings, not geometry, and they ride on each map as its own provenance.
    Only the kinds the viewer draws are judged (``FIELD_KINDS``; the mode shapes have their own gallery).
    """
    out: List[Dict[str, Any]] = []
    hidden: List[Dict[str, Any]] = []
    for r in rows or []:
        kind = r.get("kind")
        if kind not in FIELD_KINDS:
            continue
        pt = r.get("point") if isinstance(r.get("point"), dict) else {}
        stamp_kind = "em_run" if kind == "em" else kind
        stamp = record_stamp(stamp_kind, {"point": pt})
        stamped = bool(stamp["rpm"] or stamp["current"])
        ok = (not stamped) or belongs_to_point(stamp_kind, {"point": pt}, op) or (
            kind == "rotor_stress" and isinstance(kept.get("rotor_stress"), dict) and bool(kept.get("rotor_stress")))
        if not ok:
            why: Dict[str, Any] = {"kind": f"field:{kind}", "reason": "other_point"}
            if stamp["rpm"]:
                why["field_rpm"] = round(stamp["rpm"][0], 1)
            if (op or {}).get("rpm") is not None:
                why["point_rpm"] = round(float(op["rpm"]), 1)
            hidden.append(why)
            continue
        if kind == "thermal":
            low = _num(pt.get("T_min"))
            if low is not None and low < T_FLOOR_C:
                hidden.append({"kind": "field:thermal", "reason": "impossible_temperature", "value": f"{low:.1f}"})
                continue
        out.append(r if stamped else {**r, "unstamped": True})
    return out, hidden


def _cooling_air_speed(th: Optional[Dict[str, Any]]) -> Optional[float]:
    """The air speed over the housing the duty's steady temperature map was solved with (m/s), when the map states it.

    Propeller slipstream first (the speed the propeller gave), then the housing film's own speed, then the open-frame
    speed.  Read-only: it only repeats a number the thermal record already stores; ``None`` for a liquid-cooled or
    still-air map that states none.
    """
    if not (th and str(th.get("state") or "steady").lower() == "steady"):
        return None
    src = th.get("cooling_air_source") if isinstance(th.get("cooling_air_source"), dict) else {}
    cool = th.get("cooling") if isinstance(th.get("cooling"), dict) else {}
    for cand in (src.get("air_speed_mps"), (cool.get("outer") or {}).get("air_speed_mps") if isinstance(cool.get("outer"), dict) else None,
                 (cool.get("frame") or {}).get("open_air_speed_mps") if isinstance(cool.get("frame"), dict) else None):
        v = _num(cand)
        if v is not None and v > 0:
            return round(v, 1)
    return None


def thermal_block(stored: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Thermal results of one duty - or ``None`` when nothing is stored.

    SELECTION RULES (owner review 2026-10-26):
      * ``duty_temps`` - the duty's own temperatures - come from the converged coupled loop (``coupled``) at the duty's
        point; only when the duty has NO coupled row does the plain temperature map (``thermal``, steady state) stand in.
        Each says which run kind it is and when it was computed.
      * a coupled row that is a limit search (S1 / ``solve_to`` limits or continuous, mode limited) is NEVER the duty's
        temperature: it is returned as ``limit_search`` on its own line.
      * S1 (continuous limit) and S2 (time to the limit, duty cycle) are their own lines.
    """
    th = stored.get("thermal") if isinstance(stored.get("thermal"), dict) else None
    cp = stored.get("coupled") if isinstance(stored.get("coupled"), dict) else None
    cl = stored.get("coupled_limit") if isinstance(stored.get("coupled_limit"), dict) else None
    dc = stored.get("duty_cycle") if isinstance(stored.get("duty_cycle"), dict) else None
    cr = stored.get("continuous_rating") if isinstance(stored.get("continuous_rating"), dict) else None
    if not (th or cp or cl or dc or cr):
        return None
    # the limit search: its own kind (since 2026-10-26) or, in an old store, a `coupled` row that IS a limit search
    limit_row = _newest(cl, cp if (cp and _is_limit_search(cp)) else None)
    out: Dict[str, Any] = {}
    duty_temps: Optional[Dict[str, Any]] = None
    if cp and not _is_limit_search(cp):
        duty_temps = {"kind": "coupled", "winding_c": _num(cp.get("coil_temp_c")), "magnet_c": _num(cp.get("magnet_temp_c")),
                      "magnet_max_c": _num(cp.get("magnet_temp_max_c")), "bearing_c": _num(cp.get("bearing_temp_c")),
                      "converged": cp.get("converged") if isinstance(cp.get("converged"), bool) else None,
                      "drive": cp.get("drive"), "provenance": provenance(cp)}
        em = _coupled_em(cp)
        if em:
            duty_temps["em"] = em
        # the housing of the same loop's map, when that map states it
    elif limit_row is not None and limit_run_is_steady(limit_row):
        # a run to the limits that ended INSIDE every limit is a steady state, not a limit (owner 2026-10-27): the machine
        # holds this point for ever, and these are its settled temperatures (mean; the hottest ones ride along)
        at = (limit_row.get("time_to_limit") or {}).get("at_point_c") if isinstance(limit_row.get("time_to_limit"), dict) else None
        at = at if isinstance(at, dict) else {}
        duty_temps = {"kind": "coupled", "from_limit_run": True,
                      "winding_c": _num(limit_row.get("coil_temp_c")), "magnet_c": _num(limit_row.get("magnet_temp_c")),
                      "winding_max_c": _num(at.get("winding")), "magnet_max_c": _num(at.get("magnet")),
                      "bearing_c": _num(limit_row.get("bearing_temp_c")), "drive": limit_row.get("drive"),
                      "provenance": provenance(limit_row)}
        em = _coupled_em(limit_row)
        if em:
            duty_temps["em"] = em
    elif cp is None and th and str(th.get("state") or "steady").lower() == "steady":
        comps = th.get("components") if isinstance(th.get("components"), dict) else {}
        duty_temps = {"kind": "thermal", "winding_c": _num((comps.get("winding") or {}).get("max")),
                      "magnet_c": _num((comps.get("magnet") or {}).get("max")), "drive": th.get("drive"),
                      "provenance": provenance(th)}
    if duty_temps is not None:
        if th and str(th.get("state") or "steady").lower() == "steady":
            cool = th.get("cooling") if isinstance(th.get("cooling"), dict) else {}
            for src in ((cool.get("mount") or {}).get("t_housing_mean_c"), (cool.get("heat_path") or {}).get("t_body_c")):
                if _num(src) is not None:
                    duty_temps["housing_c"] = _num(src)
                    duty_temps["housing_from"] = {"kind": "thermal", "computed_at": th.get("computed_at")}
                    break
        out["duty_temps"] = {k: v for k, v in duty_temps.items() if v is not None}
        air = _cooling_air_speed(th)
        if air is not None:
            out["cooling_air_speed_mps"] = air
    if limit_row:
        out["limit_search"] = {"kind": "coupled_limit" if limit_row is cl else "coupled", "solve_to": limit_row.get("solve_to"),
                               "mode": limit_row.get("mode"),
                               # False = the run settled inside every limit (a steady state); only True is a limit state
                               "reached_limit": not limit_run_is_steady(limit_row),
                               "winding_c": _num(limit_row.get("coil_temp_c")), "magnet_c": _num(limit_row.get("magnet_temp_c")),
                               "provenance": provenance(limit_row)}
        out["limit_search"] = {k: v for k, v in out["limit_search"].items() if v is not None}
    # S1: the largest current that may run for ever at this duty's cooling (owner 2026-09-21).
    with_s1 = [r for r in (limit_row, cp) if isinstance(r, dict) and isinstance(r.get("continuous_rating"), dict) and r["continuous_rating"]]
    src1 = _newest(*with_s1)
    s1 = src1["continuous_rating"] if src1 else cr
    if isinstance(s1, dict) and s1:
        out["s1"] = {**_pick(s1, ("ok", "feasible", "I_cont_A_rms", "limiting_part", "limits_c", "temperatures_c",
                                  "record_is_s1", "verified", "note")),
                     "provenance": provenance(src1 or cr)}
    # S2: how long the point may run when it is over a limit (owner 2026-09-17), and the duty-cycle spec it came with.
    with_s2 = [r for r in (limit_row, cp) if isinstance(r, dict) and isinstance(r.get("time_to_limit"), dict) and r["time_to_limit"]]
    src2 = _newest(*with_s2)
    if src2:
        out["s2"] = {**plain(src2["time_to_limit"], 3), "provenance": provenance(src2)}
    if cp and isinstance(cp.get("duty_cycle"), dict) and cp["duty_cycle"]:
        out["regime"] = plain(cp["duty_cycle"], 2)
    if dc:
        out["cycle"] = {"spec": _pick(dc.get("spec"), ("kind", "cycle_s", "ed_pct", "t_on_s", "rest_duty")),
                        "limits": plain(dc.get("limits"), 2),
                        "peak_c": plain(((dc.get("cycle") or {}).get("peak_c")), 2),
                        "provenance": provenance(dc)}
    if not out:
        return None
    out["provenance"] = provenance(cp or th or limit_row or dc or cr)
    return out


def _rotor_stress_block(rs: Dict[str, Any]) -> Dict[str, Any]:
    parts = {}
    for name, p in (rs.get("parts") or {}).items():
        if isinstance(p, dict):
            parts[str(name)] = _pick(p, ("material", "safety_factor", "von_mises_max_mpa",
                                         "governing_stress_mpa", "strength_mpa", "strength_kind"))
    point = rs.get("point") if isinstance(rs.get("point"), dict) else {}
    rpm = _num(rs.get("rpm")) if _num(rs.get("rpm")) is not None else _num(point.get("rpm"))
    # the magnetic pull the worst case carried (2026-10-26): its source and size
    pull = rs.get("pull") if isinstance(rs.get("pull"), dict) else {}
    return {
        **_pick(rs, ("case", "sf_min", "sf_min_part", "sf_min_p05", "overspeed_factor",
                     "max_displacement_um", "rotor_od_growth_um", "interference_mm")),
        # the speed the stress solve ran at: the proof speed when the case is the proof case
        "proof_rpm": rpm,
        # the speed the solve was ASKED at (the proof case may run above it by the overspeed factor)
        "request_rpm": _num(point.get("rpm")),
        # the load case, from the record's own fields: speed, torque and which loads were applied
        "worst_case": {k: v for k, v in {"rpm": rpm, "torque_nm": _num(point.get("torque_nm")),
                                         "loads": point.get("loads"), "case": rs.get("case"),
                                         "pull_source": pull.get("source"),
                                         "pull_mpa": _num(pull.get("pressure_peak_mpa")),
                                         "pull_per_pole_n": _num(pull.get("radial_force_per_pole_n")),
                                         "pull_label": pull.get("label"),
                                         "pull_estimate": pull.get("estimate"),
                                         # single snapshot (not a worst case)
                                         # or the frames' envelope (F1)
                                         "pull_load_basis": pull.get("load_basis")}.items() if v is not None},
        "retention": _pick(rs.get("retention"), ("status", "verdict", "message")),
        "load_case": rs.get("load_case"),
        "magnet_retention": _pick(rs.get("magnet_retention"), ("verdict", "share", "seated")),
        "air_gap": _pick(rs.get("air_gap"), ("clearance_um", "remaining_um", "closed_pct")),
        "limit_speed_rpm": _num((rs.get("limit_speed") or {}).get("rpm_sf1")),
        # solved without friction: the factors above, and [speeds, of all] of the limit-speed search; absent otherwise
        **({"without_friction": True} if friction_note.solved_without_friction(rs) else {}),
        **({"limit_speed_without_friction": list(share)}
           if (share := friction_note.limit_speed_share(rs.get("limit_speed"))) else {}),
        "parts": parts,
        "provenance": provenance(rs),
    }


def worst_case_rotor_stress(stored_by_duty: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The motor's ONE mechanical answer: the newest ``rotor_stress`` record of the die/configuration.

    The stress solve is a per-motor worst case (proof speed + peak torque + magnetic pull), not a per-duty result, so the
    newest record - whichever duty it happened to be filed under - is shown on every point. It is flagged, never hidden:

      * ``solver`` - ``superseded`` when it was made before the contact repair (#422), ``unknown`` with no date;
      * ``geometry`` - ``differs`` when its mesh-independent machine print (``geometry_fingerprint_v2``) differs from the
        newest electromagnetic / thermal record of the motor, ``match`` when equal, ``unknown`` when either has no print
        (the v1 fingerprint is a cache key that moves with the mesh, so it is not compared);
      * ``stale`` is true for ``superseded`` or ``differs`` - such a record is not the current answer.
    """
    rows = []
    for duty, kinds in (stored_by_duty or {}).items():
        rs = (kinds or {}).get("rotor_stress")
        if isinstance(rs, dict) and rs:
            rows.append((_when(rs), str(duty), rs))
    if not rows:
        return None
    from datetime import datetime, timezone
    floor = datetime.min.replace(tzinfo=timezone.utc)
    rows.sort(key=lambda r: r[0] or floor, reverse=True)
    when, filed_under, rs = rows[0]
    ref = None
    for kinds in (stored_by_duty or {}).values():
        for kind in ("em_run", "coupled", "thermal"):
            row = (kinds or {}).get(kind)
            fp = row.get("geometry_fingerprint_v2") if isinstance(row, dict) else None
            w = _when(row)
            if fp and w and (ref is None or w > ref[0]):
                ref = (w, fp)
    mine = rs.get("geometry_fingerprint_v2")
    geometry = "unknown" if not (mine and ref) else ("match" if mine == ref[1] else "differs")
    solver = solver_status(rs)
    block = _rotor_stress_block(rs)
    block.update({"filed_under": filed_under, "solver_status": solver, "geometry_status": geometry,
                  "stale": solver == "superseded" or geometry == "differs",
                  "records": len(rows),
                  "others": [{"duty": d, "computed_at": (r.get("computed_at") or r.get("recorded_at")),
                              "sf_min": _num(r.get("sf_min"))} for _w, d, r in rows[1:6]]})
    return block


def duty_rotor_stress(kept: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The rotor-stress block of ONE duty's own (already selected, see :func:`own_records`) record, with the record's own load
    case (``worst_case``: its speed and torque), or ``None``.  Never another duty's record."""
    rs = kept.get("rotor_stress")
    if not (isinstance(rs, dict) and rs):
        return None
    block = _rotor_stress_block(rs)
    block.update({"solver_status": solver_status(rs), "geometry_status": _geometry_status(rs, kept), "stale": False})
    return block


def mechanical_block(stored: Dict[str, Any], rotor_stress: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """Mechanical results of one duty: its OWN stress record (see :func:`duty_rotor_stress`) plus the ring modes and critical
    speeds filed under it - or ``None`` when it has none."""
    modes = stored.get("modes") if isinstance(stored.get("modes"), dict) else None
    crit = stored.get("critical_speeds") if isinstance(stored.get("critical_speeds"), dict) else None
    if not (rotor_stress or modes or crit):
        return None
    out: Dict[str, Any] = {}
    if rotor_stress:
        out["rotor_stress"] = rotor_stress
    if modes:
        out["modes"] = {"frequencies_hz": plain(modes.get("frequencies_hz"), 2),
                        "f_switch_hz": _num(modes.get("f_switch_hz")), "provenance": provenance(modes)}
    if crit:
        out["critical_speeds"] = {"verdict": crit.get("verdict"), "rated_rpm": _num(crit.get("rated_rpm")),
                                  "critical_speeds": plain(crit.get("critical_speeds"), 3),
                                  "provenance": provenance(crit)}
    return out


def em_run_block(stored: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The electromagnetic kernel run's own numbers, with provenance (the saved block is in ``electromagnetic``)."""
    row = stored.get("em_run") if isinstance(stored.get("em_run"), dict) else None
    if not row:
        return None
    nums = row.get("numbers") if isinstance(row.get("numbers"), dict) else {}
    # a marked compact row carries the shaft context it was filed with (duty_results.compact_em_run); one that says it
    # is marked but lacks the context is unreadable on either convention -> nothing to show, re-solve
    from motor_ai_sim.shaft_convention import summary_from_compact
    ctx = row.get("shaft_context") if isinstance(row.get("shaft_context"), dict) else None
    if (ctx or _num(nums.get("shaft_conv")) == 1) and not summary_from_compact(row):
        return None
    placed = (row.get("text") if isinstance(row.get("text"), dict) else {}).get("coil_placement")
    return {"numbers": {k: v for k, v in nums.items() if _num(v) is not None},
            **({"shaft_context": dict(ctx)} if ctx else {}),
            **({"coil_placement": placed} if placed else {}),
            "provenance": provenance(row)}


# ---------------------------------------------------------------------------
# the results panel (owner 2026-11-01): ONE tile list everywhere, fed with the point's FINAL stored result
# ---------------------------------------------------------------------------
#
# The panel the ordinary Configure draws (all rows: temperatures, PWM / controller, constants, inductances, ...) is drawn from
# the SAME shape of data in every place: the electromagnetic summary of the point (the fields the Simulation summary carries,
# lib/emResultTiles.ts) with a ``coupling`` block (temperatures, controller, continuous rating).  This block assembles it:
#
#   * ``summary``  - the duty's saved EM summary (else the kernel run's flat numbers, else the coupled loop's own numbers);
#   * the point's OWN coupled record (never a limit search; a within-limits run to the limits counts as steady) wins:
#     its EM numbers overlay the summary's (the loop's torque / losses at ITS temperatures), its temperatures and controller
#     fill ``summary.coupling``; without it a steady temperature map stands in for the temperatures only;
#   * ``source``   - which record each half came from and the drive (sine / PWM with its carrier), for the one-line caption.
#
# Nothing is invented: a value that no record carries stays absent and its tile is not drawn.

#: Largest list kept in the panel summary (arrays of frames, histories and series are not panel data).
_PANEL_MAX_LIST = 64
#: Keys of the summary that never reach the panel (bulky, per-frame or run bookkeeping).
_PANEL_DROP = {"runs", "history", "nonlinear_unconverged_frames", "part_states", "sleeve_hoop",
               "schematic_svg", "mesh", "waveform"}


def _panel_plain(value: Any, depth: int = 4) -> Any:
    """A JSON-safe copy of a stored summary: finite numbers, booleans, short strings, nested dicts, short lists."""
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(float(value)) else None
    if isinstance(value, str):
        return value[:400]
    if depth <= 0:
        return None
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if str(k) in _PANEL_DROP:
                continue
            p = _panel_plain(v, depth - 1)
            if p is not None:
                out[str(k)[:60]] = p
        return out
    if isinstance(value, (list, tuple)):
        if len(value) > _PANEL_MAX_LIST:
            return None
        items = [_panel_plain(v, depth - 1) for v in value]
        return [v for v in items if v is not None]
    return None


#: The numbers the coupled loop's last EM run states itself (routes.coupled._EM_FACE_KEYS): they replace the saved run's.
_PANEL_EM_OVERLAY = ("T_em_avg_Nm", "T_ripple_pct", "P_stranded_W", "P_core_W", "P_solid_W", "P_mag_W", "P_shaft_W",
                     "P_sleeve_W", "P_loss_total_W", "efficiency", "I1_phase_rms_A", "THD_I_pct", "THD_LL_pct",
                     "V_line_peak_V", "n_steps_per_period")
#: ... and the loop's mechanical half + shaft efficiency, from the top level of its record.
_PANEL_LOOP_KEYS = ("P_bearings_W", "P_windage_W", "P_mech_extra_W", "P_loss_total_incl_mech_W", "efficiency_shaft")
#: Derived numbers of the saved run that cannot follow the loop's and are left out rather than shown stale.
_PANEL_STALE = ("P_shaft_net_W", "P_elec_in_solved_W", "P_mech_balance_W",
                "P_core_stator_W", "P_core_rotor_W", "P_core_terms", "ripple_refined",
                "T_ripple_filt_pct", "T_ripple_raw_pct", "T_noise_floor_pct")


def _ratio(new: Any, old: Any) -> Optional[float]:
    a, b = _num(new), _num(old)
    return a / b if a is not None and b is not None and b > 0 else None


def _rescale_to_loop(base: Dict[str, Any], before: Dict[str, Any]) -> None:
    """Carry the saved run's DERIVED numbers over to the loop's torque / losses (pure proportions of numbers both stored).

    At a fixed speed and current the shaft power, the per-mass figures and the 3-D corrected torque scale with the torque,
    the voltages with the line peak, the loss density with the total loss.  A derived number with no such proportion
    (the stator / rotor heat split, the iron split, the ripple refinements) is dropped: stale is worse than absent.
    """
    def scale(keys, r):
        if r is None:
            return
        for k in keys:
            if _num(base.get(k)) is not None:
                base[k] = base[k] * r

    from motor_ai_sim import shaft_convention as _SC
    _legacy_over_marked = not _SC.has_marker(base) and _SC.has_marker(before)
    if _legacy_over_marked:
        # an unmarked loop over a marked saved run: the loop's OWN earlier-convention numbers, from its torque, its
        # speed and mode (carried by the overlay) and the masses - not a proportion of the saved run's shaft side
        _w = 2.0 * math.pi * (_num(base.get("rpm")) or 0.0) / 60.0
        _t = _num(base.get("T_em_avg_Nm"))
        if _t is not None and _w > 0:
            base["P_mech_W"] = abs(_t) * _w
            for _mk, _tk, _pk in (("mass_total_kg", "torque_per_mass_Nm_kg", "power_per_mass_W_kg"),
                                  ("mass_full_kg", "torque_per_mass_full_Nm_kg", "power_per_mass_full_W_kg")):
                _m = _num(base.get(_mk))
                if _m and _m > 0:
                    base[_tk] = abs(_t) / _m
                    base[_pk] = abs(_t) * _w / _m
    if _SC.rederive(base):
        # shaft-side convention: the shaft side is k*G -/+ D, not a proportion of the torque, and the densities are
        # rebuilt from the selected torque (motor shaft / generator field x k) and the masses themselves
        _t = _num(base.get("T_field_k_Nm") if base.get("op_mode") == "generator" else base.get("T_shaft_Nm"))
        _p = _num(base.get("P_mech_W"))
        for _mk, _tk, _pk in (("mass_total_kg", "torque_per_mass_Nm_kg", "power_per_mass_W_kg"),
                              ("mass_full_kg", "torque_per_mass_full_Nm_kg", "power_per_mass_full_W_kg")):
            _m = _num(base.get(_mk))
            if _m and _m > 0:
                if _t is not None:
                    base[_tk] = _t / _m
                if _p is not None:
                    base[_pk] = _p / _m
    elif not _legacy_over_marked:
        scale(("P_mech_W", "torque_per_mass_Nm_kg", "power_per_mass_W_kg", "torque_per_mass_full_Nm_kg",
               "power_per_mass_full_W_kg"), _ratio(base.get("T_em_avg_Nm"), before.get("T_em_avg_Nm")))
    e3 = base.get("end3d")
    if isinstance(e3, dict):
        r = _ratio(base.get("T_em_avg_Nm"), before.get("T_em_avg_Nm"))
        if r is not None and _num(e3.get("T_corrected_Nm")) is not None:
            e3["T_corrected_Nm"] = e3["T_corrected_Nm"] * r
    scale(("V_phase_peak_V", "V_phase_rms_V", "V_line_rms_V", "V_line_peak_solved_V", "V_line_rms_solved_V"),
          _ratio(base.get("V_line_peak_V"), before.get("V_line_peak_V")))
    loss_new = base.get("P_loss_total_incl_mech_W") if _num(before.get("P_loss_total_incl_mech_W")) is not None else base.get("P_loss_total_W")
    loss_old = before.get("P_loss_total_incl_mech_W") if _num(before.get("P_loss_total_incl_mech_W")) is not None else before.get("P_loss_total_W")
    scale(("loss_density_W_kg", "loss_density_full_W_kg"), _ratio(loss_new, loss_old))
    # the stator / rotor heat split follows the total electromagnetic loss; it is then an estimate, and says so
    r_loss = _ratio(base.get("P_loss_total_W"), before.get("P_loss_total_W"))
    if r_loss is not None and (_num(base.get("P_loss_stator_W")) is not None or _num(base.get("P_loss_rotor_W")) is not None):
        scale(("P_loss_stator_W", "P_loss_rotor_W"), r_loss)
        base["P_loss_split_measured"] = False
    for k in _PANEL_STALE:
        base.pop(k, None)


def _motor_pwm_loss_w(cp: Dict[str, Any]) -> Optional[float]:
    """The extra motor loss the carrier adds over the same point on an ideal sinusoid: the sine comparison's motor-loss row
    (inverter minus sine).  Absent when the record has no such pair - never a guess."""
    cmp_ = cp.get("sine_comparison") if isinstance(cp.get("sine_comparison"), dict) else {}
    for r in cmp_.get("rows") or []:
        if isinstance(r, dict) and r.get("key") == "P_loss_total_W":
            a, b = _num(r.get("sine")), _num(r.get("inverter"))
            if a is not None and b is not None:
                return round(b - a, 2)
    return None


def _panel_coupling(cp: Dict[str, Any]) -> Dict[str, Any]:
    """The ``coupling`` block the tiles read, from one stored coupled record."""
    ctl = _panel_plain(cp.get("controller")) if isinstance(cp.get("controller"), dict) else {}
    inv = cp.get("inverter") if isinstance(cp.get("inverter"), dict) else {}
    sine_inv = {}
    if isinstance(cp.get("sine_comparison"), dict) and isinstance(cp["sine_comparison"].get("inverter"), dict):
        sine_inv = cp["sine_comparison"]["inverter"]
    out: Dict[str, Any] = {}
    for key in ("coil_temp_c", "magnet_temp_c", "magnet_temp_max_c", "bearing_temp_c"):
        v = _num(cp.get(key))
        if v is not None:
            out[key] = v
    if ctl:
        tj = _num(ctl.get("t_j_c"))
        if tj is None and isinstance(ctl.get("thermal"), dict):
            tj = _num(ctl["thermal"].get("t_j_c"))
        if tj is None:
            tj = _num(inv.get("t_j_c"))
        if tj is None:
            tj = _num(sine_inv.get("t_j_c"))
        slim = {k: ctl[k] for k in ("losses", "efficiency", "limits_verdict", "thermal", "feasible") if k in ctl}
        if tj is not None:
            slim["t_j_c"] = tj
        out["controller"] = slim
    for key in ("continuous_rating", "time_to_limit"):
        if isinstance(cp.get(key), dict) and cp[key]:
            out[key] = _panel_plain(cp[key], 3)
    pwm_loss = _motor_pwm_loss_w(cp)
    if pwm_loss is not None:
        out["motor_pwm_loss_W"] = pwm_loss
    return out


def build_panel(duty_summary: Any, kept: Dict[str, Any], thermal: Optional[Dict[str, Any]],
                em_run: Optional[Dict[str, Any]], comparison: Optional[Dict[str, Any]] = None, slots: int = 0) -> Optional[Dict[str, Any]]:
    """The ONE results-panel block of a duty (see the section comment), or ``None`` when no EM numbers are stored at all.

    ``duty_summary`` - the duty's saved EM summary; ``kept`` - the duty's OWN records (``own_records``); ``thermal`` - its
    ``thermal_block``; ``em_run`` - its ``em_run_block``; ``comparison`` - the duty's flat row, of which only the configuration's saved
    cogging torque (``cogging_*``) is read; ``slots`` - the configuration's slot count: with it a torque solved before the coils came onto
    their own teeth (2026-12-26) is named an older calculation (``source.older_coils``).
    """
    base: Dict[str, Any] = {}
    em_from = None
    if isinstance(duty_summary, dict) and duty_summary:
        base = _panel_plain(duty_summary) or {}
        em_from = "summary"
    elif em_run and em_run.get("numbers"):
        base = {**em_run["numbers"], **(em_run.get("shaft_context") or {}),
                **({"coil_placement": em_run["coil_placement"]} if em_run.get("coil_placement") else {})}
        em_from = "em_run"
    cp = kept.get("coupled") if isinstance(kept.get("coupled"), dict) else None
    cl = kept.get("coupled_limit") if isinstance(kept.get("coupled_limit"), dict) else None
    # the coupled record that IS the point's answer: a plain coupled run, else a run to the limits that ended inside them all
    if cp and not _is_limit_search(cp):
        final = cp
    elif limit_run_is_steady(cl):
        final = cl
    elif limit_run_is_steady(cp):
        final = cp
    else:
        final = None
    # a stale `coupling` block saved beside the EM run is not the final result: temperatures come from the stored records only
    base.pop("coupling", None)
    coupling: Dict[str, Any] = {}
    drive = "sine"
    f_carrier = None
    thermal_from = None
    em_overlaid = False
    if final:
        coupling = _panel_coupling(final)
        thermal_from = "coupled" if coupling else None
        if str(final.get("drive") or "sine").lower() in ("inverter", "pwm", "pwm_voltage", "controller"):
            drive = "inverter"
            inv = final.get("inverter") if isinstance(final.get("inverter"), dict) else {}
            f_carrier = _num(inv.get("f_carrier_hz"))
        em = final.get("em") if isinstance(final.get("em"), dict) else {}
        before = dict(base)
        for k, v in (_panel_plain(em, 2) or {}).items():
            if k in _PANEL_EM_OVERLAY and isinstance(v, (int, float)) and not isinstance(v, bool):
                base[k] = v
                em_overlaid = True
        if em_overlaid:
            # the shaft-power convention is the LOOP's run's, all of it or none (motor_ai_sim.shaft_convention)
            from motor_ai_sim import shaft_convention as _SC
            _SC.overlay(base, em)
            # the loop's own mechanical half rides with its electromagnetic numbers (top level of the record)
            for k in _PANEL_LOOP_KEYS:
                if _num(final.get(k)) is not None:
                    base[k] = _num(final[k])
            # the marks on the iron loss belong to the watts beside them: the loop's own, or none
            for k in ("P_core_beyond_table_hz_pct", "P_core_provisional", "P_core_rotor_window"):
                base.pop(k, None)
                if em.get(k) is not None:
                    base[k] = em[k]
            _rescale_to_loop(base, before)
        if not em_from and em_overlaid:
            em_from = "coupled"
    elif thermal and isinstance(thermal.get("duty_temps"), dict):
        dt = thermal["duty_temps"]
        for src, dst in (("winding_c", "coil_temp_c"), ("magnet_c", "magnet_temp_c"), ("magnet_max_c", "magnet_temp_max_c"),
                         ("bearing_c", "bearing_temp_c")):
            v = _num(dt.get(src))
            if v is not None:
                coupling[dst] = v
        thermal_from = "thermal" if coupling else None
    cooling: Dict[str, Any] = {}
    if thermal:
        dt = thermal.get("duty_temps") if isinstance(thermal.get("duty_temps"), dict) else {}
        for src, dst in ((dt.get("housing_c"), "housing_c"), (thermal.get("cooling_air_speed_mps"), "air_speed_mps"),
                         (thermal.get("coolant_c"), "coolant_c")):
            if _num(src) is not None:
                cooling[dst] = _num(src)
    # the bearing block is kept to what the tiles name (the cards, the windage split): its notes and per-bearing rows stay home
    ml = base.get("mech_losses")
    if isinstance(ml, dict):
        wind = ml.get("windage") if isinstance(ml.get("windage"), dict) else {}
        base["mech_losses"] = {**({"cards": ml["cards"]} if isinstance(ml.get("cards"), list) else {}),
                               "windage": {k: wind[k] for k in ("P_gap_W", "P_faces_W") if k in wind}}
    if coupling:
        base["coupling"] = coupling
    if not base:
        return None
    em_source = "coupled" if em_overlaid else "em_run"
    source: Dict[str, Any] = {"em": em_source, "thermal": thermal_from, "drive": drive}
    if f_carrier is not None:
        source["f_carrier_hz"] = f_carrier
    if em_source == "em_run" and _num(base.get("coil_temp_C")) is not None:
        source["em_winding_c"] = _num(base["coil_temp_C"])
    from motor_ai_sim.simulation.geometry_2d import older_coils
    if older_coils(slots, (final.get("em") if em_overlaid else base).get("coil_placement")):
        source["older_coils"] = True
    cogging = {k: v for k, v in (comparison or {}).items() if str(k).startswith("cogging") and v is not None}
    return {"summary": base, "cooling": cooling, "source": source, **({"cogging": _panel_plain(cogging, 1)} if cogging else {})}


def light_panel(panel: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The panel of a point reduced to what the steps table and chart read: the scalar numbers of the summary, the 3-D factors
    and the two coupled temperatures.  The steps feed carries one per computed point of every variant, so the bulky nested
    blocks (part masses, iron split, controller tables) stay in the single-motor view."""
    if not panel:
        return None
    s = panel.get("summary") or {}
    out = {k: v for k, v in s.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
    for k in ("op_mode", "star_delta", "mass_basis", "mass_scope", "mass_partial_reason"):
        if isinstance(s.get(k), str):
            out[k] = s[k]
    if isinstance(s.get("mass_partial"), bool):
        out["mass_partial"] = s["mass_partial"]
    # the shaft-power convention, whole: without it the light panel's shaft numbers are read as the earlier
    # convention and get the 3-D factor a second time (motor_ai_sim.shaft_convention)
    from motor_ai_sim.shaft_convention import CONVENTION_KEYS, has_marker
    if has_marker(s):
        for k in CONVENTION_KEYS:
            v = s.get(k)
            if isinstance(v, (str, bool)) or (isinstance(v, list) and all(isinstance(x, str) for x in v)):
                out[k] = v
    if isinstance(s.get("end3d"), dict):
        out["end3d"] = {k: v for k, v in s["end3d"].items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
    cpl = s.get("coupling") if isinstance(s.get("coupling"), dict) else {}
    slim = {k: cpl[k] for k in ("coil_temp_c", "magnet_temp_c") if isinstance(cpl.get(k), (int, float))}
    if slim:
        out["coupling"] = slim
    return {"summary": out, "source": panel.get("source") or {}}


def panel_for_duty(cfg_duty: Any, stored_duty: Any, op: Dict[str, Optional[float]], comparison: Optional[Dict[str, Any]] = None,
                   slots: int = 0) -> Optional[Dict[str, Any]]:
    """The panel of ONE duty from its config entry and its stored records (the steps feed has no ``build_view`` row)."""
    kept, _hidden = own_records(stored_duty or {}, op)
    summary = cfg_duty.get("summary") if isinstance(cfg_duty, dict) else None
    return build_panel(summary, kept, thermal_block(kept), em_run_block(kept), comparison, slots)


def fields_block(rows: Any) -> Dict[str, Any]:
    """Which field kinds are stored for one duty, each with its provenance."""
    out: Dict[str, Any] = {}
    for r in rows or []:
        kind = r.get("kind")
        if kind in FIELD_KINDS:
            out[kind] = {"provenance": provenance({}, {**r, "saved_at": r.get("saved_at")}),
                         "point": plain(r.get("point"), 1) or {},
                         **({"unstamped": True} if r.get("unstamped") else {})}
    return out


# ---------------------------------------------------------------------------
# the whole view
# ---------------------------------------------------------------------------

def build_view(die: str, config: str, result_rows: List[Dict[str, Any]], stored_by_duty: Dict[str, Any],
               fields_by_duty: Dict[str, Any], configure_duties: set, slots: int = 0) -> Dict[str, Any]:
    """The view of one motor: the points-limited decision plus, per duty, everything that is stored.

    ``result_rows`` are ``motors._results`` rows (operating point, electromagnetic numbers, comparison);
    ``stored_by_duty`` is ``duty_results.get``; ``fields_by_duty`` is ``duty_fields.have``;
    ``configure_duties`` the duties Configure can open through a full passport; ``slots`` the slot count (``build_panel``).
    """
    from motor_ai_sim import duty_results as dr
    duties = []
    for row in result_rows:
        name = str(row.get("duty") or "")
        # ONLY the records that belong to THIS point (same duty, solved at its speed and current, current solver and
        # machine, physical numbers): the rest is not shown at all (owner 2026-10-26)
        kept, hidden = own_records((stored_by_duty or {}).get(name) or {}, operating_of(row))
        field_rows, hidden_fields = own_fields((fields_by_duty or {}).get(name), operating_of(row), kept)
        fields = fields_block(field_rows)
        thermal = thermal_block(kept)
        mechanical = mechanical_block(kept, duty_rotor_stress(kept))
        em_run = em_run_block(kept)
        panel = build_panel(row.get("em_summary"), kept, thermal, em_run, row.get("comparison"), slots)
        # the duty's own saved electromagnetic result (yaml) or any of its own records makes it a stored point
        has_anything = bool(row.get("electromagnetic") or row.get("comparison") or thermal or mechanical or em_run or fields)
        em_nums = row.get("electromagnetic") if isinstance(row.get("electromagnetic"), dict) else {}
        has_em_torque = any(_num(em_nums.get(k)) is not None for k in ("t_em_avg_nm", "t_em_nm", "t_avg_nm", "torque_avg_nm", "torque_nm"))
        duties.append({
            "duty": name,
            # WHERE the electromagnetic tiles come from: the EM run (made at a fixed winding temperature, magnets at their
            # card temperature) - never silently the coupled loop, whose own numbers are in the thermal block
            "sources": {"em": {"kind": "em_run" if has_em_torque else "coupled",
                               "coil_temp_c": _num(em_nums.get("coil_temp_c")), "magnet_temp_c": _num(em_nums.get("magnet_temp_c"))}},
            "has_result": has_anything,
            "operating_point": row.get("operating_point") or {},
            "electromagnetic": row.get("electromagnetic") or {},
            "comparison": row.get("comparison") or {},
            "em_run": em_run,
            "panel": panel,
            "thermal": thermal,
            "mechanical": mechanical,
            "fields": fields,
            "kinds": dr.kinds_present(kept),
            # records filed under this duty that were left out, and why (diagnostics; the UI never draws them)
            "hidden_records": hidden + hidden_fields,
        })
    has_points = any(d["has_result"] for d in duties)
    return {
        "die": die, "config": config,
        "configure_available": bool(configure_duties),
        "configure_duties": sorted(configure_duties),
        # the one decision the UI needs: a motor with stored points and no full passport opens points-limited
        "mode": "full" if configure_duties else ("points" if has_points else "empty"),
        "duties": duties,
        "solver_now": dr.solver_stamp(),
    }


# ---------------------------------------------------------------------------
# field payloads
# ---------------------------------------------------------------------------

def _xy_mm(v: Any):
    """(n, 2) float64 array in millimetres from any store's convention ((2, n) or (n, 2); metres or mm)."""
    import numpy as np
    a = np.asarray(v, dtype=float)
    if a.ndim != 2:
        return None
    if a.shape[1] != 2 and a.shape[0] == 2:
        a = a.T
    if a.shape[1] != 2 or a.shape[0] < 3:
        return None
    if float(np.abs(a).max()) < 1.0:     # a motor is tens of millimetres across; the same numbers in metres are < 1
        a = a * 1e3
    return a


def _tris(v: Any):
    import numpy as np
    a = np.asarray(v)
    if a.ndim != 2:
        return None
    if a.shape[1] != 3 and a.shape[0] == 3:
        a = a.T
    if a.shape[1] != 3 or a.shape[0] < 1:
        return None
    return a.astype(int)


def _sig(a, digits: int = 5):
    """Round to ``digits`` significant figures (keeps a JSON payload small without flattening small values)."""
    import numpy as np
    x = np.asarray(a, dtype=float)
    with np.errstate(divide="ignore", invalid="ignore"):
        mag = 10.0 ** (np.floor(np.log10(np.abs(x))) - (digits - 1))
        out = np.where(x == 0, 0.0, np.round(x / mag) * mag)
    return np.where(np.isfinite(out), out, 0.0)


def _list(a, nd: Optional[int] = None):
    import numpy as np
    x = np.asarray(a, dtype=float)
    return (np.round(x, nd) if nd is not None else x).tolist()


def _meta_point(meta: Dict[str, Any]) -> Dict[str, Any]:
    return plain(meta.get("point"), 1) or {}


def _em_payload(d: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    import numpy as np
    verts = _xy_mm(d.get("vertices"))
    tris = _tris(d.get("triangles"))
    if verts is None or tris is None:
        return None
    meta = d.get("meta") or {}
    n_tri = tris.shape[0]
    tags = d.get("tags")
    tags = np.asarray(tags, dtype=int).tolist() if tags is not None and len(tags) == n_tri else [0] * n_tri
    vm = verts / 1000.0
    out: Dict[str, Any] = {
        "vertices": _list(vm, 7), "triangles": tris.tolist(), "domain_per_tri": tags,
        "n_vertices": int(vm.shape[0]), "n_triangles": int(n_tri),
        "extent": [float(vm[:, 0].min()), float(vm[:, 0].max()), float(vm[:, 1].min()), float(vm[:, 1].max())],
        "outlines": [], "n_sectors": 1, "symmetry_mult": 1,
    }
    views = []
    b = d.get("b_mag_per_tri")
    if b is not None and len(b) == n_tri:
        out["Bmag_per_tri"] = _list(_sig(b))
        out["B_mag_max"] = float(np.max(b))
        views.append("Bmag")
    ld = d.get("loss_dens_per_tri")
    if ld is not None and len(ld) == n_tri:
        out["loss_density_per_tri"] = _list(_sig(ld))
        out["loss_dens_max"] = float(np.max(ld))
        if meta.get("loss_dens_label"):
            out["loss_density_label"] = str(meta["loss_dens_label"])
        out["eddy"] = bool(meta.get("eddy"))
        views.append("Loss")
    dc = d.get("demag_coef_per_tri")
    if dc is not None and len(dc) == n_tri:
        out["demag_coef_per_tri"] = _list(dc, 5)
        views.append("Demag")
    az = d.get("a_z_per_node")
    if az is not None and len(az) == vm.shape[0]:
        out["A_z_per_node"] = _list(_sig(az))
        out["A_z_min"] = float(np.min(az))
        out["A_z_max"] = float(np.max(az))
        views.append("Az")
    if "Bmag_per_tri" not in out:
        out["Bmag_per_tri"] = [0.0] * n_tri
    if "A_z_per_node" not in out:
        out["A_z_per_node"] = [0.0] * int(vm.shape[0])
        out["A_z_min"] = 0.0
        out["A_z_max"] = 0.0
    out["views"] = views
    return out


def _thermal_outlines(d: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Stored thermal outlines regrouped as the tab's ``[{domain, loops}]`` ([] when the record has none)."""
    import numpy as np
    from motor_ai_sim.duty_fields import unpack_rings
    rings = unpack_rings(d)
    if not rings:
        return []
    doms = d.get("outline_domain")
    doms = np.asarray(doms, dtype=int).tolist() if doms is not None else [0] * len(rings)
    by: Dict[int, List[Any]] = {}
    for dom, ring in zip(doms, rings):
        by.setdefault(int(dom), []).append(ring)
    return [{"domain": k, "loops": v} for k, v in by.items()]


def _thermal_payload(d: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    import numpy as np
    p = np.asarray(d.get("vertices"), dtype=float)
    tris = _tris(d.get("triangles"))
    t = d.get("temperature_per_node")
    if p.ndim != 2 or p.shape[1] != 2 or tris is None or t is None or len(t) != p.shape[0]:
        return None
    meta = d.get("meta") or {}
    n_tri = tris.shape[0]
    dom = d.get("domain_per_tri")
    dom = np.asarray(dom, dtype=int).tolist() if dom is not None and len(dom) == n_tri else [0] * n_tri
    out: Dict[str, Any] = {
        "vertices": _list(p, 7), "triangles": tris.tolist(), "domain_per_tri": dom,
        "n_vertices": int(p.shape[0]), "n_triangles": int(n_tri),
        "temperature_per_node": _list(t, 3),
        "T_min": float(np.min(t)), "T_max": float(np.max(t)),
        "part_names": meta.get("part_names") or {},
        "outlines": _thermal_outlines(d),
        # a sector answer is stored as the sector (the live tab tiles it on arrival); the count rides along so the Thermal tab
        # can do the same - 1 for a full-ring record and for one written before the count was kept
        "n_sectors": int(meta.get("n_sectors") or 1),
    }
    views = ["temp"]
    hf = d.get("heat_flux_per_tri")
    if hf is not None:
        hf = np.asarray(hf, dtype=float)
        if hf.ndim == 2 and hf.shape[0] == n_tri and hf.shape[1] == 2:
            out["heat_flux_per_tri"] = _list(_sig(hf))
            out["flux_mag_per_tri"] = _list(_sig(np.hypot(hf[:, 0], hf[:, 1])))
            views.append("flux")
    out["views"] = views
    return out


def domain_boundary_loops(vertices_mm: Any, triangles: Any, domain: Any, *,
                          rel: float = 2e-4, ndigits: int = 4) -> List[List[List[float]]]:
    """The part outlines of a mesh as its DOMAIN-BOUNDARY EDGES: ``[[[x0, y0], [x1, y1]], ...]`` (mm), one two-point loop
    per edge (the viewers close every loop onto itself, so an unchained edge draws exactly that edge).

    Used for a stored map whose record carries no outlines of its own (records written before 2026-10-26); new records
    store the outlines the live Mechanical tab drew and the viewer uses those.  An edge is an outline when the triangles on
    its two sides belong to different parts, or when it is the outer border.  The vertices are WELDED by coordinate first
    (bucket = ``rel`` x the largest coordinate): the mechanical mesh is SPLIT (interface nodes duplicated, one set per
    part) and a replicated sector answer is the sector copied with its own nodes, so by index a seam between two copies
    would read as a border - the zigzag of radial lines from the rim to the hub (owner screen 2026-10-26).
    """
    import numpy as np
    v = np.asarray(vertices_mm, dtype=float)
    t = np.asarray(triangles, dtype=np.int64)
    d = np.asarray(domain, dtype=np.int64)
    if v.size == 0 or t.size == 0:
        return []
    q = float(np.abs(v).max()) * rel or 1.0
    keys = np.round(v / q).astype(np.int64)
    _, first, ids = np.unique(keys, axis=0, return_index=True, return_inverse=True)
    ids = np.asarray(ids).reshape(-1)
    xy = v[first]
    w = ids[t]
    e = np.concatenate([w[:, [0, 1]], w[:, [1, 2]], w[:, [2, 0]]])
    dom = np.concatenate([d, d, d])
    keep = e[:, 0] != e[:, 1]
    e, dom = e[keep], dom[keep]
    lo, hi = np.minimum(e[:, 0], e[:, 1]), np.maximum(e[:, 0], e[:, 1])
    key = lo * (int(ids.max()) + 1) + hi
    order = np.argsort(key, kind="stable")
    key, lo, hi, dom = key[order], lo[order], hi[order], dom[order]
    first_of = np.concatenate([[True], key[1:] != key[:-1]])
    starts = np.nonzero(first_of)[0]
    counts = np.diff(np.concatenate([starts, [key.size]]))
    d0 = dom[starts]
    d1 = np.where(counts > 1, dom[np.minimum(starts + 1, key.size - 1)], d0)
    draw = (counts == 1) | ((counts == 2) & (d0 != d1)) | (counts > 2)
    a, b = lo[starts][draw], hi[starts][draw]
    return [[[round(float(xy[i, 0]), ndigits), round(float(xy[i, 1]), ndigits)],
             [round(float(xy[j, 0]), ndigits), round(float(xy[j, 1]), ndigits)]] for i, j in zip(a, b)]


def _mech_payload(d: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    import numpy as np
    verts = _xy_mm(d.get("vertices"))
    tris = _tris(d.get("triangles"))
    vm = d.get("vm_per_tri")
    if verts is None or tris is None or vm is None:
        return None
    meta = d.get("meta") or {}
    n_tri = tris.shape[0]
    dom = d.get("domain_per_tri")
    dom = np.asarray(dom, dtype=int).tolist() if dom is not None and len(dom) == n_tri else [0] * n_tri
    case = str(meta.get("case") or "primary")
    case_field: Dict[str, Any] = {"vm_per_tri": _list(_sig(vm))}
    views = ["vm"]
    for key, view in (("s_p1_per_tri", "s1"), ("sf_per_tri", "sf")):
        a = d.get(key)
        if a is not None and len(a) == n_tri:
            case_field[key] = _list(_sig(a))
            views.append(view)
    u = d.get("u_per_node")
    um = d.get("u_mag_per_node")
    if u is not None and len(u) == verts.shape[0]:
        case_field["u_per_node"] = _list(_sig(u))
    if um is not None and len(um) == verts.shape[0]:
        case_field["u_mag_per_node"] = _list(_sig(um))
        views.insert(0, "disp")
    else:
        case_field["u_mag_per_node"] = [0.0] * int(verts.shape[0])
        case_field["u_per_node"] = [[0.0, 0.0]] * int(verts.shape[0])
    ext = float(np.abs(verts).max())
    from motor_ai_sim.duty_fields import unpack_rings
    # the outlines the live Mechanical tab drew (records since 2026-10-26); an older record gets the welded domain boundaries
    rings = unpack_rings(d) or domain_boundary_loops(verts, tris, dom)
    segs = {}
    for name in list(d.keys()):
        if isinstance(name, str) and name.startswith("contact_seg::"):
            arr = np.asarray(d[name], dtype=float).reshape(-1, 4)
            segs[name.split("::", 1)[1]] = _list(arr, 4)
    return {
        "vertices": _list(verts, 5), "triangles": tris.tolist(), "domain_per_tri": dom,
        "part_names": meta.get("part_names") or {}, "outlines": rings, "extent": ext,
        "n_sectors": int(meta.get("n_sectors") or 1), "symmetry_mult": int(meta.get("n_sectors") or 1),
        "contact_segments_per_pair": segs,
        "cases": {case: case_field}, "case": case, "views": views,
    }


_PAYLOADS = {"em": _em_payload, "thermal": _thermal_payload, "rotor_stress": _mech_payload}


_KIND_ALIASES = {"em": "em", "electromagnetic": "em", "magnetic": "em",
                 "thermal": "thermal", "temperature": "thermal",
                 "rotor_stress": "rotor_stress", "mech": "rotor_stress", "mechanical": "rotor_stress", "stress": "rotor_stress"}


def field_kind(name: Any) -> Optional[str]:
    """The stored field kind a request name means (``mech`` -> ``rotor_stress``), or ``None`` for a name nothing is stored under."""
    return _KIND_ALIASES.get(str(name or "").strip().lower())


def with_build_verdict(payload: Dict[str, Any], die: str, cfg_doc: Dict[str, Any], duty: str) -> Dict[str, Any]:
    """``payload`` plus ``build_stale``: is the point's stored result of the configuration's CURRENT build?

    The build-stamp rule the Motors row's chip uses (``family.stored_build_stale``, every spelling of the build - #640),
    so the Thermal and Mechanical tabs never call "older build" a stored map that the row calls current (owner
    2026-11-11).  ``None`` = unknown; the tab then falls back to the geometry fingerprint."""
    from motor_ai_sim.routes import family
    payload["build_stale"] = family.stored_build_stale(family._die_doc_for_sig(die), cfg_doc, duty)
    return payload


#: how far two spellings of one stored temperature may differ (K): the records round to 0.01 .. 0.1
_SAME_TEMP_K = 0.2


def _same_temps(a: Any, b: Any) -> bool:
    """Do two ``{node: degC}`` blocks state the same temperatures?  Every node both name must agree, and one must be named."""
    a, b = (a if isinstance(a, dict) else {}), (b if isinstance(b, dict) else {})
    pairs = [(_num(a[k]), _num(b[k])) for k in ("winding", "stator", "rotor", "magnet") if k in a and k in b]
    pairs = [(x, y) for x, y in pairs if x is not None and y is not None]
    return bool(pairs) and all(abs(x - y) <= _SAME_TEMP_K for x, y in pairs)


def short_time_map(stored: Any, computed_at: Any) -> Optional[Dict[str, Any]]:
    """Which state the stored temperature map of a SHORT-TIME duty shows - or ``None`` when there is nothing to say.

    ``{"state": "steady" | "limited", "part", "limit_c", "time_s", "start_c"}``.  ``steady``: the temperatures the motor
    would settle at if the load never stopped; it reaches the part's limit after ``time_s`` from ``start_c``, so it never
    gets there.  ``limited``: the moment that limit is reached.  Every value is read from the duty's stored records, and only
    from the run the map belongs to: the thermal row has the map's own date, and the coupled row states the map's own
    temperatures (the settled ones or those at the limit).  A continuous duty, or a record that does not state the time, says
    nothing."""
    from motor_ai_sim.duty_class import short_time_info
    stored = stored if isinstance(stored, dict) else {}
    th = stored.get("thermal")
    if not isinstance(th, dict) or not computed_at or th.get("computed_at") != computed_at:
        return None
    state = str(th.get("state") or "steady").lower()
    comps = th.get("components") if isinstance(th.get("components"), dict) else {}
    hottest = {k: v.get("max") for k, v in comps.items() if isinstance(v, dict)}
    at_limit = (th.get("transient_snapshot") or {}).get("node_temps_c") if isinstance(th.get("transient_snapshot"), dict) else None
    for kind in ("coupled", "coupled_limit"):
        row = stored.get(kind) if isinstance(stored.get(kind), dict) else {}
        tl = row.get("time_to_limit") if isinstance(row.get("time_to_limit"), dict) else None
        info = short_time_info({"time_to_limit": tl}) if tl else None
        if not info:
            continue
        cold = tl["starts"]["cold"]
        same = (_same_temps(cold.get("state_at_limit_c"), at_limit) if state == "limited"
                else state == "steady" and _same_temps(tl.get("at_point_c"), hottest))
        if same:
            start = cold.get("start_state_c") if isinstance(cold.get("start_state_c"), dict) else {}
            return {"state": state, "part": info["part"], "limit_c": info["limit_c"], "time_s": info["time_to_limit_s"],
                    "start_c": _num(start.get("winding"))}
    return None


def field_payload(die: str, config: str, duty: str, kind: str) -> Optional[Dict[str, Any]]:
    """The stored field of one duty, shaped like the payload its tab's adapter draws - or ``None`` (not computed).

    ``{"kind", "payload", "provenance", "point"}``; the arrays are rounded (5 significant figures) so a map is
    a few hundred kB of JSON, not megabytes.  The temperature map of a short-time duty also carries ``short_time_map``.
    """
    from motor_ai_sim import duty_fields as df
    kind = field_kind(kind)
    if kind is None:
        return None
    d = df.load(die, config, duty, kind)
    if not d:
        return None
    payload = _PAYLOADS[kind](d)
    if payload is None:
        return None
    meta = d.get("meta") or {}
    rows = (df.have(die, config) or {}).get(duty) or []
    row = next((r for r in rows if r.get("kind") == kind), {})
    out = {"kind": kind, "duty": duty, "payload": payload,
           "provenance": provenance({}, {**meta, "n_triangles": row.get("n_triangles"),
                                          "saved_at": meta.get("saved_at")}),
           "point": _meta_point(meta)}
    if kind == "thermal":
        from motor_ai_sim import duty_results as dr
        state = short_time_map(dr.get(die, config).get(duty), meta.get("computed_at"))
        if state:
            out["short_time_map"] = state
    return out
