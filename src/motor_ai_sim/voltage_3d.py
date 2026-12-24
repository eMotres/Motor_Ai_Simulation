"""THE line-to-line peak voltage a reader is shown: the 3-D corrected one, corrected exactly once (owner 2026-12-15, relayed by
a project session: «сделай все с поправками в 3d»; TASK_voltage_3d_everywhere.md).

A stored duty carries the line peak in two places with two possible meanings:

* ``result.v_ll_peak_v`` - the number a Simulation run recorded.  The Simulation card saves it MULTIPLIED by the Stage A flux
  factor when its 3-D toggle is on and then stamps that factor as ``result.end3d_k`` (``ActiveFamilyStrip``); a result without
  the stamp is the plain 2-D value (the toggle off, or a run filed by a runner).  The read-only inventory of 2026-12-15 (all
  current configurations) confirmed it: every stamped value is the summary's 2-D value x its stamp, every unstamped one equals
  the 2-D summary value.
* ``summary.V_line_peak_V`` - always the 2-D value of the solve (its ``end3d`` block, when stored, names the factor of the
  passport that existed then).

So: ONE factor for every reader, that of the configuration's CURRENT 3-D record (``motor_tests.model_source.resolve_end3d``, the
resolver a served duty uses), applied exactly once to the 2-D value.  A stamped result is taken back to 2-D by its own stamp
first (v / stamp), so the factor of an earlier rule does not survive in it: until 2026-12-24 the factor was the mean gap field
inside the stack, 1 to 4 % below the flux the coils really link, and a stored peak kept that error on the UNSAFE side of the
battery limit.  Without a current record a stamped result keeps the factor of its stamp and a 2-D value takes the factor its own summary
stored; with no factor at all the 2-D value is returned marked ``basis: "2d"``, never passed off as corrected.  Phase peak
(``v_phase_peak_v`` / ``V_phase_peak_V``) follows the same rule.  Pure apart from :func:`config_k_flux`, which reads the
passport store.

WHAT THE FACTOR IS APPLIED TO (2026-12-24, second review).  The ends of a short stack take flux from the MAGNETS.  They take
nothing from the resistive drop and nothing from the field the winding makes, so the factor belongs to the magnets' part of a
loaded voltage, V = R i + j w (k psi_PM + psi_armature), which is what the Configure page has always done.  Here the whole
loaded voltage was multiplied, and it read low where the armature's part is large: on the unsafe side of the battery limit.
:func:`load_factor` turns the flux factor into the factor of ONE duty's voltage from the numbers its summary stores; a summary
without them takes the flux factor whole, as before.  The no-load voltage and KV keep the flux factor itself."""
from __future__ import annotations

import logging
import math
from typing import Any, Dict, Mapping, Optional

log = logging.getLogger(__name__)

BASIS_3D = "3d"
BASIS_2D = "2d"

#: (result key, summary key) of the two quantities this module serves
LINE = ("v_ll_peak_v", "V_line_peak_V")
PHASE = ("v_phase_peak_v", "V_phase_peak_V")


def _num(v: Any) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _factor(k: Any, what: str) -> Optional[float]:
    from motor_ai_sim.end3d_factors import accepted_factor
    return accepted_factor(k, what)


def load_factor(summary: Optional[Mapping[str, Any]], k: Any) -> Optional[float]:
    """The 3-D factor of the LOADED voltage of the run ``summary`` describes, from the flux factor ``k``:

        k_v = |V - j (1 - k) E| / |V|,   E = the magnets' no-load voltage at the run's speed,

    in the frame of the magnets: V has the component w Lq i_q + ... across them, the rest of its length along E.  1 > k_v > k
    for a loaded motor, k_v = k at no load.  ``k`` itself when the summary does not hold what is needed (rpm, no-load KV,
    psi_PM, the solved fundamental, current, angle, Lq); None without a factor."""
    kk = _factor(k, "flux factor")
    if kk is None:
        return None
    s = summary if isinstance(summary, Mapping) else {}
    rpm, kv0, psi, v_ll = (_num(s.get(n)) for n in ("rpm", "KV_noload_rpm_per_V_line", "psi_pm_Wb", "V1_LL_V"))
    amps, gamma, ohm = (_num(s.get(n)) for n in ("I_winding_rms_A", "gamma_deg", "R_phase_ohm"))
    lq = _num(s.get("Lq_chord_mH")) or _num(s.get("Lq_mH"))
    if not (rpm and kv0 and psi and v_ll and rpm > 0 and kv0 > 0 and psi > 0 and v_ll > 0):
        return kk
    if amps is None or amps < 0 or (amps > 0 and (lq is None or gamma is None)):
        return kk
    root3 = 1.0 if str(s.get("star_delta") or "star").lower().startswith("d") else math.sqrt(3.0)
    v, e = v_ll / root3, rpm / kv0 / root3                  # of one winding, peak of the fundamental
    w = e / psi
    i, g = amps * math.sqrt(2.0), math.radians(gamma or 0.0)
    v_d = abs(w * (lq or 0.0) * 1e-3 * i * math.cos(g)) + (ohm or 0.0) * i * abs(math.sin(g))
    if v_d >= v:                                            # the stored numbers do not describe one field: no finer claim
        return kk
    v_q = math.sqrt(v * v - v_d * v_d)
    return math.hypot(v_d, v_q - (1.0 - kk) * e) / v


