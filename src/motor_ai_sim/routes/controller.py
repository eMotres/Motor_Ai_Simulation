"""Controller routes — ``/api/controller``.

The Controller tab's whole backend:

  ``GET  /devices``            the catalogue rows (the browsable MOSFET table)
  ``GET  /devices/{part}``     one card, whole, with its provenance
  ``POST /devices``            add a card (ADMIN only; validated; writes ``config/devices``)
  ``GET  /topologies``         the presets + THIS machine's coils, so the
                               mapping table can be drawn before anything is
                               solved
  ``POST /schematic``          the power schematic for a topology, without
                               solving — what the tab redraws on every change
  ``POST /solve``              losses, junction temperatures, the two
                               efficiencies, the DC-link ripple and one
                               electrical period of the waveform
  ``GET  /last``               what this tab last showed

SOLVER ISOLATION, the rule ``routes/thermal.py`` states and ``routes/bearings``
keeps: **nothing here solves a field.**  It is arithmetic over a device card, a
winding layout read-only and an operating point the caller states (or the duty
record already holds).  It never starts an electromagnetic transient, never
touches the thermal or mechanical caches and never writes a die file.  The one
thing it does write is the duty's ``controller`` block — the same seam every
other kind uses (:func:`duty_results.note_controller`) — and the device card
the "Add device" form posts.

WHERE THE DEFAULTS COME FROM, and it is never ``motor_config.yaml``: the
operating point is the DUTY's (``duty_results`` -> ``coupled`` -> the record's
``inverter`` block and its ``point``), exactly as the project's rule says.  The
response's ``sources`` block names, field by field, whether a number came from
the duty record, from the request, or from a stated default.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import time
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query

from motor_ai_sim.auth import require_admin

from motor_ai_sim import duty_results as _DR
from motor_ai_sim import run_history as _RH
from motor_ai_sim import workspace as _WSP
from motor_ai_sim.inverter import devices as _dev
from motor_ai_sim.inverter import drive_source as _DS
from motor_ai_sim.inverter import schematic as _schem
from motor_ai_sim.inverter.losses import ControllerRefusal, solve_controller
from motor_ai_sim.inverter.topology import (TOPOLOGY_PRESETS, TopologyError,
                                            build_topology, coils_from_winding)

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/controller", tags=["controller"])

_HISTORY = _RH.history_for("controller.solve")
_RH.register_kind("controller.solve")

#: What ``GET /last`` serves - the tab's own restore, PER WORKSPACE (it was one dict per process: the last solve of whoever solved last).
#: One entry, ``"last"``.
_LAST = _WSP.ws_map("controller.last", 2)


# ---------------------------------------------------------------------------
# Refusals, in the project's shape
# ---------------------------------------------------------------------------

def _refuse(message: str, fields: Optional[List[str]] = None,
            code: str = "bad_controller") -> HTTPException:
    return HTTPException(status_code=422, detail={
        "error": code, "message": message, "fields": list(fields or [])})


# ---------------------------------------------------------------------------
# The machine
# ---------------------------------------------------------------------------

def _named_machine(die: Any, cfg: Any) -> Optional[Tuple[Dict[str, Any], Dict[str, Any], str]]:
    """``(geometry, winding, its name)`` of a configuration a request NAMES,
    read from the catalog — ``None`` when it names none, names the one that is
    loaded (the live machine then stands, unsaved edits included) or cannot be
    read."""
    if not (die and cfg):
        return None
    ctx = _DR.active_context()
    if ctx and (str(die), str(cfg)) == (ctx[0], ctx[1]):
        return None
    try:
        from motor_ai_sim.motor_designation import geometry_of
        from motor_ai_sim.routes import family as _fam
        cfg_doc = _fam.config_doc(str(die), str(cfg))
        if not isinstance(cfg_doc, dict):
            return None
        geo = geometry_of(_fam._load_yaml(_fam._die_file(str(die)), "die"), cfg_doc)
    except Exception:                                       # noqa: BLE001
        return None
    if _num(geo.get("num_slots")) is None or _num(geo.get("num_poles")) is None:
        return None
    return geo, dict(cfg_doc.get("winding") or {}), f"{die} / {cfg}"


def _live_machine(body: Dict[str, Any]) -> Dict[str, Any]:
    """Slots, poles, layers and connection — request first, then the
    configuration the request names, then the loaded machine.

    A request that names another configuration than the loaded one gets THAT
    motor: its duty record supplies the current and the power, and the pole
    count of whatever is loaded would put them at a wrong frequency, on a wrong
    coil map and on wrong parallel paths."""
    out: Dict[str, Any] = {}
    src: Dict[str, str] = {}
    try:
        from motor_ai_sim.config import get_config
        cfg = get_config()
        geo = dict(cfg.get("geometry", {}) or {})
        wnd = dict(cfg.get("winding", {}) or {})
    except Exception:                                       # noqa: BLE001
        geo, wnd = {}, {}
    whose = "the loaded machine's"
    named = _named_machine(body.get("die"), body.get("config"))
    if named is not None:
        geo, wnd, whose = named[0], named[1], f"{named[2]}:"
    for key, live, default in (("num_slots", geo.get("num_slots"), None),
                               ("num_poles", geo.get("num_poles"), None)):
        if body.get(key) is not None:
            out[key], src[key] = body[key], "the request"
        elif live is not None:
            out[key], src[key] = live, f"{whose} geometry"
        else:
            out[key], src[key] = default, "not available"
    if body.get("single_layer") is not None:
        out["single_layer"], src["single_layer"] = bool(body["single_layer"]), "the request"
    else:
        out["single_layer"] = int(wnd.get("layers") or 1) == 1
        src["single_layer"] = f"{whose} winding block"
    out["winding_layout"] = body.get("winding_layout")
    if out["winding_layout"]:
        src["winding_layout"] = "the request"
    # 2026-09-27: the winding's parallel paths — every coil carries
    # I_phase / n_parallel, and a per-coil bridge must be costed at THAT.
    if body.get("winding_n_parallel") is not None:
        out["winding_n_parallel"] = body["winding_n_parallel"]
        src["winding_n_parallel"] = "the request"
    elif wnd.get("n_parallel") is not None:
        out["winding_n_parallel"] = int(wnd.get("n_parallel") or 1)
        src["winding_n_parallel"] = f"{whose} winding block"
    return {"values": out, "sources": src, "winding": wnd}


def _num(v: Any) -> Optional[float]:
    try:
        if v is None:
            return None
        x = float(v)
        return None if (math.isnan(x) or math.isinf(x)) else x
    except (TypeError, ValueError):
        return None


def _point_label(coupled: Dict[str, Any], kind: str) -> str:
    """What the resolved point is called, for the tab's header line.

    Owner 2026-09-22 (production, CIANO14 50 edited / L15 / rated edited): the
    S1-verified continuous rating REPLACES the coupled record's own ``em`` with
    the S1 machine (``continuous_rating.record_is_s1``) — a controller solved
    from it must say so, never "solved for the duty" as if it were the
    setpoint that was typed on the Simulation tab.
    """
    if kind == "coupled":
        cr = coupled.get("continuous_rating") or {}
        if isinstance(cr, dict) and cr.get("record_is_s1"):
            return "the S1 point"
        if coupled.get("mode") == "limited":
            return "the point at the limit"
        return "the duty's steady point"
    if kind == "pwm":
        return "the PWM run"
    if kind == "standalone":
        return "the standalone electromagnetic solve"
    return "the duty"


def _hidden_config(die: Optional[str], cfg: Optional[str]) -> bool:
    """True when ``<die>/<cfg>`` is a PRIVATE configuration the caller has no
    grant for (``motor_access.may_see_config``).  The controller routes then
    answer exactly as for a machine that has nothing stored: empty settings, no
    saved record - never an error that tells the two apart."""
    if not (die and cfg):
        return False
    try:
        from motor_ai_sim import motor_access as _ma
        return _ma.hidden_for_request(str(die), str(cfg))
    except Exception:                                       # noqa: BLE001
        return False


def _duty_defaults(die: Optional[str], cfg: Optional[str],
                   duty: Optional[str]) -> Dict[str, Any]:
    """The duty's own operating point and inverter block, or ``{}``.

    NEVER ``motor_config.yaml``: the project's rule is that every run setting
    comes from the duty / Simulation tab.  A delta duty's ``point.I_phase_rms``
    is the LINE current (the records are written that way), so the machine
    phase current is taken from the coupled record's
    ``inverter.I_phase_rms_solved_A`` when it is there and derived otherwise —
    and which of the two it was is reported.

    ``p_ac_W`` — the inverter's AC OUTPUT power, i.e. the motor's electrical
    INPUT power — is never typed by anyone (owner 2026-09-22: "I don't get
    where to enter this").  It is resolved through :func:`report.duty_em_source`
    (the SAME lookup a report page uses: a coupled record whatever state it is
    in — steady, at a limit, or the S1-verified machine a ``solve_to:
    continuous`` run replaced it with — a PWM run, or a plain standalone
    electromagnetic solve) and :func:`report.shaft_view` (the SAME formula
    every table of this document prints: ``P_elec = P_rotor + P_loss_em`` for a
    motor), so a report and this tab can never print two different inputs for
    one duty.  The OLD formula here required the mechanical/bearing block
    (``efficiency_shaft`` + ``P_loss_total_incl_mech_W``) to exist, which is
    absent on a machine with no bearings assigned or a background pass — and
    ``p_ac_W`` does not need a bearing at all, only the rotor power and the
    electromagnetic loss.  The current and the power are read off this SAME
    resolved record — never the coupled record's power beside the Simulation
    tab's setpoint current, which is the mismatch the owner's screenshot showed
    on 2026-09-21.

    ``efficiency_shaft`` (owner 2026-09-22, production, an S1-verified
    continuous run: ``efficiency.shaft`` / ``wall_to_shaft`` came back
    ``None`` although the report prints a shaft efficiency for that exact
    record) is resolved the SAME way, through :func:`report.shaft_view`, on
    whichever ``em`` block ``duty_em_source`` handed back — never the
    persisted top-level ``coupled.efficiency_shaft``, which is only ever
    written by the coupled loop's own iterations and stays ``None`` on a
    record an S1 verification pass, a PWM run or a standalone solve produced
    instead.  With a bearing model (``P_mech_extra_W``, read off the coupled
    record or the em block, whichever carries it) this is the SKF shaft
    efficiency every report table prints; with none assigned it is the
    electromagnetic shaft efficiency ``shaft_view`` itself falls back to —
    never invented here.  Truly unavailable (no rotor power or
    electromagnetic loss at all) leaves the field absent and says why in
    ``efficiency_shaft_note``.
    """
    if not (die and cfg and duty):
        ctx = _DR.active_context()
        if not ctx:
            return {}
        die, cfg, duty = ctx
    die, cfg, duty = str(die), str(cfg), str(duty)
    try:
        # (a PRIVATE configuration reads as one with nothing stored: duty_results.get
        # and family.config_doc already answer {} / None for it)
        node = (_DR.get(die, cfg) or {}).get(duty) or {}
    except Exception:                                       # noqa: BLE001
        node = {}
    if not isinstance(node, dict):
        node = {}

    try:
        from motor_ai_sim.routes import family as _fam
        cfg_doc = _fam.config_doc(die, cfg)
        d_entry = _fam.duty_entry(die, cfg, duty)
    except Exception:                                       # noqa: BLE001
        cfg_doc, d_entry = None, None
    d_entry = d_entry if isinstance(d_entry, dict) else {}

    try:
        from motor_ai_sim import report as _R
        em_src = _R.duty_em_source(die, cfg, duty, cfg_doc, d=d_entry, res=node)
    except Exception:                                       # noqa: BLE001
        em_src = {"em": {}, "kind": "none", "inverter": {}}
    em: Dict[str, Any] = em_src.get("em") or {}
    kind = str(em_src.get("kind") or "none")

    out: Dict[str, Any] = {"die": die, "config": cfg, "duty": duty,
                           "em_source": kind}
    src: Dict[str, str] = {}
    if kind == "none":
        out["_sources"] = src
        return out

    coupled = node.get("coupled") if isinstance(node.get("coupled"), dict) else {}
    thermal = node.get("thermal") if isinstance(node.get("thermal"), dict) else {}
    inv = em_src.get("inverter") or coupled.get("inverter") or thermal.get("inverter") or {}
    point = thermal.get("point") or {}
    where = f"the duty's {kind} record" if kind != "coupled" else "the duty's coupled record"

    sd = str(inv.get("star_delta") or em.get("star_delta") or "star").lower()
    out["star_delta"] = sd
    src["star_delta"] = where

    # THE CURRENT: the SAME record ``em`` (and its ``inverter`` block, when
    # there is one) that ``p_ac_W`` below is read from — never mixed with the
    # Simulation tab's setpoint (``thermal.point``), which is a DIFFERENT
    # record on a run that moved off it (e.g. the S1-verified machine).
    i_solved = (inv.get("I_phase_rms_solved_A") or em.get("I_phase_rms_solved_A")
               or em.get("I1_phase_rms_A") or em.get("I_phase_rms_A"))
    if i_solved is not None:
        out["i_phase_rms_A"] = float(i_solved)
        src["i_phase_rms_A"] = (f"{where} (the current the machine actually "
                                f"drew, from {_point_label(coupled, kind)})")
    elif point.get("I_phase_rms") is not None:
        raw = float(point["I_phase_rms"])
        out["i_phase_rms_A"] = raw / math.sqrt(3.0) if sd == "delta" else raw
        src["i_phase_rms_A"] = (
            "the duty's point (a delta duty's point.I_phase_rms is the LINE "
            "current, so it was divided by sqrt(3))" if sd == "delta"
            else "the duty's point")

    for k_out, k_in, w in (("v_dc_V", "v_dc_V",
                            "the duty's own PWM bus (the real voltage it was "
                            "solved at)"),
                           ("f_carrier_hz", "f_carrier_hz",
                            "the duty's own PWM carrier"),
                           ("modulation_index", "m",
                            "the duty's inverter block (the modulator's own "
                            "ratio; it transfers unchanged to the real "
                            "bridge)")):
        if inv.get(k_in) is not None:
            out[k_out] = float(inv[k_in])
            src[k_out] = w

    rpm = _num(point.get("rpm")) or _num(d_entry.get("rpm")) or _num(em.get("rpm"))
    if rpm is not None:
        out["rpm"] = float(rpm)
        src["rpm"] = "the duty's point"
        try:
            poles = float(_live_machine({"die": die, "config": cfg})["values"]["num_poles"] or 0)
            if poles:
                out["f_elec_hz"] = float(rpm) / 60.0 * (poles / 2.0)
                src["f_elec_hz"] = "rpm x pole pairs"
        except Exception:                                   # noqa: BLE001
            pass

    # THE FUNDAMENTAL PHASE (COIL) VOLTAGE — the one field a SINE duty (no
    # PWM inverter block at all) needs so its own modulation index and power
    # factor can be derived below (:func:`_build_request`) instead of being
    # required from the web (owner 2026-09-22, production: "Error: send
    # modulation_index ... or power_factor" on a duty solved with sine
    # current).  ``V1_phase_V`` — never ``V_phase_peak_V``/``V_phase_rms_V``,
    # which are the WHOLE waveform's peak/rms, harmonics included — is the
    # harmonic-decomposed fundamental (``simulation/postproc.voltage_harmonics``),
    # and it is already the quantity the bridge must synthesise: in star the
    # phase voltage, in DELTA the coil voltage, which IS the line-to-line
    # voltage the bridge terminals see (the winding IS the line — no separate
    # delta handling needed here, only inside ``pwm.modulation_index`` itself).
    v1 = _num(em.get("V1_phase_V"))
    if v1 is not None and v1 > 0:
        out["v1_phase_peak_V"] = float(v1)
        src["v1_phase_peak_V"] = (
            f"{where} (the fundamental phase/coil voltage the solver "
            "reports, V1_phase_V)")

    # THE POWER: rotor power (from the SAME em block, deriving it off the
    # torque exactly as the report's headline does when the record carries no
    # ``P_mech_W`` of its own) plus the electromagnetic loss —
    # ``report.shaft_view``'s ``P_elec_W``, motor-side.  No bearing block is
    # needed for this number; only ``efficiency_shaft`` (below) is.
    mode = ("generator" if str(d_entry.get("mode")
                              or em.get("op_mode") or "").lower().startswith("gen")
           else "motor")
    # POWER DIRECTION (owner 2026-09-28): a machine run inherits it from the
    # duty — a generator duty is a generator on an active rectifier.
    out["power_direction"] = mode
    src["power_direction"] = ("the duty's mode" if d_entry.get("mode")
                              else f"{where} (op_mode)" if em.get("op_mode")
                              else "no mode on the duty: motor")
    # THE INDUCTANCE the carrier sees: the SMALL-SIGNAL L_d/L_q of this very
    # record — only with explicit differential provenance
    # (simulation/ldq_provenance).  A saved duty solved before 2026-10-11
    # carries Ld_inc_mH as the frozen-permeability SECANT (1.7-2.4x the
    # small-signal value on a saturated machine, so the ripple would be read
    # that much low); a regularized probe (non-monotone B-H table) is no
    # derivative.  Both are refused with the reason, never used.
    # Star-equivalent for delta.
    from motor_ai_sim.simulation.ldq_provenance import (
        is_differential, not_usable_note)
    if (em.get("Ld_inc_mH") is not None and em.get("Lq_inc_mH") is not None
            and not is_differential(em)):
        out["ripple_l_note"] = not_usable_note(em)
        src["ripple_l"] = f"{where}: {out['ripple_l_note']}"
    elif em.get("Ld_inc_mH") is not None and em.get("Lq_inc_mH") is not None:
        kd, kq = (("Ld_eq_star_mH", "Lq_eq_star_mH") if sd == "delta"
                  else ("Ld_mH", "Lq_mH"))
        ldv, lqv = _num(em.get(kd)), _num(em.get(kq))
        if ldv and lqv and ldv > 0 and lqv > 0:
            out["ripple_ld_mH"], out["ripple_lq_mH"] = ldv, lqv
            src["ripple_l"] = (f"{where}: differential {kd}/{kq} "
                               f"({ldv:.4g}/{lqv:.4g} mH)")
    # SIX-PHASE WINDING (owner 2026-09-28): the EM record says which paths
    # are set 1 / set 2 and carries the machine's own L_xy.
    six = em.get("six_phase") if isinstance(em.get("six_phase"), dict) else None
    if six and six.get("set1_paths"):
        out["six_phase"] = six
        src["six_phase"] = f"{where} (six-phase winding: two in-phase sets)"
    g = _num(em.get("gamma1_deg"))
    if g is None:
        g = _num(em.get("gamma_deg"))
    if g is not None:
        out["gamma_deg"] = g
    t2d = _num(em.get("T_em_avg_Nm"))
    p_mech = _num(em.get("P_mech_W"))
    if p_mech is None and t2d is not None and rpm:
        p_mech = abs(t2d) * 2.0 * math.pi * float(rpm) / 60.0
    em_for_sv = {**em, "P_mech_W": p_mech} if p_mech is not None else em

    # THE BEARING BLOCK, for ``shaft_view`` below — the SAME construction
    # ``report._cpl_shaft_view`` uses for every table of the document, not
    # the persisted top-level ``coupled.efficiency_shaft`` field (owner
    # 2026-09-22, production, CIANO14 50 edited / L15 / rated edited, an
    # S1-verified continuous run): that field is only ever written by the
    # coupled loop's OWN iterations, and stays ``None`` on a record whose
    # answer came from elsewhere afterwards — the S1 verification pass
    # (``routes/coupled.py``, ``continuous_rating['record_is_s1']``) REPLACES
    # ``em`` with the verified machine but never re-derives that top-level
    # field, and a plain PWM or standalone record never had it at all.
    # ``P_mech_extra_W`` is the one number every such pass DOES carry (it is
    # a postprocessing output, not the loop's own bookkeeping) — the coupled
    # record's own first, the em block's (the S1/PWM/standalone machine)
    # second.
    p_extra = _num(coupled.get("P_mech_extra_W"))
    if p_extra is None:
        p_extra = _num(em.get("P_mech_extra_W"))
    brg = ({"has_bearings": True, "P_mech_extra_W": p_extra}
           if p_extra is not None else None)
    sv = _R.shaft_view(em_for_sv, brg, mode)
    if sv.get("P_elec_W") is not None:
        out["p_ac_W"] = float(sv["P_elec_W"])
        src["p_ac_W"] = (f"{where}: report.shaft_view's P_elec_W (rotor power "
                         f"plus the electromagnetic loss) at {_point_label(coupled, kind)} "
                         "— the motor's electrical input power")
    if t2d is not None:
        out["torque_Nm"] = t2d
    # the shaft-side convention (motor_ai_sim.shaft_convention): the controller's torque is the shaft torque at the
    # coupling, the same boundary as its power - not the 2-D field torque
    from motor_ai_sim.shaft_convention import coupling_torque as _ct, has_marker as _hm
    if _hm(em):
        out["shaft_conv"] = 1
        out.pop("torque_Nm", None)
        _tc = _ct({**em, "P_mech_extra_W": p_extra if p_extra is not None else em.get("P_mech_extra_W"),
                   "rpm": em.get("rpm") or rpm})
        if _tc is not None:
            out["torque_Nm"] = _tc
            src["torque_Nm"] = f"{where}: the shaft torque at the coupling (core loss on the shaft)"

    # ``efficiency_shaft`` rides ALONGSIDE, for the wall-to-shaft column — but
    # ``p_ac_W`` above never depends on it existing.  ``shaft_view`` itself
    # decides what "the ONE shaft efficiency" means here: with a bearing
    # model, bearings + windage taken off the shaft (SKF model); with none
    # assigned, the electromagnetic shaft efficiency the report prints for
    # this machine instead (never invented, never left silently absent when
    # the report would print something) — see ``shaft_view``'s own
    # docstring.  Only when even that cannot be formed (no rotor power / no
    # electromagnetic loss on this record) does the field stay absent, with
    # a reason.
    if brg is not None and sv.get("eta_shaft") is not None:
        out["efficiency_shaft"] = float(sv["eta_shaft"])
        src["efficiency_shaft"] = (
            f"{where}: report.shaft_view's eta_shaft (bearings + windage "
            f"taken off the shaft, SKF model) at {_point_label(coupled, kind)}")
    elif sv.get("eta_em") is not None:
        out["efficiency_shaft"] = float(sv["eta_em"])
        src["efficiency_shaft"] = (
            f"{where}: report.shaft_view's eta_em — this configuration "
            "names no bearings, so the electromagnetic shaft efficiency is "
            "the one the report prints for this machine")
    else:
        out["efficiency_shaft_note"] = (
            f"{where} carries no rotor power or electromagnetic loss to "
            "balance, so no shaft efficiency could be resolved")

    if out.get("i_phase_rms_A") is not None and out.get("p_ac_W") is not None:
        out["solved_for_line"] = (
            f"solved for {_point_label(coupled, kind)}: "
            f"{out['i_phase_rms_A']:.1f} A rms · "
            f"{out['p_ac_W'] / 1000.0:.2f} kW in")
    out["_sources"] = src
    return out


# ---------------------------------------------------------------------------
# The MOSFET cooling's "take it from Thermal" button
# ---------------------------------------------------------------------------

#: The thermal tab's own housing ``cooling_mode`` vocabulary that HAS an air
#: path this module can copy, mapped onto this module's own two air modes
#: (``inverter.losses.COOLING_MODES``).  ``"air"`` is the thermal
#: simulation's forced-convection housing film (a fan/slipstream,
#: ``air_speed_mps`` a real number); ``"robotics"`` is its still-air housing
#: film (Churchill-Chu natural convection + radiation) — the same physics
#: this module's own "air — still" mode models for the device heatsink.
#: ``"liquid"`` (a jacket), ``"manual"`` (an arbitrary h with no speed/
#: correlation behind it) and ``"none"``/``""`` (the outer surface not
#: modelled in air at all) have no air state to copy, and the resolver
#: refuses by name rather than guessing.
_THERMAL_AIR_MODES = {"air": "air_forced", "robotics": "air_still"}


def _cooling_from_thermal(die: Optional[str], cfg: Optional[str],
                          duty: Optional[str]) -> Dict[str, Any]:
    """The Controller tab's "take it from Thermal" button — the loaded
    duty's OWN saved thermal record's housing air state, read back exactly
    the way :func:`_duty_defaults` reads the coupled record's electrical
    point: never ``motor_config.yaml``, never a live re-solve (this module
    never starts a field solve — see the module docstring's SOLVER
    ISOLATION rule), only whatever the Thermal tab last saved for THIS duty.

    Owner 2026-09-24: *"nuzhna knopka, chtoby vzyat' sostoyanie obduva
    vozdukha iz termo-modelirovaniya"* — the MOSFET cooling's Mode/wind-
    speed/ambient fields, filled from the SAME housing boundary condition
    the thermal solve used, not retyped by hand and not silently out of
    step with it.

    Returns ``{mode, air_speed_m_s, ambient_C, source, thermal_cooling_mode}``
    on success.  Refuses (422) when the duty has no saved thermal record at
    all, or when its housing cooling has no AIR path to copy (liquid
    jacket, a manual h, or no outer-surface model) — see
    ``_THERMAL_AIR_MODES``.
    """
    if not (die and cfg and duty):
        ctx = _DR.active_context()
        if not ctx:
            raise _refuse(
                "no configuration is loaded — open the machine this "
                "controller belongs to first", code="no_context")
        die, cfg, duty = ctx
    die, cfg, duty = str(die), str(cfg), str(duty)
    try:
        node = ({} if _hidden_config(die, cfg)
                else (_DR.get(die, cfg) or {}).get(duty) or {})
    except Exception:                                       # noqa: BLE001
        node = {}
    thermal = node.get("thermal") if isinstance(node, dict) else None
    if not isinstance(thermal, dict) or not thermal:
        raise _refuse(
            f"'{duty}' has no saved thermal state — run the Thermal "
            "simulation for this duty first, then press this button again",
            code="no_thermal_state")

    point = thermal.get("point") if isinstance(thermal.get("point"), dict) else {}
    cooling = thermal.get("cooling") if isinstance(thermal.get("cooling"), dict) else {}
    outer = cooling.get("outer") if isinstance(cooling.get("outer"), dict) else {}

    raw_mode = str(point.get("cooling_mode") or outer.get("mode") or "").strip().lower()
    ctrl_mode = _THERMAL_AIR_MODES.get(raw_mode)
    if ctrl_mode is None:
        why = {"liquid": "the housing is liquid-cooled (a jacket) in the "
                          "thermal simulation — no air state to copy",
               "manual": "the thermal simulation used a manual h for the "
                         "housing (no air-speed correlation behind it) — "
                         "no air state to copy",
               "none": "the thermal simulation's outer surface is not "
                       "modelled in air at all (cooling_mode=none) — no "
                       "air state to copy"}.get(
            raw_mode, f"the thermal simulation's housing cooling_mode "
                      f"({raw_mode or 'unset'}) has no air path this module "
                      "can copy")
        raise _refuse(f"'{duty}': {why}", code="no_air_path")

    air_speed = _num(outer.get("air_speed_mps"))
    ambient = _num(point.get("ambient_temp"))
    if ambient is None:
        raise _refuse(
            f"'{duty}': its thermal record carries no ambient temperature "
            "to copy", code="incomplete_thermal_state")
    if ctrl_mode == "air_forced" and (air_speed is None or air_speed <= 0):
        raise _refuse(
            f"'{duty}': its thermal record carries no housing air speed to "
            "copy (air_speed_mps missing or zero)",
            code="incomplete_thermal_state")

    computed_at = thermal.get("computed_at")
    when = f", computed {computed_at}" if computed_at else ""
    source = (f"the duty's saved thermal record ('{duty}'), housing "
             f"cooling_mode={raw_mode}{when}")
    return {
        "die": die, "config": cfg, "duty": duty,
        "mode": ctrl_mode,
        "air_speed_m_s": air_speed if ctrl_mode == "air_forced" else None,
        "ambient_C": ambient,
        "thermal_cooling_mode": raw_mode,
        "source": source,
    }


# ---------------------------------------------------------------------------
# Cooling INHERITANCE from Thermal — automatic, per field, per mode
# ---------------------------------------------------------------------------
# Owner 2026-09-25: *"When I set air or liquid, it should take the cooling
# parameters from Thermal. I set them there for the motor — the same ones for
# the controller by default, but they can be changed to make them different."*
#
# Replaces the 542c930 button (:func:`_cooling_from_thermal`, kept below
# unchanged for API/back-compat and its own passing tests) as the tab's
# DEFAULT behaviour: every cooling field that has a Thermal counterpart
# starts INHERITED — filled from Thermal, following it — until the owner
# types a value, at which point it is an OVERRIDE (the web's blank-means-
# inherited convention, the SAME one ``vdc``/``fsw`` already use here).
#
# THE SOURCE, in order:
#   1. the Thermal tab's CURRENT settings (:func:`_thermal_live_cooling` —
#      whatever the owner has set there right now, the same store the
#      coupled orchestrator reads to run a fresh thermal solve), when its
#      OWN cooling_mode matches the controller mode being asked about;
#   2. the duty's saved thermal record (:func:`_thermal_saved_cooling`),
#      same test, when the live panel does not match (or cannot be read);
#   3. nothing — the field stays empty/default and the caller is told why,
#      NEVER a guess across cooling modes (a liquid Thermal state has no
#      wind speed to hand an ``air_forced`` controller, for instance).
#
# Fields with no Thermal counterpart at all — R_th TIM, area basis, wetted
# area, fin efficiency, emissivity — are never touched here; they keep the
# Controller's own default/saved value, exactly as before.

#: Which of the Thermal tab's own ``cooling_mode`` words supplies THIS
#: module's cooling mode — the same pairing ``_THERMAL_AIR_MODES`` above
#: states for the legacy button, plus ``liquid`` <-> ``liquid``.
_CONTROLLER_MODE_FROM_THERMAL = {"air_forced": "air", "air_still": "robotics",
                                 "liquid": "liquid"}

#: The cooling fields Thermal can ever fill — the ONLY keys
#: :func:`_build_request` ever resolves through the chain above; every other
#: ``inverter.losses`` cooling field (R_th TIM, area basis/wetted area, fin
#: efficiency, emissivity) has no Thermal counterpart and keeps the
#: Controller's own default/saved value untouched.
COOLING_THERMAL_FIELDS = ("air_speed_mps", "t_ambient_c", "coolant",
                          "flow_lpm", "t_in_c")


def _thermal_live_cooling(authorization: Optional[str],
                          die: Optional[str] = None,
                          cfg: Optional[str] = None) -> Dict[str, Any]:
    """``thermal_settings.cooling_fields()`` of the Thermal settings of the motor
    the request is FOR (``die`` / ``cfg``; the loaded motor when it names none) —
    never another motor's, which is what an account-wide read would hand a
    controller request for a machine that is not the active one.  ``{}`` on any
    failure (a missing store is an empty store, never a 500, the same rule
    ``thermal_panel_settings`` itself states)."""
    try:
        from motor_ai_sim import thermal_settings as _TS
        raw = _TS.thermal_panel_settings(authorization, die=die, config=cfg)
        return _TS.cooling_fields(raw) if raw else {}
    except Exception:                                       # noqa: BLE001
        return {}


def _thermal_saved_cooling(die: Optional[str], cfg: Optional[str],
                           duty: Optional[str]
                           ) -> Tuple[Dict[str, Any], Optional[str]]:
    """The duty's saved thermal record's cooling, in the SAME shape
    :func:`_thermal_live_cooling` returns (``cooling_mode``/``ambient_temp``/
    ``air_speed_mps``/``fluid``/``flow_lpm``/``fluid_temp_in_c``) — ``({},
    None)`` when there is none.  The FALLBACK tier: only consulted when the
    live Thermal panel is set to a different mode than the one being asked
    for (see :func:`_thermal_cooling_for_mode`)."""
    if die and cfg and not duty:
        # a motor was named without a duty: the active duty counts only if it is
        # this motor's - never another motor's saved record
        ctx = _DR.active_context()
        if not ctx or (ctx[0], ctx[1]) != (die, cfg):
            return {}, None
        duty = ctx[2]
    elif not (die and cfg and duty):
        ctx = _DR.active_context()
        if not ctx:
            return {}, None
        die, cfg, duty = ctx
    try:
        node = ({} if _hidden_config(die, cfg)
                else (_DR.get(str(die), str(cfg)) or {}).get(str(duty)) or {})
    except Exception:                                       # noqa: BLE001
        node = {}
    thermal = node.get("thermal") if isinstance(node, dict) else None
    if not isinstance(thermal, dict) or not thermal:
        return {}, None
    point = thermal.get("point") if isinstance(thermal.get("point"), dict) else {}
    cooling = thermal.get("cooling") if isinstance(thermal.get("cooling"), dict) else {}
    outer = cooling.get("outer") if isinstance(cooling.get("outer"), dict) else {}
    out: Dict[str, Any] = {"cooling_mode": str(point.get("cooling_mode")
                                              or outer.get("mode") or "").strip().lower()}
    if _num(point.get("ambient_temp")) is not None:
        out["ambient_temp"] = _num(point.get("ambient_temp"))
    if _num(outer.get("air_speed_mps")) is not None:
        out["air_speed_mps"] = _num(outer.get("air_speed_mps"))
    if outer.get("fluid"):
        out["fluid"] = str(outer["fluid"])
    if _num(outer.get("flow_lpm")) is not None:
        out["flow_lpm"] = _num(outer.get("flow_lpm"))
    if _num(outer.get("t_in_c")) is not None:
        out["fluid_temp_in_c"] = _num(outer.get("t_in_c"))
    return out, thermal.get("computed_at")


def _map_thermal_to_controller_cooling(mode: str, t: Dict[str, Any]) -> Dict[str, Any]:
    """Thermal's ``cooling_fields()`` shape -> this module's cooling field
    names (``COOLING_THERMAL_FIELDS``), for ONE controller cooling mode."""
    out: Dict[str, Any] = {}
    if mode == "air_forced":
        if t.get("air_speed_mps") is not None:
            out["air_speed_mps"] = float(t["air_speed_mps"])
        if t.get("ambient_temp") is not None:
            out["t_ambient_c"] = float(t["ambient_temp"])
    elif mode == "air_still":
        if t.get("ambient_temp") is not None:
            out["t_ambient_c"] = float(t["ambient_temp"])
    elif mode == "liquid":
        if t.get("fluid"):
            out["coolant"] = str(t["fluid"])
        if t.get("flow_lpm") is not None:
            out["flow_lpm"] = float(t["flow_lpm"])
        if t.get("fluid_temp_in_c") is not None:
            out["t_in_c"] = float(t["fluid_temp_in_c"])
    return out


def _thermal_cooling_for_mode(mode: str, die: Optional[str], cfg: Optional[str],
                              duty: Optional[str], authorization: Optional[str]
                              ) -> Dict[str, Any]:
    """What THIS controller cooling ``mode`` would inherit from Thermal right
    now: ``{fields, source, thermal_mode, note}`` — see the module docstring
    just above for the tier order."""
    want = _CONTROLLER_MODE_FROM_THERMAL.get(mode)
    if want is None:
        return {"fields": {}, "source": None, "thermal_mode": None,
                "note": f"unknown cooling mode {mode!r}"}
    live = _thermal_live_cooling(authorization, die, cfg)
    live_mode = str(live.get("cooling_mode") or "").strip().lower()
    if live_mode == want:
        return {"fields": _map_thermal_to_controller_cooling(mode, live),
                "source": "the Thermal tab's current settings",
                "thermal_mode": want, "note": None}
    saved, computed_at = _thermal_saved_cooling(die, cfg, duty)
    saved_mode = str(saved.get("cooling_mode") or "").strip().lower()
    if saved_mode == want:
        when = f", computed {computed_at}" if computed_at else ""
        return {"fields": _map_thermal_to_controller_cooling(mode, saved),
                "source": f"the duty's saved thermal record{when}",
                "thermal_mode": want, "note": None}
    current = live_mode or saved_mode or "unset"
    return {"fields": {}, "source": None, "thermal_mode": None,
            "note": (f"the Thermal tab is set to '{current}' cooling — it "
                     f"has no {mode.replace('_', ' ')} state to inherit; set "
                     "Thermal's cooling mode to match, or fill this field "
                     "by hand")}


# ---------------------------------------------------------------------------
# Devices
# ---------------------------------------------------------------------------

@router.get("/devices")
def get_devices(
    topology: Optional[str] = Query(None, description="size the suggestion for this topology"),
    die: Optional[str] = Query(None), config: Optional[str] = Query(None),
    duty: Optional[str] = Query(None),
    i_switch_rms_A: Optional[float] = Query(
        None, description="override the per-switch current the suggestion uses"),
) -> Dict[str, Any]:
    """The catalogue — one row per card in ``config/devices/``.

    With a duty (explicit, or the loaded one) and a topology, every row also
    carries ``suggested_parallel``: how many of THAT part one switch position
    would need on the datasheet's continuous current rating alone
    (``ceil(I_switch_rms / I_DDC@100 degC)``).  It is a first cut for reading
    the table at a glance — the binding limit is the junction temperature, and
    only ``POST /solve`` knows that.
    """
    i_sw = i_switch_rms_A
    basis = "the request" if i_sw is not None else None
    if i_sw is None:
        i_sw, basis = _switch_current_for(topology, die, config, duty)
    return {"dir": str(_dev.devices_dir()),
            "i_switch_rms_A": None if i_sw is None else round(i_sw, 1),
            "i_switch_rms_basis": basis,
            "suggestion_note": (
                "devices per switch on the continuous CURRENT rating alone "
                "(I_DDC at a 100 degC case); the junction temperature usually "
                "asks for more — press Solve"),
            "devices": _dev.list_devices(i_switch_rms_A=i_sw)}


def _switch_current_for(topology: Optional[str], die: Optional[str],
                        config: Optional[str], duty: Optional[str]
                        ) -> Tuple[Optional[float], Optional[str]]:
    """The rms current ONE switch position carries, for this topology and duty.

    A switch conducts the leg current for about half the period, so its own
    full-period rms is ``I_leg / sqrt(2)`` — the same definition the solve
    reports, so the table and the result cannot disagree.  A bridge that holds
    only some of the winding's parallel paths carries only their share
    (``losses.solve_controller``'s own wiring rule).
    """
    d = _duty_defaults(die, config, duty)
    i_ph = d.get("i_phase_rms_A")
    if not i_ph:
        return None, None
    sd = str(d.get("star_delta") or "star")
    preset = str(topology or "one_3ph").strip().lower()
    if d.get("six_phase") and preset not in ("h_bridge", "custom"):
        preset = "two_3ph_sets"                # the solve's own automatic choice
    share = 1.0
    v = _live_machine({"die": d.get("die"), "config": d.get("config")})["values"]
    a_par = max(int(_num(v.get("winding_n_parallel")) or 1), 1)
    cpp = int(_num(v.get("num_slots")) or 0) // (6 if v.get("single_layer") else 3)
    if a_par > 1 and cpp and cpp % a_par == 0 and preset not in ("one_3ph", "custom"):
        n_ser = cpp // a_par
        k = 1 if preset == "h_bridge" else max(cpp // 2, 1)
        share = (k // n_ser if k % n_ser == 0 else 1) / a_par
    i_leg = float(i_ph) * share
    if preset != "h_bridge" and sd == "delta":
        i_leg *= math.sqrt(3.0)
    where = (f"{d.get('die')} · {d.get('config')} · {d.get('duty')}"
             if d.get("die") else "the loaded duty")
    return i_leg / math.sqrt(2.0), where


@router.get("/devices/{part}")
def get_device_card(part: str) -> Dict[str, Any]:
    try:
        card = _dev.get_device(part)
    except _dev.CardError as exc:
        raise _refuse(str(exc), ["part"], code="unknown_device")
    return {"part": card.part, "card": card.doc, "row": card.row(),
            "provenance": card.provenance(),
            "file": str(card.source_file) if card.source_file else None}


@router.get("/devices/{part}/image")
def get_device_image(part: str):
    """The LOCAL package photo a card points at, if the owner placed one.

    ``image: <file name>`` on the card, the file in ``config/devices/img/``.
    Nothing is ever downloaded, and the name is resolved strictly inside that
    folder — a card is data, and data does not get to name a path.
    """
    from fastapi.responses import FileResponse
    try:
        card = _dev.get_device(part)
    except _dev.CardError as exc:
        raise _refuse(str(exc), ["part"], code="unknown_device")
    name = str(card.doc.get("image") or "").strip()
    if not name:
        raise HTTPException(status_code=404,
                            detail=f"{card.part} has no local image; the tab "
                                   f"draws the generated package outline")
    root = (_dev.devices_dir() / "img").resolve()
    path = (root / name).resolve()
    if root not in path.parents or not path.is_file():
        raise HTTPException(status_code=404,
                            detail=f"{name} is not a file in {root}")
    return FileResponse(str(path), headers={"X-Content-Type-Options": "nosniff",
                                            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:; sandbox"})


@router.post("/devices")
def add_device_card(body: Dict[str, Any] = Body(...),
                    _admin: dict = Depends(require_admin)) -> Dict[str, Any]:
    """Add (or replace) a card — ADMIN ONLY (owner 2026-09-28, unified
    catalogues stage 1: users read the catalogue, admins edit it; until then
    any caller could overwrite a card the loss model quotes).

    The ONLY writer of ``config/devices/``.  It validates first and refuses a
    half-filled card outright — a card that loads and then returns ``None``
    deep inside a loss sum is the silent wrong answer this project does not
    ship.  No datasheet is scraped and none ever will be here: somebody
    transcribes the numbers and says where each block came from.
    """
    return store_device_card(body)


def store_device_card(body: Dict[str, Any]) -> Dict[str, Any]:
    """Parse, validate and write one device card (the callers check the role:
    ``POST /api/controller/devices`` and ``POST /api/catalog/cards/device``)."""
    if body.get("card_yaml"):
        import yaml as _yaml
        try:
            card = _yaml.safe_load(str(body["card_yaml"]))
        except Exception as exc:                            # noqa: BLE001
            raise _refuse(f"this is not valid YAML: {exc}", ["card_yaml"],
                          code="bad_device_card")
    elif isinstance(body.get("card"), dict):
        card = body["card"]
    else:
        card = body
    bad = _dev.validate_card(card)
    if bad:
        raise _refuse("this card cannot be stored: " + "; ".join(bad),
                      ["card"], code="bad_device_card")
    try:
        path = _dev.write_card(dict(card), overwrite=bool(body.get("overwrite")))
    except _dev.CardError as exc:
        raise _refuse(str(exc), ["card"], code="bad_device_card")
    return {"ok": True, "part": card.get("part"), "file": str(path),
            "devices": _dev.list_devices()}


# ---------------------------------------------------------------------------
# Topologies
# ---------------------------------------------------------------------------

@router.get("/topologies")
def get_topologies(num_slots: Optional[int] = Query(None),
                   num_poles: Optional[int] = Query(None),
                   single_layer: Optional[bool] = Query(None),
                   ) -> Dict[str, Any]:
    """The presets, and THIS machine's coils as the winding builder names them."""
    mach = _live_machine({"num_slots": num_slots, "num_poles": num_poles,
                          "single_layer": single_layer})
    v = mach["values"]
    coils: List[Dict[str, Any]] = []
    error = None
    if v.get("num_slots") and v.get("num_poles"):
        try:
            coils = [c.as_dict() for c in coils_from_winding(
                int(v["num_slots"]), int(v["num_poles"]),
                single_layer=bool(v["single_layer"]),
                layout_str=v.get("winding_layout"))]
        except TopologyError as exc:
            error = str(exc)
    return {"presets": [{"id": k, **vv} for k, vv in TOPOLOGY_PRESETS.items()],
            "machine": {**v, "sources": mach["sources"]},
            "star_delta": (mach["winding"] or {}).get("star_delta"),
            "coils": coils, "error": error}


# ---------------------------------------------------------------------------
# Settings — the tab's own FORM, persisted with the configuration
# ---------------------------------------------------------------------------

def _config_doc_for(die: Optional[str], cfg: Optional[str]) -> Dict[str, Any]:
    """The configuration's yaml document, or ``{}`` — die/cfg resolved from
    the active context when not given, the one convention every resolver in
    this module (``_duty_defaults``, this one, the battery lookup below)
    shares, so they can never disagree about WHICH machine is loaded."""
    d, cf = die, cfg
    if not (d and cf):
        ctx = _DR.active_context()
        if not ctx:
            return {}
        d, cf = ctx[0], ctx[1]
    try:
        # (family.config_doc itself reads a PRIVATE configuration the caller has
        # no grant for as a missing file - the same ``{}`` the except returns)
        from motor_ai_sim.routes import family as _fam
        doc = _fam.config_doc(str(d), str(cf))
    except Exception:                                       # noqa: BLE001
        return {}
    return doc if isinstance(doc, dict) else {}


def _controller_settings_for(die: Optional[str], cfg: Optional[str]) -> Dict[str, Any]:
    """The Controller tab's own settings, as they were last saved WITH the
    active configuration (owner 2026-09-22: "when the motor is saved the
    current controller should also be saved with all its settings") — written by
    ``PATCH /api/family/config/{die}/{cfg}/controller``, one physical
    controller box per configuration, the same footing as ``battery``.

    ``{}`` — never a 404, never a validation error — when nothing has ever
    been saved: the tab reads that as "use its own defaults", exactly the
    rule ``missing block = the tab's defaults, no error`` the owner stated.
    Never a solve RESULT: that is ``duty_results``'s own ``controller`` kind
    (the losses/thermal/limits table ``POST /solve`` writes) and lives beside
    this, never inside it.
    """
    block = _config_doc_for(die, cfg).get("controller")
    return dict(block) if isinstance(block, dict) else {}


def _battery_v_dc(die: Optional[str], cfg: Optional[str]) -> Tuple[Optional[float], Optional[str]]:
    """The configuration's own battery pack, nominal — ``(v_dc, basis)``, or
    ``(None, None)`` when the configuration names no battery at all.

    Owner 2026-09-22 (production, "Error: v_dc_V is required"): "why isn't
    all this taken from the motor or from the battery?" — this is the "or
    from the battery" half.  ``v_nom`` (``set_battery``'s own pack total, ``n_cells
    x v_cell_nom``) is preferred; a pack that never named a nominal CELL
    voltage falls back to the midpoint of its min/max, then to its minimum —
    every step says which it used, because a nominal and a floor read the
    same on the tab otherwise.
    """
    # One implementation, shared with every other consumer of the drive
    # (``inverter.drive_source``, 2026-09-24).
    return _DS.battery_v_dc(_config_doc_for(die, cfg))


@router.get("/settings")
def get_controller_settings(die: Optional[str] = Query(None),
                            config: Optional[str] = Query(None)
                            ) -> Dict[str, Any]:
    """The Controller tab's own settings — see :func:`_controller_settings_for`."""
    return _controller_settings_for(die, config)


@router.get("/point")
def get_resolved_point(die: Optional[str] = Query(None), config: Optional[str] = Query(None),
                       duty: Optional[str] = Query(None),
                       authorization: Optional[str] = Header(default=None)) -> Dict[str, Any]:
    """The point ``POST /solve`` WOULD use right now — before anything is
    solved, and without a device/topology chosen yet.

    Owner 2026-09-22: the tab must say where it is about to get every number
    from, not only after a failed Solve.  Built on the exact same
    :func:`_build_request` a real solve runs, so the preview line can never
    name a different source than the answer that follows it.
    """
    req, sources = _build_request({"die": die, "config": config, "duty": duty}, authorization)
    ctx = req.get("_context") or {}
    i_ph, p_ac = req.get("i_phase_rms_A"), req.get("p_ac_W")
    v_dc, f_sw, sd = req.get("v_dc_V"), req.get("f_carrier_hz"), req.get("star_delta")
    m, pf = req.get("modulation_index"), req.get("power_factor")
    # The web's Carrier/DC-link inputs prefill from THIS point (owner
    # 2026-09-22 evening screenshots: "need to take these values from the
    # electromagnetic simulation or from the battery and draw the values" —
    # the chips row next to those inputs also names rpm), so it rides the
    # same ``_build_request`` resolution as ``i_phase_rms_A``/``p_ac_W`` above
    # rather than a second lookup that could disagree with it.
    rpm = req.get("rpm")
    line = None
    if i_ph is not None and p_ac is not None:
        if m is not None and pf is not None:
            mod_txt = (f"m {float(m):.2f} · cos φ {float(pf):.2f} "
                       f"({sources.get('modulation_index', 'unknown source')})")
        elif m is not None:
            mod_txt = f"m {float(m):.2f} ({sources.get('modulation_index', 'unknown source')})"
        elif pf is not None:
            mod_txt = f"cos φ {float(pf):.2f} ({sources.get('power_factor', 'unknown source')})"
        else:
            mod_txt = "no modulation index known"
        parts = [str(ctx.get("duty") or "the loaded duty"),
                 f"{float(i_ph):.1f} A rms",
                 (f"{float(v_dc):.1f} V ({sources.get('v_dc_V', 'unknown source')})"
                  if v_dc is not None else "no DC bus voltage known"),
                 str(sd or "star"),
                 (f"{float(f_sw) / 1000.0:.0f} kHz ({sources.get('f_carrier_hz', 'unknown source')})"
                  if f_sw is not None else "no carrier known"),
                 mod_txt]
        line = "solving for: " + " · ".join(parts)
    # ``origins`` (2026-09-24): WHICH TIER each drive number came from —
    # ``controller`` (saved in this tab / the battery), ``legacy`` (migrated
    # from the retired Simulation-tab PWM controls — the tab shows it as a
    # real value and the next Save makes it the Controller's own), or
    # ``default``.  The tab's Carrier field is filled from here, never left
    # as a greyed placeholder.
    origins = req.get("_origins") or {}
    return {"die": ctx.get("die"), "config": ctx.get("config"), "duty": ctx.get("duty"),
            "i_phase_rms_A": i_ph, "p_ac_W": p_ac, "v_dc_V": v_dc,
            "f_carrier_hz": f_sw, "star_delta": sd, "modulation_index": m,
            "power_factor": pf, "rpm": rpm, "sources": sources,
            "origins": origins,
            "carrier_origin": origins.get("f_carrier_hz"),
            "v_dc_origin": origins.get("v_dc_V"), "line": line}


@router.get("/cooling_from_thermal")
def get_cooling_from_thermal(die: Optional[str] = Query(None),
                             config: Optional[str] = Query(None),
                             duty: Optional[str] = Query(None)) -> Dict[str, Any]:
    """The (legacy) "Use thermal air cooling" button — see
    :func:`_cooling_from_thermal`.  Superseded as the tab's DEFAULT by the
    automatic per-field inheritance below (:func:`get_thermal_cooling` /
    ``_build_request``); kept for API/back-compat and its own passing tests."""
    return _cooling_from_thermal(die, config, duty)


@router.get("/thermal_cooling")
def get_thermal_cooling(die: Optional[str] = Query(None), config: Optional[str] = Query(None),
                        duty: Optional[str] = Query(None),
                        authorization: Optional[str] = Header(default=None)) -> Dict[str, Any]:
    """What EACH controller cooling mode (``air_forced`` / ``air_still`` /
    ``liquid``) would inherit from Thermal RIGHT NOW — the tab calls this
    once and shows whichever entry matches the Mode selector, so a field's
    "from Thermal" chip and placeholder are never a stale snapshot from a
    button press.  See :func:`_thermal_cooling_for_mode`."""
    if die and config:
        # The motor the caller NAMED is kept whether or not it named a duty
        # (the duty is optional, `controllerApi.ts`): replacing it with the
        # active context would hand B's preview A's cooling.  A duty omitted is
        # taken from the active context only when that context IS this motor.
        d, c, u = die, config, duty
        if not u:
            ctx = _DR.active_context()
            u = ctx[2] if ctx and (ctx[0], ctx[1]) == (die, config) else None
    else:
        d, c, u = _DR.active_context() or (None, None, None)
    modes = {m: _thermal_cooling_for_mode(m, d, c, u, authorization)
             for m in _CONTROLLER_MODE_FROM_THERMAL}
    return {"die": d, "config": c, "duty": u, "modes": modes}


@router.post("/schematic")
def post_schematic(body: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
    """The power schematic for a topology, without solving anything.

    The CONNECTION is resolved exactly as ``/solve`` resolves it — the duty's
    coupled record first, the request over it — because a picture that draws a
    star point on a machine the solve treats as a delta is a picture that lies.
    """
    mach = _live_machine(body)["values"]
    if not (mach.get("num_slots") and mach.get("num_poles")):
        raise _refuse("no machine: send num_slots and num_poles, or load one",
                      ["num_slots", "num_poles"], code="no_machine")
    sd = body.get("star_delta")
    if not sd:
        sd = (_duty_defaults(body.get("die"), body.get("config"),
                             body.get("duty")) or {}).get("star_delta")
    try:
        coils = coils_from_winding(int(mach["num_slots"]), int(mach["num_poles"]),
                                   single_layer=bool(mach["single_layer"]),
                                   layout_str=mach.get("winding_layout"))
        topo = build_topology(
            preset=str(body.get("topology") or "one_3ph"),
            coils=coils,
            star_delta=str(sd or "star"),
            device=body.get("device"),
            devices_parallel=int(body.get("devices_parallel") or 1),
            v_dc_V=body.get("v_dc_V"),
            h_bridge_modulation=str(body.get("h_bridge_modulation") or "unipolar"),
            mapping=body.get("mapping"),
            devices_parallel_by_bridge=body.get("devices_parallel_by_bridge"))
    except TopologyError as exc:
        raise _refuse(str(exc), ["topology", "mapping"], code="bad_topology")
    return {"topology": topo.as_dict(),
            "svg": _schem.schematic_svg(topo, v_dc_V=body.get("v_dc_V"),
                                        device=body.get("device"))}


# ---------------------------------------------------------------------------
# Solve
# ---------------------------------------------------------------------------

#: The PWM carrier when nothing else names one at all — the saved Controller
#: carrier and the legacy Simulation-tab carrier (migration) both come first
#: (``inverter.drive_source``); this only fires when NEITHER exists, so a fresh
#: configuration can still be solved.  A plain, conservative SiC number — no
#: measurement backs it, and the response's ``sources`` names it as the
#: Controller's own stated default, never as anything read off the machine.
DEFAULT_CARRIER_HZ = _DS.DEFAULT_CARRIER_HZ

#: Everything that changes the answer, rounded, in one place — see
#: ``run_history``'s contract on why the rounding lives in the key-builder.
_KEY_FIELDS = ("num_slots", "num_poles", "single_layer", "winding_layout",
               "star_delta", "device", "devices_parallel", "v_dc_V",
               "i_phase_rms_A", "p_ac_W", "f_elec_hz", "f_carrier_hz",
               "modulation_index", "power_factor", "efficiency_shaft",
               "topology", "set_split", "h_bridge_modulation",
               "dead_time_us", "v_gs_on_V", "v_gs_off_V", "r_g_ext_ohm",
               "r_tim_k_w", "r_spread_k_w", "e_oss_policy",
               "samples_per_carrier")
#: Keyed only when SET (2026-09-23), so every key written before these
#: fields existed stays the same key.
_KEY_FIELDS_OPTIONAL = ("switching_source", "r_g_off_ext_ohm", "l_sigma_nH",
                        "pwm_modulation", "winding_n_parallel",
                        # 2026-09-28: standalone runs + stated R_th(j-c)
                        "standalone", "n_inverters", "phase_shift_deg",
                        "modulation_scheme", "r_th_jc_k_w",
                        # 2026-09-28: direction + PWM ripple
                        "power_direction", "_ripple_ld_mH", "_ripple_lq_mH",
                        "_ripple_l_note",
                        "_gamma_deg",
                        "ripple_l_d_uH", "ripple_l_q_uH", "ripple_l_sub_uH",
                        "ripple_l_xy_pct", "ripple_l_xy_uH", "ripple_l_zero_uH",
                        "ripple_neutral", "carrier_interleave_deg",
                        "thd_limit_pct", "ripple_sampling",
                        "ripple_voltage_angle_deg", "ripple_samples_per_carrier",
                        # 2026-09-28: six-phase winding (sets + its own L_xy)
                        "_six_slot_set", "_six_lxy_pct",
                        # 2026-12-24: the empty pack the point is held against
                        "_pack_v_min_V")


def _card_digest(part: Any) -> Optional[str]:
    """A fingerprint of the device card's CONTENT.  A card can be corrected in
    place (the catalogue's overwrite, no deploy), and an answer computed from
    the old numbers must not be served for the new ones."""
    try:
        doc = _dev.get_device(str(part or "")).doc
    except Exception:                                       # noqa: BLE001
        return None                       # an unknown part: the solve refuses it
    blob = json.dumps(doc, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:12]


def _history_key(req: Dict[str, Any]) -> str:
    p: Dict[str, Any] = {"card": _card_digest(req.get("device"))}
    for k in _KEY_FIELDS:
        p[k] = _RH.round_floats(req.get(k), 6) if req.get(k) is not None else None
    for k in _KEY_FIELDS_OPTIONAL:
        if req.get(k) is not None and not (
                (k == "switching_source" and str(req[k]).lower() == "datasheet")
                or (k == "pwm_modulation" and str(req[k]).lower() == "sine")
                or (k == "winding_n_parallel" and int(req[k]) == 1)
                or (k == "power_direction" and str(req[k]).lower() == "motor")):
            p[k] = _RH.round_floats(req.get(k), 6)
    # 2026-09-27: the default basis moved to the vendor SPICE model for every
    # device with a table (and the datasheet fallback's R_G / V_dc rules were
    # corrected) — no earlier result may be served for a new solve.
    # 2026-12-24: interface default, direct cooling, the card's own gate drive,
    # the link check — same rule.
    p["loss_basis_rev"] = "controller-review-2026-12-24"
    p["cooling"] = _RH.round_floats(dict(req.get("cooling") or {}), 6)
    p["par_by_bridge"] = sorted(
        f"{k}={v}" for k, v in (req.get("devices_parallel_by_bridge") or {}).items())
    p["mapping"] = sorted(
        [f"{r.get('coil')}>{r.get('bridge')}/{r.get('leg')}"
         for r in (req.get("mapping") or []) if isinstance(r, dict)])
    return _RH.make_key("controller.solve", p)


def _summary(req: Dict[str, Any], out: Dict[str, Any]) -> str:
    t = out.get("thermal") or {}
    e = out.get("efficiency") or {}
    return (f"{out.get('device')} x{req.get('devices_parallel')} · "
            f"{(out.get('topology') or {}).get('preset_label')} · "
            f"{(out.get('losses') or {}).get('total_W')} W · "
            f"T_j {t.get('t_j_max_c')} degC · "
            f"eta_inv {e.get('inverter')}")


def _build_request(body: Dict[str, Any],
                   authorization: Optional[str] = None) -> Tuple[Dict[str, Any], Dict[str, str]]:
    """The solver's request, with a ``sources`` map for every resolved field.

    AUDIT, owner 2026-09-22 (production, "Error: v_dc_V is required" —
    "why isn't all this taken from the motor or from the battery? check everything"):
    nothing here may be REQUIRED from the web except the controller's own
    choices — topology/mapping, device, N in parallel, R_g, dead time,
    cooling.  Every machine/point value is resolved server-side and named in
    ``sources``, in this priority, highest first:

      the request (whatever is on screen right now)
        > the saved controller settings (``PATCH .../controller`` — a
          deliberate choice, e.g. a manual V_dc override)
        > the duty's own PWM record (what it was ACTUALLY solved at)
        > the configuration's battery pack, nominal (V_dc only)
        > this module's own stated default (carrier only — see
          ``DEFAULT_CARRIER_HZ``)

    V_dc and the carrier are handled OUTSIDE the generic loop below, by
    ``inverter.drive_source`` (2026-09-24: the Controller is the ONE place a
    PWM drive is defined).  The saved Controller carrier now OUTRANKS the
    duty's PWM record — that record, and the retired Simulation-tab
    ``sim.fSwitch``, are only a MIGRATION tier read while the Controller has
    no carrier of its own; and the battery outranks a record's PWM bus.

    ``authorization`` is only for the COOLING'S thermal-inheritance tier
    (owner 2026-09-25) — see :func:`_thermal_cooling_for_mode` — since the
    Thermal tab's CURRENT settings are stored per signed-in user.
    """
    mach = _live_machine(body)
    req: Dict[str, Any] = dict(mach["values"])
    sources: Dict[str, str] = dict(mach["sources"])

    duty = _duty_defaults(body.get("die"), body.get("config"), body.get("duty"))
    duty_src = duty.pop("_sources", {}) if duty else {}
    ctrl = _controller_settings_for(body.get("die"), body.get("config"))
    ctrl_cooling = ctrl.get("cooling") if isinstance(ctrl.get("cooling"), dict) else {}
    body_cooling = dict(body.get("cooling") or {})

    for key in ("star_delta", "i_phase_rms_A", "p_ac_W", "f_elec_hz",
                "modulation_index", "efficiency_shaft", "rpm"):
        if body.get(key) is not None:
            req[key], sources[key] = body[key], "the request"
        elif duty.get(key) is not None:
            req[key], sources[key] = duty[key], duty_src.get(key, "the duty record")
    # WHY, when it stays absent: the one case ``_duty_defaults`` could not
    # form even the electromagnetic shaft efficiency (no bearings AND no
    # rotor power/loss to balance) — never left for the panel to guess at.
    if duty.get("shaft_conv") == 1 and body.get("efficiency_shaft") is None:
        sources["shaft_convention"] = "fe_on_shaft_k3d_v1"
    if req.get("efficiency_shaft") is None and duty.get("efficiency_shaft_note"):
        req["_efficiency_shaft_note"] = duty["efficiency_shaft_note"]
    # the duty decides the direction of a machine run — never the form
    req["power_direction"] = duty.get("power_direction") or "motor"
    sources["power_direction"] = duty_src.get("power_direction",
                                              "no duty record: motor")
    if duty.get("ripple_ld_mH") is not None:
        req["_ripple_ld_mH"] = duty["ripple_ld_mH"]
        req["_ripple_lq_mH"] = duty["ripple_lq_mH"]
        req["_ripple_sources"] = {"l": duty_src.get("ripple_l", "the duty record")}
    elif duty.get("ripple_l_note"):
        req["_ripple_l_note"] = duty["ripple_l_note"]
    if duty.get("gamma_deg") is not None:
        req["_gamma_deg"] = duty["gamma_deg"]
    # SIX PHASES: the sets of THIS machine's coils (resolved again from the
    # live winding with the record's own set-1 paths — the same bookkeeping
    # the EM solve used) and the record's L_xy.  The topology is then two
    # 3-phase inverters, one per set (inverter.losses).
    six = duty.get("six_phase")
    if isinstance(six, dict) and six.get("set1_paths"):
        try:
            from motor_ai_sim.winding_sets import resolve_six_phase
            _v = mach["values"]
            _spec = resolve_six_phase(
                {"phases": 6, "n_parallel": six.get("n_parallel"),
                 "set1_paths": six.get("set1_paths"),
                 "set_neutrals": six.get("neutrals")},
                num_slots=int(_v["num_slots"]), num_poles=int(_v["num_poles"]),
                single_layer=bool(_v.get("single_layer", True)),
                layout_str=_v.get("winding_layout"),
                star_delta=req.get("star_delta") or "star")
            req["_six_slot_set"] = _spec["slot_set"]
            sources["topology"] = ("the six-phase winding: two 3-phase "
                                   "inverters, one per set (automatic)")
            _ind = six.get("inductances") or {}
            if _ind.get("Lxy_pct_of_Ld") is not None:
                req["_six_lxy_pct"] = float(_ind["Lxy_pct_of_Ld"])
            if not req.get("ripple_neutral") and six.get("neutrals"):
                req["ripple_neutral"] = six["neutrals"]
                sources["ripple_neutral"] = "the six-phase winding's neutrals"
        except Exception as exc:                            # noqa: BLE001
            raise _refuse(f"six-phase winding: {exc}", ["phases"],
                          code="bad_winding")
    for k in RIPPLE_FIELDS:
        v = body.get(k) if body.get(k) not in (None, "") else ctrl.get(k)
        if v not in (None, ""):
            req[k] = v
            sources[k] = ("the request" if body.get(k) not in (None, "")
                          else "the saved controller settings")
    if body.get("power_factor") is not None:
        req["power_factor"] = body["power_factor"]
        sources["power_factor"] = "the request"
        req.pop("modulation_index", None)

    # ── THE DRIVE IS THE CONTROLLER'S (owner 2026-09-24: "This value needs
    # to be set in the controller; PWM needs to be dropped from Electromagnetic").  Both
    # numbers go through ``inverter.drive_source``, the one resolution the
    # coupled loop, the report and the mechanical tables also use:
    #   V_DC:    request > the saved manual V_dc > the configuration's battery
    #            (nominal) > the duty's legacy PWM bus (only with no battery)
    #   CARRIER: request > the saved Controller carrier > MIGRATION (the
    #            duty's stored PWM record, then the retired Simulation-tab
    #            sim.fSwitch) > the Controller's stated default.
    # Where each came from is ``sources``; its tier is ``_origins``.
    cfg_doc = _config_doc_for(body.get("die"), body.get("config"))
    _vd = _DS.resolve_v_dc(
        cfg_doc, request=body.get("v_dc_V"),
        legacy_record=((duty.get("v_dc_V"),
                        duty_src.get("v_dc_V", "the duty's own PWM bus"))
                       if duty.get("v_dc_V") is not None else None))
    if _vd["V"] is not None:
        req["v_dc_V"], sources["v_dc_V"] = _vd["V"], _vd["source"]
        empty = _DS.empty_pack_v(cfg_doc, _vd["V"])
        if empty is not None:
            req["_pack_v_min_V"] = empty
    _fc = _DS.resolve_carrier(
        cfg_doc, duty=(duty.get("duty") or body.get("duty")),
        request=body.get("f_carrier_hz"),
        legacy_record=((duty.get("f_carrier_hz"),
                        duty_src.get("f_carrier_hz", "the duty's own PWM carrier"))
                       if duty.get("f_carrier_hz") is not None else None))
    req["f_carrier_hz"], sources["f_carrier_hz"] = _fc["hz"], _fc["source"]
    req["_origins"] = {"f_carrier_hz": _fc["origin"], "v_dc_V": _vd["origin"]}

    # THE RECORD'S m BELONGS TO THE RECORD'S BUS.  The machine needs the same
    # volts at this point whatever feeds it, so on another bus (the battery,
    # an empty pack typed into the DC-link box, a saved manual V_dc) the index
    # is m * V_record / V_dc.  Kept unchanged it would say that a point fits a
    # bus on which it does not, and give the bridge a wrong power factor.
    if (req.get("modulation_index") is not None
            and body.get("modulation_index") is None
            and duty.get("modulation_index") is not None):
        v_rec, v_now = _num(duty.get("v_dc_V")), _num(req.get("v_dc_V"))
        if v_rec and v_now and v_rec > 0 and v_now > 0 \
                and abs(v_rec / v_now - 1.0) > 1e-6:
            req["modulation_index"] = float(duty["modulation_index"]) * v_rec / v_now
            sources["modulation_index"] = (
                f"{sources['modulation_index']}; {float(duty['modulation_index']):.4g} "
                f"at that run's {v_rec:.4g} V bus, the same machine voltage on "
                f"{v_now:.4g} V")

    # ── MODULATION INDEX / POWER FACTOR (owner 2026-09-22, production,
    # Controller -> Solve on a duty solved with plain sine current: "Error:
    # send modulation_index ... or power_factor — the bridge's duty cycle
    # cannot be guessed from the current alone").  Same class of defect as
    # v_dc_V/p_ac_W above — resolved here, never required from the web:
    #
    #   the request (the generic loop above; a manual ``power_factor`` there
    #   already popped ``modulation_index``)
    #     > a saved manual override (a deliberate choice, same footing as the
    #       saved manual V_dc)
    #     > the duty's own PWM record (the generic loop above, from
    #       ``inv.get("m")`` — what the bridge was ACTUALLY told to do)
    #     > derived from the EM record's fundamental voltage/current and the
    #       V_dc just resolved above — the ONLY way a duty solved on plain
    #       sine current (no PWM at all) gets a modulation index without
    #       anyone typing physics.
    #
    # Derivation: ``pwm.modulation_index()`` — the SAME m the project's own
    # ideal-PWM path (``routes/coupled.py::_inverter_settings``) computes for
    # a delta machine's star-equivalent substitution — against ``v1``, the
    # solved fundamental (``V1_phase_V`` above; in delta this IS the coil/line
    # voltage, so no extra star/delta handling belongs here, only inside that
    # function).  Power factor is the displacement one, off the SAME
    # fundamentals: P_elec (the same ``p_ac_W`` every other quantity in this
    # module reads, never a different power) over the fundamental apparent
    # power 3*V1_rms*I1_rms — algebraically the identical ratio
    # ``solve_controller`` recomputes internally once it has ``m``, so the
    # two never disagree.  A current-drive sine run imposes an exactly
    # sinusoidal current, so its rms current IS its fundamental — the
    # already-resolved ``i_phase_rms_A`` needs no separate "I1" lookup.
    if req.get("modulation_index") is None and req.get("power_factor") is None:
        if ctrl.get("modulation_index") is not None:
            req["modulation_index"] = ctrl["modulation_index"]
            sources["modulation_index"] = (
                "the saved controller settings (manual modulation index)")
        elif ctrl.get("power_factor") is not None:
            req["power_factor"] = ctrl["power_factor"]
            sources["power_factor"] = (
                "the saved controller settings (manual power factor)")
        else:
            v1 = duty.get("v1_phase_peak_V")
            i1 = req.get("i_phase_rms_A")
            p_ac = req.get("p_ac_W")
            v_dc = req.get("v_dc_V")
            if v1 is not None and i1 and p_ac is not None and v_dc:
                from motor_ai_sim.simulation.pwm import \
                    modulation_index as _modulation_index
                sd = str(req.get("star_delta") or "star")
                m = _modulation_index(float(v1), float(v_dc), star_delta=sd)
                v1_rms = float(v1) / math.sqrt(2.0)
                s3 = 3.0 * v1_rms * float(i1)
                pf = (float(p_ac) / s3) if s3 > 0 else None
                v1_where = duty_src.get(
                    "v1_phase_peak_V",
                    "the duty's electromagnetic record's fundamental voltage")
                req["modulation_index"] = round(m, 4)
                sources["modulation_index"] = (
                    f"{v1_where} — m = 2*V1/(V_dc*(sqrt3 if delta)), the "
                    "duty was solved on sine current, not PWM")
                if pf is not None:
                    req["power_factor"] = round(max(0.0, min(1.0, pf)), 4)
                    sources["power_factor"] = (
                        f"{v1_where}: cos phi = P_elec / (3 * V1_rms * "
                        "I1_rms)")

    defaults = {"device": (body.get("device") or ctrl.get("device") or None),
                "devices_parallel": (body.get("devices_parallel")
                                     or ctrl.get("devices_parallel") or 1),
                "topology": (body.get("topology") or ctrl.get("topology")
                            or "one_3ph"),
                "set_split": (body.get("set_split") or ctrl.get("set_split")
                             or "series_split"),
                "h_bridge_modulation": (body.get("h_bridge_modulation")
                                        or ctrl.get("h_bridge_modulation")
                                        or "unipolar"),
                # 2026-09-26: the three-phase modulation (sine default;
                # svpwm / third_harmonic — linear to m = 2/sqrt(3)).
                "pwm_modulation": (body.get("pwm_modulation")
                                   or ctrl.get("pwm_modulation") or "sine"),
                "dead_time_us": (body.get("dead_time_us")
                                 if body.get("dead_time_us") is not None
                                 else ctrl.get("dead_time_us")),
                "v_gs_on_V": (body.get("v_gs_on_V")
                              if body.get("v_gs_on_V") is not None
                              else ctrl.get("v_gs_on_V")),
                "v_gs_off_V": (body.get("v_gs_off_V")
                               if body.get("v_gs_off_V") is not None
                               else ctrl.get("v_gs_off_V")),
                "r_g_ext_ohm": (body.get("r_g_ext_ohm")
                                if body.get("r_g_ext_ohm") is not None
                                else ctrl.get("r_g_ext_ohm")),
                "r_tim_k_w": (body.get("r_tim_k_w")
                              if body.get("r_tim_k_w") is not None
                              else ctrl_cooling.get("r_tim_k_w")),
                "r_spread_k_w": body.get("r_spread_k_w"),
                "e_oss_policy": body.get("e_oss_policy") or "included_in_eon",
                # 2026-09-23: the optional SPICE switching source (default: the
                # card's own, i.e. "datasheet"); R_G,off and L_sigma only pick
                # the SPICE table's driver/layout set.
                "switching_source": (body.get("switching_source")
                                     or ctrl.get("switching_source")),
                "r_g_off_ext_ohm": (body.get("r_g_off_ext_ohm")
                                    if body.get("r_g_off_ext_ohm") is not None
                                    else ctrl.get("r_g_off_ext_ohm")),
                "l_sigma_nH": (body.get("l_sigma_nH")
                               if body.get("l_sigma_nH") is not None
                               else ctrl.get("l_sigma_nH")),
                "samples_per_carrier": body.get("samples_per_carrier"),
                # 2026-09-28: a stated R_th(j-c) for a card whose datasheet
                # prints none, and the modulator's linear range.
                "r_th_jc_k_w": body.get("r_th_jc_k_w"),
                "modulation_scheme": body.get("modulation_scheme"),
                "mapping": body.get("mapping") or (ctrl.get("mapping") or None),
                "devices_parallel_by_bridge":
                    dict(body.get("devices_parallel_by_bridge")
                         or ctrl.get("devices_parallel_by_bridge") or {}) or None}
    for k, v in defaults.items():
        if v is not None:
            req[k] = v
            sources.setdefault(k, "the request" if body.get(k) is not None
                               else "the saved controller settings"
                               if (k in ctrl or (k == "r_tim_k_w" and "r_tim_k_w" in ctrl_cooling))
                               else "this module's stated default")

    # ── COOLING (owner 2026-09-25): mode itself, request > saved, "liquid" the
    # module's long-standing default when NEITHER names one (``_build_cooling``'s
    # own back-compat rule).  The five fields Thermal can fill
    # (``COOLING_THERMAL_FIELDS``) then resolve request > saved override >
    # THERMAL (live Thermal tab settings, else the duty's saved thermal
    # record) > absent (the ``inverter.losses`` dataclass's own stated
    # default fills in downstream).  Every OTHER cooling field (area basis/
    # wetted area, fin efficiency, emissivity, coldplate geometry) has no
    # Thermal counterpart and keeps the old request > saved precedence.
    cooling_mode = str(body_cooling.get("mode") or ctrl_cooling.get("mode")
                       or "liquid").strip().lower()
    thermal_cool = _thermal_cooling_for_mode(
        cooling_mode, body.get("die"), body.get("config"), body.get("duty"),
        authorization)
    cooling_out: Dict[str, Any] = {"mode": cooling_mode}
    cooling_src: Dict[str, str] = {}
    for k in COOLING_THERMAL_FIELDS:
        if body_cooling.get(k) is not None:
            cooling_out[k] = body_cooling[k]
            cooling_src[k] = "override (the request)"
        elif ctrl_cooling.get(k) is not None:
            cooling_out[k] = ctrl_cooling[k]
            cooling_src[k] = "override (the saved controller settings)"
        elif thermal_cool["fields"].get(k) is not None:
            cooling_out[k] = thermal_cool["fields"][k]
            cooling_src[k] = f"thermal ({thermal_cool['source']})"
        # else left absent: this module's own stated default fills in.
    for k in ("n_channels", "channel_w_mm", "channel_h_mm", "length_mm",
             "fin_area_factor", "r_override_k_w",
             "heatsink_area_cm2_per_device", "plate_area_cm2",
             "fin_efficiency", "emissivity",
             # 2026-09-28: per-module plates, and a stated plate R with its fluid
             "plumbing", "n_plates", "r_override_coolant", "r_override_flow_lpm"):
        if body_cooling.get(k) is not None:
            cooling_out[k] = body_cooling[k]
            cooling_src[k] = "the request"
        elif ctrl_cooling.get(k) is not None:
            cooling_out[k] = ctrl_cooling[k]
            cooling_src[k] = "the saved controller settings"
    req["cooling"] = cooling_out
    sources["cooling"] = "resolved per field — see cooling_sources"
    req["_cooling_sources"] = cooling_src
    req["_thermal_cooling"] = {"mode": cooling_mode,
                               "thermal_mode": thermal_cool["thermal_mode"],
                               "source": thermal_cool["source"],
                               "note": thermal_cool["note"]}

    if duty.get("die"):
        req["_context"] = {"die": duty["die"], "config": duty["config"],
                           "duty": duty["duty"]}
    # WHICH POINT this solve is for, and whether the duty has an answer at all
    # — the route uses the second to decide between solving and refusing with
    # the plain-English sentence (never the raw "p_ac_W is required").
    req["_solved_for"] = duty.get("solved_for_line")
    req["_em_source"] = duty.get("em_source")
    return req, sources


#: The PWM-ripple inputs (2026-09-28), request > saved settings, both runs.
RIPPLE_FIELDS = ("ripple_l_d_uH", "ripple_l_q_uH", "ripple_l_sub_uH",
                 "ripple_l_xy_pct", "ripple_l_xy_uH", "ripple_l_zero_uH",
                 "ripple_neutral", "carrier_interleave_deg", "thd_limit_pct",
                 "ripple_sampling", "ripple_voltage_angle_deg",
                 "ripple_samples_per_carrier")

#: The typed fields a STANDALONE run (no motor, owner 2026-09-28) accepts —
#: everything the solver needs, nothing resolved from a duty.
_STANDALONE_FIELDS = (
    "device", "devices_parallel", "v_dc_V", "i_phase_rms_A", "f_elec_hz",
    "f_carrier_hz", "modulation_index", "power_factor", "n_inverters",
    "phase_shift_deg", "modulation_scheme", "dead_time_us", "v_gs_on_V",
    "v_gs_off_V", "r_g_ext_ohm", "r_g_off_ext_ohm", "l_sigma_nH",
    "switching_source", "r_tim_k_w", "r_spread_k_w", "r_th_jc_k_w",
    "e_oss_policy", "samples_per_carrier", "efficiency_shaft",
    "power_direction") + RIPPLE_FIELDS


def _standalone_request(body: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, str]]:
    """A controller run WITHOUT a motor: every value is the request's own.

    Nothing is inherited from a duty, the Thermal tab or a battery — the
    customer quoted the point, so the point is typed, and a missing value is
    refused by name in ``solve_controller`` rather than filled in here.
    """
    req: Dict[str, Any] = {"standalone": True}
    sources: Dict[str, str] = {}
    for k in _STANDALONE_FIELDS:
        if body.get(k) is not None and body.get(k) != "":
            req[k] = body[k]
            sources[k] = "the request (standalone run)"
    req.setdefault("e_oss_policy", "included_in_eon")
    cooling = dict(body.get("cooling") or {})
    cooling.setdefault("mode", "liquid")
    req["cooling"] = {k: v for k, v in cooling.items() if v is not None and v != ""}
    sources["cooling"] = "the request (standalone run — nothing inherited from Thermal)"
    return req, sources


def _need_device(req: Dict[str, Any]) -> None:
    """A controller without a chosen device is refused, as the coupled run
    refuses it.  The first card of the list used to stand in for it: in the
    alphabet that is an 800 A IGBT module, whatever the motor."""
    if not str(req.get("device") or "").strip():
        raise _refuse("no power device is chosen — choose one in the device "
                      "catalogue", ["device"], code="no_device")


@router.post("/solve")
def post_solve(body: Dict[str, Any] = Body(default={}),
               fresh: bool = Query(False, description="ignore the stored answer"),
               authorization: Optional[str] = Header(default=None),
               ) -> Dict[str, Any]:
    """Solve this controller on this duty's point."""
    t0 = time.time()
    if (body or {}).get("standalone"):
        return _post_solve_standalone(body or {}, fresh, t0)
    req, sources = _build_request(body or {}, authorization)
    ctx = req.pop("_context", None)
    solved_for = req.pop("_solved_for", None)
    em_source = req.pop("_em_source", None)
    origins = req.pop("_origins", None)
    cooling_sources = req.pop("_cooling_sources", None)
    thermal_cooling = req.pop("_thermal_cooling", None)
    # AUDIT, owner 2026-09-22 ("Error: v_dc_V is required" — "check everything"):
    # every value that is genuinely missing gets ONE plain sentence here,
    # never the physics module's raw "<field> is required" — the panel would
    # otherwise show that as its status line with no way to know what to do.
    if req.get("num_slots") is None or req.get("num_poles") is None:
        raise _refuse(
            "no machine is loaded — open a motor before solving the controller",
            ["num_slots", "num_poles"], code="no_machine")
    _need_device(req)
    # ``p_ac_W`` is never typed by anyone: the route resolves it, together
    # with the phase current, from the duty's own electromagnetic record.
    if req.get("p_ac_W") is None or req.get("i_phase_rms_A") is None:
        raise _refuse(
            "run the Simulation/coupled solve for this duty first — the "
            "controller needs its electrical input power and phase current",
            ["p_ac_W", "i_phase_rms_A"], code="no_duty_record")
    if req.get("f_elec_hz") is None:
        raise _refuse(
            "the duty's speed (rpm) could not be resolved — set it on the "
            "Simulation tab and save the duty, or run the coupled solve",
            ["f_elec_hz"], code="no_duty_record")
    # V_dc: the configuration's battery, the duty's own PWM bus and a saved
    # manual override are all tried in _build_request — this is what is left
    # when a configuration names NONE of the three ("why isn't all this taken
    # from the motor or from the battery?" — because there was nothing to
    # take it from).
    if req.get("v_dc_V") is None:
        raise _refuse(
            "no DC bus voltage is known for this motor — add a battery to "
            "the configuration, or set V_dc in the controller settings",
            ["v_dc_V"], code="no_v_dc_source")
    # Modulation index / power factor: resolved in _build_request from the
    # duty's own PWM record, a saved manual override, or (for a duty solved
    # on plain sine current) the EM record's fundamental voltage — see the
    # block above the "defaults" dict there.  What is left here is a record
    # so old it carries none of those (no V1_phase_V at all): never the
    # physics module's raw "send modulation_index ... or power_factor",
    # which names an internal field, but one sentence saying what to do.
    if req.get("modulation_index") is None and req.get("power_factor") is None:
        raise _refuse(
            "this duty's electromagnetic record has no voltage saved (an "
            "old run, from before the fundamental voltage was recorded) — "
            "re-run the Simulation for this duty to get a modulation index",
            ["modulation_index", "power_factor"], code="no_modulation_source")
    key = _history_key(req)

    if not fresh:
        hit = _HISTORY.get(key)
        if hit is not None:
            out = dict(hit["payload"])
            out.update({"cached": True, "served_from_history": True,
                        "computed_at": hit["entry"].get("computed_at"),
                        "history_key": key})
            _LAST["last"] = dict(out)
            return out

    try:
        out = solve_controller(req)
    except ControllerRefusal as exc:
        raise _refuse(str(exc), exc.fields, code=exc.code)
    except Exception as exc:                                # noqa: BLE001
        log.exception("controller solve failed")
        raise HTTPException(status_code=500, detail=str(exc))

    out["sources"] = sources
    out["origins"] = origins
    out["context"] = ctx
    # THE COOLING'S OWN sources (owner 2026-09-25): which of the resolved
    # fields is inherited from Thermal vs. an override, and where the
    # Thermal-mode data (if any) came from — see ``_thermal_cooling_for_mode``.
    out["cooling_sources"] = cooling_sources
    out["thermal_cooling"] = thermal_cooling
    # WHICH POINT this answer is for — printed as the tab's header line so a
    # run that used the S1-verified machine (or one at a limit) never reads
    # like a plain solve of the setpoint that was typed on the Simulation tab.
    out["solved_for"] = solved_for
    out["em_source"] = em_source
    out["elapsed_s"] = round(time.time() - t0, 3)
    out["history_key"] = key
    out["cached"] = False
    try:
        topo_obj = _rebuild_topology(req)
        out["schematic_svg"] = _schem.schematic_svg(
            topo_obj, v_dc_V=req.get("v_dc_V"), device=out.get("device"))
    except Exception as exc:                                # noqa: BLE001
        log.warning("controller: schematic not drawn (%s)", exc)
        out["schematic_svg"] = None

    _HISTORY.put(key, params={k: req.get(k) for k in _KEY_FIELDS},
                 summary=_summary(req, out), payload=out,
                 extra={"context": ctx})
    if ctx:
        _DR.note_controller(out, ctx["die"], ctx["config"], ctx["duty"])
    _LAST["last"] = dict(out)
    return out


def _post_solve_standalone(body: Dict[str, Any], fresh: bool,
                           t0: float) -> Dict[str, Any]:
    """``POST /solve`` with ``standalone: true`` — see :func:`_standalone_request`."""
    req, sources = _standalone_request(body)
    _need_device(req)
    key = _history_key(req)
    if not fresh:
        hit = _HISTORY.get(key)
        if hit is not None:
            out = dict(hit["payload"])
            out.update({"cached": True, "served_from_history": True,
                        "computed_at": hit["entry"].get("computed_at"),
                        "history_key": key})
            _LAST["last"] = dict(out)
            return out
    try:
        out = solve_controller(req)
    except ControllerRefusal as exc:
        raise _refuse(str(exc), exc.fields, code=exc.code)
    except Exception as exc:                                # noqa: BLE001
        log.exception("standalone controller solve failed")
        raise HTTPException(status_code=500, detail=str(exc))
    out.update({"sources": sources, "origins": None, "context": None,
                "cooling_sources": None, "thermal_cooling": None,
                "solved_for": ("standalone controller — no motor; the point "
                               "is the typed one"),
                "em_source": None, "elapsed_s": round(time.time() - t0, 3),
                "history_key": key, "cached": False})
    try:
        out["schematic_svg"] = _schem.schematic_svg(
            _rebuild_topology(req), v_dc_V=req.get("v_dc_V"),
            device=out.get("device"))
    except Exception as exc:                                # noqa: BLE001
        log.warning("controller: schematic not drawn (%s)", exc)
        out["schematic_svg"] = None
    _HISTORY.put(key, params={k: req.get(k) for k in _KEY_FIELDS},
                 summary=_summary(req, out), payload=out, extra={"context": None})
    _LAST["last"] = dict(out)
    return out


def _rebuild_topology(req: Dict[str, Any]):
    if req.get("standalone"):
        from motor_ai_sim.inverter.losses import standalone_coils
        n_inv = int(req.get("n_inverters") or 1)
        shift = req.get("phase_shift_deg")          # a typed 0 deg is a value
        topo = build_topology(
            preset="two_3ph" if n_inv == 2 else "one_3ph",
            coils=standalone_coils(n_inv, 30.0 if shift is None else float(shift)),
            star_delta="star", device=req.get("device"),
            devices_parallel=int(req.get("devices_parallel") or 1),
            v_dc_V=req.get("v_dc_V"))
        return topo
    coils = coils_from_winding(int(req["num_slots"]), int(req["num_poles"]),
                               single_layer=bool(req.get("single_layer", True)),
                               layout_str=req.get("winding_layout"))
    return build_topology(preset=str(req.get("topology") or "one_3ph"),
                          coils=coils,
                          star_delta=str(req.get("star_delta") or "star"),
                          device=req.get("device"),
                          devices_parallel=int(req.get("devices_parallel") or 1),
                          v_dc_V=req.get("v_dc_V"),
                          h_bridge_modulation=str(
                              req.get("h_bridge_modulation") or "unipolar"),
                          mapping=req.get("mapping"),
                          devices_parallel_by_bridge=req.get(
                              "devices_parallel_by_bridge"))


@router.get("/last")
def get_last() -> Dict[str, Any]:
    """What this tab last showed — ``{}`` when nothing has been solved."""
    return dict(_LAST.get("last") or {})


@router.get("/history")
def get_history(limit: int = Query(10, ge=1, le=50)) -> Dict[str, Any]:
    return {"kind": "controller.solve",
            "entries": _HISTORY.list(limit=limit)}


def _load_history_entry(entry: Dict[str, Any],
                        payload: Dict[str, Any]) -> Dict[str, Any]:
    """A History-popover click behaves exactly like the route's own hit."""
    out = dict(payload)
    out.update({"cached": True, "served_from_history": True,
                "computed_at": entry.get("computed_at"),
                "history_key": entry.get("key")})
    _LAST["last"] = dict(out)
    return out


_RH.register_loader("controller.solve", _load_history_entry)
