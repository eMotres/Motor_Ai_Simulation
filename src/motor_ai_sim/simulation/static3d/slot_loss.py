# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""What the strips of a winding lose in the slots beyond their plain resistance, from the fields of the machine at work.

The static solution (:mod:`omega`) knows the field in which every strip lies when its current is spread evenly.  In truth the voltage which that field induces across
a strip drives current up on one side of it and down on the other, over the whole length of the stack.  These currents have a field of their own, the iron
around the slot mirrors it, and it weakens the one that drives them.  Slab by slab of the stack and harmonic by harmonic, in the plane of the section::

    -div(nu grad a) = J                                               everywhere, J = 0 outside the strips
    rho J = -j w (A + a - their mean over the strip)                  in every strip: its current is given, what goes up comes down

with ``A`` the potential of the static field along the strips, integrated from its flux density, ``a`` that of the extra currents, and ``nu`` what the solved state
of the iron answers to a small change.  The strips need no triangles of their own: they are points with weights (:class:`Bars`), the field is that of the
machine's mesh.  Harmonics with an even current have no part in common with the extra ones, so the loss simply comes on top.

Towards the ends of the stack the field across the slots falls to three quarters of what it is in the middle, over a depth of a slot or two, and the loss to little
more than half: a stack of 10 to 15 mm loses 20 to 30 % less in its slots than its section promises, one of 90 mm 5 %.

