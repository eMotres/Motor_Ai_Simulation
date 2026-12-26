# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""The current of the real strip coils on a mesh: closed to the last digit, and exactly turns times current.

One turn is a flat ring: the strip's width lies in the plane of the turn, its thickness ``h`` along the tooth.  With uniform current density
along the strip the ring is the curl of a field that points along the tooth (coil frame of :mod:`strip_coil`: ``y`` = tooth),

    T0 = (I / h) * G(d) * e_y     inside the layer, 0 above and below it,

where ``d`` is the distance outward from the inner contour of the turn (:meth:`StripCoil.distance`) and ``G`` falls linearly from 1 at the
strip's inner edge to 0 at its outer edge.  ``|grad d| = 1`` everywhere, also in the bends, so ``|curl T0| = I / (h w)`` in the whole strip and
its direction is along the strip.  ``T0`` is normal to the two flat faces of the layer, so its jump there carries no current.

What goes on the mesh are the LINE INTEGRALS of ``T0`` along the mesh edges, in closed form (:func:`edge_integrals`): no sampling, no
interpolation.  By Stokes the discrete current then crosses every face of the mesh with exactly the real current through that face.  So it is
divergence-free in every element, an element without copper carries nothing, and every cut through a coil side carries turns x current,
however coarse the mesh is.  What the mesh does change is WHERE inside an element the current runs; that error falls with the square of the mesh size
and is measured, not assumed (:func:`mesh_report`, tests).

NOT in this field: the crossings from layer to layer, the leads and the star connection.  Every turn is closed in its own plane instead; what
that costs is computed with the wound strip in free space (:mod:`filaments`).
"""
from __future__ import annotations

import math
from typing import Any, Dict, Mapping, Sequence, Tuple

import numpy as np

from .omega import EdgeField
from .prism import PrismSpace
from .strip_coil import CoilIntersection, StripCoil, coil_angles_deg

__all__ = ["edge_integrals", "winding_field", "strip_currents", "ring_moment", "copper_in_elements", "mesh_report", "require_clean_mesh"]

MM = 1e-3


# ── one turn, closed form ────────────────────────────────────────────────────────────────────────────────────────────

def _end(coil: StripCoil, z: float, mirror: bool) -> Tuple[float, float]:
    """``(r, zeta)``: the contour's bend radius at this end and how far ``z`` is beyond the straight leg."""
    r = coil.corner_radius(+1 if (z >= 0.0 or mirror) else -1)
    return r, max(abs(z) - coil.z_leg, 0.0)


def _reach(x: np.ndarray, b: float, r0: float, r1: float, zeta: float) -> np.ndarray:
    """``integral of G from 0 to x`` (odd in x) at the height ``zeta`` beyond the leg; ``b`` = half bridge, ``r0`` / ``r1`` = radii of the strip's edges."""
    a, w = np.abs(x), r1 - r0
    out = np.minimum(a, b) * min(max((r1 - zeta) / w, 0.0), 1.0)
    u = np.maximum(a - b, 0.0)
    u0, u1 = math.sqrt(max(r0 * r0 - zeta * zeta, 0.0)), math.sqrt(max(r1 * r1 - zeta * zeta, 0.0))
    if u1 > 0.0:
        def prim(v):                                                     # integral of hypot(v, zeta)
            return 0.5 * v * v if zeta <= 0.0 else 0.5 * (v * np.hypot(v, zeta) + zeta * zeta * np.arcsinh(v / zeta))
        c = np.clip(u, u0, u1)
        out = out + np.minimum(u, u0) + (r1 * (c - u0) - (prim(c) - prim(u0))) / w
    return np.copysign(out, x)


def _profile(x: np.ndarray, b: float, r0: float, r1: float, zeta: float) -> np.ndarray:
    """``G`` itself."""
    d = np.where(np.abs(x) > b, np.hypot(np.maximum(np.abs(x) - b, 0.0), zeta), zeta)
    return np.clip((r1 - d) / (r1 - r0), 0.0, 1.0)


_G3 = (0.5 - 0.5 * math.sqrt(0.6), 0.5, 0.5 + 0.5 * math.sqrt(0.6))


