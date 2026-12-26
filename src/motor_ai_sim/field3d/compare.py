"""3-D numbers beside the stored 2-D run of the same point.

A row whose 3-D number does not exist says so (``value`` is ``None``); it is never a zero and never an example.  The 2-D side is the electromagnetic run filed
for the duty point, and only when it was made with the current, the angle, the speed and the temperatures of the 3-D run."""
from __future__ import annotations

import math
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple, Union

Partner = Union[None, str, Callable[[Mapping[str, float]], Optional[float]]]


def _load_flux(n: Mapping[str, float]) -> Optional[float]:
    d, q = n.get("psi_d_Wb"), n.get("psi_q_Wb")
    return math.hypot(d, q) if d is not None and q is not None else None


def _henry(key: str) -> Callable[[Mapping[str, float]], Optional[float]]:
    return lambda n: None if n.get(key) is None else n[key] * 1e-3


#: name in the 3-D run, unit on the page, factor to it, 2-D partner, difference in percent or plain
MAIN: Tuple[Tuple[str, str, float, Partner, str], ...] = (
    ("torque_mean_Nm", "N·m", 1.0, "T_em_avg_Nm", "pct"),
    ("torque_ripple_pct", "%", 1.0, "T_ripple_pct", "abs"),
    ("flux_linkage_pm_Wb", "mWb", 1e3, "psi_pm_Wb", "pct"),
    ("flux_linkage_Wb", "mWb", 1e3, _load_flux, "pct"),
    ("emf_phase_rms_V", "V", 1.0, None, "pct"),
    ("inductance_d_H", "mH", 1e3, _henry("Ld_mH"), "pct"),
    ("inductance_q_H", "mH", 1e3, _henry("Lq_mH"), "pct"),
    ("inductance_end_H", "µH", 1e6, None, "pct"),
    ("axial_leakage_pct", "%", 1.0, None, "abs"),
    ("demag_margin_min_T", "T", 1.0, None, "abs"),
)
LOSSES: Tuple[Tuple[str, str], ...] = (("loss_copper_dc_W", "P_cu_dc_W"), ("loss_copper_ac_W", "P_cu_ac_solve_W"), ("loss_iron_stator_W", "P_core_stator_W"),
                                       ("loss_iron_rotor_W", "P_core_rotor_W"), ("loss_magnet_W", "P_mag_W"), ("loss_shaft_W", "P_shaft_W"))
#: below this number of rotor positions per period a ripple is not a final value (the rule of the whole application)
RIPPLE_STEPS = 96


def _near(a: Any, b: Any, rel: float, abs_: float) -> bool:
    try:
        return math.isclose(float(a), float(b), rel_tol=rel, abs_tol=abs_)
    except (TypeError, ValueError):
        return False


def _same_angle(inputs: Mapping[str, Any], theirs: Any) -> bool:
    """The page's angle, or for a generator the solved one that is 180 degrees further."""
    try:
        d = float(theirs) - float(inputs["gamma_deg"])
    except (KeyError, TypeError, ValueError):
        return False
    turns = (0.0, 180.0) if str(inputs.get("mode") or "motor").lower() == "generator" else (0.0,)
    return any(abs((d - t + 180.0) % 360.0 - 180.0) <= 0.06 for t in turns)


def same_point(inputs: Mapping[str, Any], numbers: Mapping[str, Any]) -> bool:
    if not (_near(inputs.get("current_A_rms"), numbers.get("I_phase_rms_A"), 5e-3, 5e-3) and _same_angle(inputs, numbers.get("gamma_deg"))
            and _near(inputs.get("rpm"), numbers.get("rpm"), 1e-3, 0.5)):
        return False
    for mine, theirs in (("coil_temp_c", "coil_temp_C"), ("magnet_temp_c", "magnet_temp_used_c")):
        if inputs.get(mine) is not None and numbers.get(theirs) is not None and not _near(inputs[mine], numbers[theirs], 0, 0.6):
            return False
    return True


