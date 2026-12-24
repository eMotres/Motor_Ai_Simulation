"""Which 3-D factor a TORQUE-proportional number carries — one rule, one place.

Owner 2026-09-30 (refining #90): «если были старые расчёты 3D — применяй пока
их» — wherever a machine has an existing 3-D result, use it for now, for the
torque AND for Kt / Km, so that torque and Kt stay consistent:

1. a MEASURED torque factor k_T (Stage B / Stage D co-energy virtual work) of
   this geometry — or, flagged ``inherited``, of an earlier geometry of the
   same machine at the same stack length;
2. otherwise the LINKED-FLUX factor k_link: the flux the coils link in 3-D
   divided by the 2-D one (see below), labelled "3-D, linked flux";
3. otherwise the mean GAP FIELD inside the stack, labelled "3-D, flux factor"
   (named, because it reads low, see below);
4. otherwise nothing: plain 2-D.

KV, ψ_PM, the voltages and Kt, the NO-LOAD torque constant formed from KV
(``kv_kt``: Kt = 11.695 / KV, owner 2026-11-05), take the same flux factor:
k_link, else the gap field.  Torque at a load point, T / I at that load ("Kt at
load"), Km and Km per mass are torque-proportional and carry the torque factor
above.

WHY THE LINKED FLUX (physics review 2026-12-23, owner 2026-12-24 «Надо все
исправить»).  Until then the gap field stood for the linkage: the axial mean of
the gap fundamental INSIDE the stack over the 2-D one.  The flux that leaves the
magnets beyond the stack end still enters the teeth from their end faces and is
linked by the coils; the mean inside the stack does not see it, so torque, EMF
and voltage of a short motor read 1 to 4 % low - the voltage on the unsafe side.
The linkage psi(L) of a sheet grows linearly with the stack once the two ends no
longer see each other, psi(L) = a (L - d), so

    k_link(L) = psi(L) / (a L) = 1 - d / L

with ONE length d per sheet, the ``link_end_length_mm`` of a Stage A passport
or of a record in ``config/end3d_linkage.json``.  No 2-D model enters (the slope
a is the long-stack value of the same 3-D mesh).

In a block that went through :func:`enrich` the applied scalar stays under the
key every reader multiplies with, ``k_flux``, and ``k_flux_applied`` names what
it is: "k_link", "k_flux" (gap field) or "k_flux_self".  The gap factor stays
beside it as ``k_flux_gap``.  A STORED block is never rewritten.

Every reader applies a stored factor only inside :data:`FACTOR_BAND`
(:func:`accepted_factor`): both sides of 1 are physical, so a factor above 1 is
applied, never dropped.  A value outside the band is refused AND logged.

The measured k_T records live in the repository's config (they are research
results, not per-workspace state): ``config/end_effect_3d.json`` →
``stage_b.torque.k_T`` (Ø40, 12 mm, 0.97947) and ``config/stage_d_kt.json`` →
``k_T`` (Ø150, 35 mm, 0.99245).  A passport entry may also carry ``k_T``
itself; that wins.
"""
from __future__ import annotations

import json
import logging
import math
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

log = logging.getLogger(__name__)

def _data_file(name: str, base: Optional[Path] = None) -> Path:
    """A data file this repository ships: ``<app>/config/`` in a checkout, ``<app>/config-seed/`` in the deployed image, which
    has no ``config/`` (the rule of ``propeller.seeded_config_path``).  A path fixed to ``config/`` reads fine in every test
    and finds nothing on the server: no error, the factor is simply absent."""
    from motor_ai_sim.propeller import seeded_config_path
    return seeded_config_path(name, base=base)


#: Short labels (one per printed value) and the one-clause explanations.
BASIS_MEASURED = "3-D"
BASIS_LINK = "3-D, linked flux"
BASIS_FLUX = "3-D, flux factor"
BASIS_2D = "2-D"

