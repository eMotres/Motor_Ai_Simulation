# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""Quadratic elements on an EXTRUDED mesh: numbering, constraints, matrices, and a multilevel solver for them.

Every solid of our machines is a prism along the shaft, so the mesh is a triangulated cross-section times a list of ``z`` levels.  The elements
are the prisms themselves (not three tetrahedra each), with the full tensor product of quadratic functions in the plane and quadratic functions
along ``z``: 18 nodes, the same number of unknowns as quadratic tetrahedra on the split prisms, no preferred diagonal, and a matrix that is made
of 2-D blocks.  That structure is used everywhere here:

* unknowns are numbered level by level; the sparsity pattern of the 2-D mesh is found once and every 3-D position follows from it by a formula;
* a part of the machine that is linear is assembled from two 2-D matrices per slab (:meth:`PrismSpace.add_linear`); only saturating iron
  needs element matrices (:meth:`PrismSpace.add_blocks`);
* the preconditioner (:class:`Multilevel`) works in three nested spaces of the same mesh: the full one, where every vertical line of nodes is solved
  exactly (thin slabs at the stack end couple along ``z`` far more strongly than across), colour after colour; linear in the plane and quadratic along
  ``z``, where every plane is solved exactly (thick slabs of air couple the other way round); and linear in all directions, factorised, one eighth of
  the unknowns.

Constraints: ``u(slave) = sign * u(master)`` (sector cuts, a rotated rotor) and ``u = 0``.  They are applied to the numbering, so the matrix
never holds a constrained unknown.

Units: metres.
"""
from __future__ import annotations

import copy
import math
import os
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
import scipy.sparse as sp
from scipy.linalg.lapack import spbtrf, spbtrs

__all__ = ["PrismSpace", "PlaneSpace", "Patch", "Multilevel", "Direct", "NotPositive", "pcg", "TRI_L", "TRI_W", "GZ", "GW"]

# ── reference element ────────────────────────────────────────────────────────────────────────────────────────────────

#: 6-point rule of degree 4 on the triangle: barycentric points, weights that sum to 1
_a, _b = 0.445948490915965, 0.091576213509771
TRI_L = np.array([[_a, _a, 1 - 2 * _a], [_a, 1 - 2 * _a, _a], [1 - 2 * _a, _a, _a], [_b, _b, 1 - 2 * _b], [_b, 1 - 2 * _b, _b], [1 - 2 * _b, _b, _b]])
TRI_W = np.array([0.223381589678011] * 3 + [0.109951743655322] * 3)
#: 3 Gauss points on (0, 1)
GZ = 0.5 + 0.5 * np.array([-math.sqrt(0.6), 0.0, math.sqrt(0.6)])
GW = np.array([5.0, 8.0, 5.0]) / 18.0

_EDGE = ((0, 1), (1, 2), (2, 0))


def _tri_p2(L: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """``(phi (q, 6), dphi/dlambda (q, 6, 3))``: three vertices, then the midpoints of the edges 01, 12, 20."""
    q = len(L)
    f, d = np.empty((q, 6)), np.zeros((q, 6, 3))
    for i in range(3):
        f[:, i] = L[:, i] * (2 * L[:, i] - 1)
        d[:, i, i] = 4 * L[:, i] - 1
    for e, (i, j) in enumerate(_EDGE):
        f[:, 3 + e] = 4 * L[:, i] * L[:, j]
        d[:, 3 + e, i] = 4 * L[:, j]
        d[:, 3 + e, j] = 4 * L[:, i]
    return f, d


def _line_p2(s: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    s = np.asarray(s, float)
    return np.stack([(1 - s) * (1 - 2 * s), 4 * s * (1 - s), s * (2 * s - 1)], 1), np.stack([4 * s - 3, 4 - 8 * s, 4 * s - 1], 1)


PHI, _DPHI_L = _tri_p2(TRI_L)
CHI, DCHI = _line_p2(GZ)
#: exact 1-D matrices on (0, 1): mass and stiffness of the quadratic line
_M1 = np.array([[4.0, 2.0, -1.0], [2.0, 16.0, 2.0], [-1.0, 2.0, 4.0]]) / 30.0
_S1 = np.array([[7.0, -8.0, 1.0], [-8.0, 16.0, -8.0], [1.0, -8.0, 7.0]]) / 3.0
#: linear functions in terms of the quadratic nodes: triangle (6, 3) and line (3, 2)
_P2D = np.array([[1, 0, 0], [0, 1, 0], [0, 0, 1], [0.5, 0.5, 0], [0, 0.5, 0.5], [0.5, 0, 0.5]], float)
_P1D = np.array([[1, 0], [0.5, 0.5], [0, 1]], float)


# ── the pattern of an extruded operator ──────────────────────────────────────────────────────────────────────────────

class _Pattern:
    """CSR structure of an operator on (2-D nodes) x (levels), numbered level by level.  ``step`` = levels per slab (2 quadratic, 1 linear)."""

    def __init__(self, conn: np.ndarray, sign: np.ndarray, n2: int, n_slab: int, step: int, first: int, last: int):
        """``conn`` (nloc, T) reduced 2-D numbers, -1 = constrained to zero; ``sign`` the same shape; levels ``first .. last - 1`` are unknown."""
        nloc, T = conn.shape
        self.nloc, self.n2, self.n_slab, self.step, self.first, self.last = nloc, int(n2), int(n_slab), int(step), int(first), int(last)
        self.nl = self.last - self.first
        r, c = np.repeat(conn, nloc, axis=0), np.tile(conn, (nloc, 1))                    # local pair (a, b) -> row a * nloc + b
        ok = (r >= 0) & (c >= 0)
        key = np.where(ok, r.astype(np.int64) * n2 + c, -1).ravel()
        uniq, inv = np.unique(key, return_inverse=True)
        drop = bool(uniq.size and uniq[0] < 0)
        uniq = uniq[1:] if drop else uniq
        self.nnz2 = int(uniq.size)
        pos = inv.reshape(nloc * nloc, T) - (1 if drop else 0)
        self.pos2 = np.where(pos >= 0, pos, self.nnz2).astype(np.int64)                   # the last bin collects what is constrained away
        self.sgn2 = (np.repeat(sign, nloc, axis=0) * np.tile(sign, (nloc, 1))).astype(float)
        row, self.col2 = uniq // n2, (uniq % n2).astype(np.int64)
        self.row2 = row
        self.deg = np.bincount(row, minlength=n2)
        self.start = np.concatenate([[0], np.cumsum(self.deg)])
        self._deg_r, self._sa_r = self.deg[row], self.start[row]
        self._j = np.arange(self.nnz2) - self._sa_r
        # levels a level couples with
        lo, hi = [], []
        for l in range(self.first, self.last):
            k0 = max((l - 1) // step if l % step == 0 else l // step, 0)
            k1 = min(l // step, n_slab - 1)
            lo.append(max(k0 * step, self.first)); hi.append(min((k1 + 1) * step, self.last - 1))
        self.mlo, self.cnt = np.array(lo), np.array(hi) - np.array(lo) + 1
        self.lstart = np.concatenate([[0], np.cumsum(self.cnt)]) * self.nnz2
        self.nnz = int(self.lstart[-1])
        self.n = self.n2 * self.nl

    def where(self, l: int, m: int) -> np.ndarray:
        """Positions in ``data`` of the 2-D pattern's entries for the level pair ``(l, m)``."""
        i = l - self.first
        return self.lstart[i] + self.cnt[i] * self._sa_r + (m - self.mlo[i]) * self._deg_r + self._j

    def matrix(self, data: np.ndarray) -> sp.csr_matrix:
        if not hasattr(self, "_indices"):
            big = self.nnz > 2 ** 31 - 2
            it = np.int64 if big else np.int32
            ind = np.empty(self.nnz, it)
            ptr = np.empty(self.n + 1, np.int64)
            for i in range(self.nl):
                for m in range(self.mlo[i], self.mlo[i] + self.cnt[i]):
                    ind[self.where(i + self.first, m)] = (m - self.first) * self.n2 + self.col2
                ptr[i * self.n2:(i + 1) * self.n2] = self.lstart[i] + self.cnt[i] * self.start[:-1]
            ptr[-1] = self.nnz
            self._indices, self._indptr = ind, ptr.astype(it)
        return sp.csr_matrix((data, self._indices, self._indptr), shape=(self.n, self.n), copy=False)

    def forget(self) -> None:
        """Drop the index arrays of the matrices; :meth:`matrix` and :meth:`planes` make them again."""
        for name in ("_indices", "_indptr", "_plane_ind", "_plane_ptr"):
            self.__dict__.pop(name, None)

    def gather(self, values: np.ndarray, sub: Optional[np.ndarray] = None) -> np.ndarray:
        """``values`` (nloc * nloc, T) of a 2-D element matrix -> the entries of the 2-D pattern."""
        pos, sg = (self.pos2, self.sgn2) if sub is None else (self.pos2[:, sub], self.sgn2[:, sub])
        return np.bincount(pos.ravel(), (values * sg).ravel(), self.nnz2 + 1)[:-1]

    def add(self, data: np.ndarray, l: int, m: int, entries: np.ndarray) -> None:
        if self.first <= l < self.last and self.first <= m < self.last:
            data[self.where(l, m)] += entries

    def planes(self, data: np.ndarray) -> sp.csr_matrix:
        """Block-diagonal matrix of 2-D matrices of this pattern, one row of ``data`` each."""
        k = len(data)
        if getattr(self, "_plane_ptr", None) is None or len(self._plane_ptr) != k * self.n2 + 1:
            self._plane_ind = (np.arange(k)[:, None] * self.n2 + self.col2).ravel().astype(np.int32)
            self._plane_ptr = np.append((np.arange(k)[:, None] * self.nnz2 + self.start[:-1]).ravel(), k * self.nnz2).astype(np.int32)
        return sp.csr_matrix((data.ravel(), self._plane_ind, self._plane_ptr), shape=(k * self.n2,) * 2, copy=False)


