# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""The magnets of a machine at work: what they lose for good, and the currents in them.

**Loss of remanence.**  :class:`MagnetState` holds, for every point of every magnet, the part of its remanence it still has.  The rule is that of the 2-D
solver (:class:`motor_ai_sim.simulation.demag.MagnetDemag`): the working point lies on the intrinsic curve, what is lost is read from the recoil line through
that point, and it never comes back.  The 2-D solver applies it to a field solved with stronger magnets, piece by piece, and solves again until nothing
changes; here the curve is a law of the material like that of iron (:class:`omega.FadingMagnet`), and every solved field is in balance with what it takes.  One
thing is added: a rotor that turns on brings every magnet to every place, so points at the same place of the poles share the worst of what any of them has seen
(``alike``).  That needs poles with the same triangles (:func:`motor_mesh.build_repeated_mesh_2d`).  Between poles meshed one by one the pieces would pass their
losses on to their neighbours, a triangle further with every field, and the whole magnet would fade.

**Currents.**  :class:`BlockCurrents` solves ``curl(J / sigma) = -dB/dt`` with ``J = curl T`` in blocks of finite length, whole or sliced along the shaft:
no current leaves a block.  ``dB/dt`` is that of the whole history of every point, in the rotor's own frame, where the magnets do not move: one sixth of a
period is solved, and what a pole will hold in the next ones other poles hold now (:func:`sheet_loss.sixth_turn`).  A difference between neighbouring positions
would lose 5 % of what the sixth harmonic makes and 19 % of the twelfth at 48 positions in a period.  Left out: the field of these currents themselves.  At the
frequencies of the slots the skin depth of sintered magnets is 10 mm and more; the 2-D solver, which has it, says what that costs.

Elements: second-order edge functions in the plane times quadratics along the shaft for ``T`` in the plane, quadratics times a constant for ``T`` along it.
More is not needed: any other ``T`` along the shaft can be moved into the plane without changing ``J``.  The two parts do not see each other, and along the
shaft the modes of one block separate, so a block costs a few small matrices, factorised once.

