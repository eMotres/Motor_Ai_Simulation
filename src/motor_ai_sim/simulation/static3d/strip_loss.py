# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""What the strips of a coil lose outside the iron beyond their plain resistance: the end turns at work, with the field of the whole machine around them.

At any place along the turn the strips of a coil are a pile of long bars.  The static solution (:mod:`omega`) knows the field they stand in when the current is
spread evenly over every strip.  In truth the voltage induced across the width of a strip drives current out on one side of it and back on the other, all along
the turn, and those currents weaken the field that drives them.  Bar by bar, in cells of the cross-section::

    rho J + dA/dt = E_k,     A = A(static) - mu0 / 2 pi * sum(ln(distance) * (J - mean J) dS),     sum(J dS) = the current of the strip

with one ``E_k`` for every strip, because all of them are in series.  What comes out on top of the even current is the loss (:class:`Pile`).

Approximations: the bends count as straight; the field of the redistributed current is that of free air, the end face of the stack does not mirror it; nothing
is said about the part in the slot, where the iron does: that is the 2-D solver's.  Units: SI, for the whole machine."""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import scipy.linalg as sla

from .motor_geometry import MM
from .omega import MU0, OmegaSolution
from .sheet_loss import sixth_turn
from .strip_coil import coil_angles_deg

__all__ = ["Pile", "StripLoss", "places_along"]

#: so many cells may a pile have: its matrix is a full one and is solved harmonic by harmonic
MOST = 2400


def places_along(coil, arc: int = 7) -> Tuple[int, int, int]:
    """Into how many pieces half an end turn is cut: the leg outside the iron, the bend; and the bridge over the tooth."""
    over, b, w = coil.z_leg - coil.stack_half, coil.x_in - coil.r_bend, coil.columns_width
    return (max(int(math.ceil(over / (0.25 * w))), 1) if over > 1e-9 else 0), arc, (max(int(math.ceil(2.0 * b / (0.5 * w))), 1) if b > 1e-9 else 0)


class Pile:
    """Long parallel bars cut into cells: centres ``xy`` (2, n) [m], areas ``area`` [m2], number of the bar ``bar`` of every cell, resistivity ``rho`` [Ohm m];
    ``size``: mean side of a cell, for the field of a cell at its own place."""

    def __init__(self, xy: np.ndarray, area: np.ndarray, bar: np.ndarray, rho: float, size: Optional[float] = None):
        self.area, self.bar, self.rho = np.asarray(area, float), np.asarray(bar), float(rho)
        n, k = self.area.size, int(self.bar.max()) + 1
        d = np.hypot(xy[0][:, None] - xy[0][None], xy[1][:, None] - xy[1][None])
        np.fill_diagonal(d, 0.44705 * (np.sqrt(self.area) if size is None else size))                   # geometric mean distance of a square from itself
        self._m = -MU0 / (2.0 * math.pi) * np.log(d) * self.area[None]
        self._one = (self.bar[:, None] == np.arange(k)[None]).astype(float)                                 # (cells, bars)
        self.n = n

    def currents(self, A: np.ndarray, omega: float) -> np.ndarray:
        """Current density beyond the even one [A/m2], ``(cells, cases)``, for the static vector potential ``A`` along the bars (cells, cases) [Vs/m]; peak values,
        complex; a constant in every bar plays no part."""
        n, k = self.n, self._one.shape[1]
        K = np.zeros((n + k, n + k), complex)
        K[:n, :n] = 1j * omega * self._m
        K[np.arange(n), np.arange(n)] += self.rho
        K[:n, n:] = -self._one
        K[n:, :n] = self._one.T * self.area[None]
        return sla.solve(K, np.vstack([-1j * omega * A, np.zeros((k, A.shape[1]))]), overwrite_a=True, overwrite_b=True)[:n]

    def watts(self, J: np.ndarray) -> np.ndarray:
        """Watts per metre [W/m] of the currents ``J``, one number per case."""
        return 0.5 * self.rho * (self.area[:, None] * np.abs(J) ** 2).sum(0)

    def loss(self, A: np.ndarray, omega: float) -> np.ndarray:
        """Watts per metre [W/m] beyond an even current, one number per column of ``A``."""
        return self.watts(self.currents(A, omega))


