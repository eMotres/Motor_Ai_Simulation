# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""The real tooth coil: flat strip bent on edge, layer after layer along the tooth, as our CAD models draw it.

Shape (measured on the CAD body of the 40 mm machine, the same construction as ``cad/motor_templates/segmented_flatwire/coil.py``).
Frame of ONE coil: ``y`` along the tooth axis (the radius), ``x`` across the tooth, ``z`` along the shaft, everything in mm.

* a LAYER is one turn lying in a plane ``y = const``: two straight legs beside the tooth (inner side ``x = +-x_in``), at each end of
  the stack two 90 degree bends joined by a straight bridge.  The strip's WIDTH lies in that plane, its THICKNESS along ``y``;
* the layers follow each other along the tooth with the pitch ``strip_h + spacing_y``, the outermost one under the yoke;
* at ``-z`` the strip does not close: it crosses over the tooth to the leg on the other side ONE layer lower, and the first and the
  last leg go on as the two leads, straight, in their own layers.

``x_in = tooth_width/2 + insulation + wire_spacing_x/2`` and the first layer's top ``R - core_thickness - insulation - wire_spacing_y/2`` are
the numbers the 2-D section is drawn with, so the straight legs stand exactly on the 2-D copper (:func:`check_against_section`).

NO INTERSECTIONS (the one place where this is not the CAD drawing)
------------------------------------------------------------------
In the CAD body the strip drops along the WHOLE half circle at -z (zero slope at both legs), so where the first crossing passes under its own
lead it is not yet one layer down: on the 40 mm coil 0.173 mm3 of the two strips coincide, up to 0.154 mm deep, and the same at the last
crossing.  Metal in metal is a shorted turn, not a drawing detail.  Here the strip changes layer only BETWEEN the legs, ``|x| <= x_in``:

* the side view of the middle crossing is an S of two arcs and a straight piece (:class:`CrossingRamp`), flat again where a leg or a lead begins;
* every other crossing is its exact PARALLEL curve.  Parallel curves share their normals, so two neighbouring crossings are ``spacing_y``
  apart everywhere, measured square to the strip, and all of them are flat outside ``|x| = x_in``: crossing to lead is ``spacing_y`` too.

Legs, bends, leads, strip width and strip thickness are untouched.  :func:`require_no_intersections` proves it for a machine (every builder of
this package calls it) and stops with the pair and the place when a card does not allow it.

SEVERAL STRIPS IN A LAYER (``wire_split``)
------------------------------------------
The strips side by side are turns in series.  Each column (0 = next to the tooth) is wound as its own helix; an empty place inside a column
(``wire_omit``) is a crossing over two layers.  Columns are apart in the plane of the turn whatever their height is.  The links from one column
to the next are NOT drawn.  A column that ends in a layer where a column further out still crosses has no straight way out: its strip ends with
the leg, no lead (:meth:`StripCoil.lead_of`), because its link to the next column starts there.

This module is geometry only: contours, lengths, volume, clearances, surfaces.  What the FIELD sees is in :mod:`coil_source`.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from functools import cached_property
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

__all__ = ["StripCoil", "CrossingRamp", "CoilIntersection", "strip_coil_from_geo", "template_coil", "coil_angles_deg", "check_against_section",
           "machine_clearances", "require_no_intersections"]

#: longest bridge [mm] for which the crossing is one half circle about the tooth axis; with a longer bridge it is bends + bridge
HALF_CIRCLE_BRIDGE_MM = 1.0
#: a gap below this [mm] counts as touching (round-off of the section polygons)
TOUCH_MM = 1e-6


class CoilIntersection(ValueError):
    """Two bodies of a winding share space.  ``pair`` and ``place`` say which and where."""

    def __init__(self, pair: str, place: str, gap_mm: float):
        super().__init__("%s intersect: %.4f mm of overlap at %s" % (pair, -float(gap_mm), place) if gap_mm < -TOUCH_MM else
                         "%s touch at %s" % (pair, place))
        self.pair, self.place, self.gap_mm = pair, place, float(gap_mm)