def stored_2d(inputs: Mapping[str, Any], machine: Optional[str] = None) -> Dict[str, Any]:
    """``{"numbers", "computed_at", "daxis_deg", "checked"}`` of the 2-D run filed for this duty, or ``{"missing": reason}``: ``no_duty``, ``no_run``,
    ``other_motor`` (its geometry, materials or winding are not those of the 3-D run), ``other_point``.  ``checked`` is False when one side has no print."""
    die, cfg, duty = inputs.get("die"), inputs.get("config"), inputs.get("duty")
    if not (die and cfg and duty):
        return {"missing": "no_duty"}
    from motor_ai_sim import duty_results
    row = ((duty_results.get(str(die), str(cfg)) or {}).get(str(duty)) or {}).get("em_run") or {}
    numbers = {k: v for k, v in (row.get("numbers") or {}).items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
    if not numbers:
        return {"missing": "no_run"}
    theirs = row.get("geometry_fingerprint_v2")
    if machine and theirs and machine != theirs:
        return {"missing": "other_motor"}
    if not same_point(inputs, numbers):
        return {"missing": "other_point"}
    return {"numbers": numbers, "computed_at": row.get("computed_at"), "daxis_deg": numbers.get("daxis_deg"), "checked": bool(machine and theirs)}


def _row(key: str, unit: str, v3: Optional[float], v2: Optional[float], diff: str, notes: List[str]) -> Dict[str, Any]:
    out: Dict[str, Any] = {"key": key, "unit": unit, "value": v3, "ref": v2, "diff": None, "diff_unit": "%" if diff == "pct" else unit, "notes": notes}
    if v3 is not None and v2 is not None:
        out["diff"] = (100.0 * (v3 - v2) / abs(v2) if v2 else None) if diff == "pct" else v3 - v2
    return out


def tables(doc: Mapping[str, Any], two_d: Mapping[str, Any]) -> Dict[str, Any]:
    n3 = {k: float(v["value"]) for k, v in (doc.get("numbers") or {}).items() if isinstance(v, Mapping) and isinstance(v.get("value"), (int, float))}
    n2: Mapping[str, float] = two_d.get("numbers") or {}
    if "axial_leakage_pct" not in n3 and "gap_spill" in n3:
        n3["axial_leakage_pct"] = 100.0 * (1.0 - n3["gap_spill"])
    angles = len(doc.get("states") or [])
    main = []
    for key, unit, k, partner, diff in MAIN:
        v2 = partner(n2) if callable(partner) else n2.get(partner) if partner else None
        notes: List[str] = [] if partner else ["no_partner"]
        if key == "torque_ripple_pct":
            if v2 is not None and float(n2.get("n_steps_per_period") or 0) < RIPPLE_STEPS:
                v2, notes = None, notes + ["ref_few_steps"]
            if key in n3 and angles < RIPPLE_STEPS:
                notes.append("few_angles")
        v3 = n3.get(key)
        main.append(_row(key, unit, None if v3 is None else v3 * k, None if v2 is None else v2 * k, diff, notes))
    shown = {k for k, *_ in MAIN} | {k for k, _ in LOSSES} | {"gap_spill", "loss_total_W"}
    extra = [{"key": k, "unit": "", "value": v, "ref": None, "diff": None, "diff_unit": "", "notes": ["other"]} for k, v in sorted(n3.items()) if k not in shown]
    losses = [_row(k, "W", n3.get(k), n2.get(p), "pct", []) for k, p in LOSSES]
    v = [r["value"] for r in losses]
    ref = [r["ref"] for r in losses]
    total = _row("loss_total_W", "W", None if None in v else sum(v), None if None in ref else sum(ref), "pct", ["not_complete"] if None in v else [])
    return {"main": main + extra, "losses": losses, "total": total, "two_d": {k: two_d[k] for k in ("missing", "computed_at", "checked") if two_d.get(k) is not None}}
