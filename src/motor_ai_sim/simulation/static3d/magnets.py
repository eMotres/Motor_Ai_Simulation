# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""The magnets of a machine at work: what they lose for good, and the currents in them.

**Loss of remanence.**  :class:`MagnetState` holds, for every prism of every magnet, the part of its remanence it still has.  The rule is that of the 2-D
solver, the same code (:class:`motor_ai_sim.simulation.demag.MagnetDemag`): the working point is where the load line of the piece crosses the intrinsic curve,
what is lost is read from the recoil line through that point, and it never comes back.  One thing is added: a rotor that turns on brings every magnet to
every place, so pieces at the same place of the poles share the worst of what any of them has seen (``alike``).  That needs poles with the same triangles
(:func:`motor_mesh.build_repeated_mesh_2d`).  Between poles meshed one by one the pieces would pass their losses on to their neighbours, a triangle further with
every field, and the whole magnet would fade.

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

from .omega import OmegaModel, OmegaSolution
from .prism import GW, GZ, PHI, TRI_L, TRI_W, _DPHI_L, _line_p2

__all__ = ["MagnetState", "BlockCurrents", "MagnetLoss", "same_places"]

_EDGE = ((0, 1), (1, 2), (2, 0))


def same_places(space, sect, sec, tri: np.ndarray) -> np.ndarray:
    """``(triangles, poles)``: the one of the magnet triangles ``tri`` that lies at the place of each one in every pole of the sector; every one is the image of
    exactly one other."""
    c = sect.p[:, sect.t[:, tri]].mean(1)
    r, a = np.hypot(c[0], c[1]), np.arctan2(c[1], c[0])
    whole, pitch = 2.0 * math.pi / sec.n_sectors, 2.0 * math.pi / sec.num_poles
    find = space.finder()
    at = np.full(space.T + 1, -1)                                                             # the last one for a point outside
    at[tri] = np.arange(tri.size)
    out = []
    for k in range(int(round(whole / pitch))):
        b = np.mod(a + k * pitch, whole)
        q = np.stack([r * np.cos(b), r * np.sin(b)])
        hit = at[find(q[0] * 1e-3, q[1] * 1e-3)[0]]
        if hit.min() < 0 or np.unique(hit).size != hit.size or np.hypot(*(q - c[:, hit])).max() > 1e-6 * sec.r_rotor_out_mm:
            raise ValueError("the poles of this mesh are not copies of one another, their magnets cannot share what they have lost: use the mesh of a "
                             "machine built with steps, or alike=False")
        out.append(hit)
    return np.stack(out, 1)


