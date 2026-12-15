"""THE MOTOR TEST SHEET of a motor production (owner 2026-12-15: «в спецификации должно быть информация для тестирования», for every
motor, not one customer's): what the factory measures on every motor, how, the expected value, the limit, and one empty column per
motor.  Part of the motor specification (``motor_spec``): generated from the catalog motor the production is linked to (its stored
duties, configuration and passport), never typed and never uploaded.  English with the Chinese beside every text.  No prices.

Rows (R, L, 500 V and mass are on every sheet, owner 2026-12-14): coil resistance, line-to-line resistance at the lead ends,
inductance, insulation resistance, dielectric test, rotation by hand, back-EMF, Kv and Kt from it, a run, the mass.

Rules (TASK_production_motor_tests_sheet.md):

* expected values come from the stored configuration; EMF, Kv and Kt use the 3-D corrected flux (the Stage A factor of the
  configuration's current passport, ``motor_tests.model_source``), never the 2-D voltage; the temperature and the source duty are
  stated;
* the line-to-line resistance includes the two leads (length and wire of the configuration's ``terminals`` block); the coil
  resistance is without them;
* a value that cannot be derived is shown MISSING with the reason, never a default; a source duty computed on an older build of
  the motor, or below the final step count, is marked;
* the limits are FACTORY CHECKS of first samples, not values guaranteed to the customer: every limit is labelled so.  Their values
  (``LIMITS``) are the template's, approved by the owner on 2026-12-15 (#1168);
* motor productions only (a controller, an assembly or the thrust stand gets no sheet);
* per production (TASK_motor_test_sheet_per_production.md): standard rows can be switched off and a row can carry a note
  (``test_sheet.json`` of the production, set by its editors, see ``clean_settings``).  Rows off are never dropped silently: the
  sheet lists them ("not requested for this motor"); the rows left are numbered 1..n and the texts follow the numbers.  No
  setting = the ten rows as before;
* the sheet carries the winding connection it tests against (``winding_links``): coils per phase and how they are linked,
  from the stored winding of the configuration, or "Missing" with the reason.

Pure: the caller (``motor_spec_routes``) reads the documents and the model (``model_source.from_docs``)."""
from __future__ import annotations

import math
from typing import Any, Dict, List, Mapping, Optional, Sequence

#: the limits of the sheet: the template's values, approved by the owner 2026-12-15 (#1168).  Factory checks of first samples,
#: never a guarantee towards the customer.
LIMITS: Dict[str, Any] = {
    "r_tol": 0.05,          # coil and line-to-line resistance: ±5 % of the expected value at 20 °C
    "ir_v": 500,            # insulation resistance test voltage, V DC
    "ir_mohm": 100,         # insulation resistance, winding to core: ≥ 100 MΩ
    "hipot_v": 500,         # dielectric test, V DC
    "hipot_s": 60,          # dielectric test duration, s
    "emf_tol": 0.10,        # back-EMF: report; stop and tell MOTRES outside ±10 %
    "run_min": 5,           # no-load run, minutes
    "rpm_test_max": 2000,   # test speed of the back-EMF and the run: the rated speed, at most this
}
TEST_TEMP_C = 20.0          # expected values are given at 20 °C (resistance) and a motor at room temperature (EMF)
FINAL_MIN_STEPS = 96
CU_T0 = 234.5
FACTORY_CHECK = {"en": "factory check (first samples), not a guaranteed value", "zh": "工厂检验（首批样机），非保证值"}
#: the standard rows in sheet order; their ids are stable: a production switches rows off by these ids
STANDARD_ROWS = ("coil_r", "line_r", "inductance", "insulation", "dielectric", "rotation", "emf", "kv_kt", "run", "mass")
NOTE_MAX = 300
PHASE_LETTER = {"A": "U", "B": "V", "C": "W"}


def clean_settings(raw: Any) -> Dict[str, Any]:
    """The per-production setting ``{"off": [row ids], "notes": {row id: text}}`` as stored, or ``ValueError`` saying what is
    wrong.  Every id is a standard row; at least one row stays; Kv/Kt is calculated from the back-EMF, so it cannot stay
    without it; a note is one line of at most ``NOTE_MAX`` characters (empty = no note)."""
    if raw is None:
        raw = {}
    if not isinstance(raw, Mapping):
        raise ValueError("the setting is an object {off, notes}")
    off_raw = raw.get("off") or []
    notes_raw = raw.get("notes") or {}
    if not isinstance(off_raw, (list, tuple)) or not isinstance(notes_raw, Mapping):
        raise ValueError("off: a list of row ids; notes: an object row id -> text")
    bad = [str(k) for k in list(off_raw) + list(notes_raw) if k not in STANDARD_ROWS]
    if bad:
        raise ValueError("unknown row id %s; the rows are %s" % (", ".join(sorted(set(bad))), ", ".join(STANDARD_ROWS)))
    off = [k for k in STANDARD_ROWS if k in off_raw]
    if len(off) == len(STANDARD_ROWS):
        raise ValueError("at least one row of the sheet stays")
    if "emf" in off and "kv_kt" not in off:
        raise ValueError("kv_kt is calculated from the back-EMF (emf): switch both off or keep emf")
    notes: Dict[str, str] = {}
    for k in STANDARD_ROWS:
        v = notes_raw.get(k)
        if v is None:
            continue
        if not isinstance(v, str):
            raise ValueError("notes.%s: text" % k)
        t = " ".join("".join(c if c.isprintable() else " " for c in v).split())
        if len(t) > NOTE_MAX:
            raise ValueError("notes.%s: at most %d characters" % (k, NOTE_MAX))
        if t:
            notes[k] = t
    return {"off": off, "notes": notes}