class StripLoss:
    """``m = StripLoss(machine, resistivity); m.see(solution) ... (the positions of one sixth of a period, in order); m.loss(electrical frequency)``."""

    def __init__(self, machine, resistivity: float, *, cells: int = 14, across: int = 0, arc: int = 7):
        coil, sec = machine.coil, machine.section
        self.section, self.coil, self.rho = sec, coil, float(resistivity)
        angles = coil_angles_deg(sec.geo)
        self.coils = len(angles)
        self.angle, _m, self.sign = sixth_turn(sec)
        # along the turn: from the end face up the leg, round the bend, over the tooth and down again; (point of the inner contour, outward normal, length)
        r, b, w = coil.r_bend, coil.x_in - coil.r_bend, coil.columns_width
        mid, places = r + 0.5 * w, []
        over = coil.z_leg - coil.stack_half
        n, arc, tops = places_along(coil, arc)
        leg = [((coil.x_in, coil.stack_half + over * (i + 0.5) / n), 0.0, over / n) for i in range(n)]
        bend = [((b + r * math.cos(a), coil.z_leg + r * math.sin(a)), a, mid * 0.5 * math.pi / arc) for a in (np.arange(arc) + 0.5) * 0.5 * math.pi / arc]
        top = [((b - 2.0 * b * (i + 0.5) / tops, coil.z_leg + r), 0.5 * math.pi, 2.0 * b / tops) for i in range(tops)]
        back = [((-p[0], p[1]), math.pi - a, ds) for p, a, ds in (leg + bend)[::-1]]
        places = leg + bend + top + back
        at, phi = np.array([p[0] for p in places]), np.array([p[1] for p in places])
        self.length = MM * np.array([p[2] for p in places])
        self.along = np.cumsum(self.length) - 0.5 * self.length
        pos = coil.positions
        rows = lambda n: across or max(int(round(coil.strip_h / (coil.strip_w / n))), 1)
        while cells > 2 and len(pos) * cells * rows(cells) > MOST:                                          # many round wires: fewer cells in each of them
            cells -= 1
        nh = rows(cells)
        # across a strip: finer towards both edges, where the current goes
        g = 0.5 * coil.strip_w * (1.0 - np.cos(np.linspace(0.0, math.pi, cells + 1)))
        q = 0.6 * g + 0.4 * np.linspace(0.0, coil.strip_w, cells + 1)
        dq, qm = np.diff(q), 0.5 * (q[1:] + q[:-1])
        v = ((np.arange(nh) + 0.5) / nh - 0.5) * coil.strip_h
        # the middles of the cells see less of the strip than there is; a little further out the loss in an even field is exact, however few there are
        qm = 0.5 * coil.strip_w + (qm - 0.5 * coil.strip_w) / math.sqrt(1.0 - float(((dq / coil.strip_w) ** 3).sum()))
        v = v / math.sqrt(1.0 - nh ** -2.0) if nh > 1 else v
        d = np.concatenate([c * coil.column_pitch + qm for _k, c in pos])                                   # (strips * cells): outward from the inner contour
        y = np.repeat([coil.layer_top[k] - 0.5 * coil.strip_h for k, _c in pos], cells)
        self._shape = (len(places), len(pos), cells)
        self.edges = q                                                                                       #: of the cells over the width of a strip, from the tooth outward [mm]
        normal = np.stack([np.cos(phi), np.sin(phi)])                                                       # (x, z)
        x = at[:, 0][:, None] + normal[0][:, None] * d[None]
        z = at[:, 1][:, None] + normal[1][:, None] * d[None]
        self._normal, self._d = normal, qm
        self._v = v
        cell = np.stack([np.repeat(d, nh), (np.repeat(y, nh) + np.tile(v, d.size))]) * MM
        area = np.repeat(np.tile(dq, len(pos)), nh) * coil.strip_h / nh * MM * MM
        self.pile = Pile(cell, area, np.repeat(np.arange(len(pos)), cells * nh), self.rho, size=0.5 * (np.sqrt(area) + 0.5 * (np.repeat(np.tile(dq, len(pos)), nh) + coil.strip_h / nh) * MM))
        # the same points at the places where they will be found in the first sixth
        whole = 2.0 * math.pi / sec.n_sectors
        a0 = np.arctan2(np.broadcast_to(y[None], x.shape), x) + math.radians(float(angles[0]))
        rad = np.hypot(x, np.broadcast_to(y[None], x.shape)) * MM
        self._images = []
        for k in range(6):
            a = a0 - k * math.radians(self.angle)
            m = np.floor(a / whole) if sec.n_sectors > 1 else np.zeros(a.shape)
            e = a - m * whole
            self._images.append((rad * np.cos(e), rad * np.sin(e), k * math.radians(self.angle) + m * whole - math.radians(float(angles[0])),
                                 self.sign ** k * np.where(m.astype(int) % 2 == 0, 1.0, -1.0 if sec.antiperiodic else 1.0)))
        self.points = (np.stack([q[0] for q in self._images]), np.stack([q[1] for q in self._images]), np.broadcast_to(z * MM, (6,) + z.shape).copy())
        self.samples: List[np.ndarray] = []

    @staticmethod
    def sample(sol: OmegaSolution, x: np.ndarray, y: np.ndarray, z: np.ndarray) -> np.ndarray:
        B = sol.fields_at(x, y, z)[0]
        if np.isnan(B).any():
            raise RuntimeError("a point of the coil lies outside the mesh")
        return B.astype(np.float32)

    def see(self, sol: OmegaSolution) -> None:
        self.samples.append(self.sample(sol, *self.points))

    def history(self) -> Tuple[np.ndarray, np.ndarray]:
        """Flux density across the turn over the period, ``(times, places, strips, cells)``: along the tooth, and outward in the plane of the turn."""
        up, out = [], []
        for k, (_x, _y, turn, sign) in enumerate(self._images):
            c, s = np.cos(turn), np.sin(turn)
            for B in self.samples:
                b = B[:, k].astype(float) * sign
                bx, by = c * b[0] - s * b[1], s * b[0] + c * b[1]
                up.append(by.reshape(self._shape))
                out.append((bx * self._normal[0][:, None] + b[2] * self._normal[1][:, None]).reshape(self._shape))
        return np.stack(up), np.stack(out)

    def loss(self, frequency: float, harmonics: int = 9, *, currents: bool = False) -> Dict[str, Any]:
        """Watts beyond the plain resistance in all end turns of the machine at the electrical ``frequency`` [Hz], how they lie along the turn [W/m of one turn's
        length, all strips of a coil] and over the harmonics; ``without_reaction``: the same if the currents did not weaken the field.  What lies above
        ``up_to_harmonic`` is left out.  ``currents``: also the current density beyond the even one, per harmonic ``(harmonic, (places, strips, cells across, rows
        over the thickness from the gap side))``, peak values, complex, up the leg at +x and down the one at -x, in the coil at the first angle."""
        By, Bd = self.history()
        n = len(By)
        w0, S = 2.0 * math.pi * frequency, self._shape
        fy, fd = (np.fft.rfft(v, axis=0) * (2.0 / n) for v in (By, Bd))
        d = self._d * MM
        # A along the strip, from its field: dA/d(outward) = -B(tooth), dA/d(tooth) = B(outward)
        A = -np.concatenate([np.zeros(fy.shape[:3] + (1,)), np.cumsum(0.5 * (fy[..., 1:] + fy[..., :-1]) * np.diff(d), axis=-1)], axis=-1)
        A = (A[..., None] + fd[..., None] * (self._v * MM)).reshape(len(fy), S[0], -1)                        # (harmonics, places, cells of the pile)
        w = self.coil.strip_w * MM
        total, plain, by, flows = np.zeros(S[0]), np.zeros(S[0]), [], []
        for h in range(1, min(harmonics + 1, n // 2)):
            J = self.pile.currents(A[h].T.copy(), h * w0)
            p = self.pile.watts(J)
            if currents:
                flows.append((h, np.moveaxis(J, -1, 0).reshape(S + (-1,))))
            mean = np.zeros_like(A[h])
            ar, bar = self.pile.area, self.pile.bar
            for k in range(S[1]):
                on = bar == k
                mean[:, on] = (A[h][:, on] * ar[on]).sum(1, keepdims=True) / ar[on].sum()
            plain += 0.5 * (h * w0) ** 2 / self.rho * (np.abs(A[h] - mean) ** 2 * ar).sum(1)
            total += p
            by.append((h * frequency, float((p * self.length).sum()) * 2 * self.coils))
        k = 2.0 * self.coils
        return {"loss": float((total * self.length).sum()) * k, "without_reaction": float((plain * self.length).sum()) * k, "by_frequency": by, "up_to_harmonic": len(by),
                **({"currents": flows} if currents else {}), "along_mm": (self.along / MM).tolist(), "per_metre": total.tolist(), "length_mm": float(self.length.sum() / MM), "width_over_skin_depth": w / math.sqrt(2.0 * self.rho / (w0 * MU0))}
