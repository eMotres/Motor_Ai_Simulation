"""3D tet mesh of one symmetry sector of the REAL machine: 2D wedge x axial layers.

Why a tensor-product extrusion and not a 3D OCC solid
-----------------------------------------------------
The obvious construction — extrude the cross-section into OCC solids, add an end
air cap, fragment, tet-mesh — has three problems this build does not:

1. **The z = L/2 interface.**  The end effect IS the discontinuity at the end of
   the stack, so that plane has to be a mesh plane, exactly, for every stack
   length in the L-sweep.  Here the z levels are chosen, so it is.
2. **Periodicity.**  Rotational periodicity needs the two radial cut planes to
   carry IDENTICAL meshes.  In 3D that is ``gmsh.model.mesh.setPeriodic`` on a
   dozen fragmented faces and a lot of hope.  Here it is 1D periodicity on the
   two cut CURVES of a 2D mesh — the reliable case — and the extrusion copies it
   up every layer for free.
3. **The L-sweep cost.**  One 2D mesh serves every stack length: only the axial
   layer list and the per-element material change.  Meshing stops being the
   bottleneck, which is the difference between a 5-point k_flux(L) curve and a
   1-point claim.

The price is that the far air is discretised as a tensor product, so it cannot
coarsen in z and in (r, theta) independently.  Both directions are graded, and
the element count is reported, so the cost is visible rather than hidden.

Prism -> tet split
------------------
Extruding a triangle gives a prism; skfem has no prism element, so each prism is
cut into 3 tets.  The cut is only valid if neighbouring prisms agree on the
diagonal of every shared quad face.  The rule used is the standard one: on the
quad face over base edge (a, b), the diagonal runs through whichever of a, b has
the smaller GLOBAL KEY.  A total order cannot produce a cyclic (invalid)
configuration, and two prisms sharing a base edge see the same two keys, so the
mesh is conformal by construction.

The key is the 2D node index, EXCEPT that a node on the slave cut line is given
its master's key.  That makes the split rotation-equivariant, so the two cut
planes end up with identical triangulations and the anti-periodic constraint
below is an exact statement about matching basis functions rather than an
approximate one about nearby dofs.

Units: gmsh works in MILLIMETRES here (the project's OCC boolean tolerances are
tuned at that scale, and the air gap is 0.2 mm); the mesh handed to the solver
is in METRES.
"""
from __future__ import annotations

import logging
import math
import threading
import time
from dataclasses import dataclass, field, replace
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from .meshes import TaggedTetMesh, _GMSH_LOCK
from .motor_geometry import MM, MotorSection, RegionSpec, _clip_to_sector

log = logging.getLogger(__name__)

_TOL_MM = 1e-6


# --------------------------------------------------------------------------
# 2D cross-section wedge
# --------------------------------------------------------------------------

@dataclass
class Section2D:
    """A conformal triangle mesh of the sector cross-section (mm)."""
    p: np.ndarray                    # (2, nnode) mm
    t: np.ndarray                    # (3, ntri)
    tri_region: np.ndarray           # (ntri,) region id
    names: Dict[str, int]            # region name -> id
    masters: np.ndarray              # node ids on theta = 0
    slaves: np.ndarray               # matching node ids on theta = sector
    r_box_mm: float
    meta: dict = field(default_factory=dict)

    @property
    def n_tri(self) -> int:
        return int(self.t.shape[1])

    def region_area_mm2(self, name: str) -> float:
        rid = self.names.get(name)
        if rid is None:
            return 0.0
        t = self.t[:, self.tri_region == rid]
        if t.shape[1] == 0:
            return 0.0
        a = self.p[:, t[0]]
        e1 = self.p[:, t[1]] - a
        e2 = self.p[:, t[2]] - a
        return float(np.abs(e1[0] * e2[1] - e1[1] * e2[0]).sum() / 2.0)


def _shapely_rings(poly) -> List[List[Tuple[float, float]]]:
    """[exterior, *interiors] as de-duplicated open coordinate lists."""
    out = []
    for ring in [poly.exterior] + list(poly.interiors):
        c = list(ring.coords)
        if len(c) > 1 and abs(c[0][0] - c[-1][0]) < 1e-12 and abs(c[0][1] - c[-1][1]) < 1e-12:
            c = c[:-1]
        ded = []
        for q in c:
            if not ded or math.hypot(q[0] - ded[-1][0], q[1] - ded[-1][1]) > 1e-6:
                ded.append((float(q[0]), float(q[1])))
        if len(ded) >= 3:
            out.append(ded)
    return out


def _poly_parts(poly) -> List[object]:
    if poly is None or poly.is_empty:
        return []
    return list(poly.geoms) if hasattr(poly, "geoms") else [poly]


CUT_SNAP_TOL_MM = 0.05    # the geometry sanitiser's weld tolerance: a cut vertex this close to its partner was moved by a weld, not designed


def cut_vertex_snap(rings: List[List[Tuple[float, float]]], a_sec: float, tol: float = CUT_SNAP_TOL_MM) -> Dict[Tuple[float, float], Tuple[float, float]]:
    """``{(x, y) rounded to 1e-7: (x', y')}``: the vertices on the theta = a_sec cut moved radially onto their partner on the theta = 0 cut.

    A sector section is periodic by construction, but the sanitiser welds coincident points (gap <= 0.05 mm) per ring, so the same feature can end up at two radii
    on the two cuts (2026-12-09, a 200 mm ferrite stator: 73.6238 mm on theta = 0, 73.6 mm on theta = 180 deg; the build then failed with "sector cut curve radii
    mismatch").  A vertex pairs with the nearest partner of the other cut within ``tol`` (never a pair that already agrees to 1e-6); a mismatch above ``tol`` is not a weld,
    stays as it is, and the strict check in ``_set_curve_periodicity`` still refuses it."""
    ca, sa = math.cos(a_sec), math.sin(a_sec)
    zero: List[float] = []
    cut: List[Tuple[float, Tuple[float, float]]] = []
    for ring in rings:
        for x, y in ring:
            r = math.hypot(x, y)
            if r < 1e-9:
                continue
            if abs(y) < 1e-6 and x > 0:
                zero.append(r)
            elif abs(x * sa - y * ca) < 1e-6 and (x * ca + y * sa) > 0:
                cut.append((r, (x, y)))
    out: Dict[Tuple[float, float], Tuple[float, float]] = {}
    for r, (x, y) in cut:
        best = min(zero, key=lambda z: abs(z - r), default=None)
        if best is None or abs(best - r) <= 1e-6 or abs(best - r) > tol:
            continue
        out[(round(x, 7), round(y, 7))] = (best * ca, best * sa)
    return out


GAP_ELEMENTS = 2          # P2 elements across the air gap (5 nodes) — physical rule
MAGNET_ELEMENTS = 2       # elements across the thinnest magnet
H_SOLID_CAP_MM = 1.6      # never coarser than this in the iron/magnets


def physical_mesh_sizes(section: MotorSection,
                        n_gap: int = GAP_ELEMENTS,
                        n_magnet: int = MAGNET_ELEMENTS) -> Dict[str, float]:
    """Mesh sizes from the machine's PHYSICAL length scales, not its size.

    ``h_gap`` = air gap / ``n_gap``: the gap is where B1 is sampled and the
    thinnest field-carrying layer, so it must hold several elements whatever
    the machine diameter.  The old driver rule ``max(0.28, min(0.6, gap))`` put
    ONE element across a 0.28 mm gap and 0.36 of one across the Ø12 machine's
    0.1 mm gap (2026-09-27: k_flux 1.015-1.109, non-physical).

    ``h_solid`` = thinnest magnet (2*area/perimeter, the width of a long
    rectangle) / ``n_magnet``, never finer than ``h_gap`` and never coarser
    than ``H_SOLID_CAP_MM``.
    """
    gap = float(section.r_stator_in_mm - section.r_rotor_out_mm)
    if not gap > 0.0:
        raise ValueError(f"air gap {gap:.4f} mm is not positive")
    h_gap = gap / float(max(int(n_gap), 1))
    widths = []
    for r in section.magnet_regions():
        for part in _poly_parts(r.polygon):
            if part.length > 0:
                widths.append(2.0 * part.area / part.length)
    t_min = min(widths) if widths else 4.0 * H_SOLID_CAP_MM
    h_solid = min(H_SOLID_CAP_MM, max(h_gap, t_min / float(max(int(n_magnet), 1))))
    # Axial: the end-face layer on the gap scale, the stack interior never
    # coarser than one pole pitch at the gap (what B1 varies over).
    pitch = 2.0 * math.pi * 0.5 * (section.r_rotor_out_mm
                                   + section.r_stator_in_mm) / max(
        int(getattr(section, "num_poles", 0) or 0), 1)
    return dict(h_gap=h_gap, h_solid=h_solid, gap_mm=gap,
                h_axial_end=2.0 * gap, h_axial_max=pitch, pole_pitch_mm=pitch,
                magnet_width_mm=float(t_min), n_gap=int(n_gap),
                n_magnet=int(n_magnet))


#: iron is thin below this many triangles of the solid parts; the smallest triangle it asks for [mm]: iron thinner than ``across`` of them is the end of a wedge,
#: not a neck, for no sheet is punched thinner than it is thick
THIN_BELOW, THIN_LEAST_MM = 0.5, 0.05
#: so often is a section meshed again, finer where fewer triangles than asked for lie across thin iron
THIN_AGAIN = 3
#: so many mm away from thin iron the triangles are one mm larger
THIN_GROWS = 2.5
#: the same in a mesh of equal pieces (:func:`build_repeated_mesh_2d`)
THIN_GROWS_PIECES = 1.0


