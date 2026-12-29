"""3-D numbers beside the stored 2-D run of the same point.

A row whose 3-D number does not exist says so (``value`` is ``None``); it is never a zero and never an example.  The 2-D side is the electromagnetic run filed
for the duty point, else the result the catalogue motor carries for it, and only when it was made with the current, the angle, the speed and the magnet
temperature of the 3-D run.  Another copper temperature does not change the field: then only the copper losses stay without a 2-D number."""
from __future__ import annotations

import math
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple, Union

from . import card2d

Partner = Union[None, str, Callable[[Mapping[str, float]], Optional[float]]]


def _load_flux(n: Mapping[str, float]) -> Optional[float]:
    d, q = n.get("psi_d_Wb"), n.get("psi_q_Wb")
    return math.hypot(d, q) if d is not None and q is not None else None


def _henry(key: str) -> Callable[[Mapping[str, float]], Optional[float]]:
    return lambda n: None if n.get(key) is None else n[key] * 1e-3


def _of_the_terminals(key: str) -> Callable[[Mapping[str, float]], Optional[float]]:
    """Read off the solved waveform, where the result has it."""
    return lambda n: n.get(key + "_solved_V", n.get(key + "_V"))


def _at_the_shaft(key: str, k: float = 1.0) -> Callable[[Mapping[str, float]], Optional[float]]:
    """Only of a result that keeps to the rule of :mod:`motor_ai_sim.shaft_convention`: an older one counts the losses elsewhere."""
    return lambda n: k * n[key] if n.get(key) is not None and n.get("P_shaft_drag_W") is not None else None


def _taken_off(n: Mapping[str, float]) -> Optional[float]:
    """The share of the torque that the application takes off for the ends, in percent."""
    return 100.0 * (1.0 - n["shaft_k3d"]) if n.get("shaft_k3d") else None


def _copper_dc(n: Mapping[str, float]) -> Optional[float]:
    if n.get("P_cu_dc_W") is not None:
        return n["P_cu_dc_W"]
    i, ohm = n.get("I_winding_rms_A", n.get("I_phase_rms_A")), n.get("R_phase_ohm")          # the resistance of a winding goes with its current, not with that of the lead
    return 3.0 * i * i * ohm if i is not None and ohm is not None else None


def _copper_ac(n: Mapping[str, float]) -> Optional[float]:
    """What the 2-D run solved on top of the resistance; a catalogue result keeps only the sum of both, with the current round a closed delta in it."""
    if n.get("P_cu_ac_solve_W") is not None:
        return n["P_cu_ac_solve_W"]
    dc, all_of_it = _copper_dc(n), n.get("P_stranded_W")
    return max(0.0, all_of_it - dc - (n.get("P_cu_circulating_W") or 0.0)) if dc is not None and all_of_it is not None else None


#: name in the 3-D run, unit on the page, factor to it, 2-D partner, difference in percent or plain
MAIN: Tuple[Tuple[str, str, float, Partner, str], ...] = (
    ("torque_mean_Nm", "N·m", 1.0, "T_em_avg_Nm", "pct"),
    ("torque_ripple_pct", "%", 1.0, "T_ripple_pct", "abs"),
    ("flux_linkage_pm_Wb", "mWb", 1e3, "psi_pm_Wb", "pct"),
    ("flux_linkage_Wb", "mWb", 1e3, _load_flux, "pct"),
    ("emf_phase_rms_V", "V", 1.0, None, "pct"),
    ("voltage_line_peak_V", "V", 1.0, _of_the_terminals("V_line_peak"), "pct"),
    ("voltage_line_rms_V", "V", 1.0, _of_the_terminals("V_line_rms"), "pct"),
    ("inductance_d_H", "µH", 1e6, _henry("Ld_mH"), "pct"),
    ("inductance_q_H", "µH", 1e6, _henry("Lq_mH"), "pct"),
    ("inductance_end_H", "µH", 1e6, None, "pct"),
    ("axial_leakage_pct", "%", 1.0, None, "abs"),
    ("torque_leakage_pct", "%", 1.0, _taken_off, "abs"),
    ("magnet_lost_pct", "%", 1.0, "magnet_lost_pct", "abs"),
    ("demag_margin_min_T", "T", 1.0, None, "abs"),
    ("demag_volume_pct", "%", 1.0, None, "abs"),
)
LOSSES: Tuple[Tuple[str, Partner], ...] = (("loss_copper_dc_W", _copper_dc), ("loss_copper_ac_W", _copper_ac), ("loss_iron_stator_W", "P_core_stator_W"),
                                       ("loss_iron_rotor_W", "P_core_rotor_W"), ("loss_magnet_W", "P_mag_W"), ("loss_shaft_W", "P_shaft_W"))
