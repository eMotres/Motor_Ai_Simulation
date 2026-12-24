"""ONE torque, ONE power and ONE efficiency of a stored duty, for every page and every file.

A duty keeps its numbers twice: the headline that was saved (``torque_nm``, ``power_kw``, ``result.efficiency_pct``) and the
summary of the run they came from.  The headline was written by several programs, and "torque" meant three things:

* the 2-D field torque of the solve (a save with the 3-D view off, or a program that took ``T_em_avg_Nm``);
* that torque times the 3-D factor (a save with the 3-D view on; ``result.end3d_k`` names the factor);
* the shaft torque of a run on the shaft-side convention (``shaft_convention``).

So one motor showed a 2-D torque beside a 3-D voltage (+5 %), a generator its field torque without the factor (+3 %) and an
efficiency by the motor's formula.  Here the headline is READ FROM THE RUN, by the definitions that already exist:

* a run on the shaft-side convention: a motor's shaft torque, a generator's field torque x k (the quantity a torque hold
  matches); the run keeps the factor it was solved with;
* an earlier run: the 2-D torque and power times the TORQUE factor of the configuration's current 3-D record
  (``end3d_factors``: the measured k_T, else the flux factor), else the factor stored with the duty (owner 2026-12-15: every
  shown number with its 3-D correction, applied once); the losses stay the 2-D ones;
* power at the coupling: bearings and windage, when the run names them, come off a motor's output and go onto a generator's
  input;
* efficiency = output over input, from that power and the run's losses.  A machine that delivers nothing (no current, a motor
  whose shaft is driven) has none: missing, not 0.

The saved headline gives way only when it is recognisably this run's number (:func:`_known`); a torque that was typed in, or that
belongs to another run, is shown as it was saved.  Nothing here writes a file."""
from __future__ import annotations

import logging
import math
from typing import Any, Dict, Mapping, Optional, Tuple

from motor_ai_sim import end3d_factors as _ef
from motor_ai_sim import shaft_convention as _sc

log = logging.getLogger(__name__)

#: ``basis`` of a headline: what its torque is.
SHAFT = "shaft"                  # a motor of the shaft-side convention: the torque at the shaft
FIELD_K = "field_k"              # a generator of that convention: the field torque x the 3-D factor
EM_3D = "em_3d"                  # an earlier run: the electromagnetic torque x the 3-D factor
EM_2D = "em_2d"                  # an earlier run of a geometry without a 3-D record: the 2-D electromagnetic torque
AS_STORED = "as_stored"          # no run, or not this run's number: shown as it was saved


def _num(v: Any) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def decimals(v: Any) -> int:
    """The decimals a torque or a power is stored and shown with: two, and never fewer than four significant digits (a 6.3 W point
    read 0.01 kW)."""
    x = _num(v)
    return 2 if not x else max(2, 3 - math.floor(math.log10(abs(x))))


def _map(v: Any) -> Mapping[str, Any]:
    return v if isinstance(v, Mapping) else {}


def config_end3d(die_doc: Optional[Mapping[str, Any]], cfg_doc: Optional[Mapping[str, Any]]) -> Optional[Dict[str, Any]]:
    """The configuration's current 3-D record (``motor_tests.model_source.resolve_end3d``) or None; read once per configuration."""
    try:
        from motor_ai_sim.motor_tests.model_source import resolve_end3d
        e = resolve_end3d(dict(die_doc or {}), dict(cfg_doc or {}))
    except Exception:                                       # noqa: BLE001 - no record is the normal state of many machines
        log.debug("duty_headline: no 3-D record for this configuration", exc_info=True)
        return None
    return e if isinstance(e, dict) else None


def factor_name(end3d: Any, basis: str = _ef.BASIS_FLUX) -> str:
    """The factor's own name: ``k_T`` (measured torque), ``k_link`` (the flux the winding links) or ``k_flux``."""
    if basis == _ef.BASIS_MEASURED:
        return "k_T"
    applied = str(_map(end3d).get("k_flux_applied") or "")
    return applied if applied == "k_link" else "k_flux"


