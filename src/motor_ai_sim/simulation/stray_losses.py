"""Losses in metal the 2-D mesh does not contain (2026-12-24).

The transient solves the currents of the copper, the magnets, the shaft and the
retaining sleeve.  Two aluminium parts of a built motor are not in it:

* a TUBE (or housing) pressed on the back of the stator.  The yoke's outer
  surface carries a tangential field, the tube is a conductor on that surface;
* STATIONARY METAL beside the rotor's end faces: a cover, a seal holder, a
  bearing plate.  The poles of a spoke rotor are open at the ends, their field
  reaches out axially and turns past the metal.

Neither may read as zero.  Without the part's dimensions the answer is
``status = "not computed"`` with the reason, and beside it what an aluminium
part WOULD take, so a reader sees whether the question matters.  With the
dimensions it is an ESTIMATE from the solved field (formulas below), its own
line in the loss table, never folded into another one.

Checks (physics review 2026-12-23/24): the end field against the application's
own 3-D field of a 200 mm 24s20p rotor, 3 to 25 mm in front of the end face; the
tube against a conducting ring in the 2-D transient of the same motor.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

MU0 = 4e-7 * math.pi

#: Structural aluminium at a housing's working temperature [S/m]: 6061 at 80 C.
SIGMA_AL_WALL = 2.1e7

NOT_COMPUTED = "not computed"
ESTIMATED = "estimate"


def _number(x: Any) -> Optional[float]:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _short(x: float) -> float:
    return float("%.3g" % x)


# ── 1. the tube on the stator ────────────────────────────────────────────────

def wall_resistance(f_hz: float, sigma: float, wall_m: Optional[float] = None,
                    outside_reactance: float = math.inf) -> float:
    """Re(Z) [ohm] of a conducting wall that sees a tangential field H on one face.

    The loss per area is 0.5 Re(Z) |H|^2 (peak H).  ``wall_m`` None = thicker
    than its skin depth: Re(Z) = 1 / (sigma delta).  A finite wall is the
    transmission line Z = eta (Za + eta T) / (eta + Za T), T = tanh(gamma t),
    eta = gamma / sigma, gamma = (1 + j) / delta, closed by the air behind it,
    Za = j ``outside_reactance`` (infinite: no field behind the wall, its current
    carries all of H).  The air is lossless, so Re(Z) is the wall's.  A wall
    thinner than the skin depth takes MORE than a thick one.
    """
    f = float(f_hz); s = float(sigma)
    if f <= 0.0 or s <= 0.0:
        return 0.0
    delta = math.sqrt(1.0 / (math.pi * f * MU0 * s))
    if wall_m is None:
        return 1.0 / (s * delta)
    t = float(wall_m)
    if t <= 0.0:
        return 0.0
    g = (1.0 + 1.0j) / delta
    eta = g / s
    x = g * t
    T = 1.0 + 0.0j if x.real > 30.0 else np.tanh(x)
    if math.isinf(outside_reactance):
        return float((eta / T).real)
    za = 1j * float(outside_reactance)
    return float((eta * (za + eta * T) / (eta + za * T)).real)


def _harmonics(X: np.ndarray) -> np.ndarray:
    """Peak amplitude of each harmonic 1..n/2 of the columns of ``X`` (frames first)."""
    n = X.shape[0]
    C = np.abs(np.fft.rfft(X, axis=0)) / n
    A = 2.0 * C
    if n % 2 == 0:
        A[-1] = C[-1]
    return A[1:]


def yoke_back_field(hist_x: Sequence, hist_y: Sequence, tri_xy: np.ndarray,
                    bh_curve: Sequence, *, stator_outside: bool = True) -> Dict[str, Any]:
    """Tangential field strength on the back of the yoke, from the iron's B(t).

    ``hist_x/hist_y`` - B of the stator iron elements, one row per frame of a
    CLOSED window; ``tri_xy`` - their triangles, (2, 3, n) in metres;
    ``bh_curve`` - the (H, B) pairs the solve used.  The tangential H is
    continuous from the iron into whatever lies behind it, and it is the yoke's
    own magnetising need: a conductor behind the yoke does not change it.

    Returns per element with an edge on the back circle: ``H`` (harmonics x
    elements, peak A/m), ``len_m`` (its edge), and ``radius_m``.
    """
    P = np.asarray(tri_xy, float)
    if not P.size:
        raise ValueError("no stator iron in the run")
    r = np.hypot(P[0], P[1])                              # (3, n)
    R = float(r.max() if stator_outside else r.min())
    on = np.abs(r - R) < 1e-4 * R
    sel = np.flatnonzero(on.sum(axis=0) == 2)
    if not sel.size:
        raise ValueError("no iron element has an edge on the back circle")
    X = np.asarray(hist_x, float)[:, sel]; Y = np.asarray(hist_y, float)[:, sel]
    bh = np.asarray(bh_curve, float)
    B = np.hypot(X, Y)
    H = np.interp(B, bh[:, 1], bh[:, 0]) + np.maximum(B - bh[-1, 1], 0.0) / MU0
    q = P[:, :, sel]; m = on[:, sel]
    c = q.mean(axis=1); rc = np.hypot(c[0], c[1])
    Ht = np.where(B > 1e-9, H / np.maximum(B, 1e-9), 0.0) * (-X * c[1] + Y * c[0]) / rc
    ends = np.stack([q[:, np.flatnonzero(m[:, i]), i] for i in range(sel.size)], axis=2)
    length = np.hypot(ends[0, 0] - ends[0, 1], ends[1, 0] - ends[1, 1])
    return {"H": _harmonics(Ht), "len_m": length, "radius_m": R}


#: walls the "not computed" answer is illustrated with [mm]; None = thicker than the skin depth
TUBE_WALLS_MM = (2.0, 5.0, None)


def stator_tube_loss(field: Mapping[str, Any], *, f_elec_hz: float, pole_pairs: int,
                     stack_length_m: float, n_periods: float = 1.0,
                     tube: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """Eddy loss of a conducting tube on the back of the yoke.

    ``tube`` = {"wall_mm": .., "sigma": S/m (default structural aluminium, warm)}.
    The whole circumference is taken at the mean of the contact edges: the
    magnetising need of the iron around an outer notch acts on the tube over the
    notch's mouth as well.  The closing of the currents at the tube's ends is not
    in the number.
    """
    w = np.asarray(field["len_m"], float); w = w / w.sum()
    H2 = (np.asarray(field["H"], float) ** 2) @ w         # per harmonic
    f = (np.arange(H2.size) + 1) * float(f_elec_hz) / max(float(n_periods), 1.0)
    R = float(field["radius_m"])
    area = 2.0 * math.pi * R * float(stack_length_m)
    # a field that turns with the rotor has h p wavelengths at h f: the air
    # behind the wall is the same reactance at every harmonic
    x_air = 2.0 * math.pi * float(f_elec_hz) * MU0 * R / max(int(pole_pairs), 1)

    def watts(sigma: float, wall: Optional[float]) -> float:
        return area * 0.5 * float(sum(h2 * wall_resistance(fi, sigma, wall, x_air)
                                      for h2, fi in zip(H2, f) if h2 > 0.0))

    out: Dict[str, Any] = {
        "status": NOT_COMPUTED, "W": None,
        "if_aluminium_W": {("thick" if q is None else "%g mm" % q):
                           _short(watts(SIGMA_AL_WALL, None if q is None else q * 1e-3))
                           for q in TUBE_WALLS_MM},
        "H_tangential_rms_A_per_m": round(math.sqrt(0.5 * float(H2.sum())), 1),
        "model": "0.5 Re(Z) |H_t|^2 on the back of the yoke, every harmonic, H_t from the solved field"}
    if tube is None:
        out["reason"] = "no tube or housing on the stator is described (wall thickness)"
        return out
    wall = _number(tube.get("wall_mm"))
    if wall is None or wall <= 0.0:
        out["reason"] = "the wall of the tube, %r mm, is not a positive number" % (tube.get("wall_mm"),)
        return out
    sigma = _number(tube.get("sigma")) or SIGMA_AL_WALL
    out.update(status=ESTIMATED, W=round(watts(sigma, wall * 1e-3), 3), wall_mm=wall, sigma_S_per_m=sigma,
               skin_depth_mm=round(1e3 * math.sqrt(1.0 / (math.pi * float(f_elec_hz) * MU0 * sigma)), 3))
    return out


# ── 2. stationary metal beside the rotor's end faces ─────────────────────────

#: harmonics of the pole pattern carried by the end field (the 5th adds under 0.1 % beyond 3 mm)
_POLE_HARMONICS = (1, 3)
#: distances the "not computed" answer is illustrated at [mm]
END_GAPS_MM = (5.0, 10.0, 15.0, 20.0)


def _share_below(x: np.ndarray, r3: np.ndarray) -> np.ndarray:
    """Share of each triangle's area below the radii ``x``; ``r3`` its corner radii, (3, n), ascending."""
    a, b, c = r3
    x = np.asarray(x, float)[:, None]
    lo = (x - a) ** 2 / np.maximum((b - a) * (c - a), 1e-30)
    hi = 1.0 - (c - x) ** 2 / np.maximum((c - a) * (c - b), 1e-30)
    return np.where(x <= a, 0.0, np.where(x >= c, 1.0, np.where(x < b, lo, hi)))


