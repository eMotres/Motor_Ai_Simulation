"""``store_run: true`` of ``POST /api/coupled/run``: the finished run is filed into the duty it names, by the same three
saves the editor's own Save makes (duty, duty result, duty run), with the same numbers.

Two halves.  :func:`prepare` runs BEFORE the solve and refuses what can be known then (rights, take, duty, operating point,
materials, a held torque), so a long run is not lost to a missing right.  :func:`store` runs after it and never raises: a
refused save is reported beside the answer (``stored_run: {"ok": false, "code", "message"}``), the answer itself stays.

What is filed: a steady run inside its limits, or a run at the instant a limit is reached, MARKED as time-limited (the
mesh note and the duty's note say which part, the limit, the seconds and the starting temperature).  A runaway, a loop
that did not settle, a magnet over its limit and a Br loss at or over the limit are refused, and so is a run below the
settings of a final point (:data:`MIN_STEPS`, :data:`GAP_ROWS`).  Those settings are asked twice: of the request before the
solve (:func:`steps_of`) and of the answer after it (:func:`check_settings`).

The three saves follow one another: ``duty`` (the point, its settings and summary), ``result`` (the table's numbers),
``run`` (the waveforms).  ``filed`` of the report names the ones that are in the record, also when a later one was refused.
"""
from __future__ import annotations

import copy
import json
import logging
import math
from typing import Any, Dict, List, Optional, Tuple

from motor_ai_sim import demag_limit as _dml
from motor_ai_sim.catalog_lock import one_save_at_a_time

log = logging.getLogger(__name__)

SHAFT_CONVENTION = "fe_on_shaft_k3d_v1"
#: How far the solved point may sit from the duty's own (the run states what it solved, the duty what was asked).
POINT_TOL = {"current_arms": 0.02, "rpm": 0.5, "gamma_deg": 0.02}
HEAVY_KEYS = ("frames", "field", "demag_field", "demag_coef_per_tri")
LIMIT_MATCH_K = 0.5
#: A stored result is a final point: steps per electrical period at least this, gap rows on each side exactly this.
MIN_STEPS = 96
GAP_ROWS = 2


class SaveRefused(Exception):
    """This answer is not filed; ``code`` is stable, ``message`` is a sentence for the reader."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def wanted(body: Dict[str, Any]) -> bool:
    v = (body or {}).get("store_run")
    if isinstance(v, str):
        return v.strip().lower() in ("true", "1", "yes", "on")
    return bool(v)


def num(v: Any) -> Optional[float]:
    if isinstance(v, bool) or v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def assignment_signature(assignment: Any) -> str:
    """The browser's ``assignmentSignature`` (web lib/dutyMaterials): ``part=material`` joined by ``|``, sorted by part."""
    a = assignment if isinstance(assignment, dict) else {}
    return "|".join("%s=%s" % (k, a[k]) for k in sorted(a) if a[k])


def body_assignment(body: Dict[str, Any]) -> Dict[str, str]:
    """The materials the request itself assigns (its ``mat`` override), ``{}`` when it names none."""
    raw = (body or {}).get("mat")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw) if raw.strip() else None
        except ValueError:
            return {}
    a = raw.get("assignment") if isinstance(raw, dict) else None
    return {str(k): str(v) for k, v in a.items() if v} if isinstance(a, dict) else {}


# ── the numbers of the editor's Save ────────────────────────────────────────────────────────────────────────────────