def torque_factor(duty: Any, end3d_now: Any = None) -> Tuple[Optional[float], Optional[str]]:
    """``(k, name)`` for the torque and the power of an EARLIER run: the current record, else the factor the duty was saved with
    (the stamp of its result, then the record its summary kept)."""
    d = _map(duty)
    for block in (end3d_now, {"k_flux": _map(d.get("result")).get("end3d_k")}, _map(d.get("summary")).get("end3d")):
        k, basis = _ef.torque_factor(dict(_map(block)))
        if k is not None:
            return k, factor_name(block, basis)
    return None, None


def friction_w(summary: Any) -> Optional[float]:
    """Bearings + windage of the run [W]; None when the run does not name them (unknown, never 0)."""
    s = _map(summary)
    b, w = _num(s.get("P_bearings_W")), _num(s.get("P_windage_W"))
    return _num(s.get("P_mech_extra_W")) if b is None and w is None else (b or 0.0) + (w or 0.0)


def efficiencies(rotor_w: Any, loss_w: Any, friction: Any, gen: bool) -> Tuple[Optional[float], Optional[float]]:
    """``(electromagnetic, at the shaft)`` efficiency [%], output over input.  ``rotor_w`` = the power between the machine's own
    losses and the bearings; ``friction`` = bearings + windage, None = unknown: then there is no efficiency at the shaft.  None also
    where nothing is delivered."""
    p, loss, x = _num(rotor_w), _num(loss_w), _num(friction)
    if p is None or loss is None or loss < 0.0:
        return None, None

    def eta(f: float) -> Optional[float]:
        out, put_in = (p - loss, p + f) if gen else (p - f, p + loss)
        return 100.0 * out / put_in if out > 0.0 and put_in > 0.0 else None
    return eta(0.0), None if x is None else eta(x)


