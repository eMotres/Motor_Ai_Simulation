# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""Currents in a conducting shaft, with the field they make themselves.

A winding with less than one slot per pole and phase has parts of its field that are wider than a pole.  Seen from the rotor they turn, and being wide they
reach through the magnets and the yoke behind them into the shaft, a tube of aluminium in many machines.  The currents they drive there run along the shaft and
come back at its ends, and they are held off by their own field rather than by the resistance: without it an aluminium shaft would come out many times too hot.

The field without these currents is known from the solved positions, for every point of the shaft over the whole time until its pole meets the same field again
(:func:`magnets.later_sixths`).  For each of its harmonics, with ``J = curl T`` in the shaft and ``H = T - grad(omega)`` for the field of the currents,

    curl(curl(T) / sigma) + i w mu (T - grad(omega)) = -i w B,        div(D (T - grad(omega))) = 0,

``omega`` in the whole machine around one of the solved states, ``D`` the slope of the magnetisation curves there.  ``T`` has no part along the surface of the
shaft; across it, it is made of the edge functions of :class:`magnets.EdgeFunctions` times quadratics along the shaft, and along it of functions of place times
the slopes of these quadratics, so that it holds every gradient there is inside.  ``omega`` is therefore left out inside the shaft: it would say the same twice.
A shaft is the same everywhere along its length, so the modes along it separate; ``T`` is eliminated mode by mode, and what remains for ``omega`` is solved
with the preconditioner of the static problem, as for the sheets (:mod:`sheet_eddies`).

Without ends (``machine.plane()``) the current runs along an endless shaft, which is the case of the 2-D solver.  Steel: one permeability for the whole shaft, the mean
slope of its curve where the field alternates.  The shaft is as long as the stack.