def shaft_numbers(s: Dict[str, Any], mode: str) -> Dict[str, Optional[float]]:
    """``torque_nm``, ``power_kw``, ``efficiency_pct`` and ``loss_mech_w`` of one run summary, as ActiveFamilyStrip and
    dutyEfficiency compute them."""
    conv = s.get("shaft_convention") == SHAFT_CONVENTION
    gen_duty, gen_run = mode == "generator", (s.get("op_mode") or mode) == "generator"
    t = num(s.get(("T_field_k_Nm" if gen_duty else "T_shaft_Nm") if conv else "T_em_avg_Nm"))
    p_mech = num(s.get("P_mech_W"))
    rotor = None if p_mech is None else (p_mech if conv else abs(p_mech))
    extra = num(s.get("P_mech_extra_W"))
    power = None
    if rotor is not None:
        if extra is None:
            power = rotor
        else:
            power = rotor + extra if gen_duty else max(0.0, rotor - extra)
    bearings, windage = num(s.get("P_bearings_W")), num(s.get("P_windage_W"))
    known = bearings is not None or windage is not None
    mech = (bearings or 0.0) + (windage or 0.0) if known else None
    return {"torque_nm": None if t is None else abs(t),
            "power_kw": None if power is None else power / 1000.0,
            "efficiency_pct": _efficiency_pct(s, conv, gen_run, p_mech, mech),
            "loss_mech_w": mech}


def _efficiency_pct(s: Dict[str, Any], conv: bool, gen: bool, p_mech: Optional[float],
                    mech: Optional[float]) -> Optional[float]:
    if conv and not gen and p_mech is not None and p_mech <= 0.0:
        return 0.0
    pm = None if p_mech is None else abs(p_mech)
    if not pm:
        e = num(s.get("efficiency"))
        return None if e is None else 100.0 * e
    loss = num(s.get("P_loss_total_W"))
    if loss is None or loss < 0.0:
        return None
    p_el = max(0.0, pm - loss) if gen else pm + loss
    p_shaft = pm if mech is None else (pm + mech if gen else max(0.0, pm - mech))
    top, bottom = (p_el, p_shaft) if gen else (p_shaft, p_el)
    return 100.0 * top / bottom if bottom > 0.0 else None


def result_of(s: Dict[str, Any], shaft: Dict[str, Optional[float]]) -> Dict[str, float]:
    ripple = num((s.get("ripple_refined") or {}).get("T_ripple_pct")) if isinstance(s.get("ripple_refined"), dict) else None
    r = {"efficiency_pct": shaft["efficiency_pct"],
         "ripple_pct": ripple if ripple is not None else num(s.get("T_ripple_pct")),
         "v_ll_peak_v": num(s.get("V_line_peak_V")), "loss_w": num(s.get("P_loss_total_W")),
         "mass_kg": num(s.get("mass_total_kg")), "loss_mech_w": shaft["loss_mech_w"],
         "p_core_w": num(s.get("P_core_W")), "p_stranded_w": num(s.get("P_stranded_W")),
         "p_solid_w": num(s.get("P_solid_W")), "v_phase_peak_v": num(s.get("V_phase_peak_V")),
         "j_coil_a_mm2": num(s.get("J_coil_A_per_mm2"))}
    return {k: v for k, v in r.items() if v is not None}


# ── is this answer a record ─────────────────────────────────────────────────────────────────────────────────────────

