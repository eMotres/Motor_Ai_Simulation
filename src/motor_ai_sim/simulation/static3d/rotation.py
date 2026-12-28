# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""The rotor turned against the stator on one mesh.

The cross-section carries a ring of equal triangle edges in the middle of the air gap (:func:`motor_mesh.build_section_mesh_2d`, ``ring``).  The mesh is torn
there (:func:`tear`), each side keeps its own elements for good, and a position is only another way of tying the two sides together
(:meth:`SlipRing.ties`): the rotor turned by ``m`` edges puts its ring point ``j`` on the stator's point ``j + m``, with the sign of the sector for every cut it
passes.  Nothing is meshed again and nothing is interpolated, so what changes from one position to the next is the machine and not the mesh.

**Torque** is the derivative of the co-energy to the angle at constant currents, of the DISCRETE co-energy: the solution makes the co-energy stationary, so its
derivative is the one at fixed nodal values, and only the air between rotor and stator changes its shape when the rotor turns.  The points between are moved in
proportion (:func:`turning_field`), and the derivative of every element is exact (:func:`torque`).  The Maxwell stress on a line is not used here or anywhere
else in this package; the check of this torque is the difference of the co-energy between two positions."""
from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Optional, Tuple

import numpy as np

from .motor_geometry import MM, MotorSection
from .motor_mesh import Section2D, equal_pieces, ring_points

__all__ = ["SlipRing", "tear", "ring_cells", "ring_steps", "turning_field", "torque"]


@dataclass(frozen=True)
class SlipRing:
    """The two sides of the torn ring: vertex numbers in the order of the angle, both cuts included for a sector (``cells + 1``), ``cells`` for a whole machine."""

    rotor: np.ndarray
    stator: np.ndarray
    cells: int                                               #: triangle edges in the sector
    sign: int                                                #: of the potential one sector further: -1 = anti-periodic
    closed: bool                                             #: a whole machine, no cuts
    sectors: int

    @property
    def step_deg(self) -> float:
        """Mechanical angle of one position."""
        return 360.0 / (self.cells * self.sectors)

    def _image(self, k: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
        w = np.floor_divide(k, self.cells)
        return k - w * self.cells, np.where(w % 2 == 0, 1, self.sign)

    def ties(self, m: int) -> Tuple[np.ndarray, ...]:
        """What :class:`prism.PrismSpace` takes as ``slip`` for the rotor turned by ``m`` edges, counter-clockwise."""
        i, s = self._image(np.arange(self.cells) + int(m))
        n = self.stator.size
        edge = np.stack([np.stack([self.rotor[:self.cells], self.rotor[(np.arange(self.cells) + 1) % self.rotor.size]]),
                         np.stack([self.stator[i], self.stator[(i + 1) % n]])])
        j, q = self._image(np.arange(self.rotor.size) + int(m))
        return np.stack([self.rotor, self.stator[j]]), q, edge, s


#: The ring is cut for at least this many positions in an electrical period, whatever a run asks for: a run over 48 of them and one over 96 have the same mesh.
RING_STEPS = 96


def ring_steps(steps: int) -> int:
    """For how many positions in an electrical period the ring is cut when ``steps`` of them are asked for: a multiple of them.  0 = the rotor stands still."""
    return int(steps) * -(-RING_STEPS // int(steps)) if steps else 0


def ring_cells(section: MotorSection, steps: int, longest_mm: float) -> Tuple[int, int]:
    """``(edges of the ring in the sector, edges per step)`` for ``steps`` positions in an electrical period and edges not longer than ``longest_mm``; every
    pole and every coil of the sector gets the same number of them."""
    per_sector = steps * section.pole_pairs / section.n_sectors
    if abs(per_sector - round(per_sector)) > 1e-9:
        raise ValueError("%d steps per period do not fit a sector with %g pole pairs" % (steps, section.pole_pairs / section.n_sectors))
    arc = 2.0 * math.pi * section.mid_r_mm / (steps * section.pole_pairs)
    k, n = max(int(math.ceil(arc / longest_mm - 1e-9)), 1), int(round(per_sector))
    whole = math.lcm(*equal_pieces(section))
    while (n * k) % whole:
        k += 1
    return n * k, k


def tear(sect: Section2D, section: MotorSection) -> Tuple[Section2D, SlipRing]:
    """The same triangles with the points of the ring doubled: the stator's triangles get their own."""
    n = int(sect.meta.get("ring") or 0)
    if not n:
        raise ValueError("this cross-section was meshed without a ring")
    want = ring_points(section, n)
    rad = np.hypot(sect.p[0], sect.p[1])
    on = np.flatnonzero(np.abs(rad - section.mid_r_mm) < 1e-6 * section.mid_r_mm)
    d = np.hypot(sect.p[0, on][:, None] - want[0][None], sect.p[1, on][:, None] - want[1][None])
    if on.size != want.shape[1] or d.min(0).max() > 1e-6 * section.mid_r_mm:
        raise RuntimeError("the ring in the air gap has %d points in the mesh, %d were asked for" % (on.size, want.shape[1]))
    rotor = on[np.argmin(d, axis=0)]
    is_ring = np.zeros(sect.p.shape[1], bool)
    is_ring[rotor] = True
    r = np.where(is_ring[sect.t], np.nan, rad[sect.t])
    if np.any(np.all(np.isnan(r), axis=0)):
        raise RuntimeError("a triangle has all its corners on the ring")
    outside = np.nanmax(r, axis=0) > section.mid_r_mm
    if np.any(outside & (np.nanmin(r, axis=0) < section.mid_r_mm)):
        raise RuntimeError("a triangle crosses the ring: the mesh did not follow it")
    V = sect.p.shape[1]
    twin = np.arange(V)
    twin[rotor] = V + np.arange(rotor.size)
    t = np.where(outside[None], twin[sect.t], sect.t)
    masters, slaves = sect.masters, sect.slaves
    if slaves.size:
        both = is_ring[slaves]
        if both.sum() != 1 or not np.array_equal(both, is_ring[masters]):
            raise RuntimeError("the ring does not end on both cuts")
        masters, slaves = np.r_[masters, twin[masters[both]]], np.r_[slaves, twin[slaves[both]]]
    ring = SlipRing(rotor=rotor, stator=twin[rotor], cells=n, sign=-1 if section.antiperiodic else 1, closed=section.n_sectors == 1, sectors=section.n_sectors)
    return replace(sect, p=np.hstack([sect.p, sect.p[:, rotor]]), t=t, masters=masters, slaves=slaves), ring


