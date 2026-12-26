# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""Three-dimensional field of a machine with real coils: scalar potential plus a source field that lives on the mesh edges.

The unknown is one number per node.  ``H = T0 - grad(omega)``, where ``curl T0`` is the current of the coils, and ``div B = 0`` is what is solved.
Two choices make this accurate in iron and cheap:

* **T0 is an EDGE field, given by its exact line integrals along the mesh edges** (:mod:`coil_source`).  Its curl is a discrete current
  whose flux through every face of the mesh is the exact current through that face: it closes exactly, and an element without copper carries
  none.  In iron ``T0`` is therefore exactly the gradient of a function the potential can represent, and the small ``H`` of the iron is not the
  difference of two large, differently discretised fields (the classical failure of scalar potentials with currents).
* **Everything comes from one convex function**, the co-energy ``W'(omega) = integral w'(T0 - grad omega) dV``.  Its minimum is the solution, its
  second derivative is the Newton matrix (symmetric, positive), a line search on it cannot fail, and its derivative with respect to a coil
  current is that coil's flux linkage.

Sheet iron is the exact mixture of steel and insulation, not a table of permeabilities: ``H`` along the sheet is the same in both, ``B`` across is
the same in both (:class:`SheetIron`).  With the flux in the sheet plane it is the 2-D solver's curve, point by point.