def thin_places(section: MotorSection, h: float, across: float, side: str = "") -> List[Tuple[float, float, float, float, float, float]]:
    """``(x, y, size, thickness, ux, uy)`` [mm] along the walls of the iron, wherever the iron between two walls that face each other is thinner than half a
    triangle of the size ``h``: ``size`` = thickness / ``across``, ``(ux, uy)`` the direction straight through the iron.

    A neck at the shaft, a rib over a magnet, the tip of a tooth: thin iron saturates, and the field in it changes from one millimetre to the next.  On a spoke
    rotor whose necks of 1.8 mm got triangles as coarse as its poles the linkage of the magnets came out 3 % too small; with two across, 0.1 %.
    A place is thin where the wall opposite, straight through the iron, turns its back to this one: a sharp corner is not.  From the whole machine, where the
    section has it: a cut through the middle of a neck is no wall."""
    whole = section.polys_full or {r.name: r.polygon for r in section.regions}
    out: List[Tuple[float, float, float, float, float, float]] = []
    for name in (side,) if side else ("rotor", "stator"):
        if whole.get(name) is None:
            continue
        walls = []
        for part in _poly_parts(whole[name]):
            for k, ring in enumerate(_shapely_rings(part)):
                q = np.array(ring)
                x, y = q[:, 0], q[:, 1]
                ccw = float((x * np.roll(y, -1) - np.roll(x, -1) * y).sum()) > 0.0
                q = q if ccw == (k == 0) else q[::-1]                                   # the iron lies on the left
                walls.append(np.stack([q, np.roll(q, -1, axis=0)]))
        a, b = np.concatenate(walls, axis=1)
        d = b - a
        long = np.hypot(d[:, 0], d[:, 1])
        a, d, long = a[long > 1e-6], d[long > 1e-6], long[long > 1e-6]
        n = np.stack([-d[:, 1], d[:, 0]], 1) / long[:, None]
        m = np.maximum(np.ceil(long / (0.5 * h)).astype(int), 1)
        i = np.repeat(np.arange(len(a)), m)
        s = (np.arange(i.size) - np.repeat(np.cumsum(m) - m, m) + 0.5) / m[i]
        x = a[i] + s[:, None] * d[i]
        thick = np.full(i.size, np.inf)
        for lo in range(0, i.size, 256):                                                # rays against walls
            j = slice(lo, lo + 256)
            o, u = x[j], n[i[j]]
            det = u[:, None, 0] * d[None, :, 1] - u[:, None, 1] * d[None, :, 0]
            w = a[None] - o[:, None]
            with np.errstate(divide="ignore", invalid="ignore"):
                t = (w[..., 0] * d[None, :, 1] - w[..., 1] * d[None, :, 0]) / det
                v = (w[..., 0] * u[:, None, 1] - w[..., 1] * u[:, None, 0]) / det
            t = np.where((np.abs(det) > 1e-12) & (v >= -1e-9) & (v <= 1.0 + 1e-9) & (t > 1e-6), t, np.inf)
            k = t.argmin(1)
            back = (u * n[k]).sum(1) < -0.8
            thick[j] = np.where(back, t[np.arange(k.size), k], np.inf)
        on = (thick < THIN_BELOW * h) & (thick >= THIN_LEAST_MM * across)
        out += [(float(p[0]), float(p[1]), float(q) / across, float(q), float(w[0]), float(w[1])) for p, q, w in zip(x[on], thick[on], n[i[on]])]
    return out


def layers_across(sect: Section2D, places: Sequence[Tuple[float, ...]], samples: int = 12) -> np.ndarray:
    """How many triangles the mesh ``sect`` really has across every one of :func:`thin_places`: one over the part of the thickness that the tallest triangle on
    the way through the iron takes; 1 = a triangle from wall to wall.  A way that leaves the sector goes on in its copy."""
    import shapely
    if not len(places):
        return np.empty(0)
    q, a = np.array(places, float), math.radians(float(sect.meta["sector_deg"]))
    s = (np.arange(samples) + 0.5) / samples
    way = q[:, None, :2] + (s[None, :] * q[:, 3:4])[..., None] * q[:, None, 4:6]
    k = np.floor(np.mod(np.arctan2(way[..., 1], way[..., 0]), 2.0 * math.pi) / a) if a < 2.0 * math.pi - 1e-9 else np.zeros(way.shape[:2])
    back = np.exp(-1j * a * k)
    here = (way[..., 0] + 1j * way[..., 1]) * back
    iron = np.isin(sect.tri_region, [v for n, v in sect.names.items() if n in ("rotor", "stator")])
    corner = (sect.p[0] + 1j * sect.p[1])[sect.t[:, iron]]                          # (3, triangles)
    tree = shapely.STRtree(shapely.polygons(np.stack([corner.real, corner.imag], -1).transpose(1, 0, 2)))
    at, tri = tree.query(shapely.points(here.real.ravel(), here.imag.ravel()), predicate="intersects")
    place = at // samples
    v = corner[:, tri] * np.conj(back.ravel()[at]) - (q[place, 0] + 1j * q[place, 1])
    along = np.clip((v.real * q[place, 4] + v.imag * q[place, 5]) / q[place, 3], 0.0, 1.0)
    tall = np.zeros(len(q))
    np.maximum.at(tall, place, along.max(0) - along.min(0))
    return np.divide(1.0, tall, out=np.zeros(len(q)), where=tall > 0.0)


def _mesh_with_thin(places: List[Tuple[float, ...]], across: float, build: Any) -> Tuple[Section2D, List[Tuple[float, float]]]:
    """``(mesh, [(thickness, triangles across it)])`` of the thin places in the first sector of ``build(places)``, meshed again with smaller triangles where they
    are fewer than ``across``, to the nearest whole number."""
    for _ in range(THIN_AGAIN):
        sect = build(tuple(places))
        a = math.radians(float(sect.meta["sector_deg"]))
        mine = [i for i, q in enumerate(places) if math.atan2(q[1], q[0]) % (2.0 * math.pi) < a]
        got = layers_across(sect, [places[i] for i in mine])
        few = {i for i, g in zip(mine, got) if g < across - 0.5}
        if not few:
            break
        turn = lambda q, j: (q[0] * math.cos(j * a) - q[1] * math.sin(j * a), q[0] * math.sin(j * a) + q[1] * math.cos(j * a))            # noqa: E731
        spots = np.array([turn(places[i], j) for i in few for j in (-1, 0, 1)])
        near = lambda q: float(np.hypot(spots[:, 0] - q[0], spots[:, 1] - q[1]).min()) <= q[3]                                            # noqa: E731
        places = [(q[0], q[1], 0.7 * q[2], *q[3:]) if near(q) else q for q in places]
    return sect, [(places[i][3], float(g)) for i, g in zip(mine, got)]


def _thin_report(across: float, found: List[Tuple[float, float]]) -> Dict[str, Any]:
    """What a mesh says about its thin iron: how many triangles were asked for, how many the worst place has and how thick the iron is there."""
    worst = min(found, key=lambda q: q[1]) if found else None
    return {"asked": float(across), "places": len(found), **({"across": worst[1], "at_mm": worst[0], "thinnest_mm": min(q[0] for q in found),
                                                              "few": sum(q[1] < across - 0.5 for q in found)} if worst else {})}


#: a circle round the axis (shaft, bore, outside) keeps so many corners that its sides stay within this part of the outer diameter of the drawn line
ROUND_TOL = 1e-4
#: what lies this near to a circle, or closer [mm], lies on it
ON_CIRCLE_MM = 2e-3


def _longest_sides(q: np.ndarray, tol: np.ndarray) -> List[int]:
    """Numbers of the corners that stay of the open line ``q`` (n, 2): the fewest that leave every other one within its own ``tol`` of the new line, and the sides as
    even as that number of them allows."""
    def walk(f: float) -> List[int]:
        out, i = [0], 0
        while i < len(q) - 1:
            j = i + 1
            while j + 1 < len(q):
                a, d = q[i], q[j + 1] - q[i]
                long = math.hypot(*d)
                w = q[i + 1:j + 1] - a
                s = np.clip((w @ d) / max(long * long, 1e-300), 0.0, 1.0)
                if np.any(np.hypot(*(w - s[:, None] * d).T) > f * tol[i + 1:j + 1]):
                    break
                j += 1
            out.append(j)
            i = j
        return out
    best, lo, hi = walk(1.0), 0.0, 1.0
    for _ in range(8):
        f = 0.5 * (lo + hi)
        now = walk(f)
        if len(now) == len(best):
            best, hi = now, f
        else:
            lo = f
    return best


def face_edge(edge_mm: float, high_mm: float) -> int:
    """So many edges of the ring stand over one edge on the faces of the air gap: a row of triangles of this height has sides as equal as can be."""
    return max(int(round(1.155 * high_mm / edge_mm)), 1)


def _on_the_face(q: np.ndarray, step: float, many: int) -> Optional[Tuple[int, int, np.ndarray]]:
    """``(first, last, corners)``: what may stand between the corners ``first`` and ``last`` of the open line ``q`` (n, 2) along a face of the air gap: corners on the
    circle that the drawing has cut into chords, at the middles of the edges of a ring whose edges span the angle ``step``, or at every ``many``-th place of it.
    ``None`` where the line follows no circle or is too short for two of them.  Its two ends may lie beside the circle, where a rounded corner begins."""
    r, inner = np.hypot(q[:, 0], q[:, 1]), slice(1, len(q) - 1)
    if np.ptp(r[inner]) < ON_CIRCLE_MM:
        c, R = np.zeros(2), float(r[inner].mean())
    elif len(q) > 5:                                                          # a pole with a face of its own, rounder than the rotor
        x, y, k = np.linalg.lstsq(np.c_[2.0 * q[inner], np.ones(len(q) - 2)], (q[inner] ** 2).sum(1), rcond=None)[0]
        c, R = np.array([x, y]), math.sqrt(max(k + x * x + y * y, 0.0))
    else:
        return None
    off = np.abs(np.hypot(*(q - c).T) - R) > ON_CIRCLE_MM
    if off[inner].any():
        return None
    first, last = int(off[0]), len(q) - 1 - int(off[-1])
    a = np.unwrap(np.arctan2(q[:, 1], q[:, 0]))
    lo, hi, whole = min(a[first], a[last]), max(a[first], a[last]), many * step
    at = whole * (np.arange(math.floor(lo / whole) - 1, math.ceil(hi / whole) + 2) + (0.5 if many % 2 else 0.0))
    at = at[(at > lo + 0.6 * whole) & (at < hi - 0.6 * whole)]
    if at.size < 2:
        return None
    u = np.stack([np.cos(at), np.sin(at)], 1)
    b = u @ c
    root = np.sqrt(np.maximum(b * b - c @ c + R * R, 0.0))
    t = np.where(np.abs(b + root - r.mean()) < np.abs(b - root - r.mean()), b + root, b - root)
    new = u * t[:, None]
    return first, last, new if a[last] > a[first] else new[::-1]


