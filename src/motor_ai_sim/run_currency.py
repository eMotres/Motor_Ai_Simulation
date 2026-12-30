"""Is a duty's SAVED RUN still its latest answer?

A duty keeps its numbers in two places: the configuration yaml (``duties[].result`` and one record per excitation under
``duties[].runs``, written when somebody presses Save) and the per-duty ledger (:mod:`motor_ai_sim.duty_results`, written by
the solve itself).  A coupled recompute files the ledger row and leaves the saved run alone, so the catalog kept showing the
old run with nothing to say a newer answer existed (2026-12-23).

:func:`superseded` compares the two and never rewrites anything.  It speaks only when it knows: the coupled row states the
operating point it was solved at, and that point is the run's.  A row without a point, or at another point, says nothing.

The same question has a second half: is the saved run still a run of THIS duty?  A save of the operating point alone (or a new
sine run beside an older PWM one) leaves the earlier numbers under a point they were not solved at (:func:`other_point`).
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional

#: The per-gap air-gap heat transfer (``cooling_models.GAP_MODEL``) entered the code at this moment (UTC): a COUPLED run solved earlier
#: used the former formula.  Judged on the run's own solve time only, never on the time it was saved.
GAP_FIX_AT = "2026-12-23T07:24:29+00:00"

#: The words of a mark on a coupled answer of a closed motor from before the heat path through its inside air.
INSIDE_AIR_NOTE = "solved before the heat path through the air inside a closed motor was calculated; solve it again"

#: Saved-run excitation -> the coupled record's (``duty_results._entry_drive``).  The others have no coupled answer to compare with.
_COUPLED_DRIVE = {"current": "sine", "pwm_voltage": "pwm"}


def when(stamp: Any) -> Optional[datetime]:
    """A stored time stamp as naive server time (an aware one is converted); ``None`` when it cannot be read."""
    try:
        t = datetime.fromisoformat(str(stamp).strip().replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return t.astimezone().replace(tzinfo=None) if t.tzinfo else t


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


def _dict(v: Any) -> Dict[str, Any]:
    return v if isinstance(v, dict) else {}


def _close(a: Iterable[Any], b: Iterable[Any], rel: float, absolute: float) -> bool:
    """Does any stated value of ``a`` equal any stated value of ``b``?"""
    xs, ys = [x for x in map(_num, a) if x is not None], [y for y in map(_num, b) if y is not None]
    return any(abs(x - y) <= max(absolute, rel * max(abs(x), abs(y))) for x in xs for y in ys)


def _same_point(duty: Dict[str, Any], run: Dict[str, Any], row: Dict[str, Any]) -> bool:
    summ, pt = _dict(run.get("summary")), _dict(row.get("point"))
    first = lambda *v: [next((x for x in v if x is not None), None)]          # noqa: E731
    # The current is matched on what was ASKED or on where it ended: a held torque moves it, and a continuous-rating run
    # reports the rated current while the duty (and the row's point) keep the requested one.
    return (_close(first(summ.get("rpm"), duty.get("rpm")), [pt.get("rpm")], 0.0, 0.5)
            and _close(first(summ.get("gamma_deg"), duty.get("gamma_deg")), [pt.get("gamma_deg", 0.0)], 0.0, 0.05)
            and _close([summ.get("I_phase_rms_A"), duty.get("current_arms")],
                       [pt.get("I_phase_rms"), _dict(row.get("hold_torque")).get("I_phase_rms_A")], 1e-3, 0.0))


#: A run is taken as the duty's when its inputs are this close (the web's save, ActiveFamilyStrip ``runMatches``, accepts the
#: same): current A and share of it, speed 1/min, load angle deg.  The half digit is the rounding of the stored duty.
POINT_TOL_A, POINT_TOL_REL, POINT_TOL_RPM, POINT_TOL_DEG = 0.5, 2e-3, 1.0, 0.05


def other_point(duty: Any, run: Any) -> Optional[Dict[str, Any]]:
    """The operating point ``run`` was solved at (``{"current_arms", "rpm", "gamma_deg"}``) when the duty states another one now;
    ``None`` = the same point, or one of the two is not stated."""
    d, s = _dict(duty), _dict(_dict(run).get("summary"))
    want = {k: _num(d.get(k)) for k in ("current_arms", "rpm", "gamma_deg")}
    amps = [x for x in (_num(s.get("I_terminal_rms_A")), _num(s.get("I_phase_rms_A"))) if x is not None]
    rpm, gamma = _num(s.get("rpm")), _num(s.get("gamma_deg"))
    far = lambda a, b, tol: a is not None and b is not None and abs(a - b) > tol          # noqa: E731
    tol_a = max(POINT_TOL_A, POINT_TOL_REL * abs(want["current_arms"] or 0.0)) + 5e-4
    if (far(want["rpm"], rpm, POINT_TOL_RPM + 0.05) or far(want["gamma_deg"], gamma, POINT_TOL_DEG + 5e-4)
            or (amps and all(far(want["current_arms"], a, tol_a) for a in amps))):
        return {"current_arms": amps[0] if amps else None, "rpm": rpm, "gamma_deg": gamma}
    return None


def _coupled_row(kinds: Any, drive: str) -> Optional[Dict[str, Any]]:
    """The ledger's coupled row for this excitation: the row itself, or the sinusoid a PWM row keeps beside it."""
    from motor_ai_sim.duty_results import _entry_drive
    want = _COUPLED_DRIVE.get(drive)
    row = _dict(kinds).get("coupled")
    for r in (row, _dict(row).get("reference_sine")):
        if want and isinstance(r, dict) and _entry_drive(r) == want:
            return r
    return None