@dataclass(frozen=True)
class CrossingRamp:
    """Side view of the crossings: a level change of ``drop`` within ``|x| <= x_in`` (two arcs of ``radius`` and a straight piece at ``angle``),
    and all its parallel curves.  Coming from ``+x`` the strip goes down."""

    x_in: float
    drop: float
    y0: float                           #: height of the middle curve at x = 0
    radius: float
    angle: float                        #: steepest slope [rad]

    @staticmethod
    def longest_radius(x_in: float, drop: float) -> float:
        """The radius at which the straight piece vanishes; a larger one does not fit between the legs."""
        return x_in * x_in / drop + drop / 4.0

    @classmethod
    def fit(cls, x_in: float, drop: float, y0: float, radius: float) -> "CrossingRamp":
        """The slope that joins both levels: ``x_in tan(a) - radius (1/cos(a) - 1) = drop/2``."""
        q = drop / 2.0
        k = 2.0 * radius - q
        disc = max(x_in * x_in - k * q, 0.0)
        t = (x_in - math.sqrt(disc)) / k if abs(k) > 1e-12 else q / (2.0 * x_in)
        return cls(x_in, drop, y0, radius, 2.0 * math.atan(t))

    def height(self, x: np.ndarray, offset: float) -> np.ndarray:
        """``y`` of the parallel curve ``offset`` above the middle one (measured square to it), at ``x``."""
        x = np.asarray(x, float)
        a, R, q = self.angle, self.radius, self.drop / 2.0
        s, c = math.sin(a), math.cos(a)
        up, lo = R + offset, R - offset                          # the right bend is convex, the left one concave
        xr, xl = self.x_in - up * s, -self.x_in + lo * s         # where the straight piece begins and ends
        y = (self.y0 + q - R + up * c) + (x - xr) * math.tan(a)
        dr, dl = np.clip(x - self.x_in, -up, 0.0), np.clip(x + self.x_in, 0.0, lo)
        y = np.where(x > xr, self.y0 + q - R + np.sqrt(np.maximum(up * up - dr * dr, 0.0)), y)
        return np.where(x < xl, self.y0 - q + R - np.sqrt(np.maximum(lo * lo - dl * dl, 0.0)), y)