def edge_integrals(space: PrismSpace, coil: StripCoil, angle_deg: float, *, mirror: bool = False) -> np.ndarray:
    """``(levels, edges)``: line integral of ``T0`` for 1 A in the strip along every horizontal mesh edge (low to high vertex number) [A].

    ``angle_deg`` turns the coil about the shaft (:func:`strip_coil.coil_angles_deg`); a vertical edge gets nothing, ``T0`` has no component
    along the shaft.  ``mirror`` = the contour of the +z end at both ends."""
    a = math.radians(angle_deg)
    p = space.p / MM
    x = math.cos(a) * p[0] + math.sin(a) * p[1]
    y = -math.sin(a) * p[0] + math.cos(a) * p[1]
    e0, e1 = space.edges
    out = np.zeros((space.z.size, space.E))
    y0, y1 = coil.y_range
    far = coil.x_in + coil.columns_width
    near = np.flatnonzero((np.minimum(x[e0], x[e1]) < far) & (np.maximum(x[e0], x[e1]) > -far)
                          & (np.minimum(y[e0], y[e1]) < y1) & (np.maximum(y[e0], y[e1]) > y0))
    if near.size == 0:
        return out
    xa, ya = x[e0[near]], y[e0[near]]
    dx, dy = x[e1[near]] - xa, y[e1[near]] - ya
    levels = space.z / MM
    cache: Dict[Tuple[float, float], np.ndarray] = {}
    for l, z in enumerate(levels):
        r, zeta = _end(coil, float(z), mirror)
        if zeta >= r + coil.columns_width:
            continue
        key = (r, zeta)
        if key not in cache:
            cache[key] = _along_edges(coil, xa, ya, dx, dy, r, zeta)
        out[l, near] = cache[key]
    return out


def _along_edges(coil: StripCoil, xa, ya, dx, dy, r: float, zeta: float) -> np.ndarray:
    val = np.zeros(xa.size)
    flat = np.abs(dy) < 1e-14
    inv = np.where(flat, 0.0, 1.0 / np.where(flat, 1.0, dy))
    for k, top in enumerate(coil.layer_top):
        s0, s1 = (top - coil.strip_h - ya) * inv, (top - ya) * inv
        lo, hi = np.clip(np.minimum(s0, s1), 0.0, 1.0), np.clip(np.maximum(s0, s1), 0.0, 1.0)
        i = np.flatnonzero((hi > lo) & ~flat)
        if i.size == 0:
            continue
        x0, x1 = xa[i] + lo[i] * dx[i], xa[i] + hi[i] * dx[i]
        run = x1 - x0
        steep = np.abs(run) < 1e-4
        mean = np.zeros(i.size)
        for c in range(coil.columns):
            if (k, c) in coil.omit:
                continue
            d0 = c * coil.column_pitch
            arg = (coil.x_in - r, r + d0, r + d0 + coil.strip_w, zeta)
            q = np.empty(i.size)
            n = ~steep
            q[n] = (_reach(x1[n], *arg) - _reach(x0[n], *arg)) / run[n]
            if steep.any():
                q[steep] = sum(w * _profile(x0[steep] + g * run[steep], *arg) for g, w in zip(_G3, (5 / 18, 8 / 18, 5 / 18)))
            mean += q
        val[i] += mean * (hi[i] - lo[i]) * dy[i] / coil.strip_h
    return val


def ring_moment(coil: StripCoil, *, mirror: bool = False) -> float:
    """``integral T0 dV`` of the whole coil per ampere [m2]: the sum of the turns' areas, averaged over the strip's width (closed form)."""
    out = 0.0
    for _k, c in coil.positions:
        d0 = c * coil.column_pitch
        d1 = d0 + coil.strip_w
        area = 4.0 * coil.z_leg * (coil.x_in + 0.5 * (d0 + d1))
        for e in (+1, +1 if mirror else -1):
            r = coil.corner_radius(e)
            b, r0, r1 = coil.x_in - r, r + d0, r + d1
            area += b * (r0 + r1) + math.pi / 6.0 * (r0 * r0 + r0 * r1 + r1 * r1)
        out += area
    return out * MM * MM