def _older_coils(slots: Any, holder: Any) -> bool:
    """Was this summary solved with the coils on the teeth between the wound ones (``geometry_2d.older_coils``)?"""
    from motor_ai_sim.simulation.geometry_2d import older_coils
    s = _dict(holder)
    return bool(s) and older_coils(slots, s.get("coil_placement"))


def _winding_card(card: Any) -> Any:
    """The slot conductor's card when it is not copper, else ``None``.  A catalogue render asks this for every duty, so copper is
    known by its name alone, and a card that the library lacks says nothing about the run (the solver refuses it by itself)."""
    if card is None or hasattr(card, "sigma"):
        return card
    from types import SimpleNamespace
    from motor_ai_sim.materials import get_conductor, is_copper_conductor
    if is_copper_conductor(SimpleNamespace(name=str(card))):
        return None
    try:
        return get_conductor(str(card))
    except (KeyError, ValueError, TypeError):
        return None


#: What a run must say about its winding: the card's name, the law and the fingerprint of the card's numbers.
_WINDING_MARK = ("winding_material", "winding_resistivity_model", "winding_resistivity_fingerprint")


def _material_changed(run: Dict[str, Any], card: Any) -> bool:
    """Old non-copper runs need a visible currency mark after material-aware losses."""
    card = _winding_card(card)
    if card is None:
        return False
    from motor_ai_sim.materials import winding_resistivity_stamp
    try:
        expected = winding_resistivity_stamp(card)
    except ValueError:
        return False
    summary = _dict(run.get("summary"))
    return any(summary.get(k) != expected[k] for k in _WINDING_MARK if k in expected)


def bench_ldq(duties: Any, slots: int = 0) -> Optional[Dict[str, Any]]:
    """The configuration's stored Ld/Lq probe without current (``summary.bench_ldq`` of its duties): ``{"duty", "block",
    "older_coils"}`` of the first duty solved with the coils where they stand today, else of the first that has a probe."""
    found = None
    for d in duties or []:
        summ = _dict(_dict(d).get("summary"))
        blk = _dict(summ.get("bench_ldq"))
        if _num(blk.get("Ld_mH")) and _num(blk.get("Lq_mH")):
            row = {"duty": _dict(d).get("name"), "block": blk, "older_coils": _older_coils(slots, summ)}
            if not row["older_coils"]:
                return row
            found = found or row
    return found


def closed_motor(node: Any, die: str = "", cfg: str = "") -> bool:
    """Do the stored thermal maps of this configuration (``node`` = ``duty_results.get(die, cfg)``) say that the ends of the motor are
    shut to the room?  ``False`` without a map that says so, and for an archived configuration, which is never recomputed."""
    shut = False
    for kinds in _dict(node).values():
        c = _dict(_dict(_dict(kinds).get("thermal")).get("cooling"))
        if _dict(c.get("end_windings")).get("mode") == "housed":
            if _dict(c.get("end_faces")).get("mode") not in (None, "off"):
                return False
            shut = True
    if shut and die and cfg:
        from motor_ai_sim import config_archive
        return config_archive.state(die, cfg) != config_archive.ARCHIVED
    return shut


def before_inside_air(row: Any, closed: bool) -> bool:
    """Is ``row``, a stored coupled answer, one of a closed motor from before the heat path through its inside air
    (``bearing_holder.inside_air``)?  A newer one names the path (``duty_results.compact_coupled``); at standstill there is none."""
    r = _dict(row)
    return bool(closed and r and "inside_air" not in r and _num(_dict(r.get("point")).get("rpm")) != 0.0)