@dataclass(frozen=True)
class StripCoil:
    """One tooth coil in its own frame (module docstring), mm."""

    x_in: float                         #: inner side of the innermost straight leg
    strip_w: float                      #: strip width, in the plane of the turn
    strip_h: float                      #: strip thickness, along the tooth
    layer_top: Tuple[float, ...]        #: y of the upper side of each layer, outermost first
    z_leg: float                        #: half length of the straight legs (stack/2 + overhang)
    r_bend: float                       #: inner bend radius
    lead: float = 0.0                   #: each lead beyond the straight leg, at -z
    stack_half: float = 0.0             #: half of the iron stack
    columns: int = 1                    #: strips side by side in a layer, each one a turn of its own
    column_pitch: float = 0.0           #: strip_w + gap between the columns
    omit: frozenset = frozenset()       #: (layer, column) positions without a strip
    source: Dict[str, Any] = field(default_factory=dict, compare=False)

    # ── simple facts ──
    @property
    def n_layers(self) -> int:
        return len(self.layer_top)

    @property
    def positions(self) -> List[Tuple[int, int]]:
        return [(k, c) for k in range(self.n_layers) for c in range(self.columns) if (k, c) not in self.omit]

    @property
    def turns(self) -> int:
        return len(self.positions)

    @property
    def pitch(self) -> float:
        """Layer pitch along the tooth."""
        t = self.layer_top
        return float(t[0] - t[1]) if len(t) > 1 else float(self.strip_h)

    @property
    def layer_gap(self) -> float:
        """Insulation between two layers."""
        return self.pitch - self.strip_h if self.n_layers > 1 else math.inf

    @property
    def bridge_half(self) -> float:
        """Half of the straight piece between the two bends."""
        return max(self.x_in - self.r_bend, 0.0)

    @property
    def half_circle_crossing(self) -> bool:
        return 2.0 * self.bridge_half <= HALF_CIRCLE_BRIDGE_MM

    def corner_radius(self, end: int) -> float:
        """Inner bend radius of the contour at ``end`` = +1 or -1 (the crossing of a coil without a real bridge is a half circle)."""
        return self.x_in if (end < 0 and self.half_circle_crossing) else self.r_bend

    @property
    def end_height(self) -> float:
        """How far the copper stands above the iron at the +z end."""
        return self.z_leg + self.r_bend + self.columns_width - self.stack_half

    @property
    def columns_width(self) -> float:
        return (self.columns - 1) * self.column_pitch + self.strip_w

    @property
    def y_range(self) -> Tuple[float, float]:
        return float(min(self.layer_top) - self.strip_h), float(max(self.layer_top))

    def column_layers(self, column: int) -> List[int]:
        """The layers a column has a strip in, outermost first."""
        return [k for k, c in self.positions if c == column]

    def crossings(self, column: int) -> List[Tuple[int, int]]:
        """``(layer, next layer)`` of every crossing of a column."""
        ks = self.column_layers(column)
        return list(zip(ks[:-1], ks[1:]))

    def lead_of(self, column: int, last: bool) -> float:
        """Straight lead of a column's first or last leg; 0 where a column further out crosses in the same layer (module docstring)."""
        ks = self.column_layers(column)
        if not ks:
            return 0.0
        for c in range(column + 1, self.columns):
            other = self.column_layers(c)
            if (ks[-1] in other[:-1]) if last else (ks[0] in other[1:]):
                return 0.0
        return self.lead

    # ── the contour ──
    def distance(self, x: np.ndarray, z: np.ndarray, *, mirror: bool = False) -> np.ndarray:
        """Distance outward from the INNER contour of the turn, negative inside the window (a rounded rectangle, exact).

        The strip of column ``c`` is the band ``c*column_pitch <= distance <= c*column_pitch + strip_w``.  ``mirror`` = use the +z contour
        at both ends (what a half model of the machine sees)."""
        x, z = np.asarray(x, float), np.asarray(z, float)
        ax, az = np.abs(x), np.abs(z)
        rp = self.corner_radius(+1)
        rn = rp if mirror else self.corner_radius(-1)
        r = np.where(z >= 0.0, rp, rn)
        qx = ax - (self.x_in - r)
        qz = az - self.z_leg
        return np.hypot(np.maximum(qx, 0.0), np.maximum(qz, 0.0)) + np.minimum(np.maximum(qx, qz), 0.0) - r

    def _band(self, column: int) -> Tuple[float, float]:
        return column * self.column_pitch, column * self.column_pitch + self.strip_w

    def _end_xz(self, d: float, end: int, dphi: float) -> np.ndarray:
        """``(x, |z| - z_leg)`` of the end turn at distance ``d`` from the inner contour, from +x to -x."""
        r = self.corner_radius(end)
        b, rr = self.x_in - r, r + d
        n = max(int(math.ceil(90.0 / dphi)), 4)
        a = np.linspace(0.0, math.pi / 2.0, n + 1)
        right = np.c_[b + rr * np.cos(a), rr * np.sin(a)]
        left = right[::-1] * np.array([-1.0, 1.0])
        return np.vstack([right, left if b > 1e-12 else left[1:]])

    # ── the crossings ──
    @cached_property
    def ramp(self) -> Optional[CrossingRamp]:
        """Side view of the crossings (module docstring); None for a coil of one layer.  :class:`CoilIntersection` when that many parallel strips
        do not fit between the legs."""
        m = self.n_layers - 1
        if m < 1:
            return None
        p, h = self.pitch, self.strip_h
        half = (m - 1) / 2.0 * p + h / 2.0                       # from the middle curve to the outermost strip surface
        most = CrossingRamp.longest_radius(self.x_in, p)
        y0 = self.layer_top[0] - h / 2.0 - m * p / 2.0
        if most < half:
            raise CoilIntersection("the crossings of %d layers over a tooth coil %.3f mm wide inside" % (self.n_layers, 2.0 * self.x_in),
                                   "x = %+.3f mm, the bend beside the lead" % -self.x_in, most - half)
        return CrossingRamp.fit(self.x_in, p, y0, min(half + max(h / 2.0, p - h), most))

    def _crossing_offset(self, k: int) -> float:
        """Offset of the middle surface of the crossing layer ``k`` -> ``k + 1`` from the middle curve of the ramp."""
        return ((self.n_layers - 2) / 2.0 - k) * self.pitch

    @cached_property
    def _ramps(self) -> Dict[Tuple[int, int], Tuple[CrossingRamp, float]]:
        return {}

    def crossing_curve(self, k: int, k2: int) -> Tuple[CrossingRamp, float]:
        """``(ramp, offset)`` of the middle surface of the crossing from layer ``k`` (at +x) to layer ``k2`` (at -x).

        One layer further: the parallel curve.  Over an empty place: an S of its own with both bends no larger than those of its neighbours, so
        it runs in the space between the crossings ``k -> k + 1`` and ``k2 - 1 -> k2``, which are not there; the distance to the strips around
        that space is then at least ``layer_gap``, as for parallel curves (checked here on the curves themselves)."""
        m = k2 - k
        if m == 1:
            return self.ramp, self._crossing_offset(k)
        if (k, k2) not in self._ramps:
            e1, e2, R = self._crossing_offset(k), self._crossing_offset(k2 - 1), self.ramp.radius
            drop = m * self.pitch
            r = min(R + e1, R - e2, CrossingRamp.longest_radius(self.x_in, drop))
            out = CrossingRamp.fit(self.x_in, drop, 0.5 * (self.layer_top[k] + self.layer_top[k2] - self.strip_h), r)
            x = np.linspace(-self.x_in, self.x_in, 4001)
            y = out.height(x, 0.0)
            over = max(float((y - self.ramp.height(x, e1)).max()), float((self.ramp.height(x, e2) - y).max()))
            if over > 1e-9 or r <= self.strip_h / 2.0:
                raise CoilIntersection("the crossing from layer %d to layer %d and its neighbours" % (k + 1, k2 + 1), "over the tooth, -z end", -max(over, 0.0))
            self._ramps[(k, k2)] = (out, 0.0)
        return self._ramps[(k, k2)]

    def _crossing(self, k: int, k2: int, d: float, side: float, dphi: float = 3.0) -> np.ndarray:
        """Right leg of layer ``k`` -> left leg of layer ``k2`` over the -z end, at distance ``d`` from the inner contour, on the strip surface
        ``side`` (+0.5 upper, 0 middle, -0.5 lower)."""
        q = self._end_xz(d, -1, dphi)
        ramp, e = self.crossing_curve(k, k2)
        return np.c_[q[:, 0], ramp.height(q[:, 0], e + side * self.strip_h), -self.z_leg - q[:, 1]]

    # ── lengths and volume ──
    def turn_length(self, column: int = 0, at: Optional[float] = None, *, end: int = +1) -> float:
        """Length of the closed turn at distance ``at`` from its inner contour (default: the strip's middle)."""
        d = column * self.column_pitch + (self.strip_w / 2.0 if at is None else float(at))
        out = 0.0
        for e in ((+1, -1) if end == 0 else (end, end)):
            r = self.corner_radius(e)
            out += 2.0 * max(self.x_in - r, 0.0) + math.pi * (r + d)
        return out + 4.0 * self.z_leg

    @cached_property
    def _lengths(self) -> Dict[str, float]:
        """Centre line and volume, part by part (the crossings by fine integration, everything else in closed form)."""
        legs = plus = cross = leads = vol = 0.0
        for c in range(self.columns):
            ks = self.column_layers(c)
            if not ks:
                continue
            mid = c * self.column_pitch + self.strip_w / 2.0
            legs += len(ks) * 4.0 * self.z_leg
            plus += len(ks) * (2.0 * self.bridge_half + math.pi * (self.r_bend + mid))
            leads += self.lead_of(c, False) + self.lead_of(c, True)
            for k, k2 in self.crossings(c):
                cross += float(np.linalg.norm(np.diff(self._crossing(k, k2, mid, 0.0, 0.1), axis=0), axis=1).sum())
                vol += self._crossing_volume(k, k2, c)
        flat = legs + plus + leads
        return {"legs": legs, "plus": plus, "crossings": cross, "leads": leads, "wound": flat + cross,
                "volume": flat * self.strip_w * self.strip_h + vol, "crossing_volume": vol}

    def _crossing_volume(self, k: int, k2: int, column: int, n: int = 4001) -> float:
        """Area of the end turn seen along ``y`` times its height there."""
        r = self.corner_radius(-1)
        b, (d0, d1) = self.x_in - r, self._band(column)

        def reach(x: np.ndarray, rr: float) -> np.ndarray:
            return np.where(x <= b, rr, np.sqrt(np.maximum(rr * rr - np.maximum(x - b, 0.0) ** 2, 0.0))) * (x <= b + rr)

        # x = b + r sin(t) takes the square-root ends out of the quadrature
        out = 0.0
        ramp, e = self.crossing_curve(k, k2)
        for lo, hi in ((0.0, b), (b, b + r + d0), (b + r + d0, b + r + d1)):
            if hi - lo < 1e-12:
                continue
            t = np.linspace(0.0, math.pi / 2.0, n)
            x = lo + (hi - lo) * np.sin(t)
            w = (reach(x, r + d1) - reach(x, r + d0)) * (hi - lo) * np.cos(t)
            for s in (+1.0, -1.0):
                hgt = ramp.height(s * x, e + self.strip_h / 2.0) - ramp.height(s * x, e - self.strip_h / 2.0)
                out += float(np.trapezoid(w * hgt, t))
        return out

    def wound_length(self) -> float:
        """Length of the strip's centre line of the WOUND coil: legs, +z turns, the crossings with their drop, the leads."""
        return self._lengths["wound"]

    def copper_volume(self) -> float:
        """Exact volume of the wound coil."""
        return self._lengths["volume"]

    def summary(self) -> Dict[str, float]:
        q = self._lengths
        L = q["wound"]
        out = {"turns": self.turns, "layers": self.n_layers, "columns": self.columns, "x_in_mm": self.x_in, "strip_w_mm": self.strip_w,
               "strip_h_mm": self.strip_h, "layer_pitch_mm": self.pitch, "r_bend_mm": self.r_bend, "bridge_mm": 2.0 * self.bridge_half,
               "leg_mm": 2.0 * self.z_leg, "stack_mm": 2.0 * self.stack_half, "end_height_mm": self.end_height, "lead_mm": self.lead,
               "y_min_mm": self.y_range[0], "y_max_mm": self.y_range[1], "wound_length_mm": L,
               "mean_turn_without_leads_mm": (L - q["leads"]) / self.turns, "closed_turn_mm": self.turn_length(),
               "copper_mm3": q["volume"], "volume_over_length_x_section": q["volume"] / (L * self.strip_w * self.strip_h)}
        if self.ramp is not None:
            steps = [self.crossing_curve(a, b)[0] for c in range(self.columns) for a, b in self.crossings(c)]
            out.update(ramp_slope_deg=math.degrees(max(r.angle for r in steps)) if steps else 0.0, ramp_radius_mm=self.ramp.radius)
        if self.columns > 1:
            out["ends_without_lead"] = sum(self.lead > 0.0 and bool(self.column_layers(c)) and self.lead_of(c, w) == 0.0
                                           for c in range(self.columns) for w in (False, True))
        return out

    # ── surfaces ──
    def wound_edges(self, column: int = 0, dphi: float = 3.0) -> np.ndarray:
        """The four edges of one helix, lead to lead: ``(4, n, 3)`` = upper inner, upper outer, lower outer, lower inner."""
        ks = self.column_layers(column)
        l0, l1 = self.lead_of(column, False), self.lead_of(column, True)
        d0, d1 = self._band(column)
        out = []
        for d, side in ((d0, +0.5), (d1, +0.5), (d1, -0.5), (d0, -0.5)):
            x, dy = self.x_in + d, (0.0 if side > 0 else -self.strip_h)
            pts = [np.array([[-x, self.layer_top[ks[0]] + dy, -self.z_leg - l0]])]
            for i, k in enumerate(ks):
                y = self.layer_top[k] + dy
                if i or l0 > 0.0:
                    pts.append(np.array([[-x, y, -self.z_leg]]))
                q = self._end_xz(d, +1, dphi)[::-1]
                pts.append(np.c_[q[:, 0], np.full(len(q), y), self.z_leg + q[:, 1]])
                pts.append(np.array([[x, y, -self.z_leg]]))
                if k != ks[-1]:
                    pts.append(self._crossing(k, ks[i + 1], d, side, dphi)[1:-1])
            if l1 > 0.0:
                pts.append(np.array([[x, self.layer_top[ks[-1]] + dy, -self.z_leg - l1]]))
            out.append(np.vstack(pts))
        return np.stack(out)

    def ring_edges(self, layer: int, column: int = 0, dphi: float = 3.0, *, mirror: bool = False) -> np.ndarray:
        """One turn closed in its own plane (what the field model carries): ``(2, n, 3)`` = inner and outer edge of the upper side, closed."""
        out, y = [], self.layer_top[layer]
        for d in self._band(column):
            top, bot = self._end_xz(d, +1, dphi)[::-1], self._end_xz(d, +1 if mirror else -1, dphi)
            p = np.vstack([np.c_[top[:, 0], np.full(len(top), y), self.z_leg + top[:, 1]],
                           np.c_[bot[:, 0], np.full(len(bot), y), -self.z_leg - bot[:, 1]]])
            out.append(np.vstack([p, p[:1]]))
        return np.stack(out)

    # ── the coil against itself ──
    def clearances(self) -> List[Dict[str, Any]]:
        """Smallest distance [mm] of every pair of parts of this coil, in closed form, with the place (coil frame)."""
        out: List[Dict[str, Any]] = []

        def add(pair: str, gap: float, place: str) -> None:
            out.append({"pair": pair, "gap_mm": float(gap), "place": place})

        g, t = self.layer_gap, self.layer_top
        if self.n_layers > 1:
            k = int(np.argmin([t[i] - self.strip_h - t[i + 1] for i in range(len(t) - 1)]))
            add("turn / next turn", t[k] - self.strip_h - t[k + 1], "layers %d and %d, y = %.3f mm" % (k + 1, k + 2, t[k + 1]))
        if self.columns > 1:
            add("strip / strip beside it", self.column_pitch - self.strip_w, "x = %.3f mm" % (self.x_in + self.strip_w))
        add("leg / leg across the tooth", 2.0 * self.x_in, "x = +-%.3f mm" % self.x_in)
        if self.n_layers > 1:
            if self.ramp is not None and self.n_layers > 2:
                add("crossing / next crossing", g, "everywhere, square to the strip")
            if self.lead > 0.0:
                add("crossing / own lead", self._lead_gap(), "x = -+%.3f mm, z = %.3f ... %.3f mm" % (
                    self.x_in, -self.z_leg, -self.z_leg - self.corner_radius(-1) - self.columns_width))
                add("lead / lead", math.hypot(2.0 * self.x_in, max(t[0] - self.strip_h - t[-1], 0.0)), "first and last layer")
        # beyond |x| = x_in the crossings of the outer columns are flat in the layer they come from (+x) or go to (-x); a lead of an inner column
        # passes them there in its own layer
        best = None
        for c in range(self.columns - 1):
            ks = self.column_layers(c)
            for last in (False, True):
                if not ks or self.lead_of(c, last) <= 0.0:
                    continue
                own = ks[-1] if last else ks[0]
                for c2 in range(c + 1, self.columns):
                    for a, b in self.crossings(c2):
                        gap = abs(own - (a if last else b)) * self.pitch - self.strip_h
                        if best is None or gap < best[0]:
                            best = (gap, "strip column %d, %s side, layer %d" % (c + 1, "+x" if last else "-x", own + 1))
        if best is not None:
            add("lead / crossing of a strip column further out", *best)
        return out

    def _lead_gap(self) -> float:
        """Distance of the outermost crossing's surface from the edge of its lead (both ends are the same by symmetry)."""
        g, r = self.layer_gap, self.ramp
        rc = r.radius - self._crossing_offset(0) - self.strip_h / 2.0       # radius of the surface that faces the lead's edge
        if rc >= g:
            return g
        x = np.linspace(0.0, 2.0 * self.x_in, 20001)
        y = r.height(-self.x_in + x, self._crossing_offset(0) + self.strip_h / 2.0) - (self.layer_top[0] - self.strip_h)
        return float(np.hypot(x, y).min())