# ── the winding ──────────────────────────────────────────────────────────────────────────────────────────────────────

def strip_currents(section: Any, coil: StripCoil) -> Tuple[Dict[str, np.ndarray], int]:
    """``({phase: current in each strip of every coil}, slots)`` for one ampere in the coils of that phase, ``+`` = ``T0`` points outward.

    Read back from the 2-D solver's own winding (:func:`winding3d.slot_current_densities`): which slot belongs to which phase, and the direction.  All strips
    of a coil are turns in series, also those side by side in a row (``wire_split``), so every one of them has to come back with the whole ampere; anything
    else is refused here, because the field would then belong to another number of turns than the copper loss.

    That code gives slots ``2c`` and ``2c + 1`` to one coil and numbers them so that the pair embraces a wound tooth (``field_ops.coil_slot_index``): the tooth
    on the +y axis and every second one from there, where our coils sit; ``slots`` is then 0.  A winding whose pairs embrace the teeth BETWEEN the coils, as
    24 and 48 slots had it until 2026-12-26, would give the two sides of a real coil to different phases; it is turned back by one slot, onto the wound teeth
    (``slots`` = -1), and its phase axes turn with it."""
    from .winding3d import slot_current_densities
    n, per_side = len(coil_angles_deg(section.geo)), coil.turns
    sides: Dict[str, np.ndarray] = {}
    for ph in ("A", "B", "C"):
        polys, Jz, prov = slot_current_densities(section, {"A": 0.0, "B": 0.0, "C": 0.0, ph: 1.0})
        if len(polys) != 2 * per_side * n:
            raise ValueError("the section has %d strips, the coils %d" % (len(polys), 2 * per_side * n))
        amps = (Jz * np.array([q.area for q in polys]) * MM * MM).reshape(n, 2, per_side)
        sides[ph] = amps.mean(2)                                          # (coil, +x side / -x side)
        on = np.abs(sides[ph]) > 1e-6                                     # the coil sides of this phase
        if not on.any() or np.abs(np.abs(amps) - on[:, :, None]).max() > 1e-6:
            q = np.abs(amps[on]) if on.any() else np.zeros(1)
            raise ValueError("phase %s: one ampere in the coil gives %.6f ... %.6f A in its strips instead of one in each (%d strips on a side of the coil, "
                             "the 2-D winding counts %d)" % (ph, q.min(), q.max(), per_side, int(prov["n_wires_per_slot"])))
    small = 1e-6
    if all(np.abs(q[:, 0] + q[:, 1]).max() <= small for q in sides.values()):
        out, turned = {ph: -q[:, 0] for ph, q in sides.items()}, 0
    elif all(np.abs(q[:, 1] + np.roll(q[:, 0], -1)).max() <= small for q in sides.values()):
        out, turned = {ph: -q[:, 1] for ph, q in sides.items()}, -1
    else:
        raise ValueError("the winding layout puts the two sides of a coil in different phases, or gives both the same direction")
    if np.any(sum((np.abs(v) > small).astype(int) for v in out.values()) != 1):
        raise ValueError("a coil belongs to no phase or to two of them")
    return {ph: np.where(np.abs(v) > small, v, 0.0) for ph, v in out.items()}, turned


def winding_field(space: PrismSpace, geo: Mapping[str, Any], coil: StripCoil, drive: Mapping[str, Sequence[float]], *, mirror: bool = True) -> EdgeField:
    """``T0`` of every phase for 1 A in its coils: all coils of the machine, of which the mesh sees its part.  ``drive`` from :func:`strip_currents`."""
    angles = coil_angles_deg(geo)
    names = list(drive)
    flat = np.zeros((len(names), space.z.size, space.E))
    for i, a in enumerate(angles):
        on = [(j, float(drive[n][i])) for j, n in enumerate(names) if drive[n][i]]
        if on:
            t = edge_integrals(space, coil, float(a), mirror=mirror)
            for j, s in on:
                flat[j] += s * t
    return EdgeField(names, flat)


# ── the check in the mesh ────────────────────────────────────────────────────────────────────────────────────────────

