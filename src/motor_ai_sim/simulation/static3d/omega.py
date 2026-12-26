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

import math
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from .prism import GZ, TRI_L, Direct, Multilevel, PrismSpace, pcg

MU0 = 4e-7 * math.pi

__all__ = ["Linear", "SheetIron", "EdgeField", "OmegaModel", "OmegaSolution"]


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
        """``H_z`` in the steel, from ``B_z`` steel = ``B_z`` insulation; Newton inside a bracket, the function rises everywhere."""
        kf, r = self.kf, (1.0 - self.kf) / MU0
        z = np.abs(hz)
        lo, hi = np.zeros_like(z), z / kf
        a = np.sqrt(a2)
        b, _d, _w = self.steel(np.maximum(a, 1e-9))
        s = z / (kf + r * b / np.maximum(a, 1e-9))
        for _ in range(60):
            m = np.sqrt(a2 + s * s)
            m = np.maximum(m, 1e-9)
            b, d, _w = self.steel(m)
            mu = b / m
            g = (kf + r * mu) * s - z
            if np.all(np.abs(g) <= 1e-12 * z + 1e-9):
                break
            hi, lo = np.where(g > 0.0, s, hi), np.where(g <= 0.0, s, lo)
            n = s - g / (kf + r * (mu + (d - mu) * (s / m) ** 2))
            s = np.where((n > lo) & (n < hi), n, 0.5 * (lo + hi))
        return np.copysign(s, hz)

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

    def settle(self, h: np.ndarray, b: np.ndarray, line: float = 0.0) -> np.ndarray:
        """The point of the curve for a pair ``(h, b)`` that misses it, along ``b + line mu0 h = const``: 0 keeps the flux density."""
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

    def linearise(self, h: np.ndarray, secant: bool = False) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        """``(H, B, D)`` of the stack where the steel holds ``h``: ``D = dB/dH``, or with ``secant`` the tensor with ``B = D H``."""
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
        return H, B, self._tangent(h / m, mu, d)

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