def superseded(duty: Any, drive: str, kinds: Any, slots: int = 0, winding_card: Any = None,
               closed: bool = False) -> Optional[Dict[str, Any]]:
    """Why the saved run of ``duty`` for ``drive`` is not its latest answer, or ``None``.

    ``kinds`` is the duty's ledger node (``duty_results.get(die, cfg).get(duty)``).  ``{"reason": "newer_coupled",
    "coupled_at"}``: a coupled result of the same operating point was solved after the run.  ``{"reason": "other_point",
    "current_arms", "rpm", "gamma_deg"}``: the run was solved at that point and the duty states another one now.  ``{"reason":
    "before_coil_placement"}``: ``slots`` is a count whose coils stood on other teeth until 2026-12-26 and the run is from
    before (its summary has no ``coil_placement``); a coupled result from before is no newer answer to it.  ``{"reason":
    "before_gap_fix"}``: the run came from a coupled solve made before the air-gap heat-transfer correction.  ``{"reason":
    "before_inside_air"}``: it came from a coupled solve of a ``closed`` motor (:func:`closed_motor`) that does not name the heat
    path through its inside air."""
    duty = _dict(duty)
    run = _dict(duty.get("runs")).get(drive)
    if not isinstance(run, dict):
        return None
    if _material_changed(run, winding_card):
        return {"reason": "before_winding_material"}
    mine = when(run.get("computed_at")) or when(run.get("recorded_at"))
    row = _coupled_row(kinds, drive)
    if row is not None and mine is not None:
        at = when(row.get("computed_at"))
        if (at is not None and at > mine and _same_point(duty, run, row)
                and not _older_coils(slots, row.get("em"))
                and not _material_changed({"summary": row.get("em")}, winding_card)):
            return {"reason": "newer_coupled", "coupled_at": row.get("computed_at")}
    if _older_coils(slots, run.get("summary")):
        return {"reason": "before_coil_placement"}
    elsewhere = other_point(duty, run)
    if elsewhere:
        return {"reason": "other_point", **elsewhere}
    solved = when(run.get("computed_at"))
    if run.get("coupled") and solved is not None and solved < when(GAP_FIX_AT):
        return {"reason": "before_gap_fix"}
    if run.get("coupled") and before_inside_air({**run, "point": {"rpm": _first(_dict(run.get("summary")).get("rpm"), duty.get("rpm"))}},
                                                closed):
        return {"reason": "before_inside_air"}
    return None


def _first(*values: Any) -> Any:
    return next((v for v in values if v is not None), None)


def view(duty: Any, drive: str, kinds: Any, slots: int = 0, winding_card: Any = None, closed: bool = False) -> Dict[str, Any]:
    """The keys a served run row adds: ``superseded`` when it is, ``solver`` when the run's solver version is known (a run saved
    before the stamp existed has none: unknown, and it stays so)."""
    run = _dict(_dict(_dict(duty).get("runs")).get(drive))
    sup = superseded(duty, drive, kinds, slots, winding_card, closed)
    return {**({"superseded": sup} if sup else {}),
            **({"solver": dict(run["solver"])} if isinstance(run.get("solver"), dict) and run["solver"] else {})}


def stamp(die: str, cfg: str, duty: str, *sources: Any) -> Dict[str, Any]:
    """What a NEW run record says about its solve: ``computed_at`` (the first of ``sources``, payload or summary, that states
    it), ``solver`` and ``coupled`` taken from the ledger row the SAME solve filed.  The version of the server that saves is not
    the version that solved, so without such a row the solver stays unknown.  Never raises."""
    at = next((str(s["computed_at"]) for s in sources if isinstance(s, dict) and s.get("computed_at")), None)
    if at is None:
        return {}
    out: Dict[str, Any] = {"computed_at": at}
    try:
        from motor_ai_sim import duty_results as _dr
        kinds = _dr.get(die, cfg).get(duty) or {}
        for kind in ("coupled", "coupled_limit", "em_run"):
            row = kinds.get(kind)
            if isinstance(row, dict) and str(row.get("computed_at")) == at:
                if isinstance(row.get("solver"), dict) and row["solver"]:
                    out.setdefault("solver", dict(row["solver"]))
                if kind != "em_run":
                    out["coupled"] = True
                    if row.get("inside_air"):
                        out["inside_air"] = str(row["inside_air"])
    except Exception:                                       # noqa: BLE001 - a stamp never fails a save
        pass
    return out


def of_duty(die: str, cfg: str, duty: str) -> List[Dict[str, Any]]:
    """Every saved run of one stored duty that is not its latest answer: ``[{drive, recorded_at, reason, ...}]``.  ``[]`` when there is
    none, or when the duty cannot be read (this accompanies an answer, it never fails one)."""
    try:
        from motor_ai_sim import duty_results as _dr
        from motor_ai_sim.routes import family as _fam
        doc = _fam._load_yaml(_fam._cfg_file(die, cfg), "configuration")
        entry = next((d for d in (doc.get("duties") or []) if isinstance(d, dict) and str(d.get("name")) == str(duty)), None)
        card = (((entry or {}).get("materials") or {}).get("slot") or (doc.get("materials") or {}).get("slot")
                or (_fam._die_doc_for_sig(die).get("materials") or {}).get("slot"))
        node = _dr.get(die, cfg)
        return rows(entry, node.get(str(duty)), _fam._slots_of(_fam._die_doc_for_sig(die), doc), card, closed_motor(node, die, cfg))
    except Exception:                                       # noqa: BLE001
        return []


def rows(entry: Any, kinds: Any, slots: int = 0, winding_card: Any = None, closed: bool = False) -> List[Dict[str, Any]]:
    """:func:`of_duty` over a duty entry and a ledger node already in hand."""
    out = []
    for drive, run in _dict(_dict(entry).get("runs")).items():
        sup = superseded(entry, drive, kinds, slots, winding_card, closed)
        if sup:
            out.append({"drive": drive, "recorded_at": run.get("recorded_at"), **sup})
    return out