def _corner_area(q: np.ndarray, X: np.ndarray, Y: np.ndarray) -> np.ndarray:
    """Area of every triangle ``q (2, 3, T)`` (counter-clockwise) with ``x <= X`` and ``y <= Y``: ``(len(X), len(Y), T)``, exact.

    Green: the area is the integral of ``min(x - X, 0) dy`` along the triangle's edges as far as they lie below ``Y``."""
    out = np.zeros((len(X), len(Y), q.shape[2]))
    for i in range(3):
        x0, y0 = q[:, i]
        dx, dy = q[0, (i + 1) % 3] - x0, q[1, (i + 1) % 3] - y0
        flat = dy == 0.0
        s = np.clip((Y[:, None] - y0) / np.where(flat, 1.0, dy), 0.0, 1.0)
        s0, s1 = np.where(dy > 0.0, 0.0, s), np.where(dy > 0.0, s, 1.0)
        run = np.where(flat, 0.0, dy) * (s1 - s0)
        u, v = x0 + s0 * dx - X[:, None, None], x0 + s1 * dx - X[:, None, None]
        lo, hi = np.minimum(np.minimum(u, v), 0.0), np.maximum(u, v)
        w = hi - np.minimum(u, v)
        mean = np.where(hi <= 0.0, 0.5 * (u + v), np.where(w > 0.0, -0.5 * lo * lo / np.where(w > 0.0, w, 1.0), 0.0))
        out += run * mean
    return out


def copper_in_elements(space: PrismSpace, geo: Mapping[str, Any], coil: StripCoil, *, mirror: bool = True, points: int = 6) -> np.ndarray:
    """Volume of strip [m3] inside every prism ``(slabs, T)``.

    At a fixed ``z`` a layer's cross-section is one or two rectangles, so its part of a triangle is cut out exactly; along ``z`` the slabs are
    divided where the contour changes (leg to bend, inner edge, outer edge) and integrated there with Gauss points."""
    vol = np.zeros((space.n_slab, space.T))
    lv = space.z / MM
    g, w = np.polynomial.legendre.leggauss(points)
    q0 = space.p[:, space.t] / MM
    for ang in coil_angles_deg(geo):
        a = math.radians(float(ang))
        q = np.stack([math.cos(a) * q0[0] + math.sin(a) * q0[1], -math.sin(a) * q0[0] + math.cos(a) * q0[1]])        # (2, 3, T)
        far = coil.x_in + coil.columns_width
        y0, y1 = coil.y_range
        near = np.flatnonzero((q[0].min(0) < far) & (q[0].max(0) > -far) & (q[1].min(0) < y1) & (q[1].max(0) > y0))
        if near.size == 0:
            continue
        stops = {-coil.z_leg, coil.z_leg}
        for e in (+1, -1):
            r = coil.corner_radius(+1 if mirror else e)
            for c in range(coil.columns):
                for d in (0.0, coil.strip_w):
                    stops.add(e * (coil.z_leg + r + c * coil.column_pitch + d))
        # the section does not change along the legs: once is enough there; the bends point by point
        done: Dict[Tuple, np.ndarray] = {}
        for k in range(space.n_slab):
            cuts = np.unique(np.r_[lv[k], [s for s in stops if lv[k] < s < lv[k + 1]], lv[k + 1]])
            for za, zb in zip(cuts[:-1], cuts[1:]):
                straight = max(abs(za), abs(zb)) <= coil.z_leg + 1e-12
                nodes = [(0.5 * (za + zb), zb - za)] if straight else [(0.5 * (za + zb) + 0.5 * (zb - za) * gi, 0.5 * (zb - za) * wi) for gi, wi in zip(g, w)]
                for z, dz in nodes:
                    r, zeta = _end(coil, z, mirror)
                    key = (r, zeta)
                    if key not in done:
                        done[key] = _section_area(coil, q, near, r, zeta)
                    vol[k, near] += done[key] * dz
    vol *= MM ** 3
    vol[np.abs(vol) < 1e-10 * space.h[:, None] * space.area] = 0.0        # a strip's face along an element's edge leaves round-off, no copper
    return vol