def config_k_flux(die_doc: Optional[Mapping[str, Any]], cfg_doc: Optional[Mapping[str, Any]]) -> Optional[float]:
    """The flux factor of the configuration's current 3-D record (geometry fingerprint lookup): the flux linked by the coils when
    it is known for the sheet, else the mean gap field (``end3d_factors``); None without a record, or when the lookup failed
    (then the duties' own stored factors still apply)."""
    try:
        from motor_ai_sim.motor_tests.model_source import resolve_end3d
        e = resolve_end3d(dict(die_doc or {}), dict(cfg_doc or {}))
    except Exception:                                       # noqa: BLE001 - no passport is the normal state of many machines
        log.debug("voltage_3d: no passport for this configuration", exc_info=True)
        return None
    return _factor((e or {}).get("k_flux"), "passport k_flux") if isinstance(e, dict) else None


def config_factor_name(die_doc: Optional[Mapping[str, Any]], cfg_doc: Optional[Mapping[str, Any]]) -> Optional[str]:
    """What the factor of :func:`config_k_flux` IS, for the text beside the number (``end3d_factors.factor_name``)."""
    from motor_ai_sim.end3d_factors import factor_name
    try:
        from motor_ai_sim.motor_tests.model_source import resolve_end3d
        e = resolve_end3d(dict(die_doc or {}), dict(cfg_doc or {}))
    except Exception:                                       # noqa: BLE001 - no record: nothing to name
        return None
    return factor_name(e) if isinstance(e, dict) else None


def config_k_flux_for(die: str, config: str) -> Optional[float]:
    """:func:`config_k_flux` of a stored catalog configuration, read by name (None when either document cannot be read)."""
    try:
        from motor_ai_sim.routes import family
        die_doc = family._load_yaml(family._die_file(die), "die")
        cfg_doc = family._load_yaml(family._cfg_file(die, config), "configuration")
    except Exception:                                       # noqa: BLE001 - an unreadable record: the stored factors still apply
        return None
    return config_k_flux(die_doc, cfg_doc)


def peak(duty: Optional[Mapping[str, Any]], k_now: Optional[float] = None, *, which=LINE) -> Dict[str, Any]:
    """``{"v", "v_2d", "k", "k_v", "basis", "source"}`` of one stored duty (``basis`` None and ``v`` None when nothing is stored).

    ``k_now`` = :func:`config_k_flux` of the duty's configuration (the caller reads it once per configuration).  In the answer
    ``k`` is the FLUX factor, the one for KV, psi_PM and a no-load voltage (its readers take it for that), and ``k_v`` is what
    THIS loaded voltage was multiplied by (:func:`load_factor`): v = v_2d x k_v."""
    d = duty if isinstance(duty, Mapping) else {}
    res = d.get("result") if isinstance(d.get("result"), Mapping) else {}
    summ = d.get("summary") if isinstance(d.get("summary"), Mapping) else {}
    e3 = summ.get("end3d") if isinstance(summ.get("end3d"), Mapping) else {}
    r_key, s_key = which
    rv = _num(res.get(r_key))
    if rv is not None:
        stamp = _factor(res.get("end3d_k"), "result.end3d_k") if res.get("end3d_k") is not None else None
        if stamp is not None:                               # recorded WITH a factor: back to 2-D, then the current one, once
            now = (_factor(k_now, "k_now") if k_now is not None else None) or stamp    # no current record: the stamp's own
            v2, k_v = rv / stamp, load_factor(summ, now)
            return {"v": v2 * k_v, "v_2d": v2, "k": now, "k_v": k_v, "basis": BASIS_3D, "source": "result"}
        v2, source = rv, "result"
    else:
        v2, source = _num(summ.get(s_key)), "summary"
    if v2 is None:
        return {"v": None, "v_2d": None, "k": None, "k_v": None, "basis": None, "source": None}
    k = _factor(k_now, "k_now") if k_now is not None else None
    if k is None:
        k = _factor(e3.get("k_flux"), "summary.end3d.k_flux") if e3.get("k_flux") is not None else None
    if k is None:
        return {"v": v2, "v_2d": v2, "k": None, "k_v": None, "basis": BASIS_2D, "source": source}
    k_v = load_factor(summ, k)
    return {"v": v2 * k_v, "v_2d": v2, "k": k, "k_v": k_v, "basis": BASIS_3D, "source": source}