**Who pays.**  The extra currents take their power from the voltage that drives them, and that has two sources: the currents of the phases change, and the magnets
go by.  The part of the first is drawn at the terminals, that of the second brakes the rotor.  With ``A'`` the change of the potential that the changing currents alone
would make (rotor held, the iron on the slope of its curve: :meth:`omega.OmegaModel.answer`)::

    at the terminals = - mean over a period of integral(J . A')        the rest of the loss = power taken from the rotor = drag x speed

The torque of the static solution knows nothing of this drag.  Without current all of the loss is the rotor's.  The same holds for the currents in the magnets
(:mod:`magnets`) and in the shaft (:mod:`shaft_loss`), where it can be less than nothing: a wide wave of the winding that outruns the rotor pulls it along.

Approximations: the iron answers in one position of the rotor for all of them (:meth:`SlotLoss.iron`); along the shaft the field changes slowly against the width
of a strip.  The end turns are in :mod:`strip_loss`.  Units: SI, for the whole machine."""
from __future__ import annotations

import copy
import math
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spl

from .motor_geometry import MM
from .omega import MU0, OmegaModel, OmegaSolution
from .prism import TRI_W, PlaneSpace, _tri_p2
from .sheet_loss import sixth_turn
from .strip_coil import coil_angles_deg
from .strip_loss import StripLoss

__all__ = ["Bars", "SlotLoss", "potential_space"]

#: two Gauss points on (-1/2, 1/2)
_G2 = 0.5 / math.sqrt(3.0) * np.array([-1.0, 1.0])


def potential_space(space: PlaneSpace, antiperiodic: bool) -> PlaneSpace:
    """The same section for the potential along the shaft: nothing is held at the outer circle (the field may leave it), and where the ties allow a constant, one
    vertex is."""
    s = copy.copy(space)
    s.zero = None
    if not antiperiodic:
        s.zero = np.zeros(s.V, bool)
        s.zero[int(np.argmax(np.hypot(*s.p)))] = True
    s._number()
    return s


class Bars:
    """Long bars in a section.  ``space`` from :func:`potential_space`; ``D`` = dB/dH in the plane ``(2, 2, 6 points, triangles)`` [H/m]; the bars as points ``xy``
    (2, n) [m] of the weight ``area`` [m2], the number of the bar ``bar`` of each, ``sign`` = -1 for points that stand in the sector turned over."""

    def __init__(self, space: PlaneSpace, D: np.ndarray, xy: np.ndarray, area: np.ndarray, bar: np.ndarray, rho: float, sign: Optional[np.ndarray] = None):
        s, n = space, len(area)
        nu = D / (D[0, 0] * D[1, 1] - D[0, 1] * D[1, 0])                     # curl(a) = grad(a) turned by a quarter: the reluctivity turned back is D / det D
        K = np.einsum("q,qiaT,ijqT,qjbT,T->abT", TRI_W, s.dphi, nu, s.dphi, s.area, optimize=True)
        matrix = s.fine.matrix(s.fine.gather(K.reshape(36, -1))).tocsc()
        tri, lam = s.finder()(xy[0], xy[1])
        if (tri < 0).any():
            raise ValueError("%d points of the strips lie outside the mesh" % int((tri < 0).sum()))
        node, phi = s.conn[:, tri].T, _tri_p2(lam.T)[0]
        phi = phi * s.sgn2[node] * (1.0 if sign is None else np.asarray(sign, float)[:, None])
        col, row = s.red2[node], np.repeat(np.arange(n)[:, None], 6, 1)
        ok = col >= 0
        points = sp.csr_matrix((phi[ok], (row[ok], col[ok])), shape=(n, s.n2))
        self._set_operators(matrix, points, area, bar, rho)

    @classmethod
    def from_operators(cls, K: sp.spmatrix, P: sp.spmatrix, area: np.ndarray,
                       bar: np.ndarray, rho: float) -> "Bars":
        """Use a prepared plane stiffness and strip sampling on another mesh."""
        obj = cls.__new__(cls)
        obj._set_operators(K, P, area, bar, rho)
        return obj

    def _set_operators(self, K, P, area, bar, rho):
        self.K, self.P = K.tocsc(), P.tocsr()
        self.area, self.bar, self.rho = np.asarray(area, float), np.asarray(bar, int), float(rho)
        if self.P.shape[0] != len(self.area) or len(self.area) != len(self.bar):
            raise ValueError("strip samples, weights and bar ids must agree")
        if self.K.shape != (self.P.shape[1], self.P.shape[1]) or self.rho <= 0.0:
            raise ValueError("strip stiffness, sampling and resistivity are incompatible")
        if len(self.bar) == 0 or self.bar.min() < 0 or self.bar.max() >= len(np.unique(self.bar)):
            raise ValueError("strip ids must be contiguous from zero")
        if np.any(self.area <= 0.0):
            raise ValueError("strip weights must be positive")
        self._sum = sp.csr_matrix((self.area, (self.bar, np.arange(len(self.area)))))
        self._of = np.asarray(self._sum.sum(1)).ravel()
        C = self._sum @ self.P
        self.M = (self.P.T @ sp.diags(self.area) @ self.P - C.T @ sp.diags(1.0 / self._of) @ C).tocsc()

    def uneven(self, v: np.ndarray) -> np.ndarray:
        """Values at the points less their mean over the bar."""
        return v - (self._sum @ v / self._of[:, None])[self.bar]

    def currents(self, A: np.ndarray, omega: float) -> np.ndarray:
        """Current density beyond the even one [A/m2] for potentials ``A`` (points, cases) [Vs/m], peak values, complex."""
        A, k = self.uneven(A), -1j * omega / self.rho
        a = spl.splu((self.K - k * self.M).tocsc()).solve(k * (self.P.T @ (self.area[:, None] * A)))
        return k * (A + self.uneven(self.P @ a))

    def loss(self, A: np.ndarray, omega: float) -> np.ndarray:
        """Watts per metre [W/m] beyond the even current, one number per column of ``A``."""
        return 0.5 * self.rho * (self.area[:, None] * np.abs(self.currents(A, omega)) ** 2).sum(0)


class SlotLoss:
    """``m = SlotLoss(machine, resistivity); m.see(solution) ... (the positions of one sixth of a period, in order); m.loss(frequency, m.iron(solution))``.

    ``model``: the machine without ends (``machine.plane()``) instead of the whole one.  ``cells``: of a strip across its width, two points in each."""

    def __init__(self, machine, resistivity: float, model: Optional[OmegaModel] = None, *, cells: int = 8):
        coil, sec = machine.coil, machine.section
        self.section, self.coil, self.rho = sec, coil, float(resistivity)
        space = (machine.model if model is None else model).space
        half = 0.5 * MM * sec.stack_mm
        if isinstance(space, PlaneSpace):
            z, self.height, self._plane = np.array([0.5 * space.h[0]]), np.array([half]), space
        else:
            level = space.z[space.z < half * (1.0 + 1e-9)]
            z, self.height = 0.5 * (level[1:] + level[:-1]), np.diff(level)
            self._plane = PlaneSpace(space.p, space.t, 1.0, ties=space.ties, zero=space.zero, slip=space.slip)
        self.z = z
        angles = coil_angles_deg(sec.geo)
        self.angle, _m, self.sign = sixth_turn(sec)
        n = len(angles)
        step = int(round(self.angle * n / 360.0)) % n
        self.kinds = math.gcd(step, n)                                                       # coils that never stand where another one stood
        # every coil of the sector: which kind, how many sixths of a period later
        self.coils = [next((r, k) for k in range(n) for r in range(self.kinds) if (r + k * step) % n == i) for i in range(n // sec.n_sectors)]
        u = ((np.arange(cells)[:, None] + 0.5 + _G2[None]) / cells).ravel() * coil.strip_w
        v = _G2 * coil.strip_h
        pos = coil.positions
        side = np.array([1.0, -1.0])[:, None, None]
        x = side * (coil.x_in + np.array([c for _k, c in pos])[:, None] * coil.column_pitch + u)              # (sides, strips, points across)
        y = np.broadcast_to(np.array([coil.layer_top[k] - 0.5 * coil.strip_h for k, _c in pos])[:, None], x.shape)
        self._u, self._v, self._side = u * MM, v * MM, side
        self.shape = x.shape
        self._whole = 2.0 * math.pi / sec.n_sectors
        self._images = [self._fold(x[None], y[None], np.radians(angles[:self.kinds])[:, None, None, None] - k * math.radians(self.angle)) for k in range(6)]
        self._turn = [k * math.radians(self.angle) - np.radians(angles[:self.kinds])[:, None, None, None] + q[3] for k, q in enumerate(self._images)]
        at = (6, self.kinds, z.size) + x.shape
        self.points = tuple(np.broadcast_to(np.stack([q[i] for q in self._images])[:, :, None], at) for i in (0, 1)) + (np.broadcast_to(z[:, None, None, None], at),)
        # the strips of the sector as points with weights, coil by coil
        X, Y = x[..., None], y[..., None] + v
        own = [self._fold(np.broadcast_to(X, Y.shape), Y, math.radians(angles[i])) for i in range(len(self.coils))]
        self._xy = np.stack([np.concatenate([q[i].ravel() for q in own]) for i in (0, 1)])
        self._turned = np.concatenate([q[2].ravel() for q in own])
        self._area = np.full(self._xy.shape[1], coil.strip_w * coil.strip_h * MM * MM / (u.size * v.size))
        self._bar = np.repeat(np.arange(len(own) * 2 * len(pos)), u.size * v.size)
        self.samples: List[np.ndarray] = []
        self.pushed: List[np.ndarray] = []                                                   #: beside ``samples``: what the changing currents alone do to that field, per electrical radian

    def _fold(self, x: np.ndarray, y: np.ndarray, turn: Any) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """A place in the frame of a coil that stands at ``turn``, brought back into the sector: ``x``, ``y`` [m], the sign of the field there and by how much the
        sector was turned."""
        a, r, whole = np.arctan2(y, x) + turn, np.hypot(x, y) * MM, self._whole
        m = np.floor(a / whole) if self.section.n_sectors > 1 else np.zeros(np.shape(a))
        return r * np.cos(a - m * whole), r * np.sin(a - m * whole), np.where(m.astype(int) % 2 == 0, 1.0, -1.0 if self.section.antiperiodic else 1.0), m * whole

    sample = staticmethod(StripLoss.sample)

    def see(self, sol: OmegaSolution) -> None:
        self.samples.append(self.sample(sol, *self.points))

    @staticmethod
    def iron(sol: OmegaSolution) -> np.ndarray:
        """``dB/dH`` in the plane of the sheets around a solved state, in the middle of the stack: ``(2, 2, 6 points, triangles)`` [H/m]."""
        m = sol.model
        D = np.zeros((2, 2, 6, m.space.T))
        D[0, 0] = D[1, 1] = m._mu(sol.linear_iron)[0][0]
        for g, h in zip(m._iron, sol.state or []):
            i = np.flatnonzero(g["slabs"] == 0)
            if i.size:
                on = slice(None) if g["on"] is None else g["on"][i[0]]
                D[..., g["tri"][on]] = g["law"].linearise(h[:, i[0], 0][..., on])[2][:2, :2]
        return D

    def history(self, samples: Optional[List[np.ndarray]] = None) -> Tuple[np.ndarray, np.ndarray]:
        """Flux density across the strips over the period, ``(times, kinds of coil, slabs, sides, strips, points)``: along the tooth, and across it to the coil's +x."""
        up, out = [], []
        for k, (_x, _y, sign, _w) in enumerate(self._images):
            c, s, sg = (q[:, None] for q in (np.cos(self._turn[k]), np.sin(self._turn[k]), sign * self.sign ** k))
            for B in self.samples if samples is None else samples:
                b = B[:, k].astype(float) * sg
                out.append(c * b[0] - s * b[1])
                up.append(s * b[0] + c * b[1])
        return np.stack(up), np.stack(out)

    def potentials(self, harmonics: int, samples: Optional[List[np.ndarray]] = None) -> List[Tuple[int, np.ndarray]]:
        """Per harmonic the static potential at the points of all strips of the sector, ``(points, slabs)``, peak values, complex; without the harmonics that are not
        there (the even ones)."""
        By, Bx = self.history(samples)
        n = len(By)
        fy, fx = (np.fft.rfft(v, axis=0)[:n // 2] * (2.0 / n) for v in (By, Bx))
        # dA/dx = -By, dA/dy = Bx; outward is -x on the second side
        A = np.concatenate([np.zeros(fy.shape[:-1] + (1,)), np.cumsum(0.5 * (fy[..., 1:] + fy[..., :-1]) * np.diff(self._u), axis=-1)], axis=-1) * -self._side
        A = A[..., None] + fx[..., None] * self._v                                             # (harmonics, kinds, slabs, sides, strips, across, thick)
        big, out = np.abs(A).max(), []
        for h in range(1, min(harmonics + 1, len(A))):
            if np.abs(A[h]).max() > 1e-6 * big:
                later = [A[h, r] * self.sign ** k * np.exp(-1j * h * k * math.pi / 3.0) for r, k in self.coils]
                out.append((h, np.concatenate([q.reshape(self.z.size, -1) for q in later], 1).T))
        return out

    def loss(self, frequency: float, iron: np.ndarray, *, slip: Any = None, harmonics: int = 15, currents: bool = False) -> Dict[str, Any]:
        """Watts beyond the plain resistance in the slots of the whole machine at the electrical ``frequency`` [Hz], over the harmonics, the slabs [W/m of machine] and
        the strips of a coil; ``without_reaction``: the same if the extra currents had no field.  What lies above ``up_to_harmonic`` is left out.  ``slip``: the ties of
        the rotor position ``iron`` belongs to, if it is not the first one.  ``from_the_rotor``: the part of the watts that brakes it, if :attr:`pushed` is there.
        ``currents``: also the current density beyond the even one along the shaft, per harmonic ``(harmonic, (coils of the sector, sides +x and -x, strips, points
        across from the tooth outward, points over the thickness from the gap side, slabs))``, peak values, complex."""
        plane = self._plane if slip is None else self._plane.with_slip(slip)
        bars = Bars(potential_space(plane, self.section.antiperiodic), iron, self._xy, self._area, self._bar, self.rho, self._turned)
        w0, k, h = 2.0 * math.pi * frequency, 2.0 * self.section.n_sectors, 0
        per_slab, plain, by = np.zeros(self.z.size), 0.0, []
        strips = np.zeros((len(self.coils) * 2 * self.shape[1], self.z.size))
        push, drawn, flows = dict(self.potentials(harmonics, self.pushed)) if self.pushed else {}, 0.0, []
        for h, A in self.potentials(harmonics):
            J = bars.currents(A, h * w0)
            if currents:
                flows.append((h, J.reshape(len(self.coils), 2, self.shape[1], self.shape[2], -1, self.z.size)))
            if h in push:
                drawn -= 0.5 * k * w0 * float((self._area[:, None] * (J * np.conj(push[h])).real).sum(0) @ self.height)
            p = 0.5 * self.rho * np.asarray(bars._sum @ np.abs(J) ** 2)                      # (strips of the sector, slabs) [W/m]
            strips += p
            per_slab += p.sum(0)
            by.append((h * frequency, k * float(p.sum(0) @ self.height)))
            plain += k * float(0.5 * (h * w0) ** 2 / self.rho * (self._area[:, None] * np.abs(bars.uneven(A)) ** 2).sum(0) @ self.height)
        each = strips.reshape(len(self.coils), 2, self.shape[1], self.z.size)
        loss = k * float(per_slab @ self.height)
        return {"loss": loss, **({"from_the_rotor": loss - drawn} if self.pushed else {}), **({"currents": flows} if currents else {}), "without_reaction": plain, "by_frequency": by, "up_to_harmonic": h, "per_metre": (k / 2.0 * per_slab).tolist(),
                "height_mm": (self.height / MM).tolist(), "by_strip": (k * each.sum((0, 1)) @ self.height).tolist(), "strips_W_m": each,
                "width_over_skin_depth": self.coil.strip_w * MM / math.sqrt(2.0 * self.rho / (w0 * MU0))}