def _section_area(coil: StripCoil, q: np.ndarray, near: np.ndarray, r: float, zeta: float) -> np.ndarray:
    """Area of strip in every triangle of ``near`` at one height: each layer shows one or two rectangles there."""
    out = np.zeros(near.size)
    b = coil.x_in - r
    for c in range(coil.columns):
        r0 = r + c * coil.column_pitch
        r1 = r0 + coil.strip_w
        ks = [k for k in range(coil.n_layers) if (k, c) not in coil.omit]
        if zeta >= r1 or not ks:
            continue
        x1 = b + math.sqrt(r1 * r1 - zeta * zeta)
        x0 = b + math.sqrt(r0 * r0 - zeta * zeta) if zeta < r0 else 0.0
        top = np.array([coil.layer_top[k] for k in ks])
        F = _corner_area(q[:, :, near], np.array([-x1, -x0, x0, x1]), np.r_[top - coil.strip_h, top])
        F = (F[:, len(ks):] - F[:, :len(ks)]).sum(1)                     # between the faces of every layer
        out += F[1] - F[0] + F[3] - F[2]
    return out


def mesh_report(space: PrismSpace, field: EdgeField, geo: Mapping[str, Any], coil: StripCoil, material: np.ndarray, magnetic: Sequence[int], *,
                copies: float = 1.0, mirror: bool = True) -> Dict[str, Any]:
    """The coil on this mesh, checked: metal in iron, volume, closed current, ampere-turns.

    ``material`` = (slabs, T) numbers, ``magnetic`` = the numbers that are iron, magnet or shaft.  ``copies`` = how many meshes make the machine."""
    vol = copper_in_elements(space, geo, coil, mirror=mirror)
    solid = np.isin(material, np.asarray(list(magnetic)))
    n_coils = len(coil_angles_deg(geo))
    exact = sum((coil.turn_length(c, end=1 if mirror else 0)) for _k, c in coil.positions) * coil.strip_w * coil.strip_h * MM ** 3
    tri, wall = field.flux_through_triangles(space), field.flux_through_walls(space)
    # out of every prism: top - bottom + the three walls (outward = direction x z of the edge, walked counter-clockwise)
    div = tri[:, 1:] - tri[:, :-1] + np.einsum("eT,JkeT->JkT", space.edge_sign, wall[:, :, space.tri_edges])
    unit = float(np.max(np.abs(field.flat))) or 1.0
    in_solid = 0.0
    if solid.any():
        k, t = np.nonzero(solid)
        in_solid = max(float(np.max(np.abs(tri[:, k, t]))), float(np.max(np.abs(tri[:, k + 1, t]))), float(np.max(np.abs(wall[:, k, space.tri_edges[:, t]]))))
    return {"copper_mm3": float(vol.sum()) * copies * 1e9, "copper_exact_mm3": exact * n_coils * 1e9,
            "copper_in_solid_mm3": float(vol[solid].sum()) * copies * 1e9, "elements_with_copper": int((vol > 0).sum()),
            "elements_with_copper_and_solid": int(((vol > 0) & solid).sum()),
            "divergence_A_per_A": float(np.max(np.abs(div))) / unit, "current_in_solid_A_per_A": in_solid / unit}


def require_clean_mesh(report: Mapping[str, Any], *, volume_tol: float = 1e-3) -> None:
    """Stops when an element holds both copper and iron (or magnet), when copper is missing, or when the current does not close."""
    if report["copper_in_solid_mm3"] > 1e-9 * report["copper_exact_mm3"]:
        raise CoilIntersection("copper / iron or magnet in the mesh", "%d elements hold both, %.3g mm3" % (
            report["elements_with_copper_and_solid"], report["copper_in_solid_mm3"]), -1.0)
    if abs(report["copper_mm3"] / report["copper_exact_mm3"] - 1.0) > volume_tol:
        raise ValueError("the mesh holds %.4f mm3 of copper, the coils have %.4f" % (report["copper_mm3"], report["copper_exact_mm3"]))
    if report["divergence_A_per_A"] > 1e-9:
        raise ValueError("the current does not close: %.1e A per A" % report["divergence_A_per_A"])
    if report["current_in_solid_A_per_A"] > 1e-9:
        raise ValueError("current in iron or magnets: %.1e A per A" % report["current_in_solid_A_per_A"])