#: ``k_flux_applied`` of a block whose applied scalar is the factor of the flux LINKED BY THE COILS (the other two values
#: are ``end3d_verdict.BASIS_K_FLUX`` and ``BASIS_SELF``, both the gap field)
APPLIED_LINK = "k_link"
#: ``k_flux_vs_L_method`` of a per-length table formed from the end length of the linkage, k(L) = 1 - d / L
K_FLUX_VS_L_LINKAGE = "linkage"


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


#: The open band a stored 3-D / end-effect factor (k_flux, k_T, k_3d) is applied in.  BOTH SIDES OF 1 ARE PHYSICAL: a
#: short stack loses gap flux to fringing (k < 1); flux linked beyond the stack, or a factor calibrated on a bench EMF
#: that reads above the model (a 40 mm-stack test motor: +8.5 %), puts it above 1.  Readers used to keep k <= 1.0 only
#: and silently printed the uncorrected number for such a factor (EMF audit 2026-11-07).  Outside this band, or not
#: finite, the number is not a correction but a broken record: it is refused, and the refusal is logged.
FACTOR_BAND = (0.5, 1.5)


def accepted_factor(k: Any, what: str = "3-D factor") -> Optional[float]:
    """``k`` as a float when it is a finite number inside :data:`FACTOR_BAND` (open), else ``None``.

    ``None`` in = no factor, quietly ``None`` out (the normal state of a machine without a 3-D result).  Anything else
    that is refused - outside the band, NaN / inf, not a number - is logged as a warning naming ``what``, so a dropped
    factor is never silent."""
    if k is None:
        return None
    f = _num(k)
    lo, hi = FACTOR_BAND
    if f is None or not math.isfinite(f) or not (lo < f < hi):
        log.warning("end3d_factors: %s = %r is outside (%g, %g) or not a number; not applied", what, k, lo, hi)
        return None
    return f


def _records() -> List[Dict[str, Any]]:
    """Every measured k_T this repository holds, as
    ``{fingerprint, k_T, slots, poles, od_mm, stack_mm, source}``."""
    out: List[Dict[str, Any]] = []
    try:
        d = json.loads(_data_file("end_effect_3d.json").read_text(encoding="utf-8"))
        k = _num(((d.get("stage_b") or {}).get("torque") or {}).get("k_T"))
        m = d.get("machine") or {}
        if k:
            out.append({"fingerprint": str(d.get("geometry_fingerprint") or ""),
                        "k_T": k, "slots": m.get("num_slots"),
                        "poles": m.get("num_poles"), "od_mm": m.get("stator_od_mm"),
                        "stack_mm": m.get("stack_mm"),
                        "source": "Stage B co-energy virtual work "
                                  "(config/end_effect_3d.json)"})
    except Exception:          # noqa: BLE001 — no record is a normal state
        log.debug("end3d_factors: end_effect_3d.json unreadable", exc_info=True)
    try:
        d = json.loads(_data_file("stage_d_kt.json").read_text(encoding="utf-8"))
        k = _num(d.get("k_T"))
        m = d.get("machine") or {}
        if k:
            out.append({"fingerprint": str(d.get("geometry_fingerprint") or ""),
                        "k_T": k, "slots": m.get("num_slots"),
                        "poles": m.get("num_poles"), "od_mm": m.get("stator_od_mm"),
                        "stack_mm": m.get("stack_mm"),
                        "source": "Stage D co-energy virtual work "
                                  "(config/stage_d_kt.json)"})
    except Exception:          # noqa: BLE001
        log.debug("end3d_factors: stage_d_kt.json unreadable", exc_info=True)
    return out


def _equivalent_prints(fp: str, geo: Optional[Dict[str, Any]] = None) -> list:
    """``fp`` plus the prints known (or resolvable from ``geo`` / the machine loaded now) for the same machine."""
    try:
        from motor_ai_sim.geo_fingerprint import accepted
        return accepted(fp, geo) or [fp]
    except Exception:                                             # noqa: BLE001 - no resolver: the literal print only
        return [fp]


