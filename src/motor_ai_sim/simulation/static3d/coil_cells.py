# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""The copper of one tooth coil cut into cells, and what every cell carries: the winding of the picture.

The two loss models solve the uneven current of every strip anyway, and until now only its watts were kept: :mod:`slot_loss` in the stack, slab by slab, and
:mod:`strip_loss` in the end turns, place by place along the turn.  Here the body of ONE whole coil, both ends, crossings and leads, gets cells at the same places
(:class:`CoilCells`), and each of them the current density along the wire, the uneven part of it alone and the mean loss density of the period
(:meth:`CoilCells.carry`).  No number is calculated anew: a cell has the mean of the points of the loss model that lie in it, so the sums stay what they were.

What the picture stands on:

* the two models meet at the end face of the stack.  Nothing is smoothed there, :meth:`CoilCells.step` says how far they are apart;
* the 3-D model has the bend at both ends.  The crossings show what the bend shows at the mirrored place, and halfway down to the next layer half of each;
* the end turns are calculated for one coil; the others carry the same, as much later as their current is;
* the loss model takes every thread of a bend as long as the middle of its strip, here the inner ones are shorter and the outer ones longer.  Every cell keeps its
  watts, so its loss density is that of the loss model times (length of the middle / its own length): more at the inner side of a bend, less at the outer one, and the
  sum is that of the table;
* of the leads only the even current is known;
* the flux density is that of the solved field, in which every strip has its current spread evenly.