def run_numbers(summary: Any, mode: Optional[str] = None, k: Optional[float] = None,
                current_a: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """Torque, power and efficiency of ONE run: ``{"torque_nm", "power_w", "efficiency_pct", "loss_w", "friction_w", "basis",
    "k", "rotor_w", "efficiency_em_pct"}`` (the last two before the bearings); None when the summary does not state its torque.  ``mode`` = the duty's; ``k`` = the torque factor of an earlier run
    (a run on the shaft-side convention carries its own); ``current_a`` = the duty's current, for a run that does not name it."""
    s = _map(summary)
    marked = _sc.has_marker(s)
    run_mode = str(s.get("op_mode") or mode or "motor").lower()
    gen = run_mode.startswith("gen")
    gen_duty = str(mode or run_mode).lower().startswith("gen")
    p, loss, x = _num(s.get("P_mech_W")), _num(s.get("P_loss_total_W")), friction_w(s)
    if marked:
        k_run = _ef.accepted_factor(s.get("shaft_k3d"), "shaft_k3d")
        t = _num(s.get("T_field_k_Nm" if gen_duty else "T_shaft_Nm"))
        if t is not None and not gen and not gen_duty:
            t = max(0.0, t)                                 # a driven shaft delivers nothing
        rotor, basis = p, FIELD_K if gen_duty else SHAFT
    else:
        k_run = _ef.accepted_factor(k, "torque factor")
        t = _num(s.get("T_em_avg_Nm"))
        t = None if t is None else abs(t) * (k_run or 1.0)
        rotor, basis = None if p is None else abs(p) * (k_run or 1.0), EM_2D if k_run is None else EM_3D
    if t is None:
        return None
    power = None if rotor is None else rotor + (x or 0.0) if gen else max(0.0, rotor - (x or 0.0))
    amps = _num(s.get("I_phase_rms_A"))
    amps = _num(current_a) if amps is None else amps
    em, at_shaft = (None, None) if amps == 0.0 else efficiencies(rotor, loss, x, gen)
    return {"torque_nm": abs(t), "power_w": power, "efficiency_pct": em if x is None else at_shaft, "loss_w": loss, "friction_w": x,
            "basis": basis, "k": k_run, "rotor_w": rotor, "efficiency_em_pct": em}


def _near(stored: Optional[float], v: Optional[float], unit: float) -> bool:
    """Is ``stored`` the number ``v``, allowing for the rounding it was saved with (``unit``) and 0.05 %?"""
    return stored is not None and v is not None and abs(abs(stored) - abs(v)) <= 0.51 * unit + 5e-4 * abs(v)


def _known(d: Mapping[str, Any], s: Mapping[str, Any], now: Mapping[str, Any], end3d_now: Any = None) -> bool:
    """Is the saved torque one of the numbers THIS run has been saved as?"""
    stored = _num(d.get("torque_nm"))
    if stored is None:
        return True                                         # nothing was saved: the run's own number is the answer
    t = _num(s.get("T_em_avg_Nm"))
    factors = [1.0, _map(d.get("result")).get("end3d_k")]
    factors += [_map(e3).get(key) for e3 in (s.get("end3d"), end3d_now) for key in ("k_flux", "k_T", "k_torque", "k_flux_gap")]
    each = [t * f for f in map(_num, factors) if t is not None and f is not None]
    each += [_num(s.get("T_field_k_Nm")), _num(s.get("T_shaft_Nm")), _sc.coupling_torque(s), now["torque_nm"]]
    return any(_near(stored, v, 0.01) for v in each)


def _same_result(d: Mapping[str, Any], s: Mapping[str, Any]) -> bool:
    """Is the saved ``result`` block of this same run?  Its loss, which no factor ever touched, says so."""
    return _near(_num(_map(d.get("result")).get("loss_w")), _num(s.get("P_loss_total_W")), 0.1)


def set_convention(result: Any, summary: Any) -> None:
    """Write into a stored ``result`` which shaft-power convention its run is on (``shaft_conv`` = 1), in place.

    The run says it, never the client: the flag was no key of the save and got lost, so the project table, the public list and the
    assistant took a run of the shaft-side convention for an earlier one (PR 916).  A marked summary sets it, an unmarked one
    takes a left-over flag away; a result whose loss is not this summary's belongs to another run and is left alone.  An
    efficiency of 0 on a marked run is a machine that delivers nothing: it has none, so the number goes."""
    if not isinstance(result, dict) or not isinstance(summary, Mapping):
        return
    loss, own = _num(result.get("loss_w")), _num(summary.get("P_loss_total_W"))
    if loss is not None and own is not None and not _near(loss, own, 0.1):
        return
    if not _sc.has_marker(summary):
        result.pop("shaft_conv", None)
        return
    result["shaft_conv"] = 1
    if _num(result.get("efficiency_pct")) == 0.0:
        result.pop("efficiency_pct")


def of(duty: Any, end3d_now: Any = None, role: str = "motor") -> Dict[str, Any]:
    """The headline of one stored duty: ``{"torque_nm", "power_kw", "efficiency_pct", "loss_mech_w", "basis", "k", "k_name"}``,
    unrounded, None = not known, plus ``run`` = the run's own :func:`run_numbers` (None when the numbers are the saved ones).  ``end3d_now`` = :func:`config_end3d` of its configuration."""
    d = _map(duty)
    s, r = _map(d.get("summary")), _map(d.get("result"))
    out: Dict[str, Any] = {
        "torque_nm": _num(d.get("torque_nm")), "power_kw": _num(d.get("power_kw")), "efficiency_pct": _num(r.get("efficiency_pct")),
        "loss_mech_w": _num(r.get("loss_mech_w")), "basis": AS_STORED, "k": None, "k_name": None, "run": None}
    marked = _sc.has_marker(s)
    k, name = (None, None) if marked else torque_factor(d, end3d_now)
    now = run_numbers(s, str(d.get("mode") or role), k, _num(d.get("current_arms")))
    if now is None or not _known(d, s, now, end3d_now):
        return out
    if marked and now["k"] is not None:
        e3 = _map(s.get("end3d"))
        name = factor_name(e3, _ef.torque_factor(dict(e3))[1])
    out.update(torque_nm=now["torque_nm"], basis=now["basis"], k=now["k"], k_name=name if now["k"] is not None else None, run=now)
    if now["power_w"] is not None:
        out["power_kw"] = now["power_w"] / 1000.0
    if not r or _same_result(d, s):
        out["efficiency_pct"] = now["efficiency_pct"]
        if now["friction_w"] is not None:
            out["loss_mech_w"] = now["friction_w"]
    return out


def rating_torque(point: Any, duty: Any = None, record: Any = None) -> Optional[float]:
    """The headline torque [N*m] of a continuous point a coupled run found, by the definition of a stored duty (:func:`run_numbers`).

    The point's ``power`` block (``coupled_continuous_rating``) states the 2-D field torque ``T_em_Nm`` and the rotor power
    ``P_rotor_W``, which carries the 3-D factor and, on the shaft-side convention, the core loss.  Saved as a duty the point took
    the 2-D torque beside that power, 5 % too high.  A motor: rotor power over speed.  A generator: the field torque x the run's
    factor, found in the point, in the coupled ``record`` or in the ``duty`` the point was rated from."""
    cp, power = _map(point), _map(_map(point).get("power"))
    t, rotor, rpm = _num(power.get("T_em_Nm")), _num(power.get("P_rotor_W")), _num(cp.get("rpm"))
    d, em = _map(duty), _map(_map(record).get("em"))
    gen = str(em.get("op_mode") or d.get("mode") or "motor").lower().startswith("gen")
    k = _ef.accepted_factor(power.get("k_flux"), "power.k_flux")       # an earlier run's; None on the shaft-side convention
    if gen and k is None:
        k = next((f for f in (_ef.accepted_factor(_map(b).get("shaft_k3d"), "shaft_k3d") for b in (em, d.get("summary"))) if f), None)
    if gen or not rotor or not rpm or rpm <= 0.0:
        return None if t is None else abs(t) * (k or 1.0)
    return abs(rotor) / (2.0 * math.pi * rpm / 60.0)


#: what the torque of each basis is, in the words a page or an export prints beside it
TORQUE_WORDS = {
    SHAFT: "shaft torque: the converted torque with its 3-D factor less the core and rotor losses, before the bearings",
    FIELD_K: "average electromagnetic torque of the generator with the 3-D end-effect factor",
    EM_3D: "average electromagnetic torque over one electrical period with the 3-D end-effect factor",
    EM_2D: "average electromagnetic torque over one electrical period, 2-D: no 3-D factor is known for this geometry",
    AS_STORED: "average electromagnetic torque over one electrical period, as it was saved"}


#: the headline keys of a stored duty and where they live
_SAVED = (("torque_nm", None), ("power_kw", None), ("efficiency_pct", "result"))


def view(duty: Any, end3d_now: Any = None, role: str = "motor", number=None) -> Dict[str, Any]:
    """The stored duty with its headline in place of the saved numbers (a copy; the stored entry is not touched): ``torque_nm``,
    ``power_kw``, ``result.efficiency_pct`` and ``result.loss_mech_w``, plus ``headline`` = ``{"basis", "k", "k_name"}`` and,
    where a saved number was another one, ``"saved"`` with the numbers of the file.  ``number`` rounds torque and power."""
    d = dict(_map(duty))
    h = of(d, end3d_now, role)
    if h["basis"] == AS_STORED:
        return d
    fmt = number or (lambda v: v)
    res = dict(_map(d.get("result")))
    new = {"torque_nm": fmt(h["torque_nm"]), "power_kw": None if h["power_kw"] is None else fmt(h["power_kw"]),
           "efficiency_pct": None if h["efficiency_pct"] is None else round(h["efficiency_pct"], 3)}
    saved = {}
    for key, where in _SAVED:
        was = _num((res if where else d).get(key))
        if was is not None and (new[key] is None or not _near(was, new[key], 0.001 if where else 0.01)):
            saved[key] = was
    d["torque_nm"], d["power_kw"] = new["torque_nm"], new["power_kw"]
    if res:
        res["efficiency_pct"] = new["efficiency_pct"]
        if h["loss_mech_w"] is not None:
            res["loss_mech_w"] = round(h["loss_mech_w"], 3)
        set_convention(res, d.get("summary"))               # rows stored before the flag was kept
        d["result"] = res
    d["headline"] = {"basis": h["basis"], "k": h["k"], "k_name": h["k_name"], **({"saved": saved} if saved else {})}
    return d