def measured_k_T(fingerprint: Optional[str], geo: Optional[Dict[str, Any]] = None,
                 stack_mm: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """The measured k_T for this geometry: exact fingerprint first; else one
    measured on an earlier geometry of the SAME machine (slots, poles, OD
    within 0.5 mm) at the SAME stack length (within 5 %), flagged inherited.
    None when neither exists.

    ``stack_mm`` (the length the factor is wanted at): an exact-fingerprint record measured at another stack length
    (more than 5 % off, or unrecorded) is NOT returned - the torque factor of a 40 mm stack is not that of a 200 mm
    one; the same-machine rule below then looks for a record at this length."""
    recs = _records()
    fp = str(fingerprint or "")
    # the exact match: a record under the LITERAL print wins (the answer of the build before); only when none exists, a
    # record under an equivalent print of the same machine (canonical <-> legacy49, geo_fingerprint), in the order
    # ``accepted`` gives (deterministic), each tier in file order
    def _ok_len(r) -> bool:
        if not stack_mm:
            return True
        try:
            return abs(float(r["stack_mm"]) - float(stack_mm)) <= 0.05 * float(stack_mm)
        except (TypeError, ValueError, KeyError):
            return False
    if fp:
        for tier in ([fp], None):
            want = tier if tier is not None else [f for f in _equivalent_prints(fp, geo) if f != fp]
            for f in want:
                for r in recs:
                    if r["fingerprint"] == f and _ok_len(r):
                        return {"k_T": r["k_T"], "source": r["source"], "inherited": False}
    g = geo or {}
    try:
        ns = int(g.get("num_seg") or 0)
        slots = int(g.get("num_slots") or 0) or ns * int(g.get("num_slots_per_segment") or 0)
        poles = int(g.get("num_poles") or 0) or ns * int(g.get("num_poles_per_segment") or 0)
        od = float(g.get("stator_diameter") or 0.0) or 2.0 * float(
            g.get("stator_outer_radius") or 0.0)
        # the length the factor is wanted at (the argument) wins over the geometry's own; a geometry without
        # motor_length still matches by the argument
        L = float(stack_mm or 0.0) or float(g.get("motor_length") or 0.0)
    except (TypeError, ValueError):
        return None
    if not (slots and poles and od and L):
        return None
    for r in recs:
        try:
            if (int(r["slots"]) == slots and int(r["poles"]) == poles
                    and abs(float(r["od_mm"]) - od) <= 0.5
                    and abs(float(r["stack_mm"]) - L) <= 0.05 * L):
                return {"k_T": r["k_T"], "source": r["source"], "inherited": True,
                        "inherited_note": (
                            "measured on an earlier geometry of this machine "
                            "(%ss/%sp OD %g, %g mm stack) — used until it is "
                            "re-measured" % (r["slots"], r["poles"],
                                             float(r["od_mm"]),
                                             float(r["stack_mm"])))}
        except (TypeError, ValueError, KeyError):
            continue
    return None


def _linkage_file() -> Path:
    return _data_file("end3d_linkage.json")


_LINK_CACHE: Dict[str, Any] = {"key": None, "records": []}

#: the keys that tell two sheets of one size and pole count apart (a record belongs to ONE sheet; another sheet of the
#: same slots, poles and OD borrows it, flagged)
_SHEET_KEYS = ("stator_inner_radius", "air_gap", "magnet_height", "tooth_width", "rotor_house_height")


def _linkage_records() -> List[Dict[str, Any]]:
    """The end lengths of the coils' linkage this repository holds (``config/end3d_linkage.json``): research results of the
    application's own 3-D solver, like the k_T records, not per-workspace state."""
    f = _linkage_file()
    try:
        st = f.stat()
        key = (str(f), st.st_mtime_ns, st.st_size)
        if _LINK_CACHE["key"] != key:
            recs = []
            for r in (json.loads(f.read_text(encoding="utf-8")).get("records") or []):
                d = _num((r or {}).get("end_length_mm")) if isinstance(r, dict) else None
                if d is not None and math.isfinite(d):
                    recs.append({**r, "end_length_mm": d})
            _LINK_CACHE.update(key=key, records=recs)
        return list(_LINK_CACHE["records"])
    except Exception:                                             # noqa: BLE001 - no record is a normal state
        log.debug("end3d_factors: end3d_linkage.json unreadable", exc_info=True)
        return []


def _machine_of(geo: Optional[Dict[str, Any]], end3d: Optional[Dict[str, Any]] = None) -> Optional[Tuple[int, int, float]]:
    """``(slots, poles, OD mm)`` of a geometry, else of the block's own machine text ("24s/20p OD 200")."""
    g = geo if isinstance(geo, dict) else {}
    try:
        ns = int(g.get("num_seg") or 0)
        slots = ns * int(g.get("num_slots_per_segment") or 0) or int(g.get("num_slots") or 0)
        poles = ns * int(g.get("num_poles_per_segment") or 0) or int(g.get("num_poles") or 0)
        od = float(g.get("stator_diameter") or 0.0) or 2.0 * float(g.get("stator_outer_radius") or 0.0)
    except (TypeError, ValueError):
        slots = poles = 0
        od = 0.0
    if slots and poles and od:
        return slots, poles, od
    txt = (end3d or {}).get("machine") if isinstance(end3d, dict) else None
    m = re.match(r"\s*(\d+)s/(\d+)p OD ([0-9.]+)", txt) if isinstance(txt, str) else None
    return (int(m.group(1)), int(m.group(2)), float(m.group(3))) if m else None


def _stack_of(geo: Optional[Dict[str, Any]], end3d: Optional[Dict[str, Any]] = None) -> Optional[float]:
    """The stack length [mm] a factor is wanted at: the length a lent block was asked for, else the geometry's, else the
    block's own."""
    e = end3d if isinstance(end3d, dict) else {}
    g = geo if isinstance(geo, dict) else {}
    for v in ((e.get("inherited_for_stack_mm") if e.get("inherited") else None), g.get("motor_length"), e.get("stack_mm")):
        f = _num(v)
        if f is not None and math.isfinite(f) and f > 0:
            return f
    return None


def linkage_end_length(geo: Optional[Dict[str, Any]] = None, end3d: Optional[Dict[str, Any]] = None
                       ) -> Optional[Dict[str, Any]]:
    """``{"end_length_mm", "source", "stacks_mm", "inherited", "note"}`` of the coils' linkage of this machine, or None.

    1. the length its own Stage A passport measured (``link_end_length_mm``, with the block's ``linkage`` check);
    2. a record of ``config/end3d_linkage.json`` for the same slots, poles and OD (0.5 mm); of several the one whose sheet
       matches (:data:`_SHEET_KEYS`), a record of another sheet of that size is lent and says so."""
    e = end3d if isinstance(end3d, dict) else {}
    own = _num(e.get("link_end_length_mm"))
    if own is not None and math.isfinite(own):
        lk = e.get("linkage") if isinstance(e.get("linkage"), dict) else {}
        return {"end_length_mm": own, "source": "Stage A, flux linked by the coils",
                "stacks_mm": list(lk.get("rows_mm") or []),
                "inherited": bool(e.get("inherited") or e.get("link_inherited")), "note": e.get("link_note")}
    who = _machine_of(geo, e)
    if who is None:
        return None
    slots, poles, od = who
    g = geo if isinstance(geo, dict) else {}
    best = None
    for r in _linkage_records():
        m = r.get("machine") or {}
        try:
            if not (int(m["num_slots"]) == slots and int(m["num_poles"]) == poles
                    and abs(float(m["stator_od_mm"]) - od) <= 0.5):
                continue
        except (KeyError, TypeError, ValueError):
            continue
        sheet = r.get("sheet") or {}
        pairs = [(_num(sheet.get(q)), _num(g.get(q))) for q in _SHEET_KEYS]
        known = [(a, b) for a, b in pairs if a is not None and b is not None]
        same = bool(known) and all(abs(a - b) <= max(0.02, 0.01 * abs(a)) for a, b in known)
        if best is None or (same and not best[0]):
            best = (same, r)
    if best is None:
        return None
    same, r = best
    return {"end_length_mm": r["end_length_mm"], "source": str(r.get("source") or "config/end3d_linkage.json"),
            "stacks_mm": [q.get("stack_mm") for q in (r.get("rows") or []) if isinstance(q, dict)],
            "inherited": not same,
            "note": (None if same else
                     "the end length was computed on another sheet of this size and pole count (%ds/%dp OD %g)"
                     % (slots, poles, od))}


def k_link(end_length_mm: Any, stack_mm: Any) -> Optional[float]:
    """The linked-flux factor 1 - d / L of a stack, inside :data:`FACTOR_BAND` (else None)."""
    d, L = _num(end_length_mm), _num(stack_mm)
    if d is None or L is None or not (math.isfinite(d) and math.isfinite(L) and L > 0):
        return None
    return accepted_factor(1.0 - d / L, "k_link")


def is_linked(end3d: Optional[Dict[str, Any]]) -> bool:
    """True when the applied flux factor of the block is that of the flux linked by the coils."""
    return isinstance(end3d, dict) and str(end3d.get("k_flux_applied") or "") == APPLIED_LINK


def factor_name(end3d: Optional[Dict[str, Any]]) -> str:
    """What the applied flux factor of this block IS, in the words a page or an export prints beside the number."""
    e = end3d if isinstance(end3d, dict) else {}
    if accepted_factor(e.get("k_flux"), "k_flux") is None:
        return "none (2-D)"
    return "flux linked by the coils" if is_linked(e) else "mean gap field inside the stack (linked flux not computed)"


def with_linkage(end3d: Optional[Dict[str, Any]], geo: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """The block with the linked-flux factor as its applied scalar when the machine's end length is known, else unchanged.

    ``k_flux`` = 1 - d / L at the stack the block stands for, ``k_flux_applied`` = "k_link", the former scalar as
    ``k_flux_gap`` and the per-length table on the same basis (:data:`K_FLUX_VS_L_LINKAGE`; the measured gap rows stay as
    ``k_flux_vs_L_raw``), so the scalar and the table never disagree.  Idempotent; a new dict, the input is not changed."""
    if not isinstance(end3d, dict) or is_linked(end3d):
        return end3d
    d = linkage_end_length(geo, end3d)
    L = _stack_of(geo, end3d)
    k = k_link(d["end_length_mm"], L) if d else None
    if k is None:
        return end3d
    out = dict(end3d)
    gap = _num(out.get("k_flux"))
    if gap is not None:
        out["k_flux_gap"] = gap
    raw = out.get("k_flux_vs_L") if isinstance(out.get("k_flux_vs_L"), dict) else {}
    lens = [q for q in (_num(a) for a in raw) if q is not None and math.isfinite(q) and q > 0]
    rows = {}
    for q in sorted(set(lens) | {float(L)}):
        kq = k_link(d["end_length_mm"], q)
        if kq is not None:
            rows["%g" % q] = round(kq, 5)
    if raw and not out.get("k_flux_vs_L_raw"):
        out["k_flux_vs_L_raw"] = raw
    out.update(k_flux=k, k_link=k, k_flux_applied=APPLIED_LINK, link_end_length_mm=float(d["end_length_mm"]),
               link_source=d["source"], link_stack_mm=float(L), link_inherited=bool(d["inherited"]),
               k_flux_vs_L=rows, k_flux_vs_L_method=K_FLUX_VS_L_LINKAGE)
    if d.get("note"):
        out["link_note"] = d["note"]
    # the 2-D check of the run speaks about the GAP factor; the linkage does not use the 2-D model at all
    if out.get("k_flux_status"):
        out["k_flux_gap_status"] = out.pop("k_flux_status")
    return out


def linkage_block(geo: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """A 3-D block for a machine WITHOUT a gap-field passport but with a record of its linkage, or None."""
    who = _machine_of(geo)
    L = _stack_of(geo)
    if who is None or L is None:
        return None
    out = with_linkage({"machine": "%ds/%dp OD %g" % who, "stack_mm": L, "k_flux_self": None,
                        "fidelity": "linked flux only (config/end3d_linkage.json)"}, geo)
    return out if is_linked(out) else None


def linked_passport(outer: Any) -> Any:
    """A stored motor passport (what Configure and the datasheet's calculator rescale: ``{slots, poles, geo, passport}``) with
    its ``end3d`` block on the linked flux, when the end length of that machine is known.  A copy; the stored card is not
    touched, and a passport without a 3-D block stays 2-D."""
    inner = outer.get("passport") if isinstance(outer, dict) else None
    e = inner.get("end3d") if isinstance(inner, dict) else None
    if not isinstance(e, dict) or is_linked(e):
        return outer
    try:
        geo = {"num_slots": int(outer.get("slots") or 0), "num_poles": int(outer.get("poles") or 0),
               "stator_diameter": 2.0 * float((outer.get("geo") or {}).get("statorOR_mm") or 0.0),
               "motor_length": inner.get("L0_mm")}
    except (TypeError, ValueError):
        return outer
    e2 = with_linkage(e, geo)
    return outer if e2 is e else {**outer, "passport": {**inner, "end3d": e2}}


def torque_factor(end3d: Optional[Dict[str, Any]]) -> Tuple[Optional[float], str]:
    """``(k, basis)`` for torque, Kt, Km, Km per mass and every torque- or
    power-derived number of a run whose ``end3d`` block is given."""
    e = end3d if isinstance(end3d, dict) else {}
    k = _num(e.get("k_T"))
    if k is None:
        k = _num(e.get("k_torque")) if e.get("torque_basis") == BASIS_MEASURED else None
    k = accepted_factor(k, "k_T")
    if k is not None:
        return k, BASIS_MEASURED
    kf = accepted_factor(e.get("k_flux"), "k_flux")
    if kf is not None:
        return kf, (BASIS_LINK if is_linked(e) else BASIS_FLUX)
    return None, BASIS_2D


def basis_note(k: Optional[float], basis: str) -> str:
    """The one clause a report row / the tooltip carries."""
    if basis == BASIS_MEASURED and k:
        return "3-D corrected with the measured torque factor k_T = %.4f" % k
    if basis == BASIS_LINK and k:
        return "3-D with the flux linked by the coils, k_link = %.4f" % k
    if basis == BASIS_FLUX and k:
        return ("3-D with the flux factor k_flux = %.4f (k_T not measured)" % k)
    return "2-D — no 3-D result for this geometry"


def enrich(end3d: Optional[Dict[str, Any]], fingerprint: Optional[str],
           geo: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """The passport block with the linked-flux factor as its applied scalar when the machine's end length is known
    (:func:`with_linkage`), plus the torque factor fields: ``k_T`` (+ source / inherited) when one was measured, and
    ``k_torque`` / ``torque_basis`` always.  None stays None."""
    if not isinstance(end3d, dict):
        return end3d
    out = dict(with_linkage(end3d, geo))
    if _num(out.get("k_T")) is None:
        # a passport inherited from an earlier geometry looks its k_T up
        # under that geometry's fingerprint first - but only a k_T measured at THIS stack length (5 %) may ride with
        # it; a passport lent on the length curve (another length) carries k_flux only
        want = _num(out.get("inherited_for_stack_mm")) if out.get("inherited") else None
        m = measured_k_T(out.get("inherited_from") or fingerprint, geo, stack_mm=want)
        if m is None and out.get("inherited_from"):
            m = measured_k_T(fingerprint, geo, stack_mm=want)
        if m and out.get("inherited") and not m.get("inherited"):
            m = {**m, "inherited": True,
                 "inherited_note": "measured on an earlier geometry of this machine at this stack length - used until it is re-measured"}
        if m:
            out["k_T"] = m["k_T"]
            out["k_T_source"] = m["source"]
            if m.get("inherited"):
                out["k_T_inherited"] = True
                out["k_T_note"] = m.get("inherited_note")
    k, basis = torque_factor(out)
    out["k_torque"] = k
    out["torque_basis"] = basis
    return out


#: ``k_flux_vs_L_method`` values whose per-length rows are right (``simulation.static3d.end_effect.K_FLUX_VS_L_*``).
#: A table with more than one row and without one of these was written before the 2026-11-24 fix: every row but the
#: reference one used the REFERENCE length's 3-D mid-plane / 2-D ratio, so k_flux(L) came out nearly flat in L.
#: "self_applied": the rows are k_flux_self, stored when the scalar applied is k_flux_self (end3d_verdict.applied_table)
#: "linkage": the rows are 1 - d / L, the factor of the flux linked by the coils (:func:`with_linkage`)
K_FLUX_VS_L_METHODS_OK = frozenset({"own_mid_ratio", "self_no_2d", "self_applied", K_FLUX_VS_L_LINKAGE})
#: The one short flag a reader shows for such a table (EN; the web carries its own EN + zh-CN string).
STALE_KL_FLAG = "k(L) computed before 2026-11-24: recompute"


def k_flux_table(end3d: Optional[Dict[str, Any]]) -> Tuple[Dict[float, float], bool]:
    """``(table, stale)``: the per-length table ``{stack_mm: k_flux}`` a reader may interpolate, and whether a stored
    table was refused as stale.

    - a table whose ``k_flux_vs_L_method`` is in :data:`K_FLUX_VS_L_METHODS_OK`, or one with a single row (that row is
      the passport's own length = its scalar ``k_flux``), is returned as it is, ``stale = False``;
    - a multi-row table without the marker (or with an unknown one) is stale: only its REFERENCE row is kept,
      ``({L_ref: k_flux}, True)`` - that row was always right and equals the scalar ``k_flux``.  The reference length is
      the entry's ``stack_mm`` when recorded, else the one row whose value is the scalar (the stores round it to 5
      decimals); when neither identifies it the answer is ``({}, True)``.  The reader then uses the scalar at every
      length and shows :data:`STALE_KL_FLAG`.  Marked and unmarked rows are never mixed: the marker is the table's.

    Rows that are not finite numbers are dropped (as every reader did)."""
    e = end3d if isinstance(end3d, dict) else {}
    raw = e.get("k_flux_vs_L")
    rows: Dict[float, float] = {}
    if isinstance(raw, dict):
        for a, b in raw.items():
            x, y = _num(a), _num(b)
            if x is not None and y is not None and math.isfinite(x) and math.isfinite(y):
                rows[x] = y
    if len(rows) <= 1:
        return rows, False
    if str(e.get("k_flux_vs_L_method") or "") in K_FLUX_VS_L_METHODS_OK:
        return rows, False
    k = _num(e.get("k_flux"))
    if k is None or not math.isfinite(k):
        return {}, True
    own = _num(e.get("stack_mm"))
    if own is not None and own > 0:
        return {own: k}, True
    ref = [x for x, y in rows.items() if abs(y - k) <= 5e-6]
    return ({ref[0]: k} if len(ref) == 1 else {}), True