def fair_circles(section: MotorSection, edges: int, many: int = 1) -> MotorSection:
    """``section`` with the corners of its circles where a mesh wants them.  A drawing has its circles as chains of sides of any length, and every side becomes an edge
    of the mesh.

    The faces of the air gap get their corners where the ``edges`` of the ring in its middle (so many over this section) have their middles, or at every ``many``-th
    place of the ring (:func:`face_edge`), on the circle that the drawing has cut into chords.  The two rows of triangles are then the same all the way along a face, and the error that is left in them is the same at every position
    of the rotor; with corners as they come the ripple moved by up to 9 % of itself from mesh to mesh.  A circle round the axis that is no face of the gap (shaft, bore,
    outside) keeps the fewest corners that hold it within ``ROUND_TOL``.

    Every other corner stays: rounding off the tooth tips of a 40 mm motor by 0.01 mm took 5 % of its ripple away.  A corner goes only where all the regions that have it
    have the same two neighbours beside it and none of them leans with a corner on a side of it, so what lay against each other still does, and never on the two cuts.
    A piece whose regions would not stay whole stays as it was drawn."""
    from shapely.geometry import LinearRing, MultiPolygon, Point, Polygon
    a_sec = math.radians(section.sector_deg)
    ids: Dict[Tuple[float, float], int] = {}
    xy: List[Tuple[float, float]] = []

    def number(q: Tuple[float, float]) -> int:
        k = (round(q[0], 6), round(q[1], 6))
        if k not in ids:
            ids[k] = len(xy)
            xy.append(q)
        return ids[k]

    drawn = [[[[number(q) for q in ring] for ring in _shapely_rings(part)] for part in _poly_parts(r.polygon)] for r in section.regions]
    rings = [ring for region in drawn for part in region for ring in part]
    X = np.array(xy)
    beside: Dict[int, set] = {}
    for ring in rings:
        for a, v, b in zip(ring[-1:] + ring[:-1], ring, ring[1:] + ring[:1]):
            beside.setdefault(v, set()).add(frozenset((a, b)))
    lines, member = [LinearRing(X[ring]) for ring in rings], [set(ring) for ring in rings]
    r, gap, near = np.hypot(*X.T), section.r_stator_in_mm - section.r_rotor_out_mm, 0.5 * (section.r_stator_in_mm + section.r_rotor_out_mm)
    face, tol, stays = np.zeros(len(X), bool), np.zeros(len(X)), np.ones(len(X), bool)
    for v, (x, y) in enumerate(X):
        two = [tuple(q) for q in beside[v]]
        on_cut = section.n_sectors > 1 and min(abs(y), abs(x * math.sin(a_sec) - y * math.cos(a_sec))) < 1e-5
        if len(two) > 1 or len(two[0]) < 2 or r[v] < 1e-6 or on_cut:
            continue
        a, b = X[two[0][0]], X[two[0][1]]
        turns = abs(math.degrees(math.atan2((x - a[0]) * (b[1] - y) - (y - a[1]) * (b[0] - x), (x - a[0]) * (b[0] - x) + (y - a[1]) * (b[1] - y))))
        if abs(r[v] - near) < 1.5 * gap:
            face[v] = turns < 5.0
        elif np.abs(r[list(two[0])] - r[v]).max() < ON_CIRCLE_MM:
            other = min((q.distance(Point(x, y)) for q, m in zip(lines, member) if v not in m), default=math.inf)
            tol[v], stays[v] = min(2.0 * ROUND_TOL * section.r_stator_out_mm, 0.25 * other), False
    for ring in rings:                                                        # a side that a corner of another part lies on stays, or a sliver would open between the two
        for a, b in zip(ring, ring[1:] + ring[:1]):
            d, w = X[b] - X[a], X - X[a]
            along = w @ d / (d @ d)
            on = (np.abs(w[:, 0] * d[1] - w[:, 1] * d[0]) < JOINED_MM * math.hypot(*d)) & (along > 0.0) & (along < 1.0)
            on[[a, b]] = False
            if on.any():
                face[[a, b]], stays[[a, b]] = False, True
    gone, seen, put = set(), set(), {}
    step = a_sec / edges
    for ring in rings:
        fixed = [i for i, v in enumerate(ring) if not face[v]]
        for i, j in zip(fixed, fixed[1:] + fixed[:1]):
            run = [ring[k % len(ring)] for k in range(i, j + 1 if j > i else j + len(ring) + 1)]
            new = _on_the_face(X[run], step, many) if len(run) > 2 else None
            if new is not None:
                put[run[new[0]], run[new[1]]] = [tuple(q) for q in new[2].tolist()]
                gone |= set(run[new[0] + 1:new[1]])
        fixed = [i for i, v in enumerate(ring) if stays[v]] or [0, int(np.argmax(np.hypot(*(X[ring] - X[ring[0]]).T)))]                 # a circle by itself: any two far apart
        for i, j in zip(fixed, fixed[1:] + [fixed[0] + len(ring)]):
            chain = [ring[k % len(ring)] for k in range(i, j + 1)]
            if len(chain) > 2 and frozenset(chain) not in seen:
                seen.add(frozenset(chain))
                left = set(_longest_sides(X[chain], tol[chain]))
                gone |= {v for k, v in enumerate(chain) if k not in left}
    regions = []
    for q, parts in zip(section.regions, drawn):
        new = []
        for part in parts:
            left = [[v for v in ring if v not in gone] for ring in part]
            if any(len(ring) < 3 for ring in left):
                return section
            left = [[w for u, v in zip(ring, ring[1:] + ring[:1]) for w in [tuple(X[u])] + put.get((u, v), [])] for ring in left]
            new.append(Polygon(left[0], left[1:]))
        whole = new[0] if len(new) == 1 else MultiPolygon(new)
        if not whole.is_valid or abs(whole.area - q.polygon.area) > 2e-3 * q.polygon.area:
            return section
        regions.append(replace(q, polygon=whole))
    lap = lambda of, i, j: of[i].polygon.intersection(of[j].polygon).area                                    # noqa: E731    two parts that touch may share a hair in the drawing
    if any(lap(regions, i, j) > lap(section.regions, i, j) + 1e-6 * min(regions[i].polygon.area, regions[j].polygon.area) for i in range(len(regions)) for j in range(i)
           if regions[i].polygon.intersects(regions[j].polygon)):
        return section
    return replace(section, regions=regions)


# ── one row of triangles in each half of the air gap ──

