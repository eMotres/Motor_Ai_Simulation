"""THE MOTOR SPECIFICATION TABLE of a production (owner 2026-12-08: the factory asked for "a motor specification table").

Generated from the catalog motor the production is linked to (``die`` / ``config``), never typed and never uploaded:
one vertical table in the factory's own layout - the Peak point, the Optimal (continuous, rated) point and the motor data - read from the stored duties and the
configuration, the same numbers the datasheet carries.  No prices.  Every label is English with its Chinese mirror, so the
page and the Excel export read in either language.

Which duty is which (no duty is invented):

* ``optimal`` (the rated duty): a continuous duty - the duty named ``rated...`` unless its stored coupled record says short-time and the
  configuration has a continuous one (``duty_class.prefer_continuous``); else the first duty named ``continuous`` /
  ``nominal`` / ``optimal``; else the first duty the coupled record classifies as continuous.  None otherwise.
* ``peak``: the duty named ``peak...`` (the first one); else None.

A duty that was never computed has no column; one saved below 96 steps per electrical period is marked (a final point
is solved at 96 or more); one whose stored build stamp is not the configuration's current build is marked "computed on an
older build".  Pure functions over the catalog documents: no I/O here (``motor_spec_routes`` loads them).
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

FINAL_MIN_STEPS = 96

#: key -> (English, Chinese, unit, decimals).  The wording and the order are the factory's own sheet (owner 2026-12-08); the unit is part of the label.
LABELS: Dict[str, Tuple[str, str, str, int]] = {
    "power_W": ("Power (W)", "功率 (W)", "W", 0),
    "torque_Nm": ("Torque (Nm)", "扭矩 (Nm)", "Nm", 2),
    "speed_rpm": ("Rotation speed (rpm)", "转速 (rpm)", "rpm", 0),
    "efficiency_pct": ("Efficiency (%)", "效率 (%)", "%", 1),
    "v_min_V": ("Minimal Battery Voltage (V)", "最低电池电压 (V)", "V", 1),
    "i_phase_A": ("Phase Current RMS (A)", "相电流有效值 (A)", "A", 1),
    "power_per_mass_kW_kg": ("Power per mass (kW/kg)", "功率质量比 (kW/kg)", "kW/kg", 2),
    "torque_per_mass_Nm_kg": ("Torque per mass (Nm/kg)", "扭矩质量比 (Nm/kg)", "Nm/kg", 2),
    "loss_W": ("Losses (W)", "损耗 (W)", "W", 1),
    "j_A_mm2": ("Phase current density (Arms/mm^2)", "相电流密度 (Arms/mm^2)", "Arms/mm^2", 1),
    "active_mass_kg": ("Motor Active material Mass (kg)", "电机有效材料质量 (kg)", "kg", 3),
    "max_speed_rpm": ("Max Rotation Speed (rpm)", "最高转速 (rpm)", "rpm", 0),
    "stack_mm": ("Lamination length (mm)", "叠片长度 (mm)", "mm", 1),
    "poles": ("Number of poles", "极数", "", 0),
    "slots": ("Number of slots", "槽数", "", 0),
    "cooling": ("Cooling system", "冷却方式", "", 0),
    "turns": ("Wire turns", "绕组匝数", "", 0),
    "wires_parallel": ("Wire in parallel", "并绕线数", "", 0),
    "wire_height_mm": ("Wire height (mm)", "线高 (mm)", "mm", 3),
    "wire_width_mm": ("Wire width (mm)", "线宽 (mm)", "mm", 3),
    # a motor BUILT with round wire of the modelled copper area (built_conductor): the bare diameter instead of width and height
    "wire_diameter_mm": ("Wire diameter, round, bare (mm)", "圆线裸线直径 (mm)", "mm", 3),
    "phase_section_mm2": ("Phase cross section (mm^2)", "相截面积 (mm^2)", "mm^2", 2),
    "ripple_pct": ("Torque Pulsation (Continuous) (%)", "转矩脉动（连续工况）(%)", "%", 1),
    "kv_rpm_V": ("Motor velocity constant KV (rpm/V)", "电机转速常数 KV (rpm/V)", "rpm/V", 1),
}

DUTY_KEYS = ("power_W", "torque_Nm", "speed_rpm", "efficiency_pct", "v_min_V", "i_phase_A", "power_per_mass_kW_kg",
             "torque_per_mass_Nm_kg", "loss_W", "j_A_mm2")
DATA_KEYS = ("active_mass_kg", "max_speed_rpm", "stack_mm", "poles", "slots", "cooling", "turns", "wires_parallel",
             "wire_height_mm", "wire_width_mm", "phase_section_mm2", "ripple_pct", "kv_rpm_V")

#: the three named parts of the sheet (a blank row sits before the second and the third)
SECTION_TITLES = {"peak": ("Peak", "峰值"), "optimal": ("Optimal (continuous)", "最佳（连续）"), "data": ("Motor data", "电机数据")}
MOTOR_LABEL = ("Motor", "电机")

#: words a text value may carry (``status`` of a row) -> (English, Chinese)
STATUS_WORDS = {
    "not_reached": ("not reached", "未达到"),
    "not_solved": ("not solved", "未计算"),
}
COOLING_ZH = {"air": "风冷", "liquid": "液冷", "water": "水冷", "oil": "油冷"}

_RATED_NAMES = ("rated", "continuous", "nominal", "optimal")


def _g(node: Any, *paths: str) -> Any:
    """First present value along dotted paths like ``summary.T_em_avg_Nm``."""
    for p in paths:
        cur = node
        for part in p.split("."):
            if not isinstance(cur, Mapping):
                cur = None
                break
            cur = cur.get(part)
        if cur is not None:
            return cur
    return None


def _f(v: Any) -> Optional[float]:
    if isinstance(v, bool) or v is None:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _computed(d: Mapping[str, Any], coupled: Mapping[str, Any]) -> bool:
    return bool((isinstance(d.get("summary"), Mapping) and d["summary"]) or (isinstance(d.get("result"), Mapping) and d["result"])
                or (coupled or {}).get(str(d.get("name") or "")))


def pick_duties(duties: Sequence[Mapping[str, Any]], classes: Mapping[str, Optional[Mapping[str, Any]]]
                ) -> Tuple[Optional[Mapping[str, Any]], Optional[Mapping[str, Any]]]:
    """``(peak, rated)`` duty entries (either may be None) out of the computed, non-test ``duties``."""
    from motor_ai_sim import duty_class as _dcl
    by_name = {str(d.get("name") or ""): d for d in duties}
    names = list(by_name)
    peak = next((by_name[n] for n in names if "peak" in n.lower()), None)
    rated_name: Optional[str] = None
    first_rated = next((n for n in names if n.lower().startswith("rated")), None)
    if first_rated:
        rated_name = _dcl.prefer_continuous(first_rated, classes, names)
    if rated_name is None:
        rated_name = next((n for n in names if any(n.lower().startswith(w) for w in _RATED_NAMES)), None)
    if rated_name is None:
        rated_name = next((n for n in names if (classes.get(n) or {}).get("duty_class") == _dcl.CONTINUOUS
                           and by_name[n] is not peak), None)
    rated = by_name.get(rated_name) if rated_name else None
    return (peak, rated) if peak is not rated else (peak, None)


def _power_W(d: Mapping[str, Any]) -> Optional[float]:
    kw = _f(d.get("power_kw"))
    if kw is not None:
        return kw * 1000.0
    w = _f(_g(d, "summary.P_mech_W"))
    if w is None:
        return None
    return w if _g(d, "summary.shaft_convention") == "fe_on_shaft_k3d_v1" else abs(w)


def _steps(d: Mapping[str, Any]) -> Optional[int]:
    mesh = d.get("mesh") if isinstance(d.get("mesh"), Mapping) else {}
    for v in (mesh.get("sim.stepsPP"), _g(d, "summary.n_steps_per_period")):
        x = _f(v)
        if x is not None and x > 0:
            return int(round(x))
    return None


def _duty_meta(d: Mapping[str, Any], cls: Optional[Mapping[str, Any]], sigs: Sequence[str]) -> Dict[str, Any]:
    stamp = _g(d, "result.build_sig")
    steps = _steps(d)
    return {"name": str(d.get("name") or ""), "saved_at": d.get("saved_at"),
            "duty_class": (cls or {}).get("duty_class"), "build_sig": stamp,
            # absent stamp = unknown = judged old, the same rule as every other stored result
            "older_build": (not stamp or not sigs or str(stamp) not in {str(s) for s in sigs}),
            "steps_per_period": steps,
            "low_steps": steps is None or steps < FINAL_MIN_STEPS}


def _duty_rows(d: Mapping[str, Any], mass_kg: Optional[float], k_flux: Optional[float] = None) -> List[Dict[str, Any]]:
    from motor_ai_sim import voltage_3d
    p_w = _power_W(d)
    t = _f(_g(d, "torque_nm", "summary.T_em_avg_Nm"))
    vals = {
        "power_W": p_w, "torque_Nm": t, "speed_rpm": _f(d.get("rpm")),
        "efficiency_pct": _f(_g(d, "result.efficiency_pct")),
        # the 3-D corrected line peak, corrected once (voltage_3d); 2-D only when no factor is known (said in the notes)
        "v_min_V": _f(voltage_3d.line_peak(d, k_flux)),
        "i_phase_A": _f(_g(d, "current_arms", "summary.I_phase_rms_A")),
        "power_per_mass_kW_kg": (p_w / 1000.0 / mass_kg) if (p_w and mass_kg) else None,
        "torque_per_mass_Nm_kg": (abs(t) / mass_kg) if (t and mass_kg) else None,
        "loss_W": _f(_g(d, "result.loss_w", "summary.P_loss_total_W")),
        "j_A_mm2": _f(_g(d, "result.j_coil_a_mm2", "summary.J_coil_A_per_mm2")),
    }
    return [_row(k, vals[k]) for k in DUTY_KEYS]


def _row(key: str, value: Any, status: Optional[str] = None) -> Dict[str, Any]:
    en, zh, unit, dec = LABELS[key]
    if isinstance(value, float):
        value = int(round(value)) if dec == 0 else round(value, dec)
    out = {"key": key, "en": en, "zh": zh, "unit": unit, "value": value}
    if status:
        out["status"] = status
        out["status_en"], out["status_zh"] = STATUS_WORDS[status]
    return out


def _limit_speed(mech_by_duty: Optional[Mapping[str, Any]]) -> Tuple[Any, Optional[str]]:
    from motor_ai_sim.datasheet import limit_speed_datasheet_row
    _label, value, _note, _d = limit_speed_datasheet_row(dict(mech_by_duty or {}))
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return _f(value), None
    return None, ("not_reached" if value == "not reached" else "not_solved")


def build_table(*, die: str, config: str, die_doc: Mapping[str, Any], cfg_doc: Mapping[str, Any],
                coupled: Optional[Mapping[str, Any]] = None, mech_by_duty: Optional[Mapping[str, Any]] = None,
                mass_info: Optional[Mapping[str, Any]] = None, build_sigs: Sequence[str] = (),
                k_flux: Optional[float] = None) -> Dict[str, Any]:
    """The table as plain JSON.  ``coupled`` = ``{duty: stored coupled record}``; ``mass_info`` = ``{full_kg, active_kg,
    partial}`` of ``modules.motor_mass``; ``build_sigs`` = the configuration's current build stamps."""
    from motor_ai_sim import duty_class as _dcl
    from motor_ai_sim.duty_kind import is_test_duty
    from motor_ai_sim.ripple_accuracy import quoted_ripple
    from motor_ai_sim.winding import turns_per_coil, wire_parallel_from_geo

    coupled = coupled or {}
    geo = dict(die_doc.get("geometry") or {})
    geo.update({k: v for k, v in (cfg_doc.get("geometry_overrides") or {}).items() if v is not None})
    wind = cfg_doc.get("winding") or {}
    # torque, power and efficiency of the catalogue row, the datasheet and the report: one definition (duty_headline)
    from motor_ai_sim import duty_headline
    e3_now = duty_headline.config_end3d(die_doc, cfg_doc)
    duties = [duty_headline.view(d, e3_now) for d in (cfg_doc.get("duties") or [])
              if isinstance(d, Mapping) and not is_test_duty(d) and _computed(d, coupled)]
    classes = {str(d.get("name") or ""): _dcl.classify(d, coupled.get(str(d.get("name") or ""))) for d in duties}
    peak, rated = pick_duties(duties, classes)

    mi = mass_info or {}
    full_ok = bool(mi) and not mi.get("partial") and _f(mi.get("full_kg"))
    active_of = lambda d: _f(_g(d, "result.mass_kg", "summary.mass_total_kg")) if d else None      # noqa: E731
    per_mass_basis = "full" if full_ok else "active"

    def block(d: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
        if d is None:
            return {"duty": None, "rows": [_row(k, None) for k in DUTY_KEYS]}
        mass = float(mi["full_kg"]) if (full_ok and active_of(d)) else active_of(d)
        name = str(d.get("name") or "")
        from motor_ai_sim import voltage_3d
        meta = _duty_meta(d, classes.get(name), build_sigs)
        meta["voltage_basis"] = voltage_3d.peak(d, k_flux)["basis"]
        return {"duty": meta, "rows": _duty_rows(d, mass, k_flux)}

    try:
        wp = wire_parallel_from_geo(geo)
        turns = turns_per_coil(geo)
    except ValueError:                                  # strands that do not divide the wires: the datasheet's fallback
        wp, turns = 1, geo.get("num_wires_per_slot")
    n_par = int(float(wind.get("n_parallel") or 1))
    w, h = _f(geo.get("wire_width")), _f(geo.get("wire_height"))
    from motor_ai_sim import built_conductor
    built = built_conductor.read(cfg_doc, geo)
    built = built if built and built.get("valid") else None
    ref = rated or peak
    from motor_ai_sim import voltage_3d
    # the 3-D corrected KV, corrected once (voltage_3d.kv), like the Minimal Battery Voltage above
    kv = next((_f(v) for v in (voltage_3d.kv(d, k_flux)["v"] for d in duties) if _f(v)), None)
    rip = quoted_ripple(rated.get("summary"), _g(rated, "result.ripple_pct")) if rated else {"value": None}
    ls_value, ls_status = _limit_speed(mech_by_duty)
    cooling = str(cfg_doc.get("cooling") or die_doc.get("cooling") or "air")
    cooling_row = _row("cooling", cooling)
    cooling_row["value_zh"] = COOLING_ZH.get(cooling.strip().lower(), cooling)
    data_rows = [
        _row("active_mass_kg", active_of(ref) if ref else None),
        _row("max_speed_rpm", ls_value, ls_status),
        _row("stack_mm", _f(geo.get("motor_length"))),
        _row("poles", _f(geo.get("num_poles"))),
        _row("slots", _f(geo.get("num_slots"))),
        cooling_row,
        _row("turns", _f(turns)),
        _row("wires_parallel", float(n_par * int(wp))),
        *([_row("wire_diameter_mm", built["diameter_mm"])] if built else [_row("wire_height_mm", h), _row("wire_width_mm", w)]),
        _row("phase_section_mm2", (w * h * n_par * int(wp)) if (w and h) else None),
        _row("ripple_pct", _f(rip.get("value"))),
        _row("kv_rpm_V", kv),
    ]
    sections = [
        {"id": "peak", "title": dict(zip(("en", "zh"), SECTION_TITLES["peak"])), "rows": block(peak)["rows"]},
        {"id": "optimal", "title": dict(zip(("en", "zh"), SECTION_TITLES["optimal"])), "rows": block(rated)["rows"]},
        {"id": "data", "title": dict(zip(("en", "zh"), SECTION_TITLES["data"])), "rows": data_rows},
    ]
    duties = {"peak": block(peak)["duty"], "optimal": block(rated)["duty"]}
    return {"die": die, "config": config, "per_mass_basis": per_mass_basis, "sections": sections, "duties": duties,
            "motor_label": dict(zip(("en", "zh"), MOTOR_LABEL)), "min_steps": FINAL_MIN_STEPS,
            **({"built_note": built_conductor.note(built)} if built else {})}


def build_notes(table: Mapping[str, Any]) -> List[Dict[str, str]]:
    """The notes that go under the table (English and Chinese): a missing duty, a duty on an older build, a duty solved below the
    final step count, per-mass figures on the active mass.  Empty when there is nothing to say."""
    out: List[Dict[str, str]] = []
    if table.get("built_note"):
        out.append(dict(table["built_note"]))                  # what is built, and what it was computed with (built_conductor)
    for sec in ("peak", "optimal"):
        en_name, zh_name = SECTION_TITLES[sec]
        duty = (table.get("duties") or {}).get(sec)
        if not duty:
            out.append({"en": "%s: no stored duty of this kind." % en_name, "zh": "%s：没有此类已存工况。" % zh_name})
            continue
        if duty.get("older_build"):
            out.append({"en": "%s (duty %s): computed on an older build of this motor." % (en_name, duty["name"]),
                        "zh": "%s（工况 %s）：基于该电机的旧版本计算。" % (zh_name, duty["name"])})
        if duty.get("low_steps"):
            n = duty.get("steps_per_period")
            minimum = table.get("min_steps") or FINAL_MIN_STEPS
            out.append({
                "en": "%s (duty %s): solved at %s steps per electrical period; a final point needs %d or more." % (
                    en_name, duty["name"], n if n else "an unknown number of", minimum),
                "zh": "%s（工况 %s）：每个电气周期 %s 步；最终工况需要 %d 步或以上。" % (
                    zh_name, duty["name"], n if n else "未知", minimum)})
    if any(((table.get("duties") or {}).get(sec) or {}).get("voltage_basis") == "2d" for sec in ("peak", "optimal")):
        out.append({"en": "Minimal Battery Voltage: the 2-D value; no 3-D end-effect correction is known for this motor.",
                    "zh": "最低电池电压：二维计算值；该电机尚无三维端部效应修正。"})
    if table.get("per_mass_basis") == "active":
        out.append({"en": "Power per mass and Torque per mass use the active mass: the full motor mass is not known for this motor.",
                    "zh": "功率质量比和扭矩质量比按有效部件质量计算：该电机的整机质量未知。"})
    return out