def turning_field(sect: Section2D, section: MotorSection) -> np.ndarray:
    """How much every vertex of the mesh goes with the rotor: 1 up to its largest radius, 0 from the bore on, in proportion to the radius between."""
    r = np.hypot(sect.p[0], sect.p[1])
    solid = r[sect.t[:, sect.tri_region != 0]]
    inner = solid.max(0) < section.mid_r_mm
    a, b = float(solid[:, inner].max()), float(solid[:, ~inner].min())
    share = np.clip((b - r) / (b - a), 0.0, 1.0)
    return np.where(share < 1e-9, 0.0, np.where(share > 1.0 - 1e-9, 1.0, share))


def torque(sol, share: np.ndarray) -> float:
    """Torque on the rotor [N m], counter-clockwise, of the whole machine: the derivative of the discrete co-energy to the angle of the rotor at constant
    currents and fixed nodal values.  ``share``: :func:`turning_field`.

    With the points moving at ``v`` the gradient ``h`` of a potential carried by them changes by ``-(grad v) h`` and the volume by ``div v``; in air
    ``dW'/dtheta = integral mu0 (|h|^2 / 2 div v - h . (grad v) h)``.  A triangle that turns as a whole gives nothing."""
    model, s = sol.model, sol.model.space
    w = share[s.t]
    tri = np.flatnonzero((w != w[0]).any(0))
    air = np.isin(model.material[:, tri], [i for i, q in enumerate(model.materials) if getattr(q, "mu_r", None) == 1.0 and getattr(q, "Br", (0.0,) * 3) == (0.0,) * 3])
    if not air.all():
        raise ValueError("something other than air lies between rotor and stator")
    if len(sol.currents) and np.isin(tri, model._src_tri).any():
        raise ValueError("the coils' own field reaches into the air gap: move the ends of the coils away from the bore")
    p = s.p[:, s.t[:, tri]]
    v = w[:, tri] * np.stack([-p[1], p[0]])                                                    # (2, 3, T) per radian
    G = np.einsum("kaT,bkT->abT", s.dlam[:, :, tri], v)                                         # d_a v_b
    div = G[0, 0] + G[1, 1]
    u, out = s.full(sol.x), 0.0
    for k in range(s.n_slab):
        h = s.gradient(u, [k], tri)[:, 0]
        q = 0.5 * np.einsum("agqT,agqT->gqT", h, h) * div - np.einsum("agqT,abT,bgqT->gqT", h[:2], G, h[:2])
        out += float((q * s.weights([k], tri)[0]).sum())
    return 4e-7 * math.pi * out * model.copies