def _worth(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> float:
    """1 for a triangle with equal sides, towards 0 for a needle, below 0 for one that is turned over."""
    twice = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    return 2.0 * math.sqrt(3.0) * twice / max((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2 + (c[0] - b[0]) ** 2 + (c[1] - b[1]) ** 2 + (a[0] - c[0]) ** 2 + (a[1] - c[1]) ** 2, 1e-300)


def _filled(loop: List[int], X: np.ndarray) -> Optional[List[Tuple[int, int, int]]]:
    """The polygon ``loop`` cut into triangles so that the worst of them is as good as can be; ``None`` where that cannot be done."""
    n = len(loop)
    best, cut = np.full((n, n), -np.inf), np.zeros((n, n), int)
    for i in range(n - 1):
        best[i, i + 1] = np.inf
    for span in range(2, n):
        for i in range(n - span):
            j = i + span
            for m in range(i + 1, j):
                v = min(best[i, m], best[m, j], _worth(X[loop[i]], X[loop[m]], X[loop[j]]))
                if v > best[i, j]:
                    best[i, j], cut[i, j] = v, m
    if not best[0, n - 1] > 1e-6:
        return None
    out, todo = [], [(0, n - 1)]
    while todo:
        i, j = todo.pop()
        if j - i > 1:
            m = int(cut[i, j])
            out.append((loop[i], loop[m], loop[j]))
            todo += [(i, m), (m, j)]
    return out


def one_row(sect: Section2D, ring_mm: float, face_mm: float) -> Tuple[Section2D, int]:
    """``sect`` with one row of triangles between the ring at ``ring_mm`` in the middle of the air gap and the face of the iron at ``face_mm``, and how many points went.

    The mesher puts points of its own into the half gap wherever something near it asks for small triangles, a thin tooth tip or a short edge of the ring.  Every
    such point costs the air gap a row that the field does not need: over the height of half a gap the potential is all but a straight line, and the elements are
    quadratic.  A point goes, and the hole it leaves is filled with the triangles whose worst one is best."""
    X, r = sect.p.T, np.hypot(*sect.p)
    lo, hi = min(ring_mm, face_mm), max(ring_mm, face_mm)
    of_metal = np.zeros(len(X), bool)
    of_metal[np.unique(sect.t[:, sect.tri_region != 0])] = True
    cut = np.zeros(len(X), bool)
    cut[np.concatenate([sect.masters, sect.slaves]).astype(int)] = True
    float_ = (r > lo + 0.02 * (hi - lo)) & (r < hi - 0.02 * (hi - lo)) & ~of_metal & ~cut
    tri: Dict[int, Tuple[int, int, int]] = {i: (int(a), int(b), int(c)) for i, (a, b, c) in enumerate(sect.t.T)}
    region = dict(enumerate(sect.tri_region.tolist()))
    at: Dict[int, set] = {}
    for i, q in tri.items():
        for v in q:
            at.setdefault(v, set()).add(i)
    fresh, went = len(tri), 0

    def swap(old: Any, new: List[Tuple[int, int, int]], what: int) -> None:
        nonlocal fresh
        for i in old:
            for v in tri[i]:
                at[v].discard(i)
            del tri[i], region[i]
        for q in new:
            tri[fresh], region[fresh] = q, what
            for v in q:
                at[v].add(fresh)
            fresh += 1

    for v in np.flatnonzero(float_):
        star, after = sorted(at[v]), {}
        for i in star:
            k = tri[i].index(v)
            after[tri[i][(k + 1) % 3]] = tri[i][(k + 2) % 3]
        loop = [next(iter(after))]
        while len(loop) < len(after) and after.get(loop[-1]) is not None:
            loop.append(after[loop[-1]])
        new = _filled(loop, X) if len(loop) == len(after) and after.get(loop[-1]) == loop[0] else None
        if new:
            swap(star, new, region[star[0]])
            went += 1
    # what was filled hole by hole becomes better where two triangles share the wrong one of their two diagonals
    band = (r > lo - (hi - lo)) & (r < hi + (hi - lo))
    for _ in range(6):
        turned = 0
        edges: Dict[Tuple[int, int], List[int]] = {}
        for i, q in tri.items():
            if region[i] == 0 and band[list(q)].all():
                for a, b in ((q[0], q[1]), (q[1], q[2]), (q[2], q[0])):
                    edges.setdefault((min(a, b), max(a, b)), []).append(i)
        for (a, b), two in edges.items():
            if len(two) != 2 or any(i not in tri for i in two):
                continue
            q = tri[two[0]]
            k = next(k for k in range(3) if q[k] not in (a, b))
            c, a1, b1 = q[k], q[(k + 1) % 3], q[(k + 2) % 3]
            d = next(v for v in tri[two[1]] if v not in (a, b))
            if d in q or not {a1, b1} <= set(tri[two[1]]):
                continue
            now = min(_worth(X[c], X[a1], X[b1]), _worth(X[d], X[b1], X[a1]))
            if min(_worth(X[c], X[a1], X[d]), _worth(X[c], X[d], X[b1])) > now + 1e-6:
                swap(two, [(c, a1, d), (c, d, b1)], 0)
                turned += 1
        if not turned:
            break
    order = sorted(tri)
    t = np.array([tri[i] for i in order], np.int64).T
    used, t = np.unique(t, return_inverse=True)
    back = np.full(len(X), -1)
    back[used] = np.arange(used.size)
    return replace(sect, p=np.ascontiguousarray(sect.p[:, used]), t=np.ascontiguousarray(t.reshape(3, -1)), tri_region=np.array([region[i] for i in order], np.int64),
                   masters=back[sect.masters], slaves=back[sect.slaves]), went


def ring_points(section: MotorSection, n: int) -> np.ndarray:
    """``(2, ...)`` [mm]: the corners of the ring of ``n`` equal chords in the middle of the air gap of one sector; both cuts for a sector, no corner twice for a
    whole machine."""
    a = math.radians(section.sector_deg) * np.arange(n + (1 if section.n_sectors > 1 else 0)) / n
    return section.mid_r_mm * np.stack([np.cos(a), np.sin(a)])


def build_section_mesh_2d(section: MotorSection,
                          r_box_mm: Optional[float] = None,
                          box_factor: float = 4.0,
                          h_gap: float = 0.22,
                          h_solid: float = 0.70,
                          h_far: Optional[float] = None,
                          grade_far: float = 1.0,
                          verbose: bool = False,
                          lines: Sequence[Sequence[Tuple[float, float]]] = (),
                          ring: int = 0, thin: float = 0.0) -> Section2D:
    """Mesh the sector cross-section out to an air disk of radius ``r_box_mm``.

    ``h_gap`` is the element size at the air-gap surfaces, ``h_solid`` inside and
    around the iron/magnets, ``h_far`` in the outer air (default: a sixth of the
    box radius).  Sizes are driven purely by Distance/Threshold fields, so
    growing the box changes only the far field and leaves the near-gap
    discretisation identical — which is what makes the truncation bracket a
    truncation measurement instead of a remesh artefact.

    ``lines``: open polylines [mm] that triangle edges must follow although no
    material changes there (the outline of a coil side).  They must stay inside
    the sector and clear of its cuts.

    ``ring`` = N: the circle in the middle of the air gap is a line of the mesh, N
    equal triangle edges from cut to cut, so that the rotor can be turned by whole
    edges against the stator (:mod:`rotation`).

    ``thin`` > 0: that many triangles across thin iron (:func:`thin_places`).  ``meta["thin"]`` says what came out.

    Runs out of process (see ``motor_ai_sim.simulation.gmsh_worker``).
    """
    from motor_ai_sim.simulation import gmsh_worker

    def build(places: Sequence[Tuple[float, ...]]) -> Section2D:
        return gmsh_worker.call(
            "motor_ai_sim.simulation.static3d.motor_mesh:_build_section_mesh_2d_impl",
            args=(section, r_box_mm, box_factor, h_gap, h_solid, h_far,
                  grade_far, verbose, tuple(tuple((float(x), float(y)) for x, y in q) for q in lines), int(ring)),
            kwargs=dict(thin=places))

    if not thin > 0:
        return build(())
    sect, found = _mesh_with_thin(thin_places(section, h_solid, thin), thin, build)
    sect.meta["thin"] = _thin_report(thin, found)
    return sect


def _build_section_mesh_2d_impl(section: MotorSection,
                          r_box_mm: Optional[float] = None,
                          box_factor: float = 4.0,
                          h_gap: float = 0.22,
                          h_solid: float = 0.70,
                          h_far: Optional[float] = None,
                          grade_far: float = 1.0,
                          verbose: bool = False,
                          lines: Sequence[Sequence[Tuple[float, float]]] = (),
                          ring: int = 0, side: str = "", arcs: int = 16, thin: Sequence[Tuple[float, ...]] = (), grows: float = THIN_GROWS) -> Section2D:
    """Worker-side implementation of ``build_section_mesh_2d``.  ``side`` = "rotor" / "stator": only what lies inside / outside the ring; ``arcs``: the
    fewest pieces of the outer circle; ``thin``: :func:`thin_places`, ``grows``: so many mm away from them the triangles are one mm larger."""
    import gmsh

    r_box = float(r_box_mm if r_box_mm else box_factor * section.r_stator_out_mm)
    h_far = float(h_far if h_far else max(r_box / 6.0, h_solid))
    a_sec = math.radians(section.sector_deg)

    solids = [(r.name, part) for r in section.regions for part in _poly_parts(r.polygon)]
    snap: Dict[Tuple[float, float], Tuple[float, float]] = {}
    if section.n_sectors > 1:
        snap = cut_vertex_snap([ring for _nm, pl in solids for ring in _shapely_rings(pl)], a_sec)
        if snap:
            log.info("static3d section: %d cut vertex(es) moved onto their partner on the other cut (weld shift <= %.2f mm)", len(snap), CUT_SNAP_TOL_MM)

    with _GMSH_LOCK:
        t0 = time.perf_counter()
        try:
            gmsh.initialize([], interruptible=False)
        except TypeError:
            gmsh.initialize()
        try:
            gmsh.option.setNumber("General.Terminal", 1 if verbose else 0)
            gmsh.option.setNumber("Geometry.Tolerance", 1e-6)
            gmsh.option.setNumber("Geometry.ToleranceBoolean", JOINED_MM)
            gmsh.model.add("static3d_section")
            occ = gmsh.model.occ

            ptcache: Dict[Tuple[float, float], int] = {}

            def _pt(x, y):
                x, y = snap.get((round(x, 7), round(y, 7)), (x, y))
                k = (round(x, 7), round(y, 7))
                tag = ptcache.get(k)
                if tag is None:
                    tag = occ.addPoint(float(x), float(y), 0.0)
                    ptcache[k] = tag
                return tag

            def _loop(coords):
                pts = [_pt(*c) for c in coords]
                lines = []
                for i in range(len(pts)):
                    a, b = pts[i], pts[(i + 1) % len(pts)]
                    if a != b:
                        lines.append(occ.addLine(a, b))
                return occ.addCurveLoop(lines)

            def _surface(poly):
                rings = _shapely_rings(poly)
                return occ.addPlaneSurface([_loop(r) for r in rings])

            # ---- the air disk sector (the "box") --------------------------
            # The arc is discretised to the FAR element size, not finely: every
            # polygon segment forces at least one element, so a 1 deg arc would
            # pin ~360 elements onto a boundary where nothing happens.
            n_arc = max(arcs, int(math.ceil(a_sec * r_box / h_far)))
            arc = [(0.0, 0.0)] if section.n_sectors > 1 else []
            if side:
                circle = [(float(x), float(y)) for x, y in ring_points(section, ring).T]
                arc = arc + circle if side == "rotor" else circle[::-1]
            for i in range(n_arc + 1 if side != "rotor" else 0):
                th = a_sec * i / n_arc
                arc.append((r_box * math.cos(th), r_box * math.sin(th)))
            if section.n_sectors > 1:
                arc = arc[:-1] if abs(arc[-1][0]) < 1e-9 and abs(arc[-1][1]) < 1e-9 else arc

            box_s = occ.addPlaneSurface([_loop(arc)])
            tool_tags = [_surface(pl) for _nm, pl in solids]
            seams = [occ.addLine(_pt(*a), _pt(*b)) for q in lines for a, b in zip(q[:-1], q[1:])]
            if ring and not side:
                circle = [_pt(*q) for q in ring_points(section, ring).T]
                seams += [occ.addLine(a, b) for a, b in zip(circle, circle[1:] + ([] if section.n_sectors > 1 else circle[:1]))]
            occ.fragment([(2, box_s)], [(2, t) for t in tool_tags] + [(1, c) for c in seams])
            occ.synchronize()

            # Region membership is decided by the GEOMETRY, not by the fragment's
            # output map — see _classify_triangles.  Measured reason: on the FULL
            # ring OCC handed the first tool (the slotted stator) a map listing
            # all 19 solid faces, so the stator "claimed" every magnet.  The
            # sector build is clean, and the integrity checks below make sure a
            # future one that is not fails loudly instead of quietly.
            solid_curves = _curves_on_solid_boundaries(gmsh, section, r_box)
            if side:                                          # where one piece ends and the next begins there is nothing to resolve
                ends = [(0.0, 1.0), (math.sin(a_sec), math.cos(a_sec))]
                mid = {c: gmsh.model.occ.getCenterOfMass(1, c)[:2] for c in solid_curves}
                solid_curves = [c for c in solid_curves if min(abs(mid[c][0] * u - mid[c][1] * v) for u, v in ends) > 1e-6]
            # gap curves: everything whose centre of mass sits within the gap band
            r_lo = section.r_rotor_out_mm - 0.05
            r_hi = section.r_stator_in_mm + 0.05
            gap_curves = []
            for c in solid_curves:
                try:
                    cm = gmsh.model.occ.getCenterOfMass(1, c)
                except Exception:
                    continue
                rc = math.hypot(cm[0], cm[1])
                if r_lo <= rc <= r_hi:
                    gap_curves.append(c)
            if not gap_curves:
                gap_curves = solid_curves

            f = gmsh.model.mesh.field
            f.add("Distance", 1)
            f.setNumbers(1, "CurvesList", [float(c) for c in solid_curves])
            f.setNumber(1, "Sampling", 200)
            f.add("Threshold", 2)
            f.setNumber(2, "InField", 1)
            f.setNumber(2, "SizeMin", h_solid)
            f.setNumber(2, "SizeMax", h_far)
            f.setNumber(2, "DistMin", grade_far)
            f.setNumber(2, "DistMax", max(2.0 * grade_far, 0.30 * r_box))

            f.add("Distance", 3)
            f.setNumbers(3, "CurvesList", [float(c) for c in gap_curves])
            f.setNumber(3, "Sampling", 400)
            f.add("Threshold", 4)
            f.setNumber(4, "InField", 3)
            # NOTE SizeMax here is h_far, NOT h_solid: this field is combined
            # with field 2 through a MIN, so a cap of h_solid would cap the
            # COMBINED size at h_solid and the far air would never coarsen — a
            # silent 4x element count with nothing to show for it.
            f.setNumber(4, "SizeMin", h_gap)
            f.setNumber(4, "SizeMax", h_far)
            f.setNumber(4, "DistMin", 0.30)
            f.setNumber(4, "DistMax", max(2.5, 6.0 * h_solid))

            use = [2.0, 4.0]
            # both sides of a cut see the same thin places; one pair of fields for every size, in steps of a quarter
            near = [q for q in thin if a_sec > math.pi / 2 or -0.5 * a_sec < math.atan2(q[1], q[0]) < 1.5 * a_sec]
            kind = [math.floor(math.log(q[2]) / math.log(1.25)) for q in near]
            for j in sorted(set(kind)):
                on = [q for q, w in zip(near, kind) if w == j]
                own = [float(occ.addPoint(q[0], q[1], 0.0)) for q in on]
                occ.synchronize()
                k, size, reach = 2 * len(use) + 6, 1.25 ** j, 0.6 * max(q[3] for q in on)
                f.add("Distance", k)
                f.setNumbers(k, "PointsList", own)
                f.add("Threshold", k + 1)
                f.setNumber(k + 1, "InField", k)
                f.setNumber(k + 1, "SizeMin", size)
                f.setNumber(k + 1, "SizeMax", h_far)
                f.setNumber(k + 1, "DistMin", reach)
                f.setNumber(k + 1, "DistMax", reach + grows * (h_far - size))
                use.append(float(k + 1))
            f.add("Min", 5)
            f.setNumbers(5, "FieldsList", use)
            f.setAsBackgroundMesh(5)
            gmsh.option.setNumber("Mesh.MeshSizeExtendFromBoundary", 0)
            gmsh.option.setNumber("Mesh.MeshSizeFromPoints", 0)
            gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 0)
            gmsh.option.setNumber("Mesh.MeshSizeMin", 0.25 * h_gap)
            gmsh.option.setNumber("Mesh.MeshSizeMax", h_far)
            gmsh.option.setNumber("Mesh.Algorithm", 6)

            if ring:                                          # one element per piece of the ring, whatever the size field wants there
                r_ring = section.mid_r_mm * math.cos(a_sec / (2.0 * ring))
                for (_d, c) in gmsh.model.getEntities(1):
                    cm = gmsh.model.occ.getCenterOfMass(1, c)
                    if abs(math.hypot(cm[0], cm[1]) - r_ring) < 1e-5 and abs(gmsh.model.occ.getMass(1, c) - 2.0 * section.mid_r_mm * math.sin(a_sec / (2.0 * ring))) < 1e-5:
                        gmsh.model.mesh.setTransfiniteCurve(c, 2)

            # ---- rotational periodicity on the two radial cuts ------------
            n_per = 0
            if section.n_sectors > 1:
                n_per = _set_curve_periodicity(gmsh, a_sec, r_box)

            gmsh.model.mesh.generate(2)
            sect = _extract_section(gmsh, section, a_sec, r_box)
            sect.r_box_mm = r_box
            sect.meta = dict(h_gap=h_gap, h_solid=h_solid, h_far=h_far,
                             r_box_mm=r_box, n_periodic_curves=n_per,
                             n_sectors=int(section.n_sectors),
                             sector_deg=float(section.sector_deg), ring=int(ring),
                             mesh_time_s=time.perf_counter() - t0)
        finally:
            try:
                gmsh.finalize()
            except Exception:
                pass
    return sect


#: The thickness of what the copies of one piece and the machine they stand for may not share, as a part of the outer radius.  The circles are polygons whose
#: corners do not repeat with the coils and the poles: 0.2e-4 ... 2.4e-4 on the machines of the catalogue, measured.
PIECE_TOL = 4e-4


def equal_pieces(section: MotorSection) -> Tuple[int, int]:
    """How many equal pieces the rotor and the stator of the sector can be made of: poles, and coils (every second tooth is wound, so two slots are one piece).
    A stator whose sector does not hold a whole number of coils is one piece."""
    coils, odd = divmod(section.num_slots, 2)
    return section.num_poles // section.n_sectors, 1 if odd or coils % section.n_sectors else coils // section.n_sectors


def one_piece(section: MotorSection, side: str) -> MotorSection:
    """One pole of the rotor or one coil pitch of the stator, from the cut at 0 on, as a section of its own (geometry only).  The whole side of the sector
    where its poles or its coils are not alike."""
    kinds = {"stator": "iron", "rotor": "iron", "shaft": "shaft"}
    for n in (equal_pieces(section)[side == "stator"], 1):
        cut = _clip_to_sector(section.polys_full, section.n_sectors * n)
        parts = [(k, cut.get(k)) for k in (("stator",) if side == "stator" else ("rotor", "shaft"))]
        parts += [] if side == "stator" else [(f"magnet_{j}", mp) for j, (mp, _pol) in enumerate(cut.get("magnets", []))]
        piece = replace(section, n_sectors=section.n_sectors * n, sector_deg=section.sector_deg / n, polys_full=None,
                        regions=[RegionSpec(name=k, polygon=q, kind=kinds.get(k, "magnet")) for k, q in parts if q is not None and not q.is_empty and q.area > 1e-9])
        if n == 1 or _makes_up(section, piece, n):
            break
    return piece


def _makes_up(section: MotorSection, piece: MotorSection, n: int) -> bool:
    """Whether ``n`` copies of ``piece`` are the machine."""
    from shapely.affinity import rotate
    from shapely.ops import unary_union
    part = lambda q: q.name.split("_")[0]                                               # all magnets together: a cut may go through one
    for name in {part(r) for r in piece.regions}:
        own = unary_union([rotate(r.polygon, k * piece.sector_deg, origin=(0.0, 0.0)) for r in piece.regions if part(r) == name for k in range(n)])
        there = unary_union([r.polygon for r in section.regions if part(r) == name])
        if not own.symmetric_difference(there).buffer(-0.5 * PIECE_TOL * section.r_stator_out_mm).is_empty:
            return False
    return True


def _go_round(cell: Section2D, n: int, closed: bool) -> Tuple[np.ndarray, np.ndarray]:
    """``(points, triangles)`` of ``cell`` repeated ``n`` times: triangle ``i`` of copy ``k`` is number ``k * n_tri + i``, its corners in the same order."""
    a = math.radians(cell.meta["sector_deg"])
    N = cell.p.shape[1]
    own = np.arange(n * N).reshape(n, N)
    for k in range(n if closed else n - 1):
        own[k, cell.slaves] = own[(k + 1) % n, cell.masters]                      # the far cut of a copy is the near cut of the next one
    own[:, np.hypot(cell.p[0], cell.p[1]) < 1e-6] = own[0, np.hypot(cell.p[0], cell.p[1]) < 1e-6]
    c, s = np.cos(a * np.arange(n)), np.sin(a * np.arange(n))
    x = np.stack([c[:, None] * cell.p[0] - s[:, None] * cell.p[1], s[:, None] * cell.p[0] + c[:, None] * cell.p[1]]).reshape(2, -1)
    ids, t = np.unique(own[:, cell.t].transpose(1, 0, 2).reshape(3, -1), return_inverse=True)
    return x[:, ids], t.reshape(3, -1)


def _regions_round(section: MotorSection, piece: MotorSection, cell: Section2D, n: int) -> Tuple[np.ndarray, Dict[str, int]]:
    """The region of every triangle of the copies, in the numbers :func:`_classify_triangles` gives the section: that of its original, a magnet by the place
    it has turned to.  Not from the triangle's own place: the circles of a copy run beside those of the section by less than a thin triangle."""
    from shapely.affinity import rotate
    names = {"air": 0, **{r.name: k for k, r in enumerate(section.regions, 1)}}
    out = np.zeros((n, len(cell.names)), np.int64)
    for r in piece.regions:
        for k in range(n):
            spot = rotate(r.polygon, k * piece.sector_deg, origin=(0.0, 0.0)).representative_point()
            out[k, cell.names[r.name]] = names[r.name] if r.kind != "magnet" else next(names[q.name] for q in section.regions if q.polygon.contains(spot))
    return out[:, cell.tri_region].ravel(), names


def build_repeated_mesh_2d(section: MotorSection, ring: int, *, box_factor: float, h_gap: float, h_solid: float, h_far: float, grade_far: float = 1.0,
                           lines: Sequence[Sequence[Tuple[float, float]]] = (), thin: float = 0.0) -> Section2D:
    """The cross-section out of equal pieces: one pole of the rotor and one coil pitch of the stator are meshed, each up to the ring of ``ring`` equal edges in
    the middle of the air gap, and repeated round the sector.

    Every pole then has the same triangles at the same places, and so has every coil.  What the solver carries from one pole to the next (the state of the
    magnets, the history of the steel from one sixth of a period) goes from a triangle to its own image, nothing is looked up nearby; and no pole differs from
    another because of its mesh.  ``lines`` as in :func:`build_section_mesh_2d`, for the piece of the stator alone (:func:`one_piece`), and ``thin``.

    The circles of the pieces get their corners where the mesh wants them (:func:`fair_circles`), and unless ``h_gap`` asks for more than one row in half the air gap there
    is one (:func:`one_row`): two layers of triangles between the rotor and the stator, the ring between them."""
    from motor_ai_sim.simulation import gmsh_worker
    t0 = time.perf_counter()
    r_box = float(box_factor * section.r_stator_out_mm)
    a_sec = math.radians(section.sector_deg)
    edge = a_sec * section.mid_r_mm / ring
    many = face_edge(edge, min(0.5 * (section.r_stator_in_mm - section.r_rotor_out_mm), h_gap))
    h_face = max(h_gap, 1.05 * many * edge)                                          # the edges that the faces are drawn with are not cut again
    p, t, tri_region, meta, found = [], [], [], {}, []
    for side, own in (("rotor", ()), ("stator", tuple(tuple((float(x), float(y)) for x, y in q) for q in lines))):
        piece = one_piece(section, side)
        n = piece.n_sectors // section.n_sectors
        if ring % n:
            raise ValueError("a ring of %d edges cannot be shared by %d pieces of the %s" % (ring, n, side))
        piece = fair_circles(piece, ring // n, many)

        def build(places: Sequence[Tuple[float, ...]]) -> Section2D:
            return gmsh_worker.call("motor_ai_sim.simulation.static3d.motor_mesh:_build_section_mesh_2d_impl",
                                    args=(piece, r_box, box_factor, h_face, h_solid, h_far, grade_far, False, own, ring // n, side, -(-16 // n)), kwargs=dict(thin=places, grows=THIN_GROWS_PIECES))

        cell, seen = _mesh_with_thin(thin_places(section, h_solid, thin, side), thin, build) if thin > 0 else (build(()), [])
        found += seen
        face = section.r_rotor_out_mm if side == "rotor" else section.r_stator_in_mm
        if abs(section.mid_r_mm - face) < 1.5 * h_gap:
            cell, _went = one_row(cell, section.mid_r_mm, face)
        x, y = _go_round(cell, n, section.n_sectors == 1)
        meta[side] = (sum(q.shape[1] for q in t), cell.n_tri, n)
        named, names = _regions_round(section, piece, cell, n)
        tri_region.append(named)
        t.append(y + sum(q.shape[1] for q in p))
        p.append(x)
    n_rotor = p[0].shape[1]
    p, t = np.hstack(p), np.hstack(t)
    # the two sides meet on the ring
    want = ring_points(section, ring)
    on = np.flatnonzero(np.abs(np.hypot(p[0], p[1]) - section.mid_r_mm) < 1e-6 * section.mid_r_mm)
    d = np.hypot(p[0, on][:, None] - want[0], p[1, on][:, None] - want[1])
    at = np.argmin(d, axis=1)
    inner, outer = on < n_rotor, on >= n_rotor
    if d.min(1).max() > 1e-6 * section.mid_r_mm or any(np.unique(at[m]).size != want.shape[1] or m.sum() != want.shape[1] for m in (inner, outer)):
        raise RuntimeError("the two sides of the ring in the air gap do not meet: %d and %d points for %d" % (inner.sum(), outer.sum(), want.shape[1]))
    twin = np.arange(p.shape[1])
    twin[on[outer][np.argsort(at[outer])]] = on[inner][np.argsort(at[inner])]
    ids, t = np.unique(twin[t], return_inverse=True)
    p, t = np.ascontiguousarray(p[:, ids]), np.ascontiguousarray(t.reshape(3, -1))
    tri_region = np.concatenate(tri_region)
    for r in section.regions:                                                    # every piece was held against its own polygon already, closely
        check_region_area(r.name, _tri_area(p, t[:, tri_region == names[r.name]]), r.area_mm2, 0.01)
    masters, slaves = (np.empty(0, dtype=np.int64),) * 2 if section.n_sectors == 1 else _pair_cut_nodes(p, a_sec)
    return Section2D(p=p, t=t, tri_region=tri_region, names=names, masters=masters, slaves=slaves, r_box_mm=r_box,
                     meta=dict(h_gap=h_gap, h_solid=h_solid, h_far=h_far, r_box_mm=r_box, n_sectors=int(section.n_sectors), sector_deg=float(section.sector_deg),
                               ring=int(ring), pieces=meta, mesh_time_s=time.perf_counter() - t0, **({"thin": _thin_report(thin, found)} if thin > 0 else {})))


def _set_curve_periodicity(gmsh, a_sec: float, r_box: float) -> int:
    """``setPeriodic`` every curve on the theta = 0 cut onto its partner on the
    theta = a_sec cut, so the two lines get IDENTICAL 1D meshes."""
    ca, sa = math.cos(a_sec), math.sin(a_sec)
    aff = [ca, -sa, 0.0, 0.0,
           sa, ca, 0.0, 0.0,
           0.0, 0.0, 1.0, 0.0,
           0.0, 0.0, 0.0, 1.0]

    masters: List[Tuple[float, int]] = []
    slaves: List[Tuple[float, int]] = []
    for (d, c) in gmsh.model.getEntities(1):
        cm = gmsh.model.occ.getCenterOfMass(1, c)
        x, y = cm[0], cm[1]
        r = math.hypot(x, y)
        if r < 1e-9 or r > r_box * 1.001:
            continue
        if abs(y) < 1e-6 and x > 0:
            masters.append((r, c))
        elif abs(x * sa - y * ca) < 1e-6 and (x * ca + y * sa) > 0:
            slaves.append((r, c))
    masters.sort()
    slaves.sort()
    if len(masters) != len(slaves):
        raise RuntimeError(
            f"sector cut curves do not correspond: {len(masters)} on theta=0 vs "
            f"{len(slaves)} on theta={math.degrees(a_sec):.1f} deg — the "
            "cross-section is not periodic at this angle")
    n = 0
    for (r1, cm_), (r2, cs) in zip(masters, slaves):
        # Deliberately tight.  A 0.8 um mismatch here was NOT round-off: it was
        # the two cut lines genuinely being split at different points, and
        # loosening the bound to accept it only moved the failure downstream to
        # the node pairing, with a worse message.
        if abs(r1 - r2) > 1e-4:
            raise RuntimeError(
                f"sector cut curve radii mismatch: {r1:.6f} vs {r2:.6f} mm")
        gmsh.model.mesh.setPeriodic(1, [cs], [cm_], aff)
        n += 1
    return n


def _curves_on_solid_boundaries(gmsh, section: MotorSection, r_box: float,
                                tol: float = 2e-4) -> List[int]:
    """Curve tags lying on a material interface, found geometrically.

    Same reason as the triangle classification: the fragment's own bookkeeping
    is not trustworthy on this cross-section, and the size field must key on the
    interfaces themselves.  Curves inside a solid (the sector cut, for instance)
    are correctly excluded — refining those buys nothing.
    """
    from shapely.geometry import Point
    from shapely.ops import unary_union

    bnd = unary_union([r.polygon.boundary for r in section.regions])
    out: List[int] = []
    for (d, c) in gmsh.model.getEntities(1):
        try:
            cm = gmsh.model.occ.getCenterOfMass(1, c)
        except Exception:
            continue
        if math.hypot(cm[0], cm[1]) > 0.999 * r_box:
            continue
        if bnd.distance(Point(cm[0], cm[1])) < tol:
            out.append(int(c))
    if not out:
        raise RuntimeError("no material-interface curves found — the fragment "
                           "did not produce the cross-section's interfaces")
    return sorted(set(out))


#: Points closer together than this [mm] are one point for the boolean.
JOINED_MM = 1e-3

#: What a region's meshed area may differ from its polygon's, as a part of that polygon.  Measured: 1e-15 on the public
#: 24-slot example at 30, 100 and 500 mm; 3e-10 with every corner of the 500 mm stator rounded in steps of 0.002 mm; at most
#: 1.2e-5 over 324 machines of 12 to 500 mm, on a 500 mm stator whose border has points closer together than JOINED_MM.  A
#: face that is really lost or counted twice is a hundred times more: one rounded corner of a magnet is 1e-3 of the magnet
#: and 2e-4 of a stator of the same machine.  The narrow rim of a large rotor is small beside the length of its border: there
#: 3.2e-5 was the end of one long edge moved to the point beside it, so that much of its longest edge is let pass as well.
REGION_AREA_TOL = 3e-5


def check_region_area(name: str, meshed_mm2: float, polygon_mm2: float, tol: float = REGION_AREA_TOL, edge_mm: float = 0.0) -> None:
    """Refuse a cross-section whose meshed region is not the polygon it was made from; ``edge_mm``: the longest edge of the polygon."""
    if abs(meshed_mm2 - polygon_mm2) > max(tol * max(polygon_mm2, 1.0), 0.5 * JOINED_MM * edge_mm):
        raise RuntimeError(
            f"region {name!r} meshed at {meshed_mm2:.6f} mm^2 but its polygon is "
            f"{polygon_mm2:.6f} mm^2 — the cross-section boolean lost or "
            "duplicated geometry")


def _longest_edge(poly) -> float:
    return max(float(np.hypot(*(np.roll(q, -1, axis=0) - q).T).max()) for part in _poly_parts(poly) for q in map(np.array, _shapely_rings(part)))


def _extract_section(gmsh, section: MotorSection,
                     a_sec: float, r_box: float) -> Section2D:
    node_tags, node_coords, _ = gmsh.model.mesh.getNodes()
    node_tags = np.asarray(node_tags, dtype=np.int64)
    xyz = np.asarray(node_coords, dtype=float).reshape(-1, 3).T
    lut = np.zeros(int(node_tags.max()) + 1, dtype=np.int64)
    lut[node_tags] = np.arange(node_tags.size, dtype=np.int64)

    # every triangle in the model, exactly once
    etypes, _, enodes = gmsh.model.mesh.getElements(2)
    t_all = []
    for k, et in enumerate(etypes):
        if int(et) != 2:                          # 2 = 3-node triangle
            continue
        t_all.append(lut[np.asarray(enodes[k], dtype=np.int64)].reshape(-1, 3).T)
    if not t_all:
        raise RuntimeError("gmsh produced no triangles for the cross-section")
    t = np.hstack(t_all)
    if np.unique(np.sort(t, axis=0), axis=1).shape[1] != t.shape[1]:
        raise RuntimeError("duplicated triangles in the cross-section mesh")

    tri_region, names = _classify_triangles(xyz[:2], t, section)

    # Hard integrity gate: every region's MESHED area must equal its polygon's.
    # A boolean that quietly duplicated or dropped a face shows up here and
    # nowhere else until the field is already wrong.
    for r in section.regions:
        check_region_area(r.name, _tri_area(xyz[:2], t[:, tri_region == names[r.name]]), r.area_mm2, edge_mm=_longest_edge(r.polygon))

    used = np.unique(t)
    remap = -np.ones(xyz.shape[1], dtype=np.int64)
    remap[used] = np.arange(used.size, dtype=np.int64)
    p = xyz[:2, used]
    t = remap[t]

    # positive orientation
    a = p[:, t[0]]
    e1 = p[:, t[1]] - a
    e2 = p[:, t[2]] - a
    det = e1[0] * e2[1] - e1[1] * e2[0]
    flip = det < 0
    if flip.any():
        t[1, flip], t[2, flip] = t[2, flip].copy(), t[1, flip].copy()

    if a_sec >= 2.0 * math.pi - 1e-9:
        # full ring: there is no cut, and "theta = 0" and "theta = 2 pi" are the
        # SAME half-line, so pairing would couple every node to itself
        masters = slaves = np.empty(0, dtype=np.int64)
    else:
        masters, slaves = _pair_cut_nodes(p, a_sec)
    return Section2D(p=np.ascontiguousarray(p), t=np.ascontiguousarray(t),
                     tri_region=tri_region, names=names,
                     masters=masters, slaves=slaves, r_box_mm=r_box)


def mirror_to_full_ring(sect: Section2D, full: MotorSection) -> Section2D:
    """A FULL-RING cross-section mesh, by rotating the sector mesh around and
    welding the seams.

    The direct 360 deg OCC build does not work on this cross-section: the
    fragment comes back with overlapping duplicate faces (measured: 22 faces
    totalling 4165 mm^2 where the disk is 3406 mm^2, the rotor at 178.7 mm^2
    against its polygon's 92.7).  That is the SAME failure the 2D pipeline
    documents in ``mesher._stitch_full_half`` — "the direct closed-360 OCC build
    double-meshes / mis-classifies (dead field)" — and it takes the same way out.

    The weld needs no search: the sector's own master/slave node pairing already
    says which node of copy k is which node of copy k-1.

    This exists for VALIDATION.  The full ring solved on it carries no
    periodicity constraint at all, so comparing it against the sector solve tests
    the anti-periodic sign, the dof elimination and the claim that the magnet
    pattern really is anti-periodic.  What it cannot test is mesh bias, since the
    two meshes are the same mesh.
    """
    if sect.masters.size == 0:
        raise ValueError("mirroring needs a sector mesh with a paired cut")
    if full.n_sectors != 1:
        raise ValueError("the target section must be the full ring")
    deg = float(sect.meta.get("sector_deg") or 0.0)
    if deg <= 0.0:
        raise ValueError("the sector mesh does not say its angle (meta['sector_deg'])")
    n_sec = int(round(360.0 / deg))
    a = 2.0 * math.pi / n_sec

    n = sect.p.shape[1]
    copies = []
    for k in range(n_sec):
        c, s_ = math.cos(k * a), math.sin(k * a)
        copies.append(np.vstack([c * sect.p[0] - s_ * sect.p[1],
                                 s_ * sect.p[0] + c * sect.p[1]]))
    p = np.hstack(copies)
    t = np.hstack([sect.t + k * n for k in range(n_sec)])

    # Copy k's theta=0 line is copy k-1's theta=a line, all the way round.
    remap = np.arange(n_sec * n, dtype=np.int64)
    for k in range(1, n_sec):
        remap[k * n + sect.masters] = remap[(k - 1) * n + sect.slaves]
    remap[(n_sec - 1) * n + sect.slaves] = remap[sect.masters]
    t = remap[t]
    used = np.unique(t)
    back = -np.ones(n_sec * n, dtype=np.int64)
    back[used] = np.arange(used.size, dtype=np.int64)
    p = p[:, used]
    t = back[t]

    # A ROTATION-EQUIVARIANT split key for the extrusion.
    #
    # ``extrude_section`` picks each prism's three tets by ordering the base
    # triangle's nodes by a key, so two triangles that are rotations of each
    # other are split the same way only if their keys are.  Plain node ids are
    # not: on the ring, copy k's nodes are numbered after copy k-1's, so a
    # triangle and its 180 deg twin get opposite diagonals and the discrete
    # operator stops being rotation-symmetric even though the mesh is.  Measured
    # on the coarse validation ring, that alone breaks the anti-periodicity of
    # the solved field by 1.6 % with isotropic iron and 5.7 % with laminated
    # iron (an anisotropic mu weights the two diagonals differently) — i.e. the
    # sharpest test in this suite was measuring its own mesh.
    #
    # Giving every copy of a node the SAME key removes it, exactly as the
    # sector's own master/slave trick does inside a wedge.
    base_key = np.arange(n, dtype=np.int64)
    if sect.slaves.size:
        base_key[sect.slaves] = base_key[sect.masters]
    rot_key = np.tile(base_key, n_sec)[used]

    tri_region, names = _classify_triangles(p, t, full)
    a = p[:, t[0]]
    e1 = p[:, t[1]] - a
    e2 = p[:, t[2]] - a
    flip = (e1[0] * e2[1] - e1[1] * e2[0]) < 0
    if flip.any():
        t[1, flip], t[2, flip] = t[2, flip].copy(), t[1, flip].copy()
    return Section2D(p=np.ascontiguousarray(p), t=np.ascontiguousarray(t),
                     tri_region=tri_region, names=names,
                     masters=np.empty(0, dtype=np.int64),
                     slaves=np.empty(0, dtype=np.int64),
                     r_box_mm=sect.r_box_mm,
                     meta=dict(sect.meta, n_sectors=1,
                               mirrored_from_sector=n_sec,
                               rot_key=rot_key))


def _tri_area(p2: np.ndarray, t: np.ndarray) -> float:
    if t.shape[1] == 0:
        return 0.0
    a = p2[:, t[0]]
    e1 = p2[:, t[1]] - a
    e2 = p2[:, t[2]] - a
    return float(np.abs(e1[0] * e2[1] - e1[1] * e2[0]).sum() / 2.0)


def _classify_triangles(p2: np.ndarray, t: np.ndarray, section: MotorSection
                        ) -> Tuple[np.ndarray, Dict[str, int]]:
    """Region id per triangle, from its centroid, with 'air' as region 0.

    A triangle straddling two materials would make this ambiguous, which is
    exactly why the mesh is built conformal to every polygon boundary; if the
    total area assigned to a region ever disagrees with the polygon's area the
    ambiguity is real and the test suite catches it.
    """
    import shapely
    from shapely import STRtree
    from shapely.geometry import Point

    names: Dict[str, int] = {"air": 0}
    polys, ids = [], []
    for r in section.regions:
        rid = len(names)
        names[r.name] = rid
        for part in _poly_parts(r.polygon):
            polys.append(part)
            ids.append(rid)

    c = p2[:, t].mean(axis=1)                     # (2, ntri)
    reg = np.zeros(t.shape[1], dtype=np.int64)
    pts = shapely.points(c[0], c[1])
    tree = STRtree(polys)
    # NOTE "within", not "contains": shapely's STRtree evaluates
    # predicate(input_geometry, tree_geometry), so the point must be WITHIN the
    # indexed polygon.  Getting this backwards returns zero hits and puts the
    # whole machine in the air region.
    hits = tree.query(pts, predicate="within")    # (2, nhit): [pt_idx, poly_idx]
    if hits.size:
        reg[hits[0]] = np.asarray(ids, dtype=np.int64)[hits[1]]
    return reg, names


def _pair_cut_nodes(p: np.ndarray, a_sec: float, tol: float = 1e-5
                    ) -> Tuple[np.ndarray, np.ndarray]:
    """Node ids on theta=0 paired with node ids on theta=a_sec, by radius.

    ``setPeriodic`` guarantees the radii match to round-off; anything worse is a
    silent loss of the symmetry the whole sector model rests on, so it raises.
    """
    x, y = p[0], p[1]
    r = np.hypot(x, y)
    ca, sa = math.cos(a_sec), math.sin(a_sec)
    m = np.flatnonzero((np.abs(y) < tol) & (x > tol))
    s = np.flatnonzero((np.abs(x * sa - y * ca) < tol) & ((x * ca + y * sa) > tol))
    if m.size == 0 and s.size == 0:
        return m, s
    m = m[np.argsort(r[m])]
    s = s[np.argsort(r[s])]
    if m.size != s.size:
        raise RuntimeError(f"cut lines carry {m.size} vs {s.size} nodes — "
                           "periodic meshing did not take")
    dr = float(np.max(np.abs(r[m] - r[s]))) if m.size else 0.0
    if dr > 1e-6:
        raise RuntimeError(f"cut node radii differ by {dr:.3e} mm — "
                           "periodic meshing did not take")
    return m, s


# --------------------------------------------------------------------------
# axial layers
# --------------------------------------------------------------------------

def physical_stack_levels(stack_half_mm: float, h_end: float, h_max: float,
                          n_min: int = 4, growth: float = 1.5) -> np.ndarray:
    """Stack z levels from the PHYSICAL axial scales.

    The layer at the end face is ``h_end`` (the fringing there lives on the
    air-gap scale), layers grow by ``growth`` toward the mid-plane and never
    exceed ``h_max`` (a fraction of the pole pitch, the scale the gap field
    varies on).  A fixed count with a power grading gave the Ø12 x 40 mm an
    11.6 mm first layer against a 2.1 mm pole pitch, and a spurious 2 % rise of
    B1 inside that one element (k_flux_self 1.007, 2026-09-28).
    Returns levels 0 .. stack_half_mm ascending; at least ``n_min`` layers.
    """
    L = float(stack_half_mm)
    h_end = min(float(h_end), L)
    h_max = max(float(h_max), h_end)
    steps, tot, h = [], 0.0, h_end
    while tot + h < L - 1e-9:
        steps.append(h)
        tot += h
        h = min(h * growth, h_max)
    rest = L - tot
    if steps and rest < 0.5 * steps[-1]:
        steps[-1] += rest                      # no sliver next to mid-plane
    else:
        steps.append(rest)
    while len(steps) < int(n_min):             # split the thickest
        i = int(np.argmax(steps))
        steps[i:i + 1] = [steps[i] / 2.0, steps[i] / 2.0]
    # steps run end -> mid; levels run mid -> end
    lv = L - np.concatenate([[0.0], np.cumsum(steps)])
    lv = np.sort(np.clip(lv, 0.0, L))
    lv[0] = 0.0
    return lv


def axial_levels(stack_half_mm: float, z_box_mm: float,
                 n_stack: int = 8, n_cap: int = 12,
                 end_bias: float = 3.0,
                 h_ew_mm: Optional[float] = None,
                 n_ew: int = 4,
                 h_axial_end: Optional[float] = None,
                 h_axial_max: Optional[float] = None) -> np.ndarray:
    """z levels from 0 (mirror plane) to ``z_box_mm``, with a node EXACTLY on
    ``stack_half_mm``.

    ``end_bias`` is the power in that tightening; 1.0 gives EQUAL layers (a
    plain extrusion of the 2-D cross-section, which is what the eye expects and
    what the viewer draws).  The default 3.0 is a strong grading and its cost
    grows as the layer count falls: on the 12 mm machine the inside layers come
    out 2.00/1.49/1.07/0.71/0.43/0.22/0.08/0.01 mm at n_stack=8 (169x between
    thickest and thinnest, and a final 0.01 mm sliver against ~0.35-1.2 mm
    in-plane elements) and 4.22/1.56/0.22 mm at n_stack=3.  Grading toward the
    end face is right — that is where the axial gradient is — but a sliver is
    not resolution, and the aspect ratio it creates is a suspect in the 0.32 %
    axial sensitivity Stage C measured.

    Inside the stack the spacing tightens toward the end face (that is where the
    axial gradient lives); outside it grows geometrically to the truncation
    radius (that is where nothing happens and dofs are wasted).

    ``h_ew_mm`` adds a resolved END-WINDING BAND immediately above the stack,
    from ``stack_half_mm`` to ``stack_half_mm + h_ew_mm``, in ``n_ew`` layers,
    with a node exactly on the far edge.  Under load that band is where the
    tangential end-turn current lives (``winding3d``); leaving it to the
    geometric cap would put the entire end winding inside one or two elements
    whose height is comparable to the whole bundle, and the end-winding leakage
    the 3D model exists to see would be a discretisation of nothing.  Omitted
    (``None``) the levels are exactly the Stage A ones, bit for bit.
    """
    if h_axial_end and h_axial_max:
        inside = physical_stack_levels(stack_half_mm, float(h_axial_end),
                                       float(h_axial_max), int(n_stack))
    else:
        s = np.linspace(0.0, 1.0, int(n_stack) + 1)
        inside = stack_half_mm * (1.0 - (1.0 - s) ** end_bias)
    inside[-1] = stack_half_mm
    if h_ew_mm and float(h_ew_mm) > 0.0 and int(n_ew) > 0:
        top = float(stack_half_mm) + float(h_ew_mm)
        if top < float(z_box_mm):
            ew = stack_half_mm + float(h_ew_mm) * (
                np.arange(1, int(n_ew) + 1) / float(int(n_ew)))
            ew[-1] = top
            inside = np.concatenate([inside, ew])
    span = float(z_box_mm) - float(inside[-1])
    if span <= 0:
        return np.unique(np.round(inside, 12))
    # geometric growth: first cap layer ~ the last stack layer
    h0 = max(inside[-1] - inside[-2], 1e-4)
    n = int(n_cap)
    # solve h0 * (q^n - 1)/(q - 1) = span for q by bisection
    lo, hi = 1.0000001, 4.0
    for _ in range(80):
        q = 0.5 * (lo + hi)
        tot = h0 * n if abs(q - 1) < 1e-9 else h0 * (q ** n - 1.0) / (q - 1.0)
        if tot < span:
            lo = q
        else:
            hi = q
    q = 0.5 * (lo + hi)
    outside, z, h = [], float(inside[-1]), h0
    for _ in range(n):
        h *= q
        z += h
        outside.append(z)
    outside[-1] = float(z_box_mm)
    return np.unique(np.round(np.concatenate([inside, outside]), 12))


# --------------------------------------------------------------------------
# extrusion
# --------------------------------------------------------------------------

def extrude_section(sect: Section2D, z_levels_mm: Sequence[float],
                    stack_half_mm: float,
                    section: MotorSection) -> TaggedTetMesh:
    """Tensor-product extrude the cross-section into a tet mesh (METRES).

    Elements above ``stack_half_mm`` are AIR whatever their cross-section region
    is — that single line is the whole end-cap construction, and it is exact
    because ``stack_half_mm`` is a mesh level.
    """
    from skfem import MeshTet

    z = np.asarray(z_levels_mm, dtype=float)
    if z[0] != 0.0:
        raise ValueError("z levels must start at the z=0 mirror plane")
    nz = z.size
    p2, t2 = sect.p, sect.t
    nn, ntri = p2.shape[1], t2.shape[1]

    # nodes: layer-major
    P = np.empty((3, nn * nz))
    P[0] = np.tile(p2[0], nz)
    P[1] = np.tile(p2[1], nz)
    P[2] = np.repeat(z, nn)

    # rotation-equivariant split key: a slave cut node borrows its master's key
    # (on a mirrored FULL RING the same job is done by the key the mirror left
    # behind — every copy of a node shares one key, see mirror_to_full_ring)
    key = np.arange(nn, dtype=np.int64)
    _rk = sect.meta.get("rot_key")
    if _rk is not None and len(_rk) == nn:
        key = np.asarray(_rk, dtype=np.int64)
    elif sect.slaves.size:
        key[sect.slaves] = key[sect.masters]

    # order each base triangle by ascending key -> (a, b, c) with ka < kb < kc
    tk = key[t2]                                   # (3, ntri)
    order = np.argsort(tk, axis=0)
    base = np.take_along_axis(t2, order, axis=0)   # (3, ntri)

    a, b, c = base[0], base[1], base[2]
    tets = np.empty((4, 3 * ntri * (nz - 1)), dtype=np.int64)
    reg = np.empty(3 * ntri * (nz - 1), dtype=np.int64)

    air_id = sect.names["air"]
    off = 0
    for L in range(nz - 1):
        lo, hi = L * nn, (L + 1) * nn
        A, B, C = a + lo, b + lo, c + lo
        A2, B2, C2 = a + hi, b + hi, c + hi
        blk = np.empty((4, 3 * ntri), dtype=np.int64)
        blk[:, 0::3] = np.vstack([A, B, C, C2])
        blk[:, 1::3] = np.vstack([A, B, C2, B2])
        blk[:, 2::3] = np.vstack([A, B2, C2, A2])
        tets[:, off:off + 3 * ntri] = blk
        zc = 0.5 * (z[L] + z[L + 1])
        r = sect.tri_region if zc <= stack_half_mm + 1e-9 else np.full(ntri, air_id)
        reg[off:off + 3 * ntri] = np.repeat(r, 3)
        off += 3 * ntri

    P = P * MM                                     # mm -> m
    # consistent positive orientation
    q = P[:, tets]
    e1 = q[:, 1] - q[:, 0]
    e2 = q[:, 2] - q[:, 0]
    e3 = q[:, 3] - q[:, 0]
    det = (e1[0] * (e2[1] * e3[2] - e2[2] * e3[1])
           - e1[1] * (e2[0] * e3[2] - e2[2] * e3[0])
           + e1[2] * (e2[0] * e3[1] - e2[1] * e3[0]))
    if np.any(np.abs(det) < 1e-20):
        raise RuntimeError("degenerate tet produced by the prism split")
    flip = det < 0
    if flip.any():
        t1 = tets[1, flip].copy()
        tets[1, flip] = tets[2, flip]
        tets[2, flip] = t1

    mesh = MeshTet(np.ascontiguousarray(P), np.ascontiguousarray(tets))
    tm = TaggedTetMesh(mesh=mesh, cell_region=reg, names=dict(sect.names))
    tm.meta = dict(kind="motor_sector", n_layers=nz - 1,
                   z_levels_mm=[float(v) for v in z],
                   stack_half_mm=float(stack_half_mm),
                   r_box_mm=sect.r_box_mm, z_box_mm=float(z[-1]),
                   n_tri_2d=ntri, n_nodes_2d=nn,
                   sector_deg=section.sector_deg,
                   antiperiodic=section.antiperiodic,
                   section_meta=dict(sect.meta))
    return tm


def axial_box_mm(r_box_mm: float, r_stator_out_mm: float,
                 stack_half_mm: float) -> float:
    """Axial truncation height: the radial box, but never less air above the
    end face than there is outside the stator radially.

    ``z_box = r_box`` alone assumed the stack is short against the box.  For a
    long slim machine it is not: the Ø12 x 40 mm CIANO14 has r_box = 24 mm and
    L/2 = 20 mm, so the end cap was 4 mm of air under a phi = 0 lid, and at
    1.5 L the stack came out THROUGH the box (no cap at all, fewer layers —
    the ``mu_init must be one value per element`` crash, 2026-09-27).  Every
    machine where L/2 + (r_box - R_out) <= r_box keeps its old box bit for bit.
    """
    margin = float(r_box_mm) - float(r_stator_out_mm)
    if margin <= 0:
        raise ValueError("air box does not enclose the stator")
    return max(float(r_box_mm), float(stack_half_mm) + margin)


def build_motor_mesh(section: MotorSection,
                     stack_mm: Optional[float] = None,
                     box_factor: float = 4.0,
                     h_gap: float = 0.22,
                     h_solid: float = 0.70,
                     n_stack: int = 8,
                     n_cap: int = 12,
                     end_bias: float = 3.0,
                     sect: Optional[Section2D] = None,
                     h_ew_mm: Optional[float] = None,
                     n_ew: int = 4,
                     h_axial_end: Optional[float] = None,
                     h_axial_max: Optional[float] = None,
                     verbose: bool = False) -> Tuple[TaggedTetMesh, Section2D]:
    """One call: cross-section (or a cached one) + axial levels + extrusion.

    ``h_ew_mm`` / ``n_ew`` resolve an END-WINDING BAND immediately above the
    stack — see :func:`axial_levels`.  Omitted, the levels are Stage A's."""
    if sect is None:
        sect = build_section_mesh_2d(section, box_factor=box_factor,
                                     h_gap=h_gap, h_solid=h_solid,
                                     verbose=verbose)
    L = float(stack_mm if stack_mm else section.stack_mm)
    z_box = axial_box_mm(sect.r_box_mm, section.r_stator_out_mm, 0.5 * L)
    zl = axial_levels(0.5 * L, z_box, n_stack=n_stack, n_cap=n_cap,
                      end_bias=end_bias, h_ew_mm=h_ew_mm, n_ew=n_ew,
                      h_axial_end=h_axial_end, h_axial_max=h_axial_max)
    tm = extrude_section(sect, zl, 0.5 * L, section)
    tm.meta["h_ew_mm"] = None if h_ew_mm is None else float(h_ew_mm)
    tm.meta["n_ew"] = int(n_ew) if h_ew_mm else 0
    return tm, sect