#: only a closed delta has it: the row behind the copper losses of the others
ROUND_THE_DELTA: Tuple[str, Partner] = ("loss_copper_circulating_W", "P_cu_circulating_W")
#: a sleeve that conducts has currents nobody calculates in 3-D yet: its row stays empty and with it the total; so it is when nobody knows whether it conducts
SLEEVE: Tuple[str, Partner] = ("loss_sleeve_W", "P_sleeve_W")
OPEN_SLEEVE = ("sleeve_currents_missing", "sleeve_conductivity_unknown")
#: what a run names as left out of its losses when it does not say so itself
LEFT_OUT = ("bearings", "air", "housing", "leads", "inverter")
#: read off linkages of a field without eddy currents, with the resistance for direct current on top
VOLTAGES = ("voltage_line_peak_V", "voltage_line_rms_V")
#: what comes out at the shaft, once every loss is known: name, unit, 2-D partner, difference in percent or plain
SHAFT: Tuple[Tuple[str, str, Partner, str], ...] = (
    ("power_shaft_W", "W", _at_the_shaft("P_mech_W"), "pct"),
    ("efficiency_pct", "%", _at_the_shaft("efficiency", 100.0), "abs"),
)
#: these brake the rotor, the others are paid at the terminals; of the eddy currents, in the strips too, a run may know better (``taken_from_the_rotor_W``)
BRAKES = ("loss_iron_stator_W", "loss_iron_rotor_W", "loss_magnet_W", "loss_shaft_W")
#: loss of a sheet steel -> the part it is in
STEEL = {"loss_iron_stator_W": "stator", "loss_iron_rotor_W": "rotor"}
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
    mine, theirs = inputs.get("magnet_temp_c"), numbers.get("magnet_temp_used_c")
    if mine is None:                                         # nothing typed = the magnet as its card gives it
        mine = numbers.get("magnet_card_temp_c")
    return mine is None or theirs is None or _near(mine, theirs, 0, 0.6)