def spoke_poles(*, bx: np.ndarray, by: np.ndarray, hcx: np.ndarray, hcy: np.ndarray, mu_r: float,
                areas: np.ndarray, tri_xy: np.ndarray, pole_pairs: int, n_sectors: int,
                r_rotor_m: float, r_bore_m: float, n_bins: int = 12) -> Dict[str, Any]:
    """Pole potential and pole shape of a rotor with magnets BETWEEN iron poles.

    ``bx/by`` - B of the magnet elements (mean over the frames), ``hcx/hcy`` -
    their source Br/(mu0 mu_r) as solved (temperature and damage included),
    ``tri_xy`` - their triangles, (2, 3, n) in metres, of one of ``n_sectors``.
    A magnet of tangential thickness h holds H h between its two poles; half of it
    is the potential of a pole.  ``ValueError`` when the magnets are not tangential.
    """
    hc = np.hypot(hcx, hcy)
    P = np.asarray(tri_xy, float); c = P.mean(axis=1); rc = np.hypot(c[0], c[1])
    A = np.asarray(areas, float)
    tang = np.abs(-hcx * c[1] + hcy * c[0]) / np.maximum(rc * hc, 1e-30)
    if not A.size or float(np.sum(tang * A) / np.sum(A)) < 0.9:
        raise ValueError("only for rotors with magnets between iron poles (spoke)")
    H = hc - (np.asarray(bx) * hcx + np.asarray(by) * hcy) / np.maximum(hc, 1e-30) / (MU0 * float(mu_r))
    rv = np.sort(np.hypot(P[0], P[1]), axis=0)
    edges = np.linspace(rv.min(), rv.max(), int(n_bins) + 1)
    wt = np.diff(_share_below(edges, rv), axis=0) * A     # area of each triangle in each ring
    wb = wt.sum(axis=1)
    hb = (wt @ H) / np.maximum(wb, 1e-30)
    rm = 0.5 * (edges[1:] + edges[:-1])
    fill = np.clip(wb * int(n_sectors) / (math.pi * (edges[1:] ** 2 - edges[:-1] ** 2)), 0.0, 1.0)
    V = 0.5 * hb * fill * math.pi * rm / int(pole_pairs)
    return {"pole_pairs": int(pole_pairs), "r_m": rm, "fill": fill,
            "potential_A": float(np.sum(V * wb) / np.sum(wb)),
            "r_rotor_m": float(r_rotor_m), "r_bore_m": float(r_bore_m)}