def strip_coil_from_geo(geo: Mapping[str, Any], coil: Optional[Mapping[str, Any]] = None, *, stack_mm: Optional[float] = None) -> StripCoil:
    """The coil of a machine from its geometry (mm, the keys of the die / configuration).

    ``coil`` = ``wire_beng_r`` / ``coil_straight_extra`` / ``coil_lead_total``; default: the rule the application bills k_end at
    (:func:`motor_ai_sim.coil_build.coil_parameters`).  Raises :class:`CoilIntersection` when the strip would run into itself; the iron and the
    other coils are checked by :func:`require_no_intersections`."""
    g = dict(geo)

    def num(key: str, default: Optional[float] = None) -> float:
        v = g.get(key, default)
        if v is None:
            raise KeyError("the geometry has no %s" % key)
        return float(v)

    if coil is None:
        from motor_ai_sim.coil_build import coil_parameters
        coil = coil_parameters(g)
    ww, wh = num("wire_width"), num("wire_height")
    sx, sy, ins = num("wire_spacing_x", 0.0), num("wire_spacing_y", 0.0), num("insulation_thickness", 0.0)
    n = int(round(num("num_wires_per_slot")))
    R = num("stator_outer_radius", num("stator_diameter") / 2.0 if g.get("stator_diameter") else None)
    L = float(stack_mm) if stack_mm is not None else num("motor_length")
    from motor_ai_sim.winding import strip_gap_mm, wire_omit_positions, wire_parallel_from_geo, wire_split_from_geo
    S = int(wire_split_from_geo(g))
    if wire_parallel_from_geo(g) > 1:
        raise NotImplementedError("strands in hand (wire_parallel = %d) cross several layers at once; no card uses them" % wire_parallel_from_geo(g))
    # the same clamp as the 2-D section: a strip thicker than the slot allows is drawn thinner
    slot_h = float(g.get("slot_height") or 0.0)
    if slot_h > 0.0:
        from motor_ai_sim.cadquery_geometry import _wire_height_bound
        bound = _wire_height_bound(slot_h, ins, sy, n, g)
        if bound > 1e-3:
            wh = min(wh, float(bound))
    top = R - num("core_thickness") - ins - sy / 2.0
    x_in = num("tooth_width") / 2.0 + ins + sx / 2.0
    omit = frozenset(wire_omit_positions(g)) if g.get("wire_omit") else frozenset()
    out = StripCoil(
        x_in=x_in, strip_w=ww, strip_h=wh, layer_top=tuple(top - k * (wh + sy) for k in range(n)),
        z_leg=(L + float(coil["coil_straight_extra"])) / 2.0, r_bend=min(float(coil["wire_beng_r"]), x_in),
        lead=float(coil.get("coil_lead_total") or 0.0), stack_half=L / 2.0, columns=S, column_pitch=ww + float(strip_gap_mm(g)), omit=omit,
        source={k: coil.get(k) for k in ("wire_beng_r", "coil_straight_extra", "coil_lead_total", "source")})
    for c in out.clearances():
        if c["gap_mm"] <= TOUCH_MM:
            raise CoilIntersection(c["pair"], c["place"], c["gap_mm"])
    return out