Units: SI.
"""
from __future__ import annotations

import copy
import math
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

from .prism import GW, GZ, PHI, TRI_L, TRI_W, Direct, Multilevel, NotPositive, PrismSpace, _line_p2, _tri_p2, pcg

MU0 = 4e-7 * math.pi

__all__ = ["Linear", "SheetIron", "EdgeField", "OmegaModel", "OmegaSolution"]


def _straight_fit() -> np.ndarray:
    """``(6 corners, 18 points)``: the straight-line fit through the points of a prism, read at its corners (three below, the same three above); it keeps the mean."""
    w = (GW[:, None] * TRI_W[None, :]).ravel()
    A = np.einsum("cg,eq->cegq", np.stack([1.0 - GZ, GZ]), TRI_L.T).reshape(6, 18).T
    return np.linalg.solve(A.T @ (w[:, None] * A), A.T * w)


_FIT = _straight_fit()


# ── materials ────────────────────────────────────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Linear:
    """``B = mu0 mu_r H + Br``; ``mu_rz`` along the shaft where it differs."""

    mu_r: float = 1.0
    Br: Tuple[float, float, float] = (0.0, 0.0, 0.0)
    mu_rz: Optional[float] = None


class SheetIron:
    """Steel sheets with insulation between them, filled to ``kf`` along the shaft; ``kf = 1`` is solid steel.

    ``curve`` = ``(H, B)`` pairs of the STACK in its plane, ``B = kf B_steel(H) + (1 - kf) mu0 H``, as the 2-D solver carries it, straight between
    its points and with slope ``mu0`` above the last one.  The law is the co-energy density of the mixture,

        w'(H) = kf w'_steel(H_t, s) + (1 - kf) mu0/2 (H_t^2 + u^2),    kf s + (1 - kf) u = H_z,

    with the split of ``H_z`` between steel (``s``) and insulation (``u``) that makes ``B_z`` the same in both.

    ``corner``: the corners of the table are rounded by parabolas that reach this fraction of the shorter neighbouring interval (0 = the bare
    polygon, 0.5 = at most).  The curve stays between the polygon and its chords; Newton's method then sees a slope without jumps."""

    def __init__(self, curve: Sequence[Tuple[float, float]], kf: float = 1.0, corner: float = 0.0):
        h = np.array([q[0] for q in curve], float)
        b = np.array([q[1] for q in curve], float)
        if h[0] > 0.0 or b[0] > 0.0:
            h, b = np.r_[0.0, h], np.r_[0.0, b]
        self.kf = float(kf)
        if not 0.0 < self.kf <= 1.0:
            raise ValueError("the fill factor must lie in (0, 1]")
        b = (b - (1.0 - self.kf) * MU0 * h) / self.kf
        keep = np.r_[True, np.diff(h) > 0.0]
        h, b = h[keep], b[keep]
        s = np.r_[np.diff(b) / np.diff(h), MU0]
        if np.any(s <= 0.0):
            raise ValueError("the magnetisation curve must rise")
        self.points = (h, b)
        # pieces b + s d + c d^2 / 2 from their left end
        x, y, k, c = [0.0], [0.0], [s[0]], [0.0]
        gap = np.diff(h)
        for i in range(1, h.size):
            d = min(max(float(corner), 0.0), 0.5) * min(gap[i - 1], gap[i] if i < gap.size else np.inf)
            if d <= 0.0 or s[i] == s[i - 1]:
                x.append(h[i]); y.append(b[i]); k.append(s[i]); c.append(0.0)
                continue
            if h[i] - d - x[-1] > 1e-9 * h[i]:
                x.append(h[i] - d); y.append(b[i] - s[i - 1] * d); k.append(s[i - 1]); c.append((s[i] - s[i - 1]) / (2.0 * d))
            else:
                c[-1] = (s[i] - s[i - 1]) / (h[i] + d - x[-1])
            x.append(h[i] + d); y.append(b[i] + s[i] * d); k.append(s[i]); c.append(0.0)
        self.h, self.b, self.s, self.c = (np.array(q) for q in (x, y, k, c))
        g = np.diff(self.h)
        self.w = np.r_[0.0, np.cumsum(((self.c[:-1] * g / 6.0 + 0.5 * self.s[:-1]) * g + self.b[:-1]) * g)]

    def steel(self, a: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        """``B``, ``dB/dH`` and the co-energy density of the steel at ``|H| = a``."""
        i = np.searchsorted(self.h, a, side="right") - 1
        d, b, s, c = a - self.h[i], self.b[i], self.s[i], self.c[i]
        cd = c * d
        return b + (s + 0.5 * cd) * d, s + cd, self.w[i] + (b + (0.5 * s + cd / 6.0) * d) * d

    def steel_H(self, b: np.ndarray) -> np.ndarray:
        """``|H|`` of the steel at ``|B| = b``."""
        i = np.searchsorted(self.b, b, side="right") - 1
        d, s = b - self.b[i], self.s[i]
        return self.h[i] + 2.0 * d / (s + np.sqrt(np.maximum(s * s + 2.0 * self.c[i] * d, 0.0)))

    def _split(self, a2: np.ndarray, hz: np.ndarray) -> np.ndarray:
        """``H_z`` in the steel, from ``B_z`` steel = ``B_z`` insulation.

        The function rises everywhere, but over the steep part of the curve Newton's step can jump from one side of the solution to the other and
        back, each time only a little further in.  So a step that does not halve the miss is replaced by half the bracket."""
        kf, r = self.kf, (1.0 - self.kf) / MU0
        out, z, a2 = np.zeros(hz.size), np.abs(hz).ravel(), np.broadcast_to(a2, hz.shape).ravel()
        at = np.flatnonzero(z > 0.0)
        z, a2 = z[at], a2[at]
        a = np.maximum(np.sqrt(a2), 1e-9)
        s = z / (kf + r * self.steel(a)[0] / a)
        lo, hi, last = np.zeros_like(z), z / kf, np.full_like(z, np.inf)
        while at.size:
            m = np.maximum(np.sqrt(a2 + s * s), 1e-9)
            b, d, _w = self.steel(m)
            mu = b / m
            g = (kf + r * mu) * s - z
            hi, lo, miss = np.where(g > 0.0, s, hi), np.where(g > 0.0, lo, s), np.abs(g)
            more = (miss > 1e-12 * z + 1e-9) & (hi - lo > 4e-16 * hi)
            out[at[~more]] = s[~more]
            n = s - g / (kf + r * (mu + (d - mu) * (s / m) ** 2))
            s = np.where((n > lo) & (n < hi) & (miss <= 0.5 * last), n, 0.5 * (lo + hi))
            at, z, a2, lo, hi, last, s = (q[more] for q in (at, z, a2, lo, hi, miss, s))
        return np.copysign(out.reshape(hz.shape), hz)

    def evaluate(self, H: np.ndarray, tangent: bool = True) -> Tuple[np.ndarray, Optional[np.ndarray], np.ndarray]:
        """``B (3, ...)``, ``dB/dH (3, 3, ...)`` and ``w'`` for ``H (3, ...)``."""
        kf = self.kf
        a2 = H[0] ** 2 + H[1] ** 2
        s = H[2] if kf >= 1.0 else self._split(a2, H[2])
        m = np.maximum(np.sqrt(a2 + s * s), 1e-9)
        b, d, w = self.steel(m)
        mu = b / m
        mt = kf * mu + (1.0 - kf) * MU0
        u = H[2] if kf >= 1.0 else mu * s / MU0
        B = np.stack([mt * H[0], mt * H[1], mu * s])
        W = kf * w + (1.0 - kf) * 0.5 * MU0 * (a2 + u * u)
        if not tangent:
            return B, None, W
        return B, self._tangent((H[0] / m, H[1] / m, s / m), mu, d), W

    def invert(self, B: np.ndarray) -> np.ndarray:
        """``H`` with ``evaluate(H) = B``: in the plane the steel carries ``B_t / (kf + (1 - kf) mu0/mu_s)``, across it carries ``B_z`` itself."""
        kf, c = self.kf, (1.0 - self.kf) * MU0
        t2, bz = B[0] ** 2 + B[1] ** 2, B[2]
        share, nu = 1.0 / kf, None
        for _ in range(40):
            b = np.maximum(np.sqrt(t2 * share * share + bz * bz), 1e-12)
            new = self.steel_H(b) / b
            done = nu is not None and np.max(np.abs(new - nu) * MU0) < 1e-12
            nu = new
            if kf >= 1.0 or done:
                break
            share = 1.0 / (kf + c * nu)
        return np.stack([B[0] * share * nu, B[1] * share * nu, kf * bz * nu + (1.0 - kf) * bz / MU0])

    # ── the sheet metal inside the stack: h and b are the vectors in the steel itself ──
    def steel_pair(self, H: np.ndarray, B: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
        """``(h, b)`` in the steel when the stack carries ``(H, B)``, on the curve or not: along the sheets the insulation takes ``(1 - kf) mu0 H`` of
        the flux, across them ``(1 - kf) B / mu0`` of the field."""
        if self.kf >= 1.0:
            return H, B
        q = (1.0 - self.kf) / self.kf
        h, b = H.copy(), B / self.kf
        b[:2] -= q * MU0 * H[:2]
        b[2] = B[2]
        h[2] = H[2] / self.kf - q * B[2] / MU0
        return h, b

    def settle(self, h: np.ndarray, b: np.ndarray, line: Any = 0.0) -> np.ndarray:
        """The point of the curve for a pair ``(h, b)`` that misses it, along ``b + line mu0 h = const``: 0 keeps the flux density.  ``line``: one number, or
        one per point."""
        if isinstance(line, np.ndarray):
            q = line * MU0
            r = b + q * h
            a = np.sqrt(np.einsum("i...,i...->...", r, r))
            i, last = np.zeros(a.shape, np.int64), self.h.size - 1
            step = 1 << max(last.bit_length() - 1, 0)
            while step:                                                         # the last corner of the table that lies before the line
                j = np.minimum(i + step, last)
                i = np.where(self.b[j] + q * self.h[j] <= a, j, i)
                step >>= 1
            d, s = a - self.b[i] - q * self.h[i], self.s[i] + q
            return r * ((self.h[i] + 2.0 * d / (s + np.sqrt(np.maximum(s * s + 2.0 * self.c[i] * d, 0.0)))) / np.maximum(a, 1e-300))
        if line:
            r, k = b + line * MU0 * h, self.b + line * MU0 * self.h
        else:
            r, k = b, self.b
        a = np.sqrt(np.einsum("i...,i...->...", r, r))
        i = np.searchsorted(k, a, side="right") - 1
        d, s = a - k[i], self.s[i] + line * MU0
        return r * ((self.h[i] + 2.0 * d / (s + np.sqrt(np.maximum(s * s + 2.0 * self.c[i] * d, 0.0)))) / np.maximum(a, 1e-300))

    def mismatch(self, h: np.ndarray, b: np.ndarray) -> np.ndarray:
        """Energy density [J/m3 of stack] by which ``(h, b)`` misses the curve, ``w(b) + w'(h) - h.b``: zero on it, positive off it."""
        ah, ab = np.sqrt(np.einsum("i...,i...->...", h, h)), np.sqrt(np.einsum("i...,i...->...", b, b))
        x = self.steel_H(ab)
        return self.kf * (ab * x - self.steel(x)[2] + self.steel(ah)[2] - np.einsum("i...,i...->...", h, b))

    def miss(self, H: np.ndarray, B: np.ndarray, w: np.ndarray) -> Tuple[float, np.ndarray, np.ndarray]:
        """:meth:`mismatch` of the stack's ``(H, B)`` summed with the weights ``w``, and the two fields that belong to it on the curve: ``B`` at this ``H`` and
        ``H`` at this ``B``.  Its slopes are ``w (B_curve - B)`` over ``H`` and ``w (H_curve - H)`` over ``B``."""
        h, b = self.steel_pair(H, B)
        ah, ab = np.sqrt(np.einsum("i...,i...->...", h, h)), np.sqrt(np.einsum("i...,i...->...", b, b))
        x = self.steel_H(ab)
        bh, _d, wh = self.steel(ah)
        out = float(((ab * x - self.steel(x)[2] + wh - np.einsum("i...,i...->...", h, b)) * w).sum()) * self.kf
        Bc, Hc = h * (bh / np.maximum(ah, 1e-9)), b * (x / np.maximum(ab, 1e-12))
        if self.kf < 1.0:                                                       # the insulation takes over what the steel misses
            c, db, dh = 1.0 - self.kf, Bc - b, Hc - h
            Bc[:2], Bc[2] = B[:2] + self.kf * db[:2] - c * MU0 * dh[:2], B[2] + db[2]
            Hc[:2], Hc[2] = H[:2] + dh[:2], H[2] + self.kf * dh[2] - c / MU0 * db[2]
        return out, Bc, Hc

    def linearise(self, h: np.ndarray, secant: bool = False, tangent: bool = True) -> Tuple[np.ndarray, np.ndarray, Optional[np.ndarray]]:
        """``(H, B, D)`` of the stack where the steel holds ``h``: ``D = dB/dH``, or with ``secant`` the tensor with ``B = D H``; ``None`` without ``tangent``."""
        m = np.maximum(np.sqrt(np.einsum("i...,i...->...", h, h)), 1e-9)
        b, d, _w = self.steel(m)
        mu = b / m
        if secant:
            d = mu
        H, B = h.copy(), h * mu
        kf = self.kf
        if kf < 1.0:
            H[2] = kf * h[2] + (1.0 - kf) * B[2] / MU0
            B[:2] *= kf
            B[:2] += (1.0 - kf) * MU0 * h[:2]
        return H, B, self._tangent(h / m, mu, d) if tangent else None

    def _tangent(self, e, mu: np.ndarray, d: np.ndarray) -> np.ndarray:
        """``dB/dH`` of the stack from the steel's: ``mu`` across and ``d`` along the unit vector ``e`` of its field."""
        kf, k = self.kf, d - mu
        D = np.empty((3, 3) + mu.shape)
        if kf >= 1.0:
            for i in range(3):
                for j in range(i, 3):
                    D[i, j] = D[j, i] = k * e[i] * e[j] + (mu if i == j else 0.0)
            return D
        mt = kf * mu + (1.0 - kf) * MU0
        zz = mu + k * e[2] * e[2]
        den = 1.0 / (zz + MU0 * kf / (1.0 - kf))
        c = MU0 / (1.0 - kf)
        for i in range(2):
            for j in range(i, 2):
                D[i, j] = D[j, i] = kf * (k * e[i] * e[j] - k * k * e[2] * e[2] * e[i] * e[j] * den) + (mt if i == j else 0.0)
            D[i, 2] = D[2, i] = kf * k * e[i] * e[2] * c * den
        D[2, 2] = zz * c * den
        return D

    def mu_start(self) -> float:
        """Relative permeability in the sheet plane for the first, linear step: the largest secant of the curve."""
        h, b = self.points
        return float(np.max((self.kf * b[1:] / h[1:] + (1.0 - self.kf) * MU0)) / MU0)

    def start_tensor(self) -> np.ndarray:
        """``D`` of unsaturated iron ``(3, 3)``."""
        mur = self.mu_start()
        ms = (mur - (1.0 - self.kf)) / self.kf
        return np.diag([MU0 * mur, MU0 * mur, MU0 / (self.kf / ms + (1.0 - self.kf))])


# ── the source field ─────────────────────────────────────────────────────────────────────────────────────────────────

@dataclass
class EdgeField:
    """Lowest-order edge fields on the prisms, one per unit current: line integrals along the horizontal edges of every level,
    ``flat (J, levels, E)``, and along the vertical edges of every slab, ``up (J, slabs, V)`` (None = none).  Orientation: low to high vertex."""

    names: List[str]
    flat: np.ndarray
    up: Optional[np.ndarray] = None

    def triangles(self, space: PrismSpace) -> np.ndarray:
        """Triangles in which any of the fields is not zero."""
        e = np.any(self.flat != 0.0, axis=(0, 1))
        on = e[space.tri_edges].any(0)
        if self.up is not None:
            on |= np.any(self.up != 0.0, axis=(0, 1))[space.t].any(0)
        return np.flatnonzero(on)

    def at_points(self, space: PrismSpace, slabs: Sequence[int], tri: np.ndarray) -> np.ndarray:
        """``(J, 3, slabs, 3 z-points, 6 points, T)``."""
        k = np.asarray(slabs)
        dl = space.dlam[:, :, tri]
        W = np.stack([TRI_L[:, i][:, None, None] * dl[j][None] - TRI_L[:, j][:, None, None] * dl[i][None] for i, j in ((0, 1), (1, 2), (2, 0))])   # (3, 6, 2, T)
        W = W * space.edge_sign[:, None, None, tri]
        t = self.flat[:, :, space.tri_edges[:, tri]]                                                          # (J, levels, 3, T)
        lv = np.einsum("eqdT,JleT->JdlqT", W, t, optimize=True)
        out = np.zeros((len(self.names), 3, len(k), 3, 6, len(tri)))
        out[:, :2] = (lv[:, :, k][:, :, :, None] * (1.0 - GZ)[None, None, None, :, None, None] + lv[:, :, k + 1][:, :, :, None] * GZ[None, None, None, :, None, None])
        if self.up is not None:
            v = self.up[:, k][:, :, space.t[:, tri]] / space.h[k][None, :, None, None]                         # (J, slabs, 3, T)
            out[:, 2] = np.einsum("qi,JkiT->JkqT", TRI_L, v)[:, :, None]
        return out

    # the discrete current: flux of curl T0 through the faces, exact by Stokes
    def flux_through_triangles(self, space: PrismSpace) -> np.ndarray:
        """Current along ``z`` through every triangle of every level ``(J, levels, T)`` [A]."""
        return np.einsum("eT,JleT->JlT", space.edge_sign, self.flat[:, :, space.tri_edges])

    def flux_through_walls(self, space: PrismSpace) -> np.ndarray:
        """Current through the upright face over every edge of every slab ``(J, slabs, E)`` [A]; normal = (edge direction) x z."""
        q = self.flat[:, :-1] - self.flat[:, 1:]
        if self.up is not None:
            q = q + self.up[:, :, space.edges[1]] - self.up[:, :, space.edges[0]]
        return q


def _smallest(f, f0: float, f1: float, tries: int = 5) -> Tuple[float, float]:
    """Minimum of a convex function on (0, 1] from its values at both ends: golden section, a few steps; ``(where, value)``."""
    r = 0.6180339887498949
    lo, hi, best = 0.0, 1.0, (1.0, f1) if f1 < f0 else (None, f0)
    x1, x2 = 1.0 - r, r
    y1, y2 = f(x1), f(x2)
    for k in range(tries):
        for x, y in ((x1, y1), (x2, y2)):
            if y < best[1]:
                best = (x, y)
        if k == tries - 1:
            break
        if y1 < y2:
            hi, x2, y2 = x2, x1, y1
            x1 = hi - r * (hi - lo)
            y1 = f(x1)
        else:
            lo, x1, y1 = x1, x2, y2
            x2 = lo + r * (hi - lo)
            y2 = f(x2)
    return best if best[0] is not None else (x1, y1)


def _lowest(look, f: float, g: np.ndarray, S: np.ndarray, small: float = 0.03, tries: int = 4) -> np.ndarray:
    """Where a convex function of a few variables is smallest, from its value and slope at 0 and a guess ``S`` of its curvature: quasi-Newton steps, each evaluation
    ``look(u) -> (value, slope)``; it ends when a step promises less than ``small`` of the value."""
    n = f * 1e-12
    v, V = np.linalg.eigh(0.5 * (S + S.T))
    C = (V / np.maximum(v, max(1e-6 * v[-1], n))) @ V.T
    u = np.zeros(g.size)
    for _ in range(tries):
        q = -C @ g
        fall = -float(g @ q)
        if fall < 2.0 * small * f:
            break
        a = 1.0
        f1, g1 = look(u + q)
        if f1 > f:                                                              # too far: the parabola through both values and the slope
            a = min(max(0.5 * fall / (f1 - f + fall), 0.1), 0.5)
            f1, g1 = look(u + a * q)
            if f1 > f:
                break
        d, y = a * q, g1 - g
        dy = float(d @ y)
        u, f, g = u + d, f1, g1
        if dy > 0.0:
            T = np.eye(u.size) - np.outer(d, y) / dy
            C = T @ C @ T.T + np.outer(d, d) / dy
    return u


# ── the model ────────────────────────────────────────────────────────────────────────────────────────────────────────

def section_model(space: PrismSpace, materials: Sequence[Any], material: np.ndarray, source: Optional[EdgeField], length: Optional[float] = None,
                  copies: float = 1.0, strength: Optional[np.ndarray] = None) -> "OmegaModel":
    """The machine without ends: one slab of the plane that holds the most iron, the field may not leave it along the shaft.  A 2-D problem on the same
    triangles.  With ``length`` [m] its results are those of ``copies`` such pieces of machine of that length."""
    iron = np.isin(material, [i for i, m in enumerate(materials) if isinstance(m, SheetIron)])
    k = int(np.argmax((iron * space.area).sum(1)))
    h = float(np.sqrt(np.median(space.area)))
    one = PrismSpace(space.p, space.t, [0.0, h], ties=space.ties, zero=space.zero, zero_top=False, slip=space.slip)
    src = None if source is None else EdgeField(source.names, np.repeat(source.flat[:, [k]], 2, axis=1))
    model = OmegaModel(one, materials, np.asarray(material)[[k]], src, copies=copies * (1.0 if length is None else length / h))
    if strength is not None:
        model.weaken(strength[[k]])
    return model


@dataclass
class _Field:
    """One step of the iteration: a potential with its ``H`` in the points of the iron, a flux density without sources there and the potential ``xb`` it has
    elsewhere, ``rest`` = what the linear solver left of its sources (energy norm), ``Bc`` and ``Hc`` = the curve at ``H`` and at ``B``."""

    x: np.ndarray
    Ax: np.ndarray
    xb: np.ndarray
    Axb: np.ndarray
    H: List[np.ndarray]
    B: List[np.ndarray]
    rest: float
    miss: float = 0.0
    Bc: Any = None
    Hc: Any = None


@dataclass
class OmegaSolution:
    """A solved field: the potential, the currents, energies and flux linkages of the WHOLE machine."""

    model: "OmegaModel"
    x: np.ndarray
    currents: np.ndarray
    magnets: bool
    linear_iron: bool
    state: Optional[List[np.ndarray]] = None                 # field of the steel in every point of the saturating iron
    co_energy: float = 0.0
    linkage: Dict[str, float] = field(default_factory=dict)
    info: Dict[str, Any] = field(default_factory=dict)

    def fields_at(self, x: np.ndarray, y: np.ndarray, z: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        """``(B, H, material number)`` at points inside the mesh (metres); nan / -1 outside."""
        return self.model.fields_at(self, x, y, z)


class OmegaModel:
    """Materials and coils on one mesh.  ``material`` = (slabs, T) numbers into ``materials``; ``copies`` = how many times the mesh repeats in the machine."""

    def __init__(self, space: PrismSpace, materials: Sequence[Any], material: np.ndarray, source: Optional[EdgeField] = None, *, copies: float = 1.0):
        self.space, self.materials, self.material = space, list(materials), np.asarray(material, np.int64)
        if self.material.shape != (space.n_slab, space.T):
            raise ValueError("one material per slab and triangle, please: %s" % ((space.n_slab, space.T),))
        self.source, self.copies = source, float(copies)
        self.forcing = 0.003                                     # how far the first linear systems of Newton's method are solved (0.03 costs twice the steps)
        self.inner = 0.1                                         # and the others: this part of the last misfit
        self.first_guess = 0.01                                  # how far the section without ends is solved, when it only gives the start
        self.cold = (2, 2, 10.0)                                 # from unsaturated iron: steps with the secant, steps with a load line, the load line [mu0]
        self.line = 0.0                                          # the same load line for every other step
        self.own_line = 0.0                                      # every point finds the slope of its own line from its last two fields, up to this [mu0]; 0 = no
        self.from_section = True                                 # start a machine with ends from its section without ends
        self.search = 0.6                                        # look for a shorter step when the misfit (energy) is not down to this part; 0 = always the whole step
        self.average_H = False                                   # (study) shorten the way of the potential with that of the flux density
        self.memory = 0                                          # look for the best mixture of the new field with this many before it
        self.trace = False                                       # keep the linkages of every step, for studies
        self.watch: Optional[Callable[[int, float], None]] = None   # called after every step with its number and its misfit; it may raise to stop
        self._flat: Optional["OmegaModel"] = None
        self.timing: Dict[str, float] = {}
        self._prec: Any = None
        self._iron = []
        for i, m in enumerate(self.materials):
            if isinstance(m, SheetIron):
                sl = np.flatnonzero((self.material == i).any(1))
                if sl.size:
                    tri = np.flatnonzero((self.material[sl] == i).any(0))
                    full = (self.material[np.ix_(sl, tri)] == i)
                    self._iron.append({"number": i, "law": m, "slabs": sl, "tri": tri, "on": None if full.all() else full, "weights": space.weights(sl, tri)})
        self._sources()
        self._linear_parts()

    def turned(self, space: PrismSpace) -> "OmegaModel":
        """The same elements, materials and coils on unknowns that are tied another way (``space.with_slip``: the rotor in another position)."""
        other = copy.copy(self)
        other.space, other._prec, other._flat, other.timing = space, None, None, {}
        other._linear_parts()
        return other

    # ── what does not change during a solve ──
    def _mu(self, linear_iron: bool) -> Tuple[np.ndarray, np.ndarray]:
        mt, mz = np.zeros(len(self.materials)), np.zeros(len(self.materials))
        for i, m in enumerate(self.materials):
            if isinstance(m, Linear):
                mt[i], mz[i] = MU0 * m.mu_r, MU0 * (m.mu_r if m.mu_rz is None else m.mu_rz)
            elif linear_iron:
                mur = m.mu_start()
                ms = (mur - (1.0 - m.kf)) / m.kf
                mt[i], mz[i] = MU0 * mur, MU0 / (m.kf / ms + (1.0 - m.kf))
        return mt[self.material], mz[self.material]

    def _sources(self) -> None:
        """Loads of the coils and of the magnets on all nodes, fields and gradients in the saturating iron: nothing here knows how the nodes are tied."""
        t0 = time.perf_counter()
        s = self.space
        J = [] if self.source is None else self.source.names
        tri = np.empty(0, int) if self.source is None else self.source.triangles(s)
        self._src_tri = tri
        slabs = np.arange(s.n_slab)
        self._coil_loads = {}
        for lin in (False, True):
            f, TT = np.zeros((len(J), 2 * s.n_slab + 1, s.N2)), np.zeros((len(J), len(J)))
            if tri.size:
                mt, mz = self._mu(lin)
                q = self.source.at_points(s, slabs, tri)
                w = s.weights(slabs, tri)
                m = np.stack([mt[:, tri], mt[:, tri], mz[:, tri]])[:, :, None, None, :]
                for j in range(len(J)):
                    f[j] = s.load(m * q[j], slabs, tri)
                    for i in range(j + 1):
                        TT[i, j] = TT[j, i] = float((m * q[i] * q[j] * w).sum())
            self._coil_loads[lin] = (f, TT)
        Br = np.zeros((3, len(self.materials)))
        for i, m in enumerate(self.materials):
            if isinstance(m, Linear):
                Br[:, i] = m.Br
        self._Br, self.strength = Br, None
        self._load_of_magnets()
        for g in self._iron:
            g["G"] = s.blocks(g["tri"])
            g["T0"] = None
            if len(J) and np.isin(g["tri"], tri).any():
                g["T0"] = self.source.at_points(s, g["slabs"], g["tri"])
        self.timing["sources"] = time.perf_counter() - t0

    def _load_of_magnets(self) -> None:
        s = self.space
        self._magnet_load = np.zeros((2 * s.n_slab + 1, s.N2))
        on = np.flatnonzero(np.any(self._Br[:, self.material] != 0.0, axis=(0, 1)))
        if on.size:
            b = self._Br[:, self.material[:, on]] * (1.0 if self.strength is None else self.strength[:, on])
            self._magnet_load = s.load(np.broadcast_to(b[:, :, None, None, :], (3, s.n_slab, 3, 6, on.size)), np.arange(s.n_slab), on)

    def weaken(self, strength: Optional[np.ndarray]) -> None:
        """The part of its remanence every prism still has, ``(slabs, triangles)``; ``None`` = magnets as new.  The recoil line keeps its slope."""
        if strength is not None and np.shape(strength) != self.material.shape:
            raise ValueError("one number per slab and triangle, please: %s" % (self.material.shape,))
        self.strength = None if strength is None else np.asarray(strength, float)
        self._load_of_magnets()
        self._fmag = self.space.reduce(self._magnet_load)
        if self._flat is not None:
            self._flat.release()
            self._flat = None

    def _linear_parts(self) -> None:
        t0 = time.perf_counter()
        self._made: Dict[bool, Tuple[Any, np.ndarray, np.ndarray]] = {}                    # by :meth:`_part`, when first asked for
        self._fmag = self.space.reduce(self._magnet_load)
        self.timing["setup"] = time.perf_counter() - t0

    def _part(self, linear_iron: bool) -> Tuple[Any, np.ndarray, np.ndarray]:
        """Matrix of everything linear, load of every coil and their products, on the unknowns; ``linear_iron``: the iron unsaturated and in the matrix."""
        if linear_iron not in self._made:
            s = self.space
            mt, mz = self._mu(linear_iron)
            data = s.new()
            for k in range(s.n_slab):
                s.add_linear(data, k, mt[k], mz[k])
            f, TT = self._coil_loads[linear_iron]
            self._made[linear_iron] = (data, np.array([s.reduce(q) for q in f]).reshape(len(f), s.n), TT)
        return self._made[linear_iron]

    def release(self) -> None:
        """Give back the memory of the matrices and factors.  Solutions stay readable, and a new solve makes what it needs again."""
        self._made = {}
        self.space.forget()
        if self._prec is not None:
            self._prec.release()
            self._prec = None
        if self._flat is not None:
            self._flat.release()
            self._flat = None

    # ── one state ──
    def _iron_H(self, g, u: np.ndarray, I: np.ndarray) -> np.ndarray:
        H = -self.space.gradient(u, g["slabs"], g["tri"])
        if g["T0"] is not None:
            H += np.tensordot(I, g["T0"], axes=(0, 0))
        return H

    def solve(self, currents: Optional[Dict[str, float]] = None, *, magnets: bool = True, linear_iron: bool = False, start: Optional[OmegaSolution] = None,
              tol: float = 3e-3, max_newton: int = 40, verbose: bool = False) -> OmegaSolution:
        """The field at the given coil currents [A].  ``tol`` = distance of the solution from the exact one of this mesh in the energy norm: its
        square bounds the relative error of the co-energy.  The flux linkages of short machines are off by about 1e-4 at the default (measured); a tall
        loaded stack wants more, 8e-4 were left at ``tol`` = 3e-4 and 90 mm.  ``start`` = a solved field nearby (another current, not another mesh)."""
        t_all = time.perf_counter()
        s = self.space
        names = [] if self.source is None else self.source.names
        unknown = set(currents or {}) - set(names)
        if unknown:
            raise KeyError("no such coil: %s" % ", ".join(sorted(unknown)))
        I = np.array([float((currents or {}).get(n, 0.0)) for n in names])
        clock = {"assemble": 0.0, "factorise": 0.0, "linear": 0.0, "material": 0.0}
        prec = self._prec or (Direct if s.n_slab == 1 else Multilevel)(s)
        self._prec = prec
        data, f, TT = self._part(linear_iron or not self._iron)
        rhs = (I @ f if len(I) else 0.0) + (self._fmag if magnets else 0.0)
        rhs = np.broadcast_to(rhs, (s.n,)).astype(float)
        history: List[Dict[str, float]] = []
        nonlinear = bool(self._iron) and not linear_iron
        if not nonlinear:
            t = time.perf_counter()
            A = s.fine.matrix(data[0])
            prec.update(A, data)
            clock["factorise"] += time.perf_counter() - t
            t = time.perf_counter()
            x, inf = self._cg(A, rhs, prec, tol=min(tol * 1e-3, 1e-6), x0=None if start is None else start.x)
            clock["linear"] += time.perf_counter() - t
            history.append({"cg": inf["iterations"]})
            state, flux, xb = None, None, x
        else:
            x, state, flux, xb = self._newton(I, rhs, data, TT, f, prec, currents, magnets, start, tol, max_newton, clock, history, verbose)
        sol = OmegaSolution(self, x, I, magnets, not nonlinear, state=state)
        self._evaluate(sol, TT, f, data, flux, xb)
        sol.info = {"seconds": time.perf_counter() - t_all, "clock": clock, "newton": sum("error" in h for h in history), "cg": sum(h["cg"] for h in history),
                    "history": history, "unknowns": s.n, "coarse_unknowns": s.coarse.n, "nonzeros": s.fine.nnz, "factorisation": prec.name}
        return sol

    @staticmethod
    def _cg(A, b, prec, *, tol, floor=0.0, x0=None):
        """Conjugate gradients, once more with a safer preconditioner when the first one was not positive."""
        try:
            return pcg(A, b, prec, tol=tol, floor=floor, x0=x0)
        except NotPositive:
            if not prec.renew():
                raise
            return pcg(A, b, prec, tol=tol, floor=floor, x0=x0)

    def _section(self) -> "OmegaModel":
        """The machine without ends: one slab of the plane that holds the most iron, the field may not leave it along the shaft.  A 2-D problem."""
        if self._flat is None:
            self._flat = section_model(self.space, self.materials, self.material, self.source, strength=self.strength)
        return self._flat

    def _extruded(self, flat: OmegaSolution) -> List[np.ndarray]:
        """The field of the steel of a section without ends, the same in every slab of the stack."""
        out = []
        for g in self._iron:
            k = next(i for i, h in enumerate(flat.model._iron) if h["law"] is g["law"])
            tri = flat.model._iron[k]["tri"]
            at = np.minimum(np.searchsorted(tri, g["tri"]), tri.size - 1)
            h = flat.state[k][:, 0, 1][:, :, at] * (tri[at] == g["tri"])
            out.append(np.broadcast_to(h[:, None, None], (3, len(g["slabs"]), 3, 6, len(g["tri"]))))
        return out

    def beginning(self, near: OmegaSolution, before: Optional[OmegaSolution] = None, now: Optional[OmegaSolution] = None) -> OmegaSolution:
        """A start for :meth:`solve` from a solution of the same elements tied another way: the machine at a neighbouring position of its rotor.  With the
        sections without ends at both positions (``before``, ``now``) every point of the steel takes over what the flux density changes there: the ends of a
        machine change little from one position to the next, the section much and costs little."""
        s = self.space
        free = np.flatnonzero(s.red2 >= 0)
        count = np.bincount(s.red2[free], minlength=s.n2)
        x = s.reduce(near.model.space.full(near.x)).reshape(s.fine.nl, s.n2) / count
        state = near.state
        if state is not None and before is not None and now is not None:
            state = []
            for g, h, h0, h1 in zip(self._iron, near.state, self._extruded(before), self._extruded(now)):
                b = [q * (g["law"].steel(m)[0] / m) for q, m in ((v, np.maximum(np.sqrt(np.einsum("i...,i...->...", v, v)), 1e-9)) for v in (h, h0, h1))]
                state.append(g["law"].settle(h, b[0] + b[2] - b[1]))
        return OmegaSolution(self, x.ravel(), near.currents, near.magnets, near.linear_iron, state=state)

    def _newton(self, I, rhs, data, TT, f, prec, currents, magnets, start, tol, max_newton, clock, history, verbose):
        """Newton's method with the iron linearised at the last FLUX DENSITY.

        Every point of the iron keeps the steel's ``h`` on the curve.  A step solves ``div(B(h) + D (H - H(h))) = 0`` for the potential,
        ``H = T0 - grad omega``.  Its result is a pair of fields: ``H`` with the right curl and ``B`` without divergence, which miss the curve by
        ``g = w(B) + w'(H) - H.B`` in every point.  The integral of ``g`` is an upper bound of the error of the energy and of the co-energy
        together, and it is what the iteration is stopped by.  The next ``h`` is the point of the curve with the same ``B``: iron in a magnetic
        circuit is given its flux, not its field; a Newton step for ``B(H)`` instead throws unsaturated iron from one side of the curve to the
        other.

        The start is the solution of the same section without ends (:meth:`_section`), a few seconds; that one starts from unsaturated iron and takes
        two steps with the secant, which cannot create a field of its own."""
        s = self.space
        Alin = s.fine.matrix(data[0])
        on = [None if g["on"] is None else g["on"][:, None, None, :] for g in self._iron]
        wt = [g["weights"] if o is None else g["weights"] * o for g, o in zip(self._iron, on)]
        x, state, cold = np.zeros(s.n), None, False
        if start is not None:
            x, state = start.x.copy(), start.state
        elif s.n_slab > 1 and self.from_section:
            t = time.perf_counter()
            q = self._section().solve(currents, magnets=magnets, tol=max(self.first_guess, tol), max_newton=max_newton)
            state = self._extruded(q)
            history.append({"section": [dict(e) for e in q.info["history"]], "cg": 0})
            clock["section"] = time.perf_counter() - t
        else:
            cold = True
        Ax, Hx = Alin @ x, [self._iron_H(g, s.full(x), I) for g in self._iron]
        err, size, old, xb, Axb = None, 0.0, None, x, Ax                                    # xb: the potential whose flux density goes with that of the iron
        seen: List[Any] = [None] * len(self._iron)
        past: List[_Field] = []
        for it in range(max_newton):
            t = time.perf_counter()
            first, secant, line = cold and it == 0, cold and 1 <= it <= self.cold[0], self.cold[2] if cold and it < self.cold[1] else self.line
            lin = []
            for i, g in enumerate(self._iron):
                if first:
                    D = np.empty((3, 3) + Hx[i].shape[1:])
                    D[...] = g["law"].start_tensor()[:, :, None, None, None, None]
                    lin.append((np.zeros_like(Hx[i]), np.zeros_like(Hx[i]), D))
                else:
                    lin.append(g["law"].linearise(state[i], secant))
            clock["material"] += time.perf_counter() - t
            t = time.perf_counter()
            r = np.zeros((2 * s.n_slab + 1, s.N2))
            dK = tuple(d.copy() for d in data)
            for g, o, h, (H, B, D) in zip(self._iron, on, Hx, lin):
                b = B + np.einsum("ij...,j...->i...", D, h - H)
                r += s.load(b if o is None else b * o, g["slabs"], g["tri"])
                for i, k in enumerate(g["slabs"]):
                    s.add_blocks(dK, int(k), g["tri"], g["G"], D[:, :, i] if o is None else D[:, :, i] * o[i])
            res = rhs - Ax + s.reduce(r)
            K = s.fine.matrix(dK[0])
            clock["assemble"] += time.perf_counter() - t
            t = time.perf_counter()
            prec.update(K, dK, tangent=not (first or secant))
            clock["factorise"] += time.perf_counter() - t
            t = time.perf_counter()
            d, inf = self._cg(K, res, prec, tol=self.forcing, floor=0.0 if err is None else prec.quality * max(self.inner * err, 0.3 * tol) * size)
            clock["linear"] += time.perf_counter() - t
            t = time.perf_counter()
            Ad, du, rest = Alin @ d, s.full(d), (inf["residual"] / prec.quality) ** 2
            new = []
            for i, g in enumerate(self._iron):
                H, B, D = lin[i]
                Hn = Hx[i] - s.gradient(du, g["slabs"], g["tri"])
                new.append((Hn, B + np.einsum("ij...,j...->i...", D, Hn - H)))
            if self.memory:
                one = _Field(x + d, Ax + Ad, x + d, Ax + Ad, [q[0] for q in new], [q[1] for q in new], math.sqrt(rest))
                one, miss, a = self._mixture(one, past, wt)
                past = [one] + past[:self.memory - 1]
                x, Ax, xb, Axb, rest, new, old = one.x, one.Ax, one.xb, one.Axb, one.rest ** 2, list(zip(one.H, one.B)), None
                state, flux, size, err = self._settled(x, Ax, new, on, wt, I, TT, f, line, miss, seen)
                Hx = [q[0] for q in new]
                clock["material"] += time.perf_counter() - t
                history.append({"error": err, "cg": inf["iterations"], "step": a, "linear": math.sqrt(rest) / size, "energy": size * size * self.copies})
                if self.trace:
                    history[-1]["linkage"] = (self._linkage(xb, I, TT, f, flux) * self.copies).tolist()
                if self.watch is not None:
                    self.watch(it, err)
                if err <= tol:
                    return x, state, flux, xb
                continue
            both = self.average_H
            far = 0.0 if both else 0.5 * float((x + d - xb) @ (Ax + Ad - Axb))

            def gap(a: float) -> float:
                """What the new field ``H`` and the flux density at ``a`` of the way from the last one to the new one miss the curve by, everywhere: a convex
                function of ``a``, and up to a constant the energy of that flux density."""
                out = rest if a == 1.0 else (1.0 - a) * old[1] + a * rest + (1.0 - a) ** 2 * far
                for g, w, (Hn, Bn), q in zip(self._iron, wt, new, old[0] if old else new):
                    if a != 1.0:
                        Hn, Bn = q[0] + a * (Hn - q[0]) if both else Hn, q[1] + a * (Bn - q[1])
                    out += float((g["law"].mismatch(*g["law"].steel_pair(Hn, Bn)) * w).sum())
                return out

            a, miss = 1.0, gap(1.0)
            if old is not None and self.search and miss > self.search * old[2]:
                a, miss = _smallest(gap, old[2] if both else gap(0.0), miss)
            if a != 1.0:
                rest = (1.0 - a) * old[1] + a * rest
                if both:
                    d, Ad = a * d, a * Ad
                new = [(q[0] + a * (n[0] - q[0]) if both else n[0], q[1] + a * (n[1] - q[1])) for n, q in zip(new, old[0])]
            x, Ax = x + d, Ax + Ad
            xb, Axb = (x, Ax) if both or a == 1.0 else (xb + a * (x - xb), Axb + a * (Ax - Axb))
            old = (new, rest, miss)
            size2 = float(x @ Ax) + (float(I @ TT @ I) - 2.0 * float(I @ (f @ x)) if len(I) else 0.0)
            state, flux = [], []
            for i, g in enumerate(self._iron):
                Hx[i], Bl = new[i]
                size2 += float((Hx[i] * Bl * wt[i]).sum())
                pair, along = g["law"].steel_pair(Hx[i], Bl), line
                if self.own_line:
                    if seen[i] is not None and not line:
                        dh, db = pair[0] - seen[i][0], pair[1] - seen[i][1]
                        along = np.clip(-np.einsum("i...,i...->...", dh, db) / np.maximum(MU0 * np.einsum("i...,i...->...", dh, dh), 1e-300), 0.0, self.own_line)
                    seen[i] = pair
                state.append(g["law"].settle(*pair, along))
                flux.append(Bl if on[i] is None else Bl * on[i])
            size = math.sqrt(max(size2, 1e-300))
            err = math.sqrt(max(miss, 0.0)) / size
            clock["material"] += time.perf_counter() - t
            e = {"error": err, "cg": inf["iterations"], "step": a, "linear": math.sqrt(rest) / size, "energy": size * size * self.copies}
            if self.trace:
                e["linkage"] = (self._linkage(xb, I, TT, f, flux) * self.copies).tolist()
            history.append(e)
            if verbose:
                print("  newton %2d  error %.2e  cg %d  step %.2f" % (it, err, inf["iterations"], a), flush=True)
            if self.watch is not None:
                self.watch(it, err)
            if err <= tol:
                return x, state, flux, xb
        raise RuntimeError("Newton did not converge: the field misses the magnetisation curve by %.1e" % err)

    def _settled(self, x, Ax, new, on, wt, I, TT, f, line, miss, seen):
        """After a step: the steel on its curve, its flux density, the size of the field and how much of it the pair misses."""
        size2 = float(x @ Ax) + (float(I @ TT @ I) - 2.0 * float(I @ (f @ x)) if len(I) else 0.0)
        state, flux = [], []
        for i, g in enumerate(self._iron):
            H, B = new[i]
            size2 += float((H * B * wt[i]).sum())
            state.append(g["law"].settle(*g["law"].steel_pair(H, B), line))
            flux.append(B if on[i] is None else B * on[i])
        size = math.sqrt(max(size2, 1e-300))
        return state, flux, size, math.sqrt(max(miss, 0.0)) / size

    def _mixture(self, new: "_Field", past: List["_Field"], wt: List[np.ndarray]) -> Tuple["_Field", float, float]:
        """The best of all mixtures of the new field with the ones before it, whose parts add up to one: every ``H`` of them has the right curl, every ``B`` no
        divergence, so what a pair misses the curve by is a convex function of the parts, for ``H`` and for ``B`` on their own.  ``(field, miss, part of the
        new flux density)``.  Newton's method for iron walks on in the direction it came from; the fields before tell it how far that direction goes."""
        dot = lambda a, b: sum(float((np.einsum("i...,i...->...", p, q) * w).sum()) for p, q, w in zip(a, b, wt))
        minus = lambda a, b: [p - q for p, q in zip(a, b)]
        m = len(past)

        def curve(q: "_Field") -> float:
            at = [g["law"].miss(H, B, w) for g, H, B, w in zip(self._iron, q.H, q.B, wt)]
            q.Bc, q.Hc = [v[1] for v in at], [v[2] for v in at]
            return sum(v[0] for v in at)

        f0 = curve(new)
        if not m or f0 + new.rest ** 2 <= self.search * past[0].miss:
            new.miss = f0 + new.rest ** 2
            return new, new.miss, 1.0
        dH, dB = [minus(q.H, new.H) for q in past], [minus(q.B, new.B) for q in past]
        y = [q.x - new.x for q in past] + [new.xb - q.xb for q in past]
        Ay = [q.Ax - new.Ax for q in past] + [new.Axb - q.Axb for q in past]
        G = np.array([[float(a @ b) for b in Ay] for a in y])                                    # the parts where B = mu H: half the square of the difference
        G = 0.5 * (G + G.T)

        def slope(q: "_Field", u: np.ndarray) -> np.ndarray:
            b, h = minus(q.Bc, q.B), minus(q.Hc, q.H)
            return np.r_[[dot(b, d) for d in dH], [dot(h, d) for d in dB]] + G @ u

        def at(u: np.ndarray) -> "_Field":
            mix = lambda name, c: getattr(new, name) + sum(e * (getattr(q, name) - getattr(new, name)) for e, q in zip(c, past))
            mixed = lambda base, d, c: [b + sum(e * v[i] for e, v in zip(c, d)) for i, b in enumerate(base)]
            e, c = u[:m], u[m:]
            return _Field(mix("x", e), mix("Ax", e), mix("xb", c), mix("Axb", c), mixed(new.H, dH, e), mixed(new.B, dB, c),
                          abs(1.0 - float(c.sum())) * new.rest + sum(abs(e) * q.rest for e, q in zip(c, past)))

        best: List[Any] = [f0 + new.rest ** 2, new, np.zeros(2 * m)]

        def look(u: np.ndarray) -> Tuple[float, np.ndarray]:
            q = at(u)
            f = curve(q) + 0.5 * float(u @ G @ u)
            if f + q.rest ** 2 < best[0]:
                best[:] = [f + q.rest ** 2, q, u]
            return f, slope(q, u)

        S = G.copy()
        for i, q in enumerate(past):
            b, h = minus(q.Bc, new.Bc), minus(q.Hc, new.Hc)
            for j in range(m):
                S[i, j] += dot(b, dH[j])
                S[m + i, m + j] += dot(h, dB[j])
                S[i, m + j] -= dot(dH[i], dB[j])
                S[m + j, i] = S[i, m + j]
        _lowest(look, f0, slope(new, np.zeros(2 * m)), S)
        best[1].miss = best[0]
        return best[1], best[0], 1.0 - float(best[2][m:].sum())

    def _linkage(self, x: np.ndarray, I: np.ndarray, TT: np.ndarray, f: np.ndarray, flux: Optional[List[np.ndarray]]) -> np.ndarray:
        """``integral(T0_j . B)`` of the meshed part; ``flux`` = B in the points of the saturating iron."""
        lam = TT @ I - f @ x if len(I) else np.zeros(0)
        if len(I) and flux is not None:
            for g, B in zip(self._iron, flux):
                if g["T0"] is not None:
                    lam = lam + np.einsum("Jdkgqt,dkgqt,kgqt->J", g["T0"], B, g["weights"], optimize=True)
        return lam

    def incremental(self, sol: OmegaSolution, tol: float = 1e-4) -> np.ndarray:
        """``d linkage_i / d current_j`` [H] of the whole machine around a solved state: every iron point follows the slope of its curve.  One linear solve
        per coil group.  The entries are the mutual energies of the three fields, so the matrix is symmetric and its error is the square of ``tol``."""
        K, F, out, _D = self.tangent(sol)
        x = np.array([self._cg(K, b, self._prec, tol=tol)[0] for b in F]).reshape(F.shape)
        half = x @ F.T
        return (out - half - half.T + x @ (K @ x.T)) * self.copies

    def tangent(self, sol: OmegaSolution):
        """The problem linearised at a solved state: matrix of the potential (the preconditioner is made ready for it), one right side per coil group,
        ``integral(T0_i . D . T0_j)``, and the slope ``D`` in every point of each saturating part."""
        s, names = self.space, [] if self.source is None else self.source.names
        data, f, TT = self._part(sol.linear_iron or not self._iron)
        out, F = TT.copy(), f.copy()
        dK = tuple(d.copy() for d in data)
        tens = []
        if self._iron and not sol.linear_iron:
            for g, h in zip(self._iron, sol.state):
                D = g["law"].linearise(h)[2] * (1.0 if g["on"] is None else g["on"][:, None, None, :])
                for i, k in enumerate(g["slabs"]):
                    s.add_blocks(dK, int(k), g["tri"], g["G"], D[:, :, i])
                tens.append(D)
                if g["T0"] is not None:
                    q = np.einsum("dekgqt,Jekgqt->Jdkgqt", D, g["T0"], optimize=True)
                    for j in range(len(names)):
                        F[j] += s.reduce(s.load(q[j], g["slabs"], g["tri"]))
                    out += np.einsum("Idkgqt,Jdkgqt,kgqt->IJ", g["T0"], q, g["weights"], optimize=True)
        self._prec = self._prec or (Direct if s.n_slab == 1 else Multilevel)(s)
        K = s.fine.matrix(dK[0])
        self._prec.update(K, dK, tangent=bool(tens))
        return K, F, out, tens

    # ── results ──
    def _evaluate(self, sol: OmegaSolution, TT: np.ndarray, f: np.ndarray, data, flux, xb: np.ndarray) -> None:
        """Co-energy from ``H`` (it can only be too large), linkages from the divergence-free ``B``."""
        s, I, x = self.space, sol.currents, sol.x
        W = 0.5 * float(x @ (s.fine.matrix(data[0]) @ x))
        if len(I):
            W += 0.5 * float(I @ TT @ I) - float(I @ (f @ x))
        if sol.magnets:
            W -= float(self._fmag @ x)
        if not sol.linear_iron:
            u = s.full(x)
            for g in self._iron:
                w = g["law"].evaluate(self._iron_H(g, u, I), False)[2]
                W += float((w * g["weights"] * (1.0 if g["on"] is None else g["on"][:, None, None, :])).sum())
        lam = self._linkage(xb, I, TT, f, flux)
        sol.co_energy = W * self.copies
        sol.linkage = {n: float(v) * self.copies for n, v in zip([] if self.source is None else self.source.names, lam)}

    def slab_points(self, sol: OmegaSolution, slab: int, u: Optional[np.ndarray] = None) -> Tuple[np.ndarray, np.ndarray]:
        """``(B, H)`` in the 18 points of every prism of one slab, ``(3, 3 z-points, 6 points, T)``.  Saturating iron is given on its curve, by its flux
        density: the solver's ``H`` there is the small rest of large numbers.  ``u`` = ``space.full(sol.x)``, to be reused from slab to slab."""
        s, k = self.space, int(slab)
        u = s.full(sol.x) if u is None else u
        H = -s.gradient(u, [k], np.arange(s.T))[:, 0]
        if len(sol.currents) and self._src_tri.size:
            H[..., self._src_tri] += np.tensordot(sol.currents, self.source.at_points(s, [k], self._src_tri)[:, :, 0], axes=(0, 0))
        mt, mz = self._mu(sol.linear_iron)
        B = H * np.stack([mt[k], mt[k], mz[k]])[:, None, None]
        if sol.magnets:
            B += (self._Br[:, self.material[k]] * (1.0 if self.strength is None else self.strength[k]))[:, None, None]
        if not sol.linear_iron:
            for g, h in zip(self._iron, sol.state):
                i = np.flatnonzero(g["slabs"] == k)
                if not i.size:
                    continue
                on = slice(None) if g["on"] is None else g["on"][i[0]]
                H[..., g["tri"][on]], B[..., g["tri"][on]] = g["law"].linearise(h[:, i[0]][..., on], tangent=False)[:2]
        return B, H

    def linear_B(self, sol: OmegaSolution, tri: np.ndarray, z: np.ndarray) -> np.ndarray:
        """``B`` in the 6 points of the triangles ``tri`` at the heights ``z`` [m]: ``(3, z, 6, triangles)``; for magnets and air without coil current."""
        s = self.space
        if np.isin(tri, self._src_tri).any() or any(np.isin(tri, g["tri"]).any() for g in self._iron):
            raise ValueError("saturating iron or a coil among these triangles")
        k = np.clip(np.searchsorted(s.z, z, side="right") - 1, 0, s.n_slab - 1)
        chi, dchi = _line_p2((z - s.z[k]) / s.h[k])
        u = s.full(sol.x)
        ue = np.stack([u[2 * k + c][:, s.conn[:, tri]] for c in range(3)])                                  # (3, z, 6, T)
        out = np.empty((3, z.size, 6, len(tri)))
        out[:2] = -np.einsum("qdaT,zc,czaT->dzqT", s.dphi[:, :, :, tri], chi, ue, optimize=True)
        out[2] = -np.einsum("qa,zc,czaT->zqT", PHI, dchi / s.h[k][:, None], ue, optimize=True)
        mt, mz = self._mu(sol.linear_iron)
        out *= np.stack([mt[k][:, tri], mt[k][:, tri], mz[k][:, tri]])[:, :, None]
        if sol.magnets:
            out += (self._Br[:, self.material[k][:, tri]] * (1.0 if self.strength is None else self.strength[k][:, tri]))[:, :, None]
        return out

    def cells(self, sol: OmegaSolution, corners: bool = True) -> Dict[str, np.ndarray]:
        """Fields for a picture: ``B`` and ``H``, the mean of every prism ``(3, slabs * T)``, and ``B_corner``, ``H_corner`` ``(3, slabs * T, 6)``: the straight-line
        fit through the 18 points of a prism, read at its corners (three at the lower level, the same three at the upper one)."""
        s = self.space
        w = (GW[:, None] * TRI_W[None, :]).ravel()
        out = {q: np.empty((3, s.n_slab * s.T), np.float32) for q in ("B", "H")}
        if corners:
            out.update({q + "_corner": np.empty((3, s.n_slab * s.T, 6), np.float32) for q in ("B", "H")})
        u = s.full(sol.x)
        for k in range(s.n_slab):
            at = slice(k * s.T, (k + 1) * s.T)
            for q, v in zip("BH", self.slab_points(sol, k, u)):
                v = v.reshape(3, 18, s.T)
                out[q][:, at] = np.einsum("p,dpT->dT", w, v)
                if corners:
                    out[q + "_corner"][:, at] = np.einsum("cp,dpT->dTc", _FIT, v)
        return out

    def fields_at(self, sol: OmegaSolution, x, y, z):
        """``(B, H, material number)`` at points; in saturating iron the straight-line fit of :meth:`cells`, for the reason given at :meth:`slab_points`."""
        x, y, z = np.broadcast_arrays(np.asarray(x, float), np.asarray(y, float), np.asarray(z, float))
        shape = x.shape
        x, y, z = x.ravel(), y.ravel(), z.ravel()
        s = self.space
        tri, lam = s.finder()(x, y)
        k = np.clip(np.searchsorted(s.z, z, side="right") - 1, 0, s.n_slab - 1)
        ok = (tri >= 0) & (z >= s.z[0] - 1e-12) & (z <= s.z[-1] + 1e-12)
        i = np.flatnonzero(ok)
        T, K, L = tri[i], k[i], lam[:, i].T
        zeta = (z[i] - s.z[K]) / s.h[K]
        phi, dl = _tri_p2(L)
        chi, dchi = _line_p2(zeta)
        u = s.full(sol.x)
        ue = np.stack([u[2 * K[:, None] + c, s.conn[:, T].T] for c in range(3)], 2)             # (n, 6, 3)
        gl = np.einsum("nak,nac,nc->nk", dl, ue, chi)
        H = np.zeros((3, i.size))
        H[:2] = -np.einsum("nk,kdn->dn", gl, s.dlam[:, :, T])
        H[2] = -np.einsum("na,nac,nc->n", phi, ue, dchi) / s.h[K]
        if self.source is not None and len(sol.currents):
            t = np.tensordot(sol.currents, self.source.flat, axes=(0, 0))
            dlm = s.dlam[:, :, T]
            for e, (a, b) in enumerate(((0, 1), (1, 2), (2, 0))):
                W = (L[:, a] * dlm[b] - L[:, b] * dlm[a]) * s.edge_sign[e, T]
                H[:2] += W * (t[K, s.tri_edges[e, T]] * (1 - zeta) + t[K + 1, s.tri_edges[e, T]] * zeta)
            if self.source.up is not None:
                v = np.tensordot(sol.currents, self.source.up, axes=(0, 0))
                H[2] += (L.T * v[K, s.t[:, T]]).sum(0) / s.h[K]
        m = self.material[K, T]
        B = np.empty_like(H)
        mt, mz = self._mu(sol.linear_iron)
        for j, mat in enumerate(self.materials):
            on = m == j
            if not on.any():
                continue
            if isinstance(mat, SheetIron) and not sol.linear_iron:
                n = next(n for n, g in enumerate(self._iron) if g["number"] == j)
                g = self._iron[n]
                h = np.moveaxis(sol.state[n][:, np.searchsorted(g["slabs"], K[on]), :, :, np.searchsorted(g["tri"], T[on])], 0, -1)      # (3, 3, 6, points)
                at = (np.stack([1.0 - zeta[on], zeta[on]])[:, None] * L[on].T[None]).reshape(6, -1)
                H[:, on], B[:, on] = (np.einsum("dpn,cp,cn->dn", v.reshape(3, 18, -1), _FIT, at, optimize=True) for v in mat.linearise(h, tangent=False)[:2])
            else:
                q = i[on]
                a, c = mt[k[q], tri[q]], mz[k[q], tri[q]]
                B[:, on] = H[:, on] * np.stack([a, a, c]) + (self._Br[:, [j]] * (1.0 if self.strength is None else self.strength[k[q], tri[q]]) if sol.magnets else 0.0)
        Bo, Ho, mo = np.full((3, x.size), np.nan), np.full((3, x.size), np.nan), np.full(x.size, -1)
        Bo[:, i], Ho[:, i], mo[i] = B, H, m
        return Bo.reshape((3,) + shape), Ho.reshape((3,) + shape), mo.reshape(shape)