def stored_2d(inputs: Mapping[str, Any], machine: Optional[str] = None, geometry: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """``{"numbers", "computed_at", "daxis_deg", "checked", "source"}`` of the 2-D result of this duty point, or ``{"missing": reason}``: ``no_duty``,
    ``no_run``, ``older_coils`` (solved before 26 Dec 2026 with the coils on the teeth between the wound ones: said first, whatever else differs),
    ``other_motor`` (its geometry, materials or winding are not those of the 3-D run; ``differs`` names what is otherwise than in the catalogue),
    ``unequal_sets`` (the two sets of its winding carry unequal currents), ``other_drive`` (its current is no sine), ``other_point``.  ``checked`` is False when it cannot be said which motor it is of.  ``source``: ``run`` = the last 2-D run of the point, ``card`` = the
    result stored with the catalogue motor.  The position of the d axis belongs to the motor, not to the point: a run of the same motor gives it whatever its
    current was."""
    if not (inputs.get("die") and inputs.get("config") and inputs.get("duty")):
        return {"missing": "no_duty"}
    run = _filed(inputs, machine, geometry)
    if "missing" not in run:
        return run
    card = card2d.stored(inputs, geometry)
    if "missing" not in card:
        card = {**card, "source": "card"} if same_point(inputs, card["numbers"]) else {"missing": "other_point"}
    out = card if "missing" not in card or run["missing"] == "no_run" else {"missing": run["missing"]}
    if out.get("missing") == "other_motor":
        named = card2d.differs(inputs, geometry)
        out = {**out, "differs": named} if named else out
    axis = run.get("daxis_deg") if run.get("daxis_deg") is not None else (out.get("numbers") or {}).get("daxis_deg")
    return out if axis is None else {**out, "daxis_deg": axis}


def _filed(inputs: Mapping[str, Any], machine: Optional[str], geometry: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    die, cfg, duty = inputs["die"], inputs["config"], inputs["duty"]
    from motor_ai_sim import duty_results
    row = ((duty_results.get(str(die), str(cfg)) or {}).get(str(duty)) or {}).get("em_run") or {}
    numbers = {k: v for k, v in (row.get("numbers") or {}).items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
    if not numbers:
        return {"missing": "no_run"}
    theirs = row.get("geometry_fingerprint_v2")
    other = bool(machine and theirs and machine != theirs)
    checked = bool(machine and theirs) and not other
    axis = {"daxis_deg": numbers["daxis_deg"]} if checked and numbers.get("daxis_deg") is not None else {}
    from motor_ai_sim.simulation.geometry_2d import older_coils, slots_of
    if older_coils(slots_of(dict(geometry or {})), (row.get("text") or {}).get("coil_placement")):
        return {"missing": "older_coils", **axis}            # its d axis still says where the axis is: the caller turns it into today's slots
    if other:
        return {"missing": "other_motor"}
    if card2d.unequal_sets({**numbers, **(row.get("text") or {})}):
        return {"missing": "unequal_sets", **axis}
    if not card2d.a_sine((row.get("text") or {}).get("drive")):
        return {"missing": "other_drive", **axis}
    if not same_point(inputs, numbers):
        return {"missing": "other_point", **axis}
    return {"numbers": numbers, "computed_at": row.get("computed_at"), "daxis_deg": numbers.get("daxis_deg"), "checked": checked, "source": "run"}


def _row(key: str, unit: str, v3: Optional[float], v2: Optional[float], diff: str, notes: List[str]) -> Dict[str, Any]:
    out: Dict[str, Any] = {"key": key, "unit": unit, "value": v3, "ref": v2, "diff": None, "diff_unit": "%" if diff == "pct" else unit, "notes": notes}
    if v3 is not None and v2 is not None:
        out["diff"] = (100.0 * (v3 - v2) / abs(v2) if v2 else None) if diff == "pct" else v3 - v2
    return out


def _partner(p: Partner, n2: Mapping[str, float]) -> Optional[float]:
    return p(n2) if callable(p) else n2.get(p) if p else None


def _shaft_side(n3: Mapping[str, float], total: Optional[float], inputs: Mapping[str, Any], n2: Mapping[str, float], warm: bool,
                taken: Optional[Mapping[str, float]]) -> List[Dict[str, Any]]:
    """Power at the shaft and efficiency by the rule of the whole application, empty while a loss is missing.  The solved torque holds none of the losses: the
    currents that make them are not in the field it is taken from.  A generator's torque is quoted positive, here and in 2-D.  ``taken``: what of the losses by
    eddy currents brakes the rotor.  A run from before that question gets no difference from 2-D, whose torque holds that drag."""
    rpm, sign = inputs.get("rpm"), -1.0 if str(inputs.get("mode") or "motor").lower() == "generator" else 1.0
    if total is None or n3.get("torque_mean_Nm") is None or not rpm:
        return []
    from motor_ai_sim.shaft_convention import balance
    b = balance(t_field_nm=sign * n3["torque_mean_Nm"], rpm=float(rpm), k=None, d_w=sum({**n3, **(taken or {})}[k] for k in BRAKES) + (taken or {}).get("loss_copper_ac_W", 0.0), p_loss_w=total)
    mine, out = {"power_shaft_W": b["P_mech_W"], "efficiency_pct": 100.0 * b["efficiency"]}, []
    for key, unit, partner, diff in SHAFT:
        ref, notes = _partner(partner, n2), ["shaft_side" if taken is None else "shaft_side_eddies"]
        if ref is not None and warm and key == "efficiency_pct":
            ref, notes = None, notes + ["ref_other_temp"]
        if ref is not None and n2.get("shaft_k3d"):
            notes.append("ref_end_factor")
        row = _row(key, unit, mine[key], ref, diff, notes)
        out.append(row if taken is not None else {**row, "diff": None})
    return out


def _sleeve(doc: Mapping[str, Any]) -> Tuple[bool, bool]:
    """``(is its loss open, because the run never asked)``.  A run says itself what it found out about its sleeve.  One of a version from before that question has a
    sleeve and not a word about it: the total it was filed with may lack a loss, and today's card says nothing about the material of that day."""
    warning_codes = {w.get("code") if isinstance(w, Mapping) else w
                     for w in (doc.get("warnings") or ())}
    if set(OPEN_SLEEVE) & warning_codes:
        return True, False
    silent = "sleeve_conductivity_S_m" not in (doc.get("solver") or {})
    never = doc.get("solve_type") == "period" and silent and float((doc.get("geometry") or {}).get("sleeve_thickness") or 0.0) > 0.0
    return never, never


def tables(doc: Mapping[str, Any], two_d: Mapping[str, Any]) -> Dict[str, Any]:
    n3 = {k: float(v["value"]) for k, v in (doc.get("numbers") or {}).items() if isinstance(v, Mapping) and isinstance(v.get("value"), (int, float))}
    n2: Mapping[str, float] = two_d.get("numbers") or {}
    kept = n3.get("k_flux", n3.get("gap_spill"))             # flux linkage of the magnets with the ends / of the same section without ends
    if "axial_leakage_pct" not in n3 and kept is not None:
        n3["axial_leakage_pct"] = 100.0 * (1.0 - kept)
    section = (doc.get("solver") or {}).get("section_torque_Nm")                             # the same mesh and the same currents without ends
    if section and "torque_mean_Nm" in n3 and (doc.get("inputs") or {}).get("current_A_rms"):
        n3["torque_leakage_pct"] = 100.0 * (1.0 - n3["torque_mean_Nm"] / float(section))
    angles = len(doc.get("states") or [])
    main = []
    for key, unit, k, partner, diff in MAIN:
        v2 = _partner(partner, n2)
        notes: List[str] = ["knee"] if key.startswith("demag_") else ["lost"] if key == "magnet_lost_pct" else ["ends_torque"] if key == "torque_leakage_pct" else [] if partner else ["no_partner"]
        if v2 is not None and doc.get("solve_type") == "no_load" and key in ("inductance_d_H", "inductance_q_H"):
            v2, notes = None, notes + ["ref_at_current"]     # the 2-D ones are those of the point under load, where the iron is more saturated
        if key == "torque_ripple_pct":
            if v2 is not None and float(n2.get("n_steps_per_period") or 0) < RIPPLE_STEPS:
                v2, notes = None, notes + ["ref_few_steps"]
            if key in n3:
                notes += ["sampled"] + (["few_angles"] if angles < RIPPLE_STEPS else [])
        v3 = n3.get(key)
        if key == "torque_leakage_pct" and v2 is not None:
            notes.append("ref_end_share")
        if key in VOLTAGES and v3 is not None:
            notes.append("voltage_model")
        main.append(_row(key, unit, None if v3 is None else v3 * k, None if v2 is None else v2 * k, diff, notes))
    delta = str((doc.get("inputs") or {}).get("star_delta") or "").lower().startswith("d")
    open_sleeve, never_asked = _sleeve(doc)
    of = LOSSES[:2] + ((ROUND_THE_DELTA,) if delta else ()) + LOSSES[2:] + ((SLEEVE,) if open_sleeve else ())
    shown = {k for k, *_ in MAIN} | {k for k, _ in of} | {"gap_spill", "k_flux", "loss_total_W"}
    extra = [{"key": k, "unit": "", "value": v, "ref": None, "diff": None, "diff_unit": "", "notes": ["other"]} for k, v in sorted(n3.items()) if k not in shown]
    mine, theirs = (doc.get("inputs") or {}).get("coil_temp_c"), n2.get("coil_temp_C")
    warm = mine is not None and theirs is not None and not _near(mine, theirs, 0, 0.6)      # copper losses of two temperatures are not compared
    losses, how = [], doc.get("solver") or {}
    for k, p in of:
        other = warm and k.startswith("loss_copper")
        notes = ["ref_other_temp"] if other else []
        if k == "loss_copper_ac_W" and k in n3 and how.get("copper_beyond_dc_in_end_turns_W") is not None:
            notes.append("copper_ac_parts")
        if k == "loss_magnet_W" and n3.get(k) and how.get("magnet_slices"):
            notes.append("magnet_slices")
        if k in n3 and k in STEEL and how.get("sheets_across_W") is not None:
            notes.append("sheet_currents")
        if k in n3 and STEEL.get(k) in (how.get("sheet_resistivity_assumed") or []):
            notes.append("sheet_resistivity")
        if k == "loss_shaft_W" and n3.get(k) and how.get("shaft_conductivity_S_m"):
            notes.append("shaft_currents")
        if k == SLEEVE[0] and never_asked:
            notes.append("sleeve_not_asked")
        losses.append(_row(k, "W", n3.get(k), None if other else _partner(p, n2), "pct", notes))
    v = [r["value"] for r in losses]
    ref = [r["ref"] for r in losses]
    open_ = ["not_complete"] if None in v else [] if how.get("converged") is True else ["not_settled"]         # a run that does not vouch for itself has no total
    if never_asked:
        open_.append("sleeve_not_asked")
    total = _row("loss_total_W", "W", None if open_ else sum(v), None if None in ref else sum(ref), "pct", open_)
    said = {k: two_d[k] for k in ("missing", "differs", "computed_at", "checked", "source") if two_d.get(k) is not None}
    if n2.get("shaft_k3d"):
        said["end_factor"] = n2["shaft_k3d"]
    return {"main": main + extra, "losses": losses, "total": total, "two_d": said,
            "shaft": _shaft_side(n3, total["value"], doc.get("inputs") or {}, n2, warm, how.get("taken_from_the_rotor_W")),
            "left_out": [] if total["value"] is None else list(how.get("left_out") or LEFT_OUT)}