# ── the space ────────────────────────────────────────────────────────────────────────────────────────────────────────

class PrismSpace:
    """Quadratic functions on a triangulation times ``z`` levels, with the coarser spaces of the same mesh for the solver.

    ``p`` (2, V) and ``z`` in metres.  ``ties`` = ``(slaves, masters, signs)`` vertex numbers; two tied vertices joined by an edge tie its
    midpoint too.  ``zero`` marks vertices held at 0 (an edge between two of them on the boundary is held too).  ``zero_bottom`` / ``zero_top``
    hold the first / last level; otherwise that face is natural.  ``slip`` = ``(vertices (2, n), their signs, edges by their ends (2, 2, m), their signs)``:
    further ties across a line on which the mesh is torn, see :mod:`rotation`; :meth:`with_slip` gives the same elements with others."""

    def __init__(self, p: np.ndarray, t: np.ndarray, z: Sequence[float], *, ties: Optional[Tuple[np.ndarray, np.ndarray, np.ndarray]] = None,
                 zero: Optional[np.ndarray] = None, zero_bottom: bool = False, zero_top: bool = True, slip: Optional[Tuple[np.ndarray, ...]] = None):
        self.p, self.t = np.asarray(p, float), np.asarray(t, np.int64)
        self.z = np.asarray(z, float)
        self.h = np.diff(self.z)
        if np.any(self.h <= 0.0):
            raise ValueError("z levels must rise")
        self.n_slab, self.V, self.T = len(self.h), self.p.shape[1], self.t.shape[1]
        q = self.p[:, self.t]
        e1, e2 = q[:, 1] - q[:, 0], q[:, 2] - q[:, 0]
        det = e1[0] * e2[1] - e1[1] * e2[0]
        if np.any(det <= 0.0):
            raise ValueError("triangles must be positively oriented")
        self.area = 0.5 * det
        #: gradients of the barycentric coordinates (3, 2, T)
        g1 = np.stack([e2[1], -e2[0]]) / det
        g2 = np.stack([-e1[1], e1[0]]) / det
        self.dlam = np.stack([-(g1 + g2), g1, g2])
        # edges, each from the lower to the higher vertex number
        ev = np.stack([np.stack([self.t[i], self.t[j]]) for i, j in _EDGE], 1)            # (2, 3, T)
        self.edge_sign = np.where(ev[0] < ev[1], 1.0, -1.0)
        s = np.sort(ev, axis=0)
        key = s[0].astype(np.int64) * self.V + s[1]
        uniq, inv, count = np.unique(key.ravel(), return_inverse=True, return_counts=True)
        self.edges = np.stack([uniq // self.V, uniq % self.V])
        self.tri_edges = inv.reshape(3, self.T)
        self.E, self._edge_key = uniq.size, uniq
        self.boundary_edge = count == 1
        self.N2 = self.V + self.E
        self.conn = np.vstack([self.t, self.V + self.tri_edges])
        self.zero_bottom, self.zero_top, self.ties, self.zero, self.slip = bool(zero_bottom), bool(zero_top), ties, zero, slip
        self._number()
        #: gradients of the quadratic functions at the 6 points: (6 points, 2, 6 functions, T)
        self.dphi = np.einsum("qak,kdT->qdaT", _DPHI_L, self.dlam)
        self._S2 = np.einsum("q,qdaT,qdbT->abT", TRI_W, self.dphi, self.dphi) * self.area
        self._M2 = np.einsum("q,qa,qb->ab", TRI_W, PHI, PHI)[:, :, None] * self.area

    # ── constraints ──
    def _number(self) -> None:
        self._constrain(self.ties, np.zeros(self.V, bool) if self.zero is None else np.asarray(self.zero, bool))
        first, last = (1 if self.zero_bottom else 0), 2 * self.n_slab + (0 if self.zero_top else 1)
        self.fine = _Pattern(self.red2[self.conn], self.sgn2[self.conn], self.n2, self.n_slab, 2, first, last)
        cfirst, clast = (1 if self.zero_bottom else 0), self.n_slab + (0 if self.zero_top else 1)
        self.coarse = _Pattern(self.red1[self.t], self.sgn2[self.t], self.n1, self.n_slab, 1, cfirst, clast)
        self.n = self.fine.n

    def with_slip(self, slip: Optional[Tuple[np.ndarray, ...]]) -> "PrismSpace":
        """The same elements tied together another way: only the numbers of the unknowns and the patterns of the matrices are new."""
        other = copy.copy(self)
        other.slip = slip
        other._number()
        return other

    def forget(self) -> None:
        self.fine.forget()
        self.coarse.forget()

    def _constrain(self, ties, zero: np.ndarray) -> None:
        from .band import SignedUF
        uf = SignedUF(self.N2)
        zero2 = np.zeros(self.N2, bool)
        zero2[:self.V] = zero
        both = zero[self.edges[0]] & zero[self.edges[1]] & self.boundary_edge
        zero2[self.V:][both] = True
        if ties is not None and len(ties[0]):
            sl, ma, sg = (np.asarray(a) for a in ties)
            for a, b, s in zip(sl.tolist(), ma.tolist(), np.broadcast_to(sg, sl.shape).tolist()):
                if a == b:
                    zero2[a] |= s < 0                                     # tied to its own negative: the axis of an anti-periodic sector
                elif not uf.union(int(a), int(b), int(s)):
                    raise ValueError("contradictory ties at vertex %d" % a)
            img, isg = np.full(self.V, -1, np.int64), np.ones(self.V)
            img[sl], isg[sl] = ma, sg
            on = (img[self.edges[0]] >= 0) & (img[self.edges[1]] >= 0)
            for e in np.flatnonzero(on):
                a, b = self.edges[:, e]
                if isg[a] != isg[b]:
                    continue                                              # an edge between two different kinds of ties is not a tied edge
                f = self.edge_number(img[a], img[b])
                if f is None:
                    if self.boundary_edge[e]:
                        raise ValueError("the tied edge %d-%d has no partner" % (a, b))
                    continue
                if f != e and not uf.union(int(self.V + e), int(self.V + f), int(isg[a])):
                    raise ValueError("contradictory ties at edge %d-%d" % (a, b))
        if self.slip is not None:
            vert, vs, edge, es = self.slip
            for a, b, q in zip(vert[0].tolist(), vert[1].tolist(), np.asarray(vs, int).tolist()):
                if not uf.union(a, b, q):
                    raise ValueError("contradictory ties at vertex %d of the slip line" % a)
            for (a, b), (c, d), q in zip(edge[0].T.tolist(), edge[1].T.tolist(), np.asarray(es, int).tolist()):
                e, f = self.edge_number(a, b), self.edge_number(c, d)
                if e is None or f is None:
                    raise ValueError("the slip line has no edge between %d-%d and %d-%d" % (a, b, c, d))
                if not uf.union(self.V + e, self.V + f, q):
                    raise ValueError("contradictory ties at edge %d-%d of the slip line" % (a, b))
        root, sign = uf.classes()
        dead = np.zeros(self.N2, bool)
        np.logical_or.at(dead, root, zero2)
        free = ~dead[root]
        roots = np.unique(root[free])
        number = np.full(self.N2, -1, np.int64)
        number[roots] = np.arange(roots.size)
        self.red2 = np.where(free, number[root], -1)
        self.sgn2 = np.asarray(sign, float)
        self.n2 = int(roots.size)
        vr = np.unique(self.red2[:self.V][self.red2[:self.V] >= 0])
        n1 = np.full(self.n2, -1, np.int64)
        n1[vr] = np.arange(vr.size)
        self.red1 = np.where(self.red2[:self.V] >= 0, n1[np.maximum(self.red2[:self.V], 0)], -1)
        self.n1 = int(vr.size)

    def edge_number(self, a: int, b: int) -> Optional[int]:
        k = min(a, b) * self.V + max(a, b)
        i = int(np.searchsorted(self._edge_key, k))
        return i if i < self.E and self._edge_key[i] == k else None

    # ── vectors ──
    def full(self, x: np.ndarray) -> np.ndarray:
        """Unknowns -> values on all levels and 2-D nodes, ``(2 n_slab + 1, N2)``."""
        f = self.fine
        out = np.zeros((2 * self.n_slab + 1, self.N2))
        free = self.red2 >= 0
        out[f.first:f.last, free] = x.reshape(f.nl, self.n2)[:, self.red2[free]] * self.sgn2[free]
        return out

    def reduce(self, r: np.ndarray) -> np.ndarray:
        """The transpose of :meth:`full`: nodal loads -> loads on the unknowns."""
        f = self.fine
        free = np.flatnonzero(self.red2 >= 0)
        red, sg = self.red2[free], self.sgn2[free]
        return np.concatenate([np.bincount(red, r[l, free] * sg, self.n2) for l in range(f.first, f.last)])

    def gradient(self, u: np.ndarray, slabs: Sequence[int], tri: np.ndarray) -> np.ndarray:
        """Gradient of the nodal field ``u`` (from :meth:`full`) at the 18 points of every prism: ``(3, slabs, 3 z-points, 6 points, T)``."""
        k = np.asarray(slabs)
        ue = np.stack([u[2 * k + c][:, self.conn[:, tri]] for c in range(3)])              # (3, K, 6, T)
        uz = np.einsum("gc,cKaT->KgaT", CHI, ue, optimize=True)
        dz = np.einsum("gc,cKaT->KgaT", DCHI, ue, optimize=True) / self.h[k][:, None, None, None]
        out = np.empty((3, len(k), 3, 6, len(tri)))
        out[:2] = np.einsum("qdaT,KgaT->dKgqT", self.dphi[:, :, :, tri], uz, optimize=True)
        out[2] = np.einsum("qa,KgaT->KgqT", PHI, dz, optimize=True)
        return out

    def load(self, F: np.ndarray, slabs: Sequence[int], tri: np.ndarray) -> np.ndarray:
        """``integral(F . grad N)`` of a field given at the points as :meth:`gradient` returns it -> nodal loads ``(levels, N2)``."""
        k = np.asarray(slabs)
        w = GW[:, None, None] * TRI_W[None, :, None] * self.area[tri][None, None, :]
        a = np.einsum("qdaT,dKgqT,gqT->KgaT", self.dphi[:, :, :, tri], F[:2], w, optimize=True) * self.h[k][:, None, None, None]
        b = np.einsum("qa,KgqT,gqT->KgaT", PHI, F[2], w, optimize=True)
        r = np.einsum("gc,KgaT->cKaT", CHI, a, optimize=True) + np.einsum("gc,KgaT->cKaT", DCHI, b, optimize=True)
        out = np.zeros((2 * self.n_slab + 1, self.N2))
        idx = self.conn[:, tri].ravel()
        for i, s in enumerate(k):
            for c in range(3):
                out[2 * s + c] += np.bincount(idx, r[c, i].ravel(), self.N2)
        return out

    def weights(self, slabs: Sequence[int], tri: np.ndarray) -> np.ndarray:
        """Volume weight of every point ``(slabs, 3, 6, T)``."""
        return self.h[np.asarray(slabs)][:, None, None, None] * GW[None, :, None, None] * TRI_W[None, None, :, None] * self.area[tri][None, None, None, :]

    # ── matrices ──
    def new(self) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Empty value arrays: the operator; the same on the functions linear in all directions; and its blocks within each level on the functions
        that are linear in the plane and quadratic along ``z`` (one row per level)."""
        return np.zeros(self.fine.nnz), np.zeros(self.coarse.nnz), np.zeros((self.fine.nl, self.coarse.nnz2))

    def _add_planes(self, data: np.ndarray, slab: int, entries) -> None:
        for c in range(3):
            l = 2 * slab + c - self.fine.first
            if 0 <= l < self.fine.nl:
                data[l] += entries(c)

    def add_linear(self, data: Tuple[np.ndarray, np.ndarray, np.ndarray], slab: int, mu: np.ndarray, mu_z: np.ndarray) -> None:
        """``integral(mu grad_t u . grad_t v + mu_z u_z v_z)`` over one slab, one value per triangle: two 2-D matrices, no element loop."""
        h = self.h[slab]
        S, M = self.fine.gather((self._S2 * mu).reshape(36, -1)), self.fine.gather((self._M2 * mu_z).reshape(36, -1))
        for c in range(3):
            for d in range(3):
                self.fine.add(data[0], 2 * slab + c, 2 * slab + d, h * _M1[c, d] * S + _S1[c, d] / h * M)
        sc = np.einsum("ai,abT,bj->ijT", _P2D, self._S2, _P2D, optimize=True) * mu
        mc = np.einsum("ai,abT,bj->ijT", _P2D, self._M2, _P2D, optimize=True) * mu_z
        S, M = self.coarse.gather(sc.reshape(9, -1)), self.coarse.gather(mc.reshape(9, -1))
        m1, s1 = _P1D.T @ _M1 @ _P1D, _P1D.T @ _S1 @ _P1D
        for c in range(2):
            for d in range(2):
                self.coarse.add(data[1], slab + c, slab + d, h * m1[c, d] * S + s1[c, d] / h * M)
        self._add_planes(data[2], slab, lambda c: h * _M1[c, c] * S + _S1[c, c] / h * M)

    def blocks(self, tri: np.ndarray) -> np.ndarray:
        """Gradients of the 18 functions at the 18 points for the triangles ``tri``, on a slab of unit height: ``(T, 54, 18)``."""
        n = len(tri)
        G = np.empty((n, 3, 6, 3, 3, 6))                                                    # T, z-point, point, direction, line function, 2-D function
        G[:, :, :, :2] = np.einsum("gc,qdaT->Tgqdca", CHI, self.dphi[:, :, :, tri], optimize=True)
        G[:, :, :, 2] = np.einsum("gc,qa->gqca", DCHI, PHI)[None]
        return G.reshape(n, 54, 18)

    def add_blocks(self, data: Tuple[np.ndarray, np.ndarray, np.ndarray], slab: int, tri: np.ndarray, G: np.ndarray, D: np.ndarray) -> None:
        """``integral(grad v . D grad u)`` over one slab with a full symmetric tensor ``D`` (3, 3, 3 z-points, 6 points, T) at every point."""
        Patch(self, [slab], tri, G).add(data, D[:, :, None])

    def in_plane(self) -> sp.csr_matrix:
        """Linear -> quadratic functions of the cross-section, on the unknowns of one level ``(n2, n1)``."""
        r, k, v = [], [], []
        ver = np.flatnonzero(self.red2[:self.V] >= 0)
        r.append(self.red2[ver]); k.append(self.red1[ver]); v.append(np.ones(ver.size))
        em = self.V + np.arange(self.E)
        for i in range(2):
            a = self.edges[i]
            ok = (self.red2[em] >= 0) & (self.red1[a] >= 0)
            r.append(self.red2[em][ok]); k.append(self.red1[a][ok]); v.append(0.5 * (self.sgn2[em] * self.sgn2[a])[ok])
        r, k, v = np.concatenate(r), np.concatenate(k), np.concatenate(v)
        # a tied node appears once per copy, always with the same weight
        _u, first = np.unique(r * self.n1 + k, return_index=True)
        return sp.csr_matrix((v[first], (r[first], k[first])), shape=(self.n2, self.n1))

    def along(self) -> sp.csr_matrix:
        """Linear -> quadratic functions along ``z``, on the levels that are unknown."""
        f, c = self.fine, self.coarse
        L = sp.lil_matrix((2 * self.n_slab + 1, self.n_slab + 1))
        for i in range(self.n_slab + 1):
            L[2 * i, i] = 1.0
        for i in range(self.n_slab):
            L[2 * i + 1, i] = L[2 * i + 1, i + 1] = 0.5
        return L.tocsr()[f.first:f.last, c.first:c.last]

    def prolongation(self) -> sp.csr_matrix:
        """Linear functions -> quadratic functions of the same mesh, on the unknowns."""
        return sp.kron(self.along(), self.in_plane(), format="csr")

    # ── values at points ──
    def finder(self):
        """``f(x, y) -> triangle`` (-1 outside), through scipy's Delaunay-free grid search on the triangles' boxes."""
        if not hasattr(self, "_finder"):
            self._finder = _TriFinder(self.p, self.t, self.dlam)
        return self._finder


class PlaneSpace(PrismSpace):
    """The cross-section alone: quadratic functions in the plane that are the same at every height.  To whoever reads a field from it, it is one slab of the
    height ``h`` with its three levels and its three points along ``z``; the unknowns and the matrix are those of the plane, a third and a ninth."""

    def __init__(self, p: np.ndarray, t: np.ndarray, h: float, *, ties=None, zero=None, slip=None):
        super().__init__(p, t, [0.0, h], ties=ties, zero=zero, zero_top=False, slip=slip)

    def _number(self) -> None:
        self._constrain(self.ties, np.zeros(self.V, bool) if self.zero is None else np.asarray(self.zero, bool))
        self.fine = self.coarse = _Pattern(self.red2[self.conn], self.sgn2[self.conn], self.n2, 1, 2, 0, 1)
        self.n = self.n2

    def full(self, x: np.ndarray) -> np.ndarray:
        out = np.zeros(self.N2)
        free = self.red2 >= 0
        out[free] = x[self.red2[free]] * self.sgn2[free]
        return np.stack([out] * 3)

    def reduce(self, r: np.ndarray) -> np.ndarray:
        free = np.flatnonzero(self.red2 >= 0)
        return np.bincount(self.red2[free], r[:, free].sum(0) * self.sgn2[free], self.n2)

    def gradient(self, u: np.ndarray, slabs: Sequence[int], tri: np.ndarray) -> np.ndarray:
        out = np.zeros((3, 1, 3, 6, len(tri)))
        out[:2] = np.einsum("qdaT,aT->dqT", self.dphi[:, :, :, tri], u[0][self.conn[:, tri]], optimize=True)[:, None, None]
        return out

    def load(self, F: np.ndarray, slabs: Sequence[int], tri: np.ndarray) -> np.ndarray:
        mean = np.einsum("g,dgqT->dqT", GW, F[:2, 0]) * (TRI_W[:, None] * self.area[tri] * self.h[0])
        out = np.zeros((3, self.N2))
        out[0] = np.bincount(self.conn[:, tri].ravel(), np.einsum("qdaT,dqT->aT", self.dphi[:, :, :, tri], mean, optimize=True).ravel(), self.N2)
        return out

    def new(self) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        return np.zeros(self.fine.nnz), np.zeros(0), np.zeros(0)

    def add_linear(self, data, slab: int, mu: np.ndarray, mu_z: np.ndarray) -> None:
        data[0][:] += self.h[0] * self.fine.gather((self._S2 * mu).reshape(36, -1))

    def blocks(self, tri: np.ndarray) -> np.ndarray:
        """Gradients of the 6 functions at the 6 points for the triangles ``tri``: ``(T, 12, 6)``."""
        return self.dphi[:, :, :, tri].transpose(3, 0, 1, 2).reshape(len(tri), 12, 6)


class Patch:
    """The prisms ``(slabs, tri)`` of one part of the iron.  Their blocks are added again and again, so the entries of the matrices they reach are found once:
    ``reach[i]`` = positions in the values of matrix ``i`` (:meth:`PrismSpace.new`), no position twice."""

    def __init__(self, space: PrismSpace, slabs: Sequence[int], tri: np.ndarray, G: Optional[np.ndarray] = None):
        self.space, self.slabs, self.tri = space, [int(k) for k in slabs], np.asarray(tri)
        self.G, self.reach = space.blocks(self.tri) if G is None else G, []
        self.flat = isinstance(space, PlaneSpace)
        if self.flat:
            self._fine = self._entries(space.fine, 1, 2)
            return
        self._fine, self._linear = self._entries(space.fine, 3, 2), self._entries(space.coarse, 2, 1)
        c, f = space.coarse, space.fine
        used, loc, _rows = self._linear
        levels = sorted({2 * k + e - f.first for k in self.slabs for e in range(3)} & set(range(f.nl)))
        self._plane = {l: i for i, l in enumerate(levels)}
        self.reach.append((np.array(levels)[:, None] * c.nnz2 + used).ravel())

    def _entries(self, pat: _Pattern, n: int, step: int):
        """The 2-D entries these triangles reach, the place of every local pair among them (the last one collects what is held at zero), and the row of the
        level pairs of every slab in the table that is added to the matrix in one go."""
        pos = pat.pos2[:, self.tri]
        used = np.unique(pos)
        used = used[used < pat.nnz2]
        loc = np.where(pos < pat.nnz2, np.searchsorted(used, pos), used.size).ravel()
        rows: Dict[Tuple[int, int], int] = {}
        for k in self.slabs:
            for c in range(n):
                for d in range(n):
                    l, m = step * k + c, step * k + d
                    if pat.first <= l < pat.last and pat.first <= m < pat.last:
                        rows.setdefault((l, m), len(rows))
        self.reach.append(np.concatenate([pat.where(l, m)[used] for l, m in rows] or [np.zeros(0, np.int64)]))
        return used, loc, rows

    def add(self, data: Tuple[np.ndarray, ...], D: np.ndarray) -> None:
        """``integral(grad v . D grad u)`` with the tensors ``D`` ``(3, 3, slabs, 3 z-points, 6 points, T)``."""
        s, n = self.space, self.tri.size
        area = s.area[self.tri]
        if self.flat:
            W = (D[:2, :2, 0, 1] * (TRI_W[:, None] * area * s.h[0])).transpose(3, 2, 0, 1).reshape(n * 6, 2, 2)
            K = np.matmul(self.G.transpose(0, 2, 1), np.matmul(W, self.G.reshape(n * 6, 2, 6)).reshape(n, 12, 6))
            data[0][self.reach[0]] += self._gather(s.fine, self._fine, K)[:-1]
            return
        T0, T1 = np.zeros((len(self._fine[2]), self._fine[0].size + 1)), np.zeros((len(self._linear[2]), self._linear[0].size + 1))
        T2, P = np.zeros((len(self._plane), T1.shape[1])), np.einsum("ce,ai->caei", _P1D, _P2D).reshape(18, 6)
        for i, k in enumerate(self.slabs):
            u = np.array([1.0, 1.0, 1.0 / s.h[k]])
            W = (D[:, :, i] * (GW[:, None, None] * TRI_W[None, :, None] * area * s.h[k]) * u[:, None, None, None, None] * u[None, :, None, None, None])
            K = np.matmul(self.G.transpose(0, 2, 1), np.matmul(W.transpose(4, 2, 3, 0, 1).reshape(n * 18, 3, 3), self.G.reshape(n * 18, 3, 18)).reshape(n, 54, 18))
            K1 = np.matmul(P.T, np.matmul(K, P))                                              # the functions linear in all directions
            for c in range(2):
                for d in range(2):
                    row = self._linear[2].get((k + c, k + d))
                    if row is not None:
                        T1[row] += self._gather(s.coarse, self._linear, K1[:, 3 * c:3 * c + 3, 3 * d:3 * d + 3])
            for c in range(3):
                for d in range(3):
                    row = self._fine[2].get((2 * k + c, 2 * k + d))
                    if row is not None:
                        T0[row] += self._gather(s.fine, self._fine, K[:, 6 * c:6 * c + 6, 6 * d:6 * d + 6])
                row = self._plane.get(2 * k + c - s.fine.first)
                if row is not None:
                    T2[row] += self._gather(s.coarse, self._linear, np.matmul(_P2D.T, np.matmul(K[:, 6 * c:6 * c + 6, 6 * c:6 * c + 6], _P2D)))
        for to, at, v in zip(data, self.reach, (T0, T1, T2)):
            to.reshape(-1)[at] += v[:, :-1].ravel()

    def _gather(self, pat: _Pattern, part, K: np.ndarray) -> np.ndarray:
        used, loc, _rows = part
        return np.bincount(loc, (K.reshape(self.tri.size, -1).T * pat.sgn2[:, self.tri]).ravel(), used.size + 1)


class _TriFinder:
    """Which triangle holds a point: a uniform grid over the boxes of the triangles, then the barycentric test."""

    def __init__(self, p: np.ndarray, t: np.ndarray, dlam: np.ndarray):
        self.p, self.t, self.dlam = p, t, dlam
        q = p[:, t]
        self.lo, self.hi = q.min(1), q.max(1)
        self.x0 = p.min(1)
        span = p.max(1) - self.x0
        # cells about as large as the median triangle, but never more than a few million
        med = float(np.median(self.hi - self.lo))
        self.n = np.maximum(np.minimum(np.ceil(span / max(med, 1e-12)).astype(int), 1500), 1)
        self.d = span / self.n
        i0 = np.clip(((self.lo - self.x0[:, None]) / self.d[:, None]).astype(int), 0, (self.n - 1)[:, None])
        i1 = np.clip(((self.hi - self.x0[:, None]) / self.d[:, None]).astype(int), 0, (self.n - 1)[:, None])
        nx, ny = i1[0] - i0[0] + 1, i1[1] - i0[1] + 1
        cnt = nx * ny
        tri = np.repeat(np.arange(t.shape[1]), cnt)
        off = np.arange(cnt.sum()) - np.repeat(np.cumsum(cnt) - cnt, cnt)
        cx, cy = i0[0][tri] + off % nx[tri], i0[1][tri] + off // nx[tri]
        cell = cx * self.n[1] + cy
        o = np.argsort(cell, kind="stable")
        self.items, self.ptr = tri[o], np.searchsorted(cell[o], np.arange(self.n[0] * self.n[1] + 1))

    def __call__(self, x: np.ndarray, y: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
        """``(triangle, barycentric (3, n))``; the triangle with the largest smallest coordinate, -1 where that is below -1e-6."""
        x, y = np.asarray(x, float).ravel(), np.asarray(y, float).ravel()
        c = np.clip(((np.stack([x, y]) - self.x0[:, None]) / self.d[:, None]).astype(int), 0, (self.n - 1)[:, None])
        cell = c[0] * self.n[1] + c[1]
        cnt = self.ptr[cell + 1] - self.ptr[cell]
        pt = np.repeat(np.arange(x.size), cnt)
        tri = self.items[np.repeat(self.ptr[cell], cnt) + np.arange(cnt.sum()) - np.repeat(np.cumsum(cnt) - cnt, cnt)]
        lam = self.bary(tri, x[pt], y[pt])
        m = lam.min(0)
        o = np.lexsort((-m, pt))
        first = np.unique(pt[o], return_index=True)
        best, val = np.full(x.size, -1), np.full((3, x.size), np.nan)
        k = o[first[1]]
        good = m[k] > -1e-6
        best[first[0][good]] = tri[k[good]]
        val[:, first[0][good]] = lam[:, k[good]]
        return best, val

    def bary(self, tri, x, y):
        v0 = self.p[:, self.t[0, tri]]
        dx, dy = x - v0[0], y - v0[1]
        g = self.dlam[:, :, tri]
        lam = g[:, 0] * dx + g[:, 1] * dy
        lam[0] += 1.0
        return lam


# ── the solver ───────────────────────────────────────────────────────────────────────────────────────────────────────

class _Lines:
    """The vertical lines of nodes, every line solved exactly, colour after colour: no two lines of one colour share a triangle, so they do not see each other
    and are solved all at once.  In single precision: half the numbers to carry to and fro, and a preconditioner needs no better.

    ``order``: the unknown at every place of the new order, by colour, node, level; ``back``: the way back."""

    def __init__(self, pat: _Pattern):
        nl, n2 = pat.nl, pat.n2
        colour = self._colours(pat)
        node = np.argsort(colour, kind="stable")
        place = np.empty(n2, np.int64)
        place[node] = np.arange(n2)
        self.order = (node[:, None] + n2 * np.arange(nl)).ravel()
        self.back = (nl * place + np.arange(nl)[:, None]).ravel()
        ends = np.concatenate([[0], np.cumsum(np.bincount(colour))])
        self.colours, self.span = ends.size - 1, [slice(nl * a, nl * b) for a, b in zip(ends[:-1], ends[1:])]
        # the pairs of levels that see each other: (level, number of its partner)
        it = np.int64 if max(pat.nnz, pat.n) > 2 ** 31 - 2 else np.int32
        i = np.repeat(np.arange(nl), pat.cnt)
        m = np.arange(i.size) - np.repeat(np.cumsum(pat.cnt) - pat.cnt, pat.cnt)
        row, col, hue = place[pat.row2], place[pat.col2], colour[pat.col2] - colour[pat.row2]

        def half(side: np.ndarray, k: int) -> Tuple[sp.csr_matrix, np.ndarray]:
            """What the lines of colour ``k`` see of the lines on one ``side``, and where its numbers stand in the matrix."""
            e = np.flatnonzero(side & (colour[pat.row2] == k))
            e = e[np.argsort(row[e], kind="stable")]
            r = row[e] - ends[k]
            deg = np.bincount(r, minlength=ends[k + 1] - ends[k])
            start = np.cumsum(deg) - deg
            to = i.size * start[r][:, None] + deg[r][:, None] * np.arange(i.size) + (np.arange(e.size) - start[r])[:, None]
            at, ind = np.empty(to.size, it), np.empty(to.size, it)
            at[to] = pat.lstart[i] + pat.cnt[i] * pat._sa_r[e][:, None] + m * pat._deg_r[e][:, None] + pat._j[e][:, None]
            ind[to] = nl * col[e][:, None] + pat.mlo[i] - pat.first + m
            ptr = np.append((i.size * start[:, None] + deg[:, None] * (np.cumsum(pat.cnt) - pat.cnt)).ravel(), to.size).astype(it)
            return sp.csr_matrix((np.zeros(to.size, np.float32), ind, ptr), shape=(deg.size * nl, pat.n)), at

        self.before, self.after = ([half(side, k) for k in range(self.colours)] for side in (hue < 0, hue > 0))
        # the lines themselves: the diagonal and two more beside it, -1 where a level has no such partner
        self._reach: Optional[Sequence[np.ndarray]] = None
        self._some: List[Tuple[np.ndarray, np.ndarray]] = []
        own = np.flatnonzero(pat.row2 == pat.col2)[node][:, None]
        lev = np.arange(nl)
        self.own = np.stack([np.where(lev + k + pat.first < pat.mlo + pat.cnt, pat.lstart[:-1] + pat.cnt * pat._sa_r[own]
                                      + (lev + k + pat.first - pat.mlo) * pat._deg_r[own] + pat._j[own], -1).ravel() for k in range(3)])

    @staticmethod
    def _colours(pat: _Pattern) -> np.ndarray:
        """Greedy, the nodes with the most neighbours first."""
        near, start = pat.col2.tolist(), pat.start.tolist()
        out = [-1] * pat.n2
        for n in np.argsort(-pat.deg, kind="stable").tolist():
            used = {out[k] for k in near[start[n]:start[n + 1]]}
            c = 0
            while c in used:
                c += 1
            out[n] = c
        return np.array(out)

    def update(self, data: np.ndarray, reach: Optional[Sequence[np.ndarray]] = None) -> None:
        """Take over the values of the matrix.  ``reach``: the only positions at which it differs from the last one given with this very list."""
        both = self.before + self.after
        if reach is None or reach is not self._reach:
            self._reach, self._some = reach, []
            for A, at in both:
                A.data = data[at].astype(np.float32)
            if reach is not None:
                on = np.zeros(data.size, bool)
                for q in reach:
                    on[q] = True
                for _A, at in both:
                    e = np.flatnonzero(on[at])
                    self._some.append((e, at[e]))
        else:
            for (A, _at), (e, at) in zip(both, self._some):
                A.data[e] = data[at]
        band = np.where(self.own < 0, 0.0, data[self.own])
        self.factor, wrong = spbtrf(band.astype(np.float32), lower=1)
        if wrong:
            raise ValueError("the operator is not positive definite")

    def relax(self, k: int, b: np.ndarray, x: np.ndarray, first: bool = False) -> None:
        """Solve the lines of colour ``k`` with what the others hold; ``first``: the later colours hold nothing yet."""
        a = self.span[k]
        t = b[a] - self.before[k][0] @ x
        if not first:
            t -= self.after[k][0] @ x
        x[a] = spbtrs(self.factor[:, a], t, lower=1, overwrite_b=1)[0]

    def left(self, x: np.ndarray) -> np.ndarray:
        """What a first sweep leaves of the right side: only what a later colour did to an earlier one."""
        return -np.concatenate([A @ x for A, _at in self.after])


class _Cholesky:
    """Sparse factorisation of a symmetric positive definite matrix: MKL PARDISO on the upper triangle, SuperLU where it is not available.

    One object, one PARDISO handle: a second matrix with the same pattern keeps the ordering and the symbolic step of the first.  ``single``: factors in single
    precision, for a preconditioner."""

    def __init__(self, single: bool = False):
        self._ps = self._lu = self._U = self._up = None
        self._pattern: Tuple = ()
        self.kind = np.float32 if single else np.float64
        self.name = ""

    def _open(self):
        """A PARDISO of our own.  Its wrapper looks through the whole Python installation for the library every time, unless it is told where it was."""
        if "PYPARDISO_MKL_RT" not in os.environ:
            from ..pardiso_runtime import pardiso_subprocess_env
            found = pardiso_subprocess_env({}).get("PYPARDISO_MKL_RT")
            if found:
                os.environ["PYPARDISO_MKL_RT"] = found
        from pypardiso import PyPardisoSolver
        ps = PyPardisoSolver(mtype=2)
        if self.kind is np.float32:
            ps.iparm[0], ps.iparm[1], ps.iparm[27] = 1, 2, 1                                  # with the first one set every setting counts, and 0 is what the default means
        return ps

    def factorize(self, A: sp.csr_matrix) -> None:
        pattern = (A.shape[0], A.nnz)
        try:
            from ..pardiso_threading_guard import pardiso_threading_is_safe
            if not pardiso_threading_is_safe():
                raise ImportError("unsafe MKL threading layer")
            if self._ps is None:
                self._ps, self._pattern = self._open(), ()
            if pattern != self._pattern:
                row = np.repeat(np.arange(A.shape[0]), np.diff(A.indptr))
                self._up = np.flatnonzero(A.indices >= row)
                ptr = np.concatenate([[0], np.cumsum(np.bincount(row[self._up], minlength=A.shape[0]))])
                U = sp.csr_matrix((A.data[self._up].astype(self.kind), A.indices[self._up], ptr), shape=A.shape)
                if not U.has_sorted_indices:
                    tag = sp.csr_matrix((np.arange(1.0, U.nnz + 1.0), U.indices, U.indptr), shape=A.shape)
                    tag.sort_indices()
                    order = tag.data.astype(np.int64) - 1
                    self._up = self._up[order]
                    U = sp.csr_matrix((A.data[self._up].astype(self.kind), tag.indices, tag.indptr), shape=A.shape)
                self._U = U
                self._ps.set_phase(12)
            else:
                self._U = sp.csr_matrix((A.data[self._up].astype(self.kind), self._U.indices, self._U.indptr), shape=A.shape)
                self._ps.set_phase(22)
            self._ps._call_pardiso(self._U, np.zeros((A.shape[0], 1), self.kind))
            self._ps.set_phase(33)
            self._pattern, self.name = pattern, "PARDISO, symmetric"
        except Exception:
            self.release()
            if self.kind is np.float32:                                                       # too few digits for this matrix, perhaps
                self.kind = np.float64
                return self.factorize(A)
            from scipy.sparse.linalg import splu
            self._lu, self.name = splu(A.tocsc().astype(float), permc_spec="MMD_AT_PLUS_A", diag_pivot_thresh=0.0, options={"SymmetricMode": True}), "SuperLU"

    def __call__(self, b: np.ndarray) -> np.ndarray:
        if self._ps is not None:
            return self._ps._call_pardiso(self._U, np.asfortranarray(b, self.kind))
        return self._lu.solve(np.asarray(b, float))

    def release(self) -> None:
        """PARDISO keeps its factors outside Python's memory: give them back."""
        if self._ps is not None:
            from ..pardiso_lifetime import release_pardiso
            ps, self._ps, self._U, self._up, self._pattern = self._ps, None, None, None, ()
            release_pardiso(ps)
        self._lu = None


class Direct:
    """The operator itself, factorised: for one slab (a 2-D problem), where nothing is faster."""

    #: how much of the true error the norm ``sqrt(r . M r)`` shows
    quality = 1.0

    def __init__(self, space: Optional[PrismSpace] = None):
        self.chol = _Cholesky()

    @property
    def name(self) -> str:
        return self.chol.name

    def update(self, A: sp.csr_matrix, data=None, reach=None) -> None:
        self.chol.factorize(A)

    def __call__(self, r: np.ndarray) -> np.ndarray:
        return self.chol(r)

    def release(self) -> None:
        self.chol.release()


class Multilevel:
    """One symmetric cycle through three nested spaces, for conjugate gradients.

    1. all functions: the lines of nodes colour by colour (:class:`_Lines`), once forwards before the rest and once backwards after it;
    2. linear in the plane, quadratic along ``z``: every level solved exactly in the plane, side by side.  Without this step the iteration crawls: in
       a slab much thicker than its triangles the functions of the middle level hang on their neighbours in the plane, not on their line, and the
       linear functions do not contain them (68 steps instead of 16 to 1e-5 on the thin motor with linear iron, 84 instead of 32 saturated);
    3. linear in all directions: factorised.

    It is positive definite for any material: the lines are solved exactly, and the two other steps together reach at most twice the right step."""

    #: ``sqrt(r . M r)`` is about half the true error in the energy norm (0.50 ... 0.66 with linear iron, 0.29 ... 0.59 saturated, measured)
    quality = 0.5
    #: largest eigenvalue of the operator against its blocks within the levels: that of the quadratic line element, exact for a tensor product
    PLANES = 15.0 / 7.0

    def __init__(self, space: PrismSpace):
        self.space, self.lines = space, _Lines(space.fine)
        self.P = sp.kron(sp.identity(space.fine.nl), space.in_plane(), format="csr")[self.lines.order].astype(np.float32)
        self.L = sp.kron(space.along(), sp.identity(space.n1), format="csr").astype(np.float32)
        self.Pt, self.Lt = self.P.T.tocsr(), self.L.T.tocsr()
        self.linear, self.planes = _Cholesky(single=True), _Cholesky(single=True)
        self.applied = 0

    @property
    def name(self) -> str:
        return self.linear.name

    def update(self, A: sp.csr_matrix, data: Tuple[np.ndarray, np.ndarray, np.ndarray], reach: Optional[Sequence[np.ndarray]] = None) -> None:
        s = self.space
        self.lines.update(data[0], reach)
        self.linear.factorize(s.coarse.matrix(data[1]))
        self.planes.factorize(s.coarse.planes(data[2]))

    def __call__(self, r: np.ndarray) -> np.ndarray:
        self.applied += 1
        g = self.lines
        b = r[g.order].astype(np.float32)
        x = np.zeros_like(b)
        for k in range(g.colours):
            g.relax(k, b, x, first=True)
        q = self.Pt @ g.left(x)
        x += self.P @ (self.planes(q) / np.float32(self.PLANES) + self.L @ self.linear(self.Lt @ q))
        for k in reversed(range(g.colours)):
            g.relax(k, b, x)
        return x[g.back].astype(float)

    def release(self) -> None:
        self.linear.release()
        self.planes.release()


class NotPositive(RuntimeError):
    """The preconditioner is not positive definite: conjugate gradients cannot use it."""


def pcg(A, b: np.ndarray, M, *, tol: float = 1e-8, floor: float = 0.0, below: float = math.inf, maxiter: int = 400,
        x0: Optional[np.ndarray] = None) -> Tuple[np.ndarray, Dict[str, float]]:
    """Conjugate gradients; stops on the preconditioned residual norm ``sqrt(r . M r)``, which for a good ``M`` is close to the energy norm of the
    error: at ``tol`` times its start, or at ``floor`` (absolute), and not before it is ``below`` (absolute) or a millionth of its start.  ``residual`` = that norm
    at the end."""
    x = np.zeros_like(b) if x0 is None else x0.copy()
    size = None if x0 is None else float(b @ M(b))
    r = b.copy() if x0 is None else b - A @ x
    z = M(r)
    rz = float(r @ z)
    if rz < 0.0:
        raise NotPositive("the preconditioner is not positive definite")
    ref = math.sqrt(max(rz if size is None else size, 0.0))
    if ref == 0.0:
        return x, {"iterations": 0, "residual": 0.0}
    p, it, goal = z.copy(), 0, min(max(tol * ref, floor), max(below, 1e-6 * ref))
    while math.sqrt(max(rz, 0.0)) > goal:
        if it >= maxiter:
            raise RuntimeError("the linear solver did not converge in %d steps (residual %.1e)" % (maxiter, math.sqrt(max(rz, 0.0)) / ref))
        q = A @ p
        a = rz / float(p @ q)
        x += a * p
        r -= a * q
        z = M(r)
        new = float(r @ z)
        if not new >= -1e-14 * ref * ref:
            raise NotPositive("the preconditioner is not positive definite")
        p = z + (new / rz) * p
        rz = new
        it += 1
    return x, {"iterations": it, "residual": math.sqrt(max(rz, 0.0))}