Units: SI."""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import scipy.linalg as sla
import scipy.sparse as sp
import scipy.sparse.linalg as spl

from .magnets import EdgeFunctions, along_the_shaft, later_sixths
from .omega import MU0, OmegaModel, OmegaSolution, SheetIron
from .prism import GW, GZ, PHI, TRI_W, PlaneSpace
from .sheet_eddies import in_both, least_residual, linearised

__all__ = ["Shaft", "ShaftLoss", "ShaftCurrents", "own_field"]


class Shaft:
    """The current functions of a conducting body that fills the same triangles of ``model`` from the middle of the stack up: material ``number``, ``conductivity``
    [S/m]; ``ties`` as in :class:`magnets.EdgeFunctions`.  It knows nothing of the model any more and can be sent to a worker.

    ``T = sum(t_k Z_k)`` across the shaft and ``sum(s_k Z_k' / sqrt(rise_k))`` along it, ``Z_k`` the ``modes``; the unknowns of a mode are those of ``t`` and
    behind them those of ``s``, which an endless shaft does not have."""

    def __init__(self, model: OmegaModel, number: int, conductivity: float, ties: Optional[Tuple[np.ndarray, np.ndarray, float]] = None):
        s, material = model.space, model.material
        self.number, self.sigma, self.slabs = int(number), float(conductivity), np.flatnonzero((material == number).any(1))
        if self.sigma <= 0.0:
            raise ValueError("a shaft that does not conduct has no currents")
        self.tri = np.flatnonzero((material == number).any(0))
        if not self.tri.size or not (material[np.ix_(self.slabs, self.tri)] == number).all() or not np.array_equal(self.slabs, np.arange(self.slabs.size)):
            raise ValueError("a shaft fills the same triangles in every slab from the middle of the stack on")
        e = self.edges = EdgeFunctions(s.p, s.t[:, self.tri], ties)
        h = self.h = s.h[self.slabs]
        self.endless = isinstance(s, PlaneSpace)
        if self.endless:                                                                       # one mode, the same at every height
            self.rise, self.modes, self.slopes = np.zeros(1), np.full((3, 1), h[0] ** -0.5), np.zeros((3, 1))
            self.of_levels, self.of_slopes = np.full((1, 1), h[0] ** 0.5), np.zeros((1, 1))
        else:                                                                                  # nothing leaves by the end face; the middle of the stack is free
            M, S, chi, slope = along_the_shaft(np.r_[s.z[self.slabs], s.z[self.slabs[-1] + 1]])
            self.rise, vec = sla.eigh(S[:-1, :-1], M[:-1, :-1])
            self.modes, self.slopes = chi[:, :-1] @ vec, slope[:, :-1] @ vec / np.sqrt(self.rise)
            self.of_levels, self.of_slopes = M[:, :-1] @ vec, S[:, :-1] @ vec / np.sqrt(self.rise)       # integrals over the height of a level's function times those two
        self.weights = (h[:, None] * GW[None]).ravel()
        self.gradient = None if self.endless else e.gradient()
        # integral(F . function) in the plane for a vector field at the points, its two components one behind the other
        T = self.tri.size
        v = np.einsum("q,qadT->dqaT", TRI_W, e.w) * e.area * e.sg
        col = np.broadcast_to(np.arange(12 * T).reshape(2, 6, 1, T), v.shape)
        row = np.broadcast_to(e.loc[None, None], v.shape)
        on = row >= 0
        self.project = sp.csr_matrix((v[on], (row[on], col[on])), (e.n, 12 * T))

    def drive(self, B: np.ndarray) -> np.ndarray:
        """``integral(B . function)`` as ``(..., modes, functions across the shaft)`` for the flux density there ``(..., heights, points of both components in a row)``."""
        q = np.einsum("zm,...zp->...mp", self.modes * self.weights[:, None], B, optimize=True)
        return (self.project @ q.reshape(-1, q.shape[-1]).T).T.reshape(q.shape[:-1] + (-1,))

    def matrices(self, k: int) -> Tuple[sp.csr_matrix, sp.csr_matrix]:
        """``integral(curl T . curl T)`` and ``integral(T . T)`` of a mode."""
        e, r = self.edges, float(self.rise[k])
        if self.endless:
            return e.C, e.W
        D = e.W @ self.gradient
        N = e.matrix(np.einsum("q,qa,qb,T->abT", TRI_W, PHI, PHI, e.area, optimize=True), e.loc0, e.sg0, e.n0)
        return sp.bmat([[e.C + r * e.W, -math.sqrt(r) * D], [-math.sqrt(r) * D.T, self.gradient.T @ D]], "csr"), sp.block_diag([e.W, N], "csr")

    def split(self, v: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
        return v[..., :self.edges.n], v[..., self.edges.n:]

    def heat(self, v: np.ndarray) -> np.ndarray:
        """W/m3 in every prism of the shaft from the current functions ``v`` (modes, functions), peak values."""
        e = self.edges
        t, s = self.split(v)
        f = np.where(e.loc >= 0, t[:, np.maximum(e.loc, 0)], 0.0) * e.sg                        # (modes, 8, T)
        J2 = np.abs(np.einsum("zm,maT,qaT->zqT", self.modes, f, e.c, optimize=True)) ** 2
        if not self.endless:
            g = np.where(e.loc0 >= 0, s[:, np.maximum(e.loc0, 0)], 0.0) * e.sg0
            J = np.einsum("zm,maT,qdaT->dzqT", self.slopes, g, e.dphi, optimize=True)
            J -= np.einsum("zm,maT,qadT->dzqT", self.slopes * np.sqrt(self.rise), f, e.w, optimize=True)
            J2 += (np.abs(J) ** 2).sum(0)
        return 0.5 / self.sigma * np.einsum("g,q,kgqT->kT", GW, TRI_W, J2.reshape(self.slabs.size, 3, 6, -1))


class ShaftLoss:
    """``m = ShaftLoss(machine, conductivity); m.see(solution) ... (the positions of one sixth of a period, in order); m.loss(electrical frequency, own)``.

    ``model``: the machine without ends (``machine.plane()``) instead of the whole one."""

    def __init__(self, machine, conductivity: float, model: Optional[OmegaModel] = None):
        self.model, sect, sec = machine.model if model is None else model, machine.sect, machine.section
        ties = (sect.slaves, sect.masters, -1.0 if sec.antiperiodic else 1.0) if sect.slaves.size else None
        self.shaft = Shaft(self.model, machine.names["shaft"], conductivity, ties)
        self.later = later_sixths(self.model.space, sec, self.shaft.tri)
        self.fields: List[np.ndarray] = []
        self.pushed: List[np.ndarray] = []                                                   #: beside ``fields``: what the changing currents alone do to them, per electrical radian

    # ── fields ──
    @staticmethod
    def sample(sol: OmegaSolution, number: int, tri: np.ndarray, slabs: np.ndarray) -> np.ndarray:
        """The flux density across the shaft, ``(2, heights, 6 points * triangles)``: three heights in every slab."""
        m, s = sol.model, sol.model.space
        for i, g in enumerate(m._iron):
            if g["number"] == number:
                B = (m.answer_in_iron(sol, i) if sol.state is None else g["law"].linearise(sol.state[i], tangent=False)[1])[:2]
                break
        else:
            B = m.linear_B(sol, tri, (s.z[slabs][:, None] + s.h[slabs][:, None] * GZ[None]).ravel())[:2]
        return B.reshape(2, 3 * len(slabs), -1).astype(np.float32)

    @property
    def place(self) -> Tuple[int, np.ndarray, np.ndarray]:
        """What :meth:`sample` wants to know behind the solution."""
        return self.shaft.number, self.shaft.tri, self.shaft.slabs

    def see(self, sol: OmegaSolution) -> None:
        self.fields.append(self.sample(sol, *self.place))

    def harmonics(self, fields: Optional[Sequence[np.ndarray]] = None) -> Tuple[np.ndarray, np.ndarray]:
        """The field over the whole time until a pole meets it again, harmonic by harmonic (peak values): :meth:`Shaft.drive` as ``(harmonics from the first,
        modes, functions)``, and how much the field alternates in every point (mean square)."""
        B, q = np.stack(self.fields if fields is None else fields), self.shaft
        n, points = len(B), B.shape[-1]
        N, modes = n * len(self.later), q.modes.shape[1]
        g, square, mean = np.empty((N, modes, q.edges.n), np.float32), np.zeros((B.shape[2], points)), np.zeros((B.shape[2], 2 * points))
        for k, (at, c, z, sign) in enumerate(self.later):
            v = B[..., at] * sign
            v = np.concatenate([c * v[:, 0] - z * v[:, 1], z * v[:, 0] + c * v[:, 1]], -1)     # (positions, heights, points of both components)
            g[k * n:(k + 1) * n] = q.drive(v)
            square += (v[..., :points] ** 2 + v[..., points:] ** 2).sum(0) / N
            mean += v.sum(0) / N
        f = np.stack([np.fft.rfft(g[:, m], axis=0).astype(np.complex64) for m in range(modes)], 1) * np.float32(2.0 / N)
        return f[1:(N + 1) // 2], square - mean[:, :points] ** 2 - mean[:, points:] ** 2

    # ── loss ──
    def loss(self, frequency: float, own: Any, *, harmonics: int = 4, like: Optional[Dict[str, Any]] = None, density: bool = False) -> Dict[str, Any]:
        """Watts of the whole machine at the electrical ``frequency`` [Hz].  ``own``: a solved state, or whoever does ``(shaft, power, tasks)`` of
        :func:`own_field`.  The ``harmonics`` that count most are solved with the field of their currents, those that count for nothing left out; what holds the
        others off is read between these.  ``like``: the result of the machine without ends, which costs next to nothing and tells what to expect.

        ``rotor_share``: the part of the loss that brakes the rotor (see :mod:`slot_loss`: the rest is drawn at the terminals); all of it without :attr:`pushed`."""
        if len(self.fields) * len(self.later) < 4:
            raise ValueError("fewer than four positions of a history")
        g, power = self.harmonics()
        c, q, e = self.model.copies, self.shaft, self.shaft.edges
        freq = 6.0 * frequency / len(self.later) * np.arange(1, len(g) + 1)
        w = 2.0 * math.pi * freq
        free = np.zeros(len(g))                                                                # as if nothing but the resistance held them
        for k, r in enumerate(q.rise):                                                         # T across the shaft alone will do, its part along it is a gradient less
            lu, form = spl.splu((e.C + (r + 1e-6 / float(e.area.sum())) * e.W).tocsc()), e.C + r * e.W
            for b in (g[:, k].real, g[:, k].imag):
                x = lu.solve(np.ascontiguousarray(b.T, float))
                free += 0.5 * w * w * q.sigma * c * (x * (form @ x)).sum(0)
        held = np.where(free > 0.0, w ** -1.5, 0.0) if like is None else like["held"]          # what is left of them: where the skin is thin, or in the section
        size = free * held
        order = np.sort(np.argsort(-size)[:harmonics])
        order = order[size[order] > (1e-9 if like is None else 5e-3) * size.sum()]
        tasks = [(float(freq[j]), g[j].astype(np.complex128)) for j in order]
        answers = (own if callable(own) else lambda *what: own_field(own, *what))(q, power, tasks) if tasks else []
        each = np.zeros(len(g))
        if order.size:
            part = np.array([P * c for P, _v in answers]) / size[order]
            each = size * np.exp(np.interp(np.log(freq), np.log(freq[order]), np.log(part)))
        top = np.argsort(-each)[:8]
        out = {"loss": float(each.sum()), "solved": float(each[order].sum()), "unhindered": float(free.sum()), "conductivity": q.sigma, "frequency": float(frequency),
               "by_frequency": [(float(freq[j]), float(each[j]), float(free[j]), bool(j in order)) for j in sorted(top)], "held": each / np.maximum(free, 1e-300), "rotor_share": 1.0}
        if self.pushed and answers:                                                          # the currents of a harmonic against what drives them: its own field takes no power
            push = self.harmonics(self.pushed)[0]
            drawn = sum(-math.pi * frequency * float(np.vdot(v, push[j]).real) for j, (_P, v) in zip(order, answers))
            given = sum(-0.5 * w[j] * float(np.vdot(v, 1j * g[j]).real) for j, (_P, v) in zip(order, answers))      # the loss, but for what the solver left over
            out["rotor_share"] = 1.0 - drawn / given
        if density:
            p = np.zeros((q.slabs.size, q.tri.size))
            for _P, v in answers:
                p += q.heat(v)
            whole = float((p * q.h[:, None] * e.area).sum()) * c
            out.update(density=(p * (out["loss"] / whole if whole > 0.0 else 0.0)).astype(np.float32), slabs=q.slabs, triangles=q.tri)
        return out


def own_field(sol: OmegaSolution, shaft: Shaft, power: np.ndarray, tasks: Sequence[Tuple[float, np.ndarray]],
              made: Optional[Dict[Any, Any]] = None) -> List[Tuple[float, np.ndarray]]:
    """:meth:`ShaftCurrents.driven` for every task ``(frequency, Shaft.drive(field))`` around one solved state.  ``made``: see :func:`sheet_eddies.linearised`."""
    e = ShaftCurrents(sol, shaft, power, made)
    return [e.driven(f, g) for f, g in tasks]


class ShaftCurrents:
    """The shaft and the machine around it for small alternating currents on top of a solved field; ``power``: weights of the points for the mean slope of a steel shaft."""

    def __init__(self, sol: OmegaSolution, shaft: Shaft, power: Optional[np.ndarray] = None, made: Optional[Dict[Any, Any]] = None):
        m, s, e = sol.model, sol.model.space, shaft.edges
        self.model, self.shaft, law = m, shaft, m.materials[shaft.number]
        even: Dict[int, float] = {}
        if isinstance(law, SheetIron) and not sol.linear_iron:
            i = next(i for i, g in enumerate(m._iron) if g["number"] == shaft.number)
            w = m._iron[i]["weights"] * (1.0 if power is None else power.reshape(m._iron[i]["weights"].shape))
            D = law.linearise(sol.state[i])[2]
            self.mu = float(((D[0, 0] + D[1, 1]) * w).sum() / (2.0 * w.sum()))
            even[shaft.number] = self.mu
        else:
            self.mu = MU0 * float(law.mu_r)
        self.K = linearised(sol, made, even)[0]
        conn = s.conn[:, shaft.tri]
        red, sign = s.red2[conn], s.sgn2[conn]

        def onto(blocks: np.ndarray, loc: np.ndarray, sg: np.ndarray, n: int) -> sp.csr_matrix:
            k = len(loc)
            row, col = np.repeat(red, k, 0), np.tile(loc, (6, 1))
            on = (row >= 0) & (col >= 0)
            return sp.csr_matrix(((blocks.reshape(6 * k, -1) * np.repeat(sign, k, 0) * np.tile(sg, (6, 1)))[on], (row[on], col[on])), (s.n2, n))

        across = onto(np.einsum("q,qdbT,qadT,T->baT", TRI_W, s.dphi[:, :, :, shaft.tri], e.w, e.area, optimize=True), e.loc, e.sg, e.n)
        along = onto(np.einsum("q,qb,qa,T->baT", TRI_W, PHI, PHI, e.area, optimize=True), e.loc0, e.sg0, e.n0)
        self.first, last = (0, 1) if shaft.endless else (s.fine.first, s.fine.last)
        self.parts = [(across, across.T.tocsr(), self._levels(shaft.of_levels, last))] + ([] if shaft.endless else [(along, along.T.tocsr(), self._levels(shaft.of_slopes, last))])
        inside = np.zeros(s.n2, bool)
        inside[red[(e.loc0 >= 0) & (red >= 0)]] = True
        keep = np.ones((last - self.first, s.n2), bool)
        keep[:len(shaft.of_levels) - (0 if shaft.endless else 1) - self.first, inside] = False  # the face at the end belongs to both sides
        self.keep = keep.ravel()
        self.forms = [shaft.matrices(k) for k in range(len(shaft.rise))]

    def _levels(self, what: np.ndarray, last: int) -> np.ndarray:
        out = np.zeros((last - self.first, what.shape[1]))
        at = np.arange(self.first, min(last, len(what)))
        out[at - self.first] = what[at]
        return out

    def driven(self, frequency: float, g: np.ndarray, tol: float = 3e-3, maxiter: int = 400) -> Tuple[float, np.ndarray]:
        """``(loss [W] of this mesh, T (modes, functions))`` when the field ``g`` = :meth:`Shaft.drive`, peak values, alternates in it."""
        q, w, n2 = self.shaft, 2.0 * math.pi * float(frequency), self.model.space.n2
        lu = [spl.splu((C + 1j * w * self.mu * q.sigma * M).tocsc()) for C, M in self.forms]
        g = np.asarray(g, complex)
        if not q.endless:                                                                      # the field has no sources: against a gradient there is nothing
            g = np.concatenate([g, -(q.gradient.T @ g.T).T / np.sqrt(q.rise)[:, None]], 1)

        def hold(f: np.ndarray) -> np.ndarray:
            return q.sigma * np.array([a.solve(v) for a, v in zip(lu, f)])

        def down(x: np.ndarray) -> np.ndarray:
            x = x.reshape(-1, n2)
            return self.mu * np.concatenate([(Gt @ (Z.T @ x).T).T for _G, Gt, Z in self.parts], 1)

        def up(v: np.ndarray) -> np.ndarray:
            return self.mu * sum(Z @ (G @ a.T).T for (G, _Gt, Z), a in zip(self.parts, q.split(v))).ravel() * self.keep

        def A(v: np.ndarray) -> np.ndarray:
            return in_both(lambda u: self.K @ u, v) * self.keep - 1j * w * up(hold(down(v)))

        x, _r, self.steps = least_residual(A, -1j * w * up(hold(g)), lambda r: self.model._prec(r) * self.keep, tol, maxiter)
        v = 1j * w * hold(down(x) - g)
        P = sum(float(np.vdot(a, C @ a).real) for a, (C, _M) in zip(v, self.forms))
        return 0.5 / q.sigma * P, v