Units: SI."""
from __future__ import annotations

import math
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import scipy.linalg as sla
import scipy.sparse as sp
import scipy.sparse.linalg as spl

from .omega import MU0, FadingMagnet, OmegaModel, OmegaSolution
from .prism import GW, GZ, PHI, TRI_L, TRI_W, _DPHI_L, _line_p2

__all__ = ["MagnetState", "EdgeFunctions", "BlockCurrents", "MagnetLoss", "along_the_shaft", "later_sixths", "same_places", "curve_of"]

_EDGE = ((0, 1), (1, 2), (2, 0))


def same_places(space, sect, sec, tri: np.ndarray) -> np.ndarray:
    """``(triangles, poles)``: the one of the magnet triangles ``tri`` that lies at the place of each one in every pole of the sector; every one is the image of
    exactly one other, corner by corner."""
    v = sect.p[:, sect.t[:, tri]]
    c = v.mean(1)
    r, a = np.hypot(c[0], c[1]), np.arctan2(c[1], c[0])
    own = np.einsum("abT,bkT->akT", np.array([[np.cos(a), np.sin(a)], [-np.sin(a), np.cos(a)]]), v)          # the corners along the radius and across it
    whole, pitch = 2.0 * math.pi / sec.n_sectors, 2.0 * math.pi / sec.num_poles
    find = space.finder()
    at = np.full(space.T + 1, -1)                                                             # the last one for a point outside
    at[tri] = np.arange(tri.size)
    out = []
    for k in range(int(round(whole / pitch))):
        b = np.mod(a + k * pitch, whole)
        q = np.stack([r * np.cos(b), r * np.sin(b)])
        hit = at[find(q[0] * 1e-3, q[1] * 1e-3)[0]]
        if hit.min() < 0 or np.unique(hit).size != hit.size or max(np.abs(q - c[:, hit]).max(), np.abs(own - own[..., hit]).max()) > 1e-6 * sec.r_rotor_out_mm:
            raise ValueError("the poles of this mesh are not copies of one another, their magnets cannot share what they have lost: use the mesh of a "
                             "machine built with steps, or alike=False")
        out.append(hit)
    return np.stack(out, 1)


def curve_of(d: Dict[str, Any]) -> Tuple[np.ndarray, np.ndarray]:
    """``(H, F)`` of one magnet as :class:`MagnetDemag` describes it: the most that is left of the remanence after a field ``H``, both rising.

    That rule draws the load line through the solved point and the origin, takes the point where it crosses the intrinsic curve, and goes back to ``H`` = 0 with
    the slope of the curve's own upper branch.  The field is solved with the slope the card declares.  Where the two slopes differ, the solved ``H`` that belongs
    to a point of the curve lies a little further out or in on the same load line."""
    H, J, Br, more = np.asarray(d["hs"], float), np.asarray(d["Js"], float), float(d["Br0"]), MU0 * (float(d["mu_r"]) - float(d["mu_rec_c"]))
    F = np.clip((J - (float(d["mu_rec_c"]) - 1.0) * MU0 * H) / Br, 0.0, 1.0)
    F = np.minimum.accumulate(F[::-1])[::-1]
    n = np.maximum(np.ceil(np.abs(np.diff(F)) / 0.02).astype(int), 1)                         # between two points of the card that distance is not even
    at = np.r_[np.concatenate([i + np.arange(k) / k for i, k in enumerate(n)]), F.size - 1.0]
    H, F = (np.interp(at, np.arange(F.size), q) for q in (H, F))
    out = H / (1.0 - more / Br * H / np.maximum(F, 0.25))
    for i in range(F.size - 2, -1, -1):
        if F[i] >= F[i + 1] < 1.0:                                                            # it rises: only the whole magnet knows a range of fields
            F[i] = F[i + 1] - 1e-9
        out[i] = min(out[i], out[i + 1] - 0.5 * (H[i + 1] - H[i]))                            # and at most twice as steep as the card: down there the rule only runs away
    keep = np.r_[np.diff(out) > 0.0, True]
    return out[keep], F[keep]


class MagnetState:
    """The part of its remanence every point of the magnets still has: 1 when new, it only falls.  ``points`` ``(slabs, 3, 6, triangles)`` are those of
    :meth:`PrismSpace.gradient`; ``state.strength`` is what :meth:`OmegaModel.weaken` takes, and ``OmegaModel.solve(.., wear=state)`` lets a field take from
    them."""

    def __init__(self, machine, model: OmegaModel, *, alike: bool = True):
        from motor_ai_sim.simulation.demag import MagnetDemag
        self.space, sect, sec = model.space, machine.sect, machine.section
        mags = [r for r in sec.regions if r.kind == "magnet"]
        if any(not r.demag_curve for r in mags):
            raise ValueError("the magnet's card has no demagnetisation curve")
        number = np.array([machine.names[r.name] for r in mags])
        self.tri = np.flatnonzero(np.isin(sect.tri_region, number))
        self.slabs = np.flatnonzero(np.isin(model.material[:, self.tri], number).any(1))
        if not (np.array_equal(self.tri, model.magnet_tri) and np.isin(model.material[np.ix_(self.slabs, self.tri)], number).all()):
            raise ValueError("the magnets of the model are not those of the section")
        if np.isin(self.tri, model._src_tri).any():
            raise ValueError("a current of the coils in a magnet")
        mats = {int(i): SimpleNamespace(Mx=r.M[0], My=r.M[1], mu_r=r.mu_r, bh_curve=r.demag_curve) for i, r in zip(number, mags)}
        found = MagnetDemag({i: np.flatnonzero(sect.tri_region[self.tri] == i) for i in mats}, mats, None, np.ones(self.tri.size)).mags
        if len(found) != len(mags):
            raise ValueError("a magnet of this machine has no usable demagnetisation curve")
        self.points = np.ones((self.slabs.size, 3, 6, self.tri.size))
        self.same = same_places(self.space, sect, sec, self.tri) if alike else None
        self._parts: List[Dict[str, Any]] = []
        cards: Dict[Any, List[Dict[str, Any]]] = {}
        for d in found:                                                                       # magnets of one card make one part of the matrix
            cards.setdefault((round(d["Br0"], 9), d["mu_r"], d["hs"].tobytes(), d["bs"].tobytes()), []).append(d)
        for q in cards.values():
            at = np.sort(np.concatenate([d["idx"] for d in q]))
            axis = np.zeros((2, self.tri.size))
            for d in q:
                axis[:, d["idx"]] = np.array([[d["Mx"]], [d["My"]]]) / d["Mm"]
            law = FadingMagnet(MU0 * q[0]["mu_r"], q[0]["Br0"], curve_of(q[0]), axis[:, at], self.points[..., at])
            self._parts.append({"law": law, "at": at, "slabs": self.slabs, "tri": self.tri[at], "on": None, "T0": None, "weights": self.space.weights(self.slabs, self.tri[at]),
                                "G": self.space.blocks(self.tri[at])})

    # ── for OmegaModel.solve ──
    def parts(self) -> List[Dict[str, Any]]:
        """The magnets as parts of a matrix, each with its law and what it has left now."""
        for g in self._parts:
            g["law"].start(self.points[..., g["at"]])
        return self._parts

    def gathered(self, left: Sequence[np.ndarray]) -> np.ndarray:
        """What the parts have left -> the points of all magnets."""
        out = np.empty_like(self.points)
        for g, v in zip(self._parts, left):
            out[..., g["at"]] = v
        return out

    def on_model(self, points: np.ndarray) -> np.ndarray:
        """Points of the magnets -> what :meth:`OmegaModel.weaken` takes."""
        out = np.ones((self.space.n_slab,) + points.shape[1:])
        out[self.slabs] = points
        return out

    @property
    def strength(self) -> np.ndarray:
        return self.on_model(self.points)

    # ── what became of them ──
    def take(self, points: np.ndarray) -> bool:
        """What a field has left, ``info["left"]`` of its solution; ``True`` when any point became weaker."""
        before = self.points.copy()
        np.minimum(self.points, points, out=self.points)
        self.share()
        return bool((before - self.points).max() > 1e-6)

    def share(self) -> None:
        """Every point takes the worst of its images in the other poles."""
        if self.same is not None:
            self.points[:] = self.points[..., self.same].min(-1)

    @property
    def part(self) -> np.ndarray:
        """Mean of every prism ``(slabs, triangles)``."""
        return np.einsum("g,q,kgqT->kT", GW, TRI_W, self.points)

    def _mean(self, v: np.ndarray) -> float:
        """Volume mean of a value per point."""
        a, h = self.space.area[self.tri], self.space.h[self.slabs]
        return float(np.einsum("k,g,q,T,kgqT->", h, GW, TRI_W, a, v, optimize=True)) / float(h.sum() * a.sum())

    def left(self, power: int = 1) -> float:
        """Volume mean of the remanence the magnets still have (``power`` 2: of its square)."""
        return self._mean(self.points ** power)

    def summary(self) -> Dict[str, Any]:
        """Per cent of the volume mean: ``flux_lost_pct`` (remanence), ``energy_lost_pct`` (its square), volume that lost anything, the worst piece and where it
        sits [mm], and the loss of flux slab by slab from the middle of the stack to its end."""
        s, part = self.space, self.part
        a = s.area[self.tri]
        i, j = np.unravel_index(int(np.argmin(part)), part.shape)
        c = 1e3 * s.p[:, s.t[:, self.tri[j]]].mean(1)
        z = 1e3 * s.z
        return {"flux_lost_pct": 100.0 * (1.0 - self.left()), "energy_lost_pct": 100.0 * (1.0 - self.left(power=2)),
                "weakened_volume_pct": 100.0 * self._mean((self.points < 0.999).astype(float)), "worst_part": float(part[i, j]),
                "worst_at_mm": (float(c[0]), float(c[1]), float(0.5 * (z[self.slabs[i]] + z[self.slabs[i] + 1]))),
                "flux_lost_pct_by_slab": [(float(z[k]), float(z[k + 1]), 100.0 * (1.0 - float((a * p).sum() / a.sum()))) for k, p in zip(self.slabs, part)]}


class EdgeFunctions:
    """Second-order edge functions on the triangles ``p`` (2, V) [m], ``t`` (3, T): vectors of the plane, continuous along every edge and zero along the outline of the
    bodies the triangles make.  Triangles that share an edge are one body; ``ties`` = ``(slaves, masters, sign)``: vertices on the cuts of a sector where a body
    goes on in the next sector.

    ``n`` unknowns; ``loc`` (8, T) their numbers and ``sg`` the signs of the eight functions of a triangle; ``w`` (6 points, 8, 2, T) and ``c`` (6 points, 8, T) the
    functions and their curl; ``C`` and ``W`` the integrals of the products of either.

    ``n0``, ``loc0`` (6, T), ``sg0``: the quadratic functions of place that vanish on the outline; ``dphi`` (6 points, 2, 6, T) the slopes of the six of a triangle."""

    def __init__(self, p: np.ndarray, t: np.ndarray, ties: Optional[Tuple[np.ndarray, np.ndarray, float]] = None):
        T, V = t.shape[1], p.shape[1]
        q = p[:, t]
        e1, e2 = q[:, 1] - q[:, 0], q[:, 2] - q[:, 0]
        det = e1[0] * e2[1] - e1[1] * e2[0]
        if np.any(det <= 0.0):
            raise ValueError("triangles must be positively oriented")
        area, k = 0.5 * det, 1.0 / det
        g1, g2 = np.stack([e2[1], -e2[0]]) * k, np.stack([-e1[1], e1[0]]) * k
        dl = np.stack([-(g1 + g2), g1, g2])                                                    # (3, 2, T)
        # edges, held at zero on the surface, tied across the cuts
        ev = np.stack([np.stack([t[i], t[j]]) for i, j in _EDGE], 1)
        orient = np.where(ev[0] < ev[1], 1.0, -1.0)
        lo, hi = np.minimum(ev[0], ev[1]).astype(np.int64), np.maximum(ev[0], ev[1]).astype(np.int64)
        key, inv, count = np.unique((lo * V + hi).ravel(), return_inverse=True, return_counts=True)
        inv, E = inv.reshape(3, T), key.size
        a, b = key // V, key % V
        to, even, odd = np.arange(E), np.ones(E), np.ones(E)                                    # master edge, sign of functions that do not / do know a direction
        free = count == 2
        node, nsign = np.arange(V), np.ones(V)
        if ties is not None and len(ties[0]):
            img = np.full(V, -1, np.int64)
            img[np.asarray(ties[0])] = np.asarray(ties[1])
            for e in np.flatnonzero((count == 1) & (img[a] >= 0) & (img[b] >= 0)):
                m, n = int(img[a[e]]), int(img[b[e]])
                f = int(np.searchsorted(key, min(m, n) * V + max(m, n)))
                if f < E and key[f] == min(m, n) * V + max(m, n) and count[f] == 1 and f != e:
                    to[e], even[e], odd[e] = f, float(ties[2]), float(ties[2]) * (1.0 if m < n else -1.0)
                    free[e] = free[f] = True
                    node[a[e]], node[b[e]], nsign[a[e]], nsign[b[e]] = m, n, float(ties[2]), float(ties[2])
        num = np.full(E, -1)
        own = np.flatnonzero(free & (to == np.arange(E)))
        num[own] = np.arange(own.size)
        num = num[to]
        nE = own.size
        self.n = 2 * nE + 2 * T
        ed = num[inv]

        self.loc = np.concatenate([ed, np.where(ed >= 0, ed + nE, -1), 2 * nE + np.arange(2 * T).reshape(2, T)])
        self.sg = np.concatenate([orient * odd[inv], even[inv], np.ones((2, T))])
        # the eight functions and their curl at the points
        L = TRI_L
        w, c = np.empty((6, 8, 2, T)), np.empty((6, 8, T))
        for e, (i, j) in enumerate(_EDGE):
            x, y = L[:, i][:, None, None] * dl[j][None], L[:, j][:, None, None] * dl[i][None]
            w[:, e], w[:, 3 + e] = x - y, x + y
            c[:, e], c[:, 3 + e] = 2.0 * k, 0.0
        for m, (i, j, l) in enumerate(((0, 1, 2), (1, 2, 0))):
            w[:, 6 + m] = L[:, l][:, None, None] * (L[:, i][:, None, None] * dl[j][None] - L[:, j][:, None, None] * dl[i][None])
            c[:, 6 + m] = (3.0 * L[:, l] - 1.0)[:, None] * k
        self.w, self.c, self.area = w, c, area
        self.C = self.matrix(np.einsum("q,qaT,qbT->abT", TRI_W, c, c, optimize=True) * area)
        self.W = self.matrix(np.einsum("q,qadT,qbdT->abT", TRI_W, w, w, optimize=True) * area)
        # functions of place: vertices, then middles of the edges
        outer = np.zeros(V, bool)
        shut = np.flatnonzero(~free)
        outer[a[shut]] = outer[b[shut]] = True
        if ties is not None and len(ties[0]) and float(ties[2]) < 0.0:                          # the axis of an antiperiodic sector is tied to its own negative
            outer[np.asarray(ties[0])[np.asarray(ties[0]) == np.asarray(ties[1])]] = True
        off = np.zeros(V, bool)
        np.logical_or.at(off, node, outer)
        off = off[node]
        used = np.unique(t)
        inside = used[(~off[used]) & (node[used] == used)]
        number = np.full(V, -1)
        number[inside] = np.arange(inside.size)
        self.n0 = inside.size + nE
        self.loc0 = np.concatenate([number[node][t], np.where(ed >= 0, ed + inside.size, -1)])
        self.sg0 = np.concatenate([nsign[t], even[inv]])
        self.dphi = np.einsum("qak,kdT->qdaT", _DPHI_L, dl)

    def gradient(self) -> sp.csr_matrix:
        """The gradient of every function of place as a sum of edge functions, ``(n, n0)``: exact, both are quadratic."""
        g = np.zeros((8, 6))
        for e, (i, j) in enumerate(_EDGE):
            g[e, i], g[e, j] = -1.0, 1.0
            g[3 + e, i], g[3 + e, j], g[3 + e, 3 + e] = -2.0, -2.0, 4.0
        r, c = np.repeat(self.loc, 6, 0), np.tile(self.loc0, (8, 1))
        v = g.reshape(48, 1) * np.repeat(self.sg, 6, 0) * np.tile(self.sg0, (8, 1))
        ok = (r >= 0) & (c >= 0) & (v != 0.0)
        make = lambda x: sp.csr_matrix((x, (r[ok], c[ok])), (self.n, self.n0))                  # noqa: E731
        out, times = make(v[ok]), make(np.ones(int(ok.sum())))                                  # every triangle at an edge says the same
        out.data /= times.data
        return out

    def matrix(self, m: np.ndarray, loc: Optional[np.ndarray] = None, sg: Optional[np.ndarray] = None, n: Optional[int] = None) -> sp.csr_matrix:
        """``(functions, functions, T)`` of the triangles, put together."""
        loc, sg, n = (self.loc, self.sg, self.n) if loc is None else (loc, sg, n)
        k = len(loc)
        r, c = np.repeat(loc, k, 0), np.tile(loc, (k, 1))
        ok = (r >= 0) & (c >= 0)
        v = (m.reshape(k * k, -1) * np.repeat(sg, k, 0) * np.tile(sg, (k, 1)))[ok]
        return sp.csr_matrix((v, (r[ok], c[ok])), (n, n))


def along_the_shaft(z: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Quadratics between the levels ``z`` [m]: ``(mass, stiffness, their values at the three heights of every slab (heights, functions), their slopes there)``."""
    h = np.diff(z)
    nz = h.size
    M, S, chi, slope = np.zeros((2 * nz + 1,) * 2), np.zeros((2 * nz + 1,) * 2), np.zeros((3 * nz, 2 * nz + 1)), np.zeros((3 * nz, 2 * nz + 1))
    m1 = np.array([[4.0, 2.0, -1.0], [2.0, 16.0, 2.0], [-1.0, 2.0, 4.0]]) / 30.0
    s1 = np.array([[7.0, -8.0, 1.0], [-8.0, 16.0, -8.0], [1.0, -8.0, 7.0]]) / 3.0
    for i in range(nz):
        at = slice(2 * i, 2 * i + 3)
        M[at, at] += h[i] * m1
        S[at, at] += s1 / h[i]
        chi[3 * i:3 * i + 3, at], slope[3 * i:3 * i + 3, at] = _line_p2(GZ)[0], _line_p2(GZ)[1] / h[i]
    return M, S, chi, slope