def template_coil(geo: Mapping[str, Any]) -> Dict[str, Any]:
    """The bend radius, the overhang and the leads of the CAD template (bend radius = leg offset - 0.05 mm, legs = stack + 1 mm)."""
    from motor_ai_sim.coil_build import template_coil_parameters
    return template_coil_parameters(geo)


def coil_angles_deg(geo: Mapping[str, Any]) -> np.ndarray:
    """Angle of every coil about the shaft: the coil frame's ``y`` axis (the tooth) turned from +Y, one coil on every second tooth."""
    q = int(round(float(geo.get("num_slots") or 0))) // 2
    return np.arange(q) * 360.0 / q


# ── the coil in the machine ──────────────────────────────────────────────────────────────────────────────────────────

def _turned(xy: np.ndarray, deg: float) -> np.ndarray:
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    return np.asarray(xy, float) @ np.array([[c, s], [-s, c]])


def _strips_xy(coil: StripCoil, deg: float) -> List[Tuple[Tuple[int, int, int], np.ndarray]]:
    """``((side, layer, column), corners)`` of the straight strips of one coil, in the order the 2-D section draws them."""
    out = []
    for side in (+1, -1):
        for k in range(coil.n_layers):
            cols = [c for c in range(coil.columns) if (k, c) not in coil.omit]
            for c in (cols if side > 0 else cols[::-1]):
                x0, y1 = coil.x_in + c * coil.column_pitch, coil.layer_top[k]
                q = np.array([[x0, y1 - coil.strip_h], [x0 + coil.strip_w, y1 - coil.strip_h], [x0 + coil.strip_w, y1], [x0, y1]])
                out.append(((side, k, c), _turned(q * np.array([side, 1.0]), deg)))
    return out


