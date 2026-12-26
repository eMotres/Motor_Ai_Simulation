"""What the application says today about one duty: losses by part with their source, temperatures, cooling.  Read from the stored results, nothing is calculated."""
from __future__ import annotations

import math
from typing import Any, Dict, List, Mapping, Optional

#: part -> key of the stored duty; ``source`` is a word the page translates
_LOSSES = (("copper", "p_stranded_w", "em"), ("sheet", "p_core_w", "em"), ("magnets", "p_mag_w", "em"), ("shaft", "p_shaft_w", "em"), ("sleeve", "p_sleeve_w", "em"), ("solid", "p_solid_rest_w", "em"),
           ("air_friction", "p_windage_w", "formula"), ("bearings", "p_bearings_w", "formula"))
#: magnets, shaft and sleeve are stored one by one and as their sum, each rounded to 0.1 W: a smaller rest than this is rounding
_ROUNDING_W = 0.2
_PARTS = ("winding", "magnet", "housing", "bearing", "stator", "rotor", "shaft")


def _num(v: Any) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def _first(*values: Any) -> Optional[float]:
    """The first one that is a number: 0 is one."""
    return next((x for x in map(_num, values) if x is not None), None)


def _rest(em: Mapping[str, Any]) -> Optional[float]:
    """Of the stored sum of the solid parts of the rotor what no part of its own accounts for: all of it in an older result, which has the sum alone."""
    whole, parts = _num(em.get("p_solid_w")), [_num(em.get(k)) for k in ("p_mag_w", "p_shaft_w", "p_sleeve_w")]
    rest = None if whole is None else whole - sum(x for x in parts if x is not None)
    return round(rest, 1) if rest is not None and rest > (_ROUNDING_W if parts[0] is not None else 0.0) else None


def _sleeve(cfg: Mapping[str, Any], duty: str) -> Optional[float]:
    """The view of a motor leaves the loss of the sleeve out; the duty itself has it."""
    d = next((d for d in cfg.get("duties") or [] if isinstance(d, dict) and d.get("name") == duty), {})
    return next((w for w in (_num((d.get(k) or {}).get("P_sleeve_W")) for k in ("result", "summary")) if w is not None), None)


def of_row(row: Mapping[str, Any]) -> Dict[str, Any]:
    """From one duty of ``development.motors.motor_view_for`` (the numbers the Motors page shows)."""
    em, cmp_, th, op = (row.get(k) or {} for k in ("electromagnetic", "comparison", "thermal", "operating_point"))
    losses: List[Dict[str, Any]] = []
    em = {**em, "p_solid_rest_w": _rest(em)}
    for part, key, source in _LOSSES:
        w = _num(em.get(key))
        if w is not None and not (part in ("shaft", "sleeve") and w == 0):
            losses.append({"part": part, "watts": w, "source": source})
    mech = _num(em.get("loss_mech_w"))
    if mech is not None and not any(x["part"] in ("air_friction", "bearings") for x in losses):
        losses.append({"part": "mechanical", "watts": mech, "source": "formula"})
    temps = {p: _num((cmp_.get("temperatures_c") or {}).get(p)) for p in _PARTS}
    dt = th.get("duty_temps") or {}
    temps["bearing"] = _first(temps["bearing"], dt.get("bearing_c"), cmp_.get("bearing_temp_c"))
    temps["housing"] = _first(temps["housing"], dt.get("housing_c"))
    means = {"winding": _num(dt.get("winding_c")), "magnet": _num(dt.get("magnet_c"))}
    return {"duty": row.get("duty"), "rpm": _first(em.get("rpm"), op.get("rpm")), "current_a": _first(em.get("i_phase_rms_a"), op.get("current_arms")), "torque_nm": _num(cmp_.get("torque_nm")),
            "losses": losses, "loss_w": round(sum(x["watts"] for x in losses), 3) if losses else None,
            "temperatures": [{"part": p, "max_c": temps[p], "mean_c": means.get(p)} for p in _PARTS if temps[p] is not None or means.get(p) is not None],
            "air_speed_ms": _num(th.get("cooling_air_speed_mps")), "air_temp_c": _num(th.get("ambient_c")), "computed_at": (th.get("provenance") or {}).get("computed_at"),
            "stale": row.get("build_stale")}


#: ways of cooling whose motor has a housing, in the words of the thermal settings
_HOUSED = ("robotics", "housing", "water", "liquid")


def _open(die: str, config: str, cfg: Mapping[str, Any], duty: str) -> Optional[bool]:
    """Whether air is blown through the motor: not when its thermal settings say that it has a housing (the solver reads them and calculates closed ends then), else as its stored
    temperatures were calculated, without them as the settings say; ``None`` = nobody has said it."""
    from motor_ai_sim import duty_results
    from motor_ai_sim.coupled_continuous_rating import cooling_from_duty_thermal
    d = next((d for d in cfg.get("duties") or [] if isinstance(d, dict) and d.get("name") == duty), {})
    card = {k: v for x in (cfg.get("thermal_defaults"), d.get("thermal")) if isinstance(x, dict) for k, v in x.items()}
    frame = str(card.get("frame") or ("housed" if card.get("coolMode") in _HOUSED else ""))
    if frame not in ("", "open"):
        return False
    kept = (duty_results.get(die, config) or {}).get(duty) or {}
    for kind in ("thermal", "coupled"):
        th = kept.get(kind)
        if isinstance(th, dict) and isinstance(th.get("cooling"), dict):
            return cooling_from_duty_thermal(th).get("frame") == "open"
    return True if frame else None


def of_duty(die: str, config: str, path: Any, cfg: Dict[str, Any], duty: str, authorization: Optional[str]) -> Dict[str, Any]:
    """``KeyError`` when the configuration has no such duty."""
    from motor_ai_sim.development import motors
    view = motors.motor_view_for(die, config, path, cfg, authorization)
    for row in view.get("duties") or []:
        if row.get("duty") == duty:
            return {**of_row({**row, "electromagnetic": {"p_sleeve_w": _sleeve(cfg, duty), **(row.get("electromagnetic") or {})}}), "open": _open(die, config, cfg, duty)}
    if duty in {str(d.get("name")) for d in cfg.get("duties") or [] if isinstance(d, dict)}:
        return {**of_row({"duty": duty}), "open": _open(die, config, cfg, duty)}
    raise KeyError(duty)