class BlockCurrents:
    """Loss of the eddy currents in straight blocks: triangles ``p`` (2, V) [m], ``t`` (3, T), over the ``levels`` [m] of one block along the shaft.  Triangles
    that share an edge are one body; ``ties`` = ``(slaves, masters, sign)``: vertices on the cuts of a sector where a body goes on in the next sector."""

    def __init__(self, p: np.ndarray, t: np.ndarray, levels: Sequence[float], conductivity: float, ties: Optional[Tuple[np.ndarray, np.ndarray, float]] = None):
        self.sigma, z = float(conductivity), np.asarray(levels, float)
        h = np.diff(z)
        if np.any(h <= 0.0):
            raise ValueError("levels must rise")
        e = EdgeFunctions(p, t, ties)
        self.n, self._loc, self._sg, self._w, self._c, self._area = e.n, e.loc, e.sg, e.w, e.c, e.area
        # along the shaft: quadratics that vanish at both faces, in the modes of (stiffness, mass)
        M, S, chi, _slope = along_the_shaft(z)
        self.z = (z[:-1, None] + h[:, None] * GZ[None]).ravel()                                 #: where dB/dt is wanted along the block
        self._wz = (h[:, None] * GW[None]).ravel()
        mu, vec = sla.eigh(S[1:-1, 1:-1], M[1:-1, 1:-1])
        self._modes = (chi[:, 1:-1] @ vec) * self._wz[:, None]                                  # (points, modes)
        self._levels, self._vec = z, vec
        self._lu = [spl.splu((e.C + m * e.W).tocsc()) for m in mu]
        # T along the shaft: quadratic in the plane, zero on the surface
        self.length, self._loc2, self._sg2, self._n2, self._dphi = float(z[-1] - z[0]), e.loc0, e.sg0, e.n0, e.dphi
        K = e.matrix(np.einsum("q,qdaT,qdbT->abT", TRI_W, e.dphi, e.dphi, optimize=True) * e.area, e.loc0, e.sg0, e.n0)
        self._lu2 = spl.splu(K.tocsc()) if self._n2 else None

    def _drive(self, dB: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
        """``integral(dB/dt . function)``: ``(modes, unknowns)`` in the plane, and along the shaft."""
        f = np.einsum("zk,dzqT->dkqT", self._modes, dB[:2], optimize=True)
        f = np.einsum("q,qadT,dkqT->kaT", TRI_W, self._w, f, optimize=True) * self._area * self._sg
        on = self._loc >= 0
        r = np.array([np.bincount(self._loc[on], q[on], self.n) for q in f]).reshape(len(self._lu), self.n)
        if self._lu2 is None:
            return r, np.zeros(self._n2)
        g = np.einsum("z,zqT,q,qa->aT", self._wz, dB[2], TRI_W, PHI, optimize=True) * self._area * self._sg2
        on = self._loc2 >= 0
        return r, np.bincount(self._loc2[on], g[on], self._n2)

    def solve(self, dB: np.ndarray) -> Tuple[float, np.ndarray, np.ndarray]:
        """``(power [W], T in the plane (modes, unknowns), T along the shaft)`` of one block (all bodies of the mesh) for ``dB/dt`` [T/s] at the points:
        ``(3, z-points, 6 points, T)``."""
        r, g = self._drive(dB)
        x, y = -self.sigma * np.array([lu.solve(v) for lu, v in zip(self._lu, r)]).reshape(r.shape), np.zeros(self._n2)
        if self._lu2 is not None:
            y = -self.sigma / self.length * self._lu2.solve(g)
        return self.given(dB, x, y, (r, g)), x, y

    def given(self, dB: np.ndarray, x: np.ndarray, y: np.ndarray, drive: Optional[Tuple[np.ndarray, np.ndarray]] = None) -> float:
        """Power [W] that the part ``dB/dt`` of all that changes gives to the currents ``x``, ``y`` of a solution; all of it together gives what is lost."""
        r, g = drive or self._drive(dB)
        return -float((r * x).sum() + g @ y)

    def loss(self, dB: np.ndarray) -> float:
        """Power [W] in one block, see :meth:`solve`."""
        return self.solve(dB)[0]

    def currents(self, x: np.ndarray, y: np.ndarray, z: np.ndarray) -> np.ndarray:
        """``J = curl T`` [A/m2] of a solution at the heights ``z`` [m] of the block, in the 6 points of every triangle: ``(3, z, 6, T)``."""
        lev, h = self._levels, np.diff(self._levels)
        i = np.clip(np.searchsorted(lev, z, side="right") - 1, 0, h.size - 1)
        N, dN = _line_p2((np.asarray(z, float) - lev[i]) / h[i])
        at, chi, dchi = np.arange(len(i)), np.zeros((len(i), 2 * h.size + 1)), np.zeros((len(i), 2 * h.size + 1))
        for c in range(3):
            chi[at, 2 * i + c], dchi[at, 2 * i + c] = N[:, c], dN[:, c] / h[i]

        def local(v: np.ndarray, loc: np.ndarray, sg: np.ndarray) -> np.ndarray:
            return np.where(loc >= 0, v[..., np.maximum(loc, 0)], 0.0) * sg

        a, da = (local(q[:, 1:-1] @ self._vec @ x, self._loc, self._sg) for q in (chi, dchi))                  # (z, 8, T)
        out = np.stack([-np.einsum("zaT,qaT->zqT", da, self._w[:, :, 1], optimize=True), np.einsum("zaT,qaT->zqT", da, self._w[:, :, 0], optimize=True),
                        np.einsum("zaT,qaT->zqT", a, self._c, optimize=True)])
        if self._lu2 is not None:
            g = local(y, self._loc2, self._sg2)
            out[0] += np.einsum("aT,qaT->qT", g, self._dphi[:, 1], optimize=True)
            out[1] -= np.einsum("aT,qaT->qT", g, self._dphi[:, 0], optimize=True)
        return out


def later_sixths(s, sec, tri: np.ndarray) -> List[Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]]:
    """What the triangles ``tri`` of the rotor will meet later.  For every sixth of a period until a pole meets its own field again: ``(point, cos, sin, sign)``, for
    the six points of all triangles in a row the point that holds now what this one will hold then, and how the vector is turned back.  The poles must be copies
    of one another, as those of a machine built with ``steps`` are."""
    from .sheet_loss import sixth_turn
    _angle, poles, sign = sixth_turn(sec)
    xy = np.einsum("dcT,qc->dqT", s.p[:, s.t[:, tri]], TRI_L).reshape(2, -1)
    r, a = np.hypot(xy[0], xy[1]), np.arctan2(xy[1], xy[0])
    whole, find = 2.0 * math.pi / sec.n_sectors, s.finder()
    number = np.full(s.T + 1, -1)                                                             # the last one for a point outside
    number[tri] = np.arange(tri.size)
    out = []
    for k in range(2 * sec.pole_pairs // math.gcd(abs(poles), 2 * sec.pole_pairs)):
        turn = k * math.radians(poles * 360.0 / sec.num_poles)
        n = np.floor((a + turn) / whole + 1e-12)
        b = a + turn - n * whole
        t, lam = find(r * np.cos(b), r * np.sin(b))
        far = np.abs(lam.T[:, None] - TRI_L[None]).max(2)                                      # (points, 6): which of the six points of that triangle it is
        q = far.argmin(1)
        if number[t].min() < 0 or far[np.arange(q.size), q].max() > 1e-5:
            raise ValueError("the poles of this mesh are not copies of one another, their fields cannot stand for each other: build the machine with steps")
        back = n * whole - turn
        out.append((q * tri.size + number[t], np.cos(back), np.sin(back), sign ** k * np.where(n.astype(int) % 2 == 0, 1.0, -1.0 if sec.antiperiodic else 1.0)))
    return out


class MagnetLoss:
    """Eddy-current loss of all magnets of a machine from its fields at the positions of one sixth of an electrical period.

        m = MagnetLoss(machine, conductivity, slice_mm=0.0);  m.see(solution) ... ;  m.loss(seconds between two positions)

    ``slice_mm`` > 0: the magnets are cut along the shaft into insulated slices of about this length.  The poles must be copies of one another, as those of a
    machine built with ``steps`` are."""

    def __init__(self, machine, conductivity: float, slice_mm: float = 0.0, *, refine: float = 1.0):
        from .wound_machine import _grow
        sect, sec, s = machine.sect, machine.section, machine.space
        number = [machine.names[r.name] for r in sec.regions if r.kind == "magnet"]
        self.tri = np.flatnonzero(np.isin(sect.tri_region, number))
        L = sec.stack_mm
        n = max(int(round(L / slice_mm)), 1) if slice_mm > 0.0 else 1
        long = L / n
        size = min(math.sqrt(min(r.polygon.area for r in sec.regions if r.kind == "magnet")), 2.0 * math.pi * sec.mid_r_mm / sec.num_poles) * refine
        half = _grow(long / 2.0, min(0.12 * size, long / 4.0), 0.5 * size, 1.6)
        lev = np.r_[-long / 2.0, -long / 2.0 + np.cumsum(half), long / 2.0 - np.cumsum(half)[::-1][1:], long / 2.0]
        lev[half.size] = 0.0
        ties = (sect.slaves, sect.masters, -1.0 if sec.antiperiodic else 1.0) if sect.slaves.size else None
        self.block = BlockCurrents(s.p, s.t[:, self.tri], 1e-3 * lev, conductivity, ties)
        mid = [-L / 2.0 + (i + 0.5) * long for i in range(n)]
        self.slices = [(m, 1.0 if abs(m) < 0.25 * long else 2.0) for m in mid if m > -0.25 * long]              # the lower half is the image of the upper one
        self.z = np.concatenate([1e-3 * m + self.block.z for m, _w in self.slices])                         #: heights [m] at which the field is wanted
        self.copies, self.fields = float(sec.n_sectors), []
        self.flat: List[np.ndarray] = []                                                     #: the same positions in the section without ends, by :meth:`plane`
        self.pushed: List[np.ndarray] = []                                                   #: beside ``flat``: what the changing currents alone do to that field, per electrical radian
        self.slice_mm, self.count = long, n
        self.later = later_sixths(s, sec, self.tri)

    @staticmethod
    def sample(sol: OmegaSolution, tri: np.ndarray, z: np.ndarray) -> np.ndarray:
        """The flux density in the magnets; below the middle of the stack it is the mirror image of the one above."""
        B = sol.model.linear_B(sol, tri, np.abs(z))
        B[2] *= np.sign(z)[:, None, None]
        return B.astype(np.float32)

    @staticmethod
    def plane(sol: OmegaSolution, tri: np.ndarray) -> np.ndarray:
        """The flux density in the magnets of a section without ends, one height for all."""
        return sol.model.linear_B(sol, tri, 0.5 * sol.model.space.h[:1]).astype(np.float32)

    def see(self, sol: OmegaSolution) -> None:
        self.fields.append(self.sample(sol, self.tri, self.z))

    def rates(self, seconds: float, fields: Optional[Sequence[np.ndarray]] = None) -> np.ndarray:
        """``dB/dt`` [T/s] in the magnets at the positions seen, ``(positions, 3, heights, 6, triangles)``: of the whole history of every point, exact for every
        harmonic that these positions can hold (the derivative of the losses in 2-D, :func:`losses.periodic_derivative`)."""
        from motor_ai_sim.simulation.losses import periodic_derivative
        fields = self.fields if fields is None else fields
        n, sixths = len(fields), len(self.later)
        if n * sixths < 3:
            raise ValueError("fewer than three positions of a history: no rate of change can be read from them")
        D = periodic_derivative(seconds)(np.eye(n * sixths))[:n].reshape(n, sixths, n)
        shape = fields[0].shape
        out = np.zeros((n, *shape), np.float32)
        for i in range(shape[1]):                                                             # height by height: the whole history at once would be large
            B = np.stack([f[:, i] for f in fields]).astype(float).reshape(n, -1)
            got = np.zeros((n, 3, shape[2] * shape[3]))
            for k, (at, c, z, sign) in enumerate(self.later):
                v = (D[:, k] @ B).reshape(n, 3, -1)[:, :, at] * sign
                got[:, 0] += c * v[:, 0] - z * v[:, 1]
                got[:, 1] += z * v[:, 0] + c * v[:, 1]
                got[:, 2] += v[:, 2]
            out[:, :, i] = got.reshape(n, 3, *shape[2:])
        return out

    def loss(self, seconds: float) -> Dict[str, Any]:
        """Mean power [W] of the whole machine over the period, and the power at every position."""
        out = [self.copies * sum(w * p for (p, _x, _y), (_m, w) in zip(got, self.slices)) for got in self._steps(seconds)]
        return {"loss": float(np.mean(out)), "steps": out, "slices": self.count, "slice_mm": self.slice_mm}

    def section(self, seconds: float) -> Dict[str, float]:
        """The loss with the field of the section without ends (:attr:`flat`) all along the stack.  ``rotor_share``: the part of it that brakes the rotor (see
        :mod:`slot_loss`: the rest is drawn at the terminals); all of it without :attr:`pushed`, which is without current."""
        w0, loss, drawn = math.pi / (3.0 * len(self.flat) * seconds), 0.0, 0.0
        for i, d in enumerate(self.rates(seconds, self.flat)):
            d, *push = (np.broadcast_to(v.astype(float), (3, self.block.z.size, *v.shape[2:])) for v in (d, *self.pushed[i:i + 1]))
            P, x, y = self.block.solve(d)
            loss, drawn = loss + P, drawn + sum(w0 * self.block.given(e, x, y) for e in push)
        return {"loss": self.copies * self.count * loss / len(self.flat), "rotor_share": 1.0 - drawn / loss if loss > 0.0 else 1.0}

    def _steps(self, seconds: float):
        n = self.block.z.size
        for d in self.rates(seconds):
            yield [self.block.solve(d[:, i * n:(i + 1) * n].astype(float)) for i in range(len(self.slices))]

    def maps(self, seconds: float, levels: np.ndarray, same: Optional[np.ndarray] = None) -> Tuple[np.ndarray, np.ndarray, Dict[str, Any]]:
        """``(p, J, loss)`` for a picture on the slabs of the machine between the ``levels`` [m] from the middle of the stack to its end: the mean power density
        ``(slabs, triangles)`` [W/m3], the current density ``(3, slabs, triangles)`` [A/m2] at the first position, the mean of every prism, and what
        :meth:`loss` says.  ``same`` (:func:`same_places`): every magnet meets what the others meet now, so its mean over a period is the mean over the poles.
        The map is scaled to give the loss when it is summed up (its slabs are not those the currents were solved on)."""
        lev, h = np.asarray(levels, float), np.diff(np.asarray(levels, float))
        z = (lev[:-1, None] + h[:, None] * GZ[None]).ravel()
        long = 1e-3 * self.slice_mm
        of = np.argmin(np.abs(z[:, None] - 1e-3 * np.array([m for m, _w in self.slices])[None]), axis=1)
        p, J, out = np.zeros((h.size, self.tri.size)), None, []
        for got in self._steps(seconds):
            out.append(self.copies * sum(w * q[0] for q, (_m, w) in zip(got, self.slices)))
            j = np.empty((3, z.size, 6, self.tri.size))
            for i, (_p, x, y) in enumerate(got):
                on = np.flatnonzero(of == i)
                if on.size:
                    j[:, on] = self.block.currents(x, y, np.clip(z[on] - 1e-3 * self.slices[i][0], -0.5 * long, 0.5 * long))
            j = j.reshape(3, h.size, 3, 6, -1)
            p += np.einsum("dkgqT,dkgqT,g,q->kT", j, j, GW, TRI_W, optimize=True) / self.block.sigma
            J = np.einsum("dkgqT,g,q->dkT", j, GW, TRI_W, optimize=True) if J is None else J
        p /= len(out)
        if same is not None:
            p = p[:, same].mean(2)
        loss = float(np.mean(out))
        summed = 2.0 * self.copies * float(h @ p @ self.block._area)
        return p * (loss / summed if summed > 0.0 else 0.0), J, {"loss": loss, "steps": out, "slices": self.count, "slice_mm": self.slice_mm, "map_before_scaling": summed}