def _numbers(off: Sequence[str]) -> Dict[str, int]:
    """Row id -> the number it carries on this sheet (the rows left, 1..n in the standard order)."""
    kept = [k for k in STANDARD_ROWS if k not in set(off)]
    return {k: i + 1 for i, k in enumerate(kept)}


def winding_links(geo: Mapping[str, Any], wind: Mapping[str, Any]) -> Dict[str, Any]:
    """The coil-to-coil connection of the winding, as the model solves it: coils per phase, the series / parallel label and, per
    phase U V W (= A B C of the model), the parallel paths with their coils in series.  Coil n is the coil in slots 2n-1 and 2n
    of the model's slot numbering (single-layer winding: one coil per two slots); its sign is the direction: ``+`` = the current
    enters at the lower-numbered slot.  Parallel paths are made of whole winding sections (the layout repeats every T slots, or
    repeats reversed every T slots with half an electrical period), so every path links the same flux; a connection that
    cannot be made so is ``missing`` with the reason, never a guess."""
    from motor_ai_sim import winding as W
    from motor_ai_sim.simulation.geometry_2d import build_winding_layout
    delta = str(wind.get("star_delta") or "star").lower().startswith("d")
    out: Dict[str, Any] = {"connection": "delta" if delta else "star", "label": None, "coils_per_phase": None, "n_series": None,
                           "n_parallel": None, "strands_in_hand": None, "phases": None, "missing": None}
    slots, poles = _f(geo.get("num_slots")), _f(geo.get("num_poles"))
    if not slots or not poles:
        out["missing"] = _missing("the slot and pole counts of the motor", "电机槽数和极数")
        return out
    S, P = int(slots), int(poles)
    C = W.coils_per_phase(S)
    npar = int(_f(wind.get("n_parallel")) or 1)
    out.update(coils_per_phase=C, n_parallel=npar)
    try:
        out["strands_in_hand"] = W.wire_parallel_from_geo(geo)
    except Exception:                                           # noqa: BLE001 - the count is a remark, the links stand without it
        out["strands_in_hand"] = None
    if npar < 1 or C % npar:
        out["missing"] = _missing("%d parallel paths do not divide %d coils per phase" % (npar, C),
                                  "%d 条并联支路不能整除每相 %d 个线圈" % (npar, C))
        return out
    nser = C // npar
    out.update(n_series=nser, label=W.connection_label(nser, npar))
    if int(_f(wind.get("layers")) or 1) != 1 or S % 2:
        out["missing"] = _missing("not a single-layer winding with one coil per two slots; the coil list is not derived",
                                  "不是每两槽一个线圈的单层绕组；未推导线圈清单")
        return out
    layout = build_winding_layout(S, P // 2, single_layer=True, layout_str=wind.get("layout") or None)
    coils = []
    for j in range(S // 2):
        (pa, sa), (pb, sb) = layout[2 * j], layout[2 * j + 1]
        if pa != pb or sa != -sb or pa not in PHASE_LETTER:
            out["missing"] = _missing("the stored layout does not pair the slots into coils", "已存排布不能把槽两两配成线圈")
            return out
        coils.append((j, pa, sa))
    if any(sum(1 for c in coils if c[1] == ph) != C for ph in PHASE_LETTER):
        out["missing"] = _missing("the layout does not give %d coils per phase" % C, "排布不是每相 %d 个线圈" % C)
        return out
    alpha = (P // 2) * 360.0 / S
    period = None
    for T in range(2, S + 1, 2):
        if S % T:
            continue
        shift = (T * alpha) % 360.0
        same = all(layout[(k + T) % S] == layout[k] for k in range(S))
        flip = all(layout[(k + T) % S] == (layout[k][0], -layout[k][1]) for k in range(S))
        if (same and min(shift, 360.0 - shift) < 1e-6) or (flip and abs(shift - 180.0) < 1e-6):
            period = T
            break
    sections = S // period if period else 1
    if sections % npar:
        out["missing"] = _missing("%d parallel paths cannot be made of whole winding sections (%d section%s); ask MOTRES"
                                  % (npar, sections, "" if sections == 1 else "s"), "%d 条并联支路不能由完整的绕组单元组成（共 %d 个单元）；请询问 MOTRES" % (npar, sections))
        return out
    per_path = sections // npar
    phases = {}
    for ph, letter in PHASE_LETTER.items():
        paths = [[] for _ in range(npar)]
        for j, p, sgn in coils:
            if p == ph:
                paths[(2 * j // period) // per_path if period else 0].append({"coil": j + 1, "slots": [2 * j + 1, 2 * j + 2],
                                                                                   "sign": "+" if sgn > 0 else "-"})
        phases[letter] = paths
    out["phases"] = phases
    return out


def winding_text(w: Mapping[str, Any]) -> List[Dict[str, str]]:
    """The winding block as lines for the sheet and its files."""
    conn = ("delta", "三角形") if w.get("connection") == "delta" else ("star", "星形")
    if w.get("missing"):
        return [_bi("Winding (%s): %s" % (conn[0], w["missing"]["en"]), "绕组（%s）：%s" % (conn[1], w["missing"]["zh"]))]
    k = w.get("strands_in_hand") or 1
    hand_en = "; each coil wound with %d strands in hand" % k if k > 1 else ""
    hand_zh = "；每个线圈 %d 股并绕" % k if k > 1 else ""
    lines = [_bi("Winding: %s connection, %s = %d coils per phase (%d in series x %d parallel paths)%s. Coil n = slots 2n-1 and "
                 "2n; + = current enters at the lower slot, - = reversed."
                 % (conn[0], w["label"], w["coils_per_phase"], w["n_series"], w["n_parallel"], hand_en),
                 "绕组：%s连接，%s = 每相 %d 个线圈（%d 串 x %d 并）%s。线圈 n = 第 2n-1 和 2n 槽；+ = 电流从较小槽号进入，- = 反向。"
                 % (conn[1], w["label"], w["coils_per_phase"], w["n_series"], w["n_parallel"], hand_zh))]
    for letter, paths in (w.get("phases") or {}).items():
        chains = [" - ".join("C%d%s" % (c["coil"], c["sign"]) for c in path) for path in paths]
        if len(chains) == 1:
            lines.append(_bi("Phase %s: %s in series" % (letter, chains[0]), "%s 相：%s 串联" % (letter, chains[0])))
        else:
            en = "; ".join("path %d: %s" % (i + 1, ch) for i, ch in enumerate(chains))
            zh = "；".join("支路 %d：%s" % (i + 1, ch) for i, ch in enumerate(chains))
            lines.append(_bi("Phase %s: %s; the paths in parallel" % (letter, en), "%s 相：%s；各支路并联" % (letter, zh)))
    return lines


def _f(v: Any) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _sig(x: float, n: int = 4) -> str:
    if x == 0:
        return "0"
    d = max(0, n - 1 - int(math.floor(math.log10(abs(x)))))
    return "%.*f" % (d, x)


def _bi(en: str, zh: str) -> Dict[str, str]:
    return {"en": en, "zh": zh}


def _duty(cfg_doc: Mapping[str, Any], name: Optional[str]) -> Optional[Mapping[str, Any]]:
    return next((d for d in (cfg_doc.get("duties") or []) if isinstance(d, Mapping) and str(d.get("name")) == str(name)), None)


def _steps(d: Mapping[str, Any]) -> Optional[int]:
    mesh = d.get("mesh") if isinstance(d.get("mesh"), Mapping) else {}
    summ = d.get("summary") if isinstance(d.get("summary"), Mapping) else {}
    for v in (mesh.get("sim.stepsPP"), summ.get("n_steps_per_period")):
        x = _f(v)
        if x and x > 0:
            return int(round(x))
    return None


def source_flags(cfg_doc: Mapping[str, Any], name: Optional[str], build_sigs: Sequence[str]) -> Dict[str, Any]:
    """``{"duty", "older_build", "low_steps", "steps"}`` of a source duty - the same reading as the motor specification table."""
    d = _duty(cfg_doc, name) or {}
    res = d.get("result") if isinstance(d.get("result"), Mapping) else {}
    stamp = res.get("build_sig")
    steps = _steps(d)
    return {"duty": name, "steps": steps,
            "older_build": (not stamp or not build_sigs or str(stamp) not in {str(s) for s in build_sigs}),
            "low_steps": steps is None or steps < FINAL_MIN_STEPS}


def _stale_text(flags: Optional[Mapping[str, Any]]) -> Optional[Dict[str, str]]:
    if not flags:
        return None
    parts_en, parts_zh = [], []
    if flags.get("older_build"):
        parts_en.append("computed on an older build of this motor")
        parts_zh.append("基于该电机的旧版本计算")
    if flags.get("low_steps"):
        n = flags.get("steps")
        parts_en.append("solved at %s steps per period, below the final %d" % (n or "an unknown number of", FINAL_MIN_STEPS))
        parts_zh.append("每周期 %s 步，低于最终要求的 %d 步" % (n or "未知", FINAL_MIN_STEPS))
    if not parts_en:
        return None
    return _bi("Duty %s: %s." % (flags.get("duty"), "; ".join(parts_en)), "工况 %s：%s。" % (flags.get("duty"), "；".join(parts_zh)))


def _row(no: int, key: str, test: Dict[str, str], method: Dict[str, str], *, expected: Optional[Dict[str, str]] = None,
         value: Optional[float] = None, unit: str = "", missing: Optional[Dict[str, str]] = None, limit: Dict[str, str],
         limit_kind: str, stale: Optional[Dict[str, str]] = None, source: Optional[str] = None, required: bool = False) -> dict:
    return {"no": no, "key": key, "required": required, "test": test, "method": method, "expected": expected, "value": value,
            "unit": unit, "missing": missing, "stale": stale, "limit": limit, "limit_kind": limit_kind, "source": source}


def _missing(en: str, zh: str) -> Dict[str, str]:
    return _bi("Missing: " + en, "缺失：" + zh)


def test_speed(rated_rpm: Optional[float], limits: Mapping[str, Any]) -> Optional[int]:
    """The back-EMF / run speed: the rated speed, at most ``rpm_test_max``, rounded down to 100 rpm."""
    cap = float(limits["rpm_test_max"])
    n = min(cap, rated_rpm) if rated_rpm else cap
    return int(n // 100 * 100) if n >= 100 else int(n)


def build_sheet(*, die: str, config: str, cfg_doc: Mapping[str, Any], die_doc: Mapping[str, Any], production: Mapping[str, Any],
                model: Mapping[str, Any], build_sigs: Sequence[str] = (), mass_info: Optional[Mapping[str, Any]] = None,
                rated_rpm: Optional[float] = None, designation: str = "", limits: Optional[Mapping[str, Any]] = None,
                settings: Optional[Mapping[str, Any]] = None) -> dict:
    """The sheet as plain JSON.  ``model`` = ``motor_tests.model_source.from_docs`` of the configuration (with its current
    passport); ``mass_info`` = ``{full_kg, active_kg, partial}``; ``rated_rpm`` = the rated duty's speed (the test speed);
    ``settings`` = the production's ``test_sheet.json`` (``clean_settings``; None = every standard row)."""
    from motor_ai_sim import winding as W
    from motor_ai_sim.kv_kt import KT_TIMES_KV, kt_from_kv
    from motor_ai_sim.motor_tests import compare as MC
    from motor_ai_sim.terminals import validate_terminals

    lim = {**LIMITS, **(limits or {})}
    setting = clean_settings(settings)
    off = set(setting["off"])
    num = _numbers(setting["off"])
    geo = dict(die_doc.get("geometry") or {})
    geo.update({k: v for k, v in (cfg_doc.get("geometry_overrides") or {}).items() if v is not None})
    wind = cfg_doc.get("winding") if isinstance(cfg_doc.get("winding"), Mapping) else {}
    connection = str(model.get("connection") or wind.get("star_delta") or "star").lower()
    delta = connection.startswith("d")
    poles = _f(geo.get("num_poles"))
    slots = _f(geo.get("num_slots"))
    rows: List[dict] = []
    warnings: List[Dict[str, str]] = []
    notes: List[Dict[str, str]] = []
    tol = float(lim["r_tol"])

    # ── 1-2: resistance at 20 °C ─────────────────────────────────────────────────────────────────────────────────────
    r_ref = model.get("r_ref") or None
    r20 = None
    r_flags = None
    if r_ref and _f(r_ref.get("r_phase_ohm")) and _f(r_ref.get("coil_temp_c")) is not None:
        r20 = float(r_ref["r_phase_ohm"]) * (CU_T0 + TEST_TEMP_C) / (CU_T0 + float(r_ref["coil_temp_c"]))
        r_flags = source_flags(cfg_doc, r_ref.get("duty"), build_sigs)
    no_r = _missing("no stored phase resistance (no computed duty)", "无已存相电阻（无已计算工况）")
    coil_method = _bi("4-wire ohmmeter; correct to 20 °C: R20 = R / [1 + 0.00393 (T − 20)]", "四线法；换算到 20 °C：R20 = R / [1 + 0.00393 (T − 20)]")
    n_par = int(_f(wind.get("n_parallel")) or 1)
    coils = W.coils_per_phase(int(slots)) if slots else None
    if r20 is not None and coils:
        rc = r20 * n_par * n_par / coils           # a phase = n_par paths of coils/n_par coils in series
        rows.append(_row(num.get("coil_r", 0), "coil_r", _bi("Coil resistance, each coil, before connection", "线圈电阻（每个线圈，接线前）"), coil_method,
                         value=rc, unit="Ω", expected=_bi("%s Ω at 20 °C" % _sig(rc), "%s Ω（20 °C）" % _sig(rc)),
                         limit=_bi("%s – %s Ω (±%g %%)" % (_sig(rc * (1 - tol)), _sig(rc * (1 + tol)), tol * 100),
                                   "%s – %s Ω（±%g %%）" % (_sig(rc * (1 - tol)), _sig(rc * (1 + tol)), tol * 100)),
                         limit_kind="factory_check", stale=_stale_text(r_flags), source=r_ref.get("duty"), required=True))
    else:
        rows.append(_row(num.get("coil_r", 0), "coil_r", _bi("Coil resistance, each coil, before connection", "线圈电阻（每个线圈，接线前）"), coil_method,
                         missing=no_r if r20 is None else _missing("the slot count of the motor", "电机槽数"),
                         limit=_bi("±%g %% of the expected value" % (tol * 100), "预期值的 ±%g %%" % (tol * 100)),
                         limit_kind="factory_check", required=True))
    term = None
    try:
        term = validate_terminals(cfg_doc.get("terminals"))
    except ValueError:
        term = None
    ll_test = _bi("Winding resistance, line to line (U-V, V-W, W-U), at the lead ends", "线间电阻（U-V、V-W、W-U），在引线端测量")
    ll_method = (_bi("as no. %d; record the winding temperature" % num["coil_r"], "同第 %d 项；记录绕组温度" % num["coil_r"]) if "coil_r" in num
                 else _bi(coil_method["en"] + "; record the winding temperature", coil_method["zh"] + "；记录绕组温度"))
    if r20 is not None and term and term.get("stated"):
        rll = MC.line_line_factor(connection) * r20 + 2.0 * float(term.get("delta_R_phase_20_ohm") or 0.0)
        lead = term.get("note") or ""
        rows.append(_row(num.get("line_r", 0), "line_r", ll_test, ll_method, value=rll, unit="Ω",
                         expected=_bi("%s Ω at 20 °C, two leads included (%s)" % (_sig(rll), lead),
                                      "%s Ω（20 °C，含两根引线：%s）" % (_sig(rll), lead)),
                         limit=_bi("%s – %s Ω (±%g %%)" % (_sig(rll * (1 - tol)), _sig(rll * (1 + tol)), tol * 100),
                                   "%s – %s Ω（±%g %%）" % (_sig(rll * (1 - tol)), _sig(rll * (1 + tol)), tol * 100)),
                         limit_kind="factory_check", stale=_stale_text(r_flags), source=r_ref.get("duty"), required=True))
    else:
        if r20 is None:
            miss = no_r
        else:
            w_only = MC.line_line_factor(connection) * r20
            miss = _missing("the lead length and wire are not in the specification (terminals); winding alone %s Ω" % _sig(w_only),
                            "规格中没有引线长度和线规（terminals）；仅绕组 %s Ω" % _sig(w_only))
        rows.append(_row(num.get("line_r", 0), "line_r", ll_test, ll_method, missing=miss,
                         limit=_bi("±%g %% of the expected value" % (tol * 100), "预期值的 ±%g %%" % (tol * 100)),
                         limit_kind="factory_check", required=True))

    # ── 3: inductance (the simulated LCR reading at I ≈ 0, else the lowest-current incremental pair) ─────────────────────
    l_test = _bi("Inductance, line to line, three pairs", "线间电感（三对）")
    l_method = _bi("LCR meter, 1 kHz; turn the rotor slowly, record the minimum and the maximum",
                   "LCR 表，1 kHz；缓慢转动转子，记录最小和最大值")
    bench = next((d["summary"]["bench_ldq"] for d in (cfg_doc.get("duties") or []) if isinstance(d, Mapping)
                  and isinstance(d.get("summary"), Mapping) and isinstance(d["summary"].get("bench_ldq"), Mapping)
                  and _f(d["summary"]["bench_ldq"].get("Ld_mH")) and _f(d["summary"]["bench_ldq"].get("Lq_mH"))), None)
    l_ref = model.get("l_ref") or None
    if bench:
        ld, lq, basis = float(bench["Ld_mH"]), float(bench["Lq_mH"]), _bi("simulated LCR reading at I ≈ 0", "I ≈ 0 时的仿真 LCR 读数")
        l_src = None
    elif l_ref and _f(l_ref.get("ld_mh")) and _f(l_ref.get("lq_mh")):
        ld, lq = float(l_ref["ld_mh"]), float(l_ref["lq_mh"])
        basis = _bi("incremental Ld/Lq of duty %s" % l_ref.get("duty"), "工况 %s 的增量 Ld/Lq" % l_ref.get("duty"))
        l_src = l_ref.get("duty")
    else:
        ld = lq = None
    if ld is not None:
        ld_l, lq_l = MC.model_ldq_line(ld, lq, connection)
        lo, hi = 2.0 * min(ld_l, lq_l), 2.0 * max(ld_l, lq_l)
        rows.append(_row(num.get("inductance", 0), "inductance", l_test, l_method, value=lo, unit="mH",
                         expected=_bi("%s – %s mH (%s, 2-D, without end windings)" % (_sig(lo, 3), _sig(hi, 3), basis["en"]),
                                      "%s – %s mH（%s，二维，不含端部）" % (_sig(lo, 3), _sig(hi, 3), basis["zh"])),
                         limit=_bi("record only", "仅记录"), limit_kind="record",
                         stale=_stale_text(source_flags(cfg_doc, l_src, build_sigs)) if l_src else None, source=l_src, required=True))
    else:
        rows.append(_row(num.get("inductance", 0), "inductance", l_test, l_method, missing=_missing("no stored Ld/Lq", "无已存 Ld/Lq"),
                         limit=_bi("record only", "仅记录"), limit_kind="record", required=True))

    # ── 4-6: insulation, dielectric, rotation ───────────────────────────────────────────────────────────────────────────
    iv, ir, hv, hs = lim["ir_v"], lim["ir_mohm"], lim["hipot_v"], lim["hipot_s"]
    rows.append(_row(num.get("insulation", 0), "insulation", _bi("Insulation resistance, winding to core", "绕组对铁芯绝缘电阻"),
                     _bi("%g V DC; the three leads joined to HV, the core to ground" % iv, "%g V 直流；三根引线短接至高压，铁芯接地" % iv),
                     limit=_bi("≥ %g MΩ" % ir, "≥ %g MΩ" % ir), limit_kind="factory_check", required=True))
    rows.append(_row(num.get("dielectric", 0), "dielectric", _bi("Dielectric test, winding to core", "绕组对铁芯耐压"),
                     _bi("%g V DC, %g s" % (hv, hs), "%g V 直流，%g 秒" % (hv, hs)),
                     limit=_bi("no breakdown, no flashover", "无击穿、无闪络"), limit_kind="factory_check", required=True))
    gap = _f(geo.get("air_gap"))
    rows.append(_row(num.get("rotation", 0), "rotation", _bi("Rotation by hand", "手动旋转"),
                     _bi("full turns in both directions" + ("; air gap %g mm" % gap if gap else ""),
                         "正反方向整圈转动" + ("；气隙 %g mm" % gap if gap else "")),
                     limit=_bi("no rubbing, no scraping noise", "无摩擦、无刮擦声"), limit_kind="factory_check"))

    # ── 7-8: back-EMF, Kv, Kt (3-D corrected, at 20 °C) ─────────────────────────────────────────────────────────────────
    n_test = test_speed(rated_rpm, lim)
    factors = model.get("end3d") or {}
    k = _f(factors.get("k_flux"))
    noload = sorted((r for r in (model.get("noload") or []) if _f(r.get("v_ll_peak")) and _f(r.get("rpm"))),
                    key=lambda r: abs(float(r["rpm"]) - float(n_test or 0)))
    nl = noload[0] if noload else None
    if nl is None:
        # no no-load duty stored: the no-load Kv a solved duty carries (the same no-load flux, 2-D, at that duty's magnet
        # temperature) gives the FUNDAMENTAL; the waveform peak is then not known and the row says so
        from motor_ai_sim.duty_kind import is_test_duty
        kvs = []
        for d in cfg_doc.get("duties") or []:
            summ = d.get("summary") if isinstance(d, Mapping) and isinstance(d.get("summary"), Mapping) else None
            kv2 = _f((summ or {}).get("KV_noload_rpm_per_V_line"))
            if summ is None or is_test_duty(d) or not kv2 or kv2 <= 0:
                continue
            t = MC.summary_magnet_temp_c(dict(summ))
            kvs.append((t is None, t if t is not None else 0.0, str(d.get("name")), kv2, t))
        if kvs and n_test:
            _u, _t, name, kv2, t = min(kvs)
            nl = {"duty": name, "rpm": float(n_test), "v_ll_peak": None, "v_ll_rms": None, "v_ll_fund_peak": float(n_test) / kv2,
                  "magnet_temp_c": t, "from_kv": True}
    emf_test = _bi("Back-EMF, line to line, leads open, at %s rpm" % (n_test or "—"), "反电动势（线间，引线开路），%s rpm" % (n_test or "—"))
    f_el = (n_test * poles / 120.0) if (n_test and poles) else None
    emf_method = _bi("drive the shaft from outside; oscilloscope on U-V, V-W, W-U; the motor at room temperature"
                     + ("; frequency %.1f Hz" % f_el if f_el else ""),
                     "外部驱动转轴；示波器测 U-V、V-W、W-U；电机为室温" + ("；频率 %.1f Hz" % f_el if f_el else ""))
    kv_test = _bi("Kv and Kt, calculated from no. %d" % num.get("emf", 0), "Kv 和 Kt（由第 %d 项计算）" % num.get("emf", 0))
    kv_method = _bi("Kv = rpm / V peak of the line-to-line fundamental; Kt = %.4f / Kv per A rms of phase current%s"
                    % (KT_TIMES_KV, " (delta: × √3 per winding current)" if delta else ""),
                    "Kv = 转速 / 线间基波峰值电压；Kt = %.4f / Kv（每安培相电流有效值）%s" % (KT_TIMES_KV, "（三角形：按绕组电流 × √3）" if delta else ""))
    vp = None
    if nl is None:
        miss = _missing("no stored no-load duty and no no-load Kv (back-EMF)", "无已存空载工况，也无空载 Kv（反电动势）")
    elif k is None:
        miss = _missing("no 3-D end-effect correction known for this motor (the 2-D voltage is not used)",
                        "该电机尚无三维端部效应修正（不使用二维电压）")
    else:
        mag_t = _f(nl.get("magnet_temp_c"))
        br = MC.br_ratio((model.get("magnet") or {}).get("points") or [], TEST_TEMP_C, mag_t) if mag_t is not None else 1.0
        s = float(n_test) / float(nl["rpm"]) * br * k
        v1 = _f(nl.get("v_ll_fund_peak"))
        v1 = v1 * s if v1 else None
        vp = float(nl["v_ll_peak"]) * s if _f(nl.get("v_ll_peak")) else v1      # from_kv: the fundamental stands for it
        vr = _f(nl.get("v_ll_rms"))
        vr = vr * s if vr else None
        e = float(lim["emf_tol"])
        what_en = ("V peak of the fundamental (from the no-load Kv of duty %s; the waveform peak is not stored, a flat-topped "
                   "wave peaks lower)" % nl["duty"]) if nl.get("from_kv") else "V peak"
        what_zh = ("V 基波峰值（来自工况 %s 的空载 Kv；未存波形峰值，平顶波的峰值较低）" % nl["duty"]) if nl.get("from_kv") else "V 峰值"
        temp_en = ("magnets at %g °C (duty %s solved at %g °C, scaled by Br)" % (TEST_TEMP_C, nl["duty"], mag_t)) if mag_t is not None \
            else "magnet temperature of duty %s not stated" % nl["duty"]
        temp_zh = ("磁钢 %g °C（工况 %s 在 %g °C 计算，按 Br 换算）" % (TEST_TEMP_C, nl["duty"], mag_t)) if mag_t is not None \
            else "工况 %s 未注明磁钢温度" % nl["duty"]
        if mag_t is None:
            warnings.append(_bi("Back-EMF: the magnet temperature of duty %s is not stated; the expected value is at that "
                                "unknown temperature." % nl["duty"], "反电动势：工况 %s 未注明磁钢温度；预期值对应该未知温度。" % nl["duty"]))
        stale = _stale_text(source_flags(cfg_doc, nl.get("duty"), build_sigs))
        rows.append(_row(num.get("emf", 0), "emf", emf_test, emf_method, value=vp, unit="V",
                         expected=_bi("%.1f %s%s; 3-D corrected (k %.4f); %s" % (vp, what_en, ("; %.1f V rms" % vr) if vr else "", k, temp_en),
                                      "%.1f %s%s；含三维修正（k %.4f）；%s" % (vp, what_zh, ("；有效值 %.1f V" % vr) if vr else "", k, temp_zh)),
                         limit=_bi("report; stop and tell MOTRES if outside %.1f – %.1f V peak" % (vp * (1 - e), vp * (1 + e)),
                                   "上报；超出 %.1f – %.1f V 峰值请停止并通知 MOTRES" % (vp * (1 - e), vp * (1 + e))),
                         limit_kind="factory_check", stale=stale, source=nl.get("duty")))
        kv_v = v1 if v1 else vp
        kv = float(n_test) / kv_v
        kt = kt_from_kv(kv, delta=delta)
        basis_en = "fundamental" if v1 else "waveform peak (the fundamental is not stored)"
        basis_zh = "基波" if v1 else "波形峰值（未存基波）"
        rows.append(_row(num.get("kv_kt", 0), "kv_kt", kv_test, kv_method, value=kv, unit="rpm/V",
                         expected=_bi("Kv %.2f rpm/V (%s); Kt %.4f N·m/A rms" % (kv, basis_en, kt),
                                      "Kv %.2f rpm/V（%s）；Kt %.4f N·m/A 有效值" % (kv, basis_zh, kt)),
                         limit=_bi("report", "上报"), limit_kind="record", stale=stale, source=nl.get("duty")))
        if factors.get("stale"):
            warnings.append(_bi("The 3-D factor comes from an earlier geometry or is stored with the duty, not the current passport.",
                                "三维修正系数来自先前的几何或随工况存储，并非当前护照。"))
    if vp is None:
        rows.append(_row(num.get("emf", 0), "emf", emf_test, emf_method, missing=miss, limit=_bi("report", "上报"), limit_kind="factory_check"))
        rows.append(_row(num.get("kv_kt", 0), "kv_kt", kv_test, kv_method, missing=miss, limit=_bi("report", "上报"), limit_kind="record"))

    # ── 9-10: run, mass ─────────────────────────────────────────────────────────────────────────────────────────────────
    rm = lim["run_min"]
    rows.append(_row(num.get("run", 0), "run", _bi("Run", "空载运行"),
                     _bi("%s rpm, %g min, leads open; housing temperature before and after" % (n_test or "—", rm),
                         "%s rpm，%g 分钟，引线开路；记录前后外壳温度" % (n_test or "—", rm)),
                     limit=_bi("no rubbing, no unusual noise or smell", "无摩擦、无异响、无异味"), limit_kind="factory_check"))
    mi = mass_info or {}
    full = _f(mi.get("full_kg")) if not mi.get("partial") else None
    active = _f(mi.get("active_kg")) or _f(model.get("mass_kg"))
    m_test, m_method = _bi("Mass of the complete motor", "整机重量"), _bi("calibrated scale", "校准过的秤")
    if full:
        rows.append(_row(num.get("mass", 0), "mass", m_test, m_method, value=full, unit="kg",
                         expected=_bi("%.0f g complete motor (calculated)" % (full * 1000), "整机 %.0f g（计算值）" % (full * 1000)),
                         limit=_bi("record only", "仅记录"), limit_kind="record", required=True))
    elif active:
        rows.append(_row(num.get("mass", 0), "mass", m_test, m_method, value=active, unit="kg",
                         expected=_bi("active parts %.0f g (calculated; the complete-motor mass is not known)" % (active * 1000),
                                      "有效部分 %.0f g（计算值；整机重量未知）" % (active * 1000)),
                         limit=_bi("record only", "仅记录"), limit_kind="record", required=True))
    else:
        rows.append(_row(num.get("mass", 0), "mass", m_test, m_method, missing=_missing("no calculated mass", "无计算重量"),
                         limit=_bi("record only", "仅记录"), limit_kind="record", required=True))

    if vp is not None:
        hv = num.get("dielectric") or num.get("insulation")
        spin = num.get("emf") or num.get("run")
        order_en = " Do test %d before test %d." % (hv, spin) if hv and spin else ""
        order_zh = "第 %d 项须在第 %d 项之前完成。" % (hv, spin) if hv and spin else ""
        warnings.insert(0, _bi("Open leads carry up to %.0f V peak while the shaft turns at %s rpm.%s" % (vp, n_test, order_en),
                               "转轴以 %s rpm 转动时，开路引线上的电压峰值可达 %.0f V。%s" % (n_test, vp, order_zh)))
    notes.append(_bi("Expected values are calculated, not measured. Limits are factory checks of first samples, not values "
                     "guaranteed to the customer.", "预期值为计算值，非实测值。判定为首批样机的工厂检验，并非对客户的保证值。"))
    qty = int(_f((production or {}).get("order_quantity")) or 0)
    sheet = {"die": die, "config": config, "designation": designation, "quantity": qty, "connection": connection,
             "poles": int(poles) if poles else None, "test_speed_rpm": n_test, "temperature_c": TEST_TEMP_C,
             "k_flux": k, "rows": rows, "warnings": warnings, "notes": notes, "limit_label": FACTORY_CHECK,
             "limits": dict(lim), "motor_columns": max(1, min(qty or 2, 10))}
    sheet["winding"] = winding_links(geo, wind)
    sheet["winding_lines"] = winding_text(sheet["winding"])
    if off or setting["notes"]:
        tests = {r["key"]: r["test"] for r in rows}
        sheet["rows"] = [r for r in rows if r["key"] not in off]
        for r in sheet["rows"]:
            if r["key"] in setting["notes"]:
                r["note"] = setting["notes"][r["key"]]
        if off:
            sheet["not_requested"] = [{"key": key, "test": tests[key], "note": setting["notes"].get(key)} for key in setting["off"]]
            n_off = len(setting["off"])
            notes.insert(0, _bi("%d standard check%s not requested for this motor: %s." % (n_off, "" if n_off == 1 else "s",
                                                                                           ", ".join(tests[key]["en"] for key in setting["off"])),
                                "本电机不要求 %d 项标准检验：%s。" % (n_off, "、".join(tests[key]["zh"] for key in setting["off"]))))
    return sheet