class MagnetState:
    """The part of its remanence every prism of the magnets still has: 1 when new, it only falls.  ``state.strength`` is what :meth:`OmegaModel.weaken`
    takes."""

    def __init__(self, machine, model: OmegaModel, *, alike: bool = True):
        from motor_ai_sim.simulation.demag import MagnetDemag
        self.space, sect, sec = model.space, machine.sect, machine.section
        self.shape = model.material.shape
        mags = [r for r in sec.regions if r.kind == "magnet"]
        if any(not r.demag_curve for r in mags):
            raise ValueError("the magnet's card has no demagnetisation curve")
        number = np.array([machine.names[r.name] for r in mags])
        self.tri = np.flatnonzero(np.isin(sect.tri_region, number))
        self.slabs = np.flatnonzero(np.isin(model.material[:, self.tri], number).any(1))
        tag = np.searchsorted(np.sort(number), sect.tri_region[self.tri])
        order = np.argsort(number)
        self.part = np.ones((self.slabs.size, self.tri.size))
        flat = np.tile(tag, self.slabs.size)
        mats = {i: SimpleNamespace(Mx=mags[k].M[0], My=mags[k].M[1], mu_r=mags[k].mu_r, bh_curve=mags[k].demag_curve) for i, k in enumerate(order)}
        self.rule = MagnetDemag({i: np.flatnonzero(flat == i) for i in mats}, mats, None, self.part.reshape(-1))
        if not self.rule.active:
            raise ValueError("no magnet of this machine has a usable demagnetisation curve")
        self.same = same_places(self.space, sect, sec, self.tri) if alike else None

    def left(self, part: Optional[np.ndarray] = None, power: int = 1) -> float:
        """Volume mean of the remanence the magnets still have (``power`` 2: of its square)."""
        a, h = self.space.area[self.tri], self.space.h[self.slabs]
        return float(h @ ((self.part if part is None else part) ** power) @ a) / float(h.sum() * a.sum())

    def update(self, sol: OmegaSolution) -> bool:
        """A solved field; ``True`` when any piece became weaker."""
        u, w = sol.model.space.full(sol.x), GW[:, None] * TRI_W[None, :]
        return self.take(np.stack([np.einsum("gq,dgqT->dT", w, sol.model.slab_points(sol, int(k), u)[0][:2][..., self.tri]) for k in self.slabs], 1))

    def take(self, B: np.ndarray) -> bool:
        """The same from the mean flux density of every prism of the magnets, ``(2, slabs, triangles)``."""
        before = self.part.copy()
        self.rule.update(np.asarray(B[0], float).ravel(), np.asarray(B[1], float).ravel())
        self.share()
        return bool((before - self.part).max() > 1e-6)

    def share(self) -> None:
        """Every piece takes the worst of its images in the other poles."""
        if self.same is not None:
            self.part[:] = self.part[:, self.same].min(2)

    @property
    def strength(self) -> np.ndarray:
        out = np.ones(self.shape)
        out[np.ix_(self.slabs, self.tri)] = self.part
        return out

    def summary(self) -> Dict[str, Any]:
        """Per cent of the volume mean: ``flux_lost_pct`` (remanence), ``energy_lost_pct`` (its square), volume that lost anything, the worst piece and where it
        sits [mm], and the loss of flux slab by slab from the middle of the stack to its end."""
        s = self.space
        a, h = s.area[self.tri], s.h[self.slabs]
        w = np.outer(h, a) / (h.sum() * a.sum())
        i, j = np.unravel_index(int(np.argmin(self.part)), self.part.shape)
        c = 1e3 * s.p[:, s.t[:, self.tri[j]]].mean(1)
        z = 1e3 * s.z
        return {"flux_lost_pct": 100.0 * (1.0 - self.left()), "energy_lost_pct": 100.0 * (1.0 - self.left(power=2)),
                "weakened_volume_pct": 100.0 * float(w[self.part < 0.999].sum()), "worst_part": float(self.part[i, j]),
                "worst_at_mm": (float(c[0]), float(c[1]), float(0.5 * (z[self.slabs[i]] + z[self.slabs[i] + 1]))),
                "flux_lost_pct_by_slab": [(float(z[k]), float(z[k + 1]), 100.0 * (1.0 - float((a * p).sum() / a.sum()))) for k, p in zip(self.slabs, self.part)]}