def time_limited(cp: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """``None`` for a steady answer; the facts of the mark for one taken at the instant a limit is reached."""
    if cp.get("mode") != "limited":
        return None
    lim = cp.get("limited") or {}
    start = cp.get("start") or {}
    part, limit, secs = lim.get("part"), num(lim.get("limit_c")), num(lim.get("t_cold_s"))
    at = num((lim.get("at_limit_c") or {}).get(part)) if part else None
    if lim.get("em_run") is not True or limit is None or not secs or at is None or abs(at - limit) > LIMIT_MATCH_K:
        raise SaveRefused("not_a_record", "The run is limited by a temperature, but it does not state the values at that "
                                          "instant and the time to it from cold; it is not filed.")
    return {"part": str(part), "limit_c": limit, "seconds": secs, "start_c": num(start.get("coil_temp_c")),
            "at_limit_c": dict(lim.get("at_limit_c") or {})}


def check_answer(out: Dict[str, Any], accepted: bool) -> Optional[Dict[str, Any]]:
    """Refuse an answer that is no result; else the time-limited mark (``None`` for a steady one)."""
    cp = out.get("coupling") or {}
    if cp.get("runaway"):
        raise SaveRefused("runaway", "The temperatures did not settle (thermal runaway); the run is not filed.")
    mark = time_limited(cp)
    if not accepted:
        raise SaveRefused("not_converged", "The run did not settle, so it is not a result of this duty; it is not filed.")
    s = (out.get("transient") or {}).get("summary") or {}
    t_max, t_lim = num(cp.get("magnet_temp_max_c")), num(s.get("magnet_limit_c"))
    if cp.get("magnet_over_limit") or (t_max is not None and t_lim is not None and t_max > t_lim):
        raise SaveRefused("magnet_over_limit", "The magnets are over the working temperature of their grade; the run is not filed.")
    loss = _dml.loss_pct(s)
    cold = (cp.get("br_loss") or {}).get("cold_start") or {}
    worst = max((v for v in (loss, num(cold.get("loss_pct"))) if v is not None), default=None)
    if worst is not None and worst >= _dml.BR_LOSS_LIMIT_PCT:
        raise SaveRefused("br_loss", "The magnets lose %.2f %% of Br at this point (the limit is %s); the run is not filed."
                                     % (worst, _dml.words()))
    return mark


def check_settings(s: Dict[str, Any]) -> None:
    """Refuse a run that was solved below the settings of a final point, by what the SOLVE states, not the request."""
    steps, rows = num(s.get("n_steps_per_period")), num(s.get("gap_layers_effective"))
    if steps is None or steps < MIN_STEPS or rows != GAP_ROWS:
        raise SaveRefused("not_final_settings", "A stored result needs %d or more steps per period and %d gap rows per side; this "
                                                "run states %s and %s; it is not filed."
                                                % (MIN_STEPS, GAP_ROWS, *("nothing" if v is None else "%g" % v for v in (steps, rows))))


def check_point(s: Dict[str, Any], entry: Dict[str, Any]) -> None:
    for key, solved in (("current_arms", "I_phase_rms_A"), ("rpm", "rpm"), ("gamma_deg", "gamma_deg")):
        want, got = num(entry.get(key)), num(s.get(solved))
        if want is None and key == "gamma_deg":
            want = 0.0
        if want is None or got is None or abs(want - got) > POINT_TOL[key]:
            raise SaveRefused("operating_point_moved", "The run was solved at %s = %s, the duty states %s; it is not filed "
                                                       "under that duty." % (key, got, want))


# ── the bodies of the three saves ───────────────────────────────────────────────────────────────────────────────────

def notes(mark: Optional[Dict[str, Any]], s: Dict[str, Any], day: str) -> Dict[str, Optional[str]]:
    coil, mag = num(s.get("coil_temp_C")), num(s.get("magnet_temp_used_c"))
    temps = "coil %s C, magnets %s C" % tuple("?" if t is None else "%.1f" % t for t in (coil, mag))
    if mark is None:
        return {"mesh": "Final point %s: %s from the coupled run" % (day, temps), "duty": None}
    start = "cold" if mark["start_c"] is None else "%.0f C" % mark["start_c"]
    return {"mesh": "TIME-LIMITED point %s, not continuous: %s reaches %.0f C after %.0f s from %s; values at that instant (%s)"
                    % (day, mark["part"], mark["limit_c"], mark["seconds"], start, temps),
            "duty": "Time-limited, not continuous: %s %.0f C after %.0f s, from cold%s"
                    % (mark["part"], mark["limit_c"], mark["seconds"],
                       "" if mark["start_c"] is None else " (%.0f C)" % mark["start_c"])}


def duty_note(old: Any, line: Optional[str]) -> Optional[str]:
    """The duty's note with the run's time-limited line in place of an earlier one; ``None`` = leave the note alone."""
    had = str(old or "").splitlines()
    rest = [x for x in had if not x.startswith("Time-limited, not continuous:")]
    if line is None and len(rest) == len(had):
        return None
    return "\n".join([*rest, *([line] if line else [])]).strip()


def settings_of(entry: Dict[str, Any], drive: str, s: Dict[str, Any], note: str) -> Dict[str, Any]:
    """The panel settings to file: the duty's stored ones with what THIS run solved written over them."""
    run = (entry.get("runs") or {}).get(drive)
    base = run.get("settings") if isinstance(run, dict) and isinstance(run.get("settings"), dict) else entry.get("mesh")
    m = copy.deepcopy(base) if isinstance(base, dict) else {}
    for key, field in (("sim.current", "I_phase_rms_A"), ("sim.rpm", "rpm"), ("sim.gamma", "gamma_deg"),
                       ("sim.coilTemp", "coil_temp_C"), ("sim.stepsPP", "n_steps_per_period"),
                       ("mesh.gapLayers", "gap_layers_effective"), ("sim.endWinding", "end_winding_factor")):
        if num(s.get(field)) is not None:
            m[key] = s[field]
    if num(s.get("magnet_temp_used_c")) is not None:
        m["sim.magnetTempC"] = str(s["magnet_temp_used_c"])
    m["sim.drive"] = drive
    m["mesh.note"] = note
    return m


# ── the route's two halves ──────────────────────────────────────────────────────────────────────────────────────────

def _solved_geo_sig(body: Dict[str, Any]) -> str:
    from motor_ai_sim.config import get_config
    from motor_ai_sim.routes._validation import parse_geo_override
    from motor_ai_sim.routes.presets import _geo_sig
    g = dict((get_config().get("geometry") or {}))
    g.update(parse_geo_override(body.get("geo")) or {})
    return _geo_sig(g)


def steps_of(body: Dict[str, Any]) -> Tuple[Optional[float], str]:
    """The steps per period this run will solve and the field that sets them.

    The solver delivers the count it is asked for: a count that does not divide the slip ring raises the ring.  A sine run
    takes the request's own count (named by then, also when the request left it out); a bridge takes
    ``inverter.n_steps_per_period``, else the carrier's rule.
    """
    from motor_ai_sim.routes import coupled as _rc
    if _rc._coupled_drive(body) not in _rc._BRIDGE_DRIVES:
        return num(body.get("n_steps_per_period")), "n_steps_per_period"
    inv = body.get("inverter") if isinstance(body.get("inverter"), dict) else {}
    field = "inverter.n_steps_per_period"
    if inv.get("n_steps_per_period") is not None:
        return num(inv["n_steps_per_period"]), field
    f_c = num(inv.get("f_carrier_hz")) or num(_rc._drive_carrier(body, default=True)["hz"])
    f_el = (num(body.get("rpm")) or 0.0) * _rc._pole_pairs(body) / 60.0
    return (float(_rc._pwm_steps_per_period(f_c, f_el)) if f_c and f_el else None), field


def prepare(body: Dict[str, Any], authorization: Optional[str], *, recorded: bool, refuse) -> Dict[str, Any]:
    """Everything that can refuse the save before the solve.  ``refuse(message, fields, code)`` builds the route's 422."""
    from motor_ai_sim import takes as _tk
    from motor_ai_sim.config import get_config
    from motor_ai_sim.routes import family as _fam
    from motor_ai_sim.routes.coupled import _solve_to
    from motor_ai_sim.mesh_settings import resolve_gap_layers
    names = {k: str(body.get(k) or "").strip() for k in ("die", "config", "duty")}
    missing = [k for k, v in names.items() if not v]
    if missing:
        raise refuse("store_run needs the die, the configuration and the duty by name (missing: %s)." % ", ".join(missing),
                     missing, "store_run_target")
    if not recorded or str((body.get("inverter") or {}).get("record_as") or "").strip().lower() == "alt_carrier":
        raise refuse("store_run files the run as the duty's answer; this request says it is not that (record false, one "
                     "winding set open, or a second carrier).", ["store_run"], "store_run_errand")
    if _solve_to(body) == "continuous":
        raise refuse("store_run files a run at the duty's own current; a search for the continuous current ends at another one.",
                     ["solve_to"], "store_run_search")
    steps, field = steps_of(body)
    if steps is None or steps < MIN_STEPS:
        raise refuse("store_run files a final point: send %s %d or more (this run would use %s)."
                     % (field, MIN_STEPS, "no stated number" if steps is None else "%g" % steps), [field], "store_run_steps")
    rows = resolve_gap_layers(body.get("gap_layers"))[0]
    if rows != GAP_ROWS:
        raise refuse("store_run files a final point: send gap_layers %d (this run would use %g)." % (GAP_ROWS, rows),
                     ["gap_layers"], "store_run_gap_layers")
    die, cfg = _fam._check_name(names["die"], "die"), _fam._check_name(names["config"], "configuration")
    who = _fam._require_catalog_write_core(authorization)
    who["take_id"] = _tk._REQ_TAKE_ID.get()
    _fam._require_die_write(die, who, cfg)
    entry = _fam.duty_entry(die, cfg, names["duty"])
    if entry is None:
        from fastapi import HTTPException
        raise HTTPException(404, detail="duty '%s' not found in %s/%s" % (names["duty"], die, cfg))
    for key, sent in (("current_arms", "I_phase_rms"), ("rpm", "rpm"), ("gamma_deg", "gamma_deg")):
        want, got = num(entry.get(key)), num(body.get(sent))
        if key == "gamma_deg":
            want, got = want or 0.0, got or 0.0
        if want is None or got is None or abs(want - got) > POINT_TOL[key]:
            raise refuse("store_run: %s is %s in the request and %s in the duty. Send the duty's own point, or change the "
                         "duty first." % (sent, body.get(sent), entry.get(key)), [sent], "store_run_point")
    held = body.get("hold_torque")
    if str(held).strip().lower() not in ("false", "0", "no", "off"):
        raise refuse("store_run files the duty at its own current: send hold_torque false, otherwise the run may change the "
                     "current to keep the torque.", ["hold_torque"], "store_run_hold")
    cfg_doc = _fam._load_yaml(_fam._cfg_file(die, cfg), "configuration")
    own = {**(cfg_doc.get("materials") or {}), **{k: v for k, v in (entry.get("materials") or {}).items() if v}}
    live = _fam._live_saved_materials(get_config())
    asked = body_assignment(body)
    solved = {**live, **{k: v for k, v in asked.items() if k in _fam._SAVED_MATERIAL_KEYS}}
    diffs = ["%s: %s in the run, %s in the duty" % (k, solved[k], own[k]) for k in _fam._SAVED_MATERIAL_KEYS
             if solved.get(k) and own.get(k) and solved[k] != own[k]]
    if diffs:
        raise refuse("store_run: the run would use other materials than the duty (%s)." % "; ".join(diffs), ["mat"],
                     "store_run_materials")
    sig = _solved_geo_sig(body)
    _fam._check_result_destination(die, cfg, sig, "store_run")
    return {"die": die, "config": cfg, "duty": names["duty"], "who": who, "geo_sig": sig,
            "point": {k: entry.get(k) for k in ("mode", "current_arms", "rpm", "gamma_deg")},
            "assignment_sig": assignment_signature(asked) or None}


@one_save_at_a_time
def _file(plan: Dict[str, Any], out: Dict[str, Any], accepted: bool, filed: List[str]) -> Dict[str, Any]:
    """The three saves; each one that is in the record is added to ``filed``, which outlives a refusal of the next.  One save of the
    catalogue for all three: the duty that was checked is the duty that gets them, and nobody reads or changes it between two of them."""
    from motor_ai_sim.result_verification import assess
    from motor_ai_sim.routes import family as _fam
    die, cfg, duty, who = plan["die"], plan["config"], plan["duty"], plan["who"]
    mark = check_answer(out, accepted)
    transient = out.get("transient") or {}
    s = copy.deepcopy(transient.get("summary") or {})
    entry = _fam.duty_entry(die, cfg, duty)
    if entry is None:
        raise SaveRefused("duty_gone", "The duty was removed or renamed while the run was solving; nothing is filed.")
    if any((entry.get(k) or 0) != (plan["point"][k] or 0) for k in plan["point"]):
        raise SaveRefused("duty_changed", "The duty was changed while the run was solving; nothing is filed.")
    check_point(s, entry)
    check_settings(s)
    s["_geoSig"] = plan["geo_sig"]
    when = transient.get("computed_at") or out.get("computed_at")
    if when:
        s["_runAt"] = when
    payload = {k: v for k, v in transient.items() if k not in HEAVY_KEYS}
    payload["summary"] = s
    # the two refusals of the last save, asked first: the three writes are filed together or not at all
    verdict = assess(s, payload)
    if verdict["status"] == "reject":
        raise SaveRefused("result_not_verified", "The run is not verified and is not filed: %s." % "; ".join(verdict["reasons"]))
    if len(json.dumps(payload, default=str).encode("utf-8")) > _fam._RUN_MAX_BYTES:
        raise SaveRefused("payload_too_large", "The run's waveforms are larger than one stored run may be; it is not filed.")
    drive = _fam._drive_of(None, None, s)
    shaft = shaft_numbers(s, str(entry.get("mode") or "motor"))
    result = result_of(s, shaft)
    if shaft["torque_nm"] is None or shaft["efficiency_pct"] is None:
        raise SaveRefused("numbers_missing", "The run does not state its torque or its losses; it is not filed.")
    text = notes(mark, s, str(when or "")[:10])
    settings = settings_of(entry, drive, s, text["mesh"])
    spec = _fam.DutySpec(name=duty, mode=entry.get("mode") or "motor", current_arms=entry.get("current_arms"),
                         rpm=entry.get("rpm"), gamma_deg=entry.get("gamma_deg"), drive=drive,
                         torque_nm=shaft["torque_nm"], power_kw=shaft["power_kw"], mesh=settings, summary=s,
                         note=duty_note(entry.get("note"), text["duty"]), assignment_sig=plan["assignment_sig"])
    _fam._upsert_duty(_fam.DutyCreate(die=die, config=cfg, duty=spec), who, may_move=False)
    filed.append("duty")
    _fam.record_duty_result(_fam.DutyResult(die=die, config=cfg, duty=duty, result=result, geo_sig=plan["geo_sig"],
                                            drive=drive, assignment_sig=plan["assignment_sig"]), who)
    filed.append("result")
    r = _fam.record_duty_run(_fam.DutyRunSave(die=die, config=cfg, duty=duty, drive=drive, settings=settings, summary=s,
                                              payload=payload, assignment_sig=plan["assignment_sig"]), who)
    filed.append("run")
    log.info("run_save: %s/%s/%s filed from the coupled run of %s%s", die, cfg, duty, when,
             " (time-limited)" if mark else "")
    return {"ok": True, "die": die, "config": cfg, "duty": duty, "drive": drive, "primary": r.get("primary"),
            "payload_file": r.get("payload_file"), "fields": r.get("fields"), "torque_nm": shaft["torque_nm"],
            "power_kw": shaft["power_kw"], "result": result, "time_limited": mark}


def _partly(filed: List[str]) -> str:
    """The first words of a refusal that came after some of the saves were already made."""
    return "" if not filed else "Filed only in part (in the duty: %s); the next save did not finish. " % ", ".join(filed)


def store(plan: Dict[str, Any], out: Dict[str, Any], accepted: bool) -> Dict[str, Any]:
    """File the answer; never raises (the solve is worth more than the save)."""
    from fastapi import HTTPException
    filed: List[str] = []
    where = {**{k: plan[k] for k in ("die", "config", "duty")}, "filed": filed}
    try:
        return {**_file(plan, out, accepted, filed), "filed": filed}
    except SaveRefused as exc:
        return {"ok": False, "code": exc.code, "message": exc.message, **where}
    except HTTPException as exc:
        d = exc.detail if isinstance(exc.detail, dict) else {"message": str(exc.detail)}
        return {"ok": False, "code": d.get("code") or d.get("error") or "http_%s" % exc.status_code,
                "message": _partly(filed) + (d.get("message") or str(exc.detail)), **where}
    except Exception as exc:  # noqa: BLE001 - reported beside the answer
        log.exception("run_save: %s/%s/%s could not be filed", plan["die"], plan["config"], plan["duty"])
        return {"ok": False, "code": "save_failed",
                "message": _partly(filed) + "The run is finished but could not be filed (%s)." % type(exc).__name__, **where}