Along the wire: it starts upward at -x of the coil frame.  Units: SI, the coil itself in mm."""
from __future__ import annotations

import math
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from .motor_geometry import MM
from .strip_coil import StripCoil, coil_angles_deg
from .strip_loss import places_along

__all__ = ["CoilCells", "IN_SLOT", "END_TURN", "LEAD"]

#: parts of the wire, the numbers of the run format
IN_SLOT, END_TURN, LEAD = 0, 1, 3
#: cells over the width and over the thickness of a strip: the first that keeps the body below MOST cells
CUTS = ((8, 2), (8, 1), (4, 1), (2, 1), (1, 1))
MOST = 40000


def _shares(have: np.ndarray, want: np.ndarray) -> np.ndarray:
    """``(want, have)``: which part of every wanted cell lies in which of those there are; both given by their edges."""
    both = np.minimum(want[1:, None], have[None, 1:]) - np.maximum(want[:-1, None], have[None, :-1])
    return np.maximum(both, 0.0) / np.diff(want)[:, None]


class CoilCells:
    """``levels`` [mm]: the levels of the mesh in the upper half of the stack, from 0 to its end face.  Of every cell, in the order of the wire:

    ``x`` (3, 8, K) [m] its corners in the coil frame: upper inner, upper outer, lower outer and lower inner edge where it starts, the same four where it ends;
    ``turn``, ``layer``, ``strip`` (column), ``part``; ``across`` from the tooth outward and ``thick`` from the yoke to the gap; ``volume`` [m3], exact, together the
    copper of the coil; ``faces``: which of its faces lie on the surface of the strip, bit 0 start, 1 end, 2 upper, 3 outer, 4 lower, 5 inner."""

    def __init__(self, coil: StripCoil, levels: Sequence[float], *, cut: Optional[Tuple[int, int]] = None):
        z = np.asarray(levels, float)
        self.coil, self.places = coil, places_along(coil)
        legs, arc, tops = self.places
        self.slabs = z.size - 1
        along = 4 * (self.slabs + legs) + 2 * (2 * arc + tops)                              # of one turn
        self.cut = tuple(cut) if cut else next((c for c in CUTS if coil.turns * along * c[0] * c[1] <= MOST), CUTS[-1])
        half = np.concatenate([z, np.linspace(coil.stack_half, coil.z_leg, legs + 1)[1:]])
        self._half, self._levels = half, np.concatenate([-half[:0:-1], half])
        self._number = {p: i for i, p in enumerate(coil.positions)}
        self._got: List[Dict[str, np.ndarray]] = []
        turn = 0
        for c in range(coil.columns):
            layers, first = coil.column_layers(c), len(self._got)
            for i, k in enumerate(layers):
                if i == 0 and coil.lead_of(c, False) > 0.0:
                    self._lead(turn, k, c, -1.0, coil.lead_of(c, False))
                self._leg(turn, k, c, -1.0)
                self._end(turn, k, k, c, +1)
                self._leg(turn, k, c, +1.0)
                if k != layers[-1]:
                    self._end(turn, k, layers[i + 1], c, -1)
                elif coil.lead_of(c, True) > 0.0:
                    self._lead(turn, k, c, +1.0, coil.lead_of(c, True))
                turn += 1
            if len(self._got) > first:
                self._got[first]["faces"][0] |= 1
                self._got[-1]["faces"][-1] |= 2
        flat = {k: np.concatenate([g[k].reshape((3, 8, -1) if k == "x" else -1) for g in self._got], axis=-1) for k in self._got[0]}
        del self._got
        there = flat["volume"] > 0.0                                                         # a crossing in one half circle has no bridge
        for k, v in flat.items():
            setattr(self, k, v[..., there])
        self.size = int(self.volume.size)
        section = np.unique(self.piece, return_inverse=True)[1].reshape(-1)
        self._stretch = (np.bincount(section, self.volume) / np.bincount(section))[section] / self.volume      # of the middle of the strip against the cell's own length

    # ── the body ──

    def _put(self, X: np.ndarray, volume: np.ndarray, turn: int, layer: int, strip: int, part: int, **more: Any) -> None:
        """Cells between the cross-sections ``X`` (3, sections, edges over the width, edges over the thickness) [mm] with the ``volume`` (m, nw, nt) [mm3]."""
        m, (nw, nt) = X.shape[1] - 1, self.cut
        shape = (m, nw, nt)
        ring = [(0, 0), (1, 0), (1, 1), (0, 1)]                                              # upper inner, upper outer, lower outer, lower inner
        x = np.stack([X[:, s:s + m, j:j + nw, t:t + nt] for s in (0, 1) for j, t in ring], axis=1)
        fill = lambda v: np.broadcast_to(np.asarray(v).reshape(-1, 1, 1), shape)             # noqa: E731    one value, or one per piece along the wire
        j, t = np.meshgrid(np.arange(nw), np.arange(nt), indexing="ij")
        faces = np.broadcast_to(4 * (t == 0) + 8 * (j == nw - 1) + 16 * (t == nt - 1) + 32 * (j == 0), shape).astype(np.uint8)
        here = {"side": 0, "slab": -1, "place": -1, "next_layer": layer, "down": 0.0, **more}
        self._got.append({"x": x * MM, "volume": np.array(np.broadcast_to(volume, shape)) * MM ** 3, "faces": faces.copy(),
                          "turn": fill(turn).astype(np.int16), "layer": fill(layer).astype(np.int16), "strip": fill(strip).astype(np.int16), "part": fill(part).astype(np.int8),
                          "across": np.broadcast_to(j, shape).astype(np.int8), "thick": np.broadcast_to(t, shape).astype(np.int8),
                          "piece": fill(np.arange(m) + sum(g["volume"].shape[0] for g in self._got)),
                          **{k: fill(v) for k, v in here.items()}})

    def _edges(self, column: int) -> Tuple[np.ndarray, np.ndarray]:
        """Over the width, from the inner contour outward; over the thickness, down from the upper side [mm]."""
        c, (nw, nt) = self.coil, self.cut
        return column * c.column_pitch + np.linspace(0.0, c.strip_w, nw + 1), np.linspace(0.0, c.strip_h, nt + 1)

    def _straight(self, z: np.ndarray, layer: int, column: int, side: float) -> Tuple[np.ndarray, np.ndarray]:
        d, t = self._edges(column)
        X = np.stack(np.broadcast_arrays(side * (self.coil.x_in + d)[None, :, None], (self.coil.layer_top[layer] - t)[None, None, :], z[:, None, None]))
        return X, np.abs(np.diff(z))[:, None, None] * (self.coil.strip_w / self.cut[0]) * (self.coil.strip_h / self.cut[1])

    def _lead(self, turn: int, layer: int, column: int, side: float, length: float) -> None:
        z = -self.coil.z_leg - length * np.array([1.0, 0.0])
        self._put(*self._straight(z if side < 0.0 else z[::-1], layer, column, side), turn, layer, column, LEAD, side=int(side))

    def _leg(self, turn: int, layer: int, column: int, side: float) -> None:
        legs, slabs, last = self.places[0], self.slabs, 2 * sum(self.places[:2]) + self.places[2] - 1
        slab = np.concatenate([np.arange(slabs), np.full(legs, -1)])
        place = np.concatenate([np.full(slabs, -1), np.arange(legs) if side > 0.0 else last - np.arange(legs)])
        way = 1 if side < 0.0 else -1                                                        # up at -x, down at +x
        slab, place = (np.concatenate([v[::-1], v])[::way] for v in (slab, place))
        X, volume = self._straight(self._levels[::way], layer, column, side)
        self._put(X, volume, turn, layer, column, np.where(slab >= 0, IN_SLOT, END_TURN), side=int(side), slab=slab, place=place)

    def _end(self, turn: int, layer: int, layer2: int, column: int, end: int) -> None:
        """The bend at +z, from -x to +x, or the crossing to the next layer at -z, from +x to -x."""
        c, (legs, arc, tops), (nw, nt) = self.coil, self.places, self.cut
        d, t = self._edges(column)
        r = c.corner_radius(end)
        b, a = c.x_in - r, np.linspace(0.0, 0.5 * math.pi, arc + 1)
        right = np.stack([b + (r + d) * np.cos(a)[:, None], (r + d) * np.sin(a)[:, None]])
        left = right[:, ::-1] * np.array([-1.0, 1.0])[:, None, None]
        bridge = np.stack([np.broadcast_to(np.linspace(b, -b, tops + 1)[1:-1, None], (max(tops - 1, 0), nw + 1)), np.broadcast_to(r + d, (max(tops - 1, 0), nw + 1))])
        way = np.concatenate([right, bridge, left if tops else left[:, 1:]], axis=1)         # (x and height over the leg, sections, edges over the width), from +x to -x
        bend = 0.5 * np.diff((r + d) ** 2)[None] * np.diff(a)[:, None]
        plan = np.concatenate([bend, np.full((tops, nw), 2.0 * b / max(tops, 1) * c.strip_w / nw), bend[::-1]])                                                  # mm2, seen along the tooth
        place = legs + np.arange(len(plan))
        if end > 0:
            X = np.stack(np.broadcast_arrays(way[0][..., None], c.layer_top[layer] - t, c.z_leg + way[1][..., None]))
            self._put(X[:, ::-1], np.repeat(plan[::-1, :, None] * c.strip_h / nt, nt, axis=2), turn, layer, column, END_TURN, place=place[::-1])
            return
        ramp, offset = c.crossing_curve(layer, layer2)
        y = np.stack([ramp.height(way[0], offset + 0.5 * c.strip_h - s) for s in t], axis=-1)
        X = np.stack(np.broadcast_arrays(way[0][..., None], y, -c.z_leg - way[1][..., None]))
        volume = plan[..., None] * -0.25 * np.diff(y[:-1, :-1] + y[1:, :-1] + y[:-1, 1:] + y[1:, 1:], axis=-1)
        volume *= c._crossing_volume(layer, layer2, column) / volume.sum()
        mid = ramp.height(0.5 * (way[0][:-1] + way[0][1:]).mean(1), offset)
        down = np.clip((c.layer_top[layer] - 0.5 * c.strip_h - mid) / (c.layer_top[layer] - c.layer_top[layer2]), 0.0, 1.0)
        self._put(X, volume, turn, layer, column, END_TURN, place=place, next_layer=layer2, down=down)

    # ── in the machine ──

    def points(self, rot_deg: float, section: Any) -> Tuple[Tuple[np.ndarray, np.ndarray, np.ndarray], np.ndarray]:
        """The middles of the cells of the coil at ``rot_deg`` where the solved sector has them, ``(x, y, z)`` [m], and what brings a field from there back:
        ``(3, 3, K)``."""
        X = self.x.mean(1)
        whole, turn = 2.0 * math.pi / section.n_sectors, math.radians(float(rot_deg))
        a, r = np.arctan2(X[1], X[0]) + turn, np.hypot(X[0], X[1])
        m = np.floor(a / whole) if section.n_sectors > 1 else np.zeros(a.shape)
        sign = np.where(m.astype(int) % 2 == 0, 1.0, -1.0 if section.antiperiodic else 1.0)
        back = np.zeros((3, 3, a.size))
        back[0, 0] = back[1, 1] = sign * np.cos(m * whole)
        back[1, 0] = sign * np.sin(m * whole)
        back[0, 1] = -back[1, 0]
        back[2, 2] = sign * np.where(X[2] < 0.0, -1.0, 1.0)                                  # the lower half is the mirror image: the flux goes through its plane nowhere
        return (r * np.cos(a - m * whole), r * np.sin(a - m * whole), np.abs(X[2])), back

    def _of(self, slot: Optional[np.ndarray], end: Optional[np.ndarray], lead: float) -> np.ndarray:
        """Values of the loss models on the cells: ``slot`` (sides +x and -x, strips, across, thick, slabs), ``end`` (places, strips, across, thick)."""
        out = np.full(self.size, np.nan)
        out[self.part == LEAD] = lead
        a, b = (np.array([self._number[k, c] for k, c in zip(q, self.strip)]) for q in (self.layer, self.next_layer))
        i = self.slab >= 0
        if slot is not None:
            out[i] = slot[(self.side[i] < 0).astype(int), a[i], self.across[i], self.thick[i], self.slab[i]]
        i = self.place >= 0
        if end is not None:
            f = self.down[i]
            out[i] = (1.0 - f) * end[self.place[i], a[i], self.across[i], self.thick[i]] + f * end[self.place[i], b[i], self.across[i], self.thick[i]]
        return out

    def carry(self, resistivity: float, now: float, even: Mapping[int, complex], slots: Sequence[Tuple[int, np.ndarray]] = (), ends: Sequence[Tuple[int, np.ndarray]] = (),
              end_edges: Optional[np.ndarray] = None) -> Dict[str, np.ndarray]:
        """What one coil carries, a value per cell: ``J`` [A/m2] along the wire at the first position, ``J_eddy`` its uneven part, ``p`` [W/m3] over the period.

        ``now``: the even current density at that position, ``even``: its harmonics, peak values, complex.  ``slots``: per harmonic the uneven one along the shaft, ``(sides
        +x and -x, strips, points across, points over the thickness from the gap side, slabs)``; ``ends``: per harmonic ``(places, strips, cells across, rows)`` up the
        leg at +x, whose cells across have the edges ``end_edges`` [mm]."""
        w, h, (nw, nt), out = self.coil.strip_w, self.coil.strip_h, self.cut, {}
        want = np.linspace(0.0, w, nw + 1), np.linspace(0.0, h, nt + 1)

        def on_cells(flows: Sequence[Tuple[int, np.ndarray]], sign: np.ndarray, axis: int, edges: Optional[np.ndarray]) -> Tuple[Optional[np.ndarray], Optional[np.ndarray]]:
            if not len(flows):
                return None, None
            n, rows = flows[0][1].shape[axis:axis + 2]
            Wu, Wt = _shares(np.linspace(0.0, w, n + 1) if edges is None else edges, want[0]), _shares(np.linspace(0.0, h, rows + 1), want[1])[:, ::-1]        # rows from the gap side
            at, power, known = 0.0, 0.0, dict(even)
            for order, J in flows:
                along = sign * J
                at, power = at + along.real, power + 0.5 * resistivity * np.abs(known.pop(order, 0.0) + along) ** 2
            power = power + 0.5 * resistivity * sum(abs(v) ** 2 for v in known.values())      # harmonics without an uneven part
            mean = lambda v: np.moveaxis(np.einsum("wu,tr,...ur->...wt", Wu, Wt, np.moveaxis(v, (axis, axis + 1), (-2, -1))), (-2, -1), (axis, axis + 1))      # noqa: E731
            return mean(at), mean(power)

        slot = on_cells(slots, np.array([-1.0, 1.0])[:, None, None, None, None], 2, None)     # the wire goes up at -x and comes down at +x
        end = on_cells(ends, np.array(-1.0), 2, end_edges)
        plain = 0.5 * resistivity * sum(abs(v) ** 2 for v in even.values())
        out["J_eddy"] = self._of(slot[0], end[0], math.nan)
        out["J"] = now + np.where(np.isfinite(out["J_eddy"]), out["J_eddy"], 0.0)
        out["p"] = self._of(slot[1], end[1], plain) * self._stretch
        return out

    # ── checks ──

    def uneven_current(self, J_eddy: np.ndarray) -> float:
        """Largest current [A] of the uneven part through any cross-section of the wire: none, if it is right."""
        area = self.coil.strip_w * self.coil.strip_h * MM * MM / (self.cut[0] * self.cut[1])
        return float(np.abs(np.bincount(np.unique(self.piece, return_inverse=True)[1], np.nan_to_num(J_eddy) * area)).max())

    def step(self, p: np.ndarray) -> Dict[str, float]:
        """Loss density [W/m3] in the last slab of the stack and right outside its end face, where the one model ends and the other begins."""
        inside, beside = self.slab == self.slabs - 1, (self.place == 0) | (self.place == 2 * sum(self.places[:2]) + self.places[2] - 1)
        mean = lambda q: float((p[q] * self.volume[q]).sum() / self.volume[q].sum())          # noqa: E731
        return {"in_the_last_slab_W_m3": mean(inside), "right_outside_W_m3": mean(beside)}


def coils_of_the_sector(section: Any) -> List[int]:
    """Numbers of the coils whose tooth stands in the solved sector."""
    angles = coil_angles_deg(section.geo)
    return [i for i, a in enumerate(angles) if (float(a) + 90.0) % 360.0 < section.sector_deg - 1e-6] if section.n_sectors > 1 else list(range(len(angles)))
