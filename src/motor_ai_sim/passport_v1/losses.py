"""The loss trajectory (spec §4) and the analytic mechanical losses (§5.6).

The loss grid is a control TRAJECTORY, not a general loss map [P10]: every
point stores its actual (i_d, i_q, T, magnet state) and the operating angle
it was solved at (MTPA below base speed, fixed-current field weakening above,
at the trajectory bus).  Interpolation [G11]: per loss group, between the two
neighbouring speed points of a current row, P = a·n^k with k fitted on those
two points (a local interpolant, never a law through FW, never extrapolated
past the grid's speed range); linear in I between the current rows; DC copper
is not interpolated (analytic I²·R(T) of the solved winding).
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

#: Loss groups interpolated separately (all W).  P_cu_dc is analytic.
GROUPS = ("P_cu_ac_W", "P_fe_stator_W", "P_fe_rotor_W", "P_mag_W", "P_shaft_W",
          "P_sleeve_W")
BALANCE_CONTEXT_FIELDS = ("shaft_convention", "torque_method", "eddy_coupled",
                          "rotor_eddy_solved", "op_mode", "shaft_k3d")
LEGACY_BALANCE_BASIS = "legacy_passport_v1"


def _pow_interp(n: float, na: float, Pa: float, nb: float, Pb: float) -> Tuple[float, Optional[float]]:
    """P(n) between (na, Pa) and (nb, Pb) by P = a·n^k (positive-bounded);
    linear when either end is not positive (a noise-level group)."""
    if Pa > 0 and Pb > 0 and na > 0 and nb > 0 and na != nb:
        k = math.log(Pb / Pa) / math.log(nb / na)
        return Pa * (n / na) ** k, k
    t = (n - na) / (nb - na) if nb != na else 0.0
    return max(0.0, Pa + t * (Pb - Pa)), None


def interp_row(n: float, row: Sequence[Mapping[str, Any]], group: str) -> Tuple[Optional[float], Any]:
    """One current row (points sorted by rpm): the group at speed n."""
    pts = sorted([p for p in row if p.get(group) is not None], key=lambda p: p["rpm"])
    if not pts:
        return None, "no points"
    if n < pts[0]["rpm"] - 1e-9 or n > pts[-1]["rpm"] + 1e-9:
        return None, "outside the row's speed range (never extrapolated)"
    for a, b in zip(pts[:-1], pts[1:]):
        if a["rpm"] - 1e-9 <= n <= b["rpm"] + 1e-9:
            v, k = _pow_interp(n, a["rpm"], float(a[group]), b["rpm"], float(b[group]))
            return v, {"k": k, "between_rpm": [a["rpm"], b["rpm"]]}
    if len(pts) == 1 and abs(n - pts[0]["rpm"]) < 1e-9:
        return float(pts[0][group]), {"k": None}
    return None, "no bracketing pair"


def interp_loss(n: float, I: float, rows: Mapping[float, Sequence[Mapping[str, Any]]],
                R_dc_hot: float) -> Dict[str, Any]:
    """Every group at (n, I): power law in n on each bracketing current row,
    linear in I between the rows.  DC copper analytic: 3·I²·R (star phase)."""
    Is = sorted(rows)
    out: Dict[str, Any] = {"n": n, "I": I, "groups": {}, "notes": []}
    all_points = [p for row in rows.values() for p in row]
    bases = {p.get("shaft_convention") for p in all_points}
    new_basis = None
    if len(bases) > 1:
        out["notes"].append("incompatible loss-balance bases in grid — refused")
        out["P_total_W"] = None
        return out
    if bases and next(iter(bases)) is not None:
        from motor_ai_sim.shaft_convention import SHAFT_CONVENTION
        new_basis = next(iter(bases))
        if new_basis != SHAFT_CONVENTION:
            out["notes"].append("unsupported loss-balance basis — refused")
            out["P_total_W"] = None
            return out
    tol = 1e-6 * max(abs(Is[-1]), 1.0)       # row keys are rounded to 1e-6 A
    if I < Is[0] - tol or I > Is[-1] + tol:
        out["notes"].append("current outside the grid rows — refused")
        out["P_total_W"] = None
        return out
    lo = max(x for x in Is if x <= I + tol)
    hi = min(x for x in Is if x >= I - tol)
    if hi < lo:
        hi = lo
    if new_basis:
        support = list(rows[lo]) + ([] if hi == lo else list(rows[hi]))
        for key in BALANCE_CONTEXT_FIELDS[1:]:
            vals = {p.get(key) for p in support}
            if len(vals) != 1:
                out["notes"].append(f"incompatible {key} in interpolation bracket — refused")
                out["P_total_W"] = None
                return out
        meta = support[0]
        if (not meta.get("torque_method") or meta.get("eddy_coupled") is None
                or meta.get("rotor_eddy_solved") is None or meta.get("op_mode") is None
                or any("shaft_k3d" not in p for p in support)):
            out["notes"].append("incomplete shaft-balance context in interpolation bracket — refused")
            out["P_total_W"] = None
            return out
        if meta.get("eddy_coupled") and any(p.get("P_cu_ac_solve_W") is None for p in support):
            out["notes"].append("missing solved copper AC in interpolation bracket — refused")
            out["P_total_W"] = None
            return out
        if meta.get("eddy_coupled"):
            def _context_value(row_i):
                v, why = interp_row(n, rows[row_i], "P_cu_ac_solve_W")
                if v is None:
                    return None, why
                return float(v), None
            va, why_a = _context_value(lo)
            vb, why_b = _context_value(hi)
            if va is None or vb is None:
                out["notes"].append("P_cu_ac_solve_W: " + str(why_a if va is None else why_b))
                out["P_total_W"] = None
                return out
            pcu_ac_solved = va if hi == lo else va + (I - lo) / (hi - lo) * (vb - va)
        else:
            pcu_ac_solved = 0.0
        out["balance_context"] = {
            "shaft_convention": new_basis,
            "torque_method": meta.get("torque_method"),
            "eddy_coupled": bool(meta.get("eddy_coupled")),
            "rotor_eddy_solved": bool(meta.get("rotor_eddy_solved")),
            "op_mode": meta.get("op_mode"),
            "shaft_k3d": meta.get("shaft_k3d"),
            "P_cu_ac_solve_W": pcu_ac_solved,
        }
    tot = 3.0 * I * I * R_dc_hot
    out["groups"]["P_cu_dc_W"] = tot
    for g in GROUPS:
        va, ia = interp_row(n, rows[lo], g)
        vb, ib = interp_row(n, rows[hi], g)
        if va is None or vb is None:
            out["groups"][g] = None
            out["notes"].append(f"{g}: {ia if va is None else ib}")
            continue
        v = va if hi == lo else va + (I - lo) / (hi - lo) * (vb - va)
        out["groups"][g] = v
        tot += v
    out["P_total_W"] = (None if any(out["groups"][g] is None for g in GROUPS) else tot)
    return out


def mech_losses(*, rpm: float, bearings: Mapping[str, Any], geometry: Mapping[str, Any],
                temp_c: Optional[float]) -> Dict[str, Any]:
    """Bearings (SKF frictional moment) + windage (Couette gap + two faces),
    analytic (mech_losses.machine_mech_losses, the solver card's own model)."""
    from motor_ai_sim import mech_losses as ML
    a = dict(bearings)
    r = ML.machine_mech_losses(rpm=float(rpm), assignment=a, geometry=dict(geometry),
                               temp_c=temp_c, resolve_machine=False)
    if r is None:
        return {"P_W": None, "note": "no bearings named — mechanical loss UNKNOWN (never 0)"}
    blk = ML.summary_block(r)
    Pb = sum(float(b.get("P_W") or 0.0) for b in blk.get("bearings") or [])
    Pw = float((blk.get("windage") or {}).get("P_W") or 0.0)
    return {"P_W": Pb + Pw, "P_bearings_W": Pb, "P_windage_W": Pw,
            "bearing_temp_c": r.get("bearing_temp_c"),
            "bearing_temp_source": r.get("bearing_temp_source"),
            "speed_limit_rpm": min([float(b.get("limit_rpm")) for b in blk.get("bearings") or []
                                    if b.get("limit_rpm")] or [float("nan")]),
            "summary": blk}


def efficiency_shaft(T_em: float, rpm: float, P_loss_em: float, P_mech: float,
                     *, balance_context: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """Shaft coupling efficiency, dispatching old points to their old arithmetic.

    Marked new points use the shared shaft convention's loss placement, balance,
    and coupling-power functions. Unmarked historical passport points retain the
    original passport formula and carry an explicit legacy basis label.
    """
    from motor_ai_sim.shaft_convention import (SHAFT_CONVENTION, balance_of,
                                               coupling_power, drag)

    ctx = dict(balance_context or {})
    basis = ctx.get("shaft_convention")
    if basis is None or basis == LEGACY_BALANCE_BASIS:
        return _legacy_efficiency_shaft(T_em, rpm, P_loss_em, P_mech)
    if basis != SHAFT_CONVENTION:
        return {"basis": str(basis), "P_airgap_W": None, "P_in_W": None,
                "P_shaft_W": None, "P_coupling_W": None, "P_elec_W": None,
                "eta_shaft": None, "note": "unsupported loss-balance basis"}
    if (not ctx.get("torque_method") or ctx.get("eddy_coupled") is None
            or ctx.get("rotor_eddy_solved") is None or ctx.get("op_mode") is None
            or "shaft_k3d" not in ctx):
        return {"basis": SHAFT_CONVENTION, "P_airgap_W": None, "P_in_W": None,
                "P_shaft_W": None, "P_coupling_W": None, "P_elec_W": None,
                "eta_shaft": None, "note": "incomplete shaft-balance context"}
    if bool(ctx.get("eddy_coupled")) and ctx.get("P_cu_ac_solve_W") is None:
        return {"basis": SHAFT_CONVENTION, "P_airgap_W": None, "P_in_W": None,
                "P_shaft_W": None, "P_coupling_W": None, "P_elec_W": None,
                "eta_shaft": None, "note": "missing solved copper AC for marked point"}
    expected_mode = "generator" if float(T_em) < 0.0 else "motor"
    if ctx.get("op_mode") not in (None, expected_mode):
        return {"basis": SHAFT_CONVENTION, "P_airgap_W": None, "P_in_W": None,
                "P_shaft_W": None, "P_coupling_W": None, "P_elec_W": None,
                "eta_shaft": None, "note": "torque sign conflicts with interpolated mode"}

    p_fe = float(ctx.get("P_fe_W") or 0.0)
    p_mag = float(ctx.get("P_mag_W") or 0.0)
    p_shaft = float(ctx.get("P_shaft_W") or 0.0)
    p_sleeve = float(ctx.get("P_sleeve_W") or 0.0)
    eddy_coupled = bool(ctx.get("eddy_coupled"))
    dr = drag(
        torque_method=ctx.get("torque_method"),
        eddy_coupled=eddy_coupled,
        rotor_eddy_coupled=bool(ctx.get("rotor_eddy_solved")),
        p_fe=p_fe, p_mag=p_mag, p_shaft=p_shaft, p_sleeve=p_sleeve,
        p_cu_ac_solved=float(ctx.get("P_cu_ac_solve_W") or 0.0),
    )
    b = balance_of(dr, t_field_nm=float(T_em), rpm=float(rpm),
                   k=ctx.get("shaft_k3d"), p_loss_w=float(P_loss_em))
    summary = {
        "shaft_convention": SHAFT_CONVENTION,
        "op_mode": b["op_mode"], "P_mech_W": b["P_mech_W"],
        "P_mech_extra_W": float(P_mech or 0.0),
        "P_loss_total_W": float(P_loss_em),
    }
    p_coupling = coupling_power(summary)
    p_elec = float(b["P_elec_W"])
    if b["op_mode"] == "generator":
        eta = (p_elec / p_coupling) if (p_elec > 0.0 and p_coupling and p_coupling > 0.0) else 0.0
        p_in = p_coupling
        p_out = p_elec
    else:
        eta = (p_coupling / p_elec) if (p_coupling and p_coupling > 0.0 and p_elec > 1.0) else 0.0
        p_in = p_elec
        p_out = p_coupling
    return {
        "basis": SHAFT_CONVENTION,
        "shaft_convention": SHAFT_CONVENTION,
        "op_mode": b["op_mode"], "P_airgap_W": b["P_gap_W"],
        "P_gap_W": b["P_gap_W"], "P_mech_pre_coupling_W": b["P_mech_W"],
        "P_coupling_W": p_coupling, "P_elec_W": p_elec,
        "P_in_W": p_in, "P_out_W": p_out, "P_shaft_W": p_coupling,
        "eta_shaft": eta,
    }


def _legacy_efficiency_shaft(T_em: float, rpm: float, P_loss_em: float,
                             P_mech: float) -> Dict[str, Any]:
    """Passport-v1 historical arithmetic; preserve stored unmarked results."""
    w = 2.0 * math.pi * float(rpm) / 60.0
    P_air = float(T_em) * w
    P_in = P_air + float(P_loss_em)
    P_sh = P_air - float(P_mech)
    return {"P_airgap_W": P_air, "P_in_W": P_in, "P_shaft_W": P_sh,
            "eta_shaft": (P_sh / P_in) if P_in > 0 else None,
            "basis": LEGACY_BALANCE_BASIS}