def check_against_section(coil: StripCoil, coil_polygons: Sequence[Any], geo: Mapping[str, Any]) -> Dict[str, float]:
    """Largest distance [mm] between the corners of the straight legs and the 2-D copper polygons of the same machine (in their order:
    coil by coil, +x side then -x side, layer by layer, column by column)."""
    worst, n = 0.0, 0
    for ang in coil_angles_deg(geo):
        for _key, want in _strips_xy(coil, ang):
            if n >= len(coil_polygons):
                raise ValueError("the section has %d strips, the coil model more" % len(coil_polygons))
            got = np.asarray(coil_polygons[n].exterior.coords)[:-1]
            worst = max(worst, float(np.max(np.min(np.linalg.norm(want[:, None] - got[None], axis=2), axis=1))))
            n += 1
    if n != len(coil_polygons):
        raise ValueError("the section has %d strips, the coil model %d" % (len(coil_polygons), n))
    return {"strips": n, "worst_mm": worst}


def machine_clearances(coil: StripCoil, polys: Mapping[str, Any], geo: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """Smallest distance [mm] of the copper from everything else in the machine: ``{"pair", "gap_mm", "place", "overlap_mm2"}``.

    "No intersection" is exact, not sampled, because every body is a prism or is held by one: iron, magnets and the straight legs are
    extruded sections (polygon against polygon); an end turn, a crossing and a lead stay inside the rectangle their coil fills in the
    section, whatever ``z`` is, so rectangles that are apart in the section are coils that are apart in space.  Over its own tooth the
    copper is separated from the iron along ``z`` only.  For the rows "with end turns and leads" the distance is that of the rectangle,
    a lower bound of the distance in space; every other row is the distance itself."""
    import shapely
    from shapely.geometry import Polygon
    from shapely.ops import nearest_points

    angles = coil_angles_deg(geo)
    y0, y1 = coil.y_range
    xo = coil.x_in + coil.columns_width
    hull = [Polygon(_turned(np.array([[-xo, y0], [xo, y0], [xo, y1], [-xo, y1]]), a)) for a in angles]
    strips = [(i, key, Polygon(q)) for i, a in enumerate(angles) for key, q in _strips_xy(coil, a)]
    out: List[Dict[str, Any]] = []

    def worst(pair: str, items: Sequence[Tuple[str, Any, Any]]) -> None:
        """``items`` = (name of the copper part, its polygon, the other body's polygon)."""
        best = None
        for name, a, b in items:
            if a is None or b is None or a.is_empty or b.is_empty:
                continue
            area = float(a.intersection(b).area)
            if area > 1e-12:
                cut = a.intersection(b)
                w = cut.minimum_rotated_rectangle
                q = np.asarray(w.exterior.coords) if hasattr(w, "exterior") else np.asarray(w.coords)
                depth = float(min(np.linalg.norm(q[1] - q[0]), np.linalg.norm(q[2] - q[1]))) if len(q) > 2 else 0.0
                rec = (-max(depth, area ** 0.5 * 1e-6), name, cut.centroid, area)
            else:
                rec = (float(a.distance(b)), name, nearest_points(a, b)[0], 0.0)
            if best is None or rec[0] < best[0]:
                best = rec
        if best is not None:
            out.append({"pair": pair, "gap_mm": best[0], "overlap_mm2": best[3],
                        "place": "%s, x = %.3f, y = %.3f mm" % (best[1], best[2].x, best[2].y)})

    def name(i: int, key: Tuple[int, int, int]) -> str:
        side, k, c = key
        return "coil %d, %s side, layer %d%s" % (i + 1, "+x" if side > 0 else "-x", k + 1, "" if coil.columns == 1 else ", strip %d" % (c + 1))

    worst("copper / stator iron (in the slot)", [(name(i, key), p, polys.get("stator")) for i, key, p in strips])
    out.append({"pair": "end turn / stator iron (along the shaft)", "gap_mm": coil.z_leg - coil.stack_half, "overlap_mm2": 0.0,
                "place": "where the bend begins, |z| = %.3f mm" % coil.z_leg})
    for key, label in (("rotor", "rotor iron"), ("shaft", "shaft")):
        worst("coil with end turns and leads / %s" % label, [("coil %d" % (i + 1), h, polys.get(key)) for i, h in enumerate(hull)])
    mags = [m for m, _pol in polys.get("magnets", []) if m is not None and not m.is_empty]
    if mags:
        tree = shapely.STRtree(mags)
        worst("coil with end turns and leads / magnets", [("coil %d" % (i + 1), h, mags[int(tree.nearest(h))]) for i, h in enumerate(hull)])
    worst("coil / neighbour coil (end turns and leads included)", [("coils %d and %d" % (i + 1, (i + 1) % len(hull) + 1), h, hull[(i + 1) % len(hull)])
                                                                   for i, h in enumerate(hull)] if len(hull) > 1 else [])
    return out


def require_no_intersections(coil: StripCoil, polys: Mapping[str, Any], geo: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """All clearances of a wound machine, or :class:`CoilIntersection` with the pair and the place.

    Also refuses a coil whose straight legs are not the section's own copper: then the check would have been made on another machine."""
    q = check_against_section(coil, polys["coils"], geo)
    if q["worst_mm"] > 1e-6:
        raise ValueError("the coil's straight legs stand up to %.6f mm away from the copper of the 2-D section" % q["worst_mm"])
    rows = coil.clearances() + machine_clearances(coil, polys, geo)
    for c in rows:
        if c["gap_mm"] <= TOUCH_MM:
            raise CoilIntersection(c["pair"], c["place"], c["gap_mm"])
    return rows