class BlockCurrents:
    """Loss of the eddy currents in straight blocks: triangles ``p`` (2, V) [m], ``t`` (3, T), over the ``levels`` [m] of one block along the shaft.  Triangles
    that share an edge are one body; ``ties`` = ``(slaves, masters, sign)``: vertices on the cuts of a sector where a body goes on in the next sector."""

    def __init__(self, p: np.ndarray, t: np.ndarray, levels: Sequence[float], conductivity: float, ties: Optional[Tuple[np.ndarray, np.ndarray, float]] = None):
        self.sigma, z = float(conductivity), np.asarray(levels, float)
        T, V, h = t.shape[1], p.shape[1], np.diff(z)
        q = p[:, t]
        e1, e2 = q[:, 1] - q[:, 0], q[:, 2] - q[:, 0]
        det = e1[0] * e2[1] - e1[1] * e2[0]
        if np.any(det <= 0.0) or np.any(h <= 0.0):
            raise ValueError("triangles must be positively oriented and levels must rise")
        area, k = 0.5 * det, 1.0 / det
        g1, g2 = np.stack([e2[1], -e2[0]]) * k, np.stack([-e1[1], e1[0]]) * k
        dl = np.stack([-(g1 + g2), g1, g2])                                                                                                                 # (3, 2, T)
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
        self._loc = np.concatenate([ed, np.where(ed >= 0, ed + nE, -1), 2 * nE + np.arange(2 * T).reshape(2, T)])
        self._sg = np.concatenate([orient * odd[inv], even[inv], np.ones((2, T))])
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
        self._w, self._c, self._area = w, c, area
        C = self._matrix(np.einsum("q,qaT,qbT->abT", TRI_W, c, c, optimize=True) * area)
        W = self._matrix(np.einsum("q,qadT,qbdT->abT", TRI_W, w, w, optimize=True) * area)
        # along the shaft: quadratics that vanish at both faces, in the modes of (stiffness, mass)
        nz = h.size
        M, S = np.zeros((2 * nz + 1,) * 2), np.zeros((2 * nz + 1,) * 2)
        m1 = np.array([[4.0, 2.0, -1.0], [2.0, 16.0, 2.0], [-1.0, 2.0, 4.0]]) / 30.0
        s1 = np.array([[7.0, -8.0, 1.0], [-8.0, 16.0, -8.0], [1.0, -8.0, 7.0]]) / 3.0
        for i in range(nz):
            at = slice(2 * i, 2 * i + 3)
            M[at, at] += h[i] * m1
            S[at, at] += s1 / h[i]
        self.z = (z[:-1, None] + h[:, None] * GZ[None]).ravel()                                 #: where dB/dt is wanted along the block
        self._wz = (h[:, None] * GW[None]).ravel()
        mu, vec = sla.eigh(S[1:-1, 1:-1], M[1:-1, 1:-1])
        chi = np.zeros((3 * nz, 2 * nz + 1))
        for i in range(nz):
            chi[3 * i:3 * i + 3, 2 * i:2 * i + 3] = _line_p2(GZ)[0]
        self._modes = (chi[:, 1:-1] @ vec) * self._wz[:, None]                                  # (points, modes)
        self._levels, self._vec = z, vec
        self._lu = [spl.splu((C + m * W).tocsc()) for m in mu]
        # T along the shaft: quadratic in the plane, zero on the surface
        self.length = float(z[-1] - z[0])
        outer = np.zeros(V, bool)
        shut = np.flatnonzero(~free)
        outer[a[shut]] = outer[b[shut]] = True
        shutv = np.zeros(V, bool)
        np.logical_or.at(shutv, node, outer)
        shutv = shutv[node]
        used = np.unique(t)
        vfree = used[(~shutv[used]) & (node[used] == used)]
        vnum = np.full(V, -1)
        vnum[vfree] = np.arange(vfree.size)
        vnum = vnum[node]
        eloc = np.where(ed >= 0, ed + vfree.size, -1)
        self._loc2, self._sg2 = np.concatenate([vnum[t], eloc]), np.concatenate([nsign[t], even[inv]])
        self._n2 = vfree.size + nE
        dphi = self._dphi = np.einsum("qak,kdT->qdaT", _DPHI_L, dl)
        K = self._matrix(np.einsum("q,qdaT,qdbT->abT", TRI_W, dphi, dphi, optimize=True) * area, self._loc2, self._sg2, self._n2)
        self._lu2 = spl.splu(K.tocsc()) if self._n2 else None

    def _matrix(self, m: np.ndarray, loc: Optional[np.ndarray] = None, sg: Optional[np.ndarray] = None, n: Optional[int] = None) -> sp.csr_matrix:
        loc, sg, n = (self._loc, self._sg, self.n) if loc is None else (loc, sg, n)
        k = len(loc)
        r, c = np.repeat(loc, k, 0), np.tile(loc, (k, 1))
        ok = (r >= 0) & (c >= 0)
        v = (m.reshape(k * k, -1) * np.repeat(sg, k, 0) * np.tile(sg, (k, 1)))[ok]
        return sp.csr_matrix((v, (r[ok], c[ok])), (n, n))

    def solve(self, dB: np.ndarray) -> Tuple[float, np.ndarray, np.ndarray]:
        """``(power [W], T in the plane (modes, unknowns), T along the shaft)`` of one block (all bodies of the mesh) for ``dB/dt`` [T/s] at the points:
        ``(3, z-points, 6 points, T)``."""
        f = np.einsum("zk,dzqT->dkqT", self._modes, dB[:2], optimize=True)
        f = np.einsum("q,qadT,dkqT->kaT", TRI_W, self._w, f, optimize=True) * self._area * self._sg
        on, P, x, y = self._loc >= 0, 0.0, np.zeros((len(self._lu), self.n)), np.zeros(self._n2)
        for k, lu in enumerate(self._lu):
            r = np.bincount(self._loc[on], f[k][on], self.n)
            x[k] = lu.solve(r)
            P += float(r @ x[k])
        if self._lu2 is not None:
            g = np.einsum("z,zqT,q,qa->aT", self._wz, dB[2], TRI_W, PHI, optimize=True) * self._area * self._sg2
            on = self._loc2 >= 0
            r = np.bincount(self._loc2[on], g[on], self._n2)
            y = self._lu2.solve(r) / self.length
            P += float(r @ y)
        return self.sigma * P, -self.sigma * x, -self.sigma * y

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
        self.slice_mm, self.count = long, n
        self.later = self._later(s, sec)

    @staticmethod
    def sample(sol: OmegaSolution, tri: np.ndarray, z: np.ndarray) -> np.ndarray:
        """The flux density in the magnets; below the middle of the stack it is the mirror image of the one above."""
        B = sol.model.linear_B(sol, tri, np.abs(z))
        B[2] *= np.sign(z)[:, None, None]
        return B.astype(np.float32)

    def see(self, sol: OmegaSolution) -> None:
        self.fields.append(self.sample(sol, self.tri, self.z))

    def _later(self, s, sec) -> List[Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]]:
        """For every sixth of a period until a pole meets its own field again: ``(point, cos, sin, sign)``, for the six points of all triangles in a row the
        point that holds now what this one will hold then, and how the vector is turned back."""
        from .sheet_loss import sixth_turn
        _angle, poles, sign = sixth_turn(sec)
        xy = np.einsum("dcT,qc->dqT", s.p[:, s.t[:, self.tri]], TRI_L).reshape(2, -1)
        r, a = np.hypot(xy[0], xy[1]), np.arctan2(xy[1], xy[0])
        whole, find = 2.0 * math.pi / sec.n_sectors, s.finder()
        number = np.full(s.T + 1, -1)                                                         # the last one for a point outside
        number[self.tri] = np.arange(self.tri.size)
        out = []
        for k in range(2 * sec.pole_pairs // math.gcd(abs(poles), 2 * sec.pole_pairs)):
            turn = k * math.radians(poles * 360.0 / sec.num_poles)
            n = np.floor((a + turn) / whole + 1e-12)
            b = a + turn - n * whole
            t, lam = find(r * np.cos(b), r * np.sin(b))
            far = np.abs(lam.T[:, None] - TRI_L[None]).max(2)                                  # (points, 6): which of the six points of that triangle it is
            q = far.argmin(1)
            if number[t].min() < 0 or far[np.arange(q.size), q].max() > 1e-5:
                raise ValueError("the poles of this mesh are not copies of one another, their fields cannot stand for each other: build the machine with steps")
            back = n * whole - turn
            out.append((q * self.tri.size + number[t], np.cos(back), np.sin(back), sign ** k * np.where(n.astype(int) % 2 == 0, 1.0, -1.0 if sec.antiperiodic else 1.0)))
        return out

    def rates(self, seconds: float) -> np.ndarray:
        """``dB/dt`` [T/s] in the magnets at the positions seen, ``(positions, 3, heights, 6, triangles)``: of the whole history of every point, exact for every
        harmonic that these positions can hold (the derivative of the losses in 2-D, :func:`losses.periodic_derivative`)."""
        from motor_ai_sim.simulation.losses import periodic_derivative
        n, sixths = len(self.fields), len(self.later)
        if n * sixths < 3:
            raise ValueError("fewer than three positions of a history: no rate of change can be read from them")
        D = periodic_derivative(seconds)(np.eye(n * sixths))[:n].reshape(n, sixths, n)
        shape = self.fields[0].shape
        out = np.zeros((n, *shape), np.float32)
        for i in range(shape[1]):                                                             # height by height: the whole history at once would be large
            B = np.stack([f[:, i] for f in self.fields]).astype(float).reshape(n, -1)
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