def kv(duty: Optional[Mapping[str, Any]], k_now: Optional[float] = None) -> Dict[str, Any]:
    """``{"v", "v_2d", "k", "basis", "source", "noload"}`` of the stored Kv [rpm/V] of one duty, by the SAME stamp rule as the
    voltage (TASK_voltage_3d_everywhere, Kv follow-up): Kv = rpm / V, so the 3-D Kv is the 2-D one DIVIDED by the flux factor.

    * ``result.kv_rpm_per_v`` stamped with ``result.end3d_k``: saved from the Simulation card with its 3-D view on - taken back
      to 2-D by the stamp, then divided by the current factor, once; by the stamp's own without a current record;
    * unstamped ``result.kv_rpm_per_v``, else ``summary.KV_noload_rpm_per_V_line`` (always 2-D): divided by the current
      passport's factor, else by the factor the summary stored; no factor = the 2-D value marked ``basis: "2d"``.

    A Kv that is SAID to be the speed over the loaded voltage (``noload`` False) moves with that voltage: :func:`load_factor`.

    ``noload`` = the stored convention (``kv_is_noload``; True for the summary's no-load KV, None when unknown)."""
    d = duty if isinstance(duty, Mapping) else {}
    res = d.get("result") if isinstance(d.get("result"), Mapping) else {}
    summ = d.get("summary") if isinstance(d.get("summary"), Mapping) else {}
    e3 = summ.get("end3d") if isinstance(summ.get("end3d"), Mapping) else {}
    rv = _num(res.get("kv_rpm_per_v"))
    if rv is not None and rv > 0:
        noload = None if res.get("kv_is_noload") is None else bool(res.get("kv_is_noload"))
        stamp = _factor(res.get("end3d_k"), "result.end3d_k") if res.get("end3d_k") is not None else None
        if stamp is not None:
            now = (_factor(k_now, "k_now") if k_now is not None else None) or stamp
            return {"v": rv * stamp / (load_factor(summ, now) if noload is False else now), "v_2d": rv * stamp, "k": now,
                    "basis": BASIS_3D, "source": "result", "noload": noload}
        v2, source = rv, "result"
    else:
        v2, source, noload = _num(summ.get("KV_noload_rpm_per_V_line")), "summary", True
        if v2 is not None and v2 <= 0:
            v2 = None
    if v2 is None:
        return {"v": None, "v_2d": None, "k": None, "basis": None, "source": None, "noload": None}
    k = _factor(k_now, "k_now") if k_now is not None else None
    if k is None:
        k = _factor(e3.get("k_flux"), "summary.end3d.k_flux") if e3.get("k_flux") is not None else None
    if k is None:
        return {"v": v2, "v_2d": v2, "k": None, "basis": BASIS_2D, "source": source, "noload": noload}
    return {"v": v2 / (load_factor(summ, k) if noload is False else k), "v_2d": v2, "k": k, "basis": BASIS_3D, "source": source,
            "noload": noload}


def line_peak(duty: Optional[Mapping[str, Any]], k_now: Optional[float] = None) -> Optional[float]:
    """The shown line-to-line peak [V] of ``duty`` (3-D when a factor is known), or None."""
    return peak(duty, k_now)["v"]


def phase_peak(duty: Optional[Mapping[str, Any]], k_now: Optional[float] = None) -> Optional[float]:
    return peak(duty, k_now, which=PHASE)["v"]