def end_face_spectrum(poles: Mapping[str, Any], z_min_m: float) -> List[Tuple]:
    """Radial spectrum of the potential on the rotor's end plane, per ampere.

    On the end plane the poles are at +V and -V, the potential runs linearly
    across the magnets between them and across the air gap to the stator's zero,
    and falls like r^n below the magnets.  In the free space in front of the
    plane each angular order n = m p is a sum of J_n(k r) exp(-k z) (Laplace), so
    B_z = mu0 V k F(k) with F(k) the integral of c_n(r) J_n(k r) r dr.  Returns
    [(m, k, dk, F)].
    """
    from scipy.special import jv
    p = int(poles["pole_pairs"])
    ro, rb = float(poles["r_rotor_m"]), float(poles["r_bore_m"])
    rm, fl = np.asarray(poles["r_m"], float), np.asarray(poles["fill"], float)
    ri = float(rm[0])
    r = np.linspace(ri * 0.05 ** (1.0 / p), max(rb, ro * 1.001), 121)
    dr = np.full(r.size, r[1] - r[0]); dr[0] *= 0.5; dr[-1] *= 0.5
    ramp = np.clip((r[-1] - r) / max(r[-1] - ro, 1e-9), 0.0, 1.0)
    fill = np.interp(r, rm, fl)
    out = []
    for m in _POLE_HARMONICS:
        n = m * p
        c = 4.0 / (math.pi * m) * np.sinc(0.5 * m * fill) * ramp * np.minimum(r / ri, 1.0) ** n
        kmax = 2.5 * n / ri + 8.0 / max(float(z_min_m), 1e-4)
        k = np.linspace(0.0, kmax, int(min(max(kmax * r[-1] / 0.8, 200), 4000)))[1:]
        F = np.concatenate([jv(n, np.outer(q, r)) @ (c * r * dr)
                            for q in np.array_split(k, max(1, k.size // 500))])
        out.append((m, k, float(k[1] - k[0]), F))
    return out


def end_face_loss_W(spectrum: Sequence, *, potential_A: float, f_elec_hz: float,
                    gap_m: float, sigma: float) -> float:
    """Loss in ONE thick stationary wall ``gap_m`` in front of the turning end face.

    A travelling wave on a conducting half space: of the B_z it would find there
    without the wall, 2 k / (k + gamma) is left on its surface, gamma = sqrt(k^2 +
    j w mu0 sigma), and the loss per area is 0.5 sigma (w / k)^2 |B_z|^2 / (2 Re
    gamma).  What the wall throws back is thrown back again by the iron poles
    (constant potential): the factor 1 / (1 + rho exp(-2 k g)), rho = (gamma - k)
    / (gamma + k).  Summed over the spectrum (Parseval).
    """
    total = 0.0
    for m, k, dk, F in spectrum:
        w = 2.0 * math.pi * float(f_elec_hz) * m
        gam = np.sqrt(k ** 2 + 1j * w * MU0 * float(sigma))
        q = 0.5 * float(sigma) * w ** 2 * np.abs(2.0 / (k + gam)) ** 2 / (2.0 * gam.real)
        a = np.exp(-k * float(gap_m)) / np.abs(1.0 + (gam - k) / (gam + k) * np.exp(-2.0 * k * float(gap_m)))
        total += 2.0 * math.pi * float(np.sum(k * q * (MU0 * float(potential_A) * k * F * a) ** 2) * dk)
    return total


def end_metal_loss(poles: Optional[Mapping[str, Any]], *, f_elec_hz: float,
                   metal: Optional[Mapping[str, Any]] = None, why_not: str = "") -> Dict[str, Any]:
    """Loss in stationary metal beside the rotor's ends.

    ``poles`` - :func:`spoke_poles`, or None with ``why_not``.  ``metal`` =
    {"gap_mm": distance from the rotor's end face to the nearest stationary
    conductor - one number for both ends or [one end, other end], None in the
    list = no metal there; "sigma": S/m (default structural aluminium, warm)}.
    The distance has no default: the loss falls by a factor of e every r / (2 p),
    3.6 mm on the 200 mm 20-pole rotor.
    """
    out: Dict[str, Any] = {
        "status": NOT_COMPUTED, "W": None,
        "model": "field of the rotor's poles in the free space in front of the end face on a thick conducting "
                 "wall, its reaction included"}
    if poles is None:
        out["reason"] = why_not or "no rotor poles"
        return out
    raw = (metal or {}).get("gap_mm")
    pair = [raw, raw] if not isinstance(raw, (list, tuple)) else (list(raw) + [None, None])[:2]
    gaps = [None if q is None else _number(q) for q in pair]
    bad = [q for q, g in zip(pair, gaps) if q is not None and (g is None or g <= 0.0)]
    given = [] if bad else [g for g in gaps if g is not None]
    V = float(poles["potential_A"])
    spec = end_face_spectrum(poles, min(given + list(END_GAPS_MM)) * 1e-3)

    def one(gap_mm: float, s: float) -> float:
        return end_face_loss_W(spec, potential_A=V, f_elec_hz=f_elec_hz, gap_m=gap_mm * 1e-3, sigma=s)

    out["if_aluminium_on_both_ends_W"] = {"%g mm" % q: _short(2.0 * one(q, SIGMA_AL_WALL)) for q in END_GAPS_MM}
    out["pole_potential_A"] = round(V, 1)
    if bad:
        out["reason"] = "the distance %r mm is not a positive number" % (bad[0],)
    elif not given:
        out["reason"] = "the distance from the rotor's end face to the nearest stationary metal is not given"
    else:
        sigma = _number((metal or {}).get("sigma")) or SIGMA_AL_WALL
        w = [0.0 if g is None else one(g, sigma) for g in gaps]
        out.update(status=ESTIMATED, W=round(sum(w), 3), W_per_end=[round(q, 3) for q in w],
                   gap_mm=gaps, sigma_S_per_m=sigma)
    return out


# ── 3. both, from one solved window ──────────────────────────────────────────

#: frames below which the window carries no usable harmonics (a static field, a two-step check)
MIN_FRAMES = 12


def losses_outside_the_mesh(*, iron_x: Sequence, iron_y: Sequence, iron_tri: np.ndarray, iron_bh: Sequence,
                            magnet_x: Sequence, magnet_y: Sequence, magnet_tri: np.ndarray,
                            magnet_hcx: np.ndarray, magnet_hcy: np.ndarray, magnet_areas: np.ndarray,
                            magnet_mu_r: float, r_rotor_m: float, r_bore_m: float,
                            f_elec_hz: float, pole_pairs: int, n_sectors: int, stack_length_m: float,
                            n_periods: float = 1.0, stator_tube: Optional[Mapping[str, Any]] = None,
                            end_metal: Optional[Mapping[str, Any]] = None) -> Dict[str, Dict[str, Any]]:
    """``{"stator_tube": .., "end_metal": ..}`` from the frames of a solved window.

    Both blocks are always there.  A case the formulas do not cover says so in
    its ``reason``; nothing here can stop a run.
    """
    none = {"status": NOT_COMPUTED, "W": None}
    few = len(iron_x) < MIN_FRAMES
    if few or float(f_elec_hz) <= 0.0:
        why = ("%d rotor positions carry no harmonics" % len(iron_x)) if few else "the rotor stands still"
        return {"stator_tube": dict(none, reason=why), "end_metal": dict(none, reason=why)}
    try:
        tube = stator_tube_loss(yoke_back_field(iron_x, iron_y, iron_tri, iron_bh), f_elec_hz=f_elec_hz,
                                pole_pairs=pole_pairs, stack_length_m=stack_length_m, n_periods=n_periods,
                                tube=stator_tube)
    except Exception as e:                                # noqa: BLE001 - said in the result
        tube = dict(none, reason=str(e) or type(e).__name__)
    try:
        if not len(magnet_x):
            raise ValueError("the rotor has no magnets")
        poles = spoke_poles(bx=np.mean(np.asarray(magnet_x, float), axis=0),
                            by=np.mean(np.asarray(magnet_y, float), axis=0), hcx=magnet_hcx, hcy=magnet_hcy,
                            mu_r=magnet_mu_r, areas=magnet_areas, tri_xy=magnet_tri, pole_pairs=pole_pairs,
                            n_sectors=n_sectors, r_rotor_m=r_rotor_m, r_bore_m=r_bore_m)
        end = end_metal_loss(poles, f_elec_hz=f_elec_hz, metal=end_metal)
    except Exception as e:                                # noqa: BLE001 - said in the result
        end = dict(none, reason=str(e) or type(e).__name__)
    return {"stator_tube": tube, "end_metal": end}