# ── the model ────────────────────────────────────────────────────────────────────────────────────────────────────────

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
        self.forcing = 0.03                                      # how far the first linear system of Newton's method is solved
        self.first_guess = 0.01                                  # how far the section without ends is solved, when it only gives the start
        self.cold = (2, 2, 10.0)                                 # from unsaturated iron: steps with the secant, steps with a load line, the load line [mu0]
        self.from_section = True                                 # start a machine with ends from its section without ends
        self.trace = False                                       # keep the linkages of every step, for studies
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
                    self._iron.append({"law": m, "slabs": sl, "tri": tri, "on": None if full.all() else full, "weights": space.weights(sl, tri)})
        self._linear_parts()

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

    def _linear_parts(self) -> None:
        t0 = time.perf_counter()
        s = self.space
        J = [] if self.source is None else self.source.names
        tri = np.empty(0, int) if self.source is None else self.source.triangles(s)
        self._src_tri = tri
        slabs = np.arange(s.n_slab)
        self._parts = {}
        for lin in (False, True):
            mt, mz = self._mu(lin)
            data = s.new()
            for k in range(s.n_slab):
                s.add_linear(data, k, mt[k], mz[k])
            f, TT = np.zeros((len(J), s.n)), np.zeros((len(J), len(J)))
            if tri.size:
                q = self.source.at_points(s, slabs, tri)
                w = s.weights(slabs, tri)
                m = np.stack([mt[:, tri], mt[:, tri], mz[:, tri]])[:, :, None, None, :]
                for j in range(len(J)):
                    f[j] = s.reduce(s.load(m * q[j], slabs, tri))
                    for i in range(j + 1):
                        TT[i, j] = TT[j, i] = float((m * q[i] * q[j] * w).sum())
            self._parts[lin] = (data, f, TT)
        Br = np.zeros((3, len(self.materials)))
        for i, m in enumerate(self.materials):
            if isinstance(m, Linear):
                Br[:, i] = m.Br
        self._Br = Br
        fm = np.zeros((2 * s.n_slab + 1, s.N2))
        on = np.flatnonzero(np.any(Br[:, self.material] != 0.0, axis=(0, 1)))
        if on.size:
            b = Br[:, self.material[:, on]]
            fm = s.load(np.broadcast_to(b[:, :, None, None, :], (3, s.n_slab, 3, 6, on.size)), slabs, on)
        self._fmag = s.reduce(fm)
        for g in self._iron:
            g["G"] = s.blocks(g["tri"])
            hit = np.isin(g["tri"], tri)
            g["T0"] = None
            if len(J) and hit.any():
                g["T0"] = self.source.at_points(s, g["slabs"], g["tri"])
        self.timing["setup"] = time.perf_counter() - t0

    def release(self) -> None:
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
        square is the relative error of the co-energy; the flux linkages are off by about 1e-4 at the default, 1e-5 at 1e-3 (measured).  ``start`` = a
        solved field nearby (another current, not another mesh)."""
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
        data, f, TT = self._parts[linear_iron or not self._iron]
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
            x, inf = pcg(A, rhs, prec, tol=min(tol * 1e-3, 1e-6), x0=None if start is None else start.x)
            clock["linear"] += time.perf_counter() - t
            history.append({"cg": inf["iterations"]})
            state = flux = None
        else:
            x, state, flux = self._newton(I, rhs, data, TT, f, prec, currents, magnets, start, tol, max_newton, clock, history, verbose)
        sol = OmegaSolution(self, x, I, magnets, not nonlinear, state=state)
        self._evaluate(sol, TT, f, data, flux)
        sol.info = {"seconds": time.perf_counter() - t_all, "clock": clock, "newton": sum("error" in h for h in history), "cg": sum(h["cg"] for h in history),
                    "history": history, "unknowns": s.n, "coarse_unknowns": s.coarse.n, "nonzeros": s.fine.nnz, "factorisation": prec.name}
        return sol

    def _section(self) -> "OmegaModel":
        """The machine without ends: one slab of the plane that holds the most iron, the field may not leave it along the shaft.  A 2-D problem."""
        if self._flat is None:
            s = self.space
            iron = np.isin(self.material, [i for i, m in enumerate(self.materials) if isinstance(m, SheetIron)])
            k = int(np.argmax((iron * s.area).sum(1)))
            space = PrismSpace(s.p, s.t, [0.0, float(np.sqrt(np.median(s.area)))], ties=s.ties, zero=s.zero, zero_top=False)
            src = None if self.source is None else EdgeField(self.source.names, np.repeat(self.source.flat[:, [k]], 2, axis=1))
            self._flat = OmegaModel(space, self.materials, self.material[[k]], src)
        return self._flat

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
            flat = self._section()
            q = flat.solve(currents, magnets=magnets, tol=max(self.first_guess, tol), max_newton=max_newton)
            state = []
            for g in self._iron:
                k = next(i for i, h in enumerate(flat._iron) if h["law"] is g["law"])
                at = np.minimum(np.searchsorted(flat._iron[k]["tri"], g["tri"]), flat._iron[k]["tri"].size - 1)
                h = q.state[k][:, 0, 1][:, :, at] * (flat._iron[k]["tri"][at] == g["tri"])
                state.append(np.broadcast_to(h[:, None, None], (3, len(g["slabs"]), 3, 6, len(g["tri"]))))
            history.append({"section": [dict(e) for e in q.info["history"]], "cg": 0})
            clock["section"] = time.perf_counter() - t
        else:
            cold = True
        Ax, Hx = Alin @ x, [self._iron_H(g, s.full(x), I) for g in self._iron]
        err, size = None, 0.0
        for it in range(max_newton):
            t = time.perf_counter()
            first, secant, line = cold and it == 0, cold and 1 <= it <= self.cold[0], self.cold[2] if cold and it < self.cold[1] else 0.0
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
            prec.update(K, dK)
            clock["factorise"] += time.perf_counter() - t
            t = time.perf_counter()
            d, inf = pcg(K, res, prec, tol=self.forcing, floor=0.0 if err is None else prec.quality * max(0.1 * err, 0.3 * tol) * size)
            clock["linear"] += time.perf_counter() - t
            t = time.perf_counter()
            x, Ax, du = x + d, Ax + Alin @ d, s.full(d)
            size2 = float(x @ Ax) + (float(I @ TT @ I) - 2.0 * float(I @ (f @ x)) if len(I) else 0.0)
            miss, state, flux, pairs = (inf["residual"] / prec.quality) ** 2, [], [], []
            for i, g in enumerate(self._iron):
                H, B, D = lin[i]
                Hx[i] = Hx[i] - s.gradient(du, g["slabs"], g["tri"])
                Bl = B + np.einsum("ij...,j...->i...", D, Hx[i] - H)
                size2 += float((Hx[i] * Bl * wt[i]).sum())
                h, b = g["law"].steel_pair(Hx[i], Bl)
                miss += float((g["law"].mismatch(h, b) * wt[i]).sum())
                state.append(g["law"].settle(h, b, line))
                pairs.append((h, b))
                flux.append(Bl if on[i] is None else Bl * on[i])
            self.last = pairs
            size = math.sqrt(max(size2, 1e-300))
            err = math.sqrt(max(miss, 0.0)) / size
            clock["material"] += time.perf_counter() - t
            e = {"error": err, "cg": inf["iterations"]}
            if self.trace:
                e["linkage"] = (self._linkage(x, I, TT, f, flux) * self.copies).tolist()
            history.append(e)
            if verbose:
                print("  newton %2d  error %.2e  cg %d" % (it, err, inf["iterations"]), flush=True)
            if err <= tol:
                return x, state, flux
        raise RuntimeError("Newton did not converge: the field misses the magnetisation curve by %.1e" % err)

    def _linkage(self, x: np.ndarray, I: np.ndarray, TT: np.ndarray, f: np.ndarray, flux: Optional[List[np.ndarray]]) -> np.ndarray:
        """``integral(T0_j . B)`` of the meshed part; ``flux`` = B in the points of the saturating iron."""
        lam = TT @ I - f @ x if len(I) else np.zeros(0)
        if len(I) and flux is not None:
            for g, B in zip(self._iron, flux):
                if g["T0"] is not None:
                    lam = lam + np.einsum("Jdkgqt,dkgqt,kgqt->J", g["T0"], B, g["weights"], optimize=True)
        return lam

    # ── results ──
    def _evaluate(self, sol: OmegaSolution, TT: np.ndarray, f: np.ndarray, data, flux) -> None:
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
        lam = self._linkage(x, I, TT, f, flux)
        sol.co_energy = W * self.copies
        sol.linkage = {n: float(v) * self.copies for n, v in zip([] if self.source is None else self.source.names, lam)}

    def fields_at(self, sol: OmegaSolution, x, y, z):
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
        from .prism import _line_p2, _tri_p2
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
                B[:, on] = mat.evaluate(H[:, on], False)[0]
            else:
                q = i[on]
                a, c = mt[k[q], tri[q]], mz[k[q], tri[q]]
                B[:, on] = H[:, on] * np.stack([a, a, c]) + (self._Br[:, [j]] if sol.magnets else 0.0)
        Bo, Ho, mo = np.full((3, x.size), np.nan), np.full((3, x.size), np.nan), np.full(x.size, -1)
        Bo[:, i], Ho[:, i], mo[i] = B, H, m
        return Bo.reshape((3,) + shape), Ho.reshape((3,) + shape), mo.reshape(shape)
