"""Geometry-driven FEM mesh: triangulate the REAL CadQuery polygons (every
fillet) with a constrained Delaunay instead of building an idealised tensor
template and patching it to the geometry.  The CDT backend is Netgen (default,
in-process, LGPL) or gmsh (selectable, out of process); Shewchuk's Triangle,
the original backend, was removed on 2026-10-03 (non-commercial licence).  The
comments below that describe Triangle record why the PSLG is built the way it
is; every PSLG rule still applies to both backends.

The boundaries fed to the CDT ARE the real geometry, so the mesh conforms to
every fillet (magnet corners, tooth-tip r1, V-notch apex, OD / slot-bottom
roundings) by construction; per-triangle domain tags are then an EXACT
centroid point-in-polygon test (no staircase).

Proven recipe (see the sliver investigation, 2026-07-15):
  1. resample every gap-/shaft-facing arc onto the UNIFORM slip grid
     (fem_solver_2d._resample_ring_arcs) so the iron's ring points and the
     bore/OD/shaft circle points coincide bit-for-bit — kills the "double arc"
     slivers and lets the belt weld by node identity; on the gap circles the
     run ENDS (slot mouths, pole shoes, pocket lips) stay at their exact CAD
     angles and the circle carries the same points (``_GAP_EXACT_EDGES``);
  2. HOMOGENISE the winding: one clean copper block per slot (area = the slot's
     copper area) instead of 336 sub-micron wire rectangles + insulation — the
     solver's J_z is uniform per slot anyway (I·n_wires/slot_area), so the wire
     detail carries no physics and only spawns slivers;
  3. magnets fed as-is (clean fillet polygons, disjoint from steel);
  4. snap all coords to 1um, node with shapely.unary_union, triangulate with
     `pq<angle>a<area>` — with (1)+(2) the quality flag no longer explodes and
     gives AR_max < ~5 (stator) / ~100 (rotor bridge) at ~50-60k tris/half.

Deterministic: both backends are deterministic for a fixed PSLG + options,
and the PSLG is derived deterministically from the polygons.
"""
from __future__ import annotations
import logging
import math
import os as _os_gm
import os
import contextvars as _contextvars
from typing import Dict, List, Optional, Tuple

log = logging.getLogger(__name__)

_LAST_CELL_TILE = _contextvars.ContextVar("geo_last_cell_tile", default=None)
_EXACT_LABEL_OWNERSHIP = _contextvars.ContextVar("geo_exact_label_ownership", default=False)


def last_cell_tile():
    """The actual cell-copy path taken by the last build in this context."""
    return _LAST_CELL_TILE.get()

import numpy as np

# DOM_* tags — must match iron_template / fem_solver_2d.
DOM_AIR, DOM_STATOR, DOM_ROTOR, DOM_SHAFT, DOM_OUTER = 0, 1, 5, 6, 8
DOM_SLEEVE = 11       # carbon-fibre retaining ring on the rotor OD
                      # (9/10 are iron_template's insulation / wire enamel)
DOM_MAG_BASE, DOM_COIL_BASE = 100, 200

_SNAP = 1e-3          # snap coords to 1 um (kills sub-um CAD slivers)
# Slot/pole cell tiling (periodic iron mesh): default ON, SB_GEO_TILE=0 reverts
# to the whole-wedge CDT (two unique seams → broadband torque noise).
_SB_GEO_TILE = os.environ.get("SB_GEO_TILE", "1").lower() not in ("0", "false")
_Q = 20               # Triangle min-angle quality (deg) — 20 keeps clean AR
                      # without the aggressive corner over-refinement q28 caused
                      # (dense fans at fillets/bridges); also safer on thin coils.
_ROTOR_AR_BULK = 25
_ROTOR_DEFEATURE_MM = 0.06  # morphological-opening radius (mm) for the rotor
                            # iron: trims knife-edge slivers thinner than ~2eps
                            # (e.g. a 0-fillet magnet corner meeting the OD) that
                            # make Triangle's q-refinement explode.  0.06 mm is
                            # 5x below the smallest element (min 0.3 mm) and far
                            # below any flux-relevant feature; the trimmed sliver
                            # becomes air.  Standard CAE defeaturing.   # p99.5 aspect of the capped-q rotor mesh at/below this →
                      # the BULK is stator-grade and only the unavoidable
                      # knife-edge corner slivers broke the max-AR gate: keep
                      # the quality mesh + smooth the slivers instead of
                      # remeshing the whole rotor area-only (rough texture)  # if the capped-q rotor mesh is worse than this max aspect
                      # ratio, it's a genuinely singular knife-edge → area-only
_DEFAULT_N_SLIP = 1008
# Gap-facing iron edges (slot mouths, pole shoes, pocket lips on the bore / OD
# circle) kept at their EXACT CAD angles instead of rounded onto the slip grid
# (audit 2026-11-01: the rounding moved each edge by up to half a grid step, a
# different amount for every gap-layer count, and cogging followed it).
# SB_GAP_EXACT_EDGES=0 restores the legacy rounding (A/B comparisons only).
_GAP_EXACT_EDGES = os.environ.get("SB_GAP_EXACT_EDGES", "1").lower() not in ("0", "false")

# Per-part element size (UI "Per-part element size (mm)") keys this mesher can
# honour.  Solid parts become their own CDT region seed with their own target
# cell area; "outer"/"air" is the coarse air size (air_mesh_mm).  A key OUTSIDE
# this set cannot be applied on the geometry-driven path and MUST NOT be
# silently dropped — the caller raises and falls back to the gmsh build, which
# honours every component key through its per-surface size fields.
#
# "shaft" is NOT here on purpose: the rotor cell's shaft core is a pie slice
# bounded by the two radial cut chains, and those chains are frozen by Triangle's
# -Y flag (clone-identical seams for the anti-periodic weld), so its area
# constraint cannot be met and is silently dropped by Triangle (measured: a
# 0.0043 mm^2 shaft target gives the SAME 374-tri cell as 3.9 mm^2 under
# `pq20AaS6000Y`, and 1647 tris without the Y).  Same for "airgap" — the gap is
# owned by the structured belt / harmonic macro, not by this CDT.  Both are
# routed to the gmsh mesher instead, which does honour them.
# "coil_rel" is NOT a size — see COIL_REL_KEY below.  It travels in the same
# component_mesh dict (one persisted UI block, one cache key) and is listed here
# so _check_part_mesh_supported does not route the build to gmsh over it.
GEO_PART_KEYS = frozenset(("stator", "rotor", "magnet", "coil", "outer", "air",
                           "coil_rel"))
# solid-part keys that map onto a CDT region seed (air is handled by air_mm).
# coil_rel is deliberately absent: _part_areas turns these into mm^2 targets and
# a FACTOR must never be squared into an area.
GEO_REGION_KEYS = ("stator", "rotor", "magnet", "coil")

# ── "Wire cell" — the copper cell size as a FACTOR of the wire's own height ──
# UI: ½h / 1h / 2h, h = the wire's short side.  A factor, not a mm size, because
# the mm value is tied to the wire it was chosen for: a 0.6 mm request saved
# against a 0.6 mm wire silently becomes a 2h cell after the user halves
# wire_height, whereas `coil_rel` re-reads h at build time and stays ½h/1h/2h.
#
# Only the three UI values carry meaning, so anything else is SNAPPED to the
# nearest of them rather than rejected: the key is a discretisation preference,
# not physics (copper cell size 0.2-0.6 mm moves torque by <0.01 %), and a duty
# file written by an older/hand-edited client must still open instead of 400ing
# a whole simulation over a mesh cosmetic.  An explicit `coil` size in mm WINS —
# a user who typed an absolute size asked for that size.
COIL_REL_KEY = "coil_rel"
COIL_REL_CHOICES = (0.5, 1.0, 2.0)


def snap_coil_rel(v) -> float:
    """The requested wire-cell factor snapped to the nearest allowed choice, or
    0.0 when it is absent / unparseable / non-positive (→ the 1h default path,
    which is bit-identical to no key at all)."""
    try:
        fv = float(v)
    except (TypeError, ValueError):
        return 0.0
    if not (fv > 0.0) or not math.isfinite(fv):
        return 0.0
    return min(COIL_REL_CHOICES, key=lambda c: abs(math.log(fv / c)))


def _coil_rel_of(part_mesh_mm: Optional[Dict]) -> float:
    """The wire-cell factor carried alongside the per-part element SIZES."""
    if not part_mesh_mm:
        return 0.0
    return snap_coil_rel((part_mesh_mm or {}).get(COIL_REL_KEY))


# ── optimizer mesh budget (process-scoped, OFF by default) ───────────────────
# The optimizer explores the whitelist without a range box, so a candidate can
# carry a derived thin feature (a slot opening squeezed to um, a tooth pared to
# a knife edge) that is perfectly buildable yet makes the STATOR cell's q20
# refinement cascade (the rotor cell of the removed Triangle backend capped itself),
# the stator cell had no cap and was measured at 0.5-1.1 M tris on such input.
# Those cascades are Triangle refinement ARTIFACTS: no area/feature-width
# arithmetic on the polygons predicts them (a knife edge contributes O(1) tris
# per size scale analytically and 10^6 in practice), so the only faithful
# pre-solve predictor is Triangle itself with a Steiner cap — capped, it
# terminates promptly instead of cascading.
#
# `set_tri_budget` arms that cap for THIS PROCESS.  It is called only by the
# optimizer's one-candidate eval subprocess (optimization/refine_proc), where
# process scope == candidate scope; the API server never arms it, so
# interactive meshing (Simulation / Mesh tabs) is bit-identical to before.
# While armed, a mesh that stays under the budget is ALSO bit-identical to the
# unarmed build — Triangle only inserts the Steiner points refinement asks for,
# so a cap that is not reached changes nothing.  Hitting the cap raises
# MeshBudgetExceeded, whose message starts with "mesh budget:" — the string the
# optimizer's reject classifier keys on.
_TRI_BUDGET: Dict[str, Optional[int]] = {"v": None}


class MeshBudgetExceeded(RuntimeError):
    """The armed triangle budget was hit — the candidate meshes pathologically.

    Raised instead of letting the refinement cascade: an eval this size could
    not have finished inside the optimizer's subprocess timeout anyway, so the
    candidate is rejected in seconds, counted, and named — not silently burned
    as a 300 s timeout."""


def set_tri_budget(n: Optional[int]) -> None:
    """Arm (int) or disarm (None/0) the process-scoped triangle budget."""
    _TRI_BUDGET["v"] = int(n) if n else None


def tri_budget() -> Optional[int]:
    return _TRI_BUDGET["v"]


def _cell_area(edge_mm: float) -> float:
    """Target CDT cell area (mm^2) for a requested triangle EDGE length (mm):
    the equilateral relation area = 0.433*L^2.

    NO 0.12 mm^2 floor here — that floor guards the GLOBAL size (it is applied
    to a slider the user drags, and 0.12 mm^2 ~ 0.53 mm edge everywhere is
    already a huge mesh).  A PER-PART size is an explicit, local request
    ("mesh the magnets at 0.15 mm"): clamping it to the global floor silently
    substituted a coarser size — 0.3 mm and 0.15 mm both collapsed to 0.12 mm^2
    and produced the SAME mesh, which is exactly the no-op the knob was
    reported for."""
    return max(1e-6, 0.4330 * float(edge_mm) ** 2)


def _seeds(air: List, solid: List) -> List:
    """The region-seed list, in the ONE order every mesher here must use.

    Triangle floods each region seed outward to the enclosing segment loop.  When
    TWO seeds land in the same flood region the LAST one in the list wins.  The
    air seeds come from `_air_parts` = annulus - raw steel - magnets, computed on
    the RAW CadQuery polygons, while the PSLG is built from the resampled +
    defeatured iron chain — so along the shaft/OD circles that difference leaves
    hairline "air" slivers whose representative points actually sit INSIDE the
    meshed iron.  With the iron seed first, such a stray air seed silently
    replaced the iron's target area with the coarse AIR area: measured on the
    30 mm rotor, seed #0 (steel) had literally NO effect on the mesh — 190 tris
    whether its area was 0.62 or 0.039 mm^2 — which is why a per-part "rotor"
    element size looked like a no-op.

    Listing air/shaft FIRST and the solid parts (iron, coils, magnets) LAST makes
    the solid part win its own region.  The DEFAULT mesh is unchanged (the solid
    target area is not binding there — the quality refinement is already finer),
    verified by an identical node-coordinate hash.
    """
    return list(air) + list(solid)


def _polygonize_faces(vertices, segments):
    from shapely.geometry import LineString
    from shapely.ops import polygonize_full

    lines = [LineString([vertices[a], vertices[b]]) for a, b in segments]
    faces, _cuts, _dangles, invalid = polygonize_full(lines)
    if getattr(invalid, "geoms", ()):
        raise ValueError("rotor PSLG contains an invalid polygon ring")
    return list(getattr(faces, "geoms", ()))


def _solid_face_seeds(vertices, segments, geom, exclusions, marker: int,
                      max_area: float) -> List:
    """Seed each actual PSLG face belonging to a solid material."""
    from shapely.ops import unary_union

    excluded = unary_union(exclusions) if exclusions else None
    seeds = []
    for face in _polygonize_faces(vertices, segments):
        point = face.representative_point()
        if not geom.covers(point):
            continue
        if excluded is not None and excluded.covers(point):
            continue
        seeds.append([point.x, point.y, marker, max_area])
    return seeds


def _part_areas(part_mesh_mm: Optional[Dict]) -> Dict[str, float]:
    """{part: target cell area mm^2} for the per-part element sizes actually
    requested.  Parts absent here keep the global/air size, so an empty request
    reproduces the previous mesh bit-for-bit.

    Only GEO_REGION_KEYS are converted — COIL_REL_KEY shares the dict but is a
    dimensionless factor, so it is filtered out here and read separately by
    _coil_rel_of().  (Squaring 2.0 into a 1.73 mm^2 coil target would silently
    request a mm size nobody asked for.)"""
    out: Dict[str, float] = {}
    for k, v in (part_mesh_mm or {}).items():
        kk = str(k).lower()
        if kk not in GEO_REGION_KEYS:
            continue
        try:
            fv = float(v)
        except (TypeError, ValueError):
            continue
        if fv > 0.0:
            out[kk] = _cell_area(fv)
    return out


# ── low-level helpers ────────────────────────────────────────────────────────
def _snap_ring(coords) -> np.ndarray:
    """Round a ring to the snap grid and drop consecutive duplicates."""
    a = np.round(np.asarray(coords, float) / _SNAP) * _SNAP
    keep = [0] + [i for i in range(1, len(a)) if not np.allclose(a[i], a[i - 1])]
    return a[keep]


def _densify(coords, max_edge: float) -> np.ndarray:
    """Insert points along each segment so no edge exceeds `max_edge` (mm) — the
    input vertices (corners) are kept EXACTLY, so geometry is unchanged.

    A boundary edge must be ~ the mesh size, else CDT stitches a long chord (a
    magnet's flat top) to the fine slip-grid OD ring across the 1.3 mm iron
    bridge with sliver triangles that wreck the near-gap field (macro ripple
    12→25 % at a sharp corner).  Densifying the magnet outline makes the bridge a
    clean structured strip for ANY corner radius, with no geometry fudge."""
    pts = np.asarray(coords, float)
    if len(pts) < 2 or max_edge <= 0:
        return pts
    out = [pts[0]]
    for i in range(1, len(pts)):
        a, b = pts[i - 1], pts[i]
        d = math.hypot(b[0] - a[0], b[1] - a[1])
        n = max(1, int(math.ceil(d / max_edge)))
        for k in range(1, n):
            out.append(a + (b - a) * (k / n))
        out.append(b)
    return np.asarray(out, float)


# ── structured (template) mesh in the copper ─────────────────────────────────
# The winding is N COPIES OF ONE RECTANGLE (7 x 0.6 mm strands, 0.13 mm apart).
# Fed to the CDT as bare outlines they were filled independently, so nominally
# identical wires got different, ragged triangulations (large reference die: coil edge p10
# 0.29 / median 0.42 / p90 0.59 mm) — the per-wire eddy solve then sees N
# slightly different discrete conductors where the machine has N identical ones.
# So: mesh ONE wire like a template and stamp it into all of them — boundary
# densified at pitch s + a regular interior lattice at pitch s, both built in
# the wire's own frame, so a rotated slot gets the same stamp.  Default pitch is
# the WIRE HEIGHT (the short side): square-ish cells one wire high, the coarsest
# grid that still resolves the strand.  SB_NO_WIRE_GRID=1 restores the old fill.
#
# THREE TIERS (SB_NO_WIRE_GRID=1 → off; SB_WIRE_PATCH=0 → the lattice HINT above;
# default → the structured PATCH below).
#
# The lattice hint alone does NOT deliver square cells: it only *offers* Triangle
# the nodes.  Triangle then bisects the long-side segments anyway, because the
# 0.13 mm inter-wire air slivers cannot meet the global q20 bound — a sliver
# triangle spanning a 0.6 mm step has min angle atan(0.13/0.6) ≈ 12°, so quality
# refinement plus segment encroachment split the template back to h/2 x h.
# Coarser anisotropic requests are simply refused (2.0 mm produced MORE tris).
#
# So the winding stack is built OUTRIGHT — no Triangle inside it: one structured
# quad grid per slot covering the wires AND the slivers between them, with the
# sliver rows sharing the wire faces' node columns (conformity by construction).
# The grid's outer rectangle is handed to Triangle as input segments plus a hole
# marker, so the surrounding CDT conforms to it; the patch is then stitched in by
# node identity.  Thin sliver cells (aspect ≈ 4.6) are accepted: they are air,
# P2, and the structured air-gap belt already lives with controlled-aspect cells.
_WIRE_GRID = os.environ.get("SB_NO_WIRE_GRID", "0").lower() in ("0", "false", "")
_WIRE_PATCH = os.environ.get("SB_WIRE_PATCH", "1").lower() not in ("0", "false")
# Boundary conformity — measured, not assumed.  Two ways the surrounding CDT can
# stay conforming to the patch:
#   (a) GRADE the patch's outer faces to f·(clearance to the nearest geometry) so
#       the ~0.1-0.25 mm slot air outside meets q20 on its own and no patch
#       segment is encroached (a segment of length L is encroached by a point d
#       away when L > 2d, so f < 2);
#   (b) let Triangle split what it wants and ABSORB every split by fanning the
#       patch triangle behind it (_stitch_patches) — conforming by construction,
#       whatever Triangle decides.
# (b) is the default (f = 0), measured on both machines:
#   * the tiled slot-pair cell (the normal path) triangulates with -Y, which
#     already forbids Steiner points on input segments — it splits NOTHING, so
#     grading can only add triangles;
#   * the whole-ring CDT fallback (SB_GEO_TILE=0) asked for 14 splits over 504
#     wires on large reference die and 233 over 84 on CIANO14 (0.11 mm to the tooth) — no
#     cascade, because the 0.13 mm slivers that used to drive it now live INSIDE
#     the patch;
#   * grading instead is worse on BOTH counts — large reference die whole ring 49 501 →
#     53 409 tris with copper AR_max 4.3 → 5.3, CIANO14 10 750 → 11 612 tris with
#     copper AR_max 8.3 → 17.8 (f = 1.0: 14 066 tris, AR_max 38.6) — because a
#     transition fan lands on EVERY wire and destroys the h x h square it was
#     meant to protect.
# SB_WIRE_PATCH_BND_F>0 re-enables (a) as a study knob.
try:
    _WIRE_PATCH_BND_F = float(os.environ.get("SB_WIRE_PATCH_BND_F", "0"))
except ValueError:
    _WIRE_PATCH_BND_F = 0.0


class _PatchError(RuntimeError):
    """The structured winding patch could not be stitched into the CDT.

    Raised only from the stitch step (after Triangle already carved the patch
    holes), where dropping a patch would leave a real hole in the mesh.  The
    stator mesher catches it and rebuilds the WHOLE half without patches, so a
    build never fails because of the patch."""


def _wire_template(poly, s_req: float = 0.0, rel: float = 0.0):
    """(boundary ring, free interior points, target cell area) for ONE wire, or
    None when the polygon is not a rectangle (a wedge-clipped wire) — those keep
    the plain CDT fill.

    The target area is HALF a lattice cell plus 10 %: the stamped quad splits
    into two triangles of exactly that half-cell, so anything tighter would make
    Triangle refine straight through the template it was handed."""
    if poly is None or getattr(poly, "is_empty", True) or poly.geom_type != "Polygon":
        return None
    if poly.interiors:                        # a wire with a hole is not a strand
        return None
    try:
        mrr = poly.minimum_rotated_rectangle
    except Exception:
        return None
    if mrr is None or mrr.geom_type != "Polygon":
        return None
    c = np.asarray(mrr.exterior.coords, float)[:4]
    if len(c) < 4:
        return None
    a_vec, b_vec = c[1] - c[0], c[3] - c[0]
    La, Lb = float(np.hypot(*a_vec)), float(np.hypot(*b_vec))
    if min(La, Lb) < 1e-4 or mrr.area <= 0.0:
        return None
    if poly.area < 0.98 * mrr.area:           # clipped/oblique → not a rectangle
        return None
    # default: the wire HEIGHT; `rel` scales it (½h / 1h / 2h), an explicit mm
    # request wins over both.  Best effort only on this tier — Triangle's quality
    # bound still bisects a >h cell here (that is exactly why the patch exists).
    _h = min(La, Lb)
    s = float(s_req) if s_req > 0 else (_h * rel if rel > 0 else _h)
    s = max(s, 1e-3)
    _eps = 1.0 + 1e-9                         # a side exactly s stays ONE step
    na = max(1, int(math.ceil(La / (s * _eps))))
    nb = max(1, int(math.ceil(Lb / (s * _eps))))
    da, db = La / na, Lb / nb
    ua, ub = a_vec / La, b_vec / Lb
    # the boundary is the REAL outline (corners exact), subdivided by the same
    # rule, so its nodes land on the lattice for a true rectangle
    ring = _densify(np.asarray(poly.exterior.coords, float), s * _eps)
    if na < 2 or nb < 2:
        pts = np.zeros((0, 2), float)         # one cell thick: boundary is all
    else:
        i, j = np.meshgrid(np.arange(1, na), np.arange(1, nb), indexing="ij")
        pts = (c[0] + np.outer(i.ravel() * da, ua) + np.outer(j.ravel() * db, ub))
        # the lattice is laid out on the ORIENTED BOX, which the outline is only
        # allowed to match to 2 % — drop anything the real wire does not contain
        # (a free vertex in the inter-wire air would seed a sliver there)
        from shapely import contains_xy
        pts = pts[np.asarray(contains_xy(poly, pts[:, 0], pts[:, 1]), bool)]
    return ring, pts, 0.55 * da * db


# ── structured winding PATCH (built outright, stitched into the CDT) ─────────
def _rect_axes(poly):
    """Orthonormal frame of a RECTANGULAR wire: dict(u, v, u0, u1, v0, v1) with
    u the long-side direction (canonically signed) and v = u rotated +90° (so
    (u, v) is right-handed and a +i,+j quad is CCW).  None when the polygon is
    not a rectangle — a wedge-clipped wire, a hole, an oblique offcut.

    The patch TILES the polygon exactly, so the rectangle test is 0.1 % here,
    ten times tighter than the 2 % the lattice hint tolerates."""
    if poly is None or getattr(poly, "is_empty", True) or poly.geom_type != "Polygon":
        return None
    if poly.interiors:
        return None
    try:
        mrr = poly.minimum_rotated_rectangle
    except Exception:
        return None
    if mrr is None or mrr.geom_type != "Polygon":
        return None
    c = np.asarray(mrr.exterior.coords, float)[:4]
    if len(c) < 4:
        return None
    a, b = c[1] - c[0], c[3] - c[0]
    La, Lb = float(np.hypot(*a)), float(np.hypot(*b))
    if min(La, Lb) < 1e-4 or mrr.area <= 0.0:
        return None
    if poly.area < 0.999 * mrr.area:
        return None
    e = (a / La) if La >= Lb else (b / Lb)
    if e[0] < -1e-12 or (abs(e[0]) <= 1e-12 and e[1] < 0.0):
        e = -e                                    # canonical sense
    u = e
    v = np.array([-u[1], u[0]])
    q = np.asarray(poly.exterior.coords, float)[:-1]
    pu, pv = q @ u, q @ v
    return dict(u=u, v=v, u0=float(pu.min()), u1=float(pu.max()),
                v0=float(pv.min()), v1=float(pv.max()))


def _flip_axes(r):
    """The same rectangle read with the roles of the two axes swapped (aligned
    along v, stacked along u), still right-handed: u' = v, v' = -u."""
    return dict(u=r["v"], v=-r["u"], u0=r["v0"], u1=r["v1"],
                v0=-r["u1"], v1=-r["u0"])


def _stack_key(r, snap: float = 1e-3):
    """Wires of one stack are translates along v: same u direction, same extent
    along u.  That pair is the grouping key."""
    return (round(float(r["u"][0]), 6), round(float(r["u"][1]), 6),
            round(r["u0"] / snap), round(r["u1"] / snap))


def _wire_stacks(rects: Dict[int, Dict], gap_max: float):
    """[[(wire index, frame), ...], ...] — aligned, non-overlapping stacks sorted
    along v.  A run is broken wherever the air gap exceeds `gap_max`, so the
    patch never swallows a wide pocket of slot air."""
    groups: Dict[Tuple, List] = {}
    for i, r in rects.items():
        groups.setdefault(_stack_key(r), []).append((i, r))
    singles = [m for g in groups.values() if len(g) < 2 for m in g]
    runs = [g for g in groups.values() if len(g) >= 2]
    if singles:                                   # try the other orientation
        g2: Dict[Tuple, List] = {}
        for i, r in singles:
            rf = _flip_axes(r)
            g2.setdefault(_stack_key(rf), []).append((i, rf))
        runs += list(g2.values())
    out = []
    for g in runs:
        g.sort(key=lambda m: m[1]["v0"])
        cur = [g[0]]
        for i, r in g[1:]:
            prev = cur[-1][1]
            gap = r["v0"] - prev["v1"]
            if gap < -1e-6 or gap > gap_max:      # overlap / wide pocket → break
                out.append(cur); cur = [(i, r)]
            else:
                cur.append((i, r))
        out.append(cur)
    return out


def _stack_patch(members, s: float, bnd_pitch: float = 0.0):
    """Structured mesh of ONE winding stack (wires + the slivers between them).

    Returns dict(V, T, ring, hole, rect, wires, n_u, du, rows) or None.
    `V` are mm node coords snapped to the 1 µm grid (so the boundary polyline
    handed to the PSLG is bit-identical to what _snap_ring would produce),
    `ring` the CCW outer-boundary node ids, `rows` the per-row wire index
    (None = an air sliver row).

    Columns and rows are BOTH at pitch ≈ s: every copper row is exactly one
    wire height / an integer division of it, and the column count is the nearest
    integer division of the wire width — so a copper cell is s x s to within the
    width's remainder, and a wire's cell count is identical for every wire.

    A band is always split into at least ONE row (`max(1, ...)`), so the VERTICAL
    pitch can never exceed the band's own height whatever s is asked for: s = 2h
    gives one row of 2h-long x h-high cells, not a cell straddling two wires."""
    from shapely.geometry import Polygon
    u = np.asarray(members[0][1]["u"], float)
    v = np.asarray(members[0][1]["v"], float)
    u0 = min(r["u0"] for _, r in members)
    u1 = max(r["u1"] for _, r in members)
    U = u1 - u0
    if U <= 1e-6:
        return None
    n_u = max(1, int(round(U / max(s, 1e-6))))
    du = U / n_u
    ulines = u0 + du * np.arange(n_u + 1)

    bands = []                                     # (v_lo, v_hi, wire | None)
    prev = None
    for i, r in members:
        if prev is not None and r["v0"] - prev > 1e-6:
            bands.append((prev, r["v0"], None))
        bands.append((r["v0"], r["v1"], i))
        prev = r["v1"]
    vlines = [bands[0][0]]
    rows: List[Optional[int]] = []
    for lo, hi, i in bands:
        t = hi - lo
        n = max(1, int(round(t / max(s, 1e-6))))
        for j in range(1, n + 1):
            vlines.append(lo + t * (j / n))
            rows.append(i)
    vlines = np.asarray(vlines, float)
    R = len(rows)
    if R < 1:
        return None

    nu1, nv1 = n_u + 1, R + 1
    Vp = (ulines[:, None, None] * u[None, None, :]
          + vlines[None, :, None] * v[None, None, :]).reshape(-1, 2)
    Vp = np.round(Vp / _SNAP) * _SNAP

    def nid(i, j):
        return i * nv1 + j

    tri = []
    for i in range(n_u):
        for j in range(R):
            a, b = nid(i, j), nid(i + 1, j)
            c, d = nid(i + 1, j + 1), nid(i, j + 1)
            if (i + j) % 2 == 0:                  # alternate the diagonal
                tri.append((a, b, c)); tri.append((a, c, d))
            else:
                tri.append((a, b, d)); tri.append((b, c, d))
    Tp = np.asarray(tri, np.int64)
    ring = ([nid(i, 0) for i in range(nu1)]
            + [nid(n_u, j) for j in range(1, nv1)]
            + [nid(i, R) for i in range(n_u - 1, -1, -1)]
            + [nid(0, j) for j in range(R - 1, 0, -1)])
    if bnd_pitch > 0.0:
        Vp, Tp, ring = _patch_insert_bnd(Vp, Tp, ring, bnd_pitch)
    corners = np.array([ulines[0] * u + vlines[0] * v,
                        ulines[-1] * u + vlines[0] * v,
                        ulines[-1] * u + vlines[-1] * v,
                        ulines[0] * u + vlines[-1] * v])
    return dict(V=Vp, T=Tp, ring=np.asarray(ring, np.int64),
                hole=corners.mean(axis=0), rect=Polygon(corners),
                wires=[i for i, _ in members], n_u=n_u, du=du,
                rows=rows, u=u, v=v)


def _patch_fan(V, T, ring, inserts):
    """Insert extra nodes into the patch's outer boundary and FAN the single
    triangle behind each split edge, so the patch stays a valid triangulation
    with the new nodes on its boundary.

    `inserts` maps a ring-edge index k (edge ring[k] → ring[k+1]) to an ordered
    array of new point coordinates.  The incidence map is kept up to date as
    triangles are replaced, so a corner triangle carrying TWO boundary edges is
    fanned twice, correctly.  Returns (V, T, ring)."""
    pts: List[np.ndarray] = [np.asarray(x, float) for x in np.asarray(V, float)]
    tris: List[Optional[Tuple[int, int, int]]] = [
        (int(a), int(b), int(c)) for a, b, c in np.asarray(T, np.int64)]
    emap: Dict[Tuple[int, int], List[int]] = {}

    def _key(x, y):
        return (min(x, y), max(x, y))

    def _reg(ti):
        a, b, c = tris[ti]
        for x, y in ((a, b), (b, c), (a, c)):
            emap.setdefault(_key(x, y), []).append(ti)

    for ti in range(len(tris)):
        _reg(ti)

    M = len(ring)
    new_ring: List[int] = []
    changed = False
    for k in range(M):
        p, q = int(ring[k]), int(ring[(k + 1) % M])
        new_ring.append(p)
        ins = inserts.get(k)
        if ins is None or not len(ins):
            continue
        owners = [t for t in emap.get(_key(p, q), []) if tris[t] is not None]
        if len(owners) != 1:
            raise _PatchError(
                "patch boundary edge has {} incident triangles".format(len(owners)))
        t = owners[0]
        a, b, c = tris[t]
        rest = {a, b, c} - {p, q}
        if len(rest) != 1:
            raise _PatchError("degenerate patch boundary triangle")
        o = rest.pop()
        ids = []
        for xy in ins:
            pts.append(np.asarray(xy, float))
            ids.append(len(pts) - 1)
        for x, y in ((a, b), (b, c), (a, c)):        # retire the fanned triangle
            emap[_key(x, y)].remove(t)
        tris[t] = None
        chain = [p] + ids + [q]
        for x, y in zip(chain[:-1], chain[1:]):
            tris.append((x, y, o))
            _reg(len(tris) - 1)
        new_ring.extend(ids)
        changed = True
    if not changed:
        return np.asarray(V, float), np.asarray(T, np.int64), list(ring)
    V2 = np.asarray(pts, float)
    T2 = np.asarray([t for t in tris if t is not None], np.int64)
    p0, p1, p2 = V2[T2[:, 0]], V2[T2[:, 1]], V2[T2[:, 2]]
    neg = ((p1[:, 0] - p0[:, 0]) * (p2[:, 1] - p0[:, 1])
           - (p2[:, 0] - p0[:, 0]) * (p1[:, 1] - p0[:, 1])) < 0.0
    if neg.any():                                    # keep every triangle CCW
        T2[neg] = T2[neg][:, [0, 2, 1]]
    return V2, T2, new_ring


def _patch_insert_bnd(V, T, ring, pitch: float):
    """Grade the patch's OUTER faces to `pitch` (interior grid untouched)."""
    V = np.asarray(V, float)
    M = len(ring)
    inserts = {}
    for k in range(M):
        A, B = V[ring[k]], V[ring[(k + 1) % M]]
        L = float(np.hypot(*(B - A)))
        n = int(math.ceil(L / max(pitch, 1e-6) - 1e-9))
        if n > 1:
            # snapped like every other patch node: _snap_ring rounds the ring
            # handed to the PSLG to 1 µm, and a boundary node that moves by half
            # a micron there stops being the SAME node at stitch time.
            q = A + np.outer(np.arange(1, n) / n, B - A)
            inserts[k] = np.round(q / _SNAP) * _SNAP
    if not inserts:
        return V, np.asarray(T, np.int64), list(ring)
    V2, T2, r2 = _patch_fan(V, T, ring, inserts)
    return V2, T2, r2


def _stitch_patches(V, T, patches, tol: float = 6e-3):
    """Merge the structured patches into the CDT output by node identity.

    Triangle received each patch's boundary polyline as input segments and its
    centre as a hole marker, so the CDT stops exactly on the patch boundary and
    every patch boundary node is already a CDT node.  Any node Triangle
    ADDITIONALLY placed on a patch segment (quality/encroachment split) is
    absorbed by fanning the patch triangle behind it, so conformity holds
    whatever Triangle decided.  Returns (V, T, stats)."""
    from scipy.spatial import cKDTree
    if not patches:
        return V, T, {"n_patch": 0, "n_split": 0, "n_tri": 0}
    V = np.asarray(V, float)
    T = np.asarray(T, np.int64)
    kd = cKDTree(V)
    Vout = [V]
    Tout = [T]
    off = len(V)
    n_split = 0
    n_tri = 0
    for p in patches:
        Vp = np.asarray(p["V"], float)
        Tp = np.asarray(p["T"], np.int64)
        ring = [int(i) for i in p["ring"]]
        M = len(ring)
        inserts = {}
        for k in range(M):
            A, B = Vp[ring[k]], Vp[ring[(k + 1) % M]]
            AB = B - A
            L = float(np.hypot(*AB))
            if L <= 1e-9:
                continue
            hits = []
            for ci in kd.query_ball_point(0.5 * (A + B), 0.5 * L + tol):
                w = V[ci] - A
                if float(w @ w) <= tol * tol:            # this IS ring[k]
                    continue
                wb = V[ci] - B
                if float(wb @ wb) <= tol * tol:          # this IS ring[k+1]
                    continue
                t = float(w @ AB) / (L * L)
                if t <= 1e-6 or t >= 1.0 - 1e-6:
                    continue
                if abs(float(AB[0] * w[1] - AB[1] * w[0])) / L <= tol:
                    hits.append((t, V[ci]))
            if hits:
                hits.sort(key=lambda h: h[0])
                inserts[k] = np.array([h[1] for h in hits])
        if inserts:
            n_split += int(sum(len(x) for x in inserts.values()))
            Vp, Tp, ring = _patch_fan(Vp, Tp, ring, inserts)
        d, j = kd.query(Vp[np.asarray(ring, np.int64)])
        if float(np.max(d)) > tol:
            raise _PatchError(
                "patch boundary node {:.4g} mm from any CDT node".format(
                    float(np.max(d))))
        if len(set(j.tolist())) != len(j):
            raise _PatchError("two patch boundary nodes welded onto one CDT node")
        gid = np.full(len(Vp), -1, np.int64)
        gid[np.asarray(ring, np.int64)] = j
        free = np.where(gid < 0)[0]
        gid[free] = off + np.arange(len(free))
        off += len(free)
        Vout.append(Vp[free])
        Tout.append(gid[Tp])
        n_tri += len(Tp)
    return (np.vstack(Vout), np.vstack(Tout),
            {"n_patch": len(patches), "n_split": n_split, "n_tri": n_tri})


def _coil_pslg(coils, a_coil_req: Optional[float], area: float,
               patch: bool = True, iron=None, rays=(), coil_rel: float = 0.0):
    """(boundary rings, free interior points, region seeds, patches) for the
    winding — the one place both stator meshers get their conductors from, so
    the full ring and the slot cell build the identical structure.

    A slot whose wires form a clean aligned stack of rectangles becomes ONE
    structured patch (rings carry only its outer rectangle, no interior points,
    no per-wire region seed); anything else — a wedge-clipped wire, a
    non-rectangle, a stack that is not cleanly aligned, a stack too close to a
    sector cut ray — falls back to the lattice-hint template, and that in turn
    falls back to the plain CDT fill.

    `coil_rel` (½ / 1 / 2, 0 = absent) scales the default pitch by the wire's OWN
    height; an explicit `a_coil_req` (from the mm "Windings" size) wins over it.
    coil_rel == 1 reproduces the no-key mesh exactly — including the stack
    GROUPING, which keeps using the geometric wire height for its gap_max so a
    ½h/2h request re-cuts cells without re-grouping wires."""
    s_req = math.sqrt(float(a_coil_req) / 0.4330) if a_coil_req else 0.0
    a_def = float(a_coil_req) if a_coil_req else float(area)
    rings: List[np.ndarray] = []
    pts: List[np.ndarray] = []
    seeds: List[List[float]] = []
    patches: List[Dict] = []
    done = set()

    if _WIRE_GRID and patch and _WIRE_PATCH and coils:
        rects = {}
        for i, w in enumerate(coils):
            fr = _rect_axes(w)
            if fr is not None:
                rects[i] = fr
        # default pitch = the wire HEIGHT (true squares); an explicit per-part
        # coil size wins and gives squares of the requested size.
        def _h(rs):
            return float(np.median([min(r["u1"] - r["u0"], r["v1"] - r["v0"])
                                    for r in rs])) if len(rs) else 0.0

        # gap_max is a GEOMETRIC break rule (how wide a pocket may be bridged),
        # so it reads the wire height, NOT the requested cell pitch — otherwise
        # ½h/2h would silently regroup the wires instead of just re-cutting them.
        s_glob = s_req if s_req > 0 else _h(list(rects.values()))
        cand = []
        for mem in _wire_stacks(rects, gap_max=1.5 * max(s_glob, 1e-6)):
            _hm = _h([r for _, r in mem])
            s = s_req if s_req > 0 else (_hm * coil_rel if coil_rel > 0 else _hm)
            try:
                p = _stack_patch(mem, s, bnd_pitch=_patch_bnd_pitch(mem, s, iron))
            except _PatchError:
                p = None
            if p is None or not _patch_clear_of_rays(p, rays):
                continue
            cand.append(p)
        patches = _patch_keep_disjoint(cand, coils, iron)
        for p in patches:
            done.update(p["wires"])

    n_tpl = 0
    for i, w in enumerate(coils):
        if i in done:
            continue
        tpl = _wire_template(w, s_req, coil_rel) if _WIRE_GRID else None
        if tpl is None:
            rings.append(np.asarray(w.exterior.coords, float))
            seeds.append([w.centroid.x, w.centroid.y, 2, a_def])
            continue
        ring, ipts, a_cell = tpl
        rings.append(ring)
        if len(ipts):
            pts.append(ipts)
        seeds.append([w.centroid.x, w.centroid.y, 2, a_cell])
        n_tpl += 1
    for p in patches:                       # the patch outline IS the PSLG input
        rings.append(np.vstack([p["V"][p["ring"]], p["V"][p["ring"][:1]]]))
    if coils:
        log.info("coil mesh: %d patches covering %d/%d wires (%d tris), "
                 "%d lattice-stamped, %d plain CDT",
                 len(patches), len(done), len(coils),
                 sum(len(p["T"]) for p in patches), n_tpl,
                 len(coils) - len(done) - n_tpl)
    P = np.vstack(pts) if pts else np.zeros((0, 2), float)
    return rings, P, seeds, patches


def _patch_keep_disjoint(cands, coils, iron):
    """Drop any patch whose rectangle would SWALLOW geometry it does not own.

    The stack is bridged across the air gaps between its wires, so a wire the
    wedge clipped (rejected as a non-rectangle, hence not a member) sitting
    BETWEEN two intact wires would end up inside the patch rectangle — its
    outline would then be a segment loop inside Triangle's hole, leaving a
    filled island overlapping the patch.  Same for iron poking into the stack's
    bounding box, and for two patches that overlap.  Any of those → that stack
    keeps the lattice/CDT path."""
    if not cands:
        return []
    keep: List[Dict] = []
    try:
        from shapely import STRtree
        tree = STRtree(coils) if coils else None
    except Exception:
        tree = None
    for p in cands:
        rect = p["rect"]
        own = set(p["wires"])
        bad = False
        if iron is not None:
            try:
                bad = rect.intersection(iron).area > 1e-9
            except Exception:
                bad = True
        if not bad and tree is not None:
            for j in np.atleast_1d(tree.query(rect)).tolist():
                if int(j) in own:
                    continue
                if rect.intersection(coils[int(j)]).area > 1e-9:
                    bad = True
                    break
        if not bad:
            for q in keep:
                if rect.intersection(q["rect"]).area > 1e-9:
                    bad = True
                    break
        if bad:
            log.info("winding patch: stack of %d wires overlaps foreign "
                     "geometry — lattice path for it", len(own))
            continue
        keep.append(p)
    return keep


def _patch_bnd_pitch(members, s: float, iron) -> float:
    """Grading pitch for the patch's outer faces (0 = none).

    The slot air between the stack and the tooth flank is only ~0.1–0.25 mm
    thick.  A patch boundary segment of length L is ENCROACHED by a point d
    away when L > 2d, and Triangle answers encroachment by splitting the
    segment — which the stitch would then have to fan.  Subdividing the outer
    faces at 1.5·d up front keeps the split count at zero and, unlike letting
    Triangle decide, makes the transition IDENTICAL for every slot."""
    if _WIRE_PATCH_BND_F <= 0.0 or iron is None:
        return 0.0
    try:
        from shapely.geometry import Polygon
        u = np.asarray(members[0][1]["u"], float)
        v = np.asarray(members[0][1]["v"], float)
        u0 = min(r["u0"] for _, r in members); u1 = max(r["u1"] for _, r in members)
        v0 = min(r["v0"] for _, r in members); v1 = max(r["v1"] for _, r in members)
        rect = Polygon([u0 * u + v0 * v, u1 * u + v0 * v,
                        u1 * u + v1 * v, u0 * u + v1 * v])
        d = float(rect.exterior.distance(iron))
    except Exception:
        return 0.0
    if not (d > 1e-6):
        return 0.0
    return min(float(s), _WIRE_PATCH_BND_F * d)


def _patch_clear_of_rays(p, rays) -> bool:
    """A patch must stay clear of the sector cut rays: _symmetrize_cuts snaps
    every node within 3e-3 rad of a ray onto the shared radius chain, which
    would drag a patch boundary node off the patch."""
    if not len(rays):
        return True
    xy = np.asarray(p["V"][p["ring"]], float)
    ang = np.arctan2(xy[:, 1], xy[:, 0])
    for th in rays:
        d = np.abs(np.arctan2(np.sin(ang - th), np.cos(ang - th)))
        if float(d.min()) < 6e-3:
            return False
    return True


def _add_free_points(V: np.ndarray, P: np.ndarray,
                     merge_tol: float = 0.006) -> np.ndarray:
    """Append PSLG-free vertices (the wire lattices).  Triangle keeps every input
    vertex, so these become mesh nodes as-is; points landing on an existing node
    are dropped — a duplicate vertex would leave an unreferenced row."""
    P = np.asarray(P, float)
    if not len(P):
        return V
    from scipy.spatial import cKDTree
    keep = cKDTree(V).query(P, distance_upper_bound=merge_tol)[0] > merge_tol
    return np.vstack([V, P[keep]]) if keep.any() else V


def _grid_circle(r: float, n: int, extra=None) -> np.ndarray:
    """Closed circle polyline on the UNIFORM angular grid 2*pi*k/n (k=0..n-1)
    — identical grid the sliding band uses, so nodes coincide with the belt.
    ``extra``: the iron's exact edge angles on this circle (``ring_end_angles``),
    merged in so the circle and the iron share one chain."""
    t = _merge_angles(np.arange(n) * (2.0 * math.pi / n), extra, 2.0 * math.pi / n)
    c = np.c_[r * np.cos(t), r * np.sin(t)]
    return np.vstack([c, c[:1]])


def _merge_angles(grid, extra, step):
    """Grid angles plus ``extra`` (sorted); a grid angle within a quarter step of
    an extra one is dropped, exactly as ``_resample_ring_arcs(exact_ends=True)``
    drops it from the iron run — the circle then follows the iron chain node for
    node and the PSLG has no near-parallel double segment."""
    grid = np.asarray(grid, float)
    if extra is None or not len(extra):
        return grid
    ex = np.mod(np.asarray(extra, float), 2.0 * math.pi)
    d = np.abs(grid[:, None] - ex[None, :])
    d = np.minimum(d, 2.0 * math.pi - d)
    keep = d.min(axis=1) >= 0.25 * step - 1e-12
    return np.sort(np.concatenate([grid[keep], ex]))


def ring_end_angles(geoms, r_ring: float, n_grid: int, tol_mm: float = 1e-6):
    """Angles [0, 2*pi) of the boundary vertices lying ON the circle r_ring that
    are NOT slip-grid nodes: the exact slot-mouth / pole-shoe / pocket edges that
    ``_resample_ring_arcs(exact_ends=True)`` keeps.  Empty in the legacy mode."""
    if not _GAP_EXACT_EDGES:
        return []
    step = 2.0 * math.pi / max(8, int(n_grid))
    out = []
    for g in geoms:
        for gg in getattr(g, "geoms", [g]):
            if getattr(gg, "is_empty", True) or gg.geom_type != "Polygon":
                continue
            for ring in [gg.exterior, *gg.interiors]:
                xy = np.asarray(ring.coords, float)
                r = np.hypot(xy[:, 0], xy[:, 1])
                a = np.mod(np.arctan2(xy[:, 1], xy[:, 0]), 2.0 * math.pi)
                k = a / step
                sel = (np.abs(r - r_ring) < tol_mm) & (np.abs(k - np.round(k)) > 1e-6)
                out.extend(a[sel].tolist())
    if not out:
        return []
    out = np.sort(np.asarray(out))
    keep = np.r_[True, np.diff(out) > 1e-9]
    return out[keep].tolist()


def _radius_span(geom) -> Tuple[float, float]:
    """(min, max) vertex radius over a (Multi)Polygon's exteriors."""
    rmin, rmax = math.inf, 0.0
    for gg in getattr(geom, "geoms", [geom]):
        if getattr(gg, "area", 0.0) < 1e-9:
            continue
        xy = np.asarray(gg.exterior.coords)
        r = np.hypot(xy[:, 0], xy[:, 1])
        rmin = min(rmin, float(r.min())); rmax = max(rmax, float(r.max()))
    return rmin, rmax


def _resample(geom, r_ring: float, n_grid: int, gap: bool = False):
    """Snap every boundary run on r≈r_ring onto the uniform n_grid — reuses the
    solver's own routine so the geo mesh and the belt agree bit-for-bit.
    ``gap=True`` (a belt-facing circle: bore, rotor / sleeve OD) keeps each run's
    END at its exact angle (``_GAP_EXACT_EDGES``); the belt seam takes any node
    set on that circle."""
    from motor_ai_sim.simulation.fem_solver_2d import _resample_ring_arcs
    return _resample_ring_arcs(geom, r_ring, n_grid,
                               exact_ends=bool(gap and _GAP_EXACT_EDGES))


def _build_pslg(lines, merge_tol: float = 0.006) -> Tuple[np.ndarray, np.ndarray]:
    """Node a set of LineStrings into a valid PSLG (unique vertices, unique
    segments, T-junctions resolved by shapely).  Returns (V n*2, S m*2).

    Sub-`merge_tol` (mm) vertex pairs are welded: sharp geometry corners can land
    a fraction of a micron from a resampled node, leaving a ~0.5 µm segment that
    Triangle's angle (`q`) refinement then subdivides toward infinity (1.1 M tris
    on a magnet with no corner fillet).  The 6 µm weld kills those degenerate
    stubs; real features (slip ring ~157 µm pitch, 130 µm wire gaps, fillet arc
    segments ~200 µm) are far larger, so nothing physical — and no gap-ring node —
    is disturbed."""
    from shapely.ops import unary_union
    noded = unary_union(lines)
    vmap: Dict[Tuple[float, float], int] = {}
    verts: List[List[float]] = []
    segs = set()

    def vid(x, y):
        k = (round(x, 4), round(y, 4))
        i = vmap.get(k)
        if i is None:
            i = len(verts); vmap[k] = i; verts.append([x, y])
        return i

    for ls in getattr(noded, "geoms", [noded]):
        xy = np.asarray(ls.coords)
        idx = [vid(x, y) for x, y in xy]
        for a, b in zip(idx[:-1], idx[1:]):
            if a != b:
                segs.add((min(a, b), max(a, b)))
    V = np.array(verts, float)
    S = np.array(sorted(segs), np.int64)
    if len(V) > 1 and len(S):
        from scipy.spatial import cKDTree
        pairs = cKDTree(V).query_pairs(merge_tol)
        if pairs:                                   # union-find weld toward min id
            parent = list(range(len(V)))
            def _find(i):
                while parent[i] != i:
                    parent[i] = parent[parent[i]]; i = parent[i]
                return i
            for a, b in pairs:
                ra, rb = _find(int(a)), _find(int(b))
                if ra != rb:
                    parent[max(ra, rb)] = min(ra, rb)
            roots = np.array([_find(i) for i in range(len(V))])
            uniq, inv = np.unique(roots, return_inverse=True)   # inv[old] = new id
            V = V[uniq]                                         # keep min-id rep
            S = inv[S]                                          # remap segments
            S = S[S[:, 0] != S[:, 1]]                           # drop collapsed
            if len(S):
                S = np.array(sorted({(min(int(a), int(b)), max(int(a), int(b)))
                                     for a, b in S}), np.int64)
    if len(V) > 2 and len(S):
        S = _split_at_t_junctions(V, S, merge_tol)
    return V, S


def _split_at_t_junctions(V: np.ndarray, S: np.ndarray, tol: float) -> np.ndarray:
    """Split every segment at any vertex that lies within `tol` of its INTERIOR.

    WHY (mesh view 2026-09-07, "look at the magnet corners"): the magnet's
    walls are delimited by the iron chain alone (`_air_facing_runs`), so the
    magnet's air-facing run STARTS at a vertex sitting in the middle of the
    iron's straight pocket-wall segment.  shapely's noding only splits a segment
    at a point that is on it in exact arithmetic; a vertex 1e-10 mm off (the
    fillet's tangent point, computed separately from the wall) is left dangling
    inside the segment, and Triangle then answers with a fan of micro-elements
    (391 triangles down to 1e-7 mm² per corner on the large-format machine at 4 mm mesh).
    Splitting the segment at that vertex gives one conforming chain; nothing
    moves (the vertex keeps its coordinates, the split changes the outline by
    less than `tol` = 6 µm)."""
    from scipy.spatial import cKDTree
    A = V[S[:, 0]]; B = V[S[:, 1]]; D = B - A
    L = np.hypot(D[:, 0], D[:, 1])
    tree = cKDTree(V)
    mids = 0.5 * (A + B)
    out: List[Tuple[int, int]] = []
    changed = False
    for si in range(len(S)):
        a, b = int(S[si, 0]), int(S[si, 1])
        l = float(L[si])
        if l <= tol:
            out.append((a, b)); continue
        cand = tree.query_ball_point(mids[si], 0.5 * l + tol)
        cand = [c for c in cand if c != a and c != b]
        if not cand:
            out.append((a, b)); continue
        c = np.asarray(cand, int)
        rel = V[c] - A[si]
        t = (rel @ D[si]) / (l * l)
        perp = np.abs(D[si, 0] * rel[:, 1] - D[si, 1] * rel[:, 0]) / l
        hit = c[(t > tol / l) & (t < 1.0 - tol / l) & (perp < tol)]
        if not len(hit):
            out.append((a, b)); continue
        order = hit[np.argsort(((V[hit] - A[si]) @ D[si]))]
        chain = [a] + [int(h) for h in order] + [b]
        out.extend(zip(chain[:-1], chain[1:]))
        changed = True
    if not changed:
        return S
    return np.array(sorted({(min(p, q), max(p, q)) for p, q in out if p != q}), np.int64)


def _repair_slivers(V, T, n_fixed: int, n_iter: int = 20,
                    in_V=None, in_S=None):
    """Raise triangle quality of an area-only CDT by Laplacian-smoothing the
    FREE interior nodes (guarded against inversion).

    Area-only meshing (no `q`) always builds — even for a razor-sharp magnet
    corner at the OD bridge that would explode `q` refinement — but leaves a few
    slivers.  We repair them the right way (move nodes, don't touch geometry):
    a node is FREE only if it is (a) a Triangle-inserted interior Steiner point
    (index ≥ n_fixed), (b) not on a mesh boundary edge, AND (c) not ON any input
    PSLG segment (pass in_V/in_S).  (c) is what keeps MATERIAL INTERFACES exact:
    a Steiner point that Triangle inserted ON a magnet/iron outline is shared by
    two domains — the outer-boundary test alone missed those, the smoother
    dragged them off the outline and the per-centroid tagging then rendered the
    magnets as jagged staircases.  With the segment pin, only nodes strictly
    inside one material relax.  Each move is rolled back if it would flip an
    incident triangle, so the mesh stays valid and conforming for ANY magnet
    corner radius."""
    V = np.asarray(V, float).copy()
    nV = len(V)
    if nV <= n_fixed or len(T) == 0:
        return V, T
    from collections import defaultdict
    edge_cnt = defaultdict(int)
    nbr = defaultdict(set)
    inc = defaultdict(list)
    for ti, (a, b, c) in enumerate(T):
        for u, v in ((a, b), (b, c), (a, c)):
            edge_cnt[(min(u, v), max(u, v))] += 1
        nbr[a].update((b, c)); nbr[b].update((a, c)); nbr[c].update((a, b))
        inc[a].append(ti); inc[b].append(ti); inc[c].append(ti)
    on_bnd = np.zeros(nV, bool)
    for (u, v), n in edge_cnt.items():
        if n == 1:
            on_bnd[u] = on_bnd[v] = True
    if in_V is not None and in_S is not None and len(in_S):
        # pin Steiner nodes sitting ON an input segment (material interfaces)
        iv = np.asarray(in_V, float)
        A = iv[np.asarray(in_S)[:, 0]]          # (m,2) segment starts
        B = iv[np.asarray(in_S)[:, 1]]          # (m,2) segment ends
        AB = B - A
        L2 = np.maximum((AB * AB).sum(axis=1), 1e-18)
        cand = np.arange(n_fixed, nV)
        for i in cand:
            if on_bnd[i]:
                continue
            P = V[i]
            t = np.clip(((P - A) * AB).sum(axis=1) / L2, 0.0, 1.0)
            proj = A + t[:, None] * AB
            d2 = ((P - proj) ** 2).sum(axis=1)
            if d2.min() < (1e-3) ** 2:          # within 1 µm of a segment → pin
                on_bnd[i] = True
    free = [i for i in range(n_fixed, nV) if not on_bnd[i] and nbr[i]]
    if not free:
        return V, T

    def _neg(i):                      # any incident triangle non-positive?
        for t in inc[i]:
            a, b, c = T[t]
            if ((V[b, 0]-V[a, 0])*(V[c, 1]-V[a, 1])
                    - (V[c, 0]-V[a, 0])*(V[b, 1]-V[a, 1])) <= 1e-11:
                return True
        return False

    nbr_arr = {i: np.fromiter(nbr[i], int) for i in free}
    for _ in range(n_iter):
        for i in free:
            old0, old1 = V[i, 0], V[i, 1]
            c = V[nbr_arr[i]].mean(axis=0)
            V[i, 0], V[i, 1] = c[0], c[1]
            if _neg(i):
                V[i, 0], V[i, 1] = old0, old1
    return V, T


def _min_input_angle_deg(V, S) -> float:
    """Smallest angle between two input segments sharing a vertex, in degrees
    (180 when no vertex has two segments).  Vectorised over the segment list:
    for each vertex the incident segment directions are compared pairwise —
    vertices have at most a handful of segments, so this is O(nS)."""
    try:
        V = np.asarray(V, float)
        S = np.asarray(S, np.int64).reshape(-1, 2)
        if len(S) < 2:
            return 180.0
        inc: dict = {}
        for a, b in S:
            inc.setdefault(int(a), []).append(int(b))
            inc.setdefault(int(b), []).append(int(a))
        best = 180.0
        for v, nb in inc.items():
            if len(nb) < 2:
                continue
            d = V[nb] - V[v]
            n = np.linalg.norm(d, axis=1)
            ok = n > 1e-12
            if ok.sum() < 2:
                continue
            u = d[ok] / n[ok, None]
            c = np.clip(u @ u.T, -1.0, 1.0)
            iu = np.triu_indices(len(u), 1)
            ang = np.degrees(np.arccos(c[iu]))
            if ang.size and ang.min() < best:
                best = float(ang.min())
        return best
    except Exception:  # noqa: BLE001 — a guard must never be the failure
        return 180.0


def _blunt_cusps(V, S, min_deg: float = 3.0, max_drop: int = 12):
    """Remove input cusps by dropping the arc vertex next to each tangent point.

    A fillet arc tangent to a straight wall (the rotor_hole = 1 pocket: magnet
    corner fillet against the straight iron face, 2026-09-06) meets it at the
    arc's first chord angle — 0.5–1° on a finely discretised 2.5 mm fillet.
    Triangle's quality refinement chases such a cusp until it corrupts memory
    (0xC0000005, no traceback).  Dropping the first arc vertex moves the arc
    by less than that chord's sagitta (≤ 0.05 mm here) and opens the angle to
    the next chord's; repeat until the angle clears `min_deg`.  Only a vertex
    with exactly two incident segments (an interior chain point) is ever
    dropped, so region topology cannot change.  Returns (V, S, n_dropped)."""
    # IMPLEMENTATION NOTE: the first version DROPPED arc vertices.  The fillet
    # sliver is a closed lens (wall chord on one side, the arc on the other,
    # cusps at BOTH ends), so dropping its arc points collapsed the lens onto
    # the chord — a duplicated segment and a zero-area region (measured on the
    # large-format machine: 6 drops → 0.000°).  Vertices are now MOVED, never removed: the arc
    # vertex next to the cusp is rotated about the tangent point, away from the
    # wall, until the angle clears `min_deg`.  On a 0.2 mm first chord that is
    # a ≤ 12 µm displacement — below the builder's weld tolerance — and no
    # segment, region or vertex count changes.
    # Measured on that large-format machine input (tri_input_03, 313 vertices): NUDGING the
    # arc vertex to 3.5–10° still segfaults or exhausts Triangle's precision —
    # the wedge stays microns thin at its tip; DROPPING the arc vertices next
    # to the cusp (never past the lens's last chord, so the lens can never
    # collapse onto its wall chord) meshes cleanly at 12 422 triangles even
    # though the lens's far tip keeps its 0.57°.  So: drop, with a collapse
    # guard.  Each drop moves the magnet boundary by less than that chord's
    # sagitta (≤ 0.05 mm on a 2.5 mm fillet).
    V = np.asarray(V, float).copy()
    S = np.asarray(S, np.int64).reshape(-1, 2).copy()
    dropped = 0
    for _ in range(max_drop):
        inc: dict = {}
        for si, (a, b) in enumerate(S):
            inc.setdefault(int(a), []).append((si, int(b)))
            inc.setdefault(int(b), []).append((si, int(a)))
        worst = (min_deg, None)
        for v, nb in inc.items():
            if len(nb) < 2:
                continue
            for i in range(len(nb)):
                for j in range(i + 1, len(nb)):
                    u = V[nb[i][1]] - V[v]
                    w = V[nb[j][1]] - V[v]
                    nu, nw = np.linalg.norm(u), np.linalg.norm(w)
                    if nu < 1e-12 or nw < 1e-12:
                        continue
                    ang = math.degrees(math.acos(max(-1.0, min(1.0, float(u @ w) / (nu * nw)))))
                    if ang < worst[0]:
                        worst = (ang, (v, nb[i], nb[j]))
        if worst[1] is None:
            break
        v, (si_a, a), (si_b, b) = worst[1]
        # drop the CLOSER endpoint that is an interior chain point (degree 2):
        # the arc's first vertex; the wall's far vertex is a real corner
        cands = [(np.linalg.norm(V[x] - V[v]), x, si) for si, x in ((si_a, a), (si_b, b))
                 if len(inc.get(x, [])) == 2]
        if not cands:
            break
        _, x, si_vx = min(cands)
        (si_other, c) = [t for t in inc[x] if t[0] != si_vx][0]
        if c in (a, b, v):
            break            # the next chord IS the lens's other edge: collapse
        keep = np.ones(len(S), bool)
        keep[si_vx] = False
        keep[si_other] = False
        S = np.vstack([S[keep], [[v, c]]])
        V = np.delete(V, x, axis=0)
        S = np.where(S > x, S - 1, S)
        dropped += 1
    return V, S, dropped


def _triangulate_gmsh(A: Dict, area: float, regions, rotor_bridge: bool):
    """The gmsh CDT backend (geo_mesh_gmsh) on the already cusp-guarded PSLG.

    Same inputs and output contract as the Triangle branch below.  On the
    rotor cell the Triangle path accepted a capped q-mesh or fell back to an
    area-only mesh + guarded smoothing; gmsh has no refinement cascade to cap,
    so the mesh is taken as built and only a sliver-ridden bulk (p99.5 aspect
    over the rotor bulk gate) gets the same guarded interior smoothing."""
    from motor_ai_sim.simulation.geo_mesh_gmsh import triangulate_gmsh
    return _rotor_bulk_gate(A, triangulate_gmsh, area, regions, rotor_bridge,
                            "gmsh")


def _triangulate_netgen(A: Dict, area: float, regions, rotor_bridge: bool):
    """The netgen CDT backend (geo_mesh_netgen): same contract and the same
    rotor bulk gate as the gmsh backend."""
    from motor_ai_sim.simulation.geo_mesh_netgen import triangulate_netgen
    return _rotor_bulk_gate(A, triangulate_netgen, area, regions, rotor_bridge,
                            "netgen")


def _rotor_bulk_gate(A: Dict, cdt, area: float, regions, rotor_bridge: bool,
                     name: str):
    V = A["vertices"]
    S = A["segments"]
    Vo, To = cdt(V, S, area, hole_pts=A.get("holes"),
                 regions=regions if regions is not None and len(regions) else None,
                 budget=_TRI_BUDGET["v"],
                 fixed_segments=A.get("fixed_segments"),
                 segment_sizes=A.get("segment_sizes"))
    if rotor_bridge and len(To):
        _ar, _ = _aspect_arr(Vo, To)
        _p995 = float(np.percentile(_ar, 99.5))
        log.info("rotor %s: %d tris ARmax=%.0f p99.5=%.1f", name, len(To),
                 float(_ar.max()), _p995)
        if _p995 > _ROTOR_AR_BULK:
            return _repair_slivers(Vo, To, n_fixed=len(V), in_V=V, in_S=S,
                                   n_iter=60)
    return Vo, To


# ── CDT backend selection ────────────────────────────────────────────────────
# MOTOR_AI_SIM_GEO_CDT = auto (default) | netgen | gmsh.  auto = netgen since
# the owner's decision of 2026-10-01 (LGPL, in-process next to MKL/PARDISO;
# docs/MESHER_NETGEN_2026-09-30.md).  gmsh (GPL) stays selectable but is never
# the default and never a fallback, and it always runs OUT OF PROCESS in the
# gmsh worker (gmsh_worker.py, owner 2026-10-03).  Triangle (non-commercial
# licence) was removed on 2026-10-03.  A Netgen failure is a mesh reject.
# `set_cdt_backend` overrides per process (tests, the mesher comparison).
# Every other step of the geometry mesher is shared, so switching the backend
# changes ONLY the triangulation of the PSLG.
_CDT_OVERRIDE: Dict[str, Optional[str]] = {"v": None}
CDT_BACKENDS = ("netgen", "gmsh")


def set_cdt_backend(name: Optional[str]) -> None:
    if name not in (None, "auto") + CDT_BACKENDS:
        raise ValueError("CDT backend must be auto, netgen or gmsh, not %r"
                         % (name,))
    _CDT_OVERRIDE["v"] = None if name in (None, "auto") else name


#: The gmsh release the gmsh backend was validated on (requirements.txt pin,
#: docs/MESHER_COMPARISON_2026-09-29.md).  Another release still runs — the
#: semantic tests define compatibility — but provenance flags it.
GMSH_VALIDATED = "4.15.2"

_GMSH_HANDSHAKE: Dict[str, Optional[str]] = {}


def _require_gmsh() -> str:
    """Fail closed with an actionable message when the gmsh WORKER cannot
    load gmsh.  gmsh is never imported in this process (licence: GPL next to
    MKL); the check is one handshake with the worker, cached per process."""
    if _GMSH_HANDSHAKE.get("version"):
        return str(_GMSH_HANDSHAKE["version"])
    from motor_ai_sim.simulation import gmsh_worker
    try:
        info = gmsh_worker.handshake()
    except Exception as e:  # noqa: BLE001 — ImportError, missing libGLU, ...
        raise RuntimeError(
            "geometry-driven mesh on the gmsh CDT backend (MOTOR_AI_SIM_GEO_CDT={}) "
            "needs the gmsh worker, but it cannot load gmsh: {}: {}. Install it "
            "with `pip install gmsh=={}` (Linux also needs libglu1-mesa and "
            "libxcursor1), or use the default backend (netgen)."
            .format(os.environ.get("MOTOR_AI_SIM_GEO_CDT", "auto"),
                    type(e).__name__, e, GMSH_VALIDATED)) from e
    ver = info.get("gmsh_version") or "?"
    _GMSH_HANDSHAKE["version"] = str(ver)
    return str(ver)


def _require_netgen() -> str:
    """Fail closed with an actionable message when netgen cannot be loaded.
    Nothing falls back to gmsh: the caller gets a mesh reject."""
    from motor_ai_sim.simulation.geo_mesh_netgen import NETGEN_VALIDATED
    try:
        import netgen  # noqa: F401
        import netgen.occ  # noqa: F401
        return str(getattr(netgen, "__version__", "?"))
    except Exception as e:  # noqa: BLE001 — ImportError, missing OCCT libs, ...
        raise RuntimeError(
            "geometry-driven mesh needs netgen (the default CDT backend since "
            "2026-10-01; MOTOR_AI_SIM_GEO_CDT={}) but netgen cannot be loaded: "
            "{}: {}. Install it with `pip install netgen-mesher=={}` (Linux). "
            "On a Windows development machine netgen's DLLs are blocked by "
            "App Control / WDAC: run the API and the solves under WSL2 or on "
            "the server. No backend is chosen automatically."
            .format(os.environ.get("MOTOR_AI_SIM_GEO_CDT", "auto"),
                    type(e).__name__, e, NETGEN_VALIDATED)) from e


def cdt_provenance() -> Dict[str, Optional[str]]:
    """Backend + library versions for the solve's provenance record."""
    be = cdt_backend()
    out: Dict[str, Optional[str]] = {"backend": be}
    # versions are read from the package metadata: importing gmsh (GPL) just
    # to print its version would load it into a process that runs Netgen + MKL
    try:
        from importlib.metadata import version as _pkg_version
        out["gmsh"] = str(_pkg_version("gmsh"))
    except Exception:  # noqa: BLE001
        out["gmsh"] = None
    from motor_ai_sim.simulation.geo_mesh_netgen import (NETGEN_VALIDATED,
                                                         netgen_version)
    out["netgen"] = netgen_version()
    if be == "gmsh":
        out["gmsh_process"] = "worker"
        if out["gmsh"] != GMSH_VALIDATED:
            out["note"] = "gmsh {} differs from the validated {}".format(
                out["gmsh"], GMSH_VALIDATED)
    if be == "netgen" and out["netgen"] != NETGEN_VALIDATED:
        out["note"] = "netgen {} differs from the validated {}".format(
            out["netgen"], NETGEN_VALIDATED)
    return out


def mesher_provenance(build_mesher: Optional[str]) -> Dict[str, Optional[str]]:
    """The `mesher` record of a result: which mesher built the halves (the
    build trace: geo_cdt/<backend>, iron_template or gmsh_occ) plus the CDT
    backend and library versions.  Never raises: provenance must not break a
    finished solve."""
    out: Dict[str, Optional[str]] = {"build": build_mesher}
    try:
        out.update(cdt_provenance())
    except Exception as e:  # noqa: BLE001
        out["provenance_error"] = "%s: %s" % (type(e).__name__, e)
    return out


def cdt_backend() -> str:
    """'netgen' or 'gmsh' — the backend the next triangulation uses.

    Fail-closed policy (docs/MESHER_TRANSITION.md): a selected backend that is
    unavailable raises with an actionable message; a netgen (gmsh) meshing
    failure raises NetgenCDTError (GmshCDTError); nothing silently falls back
    to a different mesher."""
    want = _CDT_OVERRIDE["v"] or (os.environ.get("MOTOR_AI_SIM_GEO_CDT", "auto")
                                  .strip().lower() or "auto")
    if want == "gmsh":
        _require_gmsh()
        return "gmsh"
    if want == "netgen":
        _require_netgen()
        return "netgen"
    if want == "triangle":
        raise ValueError("MOTOR_AI_SIM_GEO_CDT=triangle: the Triangle backend was "
                         "removed on 2026-10-03 (non-commercial licence). Use the "
                         "default (netgen); on Windows run under WSL2 or on the "
                         "server.")
    if want != "auto":
        raise ValueError("MOTOR_AI_SIM_GEO_CDT must be auto, netgen or gmsh, "
                         "not %r" % want)
    # Owner 2026-10-01: netgen is the default backend; gmsh stays selectable
    # (MOTOR_AI_SIM_GEO_CDT=gmsh) and is never a fallback.
    _require_netgen()
    return "netgen"


def _triangulate(V, S, area: float, quality: int = _Q, hole: bool = True,
                 regions=None, hole_pts=None, no_bnd_steiner: bool = False,
                 rotor_bridge: bool = False, extra_holes=None):
    """CDT of the region.  `hole=True` puts a marker at the origin so the inner
    disk is emptied (stator half: the bore opens onto the rotor space);
    `hole=False` meshes solid to the centre (rotor half: the shaft is a real
    DOM_SHAFT region, exactly as the tensor template treats it).  `hole_pts`
    (N*2) overrides with explicit hole markers — a sector uses one inside the
    removed inner disk, at the wedge mid-angle rather than the origin.

    `regions` (N*4 [x, y, marker, max_area]) enables PER-REGION target areas —
    iron/coils/magnets stay fine while the open air (outer air, shaft, slot
    pockets) is coarsened to its own size.  Every region MUST be seeded (the
    'Aa' flags impose no global cap), so callers derive the seeds from the real
    polygons.  Without regions, a single global max-area is used."""
    A = dict(vertices=V, segments=S)
    if hole_pts is not None:
        A["holes"] = np.asarray(hole_pts, float)
    elif hole:
        A["holes"] = np.array([[0.0, 0.0]])
    if extra_holes is not None and len(extra_holes):
        # the structured winding patches: Triangle must stop ON their boundary
        # segments and leave the interior to the patch mesh
        _eh = np.asarray(extra_holes, float).reshape(-1, 2)
        A["holes"] = (np.vstack([A["holes"], _eh]) if "holes" in A else _eh)
    # -Y (no_bnd_steiner): forbid Steiner points ON the input boundary/segments.
    # Sector meshes seed the two radial cuts with an IDENTICAL node set; without
    # -Y, Triangle re-splits each cut independently → they diverge → broken
    # anti-periodic weld.  Interior points are still inserted to meet area/quality.
    _Y = "Y" if no_bnd_steiner else ""
    # CUSP GUARD (2026-09-06).  A magnet corner fillet is TANGENT to the straight
    # pocket wall (rotor_hole = 1 build), so the pocket-air sliver between them
    # is a cusp: two input segments meeting at ~0°.  Triangle's quality
    # refinement with boundary splitting allowed (plain -Y or none) can chase
    # that cusp until it corrupts its own memory — the large-format machine sweep point
    # air_gap 2.6 / magnet_height 24 died with an ACCESS VIOLATION (0xC0000005,
    # no Python traceback) inside `triangulate("pq20AaS6000Y")` on a PSLG whose
    # smallest input angle was 0.575°; the same input under -YY (no Steiner
    # point on ANY segment) meshes in 938 triangles.  Detect the cusp from the
    # input itself and switch to -YY only then, so every other machine keeps
    # the mesh it had.  Threshold 3°: Triangle's own manual warns below ~5°,
    # and real fillet-to-wall tangencies read 0–1°.
    _cusp_deg = _min_input_angle_deg(V, S)
    if _cusp_deg < 3.0:
        # First choice: blunt the cusp (sub-tolerance change of the arc, no
        # region change) so the mesh keeps its boundary Steiner points — -YY
        # would leave the 24 mm magnet sides unsplit and the bordered Newton
        # then fails on the slivers (measured: 22 its, rrel 9e-2).
        V, S, _nd = _blunt_cusps(V, S, 6.0)
        A["vertices"] = V
        A["segments"] = S
        _cusp2 = _min_input_angle_deg(V, S)
        # The lens's far tip may keep its cusp (the collapse guard stops
        # there); measured, Triangle meshes that fine once the near tip is
        # blunted.  -YY (no Steiner point on any segment) is kept as the last
        # resort for an input where NOTHING could be dropped — it leaves the
        # magnet sides unsplit and the bordered Newton then struggles.
        log.info("triangulate: %.2f deg input cusp — dropped %d arc vertex(es) "
                 "→ %.2f deg%s", _cusp_deg, _nd, _cusp2,
                 "" if _nd else "; nothing droppable, refining with -YY")
        if not _nd:
            _Y = "YY"
    if rotor_bridge:
        V, S, _fixed, _sizes = _plan_graded_rotor_interfaces(
            V, S, area, regions=regions, holes=A.get("holes", ()))
        A["vertices"] = V
        A["segments"] = S
        A["fixed_segments"] = _fixed
        A["segment_sizes"] = _sizes
    _be = cdt_backend()
    if _be == "gmsh":
        return _triangulate_gmsh(A, area, regions, rotor_bridge)
    return _triangulate_netgen(A, area, regions, rotor_bridge)


def _plan_graded_rotor_interfaces(V, S, area, regions=None, holes=()):
    """Lazy import keeps the ordinary geometry path free of backend imports."""
    from motor_ai_sim.simulation.rotor_interface_grading import (
        plan_rotor_interfaces)
    return plan_rotor_interfaces(V, S, area, regions=regions, holes=holes)


def _air_parts(annulus_poly, iron, embedded):
    """The air sub-regions of `annulus_poly` = annulus minus iron minus the
    embedded solids (coils or magnets) — one shapely part per connected air
    pocket, so each can be seeded with its own (coarse) target area."""
    from shapely.ops import unary_union
    air = annulus_poly.difference(iron)
    if embedded:
        air = air.difference(unary_union(embedded))
    return [g for g in getattr(air, "geoms", [air])
            if getattr(g, "area", 0.0) > 1e-9]


def _aspect_arr(V, T):
    p0, p1, p2 = V[T[:, 0]], V[T[:, 1]], V[T[:, 2]]
    a = np.linalg.norm(p1 - p0, axis=1)
    b = np.linalg.norm(p2 - p1, axis=1)
    c = np.linalg.norm(p0 - p2, axis=1)
    s = 0.5 * (a + b + c)
    area = np.sqrt(np.maximum(s * (s - a) * (s - b) * (s - c), 0.0))
    longest = np.maximum.reduce([a, b, c])
    ar = longest / np.maximum(2 * area / longest, 1e-12)
    return ar, area


def _aspect_stats(V, T):
    ar, area = _aspect_arr(V, T)
    return float(ar.max()), float(area.min())


def _weld_outline(g, target, tol: float = 0.01):
    """Snap polygon `g` onto `target`'s boundary, then PROJECT any residual
    vertex that still sits 0 < d < tol off the boundary onto it.  shapely's
    snap only moves vertices onto the other chain's VERTICES (within tol) —
    a vertex 4-5 um off a long iron SEGMENT survives it, and that point-to-
    segment offset is exactly the um-zipper that forces a micro-triangle
    cluster (seen at the magnet's TOP corner where the pocket wall meets the
    resampled OD run).  After projection the vertex lies ON the segment, so
    the PSLG noding splits the segment there — one conforming chain."""
    from shapely.geometry import Point, Polygon as _P
    from shapely.ops import snap as _s
    g = _s(g, target, tol)
    bnd = target.boundary if hasattr(target, "boundary") else target
    out = []
    changed = False
    for x, y in list(g.exterior.coords)[:-1]:
        pt = Point(x, y)
        d = bnd.distance(pt)
        if 1e-9 < d < tol:
            pr = bnd.interpolate(bnd.project(pt))
            # prefer an EXISTING target vertex when the projection lands within
            # the PSLG weld tolerance of one — a projected point a few um from
            # a vertex creates a micro-segment after noding (degenerate tris)
            best = None
            bd = 0.008
            for ls in getattr(bnd, "geoms", [bnd]):
                for vx, vy in ls.coords:
                    dv = ((vx - pr.x) ** 2 + (vy - pr.y) ** 2) ** 0.5
                    if dv < bd:
                        bd = dv
                        best = (vx, vy)
            out.append(best if best is not None else (pr.x, pr.y))
            changed = True
        else:
            out.append((x, y))
    if not changed:
        return g
    gg = _P(out, [list(h.coords) for h in g.interiors])
    return gg if gg.is_valid and not gg.is_empty else g


def _air_facing_runs(g, target, tol: float = 0.01):
    """Runs of a (welded) magnet outline that do NOT coincide with the iron
    boundary.  The shared pocket walls already exist in the iron chain with
    ONE sampling; adding the magnet's independently-discretised copy of the
    same wall interleaves two point sets -> 10-30 um noded segments -> ~2 300
    micro-triangles per corner under q20.  Only the magnet's air-facing edges
    are added; the walls are delimited by the iron chain alone."""
    from shapely.geometry import Point
    bnd = target.boundary if hasattr(target, "boundary") else target
    pts = list(g.exterior.coords)
    runs, cur = [], []
    for (x1, y1), (x2, y2) in zip(pts[:-1], pts[1:]):
        mid = Point(0.5 * (x1 + x2), 0.5 * (y1 + y2))
        if bnd.distance(mid) > tol:
            if not cur:
                cur = [(x1, y1)]
            cur.append((x2, y2))
        else:
            if len(cur) >= 2:
                runs.append(cur)
            cur = []
    if len(cur) >= 2:
        runs.append(cur)
    return runs


def _defeature_iron(steel):
    """Chord-clip razor corners of the rotor iron: any ring vertex with an
    interior angle < ~15 deg (e.g. a 0-fillet magnet corner meeting the OD)
    is replaced by TWO points 0.25 mm along its edges — one straight cut, no
    arcs, no near-coincident chains (a morphological opening produced those
    and they meshed into zero-area slivers against the magnet outline).  The
    trimmed tip becomes air; 0.25 mm is the smallest honest feature at the
    0.3 mm minimum element.  Runs BEFORE the slip-grid resample."""
    from shapely.geometry import Polygon as _P, MultiPolygon as _MP
    import numpy as _np

    def _clip_ring(coords):
        pts = _np.asarray(coords[:-1], float)      # drop closing dup
        n = len(pts)
        if n < 4:
            return coords
        out = []
        for i in range(n):
            p0, p1, p2 = pts[i - 1], pts[i], pts[(i + 1) % n]
            a = p0 - p1
            b = p2 - p1
            la = float(_np.hypot(*a)); lb = float(_np.hypot(*b))
            if la < 1e-9 or lb < 1e-9:
                out.append(p1); continue
            cosang = float(_np.clip(_np.dot(a, b) / (la * lb), -1.0, 1.0))
            ang = _np.degrees(_np.arccos(cosang))
            if ang < 15.0:                          # razor tip -> chord cut
                d = min(0.25, 0.45 * la, 0.45 * lb)
                out.append(p1 + a / la * d)
                out.append(p1 + b / lb * d)
            else:
                out.append(p1)
        return [tuple(q) for q in out] + [tuple(out[0])]

    try:
        parts = list(getattr(steel, "geoms", [steel]))
        clipped = []
        for g in parts:
            ext = _clip_ring(list(g.exterior.coords))
            ints = [_clip_ring(list(h.coords)) for h in g.interiors]
            gg = _P(ext, ints)
            if not gg.is_valid:
                gg = gg.buffer(0)
            if gg.is_empty:
                return steel
            clipped.append(gg)
        outp = _MP(clipped) if len(clipped) > 1 else clipped[0]
        loss = 1.0 - outp.area / max(steel.area, 1e-12)
        if 0.0 <= loss < 0.005:
            return outp
    except Exception:
        pass
    return steel


def _collapse_slivers(V, T, keep_r=(), area_tol=1e-10, r_guard=0.05):
    """Weld ZERO-AREA sliver triangles by collapsing their shortest edge.

    Near-coincident boundary chains (defeatured iron wall vs the exact magnet
    outline) mesh into zero-area slivers; skfem then assembles 1/area -> inf
    (the 'array must not contain infs or NaNs' crash).  Deleting such a tri
    would leave an unwelded crack — collapsing its shortest edge (merge one
    node into the other) removes the sliver AND welds the chains.  Nodes
    within r_guard (mm) of any radius in keep_r (slip/shaft grid rings, welded
    later BY IDENTITY) are never moved.
    """
    V = np.asarray(V, float).copy()
    T = np.asarray(T, np.int64).copy()
    keep_r = tuple(float(r) for r in keep_r)
    for _ in range(6):
        p0, p1, p2 = V[T[:, 0]], V[T[:, 1]], V[T[:, 2]]
        ar2 = np.abs((p1[:, 0] - p0[:, 0]) * (p2[:, 1] - p0[:, 1])
                     - (p2[:, 0] - p0[:, 0]) * (p1[:, 1] - p0[:, 1]))
        bad = np.where(ar2 < area_tol)[0]
        if bad.size == 0:
            break
        rad = np.hypot(V[:, 0], V[:, 1])
        pinned = np.zeros(len(V), bool)
        for r in keep_r:
            pinned |= np.abs(rad - r) < r_guard
        remap = np.arange(len(V))
        for ti in bad:
            a, b, c = T[ti]
            e = [(np.hypot(*(V[u] - V[v])), u, v)
                 for u, v in ((a, b), (b, c), (a, c))]
            e.sort()
            for _, u, v in e:
                u, v = int(remap[u]), int(remap[v])
                if u == v:
                    break                     # already collapsed this round
                if pinned[v] and pinned[u]:
                    continue                  # both protected — try next edge
                if pinned[v]:
                    u, v = v, u               # merge the free node into pinned
                remap[remap == v] = u
                break
        T = remap[T]
        good = ~((T[:, 0] == T[:, 1]) | (T[:, 1] == T[:, 2]) | (T[:, 0] == T[:, 2]))
        T = T[good]
    return V, T


# ── half meshers ─────────────────────────────────────────────────────────────
def _mesh_stator_half(polys: Dict, r_bore: float, r_out_iron: float,
                      r_outer: float, n_slip: int, area: float, air_mm: float,
                      quality: int, r2_band: float = 0.0,
                      part_area: Optional[Dict] = None, coil_rel: float = 0.0):
    """Stator half — structured winding patches first, plain lattice on retry."""
    try:
        return _stator_half_impl(polys, r_bore, r_out_iron, r_outer, n_slip,
                                 area, air_mm, quality, r2_band, part_area,
                                 patch=True, coil_rel=coil_rel)
    except _PatchError as e:
        log.warning("winding patch not stitchable (%s) — lattice fallback", e)
        return _stator_half_impl(polys, r_bore, r_out_iron, r_outer, n_slip,
                                 area, air_mm, quality, r2_band, part_area,
                                 patch=False, coil_rel=coil_rel)


def _stator_half_impl(polys: Dict, r_bore: float, r_out_iron: float,
                      r_outer: float, n_slip: int, area: float, air_mm: float,
                      quality: int, r2_band: float = 0.0,
                      part_area: Optional[Dict] = None, patch: bool = True,
                      coil_rel: float = 0.0):
    """(V mm, T) for the stator annulus [r_bore, r_outer].

    The winding is meshed as the REAL CadQuery conductors — the actual
    per-wire rectangles, NOT a synthetic block: the boundaries fed to the CDT
    are the true copper outlines, so the mesh conforms to the winding geometry
    exactly (the slot-air gaps between wires stay air).  The ~1um enamel/liner
    is skipped for the magnetic solve (it is mu_0 = air); the 0.13mm inter-wire
    gaps mesh cleanly, so `q` does not blow up (only the sub-um insulation did).

    Iron and conductors mesh at `area`; every AIR pocket (slot air + the outer
    air ring) gets its own coarse `air_area` seed so the far field isn't meshed
    as finely as the iron."""
    from shapely.geometry import LineString, Polygon
    _pa = part_area or {}
    a_iron = float(_pa.get("stator", area))                # per-part override
    iron = _resample(polys["stator"], r_bore, n_slip, gap=True)   # bore → slip grid
    _bore_ex = ring_end_angles([iron], r_bore, n_slip)
    coils = [w for w in (polys.get("coils") or []) if w is not None and not w.is_empty]
    _c_rings, _c_pts, _c_seeds, _c_patch = _coil_pslg(
        coils, _pa.get("coil"), area, patch=patch, iron=iron,
        coil_rel=coil_rel)

    lines = []

    def add(coords):
        r = _snap_ring(coords)
        if len(r) >= 3:
            lines.append(LineString(r))

    for gg in getattr(iron, "geoms", [iron]):
        if getattr(gg, "area", 0.0) < 1e-9:
            continue
        add(gg.exterior.coords)
        for hole in gg.interiors:
            add(hole.coords)
    for r in _c_rings:                                     # REAL conductors
        add(r)
    air_area = max(area, 0.4330 * air_mm * air_mm)          # coarse air cell
    add(_grid_circle(r_bore, n_slip, _bore_ex))             # bore (slip grid)
    if 0.0 < r2_band < r_bore - 1e-6:
        add(_grid_circle(r2_band, n_slip))                  # moving-band R2
    # the FAR-FIELD outer circle is not a belt boundary, so discretise it at the
    # air size — otherwise a fine outer ring caps how coarse the air can get.
    add(_grid_circle(r_outer, max(48, int(2 * math.pi * r_outer / max(1.0, air_mm)))))
    V, S = _build_pslg(lines)
    V = _add_free_points(V, _c_pts)                          # wire lattices

    # region seeds: iron + each conductor fine; each air pocket coarse
    ann = Polygon(_grid_circle(r_outer, 360)[:-1]).difference(
          Polygon(_grid_circle(r_bore, n_slip)[:-1]))
    # the patch rectangles are holes for the CDT, so the air pockets must be
    # taken AROUND them — else a pocket's representative point lands inside a
    # patch and the real remaining slot air is left unseeded (no area cap).
    _emb = coils + [p["rect"] for p in _c_patch]
    _air_reg = [[*a.representative_point().coords[0], 3, air_area]
                for a in _air_parts(ann, iron, _emb)]
    if 0.0 < r2_band < r_bore - 1e-6:
        # gap-air annulus [R2, bore] — FINE (it carries the gap field)
        _air_reg += [[0.5 * (r2_band + r_bore), 0.0, 4, area]]
    reg = _seeds(_air_reg,
                 [[*iron.representative_point().coords[0], 1, a_iron]] + _c_seeds)
    V, T = _triangulate(V, S, area, quality, regions=reg,
                        extra_holes=[p["hole"] for p in _c_patch])
    V, T, _st = _stitch_patches(V, T, _c_patch)
    if _c_patch:
        log.info("winding patch: %d stitched, %d Triangle segment splits fanned",
                 _st["n_patch"], _st["n_split"])
    return V, T


def _shaft_bore_r(polys: Dict, r_shaft: float) -> float:
    """Inner radius (mm) of the CadQuery shaft TUBE — 0.0 for a solid shaft.

    The shaft CadQuery builds is a hollow tube (rotor_inner_radius −
    shaft_height .. rotor_inner_radius); the bore inside it is AIR.  Meshing the
    whole inner disk as ONE DOM_SHAFT region handed the eddy solve ~7x the
    conductive section the machine has (150 mm: 5425 mm² of "aluminium" for a
    756 mm² tube), so the shaft eddy tile billed metal that does not exist.

    The bore is read off the polygon rather than off `shaft_inner_radius` so the
    meshed conductor is exactly the section the mass model bills (masses.py
    measures the same polygon)."""
    g = (polys or {}).get("shaft")
    if g is None or getattr(g, "is_empty", True):
        return 0.0
    r_in = 0.0
    for sub in getattr(g, "geoms", [g]):
        for h in getattr(sub, "interiors", []):
            c = np.asarray(h.coords, float)
            if len(c):
                r_in = max(r_in, float(np.hypot(c[:, 0], c[:, 1]).max()))
    return r_in if 1e-6 < r_in < r_shaft - 1e-3 else 0.0


def _sleeve_radii(polys: Dict) -> Tuple[float, float]:
    """(ID, OD) of the retaining ring in mm, or (0.0, 0.0) when there is none.

    Read off the POLYGON, not off a parameter: the mesh has to conform to the
    ring the CAD actually built, and `sleeve_r_mm` is only a convenience the
    builder happens to carry (a clipped sector's polys drop it).
    """
    g = polys.get("sleeve")
    if g is None or getattr(g, "is_empty", True):
        return 0.0, 0.0
    # NOT _radius_span: that reads EXTERIORS only, and the sleeve is an ANNULUS
    # whose inner radius lives on the HOLE ring — so it would answer
    # (r_out, r_out), the ring would look degenerate, and the region would be
    # silently dropped from the mesh (which is exactly what happened first
    # time: the solve ran, the field was right, and the sleeve loss came back
    # as a clean 0.0000 W).
    r_lo, r_hi = math.inf, 0.0
    for gg in getattr(g, "geoms", [g]):
        if getattr(gg, "area", 0.0) < 1e-9:
            continue
        for ring in [gg.exterior] + list(gg.interiors):
            xy = np.asarray(ring.coords)
            if not len(xy):
                continue
            rr = np.hypot(xy[:, 0], xy[:, 1])
            r_lo = min(r_lo, float(rr.min()))
            r_hi = max(r_hi, float(rr.max()))
    if not (r_hi > r_lo > 0.0):
        return 0.0, 0.0
    return float(r_lo), float(r_hi)


# ── conductor SKIN LAYER: a structured boundary-layer patch in the shaft ─────
# A solid, conductive (and on most machines magnetic) shaft carries its eddy
# current in a skin layer δ = sqrt(2/(ω μ σ)) under the surface that faces the
# rotor iron — 0.05-0.5 mm on a 42CrMo4 shaft at the rotor-frame slot frequency.
# The CDT meshes the tube wall at half its thickness (2.5 mm cells on the reference motor's
# 5 mm wall, 3.3 mm chords on its OD), i.e. 5-50 δ per element: the current
# cannot be represented where it flows and the solved σE² reads LOW (1-D P2
# check: 17 δ-thick cells give 0.48 of the exact surface loss, one-δ cells
# +0.3 %).  Triangle cannot build the thin graded layers the skin needs — its
# quality refinement would split them into a cascade — so the wall is meshed
# OUTSIDE Triangle as a structured patch of concentric layers (first layer
# h1 at the OD, growing geometrically to a cap) and stitched to the CDT by node
# identity on its two arcs, exactly like the winding patches.  The spec comes
# from the solver (`skin_layer_spec`, which knows σ, μ and the frequencies);
# the mesher only builds what it is told.  No spec → the previous mesh,
# bit-for-bit.
def skin_layer_radii(r_out: float, r_in: float, h1: float, growth: float,
                     h_max: float) -> np.ndarray:
    """Descending ring radii r_out = r_0 > r_1 > … > r_n = r_in (mm).

    Layer k (from the surface) is ``h1·growth**k`` thick, capped at ``h_max``;
    once capped the layers stay ``h_max`` down to ``r_in``.  The remainder that
    does not fill a whole layer is merged into the last layer when it is thinner
    than half of it (no sliver layer), otherwise kept as its own layer."""
    t_tot = float(r_out) - float(r_in)
    if not (t_tot > 0.0):
        return np.array([float(r_out)])
    h = max(float(h1), 1e-6)
    g = max(float(growth), 1.0)
    hm = max(float(h_max), h)
    x = [0.0]
    while x[-1] + h < t_tot - 1e-9:
        x.append(x[-1] + h)
        h = min(h * g, hm)
    if len(x) > 1 and (t_tot - x[-1]) < 0.5 * (x[-1] - x[-2]):
        x.pop()
    x.append(t_tot)
    return float(r_out) - np.asarray(x, float)


def _skin_patch(radii, n_theta: int, span: float, full_ring: bool) -> Dict:
    """Structured layers between the ring radii (descending, radii[0] = the
    conductor surface), ``n_theta`` equal angular cells over [0, span].

    Returns dict(V mm, T, loops, arc) — `loops` are the closed boundary loops
    (node ids), `arc[i]` marks the nodes on the first and last ring, the only
    ones that have a CDT counterpart.  On a sector the two radial sides sit
    EXACTLY on the cut rays (θ = 0 at (r, 0), θ = span at (r cos, r sin) — the
    same arithmetic `_symmetrize_cuts` uses), so the anti-periodic pairing and
    the cell-to-cell weld find clone-identical radii there."""
    radii = np.asarray(radii, float)
    L = len(radii)
    n = max(1, int(n_theta))
    nj = n if full_ring else n + 1
    cs, ss = math.cos(span), math.sin(span)
    V = np.zeros((L * nj, 2))
    for i, r in enumerate(radii):
        for j in range(nj):
            if not full_ring and j == 0:
                V[i * nj + j] = (r, 0.0)
            elif not full_ring and j == n:
                V[i * nj + j] = (r * cs, r * ss)
            else:
                th = j * span / n
                V[i * nj + j] = (r * math.cos(th), r * math.sin(th))

    def nid(i, j):
        return i * nj + (j % nj)

    tri = []
    for i in range(L - 1):
        for j in range(n):
            a, b = nid(i, j), nid(i, j + 1)
            c, d = nid(i + 1, j + 1), nid(i + 1, j)
            if (i + j) % 2 == 0:
                tri.append((a, b, c)); tri.append((a, c, d))
            else:
                tri.append((a, b, d)); tri.append((b, c, d))
    T = np.asarray(tri, np.int64).reshape(-1, 3)
    p0, p1, p2 = V[T[:, 0]], V[T[:, 1]], V[T[:, 2]]
    neg = ((p1[:, 0] - p0[:, 0]) * (p2[:, 1] - p0[:, 1])
           - (p2[:, 0] - p0[:, 0]) * (p1[:, 1] - p0[:, 1])) < 0.0
    T[neg] = T[neg][:, [0, 2, 1]]
    arc = np.zeros(len(V), bool)
    arc[[nid(0, j) for j in range(nj)]] = True
    arc[[nid(L - 1, j) for j in range(nj)]] = True
    if full_ring:
        loops = [[nid(0, j) for j in range(n)],
                 [nid(L - 1, j) for j in range(n)]]
    else:
        loops = [[nid(0, j) for j in range(n + 1)]
                 + [nid(i, n) for i in range(1, L)]
                 + [nid(L - 1, j) for j in range(n - 1, -1, -1)]
                 + [nid(i, 0) for i in range(L - 2, 0, -1)]]
    return dict(V=V, T=T, loops=loops, arc=arc, radii=radii, n_theta=n)


def _stitch_skin_patch(V, T, patch, tol: float = 6e-3):
    """Merge a skin patch into the CDT output (V mm, T) by node identity on its
    two ARCS.  Triangle got both arcs as input segments and a hole marker inside
    the patch, so the CDT stops on them and every arc node is a CDT node; a node
    Triangle additionally put on an arc is fanned into the patch triangle behind
    it (same rule as the winding patches).  The patch's radial sides lie on the
    cut rays, where nothing else is meshed, so their nodes are new.
    Returns (V, T, n_split)."""
    from scipy.spatial import cKDTree
    V = np.asarray(V, float)
    T = np.asarray(T, np.int64)
    kd = cKDTree(V)
    Vp = np.asarray(patch["V"], float)
    Tp = np.asarray(patch["T"], np.int64)
    arc = np.asarray(patch["arc"], bool)
    n_split = 0
    for loop in patch["loops"]:
        M = len(loop)
        inserts = {}
        for k in range(M):
            p, q = int(loop[k]), int(loop[(k + 1) % M])
            if not (arc[p] and arc[q]):
                continue                       # a ray side: no CDT counterpart
            A, B = Vp[p], Vp[q]
            AB = B - A
            Lab = float(np.hypot(*AB))
            if Lab <= 1e-9:
                continue
            hits = []
            for ci in kd.query_ball_point(0.5 * (A + B), 0.5 * Lab + tol):
                w = V[ci] - A
                if float(w @ w) <= tol * tol:
                    continue
                wb = V[ci] - B
                if float(wb @ wb) <= tol * tol:
                    continue
                t = float(w @ AB) / (Lab * Lab)
                if t <= 1e-6 or t >= 1.0 - 1e-6:
                    continue
                if abs(float(AB[0] * w[1] - AB[1] * w[0])) / Lab <= tol:
                    hits.append((t, V[ci]))
            if hits:
                hits.sort(key=lambda h: h[0])
                inserts[k] = np.array([h[1] for h in hits])
        if inserts:
            n0 = len(Vp)
            n_split += int(sum(len(x) for x in inserts.values()))
            Vp, Tp, _ = _patch_fan(Vp, Tp, loop, inserts)
            arc = np.concatenate([arc, np.ones(len(Vp) - n0, bool)])
    ids = np.where(arc)[0]
    d, j = kd.query(Vp[ids])
    if float(np.max(d)) > tol:
        raise _PatchError("skin patch arc node {:.4g} mm from any CDT node".format(
            float(np.max(d))))
    if len(set(j.tolist())) != len(j):
        raise _PatchError("two skin patch arc nodes welded onto one CDT node")
    gid = np.full(len(Vp), -1, np.int64)
    gid[ids] = j
    free = np.where(gid < 0)[0]
    gid[free] = len(V) + np.arange(len(free))
    return np.vstack([V, Vp[free]]), np.vstack([T, gid[Tp]]), n_split


def _iron_grade_points(steel, r0: float, h0: float, growth: float,
                       h_end: float, span: Optional[float] = None) -> np.ndarray:
    """Free PSLG points (mm) that grade the rotor IRON outward from the skin
    patch: rings at r0 + h0, + h0·g, … with the same chord as their radial
    step, until the step reaches the iron's own cell size h_end.

    Why: the shaft sees the field the iron between it and the magnets carries.
    A fine skin patch against coarse iron cells meets a discretised field
    whose error is largest exactly at the interface — measured on the Ø40,
    the fine patch alone read the shaft 2x the rotor-refined value.  The
    transition is sized by the patch's own chord (a physical length), not by
    the machine.  Points stay 0.5·h inside the iron (no slivers against the
    pockets/magnets) and, on a sector cell, 0.5·h off the two cut rays (the
    -Y-frozen chains).  Deterministic per cell, so tiled copies stay clones."""
    from shapely import contains_xy
    if steel is None or getattr(steel, "is_empty", True):
        return np.zeros((0, 2))
    g = max(float(growth), 1.05)
    h = float(h0)
    r = float(r0)
    out = []
    full = span is None
    sp = 2.0 * math.pi if full else float(span)
    while h < float(h_end) - 1e-12:
        r += h
        n = max(1, int(round(sp * r / h)))
        th = (np.arange(n) + (0.0 if full else 0.5)) * sp / n
        if not full:
            th = th[(r * th > 0.5 * h) & (r * (sp - th) > 0.5 * h)]
        P = np.c_[r * np.cos(th), r * np.sin(th)]
        if len(P):
            inner = steel.buffer(-0.5 * h)
            if not inner.is_empty:
                out.append(P[np.asarray(contains_xy(inner, P[:, 0], P[:, 1]), bool)])
        h *= g
    return np.vstack(out) if out else np.zeros((0, 2))


def _sleeve_layers(skin: Optional[Dict]) -> float:
    """Element layers across the retaining sleeve: 2 (the long-standing target
    area 0.433·(t/2)²) unless the skin spec asks for more."""
    try:
        n = float(((skin or {}).get("sleeve") or {}).get("layers") or 2.0)
    except (TypeError, ValueError, AttributeError):
        n = 2.0
    return max(1.0, n)


def _shaft_skin_plan(spec: Optional[Dict], r_shaft: float, r_bore: float,
                     n_sh: int, multiple: int) -> Optional[Dict]:
    """Resolve the solver's shaft skin spec against this rotor: the OD ring
    count (at least 2πr/chord, a multiple of `multiple` so the grid lands on
    the cell/sector rays), the patch's inner radius and its ring radii.
    None when there is no spec or no conductor to layer."""
    if not spec or not (r_shaft > 0.0):
        return None
    try:
        h1 = float(spec["h1_mm"])
        g = float(spec.get("growth", 1.3))
        chord = float(spec["chord_mm"])
    except (KeyError, TypeError, ValueError):
        return None
    if not (h1 > 0.0 and chord > 0.0):
        return None
    h_max = float(spec.get("h_max_mm") or chord)
    if r_bore > 0.0:
        r_in = r_bore                                  # the whole tube wall
    else:
        depth = float(spec.get("depth_solid_mm") or 0.0)
        if not (depth > 0.0):
            return None
        r_in = max(0.3 * r_shaft, r_shaft - depth)     # solid: an outer layer
    m = max(1, int(multiple))
    n = max(int(n_sh), int(math.ceil(2.0 * math.pi * r_shaft / chord)))
    n = int(math.ceil(n / m)) * m
    radii = skin_layer_radii(r_shaft, r_in, h1, g, h_max)
    if len(radii) < 2:
        return None
    return dict(n_sh=n, r_in=float(r_in), radii=radii, h1=h1, growth=g,
                chord=2.0 * math.pi * r_shaft / n, h_max=h_max,
                iron_grade=bool(spec.get("iron_grade", False)))


def _mesh_rotor_half(polys: Dict, r_od: float, r_shaft: float,
                     n_slip: int, area: float, air_mm: float, quality: int,
                     r1_band: float = 0.0, part_area: Optional[Dict] = None,
                     r_sleeve_in: float = 0.0, skin: Optional[Dict] = None):
    """(V mm, T) for the rotor disk [0, r_od].  Steel and magnets mesh at
    `area`; the solid shaft core (r < r_shaft) and the flux-barrier air pockets
    get the coarse air size — the rotor centre carries little flux.

    r1_band > r_od extends the half with the gap-air annulus [r_od, r1_band]
    ending on the UNIFORM slip-grid ring R1 — the moving-band/harmonic-macro
    boundary (the macro couples R1↔R2 analytically, no node-merge belt).

    ``r_sleeve_in`` > 0 says a retaining ring occupies [r_sleeve_in, r_od]: the
    IRON then ends at r_sleeve_in and r_od is the sleeve OD (the belt circle).
    0 = no sleeve, and every expression below collapses to the one that was
    there before."""
    from shapely.geometry import LineString, MultiPolygon, Polygon
    air_area = max(area, 0.4330 * air_mm * air_mm)              # coarse air cell
    _pa = part_area or {}
    a_steel = float(_pa.get("rotor", area))                     # per-part override
    a_mag = float(_pa.get("magnet", area))
    # NOTE: no per-part "shaft" size here — see GEO_PART_KEYS (the -Y cut
    # chains make the core's area constraint unsatisfiable; the request is
    # routed to the gmsh mesher instead of being silently dropped).
    parts = [g for g in getattr(polys["rotor"], "geoms", [polys["rotor"]])
             if getattr(g, "area", 0.0) > 1e-6]                 # drop degenerate
    steel = MultiPolygon(parts) if len(parts) > 1 else parts[0]
    steel = _defeature_iron(steel)            # trim knife-edge slivers (pre-grid)
    # With a sleeve fitted, the iron's OD is the sleeve's ID; r_od is the
    # sleeve OD and stays the belt circle.
    r_iron_od = float(r_sleeve_in) if r_sleeve_in > 0.0 else float(r_od)
    iron = _resample(steel, r_iron_od, n_slip, gap=True)        # OD → slip grid
    # shaft seam is internal (not a belt boundary) → discretise at the air size
    n_sh = max(48, int(2 * math.pi * r_shaft / max(0.35, air_mm)))
    # HOLLOW shaft (see _shaft_bore_r): mesh the tube wall as its own region and
    # leave the bore inside it to the coarse air size — _tag_rotor then tags the
    # bore DOM_AIR, so sigma = 0 there.
    r_bore = _shaft_bore_r(polys, r_shaft)
    _sk = _shaft_skin_plan((skin or {}).get("shaft"), r_shaft, r_bore, n_sh, 1)
    if _sk is not None:
        n_sh = _sk["n_sh"]                     # OD ring at the skin chord
    iron = _resample(iron, r_shaft, n_sh)                       # shaft → own grid
    a_tube = air_area
    n_bore = 0
    if r_bore > 0.0:
        t_tube = r_shaft - r_bore
        a_tube = max(1e-3, min(air_area, 0.4330 * (0.5 * t_tube) ** 2))
        n_bore = max(48, int(2 * math.pi * r_bore / max(0.35, 0.5 * t_tube)))
    if _sk is not None and r_bore > 0.0 and _sk["r_in"] <= r_bore + 1e-9:
        n_bore = n_sh                          # the patch's inner ring IS the bore
    mags = [mg for mg, _pol in (polys.get("magnets") or [])]
    mags = [_resample(mg, r_iron_od, n_slip, gap=True) for mg in mags]   # top on the OD → slip grid (see sector)
    _od_ex = ring_end_angles([iron] + mags, r_iron_od, n_slip)
    mags = [_weld_outline(mg, iron, 0.01) for mg in mags]  # see sector (zipper)

    lines = []

    def add(coords):
        r = _snap_ring(coords)
        if len(r) >= 3:
            lines.append(LineString(r))

    for gg in getattr(iron, "geoms", [iron]):
        if getattr(gg, "area", 0.0) < 1e-9:
            continue
        add(gg.exterior.coords)
        for hole in gg.interiors:
            add(hole.coords)
    for mg in mags:
        for run in _air_facing_runs(mg, iron):
            add(run)             # shared walls come from the iron chain
    if r_iron_od < r_od - 1e-9:
        add(_grid_circle(r_iron_od, n_slip, _od_ex))            # rotor|sleeve seam
    add(_grid_circle(r_od, n_slip, None if r_iron_od < r_od - 1e-9 else _od_ex))   # gap ring
    if r1_band > r_od + 1e-6:
        add(_grid_circle(r1_band, n_slip))                      # moving-band R1
    add(_grid_circle(r_shaft, n_sh))                            # iron|shaft seam
    if r_bore > 0.0:
        add(_grid_circle(r_bore, n_bore))                       # shaft tube bore
    _patch_r = None
    if _sk is not None:
        _r_in = _sk["r_in"]
        if _r_in > r_bore + 1e-9:
            add(_grid_circle(_r_in, n_sh))                      # patch inner ring
        _patch_r = _skin_patch(_sk["radii"], n_sh, 2.0 * math.pi, True)
    V, S = _build_pslg(lines)
    if _sk is not None and _sk["iron_grade"]:
        _h_end = math.sqrt(max(a_steel, 1e-9) / 0.4330)
        V = _add_free_points(V, _iron_grade_points(
            iron, r_shaft, _sk["chord"], _sk["growth"], _h_end, None))

    # region seeds: steel + each magnet fine; shaft bore + flux barriers coarse
    _core_top = r_bore if r_bore > 0.0 else (
        _sk["r_in"] if _sk is not None else r_shaft)
    _core_r = 0.5 * _core_top
    _air_reg = [[_core_r, 0.0, 7, air_area]]                   # inside the tube
    _wall_top = _sk["r_in"] if _sk is not None else r_shaft
    if r_bore > 0.0 and _wall_top > r_bore + 1e-9:             # the tube wall
        _air_reg += [[0.5 * (r_bore + _wall_top), 0.0, 10, a_tube]]
    ann = Polygon(_grid_circle(r_iron_od, n_slip)[:-1]).difference(
          Polygon(_grid_circle(r_shaft, n_sh)[:-1]))
    _air_reg += [[*a.representative_point().coords[0], 8, air_area]
                 for a in _air_parts(ann, steel, mags)]
    if r_iron_od < r_od - 1e-9:
        # The sleeve annulus [r_iron_od, r_od].  Sized like the hollow shaft
        # TUBE, not like the gap air: the ring is where the sleeve's own eddy
        # loss is integrated, so it needs ~2 elements across its thickness —
        # and no finer, because a 0.4 mm ring at the gap cell size costs more
        # triangles than the rotor iron it sits on.
        _a_sl = max(1e-3, min(area, 0.4330 * ((r_od - r_iron_od)
                                               / _sleeve_layers(skin)) ** 2))
        _air_reg += [[0.5 * (r_iron_od + r_od), 0.0, 11, _a_sl]]
    if r1_band > r_od + 1e-6:
        # gap-air annulus [r_od, R1] — FINE (it carries the gap field)
        _air_reg += [[0.5 * (r_od + r1_band), 0.0, 9, area]]
    reg = _seeds(_air_reg,
                 _solid_face_seeds(V, S, iron, mags, 5, a_steel)
                 + [[mg.centroid.x, mg.centroid.y, 6, a_mag] for mg in mags])
    _xh = None
    if _patch_r is not None:                  # the patch annulus is a CDT hole
        _xh = [[0.5 * (_sk["r_in"] + r_shaft), 0.0]]
    V, T = _triangulate(V, S, area, quality, hole=False, regions=reg,
                        rotor_bridge=True, extra_holes=_xh)  # shaft solid
    if _patch_r is not None:
        V, T, _ns = _stitch_skin_patch(V, T, _patch_r)
        log.info("shaft skin layer: %d rings (h1 %.4g mm, x%.3g, cap %.3g mm), "
                 "chord %.3g mm, %d tris, %d CDT split(s) fanned",
                 len(_sk["radii"]), _sk["h1"], _sk["growth"], _sk["h_max"],
                 _sk["chord"], len(_patch_r["T"]), _ns)
    return V, T


# ── sector meshers (1/N wedge) ───────────────────────────────────────────────
# The CDT is not periodic, but the solver's sector anti-periodic BC pairs the
# two radial-cut node sets by NEAREST radius within 1 mm (handles unequal
# counts).  So a wedge only needs the two cuts to carry ~matching radial node
# sets — pinning the SAME graded {r_k} on both (the sector spans a whole number
# of slot/pole pitches, so both cuts traverse identical geometry) gives an
# exact pairing with a freely-triangulated, high-quality interior (no `Y`).
def _wedge(a0, a1, r0, r1, n=400):
    from shapely.geometry import Polygon
    t = np.linspace(a0, a1, n)
    return Polygon(np.vstack([np.c_[r1 * np.cos(t), r1 * np.sin(t)],
                              np.c_[r0 * np.cos(t[::-1]), r0 * np.sin(t[::-1])]]))


def _grid_arc(r, n_slip, span, extra=None):
    """Slip-grid arc from angle 0 to span (endpoints land on the grid); ``extra``
    as in ``_grid_circle`` (only the angles inside the arc)."""
    step = 2.0 * math.pi / n_slip
    ks = [k for k in range(n_slip + 1) if -1e-9 <= k * step <= span + 1e-9]
    a = np.array(ks) * step
    if extra is not None and len(extra):
        ex = [x for x in extra if 1e-9 < x < span - 1e-9]
        if ex:
            a = _merge_angles(a, ex, step)
    return np.c_[r * np.cos(a), r * np.sin(a)]


def _cut_pts(ang, rk):
    rk = np.asarray(rk, float)
    return np.c_[rk * np.cos(ang), rk * np.sin(ang)]


def _lin_arc(r, n, span):
    """Arc 0..span with n+1 EVENLY spaced points, endpoints EXACTLY on the two
    rays.  For non-slip circles in a tiled cell (far field, shaft) — the global
    _grid_arc endpoints generally miss the rays, which leaves ragged corners
    that break the copy-to-copy weld."""
    a = np.linspace(0.0, span, max(2, int(n)) + 1)
    return np.c_[r * np.cos(a), r * np.sin(a)]


def _tile_cells(Vc, Tc, span, n_copies, weld_tol=1e-3):
    """Rotate-copy one meshed cell (V mm, T) n_copies times about the origin and
    weld the coincident seam nodes.  The cell's two radial cut chains are
    clone-identical (_symmetrize_cuts), so copy k's θ=0 chain lands EXACTLY on
    copy k−1's θ=span chain; welding is a pure rounded-coordinate merge.
    n_copies·span == 2π closes the ring (no cuts remain); fewer copies leave an
    open wedge whose two outer chains are clones — the sector cut pairing keys
    on them as before.

    WHY: a CDT wedge welded to itself has DIFFERENT triangles on the two sides
    of the seam — the discrete operator is not rotationally smooth there, and
    that seam defect (replicated by the model symmetry) sprays torque noise on
    non-physical orders (S=2: all orders incl. 1; S=4: even orders — measured).
    Tiling makes EVERY junction the SAME junction (cell-right ↔ cell-left), so
    the residual mesh error is exactly slot/pole-periodic: its torque signature
    lands ONLY on the physical cogging orders, and a 1/S sector is a bit-exact
    subset of the full ring — sector == full by construction."""
    Vs = []; Ts = []; off = 0
    for k in range(int(n_copies)):
        a = k * span
        c, s = math.cos(a), math.sin(a)
        R = np.array([[c, -s], [s, c]])
        Vs.append(np.asarray(Vc, float) @ R.T)
        Ts.append(np.asarray(Tc, np.int64) + off)
        off += len(Vc)
    V = np.vstack(Vs); T = np.vstack(Ts)
    key = np.round(V / weld_tol).astype(np.int64)
    _uniq, first, inv = np.unique(key, axis=0, return_index=True,
                                  return_inverse=True)
    order = np.argsort(first)                    # keep original node order
    rank = np.empty_like(order); rank[order] = np.arange(len(order))
    V2 = V[first[order]]
    T2 = rank[inv][T]
    # drop degenerate triangles (all-3-welded cannot happen geometrically, but a
    # duplicated seam sliver would be caught here)
    ok = ((T2[:, 0] != T2[:, 1]) & (T2[:, 1] != T2[:, 2]) & (T2[:, 0] != T2[:, 2]))
    return V2, T2[ok]


def _graded_radii(segs):
    """Concatenate graded radial samples: segs = [(r0, r1, step), ...]."""
    out = []
    for r0, r1, step in segs:
        n = max(1, int(round((r1 - r0) / max(step, 1e-6))))
        out.extend(np.linspace(r0, r1, n + 1))
    return np.array(sorted(set(np.round(out, 4))))


def _symmetrize_cuts(V, S, span, tol_r=0.06, pinned_r=()):
    """Force the two radial cut rays (θ=0 and θ=span) to carry an IDENTICAL
    node set — same radii, same count — so the sector anti-periodic pairing
    welds by exact radius.

    The geometry is rotationally periodic across the wedge (span = whole pole
    pitches), so the two cuts SHOULD be clones; independent shapely clipping of
    the two sides leaves numerically-offset / unequal node sets (the arcs are
    line-sampled, the pole cells differ), and the solver's 1 mm nearest-radius
    pairing then mis-welds (offset pairs + a handful of unpaired nodes) → a
    spurious once-per-wedge field seam → order-1 torque ripple.

    Merges both cuts' radii into one clustered set R (within tol_r mm), snaps
    every existing cut node onto R IN PLACE (attached polygon edges follow), and
    inserts the missing R radii on whichever cut lacks them.  Angles in radians;
    V in mm.  Coincident nodes are deduped afterwards.  Caller must triangulate
    with the -Y flag so Triangle does not re-split these (now clone) segments."""
    V = np.asarray(V, float).copy()
    r = np.hypot(V[:, 0], V[:, 1])
    ang = np.arctan2(V[:, 1], V[:, 0])

    def _on_ray(theta):
        # nodes ON the ray θ: SCALE-INDEPENDENT angular test (a fixed perp
        # distance fails — the wedge clip runs to ±1e-3 rad past the cut, so the
        # off-cut boundary nodes sit r·1e-3 away, i.e. 75 µm at r=75 but 0.5 µm
        # at r=0.5).  Wrap-safe via atan2(sin,cos) so span=π (atan2 ±π flip)
        # still matches both edges.  0.17° tol >> the 0.057° clip slop but <<
        # the ~1° interior spacing, so only genuine cut nodes are caught.
        d = np.abs(np.arctan2(np.sin(ang - theta), np.cos(ang - theta)))
        return np.where((d < 3e-3) & (r > 1e-3))[0]

    on0 = _on_ray(0.0)
    onS = _on_ray(span)
    if on0.size < 2 or onS.size < 2:
        return V, S
    # merged, clustered radius set (one representative per cluster ≤ tol_r wide)
    allr = np.sort(np.concatenate([r[on0], r[onS]]))
    # PINNED radii (the moving-band ring R1/R2): a cut node on such a ring must
    # stay ON it — the macro couples the ring node by node.  Clustering it with
    # a neighbour ≤ tol_r away (the bore 0.06 mm off on a 0.2 mm gap) moved the
    # seam node of R2 off the ring (1002 of 1008 grid nodes left).
    pins = sorted(float(x) for x in pinned_r if x and x > 0)
    if pins:
        near = np.array([min(abs(x - p) for p in pins) <= 2e-3 for x in allr])
        allr = allr[~near]
    reps = list(pins)
    if allr.size:
        cur = [allr[0]]
        for rr in allr[1:]:
            if rr - cur[0] <= tol_r:
                cur.append(rr)
            else:
                reps.append(float(np.mean(cur))); cur = [rr]
        reps.append(float(np.mean(cur)))
    R = np.array(sorted(reps))
    set0 = set(on0.tolist()); setS = set(onS.tolist())
    new_segs = []
    for theta, idxs in ((0.0, on0), (span, onS)):
        ct, st = math.cos(theta), math.sin(theta)
        slot = {}                                  # cluster k → vertex id
        for i in idxs:                             # snap existing nodes onto R
            k = int(np.argmin(np.abs(R - r[i])))
            V[i] = (R[k] * ct, R[k] * st)
            slot.setdefault(k, int(i))             # first wins; dup deduped later
        for k in range(R.size):                    # insert missing radii
            if k not in slot:
                V = np.vstack([V, (R[k] * ct, R[k] * st)])
                slot[k] = V.shape[0] - 1
        chain = [slot[k] for k in range(R.size)]   # ascending-radius chain
        new_segs += list(zip(chain[:-1], chain[1:]))
    # drop the OLD cut-chain segments (both endpoints on the same cut), keep the
    # rest (polygon edges, gap/shaft arcs, edges crossing INTO a cut), add new.
    keep = [(int(a), int(b)) for a, b in S
            if not ((a in set0 and b in set0) or (a in setS and b in setS))]
    keep += new_segs
    S2 = np.array(sorted({(min(a, b), max(a, b)) for a, b in keep}), np.int64)
    # dedupe coincident vertices (snapping may collide two nodes onto one R)
    _, uniq = np.unique(np.round(V, 4), axis=0, return_index=True)
    V2 = V[np.sort(uniq)]
    keymap = {tuple(np.round(V2[j], 4)): j for j in range(V2.shape[0])}
    remap = np.array([keymap[tuple(np.round(V[i], 4))] for i in range(V.shape[0])],
                     np.int64)
    S3 = remap[S2]
    S3 = S3[S3[:, 0] != S3[:, 1]]
    S3 = np.array(sorted({(min(int(a), int(b)), max(int(a), int(b)))
                          for a, b in S3}), np.int64)
    return V2, S3


def _mesh_stator_sector(polys, r_bore, r_out_iron, r_outer, n_slip, span,
                        area, air_mm, quality, r2_band: float = 0.0,
                        cell: bool = False, part_area: Optional[Dict] = None,
                        coil_rel: float = 0.0):
    """Stator wedge — structured winding patches first, plain lattice on retry."""
    try:
        return _stator_sector_impl(polys, r_bore, r_out_iron, r_outer, n_slip,
                                   span, area, air_mm, quality, r2_band, cell,
                                   part_area, patch=True, coil_rel=coil_rel)
    except _PatchError as e:
        log.warning("winding patch not stitchable (%s) — lattice fallback", e)
        return _stator_sector_impl(polys, r_bore, r_out_iron, r_outer, n_slip,
                                   span, area, air_mm, quality, r2_band, cell,
                                   part_area, patch=False, coil_rel=coil_rel)


def _stator_sector_impl(polys, r_bore, r_out_iron, r_outer, n_slip, span,
                        area, air_mm, quality, r2_band: float = 0.0,
                        cell: bool = False, part_area: Optional[Dict] = None,
                        patch: bool = True, coil_rel: float = 0.0):
    """(V mm, T) for a stator WEDGE [0, span] × [r_bore, r_outer].
    r2_band < r_bore extends the wedge inward with the gap-air annulus ending
    on the uniform moving-band ring R2 (harmonic-macro boundary).
    cell=True → the wedge is ONE slot-pitch cell to be rotate-copied by
    _tile_cells: the far-field arc uses _lin_arc so its endpoints land EXACTLY
    on the two rays (a global-grid arc misses them → ragged corners → broken
    copy weld)."""
    from shapely.geometry import LineString, Polygon
    iron_edge = math.sqrt(max(area, 1e-6) / 0.4330)
    air_area = max(area, 0.4330 * air_mm * air_mm)
    _pa = part_area or {}
    a_iron = float(_pa.get("stator", area))                # per-part override
    _rin = r2_band if 0.0 < r2_band < r_bore - 1e-6 else r_bore
    W = _wedge(-1e-3, span + 1e-3, _rin - 3.0, r_outer + 3.0)
    iron = _resample(polys["stator"], r_bore, n_slip, gap=True)
    _bore_ex = ring_end_angles([iron], r_bore, n_slip)
    iron = iron.intersection(W)
    coils = [c.intersection(W) for c in (polys.get("coils") or [])
             if c is not None and not c.is_empty and c.intersects(W)]
    coils = [c for c in coils if c.geom_type == "Polygon" and c.area > 1e-6]
    _c_rings, _c_pts, _c_seeds, _c_patch = _coil_pslg(
        coils, _pa.get("coil"), area, patch=patch, iron=iron,
        rays=(0.0, float(span)), coil_rel=coil_rel)
    # iron portion of the cut seeded FINE (0.5·iron_edge): -Y freezes the seam,
    # so its radial density is fixed here — a fine flux-carrying seam sharpens the
    # anti-periodic weld (coarse seam left a ~6 pp ripple residual vs full ring).
    _rk_segs = [(r_bore, r_out_iron, 0.5 * iron_edge),
                (r_out_iron, r_outer, air_mm)]
    if 0.0 < r2_band < r_bore - 1e-6:
        _rk_segs.insert(0, (r2_band, r_bore, max(r_bore - r2_band, 1e-3)))
    rk = _graded_radii(_rk_segs)
    n_out = max(8, int(2 * math.pi * r_outer / max(1.0, air_mm)))

    lines = []

    def add(coords):
        r = _snap_ring(coords)
        if len(r) >= 2:
            lines.append(LineString(r))

    for gg in getattr(iron, "geoms", [iron]):
        if getattr(gg, "area", 0.0) < 1e-9:
            continue
        add(gg.exterior.coords)
        for h in gg.interiors:
            add(h.coords)
    for r in _c_rings:
        add(r)
    add(_grid_arc(r_bore, n_slip, span, _bore_ex))
    if 0.0 < r2_band < r_bore - 1e-6:
        add(_grid_arc(r2_band, n_slip, span))           # moving-band R2
    if cell:
        add(_lin_arc(r_outer, max(2, int(round(n_out * span / (2 * math.pi)))),
                     span))                              # endpoints ON the rays
    else:
        add(_grid_arc(r_outer, n_out, span))
    add(_cut_pts(0.0, rk)); add(_cut_pts(span, rk))     # identical {r_k}
    V, S = _build_pslg(lines)
    # clone-identical seam; the moving-band ring R2 stays exact
    V, S = _symmetrize_cuts(V, S, span, pinned_r=(
        (r2_band,) if 0.0 < r2_band < r_bore - 1e-6 else ()))
    # wire lattices carry NO segments, so the cut symmetrisation above never
    # sees them and -Y still freezes exactly the real boundary
    V = _add_free_points(V, _c_pts)

    ann = W.intersection(Polygon(_grid_circle(r_outer, 360)[:-1]).difference(
                         Polygon(_grid_circle(r_bore, n_slip)[:-1])))
    _emb = coils + [p["rect"] for p in _c_patch]     # see _mesh_stator_half
    _air_reg = [[*a.representative_point().coords[0], 3, air_area]
                for a in _air_parts(ann, iron, _emb)]
    if 0.0 < r2_band < r_bore - 1e-6:
        _rm = 0.5 * (r2_band + r_bore)
        _air_reg += [[_rm * math.cos(span / 2), _rm * math.sin(span / 2), 4, area]]
    reg = _seeds(_air_reg,
                 [[*iron.representative_point().coords[0], 1, a_iron]] + _c_seeds)
    hp = [[(_rin - 1.5) * math.cos(span / 2), (_rin - 1.5) * math.sin(span / 2)]]
    V, T = _triangulate(V, S, area, quality, regions=reg, hole_pts=hp,
                        no_bnd_steiner=True,
                        extra_holes=[p["hole"] for p in _c_patch])
    V, T, _st = _stitch_patches(V, T, _c_patch)
    if _c_patch:
        log.info("winding patch: %d stitched, %d Triangle segment splits fanned",
                 _st["n_patch"], _st["n_split"])
    return V, T


def _mesh_rotor_sector(polys, r_od, r_shaft, n_slip, span, area, air_mm, quality,
                       r1_band: float = 0.0, cell_copies: int = 0,
                       part_area: Optional[Dict] = None,
                       r_sleeve_in: float = 0.0, skin: Optional[Dict] = None):
    """(V mm, T) for a rotor WEDGE [0, span] × [0, r_od] (shaft solid to centre).
    r1_band > r_od extends the wedge with the gap-air annulus ending on the
    uniform moving-band ring R1 (harmonic-macro boundary).
    cell_copies > 0 → this wedge is ONE pole-pitch cell for _tile_cells: the
    iron|shaft seam circle count is rounded UP to a multiple of the copy count
    so its grid nodes land EXACTLY on the rays (else the copies' shaft rings
    misalign at the seams by up to half a step → sliver holes in the iron)."""
    from shapely.geometry import LineString, MultiPolygon, Polygon
    iron_edge = math.sqrt(max(area, 1e-6) / 0.4330)
    air_area = max(area, 0.4330 * air_mm * air_mm)
    _pa = part_area or {}
    a_steel = float(_pa.get("rotor", area))                # per-part override
    a_mag = float(_pa.get("magnet", area))
    # NOTE: no per-part "shaft" size here — see GEO_PART_KEYS (the -Y cut
    # chains make the core's area constraint unsatisfiable; the request is
    # routed to the gmsh mesher instead of being silently dropped).
    parts = [g for g in getattr(polys["rotor"], "geoms", [polys["rotor"]])
             if getattr(g, "area", 0.0) > 1e-6]
    steel = MultiPolygon(parts) if len(parts) > 1 else parts[0]
    steel = _defeature_iron(steel)            # trim knife-edge slivers (pre-grid)
    n_sh = max(48, int(2 * math.pi * r_shaft / max(0.35, air_mm)))
    if cell_copies > 0:                       # grid nodes exactly on the rays
        n_sh = int(math.ceil(n_sh / cell_copies)) * cell_copies
    # HOLLOW shaft (see _shaft_bore_r): the tube wall is a region of its own,
    # the bore inside it stays coarse air.
    r_bore = _shaft_bore_r(polys, r_shaft)
    # skin layer: the OD ring count must keep landing on the rays — a multiple
    # of the copy count on a tiled cell, of the sector count on a whole wedge
    _mult = (int(cell_copies) if cell_copies > 0
             else max(1, int(round(2.0 * math.pi / span))))
    _sk = _shaft_skin_plan((skin or {}).get("shaft"), r_shaft, r_bore, n_sh,
                           _mult)
    if _sk is not None:
        n_sh = _sk["n_sh"]
    a_tube = air_area
    n_bore = 0
    if r_bore > 0.0:
        t_tube = r_shaft - r_bore
        a_tube = max(1e-3, min(air_area, 0.4330 * (0.5 * t_tube) ** 2))
        n_bore = max(48, int(2 * math.pi * r_bore / max(0.35, 0.5 * t_tube)))
        if cell_copies > 0:
            n_bore = int(math.ceil(n_bore / cell_copies)) * cell_copies
    if _sk is not None and r_bore > 0.0 and _sk["r_in"] <= r_bore + 1e-9:
        n_bore = n_sh                          # the patch's inner ring IS the bore
    # With a sleeve, the iron ends at the ring's ID and r_od is the ring's OD.
    r_iron_od = float(r_sleeve_in) if r_sleeve_in > 0.0 else float(r_od)
    iron = _resample(steel, r_iron_od, n_slip, gap=True)
    iron = _resample(iron, r_shaft, n_sh)
    _rout = r1_band if r1_band > r_od + 1e-6 else r_od
    W = _wedge(-1e-3, span + 1e-3, 0.0, _rout + 3.0)
    iron = iron.intersection(W)
    mags = [g.intersection(W) for g, _pol in (polys.get("magnets") or [])
            if g.intersects(W)]
    mags = [g for g in mags if g.geom_type == "Polygon" and g.area > 1e-6]
    # A magnet whose top sits ON the iron OD (magnet_up_gap = 0, the magnet
    # seats on the retaining sleeve — user 2026-09-06) shares that circle with
    # the rotor|sleeve seam, which is drawn on the slip grid (n_slip nodes,
    # 0.36°) while the magnet top is the CAD 256-gon (1.41°).  Two polylines of
    # the same circle with different node sets node into 0.03°-spaced vertex
    # clusters and hairline slivers: on the large-format machine at air_gap 2.6 that was a
    # 0.575° cusp Triangle died on (0xC0000005) or filled with 1 675 triangles
    # of area < 1e-6 mm² (bordered Newton rrel = 1.0 after one iteration).
    # Resampling the magnet tops onto the SAME grid as the iron makes the seam
    # one conforming chain; magnets below the OD have no run on that radius
    # and come back unchanged.
    mags = [_resample(g, r_iron_od, n_slip, gap=True) for g in mags]
    _od_ex = ring_end_angles([iron] + mags, r_iron_od, n_slip)
    # SNAP the magnet outlines onto the iron chain (10 um): CadQuery discretises
    # the shared pocket boundary INDEPENDENTLY for the iron and the magnet, so
    # with a corner fillet the two arc polylines land 2-4 um apart — a
    # point-to-SEGMENT offset the PSLG vertex weld cannot see.  Triangle then
    # bridges the um-wide strip with a fringe of micro triangles along the
    # whole arc.  Snapping makes the magnet follow the iron chain exactly, so
    # the noding merges them into ONE conforming chain.
    mags = [_weld_outline(g, iron, 0.01) for g in mags]
    _rk_segs = [(r_shaft, r_iron_od, 0.5 * iron_edge)]       # fine flux-carrying seam
    if r_iron_od < r_od - 1e-9:                              # the sleeve ring
        _rk_segs.append((r_iron_od, r_od, max(r_od - r_iron_od, 1e-3)))
    if r1_band > r_od + 1e-6:
        _rk_segs.append((r_od, r1_band, max(r1_band - r_od, 1e-3)))
    rk = _graded_radii(_rk_segs)
    # shaft-core cut nodes from the ORIGIN out (the pie tip must close at r=0,
    # else near-centre nodes are left isolated → singular matrix).
    if _sk is None:
        rk_sh = _graded_radii(
            [(0.0, r_bore, air_mm), (r_bore, r_shaft, 0.5 * (r_shaft - r_bore))]
            if r_bore > 0.0 else [(0.0, r_shaft, air_mm)])
    else:
        # The skin patch owns (r_in, r_shaft) on both rays: NO cut node in
        # there (its layers are finer than _symmetrize_cuts' 0.06 mm cluster),
        # the chain runs origin..r_in and r_shaft..out, and the patch's radial
        # sides supply the nodes in between.
        _r_in = _sk["r_in"]
        if r_bore > 0.0 and _r_in > r_bore + 1e-9:
            _segs = [(0.0, r_bore, air_mm),
                     (r_bore, _r_in, 0.5 * (_r_in - r_bore))]
        elif r_bore > 0.0:
            _segs = [(0.0, r_bore, air_mm)]
        else:
            _segs = [(0.0, _r_in, air_mm)]
        rk_sh = np.concatenate([_graded_radii(_segs), [r_shaft]])
    rk_all = np.array(sorted(set(np.round(np.concatenate([rk_sh, rk]), 4))))

    lines = []

    def add(coords):
        r = _snap_ring(coords)
        if len(r) >= 2:
            lines.append(LineString(r))

    for gg in getattr(iron, "geoms", [iron]):
        if getattr(gg, "area", 0.0) < 1e-9:
            continue
        add(gg.exterior.coords)
        for h in gg.interiors:
            add(h.coords)
    for g in mags:
        for run in _air_facing_runs(g, iron):
            add(run)             # shared pocket walls come from the IRON chain
    if r_iron_od < r_od - 1e-9:
        add(_grid_arc(r_iron_od, n_slip, span, _od_ex))  # rotor|sleeve seam
    add(_grid_arc(r_od, n_slip, span, None if r_iron_od < r_od - 1e-9 else _od_ex))
    if r1_band > r_od + 1e-6:
        add(_grid_arc(r1_band, n_slip, span))           # moving-band R1
    if r_bore > 0.0:                                    # shaft tube bore
        # _lin_arc, not _grid_arc: the bore is not a slip circle, so its
        # endpoints must land EXACTLY on the two cut rays or the tiled copies
        # leave a ragged seam.
        add(_lin_arc(r_bore, max(2, int(round(n_bore * span / (2.0 * math.pi)))),
                     span))
    _patch_r = None
    if _sk is not None:
        _nth = int(round(n_sh * span / (2.0 * math.pi)))
        add(_lin_arc(r_shaft, _nth, span))              # iron|shaft seam, explicit
        if _sk["r_in"] > r_bore + 1e-9:
            add(_lin_arc(_sk["r_in"], _nth, span))      # patch inner ring
        _patch_r = _skin_patch(_sk["radii"], _nth, span, False)
    add(_cut_pts(0.0, rk_all)); add(_cut_pts(span, rk_all))
    V, S = _build_pslg(lines)
    # clone-identical seam; the moving-band ring R1 stays exact
    V, S = _symmetrize_cuts(V, S, span, pinned_r=(
        (r1_band,) if r1_band > r_od + 1e-6 else ()))
    if _sk is not None and _sk["iron_grade"]:
        # grade the iron outward from the patch (free points, no segments:
        # the cut symmetrisation above never sees them, -Y is unaffected)
        _h_end = math.sqrt(max(a_steel, 1e-9) / 0.4330)
        V = _add_free_points(V, _iron_grade_points(
            iron, r_shaft, _sk["chord"], _sk["growth"], _h_end, span))

    _core_top = r_bore if r_bore > 0.0 else (
        _sk["r_in"] if _sk is not None else r_shaft)
    _core_r = 0.5 * _core_top
    _air_reg = [[_core_r * math.cos(span / 2),
                 _core_r * math.sin(span / 2), 7, air_area]]   # inside the tube
    _wall_top = _sk["r_in"] if _sk is not None else r_shaft
    if r_bore > 0.0 and _wall_top > r_bore + 1e-9:             # the tube wall
        _rt = 0.5 * (r_bore + _wall_top)
        _air_reg += [[_rt * math.cos(span / 2), _rt * math.sin(span / 2),
                      10, a_tube]]
    ann = W.intersection(Polygon(_grid_circle(r_iron_od, n_slip)[:-1]).difference(
                         Polygon(_grid_circle(r_shaft, n_sh)[:-1])))
    _air_reg += [[*a.representative_point().coords[0], 8, air_area]
                 for a in _air_parts(ann, steel, mags)]
    if r_iron_od < r_od - 1e-9:                         # the sleeve annulus
        _rs = 0.5 * (r_iron_od + r_od)
        _a_sl = max(1e-3, min(area, 0.4330 * ((r_od - r_iron_od)
                                               / _sleeve_layers(skin)) ** 2))
        _air_reg += [[_rs * math.cos(span / 2), _rs * math.sin(span / 2),
                      11, _a_sl]]
    if r1_band > r_od + 1e-6:
        _rm = 0.5 * (r_od + r1_band)
        _air_reg += [[_rm * math.cos(span / 2), _rm * math.sin(span / 2), 9, area]]
    reg = _seeds(
        _air_reg,
        _solid_face_seeds(V, S, iron, mags, 5, a_steel)
        + [[g.centroid.x, g.centroid.y, 6, a_mag] for g in mags])
    _xh = None
    if _patch_r is not None:                  # the patch is a CDT hole
        _rh = 0.5 * (_sk["r_in"] + r_shaft)
        _xh = [[_rh * math.cos(span / 2), _rh * math.sin(span / 2)]]
    V, T = _triangulate(V, S, area, quality, hole=False, regions=reg,
                        no_bnd_steiner=True, rotor_bridge=True,
                        extra_holes=_xh)  # shaft solid
    if _patch_r is not None:
        V, T, _ns = _stitch_skin_patch(V, T, _patch_r)
        log.info("shaft skin layer: %d rings (h1 %.4g mm, x%.3g, cap %.3g mm), "
                 "chord %.3g mm, %d tris/cell, %d CDT split(s) fanned",
                 len(_sk["radii"]), _sk["h1"], _sk["growth"], _sk["h_max"],
                 _sk["chord"], len(_patch_r["T"]), _ns)
    return V, T


# ── tagging ──────────────────────────────────────────────────────────────────
def _tag_stator(V, T, polys, r_out_iron):
    """int16 per-triangle DOM tag for the stator half."""
    from shapely import contains_xy
    from shapely.ops import unary_union
    from scipy.spatial import cKDTree
    C = (V[T[:, 0]] + V[T[:, 1]] + V[T[:, 2]]) / 3.0
    cx, cy = C[:, 0], C[:, 1]
    tags = np.full(len(T), DOM_AIR, np.int16)
    in_iron = contains_xy(polys["stator"], cx, cy)
    tags[in_iron] = DOM_STATOR
    # outer air ring (beyond the iron OD)
    tags[(~in_iron) & (np.hypot(cx, cy) > r_out_iron + 1e-6)] = DOM_OUTER
    # coils: cells whose centroid sits inside a REAL conductor → that wire's j
    # (the mesh conforms to the wire outlines, so a cell is wholly in one wire
    # or in the slot-air between them; the gaps stay DOM_AIR).
    coils = polys.get("coils") or []
    if coils:
        in_cu = (~in_iron) & contains_xy(unary_union(coils), cx, cy)
        idx = np.where(in_cu)[0]
        if len(idx):
            ref = np.array([[c.centroid.x, c.centroid.y] for c in coils])
            _, j = cKDTree(ref).query(C[idx])
            tags[idx] = (DOM_COIL_BASE + j).astype(np.int16)
    return tags


def _periodic_in_magnet(V, T, in_mag, span: float, n_cells: int):
    """The magnet membership of the triangles made pole-periodic (owner 2026-12-05, the open-top ferrite rotor).

    The rotor half is ONE pole-pitch cell copied ``n_cells`` times, so its triangles are exact images of the cell's.  The CAD magnet polygons,
    though, are not exact images of each other (OCC boolean noise on the open-top corners: 22 or 23 vertices, up to 33 um apart), so a triangle
    whose centroid lies within a few um of an outline can be "inside" the magnet in one pole and "outside" in its image.  One magnet then
    carries one triangle more than its neighbours (4986 = 4 x 997 + 998), the demag period relabel finds that element without an image
    ("not pole-pair periodic") and the time-periodic shortcut is refused.

    The cell the mesh was built on is the first one, so ITS membership is the one the mesh follows: every triangle takes the membership of its
    image in the first cell.  Returns ``in_mag`` unchanged when the mesh is not an exact copy (an image farther than 1e-6 mm), when there is
    one cell only, or when the membership was periodic already - every other rotor is untouched, bit for bit."""
    if n_cells < 2 or span <= 0.0 or len(T) == 0:
        return in_mag
    from scipy.spatial import cKDTree
    C = (V[T[:, 0]] + V[T[:, 1]] + V[T[:, 2]]) / 3.0
    th = np.mod(np.arctan2(C[:, 1], C[:, 0]), 2.0 * math.pi)
    k = np.minimum(np.floor(th / span + 1e-9).astype(np.int64), n_cells - 1)
    first = np.where(k == 0)[0]
    if first.size == 0 or first.size * n_cells != len(T):
        return in_mag
    a = -k * span
    cs, sn = np.cos(a), np.sin(a)
    Z = np.column_stack([cs * C[:, 0] - sn * C[:, 1], sn * C[:, 0] + cs * C[:, 1]])
    d, j = cKDTree(C[first]).query(Z)
    if float(d.max()) > 1e-6:
        return in_mag
    new = in_mag[first][j]
    return in_mag if np.array_equal(new, in_mag) else new


def _tag_rotor(V, T, polys, r_shaft, cell=None):
    """int16 per-triangle DOM tag for the rotor half.  ``cell`` = ``(span, n_cells)`` of the pole-pitch cell the half was tiled from (the tiled
    path), which makes the magnet membership pole-periodic (``_periodic_in_magnet``)."""
    from shapely import contains_xy
    from scipy.spatial import cKDTree
    parts = [g for g in getattr(polys["rotor"], "geoms", [polys["rotor"]])
             if getattr(g, "area", 0.0) > 1e-6]
    from shapely.geometry import MultiPolygon
    steel = MultiPolygon(parts) if len(parts) > 1 else parts[0]
    C = (V[T[:, 0]] + V[T[:, 1]] + V[T[:, 2]]) / 3.0
    cx, cy = C[:, 0], C[:, 1]
    tags = np.full(len(T), DOM_AIR, np.int16)
    tags[contains_xy(steel, cx, cy)] = DOM_ROTOR
    _rr = np.hypot(cx, cy)
    tags[_rr < r_shaft - 1e-6] = DOM_SHAFT
    # HOLLOW shaft: only the tube WALL is metal.  The bore inside it is air —
    # tagging the whole inner disk DOM_SHAFT gave _sigma_of_tag() the shaft's
    # sigma over ~7x the CAD section, inflating the shaft eddy tile (and the
    # free-run decomposition's computed shaft leg) by the same factor.
    _r_bore = _shaft_bore_r(polys, r_shaft)
    if _r_bore > 0.0:
        tags[_rr < _r_bore - 1e-6] = DOM_AIR
    # Retaining sleeve: a clean annulus, so a radial test is exact and cheaper
    # than a point-in-polygon over the whole half.  Nothing else lives between
    # the rotor OD and the sleeve OD, and both radii come from the ring the CAD
    # actually built.
    r_sl_in, r_sl_out = _sleeve_radii(polys)
    if r_sl_out > r_sl_in > 0.0:
        tags[(_rr > r_sl_in + 1e-6) & (_rr < r_sl_out - 1e-6)] = DOM_SLEEVE
    mags = polys.get("magnets") or []
    if mags:
        in_mag = np.zeros(len(T), bool)
        for mg, _pol in mags:
            in_mag |= contains_xy(mg, cx, cy)
        if cell is not None:
            in_mag = _periodic_in_magnet(V, T, in_mag, float(cell[0]), int(cell[1]))
        idx = np.where(in_mag)[0]
        if len(idx):
            ref = np.array([[mg.centroid.x, mg.centroid.y] for mg, _ in mags])
            _, j = cKDTree(ref).query(C[idx])
            tags[idx] = (DOM_MAG_BASE + j).astype(np.int16)
    return tags


def _canonicalize_exact_tiled_tags(Vs, Ts, tags_s, Vr, Tr, tags_r,
                                    polys, stator_copies, rotor_copies,
                                    stator_span, rotor_span, stator_fillet_r1=0.0):
    """Use one material-region owner per exact triangle orbit after cleanup.

    A copied cell has one physical region per triangle. CAD boolean and snap
    noise may shift a later copy's outline across a centroid. Every changed
    region needs a local same-circle CAD witness and a derived area budget.
    This is not a full CAD symmetry proof.
    Coil/magnet identities follow the rotated owner's polygon identity.
    """
    from scipy.spatial import cKDTree
    from shapely.geometry import Point
    from shapely.ops import unary_union
    from .exact_repeated_2d import refuse

    def _local_fillet_chord(boundary, point, expected_r):
        """Witness one chord of a CAD fillet, with four co-circular stations.

        The centre is fitted locally, while the radius is checked against the
        builder's requested fillet radius. Three arbitrary points alone do not
        witness an arc. A straight side, corner, or unrelated circle refuses.
        """
        if expected_r <= 0.0:
            return None
        from shapely.geometry import LineString
        rings = []
        if hasattr(boundary, "geoms"):
            rings.extend(boundary.geoms)
        else:
            rings.append(boundary)
        nearest = None
        q = np.asarray(point, dtype=float)
        for ring in rings:
            if not hasattr(ring, "coords"):
                continue
            coords = np.asarray(ring.coords, dtype=float)
            if len(coords) < 5:
                continue
            if np.linalg.norm(coords[0] - coords[-1]) <= 1e-10:
                coords = coords[:-1]
            n = len(coords)
            for j in range(n):
                a, b = coords[j], coords[(j + 1) % n]
                d = LineString((a, b)).distance(Point(q))
                if nearest is None or d < nearest[0]:
                    nearest = (d, coords, j)
        if nearest is None:
            return None
        d, coords, j = nearest
        n = len(coords)
        a, b = coords[j], coords[(j + 1) % n]
        for start in (j - 2, j - 1, j):
            v = coords[np.mod(np.arange(start, start + 4), n)]
            u, w = v[1] - v[0], v[2] - v[0]
            det = u[0] * w[1] - u[1] * w[0]
            if abs(det) < 1e-10:
                continue
            rhs = np.array((np.dot(u, u), np.dot(w, w))) / 2.0
            offset = np.linalg.solve(np.array((u, w)), rhs)
            center = v[0] + offset
            radii = np.linalg.norm(v - center, axis=1)
            if (abs(float(np.mean(radii)) - expected_r) > 1e-6
                    or float(np.max(np.abs(radii - expected_r))) > 1e-6):
                continue
            length = float(np.linalg.norm(b - a))
            if length <= 0.0 or length >= expected_r:
                continue
            sagitta = expected_r - math.sqrt(expected_r**2 - length**2 / 4.0)
            return (d, center, sagitta, tuple(a), tuple(b), length)
        return None

    def _area_bound(V, T, changed, region_area, witnesses):
        if region_area <= 0.0:
            return False, float("inf"), 0.0, 0.0
        tri = V[T[changed]]
        areas = 0.5 * np.abs(np.cross(tri[:, 1] - tri[:, 0],
                                      tri[:, 2] - tri[:, 0]))
        # Each unique changed chord pair contributes its actual two arc strips.
        # The factor two allows centroid-straddling triangles. The additional
        # relative cap equals the native 256-gon's fractional disk-area deficit.
        strip_area = 2.0 * sum(cur[5] * cur[2] + owner[5] * owner[2]
                               for cur, owner in witnesses.values())
        native_fraction = 1.0 - 256.0 * math.sin(2.0 * math.pi / 256.0) / (2.0 * math.pi)
        affected = float(np.sum(areas))
        limit = min(strip_area, native_fraction * region_area)
        return affected <= limit, affected, limit, native_fraction

    def region(tag, half):
        if half == "stator" and tag >= DOM_COIL_BASE:
            return DOM_COIL_BASE
        if half == "rotor" and tag >= DOM_MAG_BASE:
            return DOM_MAG_BASE
        return int(tag)

    def repair(V, T, tags, copies, span, half):
        if copies < 2:
            return tags
        C = V[T].mean(axis=1)
        theta = np.mod(np.arctan2(C[:, 1], C[:, 0]), 2.0 * math.pi)
        cell = np.minimum(np.floor(theta / span + 1e-9).astype(int), copies - 1)
        owner = np.flatnonzero(cell == 0)
        if len(owner) * copies != len(T):
            refuse(f"{half} material ownership has unequal cell triangle counts")
        tree = cKDTree(C[owner])
        image = np.empty(len(T), dtype=int)
        # A centroid match alone can conceal a changed triangle. Verify all
        # three vertices, independent of vertex order, and a one-to-one orbit.
        for k in range(copies):
            rows = np.flatnonzero(cell == k)
            a = -k * span
            cs, sn = math.cos(a), math.sin(a)
            rotated = np.stack((cs * V[T[rows], 0] - sn * V[T[rows], 1],
                                sn * V[T[rows], 0] + cs * V[T[rows], 1]), axis=-1)
            centres = rotated.mean(axis=1)
            dist, local = tree.query(centres)
            if (len(rows) != len(owner) or len(np.unique(local)) != len(owner)
                    or np.max(dist, initial=0.0) > 1e-6):
                refuse(f"{half} material ownership lacks a bijective triangle image")
            match = V[T[owner[local]]]
            # Nearest vertex distance tests the triangle as a geometric set.
            delta = np.linalg.norm(rotated[:, :, None, :] - match[:, None, :, :], axis=3)
            if (np.max(np.min(delta, axis=2), initial=0.0) > 1e-6
                    or np.max(np.min(delta, axis=1), initial=0.0) > 1e-6):
                refuse(f"{half} material ownership has nonidentical triangle vertices")
            image[rows] = owner[local]
        old = tags.copy()
        new = tags.copy()
        source_region = np.array([region(t, half) for t in tags[image]], dtype=int)
        actual_region = np.array([region(t, half) for t in tags], dtype=int)
        changed = np.flatnonzero(source_region != actual_region)
        if changed.size:
            differing_tri = V[T[changed]]
            changed_area_total = float(np.sum(0.5 * np.abs(np.cross(
                differing_tri[:, 1] - differing_tri[:, 0],
                differing_tri[:, 2] - differing_tri[:, 0]))))
            # Diagnostic only: a raw CAD edge may differ between slot-pair
            # copies, while the mesh is made from one processed cell. Distances
            # to the current CAD edge alone cannot identify which happened.
            from shapely.affinity import rotate as rotate_geom
            rotated_boundaries = {}
            if half == "stator":
                boundaries = {DOM_STATOR: polys["stator"].boundary,
                              DOM_COIL_BASE: unary_union(polys.get("coils") or []).boundary}
            else:
                mag_polys = [g for g, _ in (polys.get("magnets") or [])]
                boundaries = {DOM_ROTOR: polys["rotor"].boundary,
                              DOM_MAG_BASE: unary_union(mag_polys).boundary}
            witnesses = {}
            for i in changed:
                a, b = int(source_region[i]), int(actual_region[i])
                relevant = [boundaries[x] for x in (a, b) if x in boundaries]
                boundary_distance = (min(g.distance(Point(C[i])) for g in relevant)
                                     if relevant else float("inf"))
                # Measure the image of the owner's *raw CAD* boundary as
                # well. A differing raw-CAD membership at this same point
                # identifies a CAD repeat mismatch; equal membership
                # leaves the processed PSLG / tag path to investigate.
                k = int(cell[i])
                key = (k, DOM_STATOR if half == "stator" else a)
                if key not in rotated_boundaries:
                    rotated_boundaries[key] = rotate_geom(
                        boundaries[key[1]], k * span, origin=(0.0, 0.0),
                        use_radians=True) if key[1] in boundaries else None
                owner_edge = rotated_boundaries[key]
                owner_image_distance = (owner_edge.distance(Point(C[i]))
                                        if owner_edge is not None else float("inf"))
                owner_cad = (bool(polys["stator"].covers(Point(C[image[i]])))
                             if half == "stator" else None)
                current_cad = (bool(polys["stator"].covers(Point(C[i])))
                               if half == "stator" else None)
                cs, sn = math.cos(k * span), math.sin(k * span)
                inverse_centre = Point(cs * C[i, 0] + sn * C[i, 1],
                                       -sn * C[i, 0] + cs * C[i, 1])
                image_cad = (bool(polys["stator"].covers(inverse_centre))
                             if half == "stator" else None)
                # The only proven CAD source for this exception is the
                # requested inner tooth-tip fillet. Both local boundaries
                # must witness the same rotated analytic circle.
                fillet_r = float(stator_fillet_r1) if half == "stator" else 0.0
                current_arc = _local_fillet_chord(
                    boundaries[DOM_STATOR], C[i], fillet_r) if fillet_r else None
                image_arc = _local_fillet_chord(
                    owner_edge, C[i], fillet_r) if fillet_r and owner_edge is not None else None
                same_circle = ({a, b} == {DOM_AIR, DOM_STATOR}
                               and current_arc is not None and image_arc is not None
                               and np.linalg.norm(current_arc[1] - image_arc[1]) <= 1e-6)
                chord = (current_arc[2] + image_arc[2]) if same_circle else None
                region_area = float(polys["stator" if half == "stator"
                                          else "rotor"].area)
                if same_circle:
                    edge_key = (k, current_arc[3], current_arc[4],
                                image_arc[3], image_arc[4])
                    witnesses[edge_key] = (current_arc, image_arc)
                if (chord is None or boundary_distance > chord + 1e-6
                        or owner_image_distance > chord + 1e-6
                        or image_cad == current_cad):
                    refuse(
                    f"{half} {a}/{b} material regions differ away from CAD "
                    f"boundary (triangle={int(i)}, centre=({C[i, 0]:.6f},"
                    f" {C[i, 1]:.6f}) mm, boundary_distance="
                    f"{boundary_distance:.6f} mm, "
                    f"source_region={a}, actual_region={b}, cell={k}, "
                    f"owner_centre=({C[image[i], 0]:.6f},"
                    f" {C[image[i], 1]:.6f}) mm, "
                    f"owner_image_boundary_distance={owner_image_distance:.6f} mm, "
                    f"local_arc={current_arc}, owner_arc={image_arc}, "
                    f"region_area={region_area:.9g} mm2, "
                    f"changed_area={changed_area_total:.9g} mm2, "
                    f"witnessed_chords={len(witnesses)}, "
                    f"owner_cad_stator={owner_cad}, "
                    f"image_cad_stator={image_cad}, "
                    f"current_cad_stator={current_cad})")
            region_area = float(polys["stator" if half == "stator" else "rotor"].area)
            area_ok, changed_area, area_limit, native_fraction = _area_bound(
                V, T, changed, region_area, witnesses)
            if not area_ok:
                refuse(
                    f"{half} changed triangle area {changed_area:.9g} mm2 exceeds "
                    f"local chord-strip / native-circle bound {area_limit:.9g} mm2 "
                    f"for CAD region {region_area:.9g} mm2; "
                    f"fraction={changed_area / region_area:.9g}, "
                    f"native_circle_fraction={native_fraction:.9g}, "
                    f"witnessed_chords={len(witnesses)}")
        generic = source_region < (DOM_COIL_BASE if half == "stator" else DOM_MAG_BASE)
        new[generic] = source_region[generic].astype(new.dtype)
        special = np.flatnonzero(~generic)
        if special.size:
            items = ((polys.get("coils") or []) if half == "stator" else
                     [g for g, _ in (polys.get("magnets") or [])])
            if not items:
                refuse(f"{half} identity-bearing material has no CAD polygons")
            base = DOM_COIL_BASE if half == "stator" else DOM_MAG_BASE
            source_ids = tags[image[special]].astype(int) - base
            if np.any(source_ids < 0) or np.any(source_ids >= len(items)):
                refuse(f"{half} owner polygon identity is invalid")
            centres = np.array([[g.centroid.x, g.centroid.y] for g in items])
            tree_ids = cKDTree(centres)
            for k in range(copies):
                rows = special[cell[special] == k]
                if not len(rows):
                    continue
                source = np.unique(tags[image[rows]].astype(int) - base)
                a = k * span
                cs, sn = math.cos(a), math.sin(a)
                target = np.column_stack((cs * centres[source, 0] - sn * centres[source, 1],
                                          sn * centres[source, 0] + cs * centres[source, 1]))
                distance, identity = tree_ids.query(target)
                limit = 0.005 if half == "stator" else _ROTOR_DEFEATURE_MM
                if len(np.unique(identity)) != len(source) or np.max(distance) > limit:
                    refuse(f"{half} polygon identities are not rotated copies")
                lookup = dict(zip(source.tolist(), identity.tolist()))
                new[rows] = np.asarray([base + lookup[int(tags[image[i]]) - base]
                                        for i in rows], dtype=new.dtype)
        return old if np.array_equal(old, new) else new

    return (repair(Vs, Ts, tags_s, int(stator_copies), float(stator_span), "stator"),
            repair(Vr, Tr, tags_r, int(rotor_copies), float(rotor_span), "rotor"))


# ── public entry point ───────────────────────────────────────────────────────
def geo_mesh_halves(p: Dict, polys: Dict, outer_air_factor: float = 1.2,
                    density: float = 1.2, n_sectors: int = 1,
                    n_slip: int = _DEFAULT_N_SLIP,
                    r_si: float = 0.0, r_ro: float = 0.0,
                    air_mesh_mm: float = 0.0,
                    r1_band: float = 0.0, r2_band: float = 0.0,
                    mesh_edge_mm: float = 0.0,
                    part_mesh_mm: Optional[Dict] = None,
                    skin_layers: Optional[Dict] = None):
    """Solver-ready halves in DOM_* tags, geometry-driven CDT:
    (mesh_s, tags_s, cls_s, mesh_r, tags_r, cls_r) — same signature as
    iron_template.template_solver_halves.  Full ring only for now (n_sectors
    handled by the caller's fallback until the sector clone lands).

    r_si / r_ro (belt spec radii, mm) pin the gap rings so the belt welds by
    node identity.  They are REQUIRED to come from a source that matches the
    belt — the stator bore lives on an INTERIOR ring (the polygon exterior min
    is the yoke, not the bore), so _radius_span would grid the wrong circle."""
    from skfem import MeshTri
    _LAST_CELL_TILE.set(None)

    # ── SB_WIRE_SIMPLIFY_MM (study knob, default off): Douglas-Peucker the
    # wire outlines before meshing.  Keeps every true corner (rectangles stay
    # rectangles), drops fillet-arc points within the tolerance — the wire
    # boundary is what pins the mesh density floor (measured: max element
    # size saturates at ~4 mm because of it).  Physics topology untouched:
    # every strand keeps its own region, only its outline gets fewer chords.
    _wsimp = 0.0
    try:
        _wsimp = float(_os_gm.environ.get("SB_WIRE_SIMPLIFY_MM", "0") or 0.0)
    except ValueError:
        _wsimp = 0.0
    if _wsimp > 0 and polys.get("coils"):
        polys = dict(polys)
        _n0 = sum(len(w.exterior.coords) for w in polys["coils"]
                  if w is not None and not w.is_empty)
        polys["coils"] = [
            (w.simplify(_wsimp, preserve_topology=True)
             if w is not None and not w.is_empty else w)
            for w in polys["coils"]]
        _n1 = sum(len(w.exterior.coords) for w in polys["coils"]
                  if w is not None and not w.is_empty)
        log.info("SB_WIRE_SIMPLIFY_MM=%.3g: coil outline points %d -> %d",
                 _wsimp, _n0, _n1)

    # gap-facing radii: belt spec first, else the geometry params (NEVER the
    # polygon span — the stator bore is an interior ring).
    r_bore = float(r_si) or float(p.get("stator_inner_radius") or 0.0)
    r_od = float(r_ro) or float(p.get("rotor_outer_radius") or 0.0)
    r_out_iron = _radius_span(polys["stator"])[1]           # yoke OD (exterior)
    r_sh = float(p.get("rotor_inner_radius") or _radius_span(polys["rotor"])[0])
    # Retaining ring: [r_sleeve_in, r_od].  (0.0, 0.0) — and therefore
    # r_sleeve_in = 0.0 — on every machine without one, which makes every
    # rotor-mesher call below byte-identical to what it was.
    r_sleeve_in, _r_sleeve_out = _sleeve_radii(polys)
    r_outer = r_out_iron * float(outer_air_factor)
    # Cell area (mm²).  mesh_edge_mm is the UI "Max element size": honour it as
    # the actual TRIANGLE EDGE (area = 0.433·L² for an equilateral), so the
    # rotor/stator iron interior meshes at the size the user asked for.  The
    # legacy density mapping (0.6/density = 0.3·mesh, i.e. LINEAR in size →
    # edges ~2× finer than requested) stays as fallback for callers that don't
    # pass an explicit edge.  Fillet arcs still refine locally via the boundary
    # densification — only the interior sizing changes.
    if float(mesh_edge_mm or 0.0) > 0:
        area = max(0.12, 0.4330 * float(mesh_edge_mm) ** 2)
    else:
        area = max(0.12, 0.6 / max(0.3, float(density)))
    # air EDGE size (mm): the requested air size, else a coarse default that is
    # not tied to the (possibly very fine) iron cell — the open air / shaft /
    # far-field carry little flux, so ~3 mm keeps them cheap.  Used for both the
    # coarse region area AND the far-field circle discretisation.
    iron_edge = math.sqrt(max(area, 1e-6) / 0.4330)
    air_mm = (float(air_mesh_mm) if float(air_mesh_mm or 0.0) > 0
              else max(3.0, 2.0 * iron_edge))
    log.info("geo air edge: %.3f mm (%s; iron edge %.3f mm)", air_mm,
             "requested" if float(air_mesh_mm or 0.0) > 0 else "default max(3, 2*iron edge)", iron_edge)
    # PER-PART element size: every solid part already owns a CDT region seed
    # (stator iron / each coil / rotor steel / each magnet), so a requested part
    # size is simply that seed's target cell area.  Parts not requested keep the
    # global `area`, so an empty request is bit-identical to the previous mesh.
    part_area = _part_areas(part_mesh_mm)
    if part_area:
        log.info("geo per-part element size: %s (global %.3f mm)",
                 ", ".join(f"{k}={math.sqrt(v / 0.4330):.3f}mm"
                           for k, v in sorted(part_area.items())), iron_edge)
    # "Wire cell" factor — travels in the same dict but is NOT a size, so it is
    # read out separately and handed to the stator meshers only (the winding is
    # the only thing it touches).
    coil_rel = _coil_rel_of(part_mesh_mm)
    if coil_rel and "coil" in part_area:
        log.info("wire cell: coil_rel=%.3g ignored — explicit coil size wins",
                 coil_rel)
    elif coil_rel:
        log.info("wire cell: coil_rel=%.3g (x the wire height)", coil_rel)

    _ns = max(1, int(n_sectors))

    # ── SLOT/POLE CELL TILING (default; SB_GEO_TILE=0 opts out) ─────────────
    # Mesh ONE slot-pitch (stator) / pole-pitch (rotor) cell with clone-identical
    # radial chains and rotate-copy it.  Every junction is then the SAME
    # junction, so the CDT discretisation error is exactly slot/pole-periodic:
    # its torque signature lands ONLY on the physical cogging orders, and a 1/S
    # sector is a bit-exact subset of the full ring (sector == full by
    # construction).  A whole-wedge CDT instead leaves TWO unique seams whose
    # neighbourhoods differ → a static defect the model symmetry replicates →
    # broadband torque noise (measured: S=4 even orders, S=2 all orders).
    _n_slots = int(round(float(p.get("num_slots") or 0)))
    _n_poles = int(round(float(p.get("num_poles") or 0)))
    # STATOR cell = a PAIR of slots (2 slot pitches).  The CQ builder creates
    # slots in MIRRORED pairs about each pair ray — a single-slot rotational
    # copy reproduces the SAME chirality everywhere, so every ODD slot's mesh
    # missed the true (mirrored) geometry by ~6% of the coil area (measured
    # coverage 1.00/0.94 alternating; wires visibly off the outlines).  The
    # slot SET is invariant only under rotation by TWO pitches — tile that.
    # ROTOR pole cells are mirror-symmetric about their own centreline
    # (coverage 1.00 on every pole), so single-pole tiling stays exact.
    _n_pairs = _n_slots // 2
    _tile = (_SB_GEO_TILE and _n_slots >= 4 and _n_slots % 2 == 0
             and _n_poles >= 2
             and n_slip % _n_pairs == 0 and n_slip % _n_poles == 0
             and _n_pairs % _ns == 0 and _n_poles % _ns == 0)
    if _tile:
        # a coil crossing a cell ray would be sliced by every copy — the cut
        # must pass mid-tooth.  Pair-periodic geometry ⇒ checking ray θ=0 is
        # enough for all rays.
        from shapely.geometry import LineString as _LS
        _ray0 = _LS([(max(r_bore - 1.0, 0.1), 0.0), (r_out_iron + 1.0, 0.0)])
        if any(c is not None and not c.is_empty and c.intersects(_ray0)
               for c in (polys.get("coils") or [])):
            log.info("geo tile: coil crosses the θ=0 ray — whole-wedge fallback")
            _tile = False
    if _EXACT_LABEL_OWNERSHIP.get() and not _tile:
        from .exact_repeated_2d import refuse
        refuse("stator/rotor material ownership requires a valid cell tile before meshing")
    Vs = None
    _rotor_cell = None                                   # (span, copies) of the tiled rotor cell: the magnet tags follow it
    if _tile:
        try:
            _span_s = 2.0 * math.pi / _n_pairs           # 2 slot pitches
            _span_r = 2.0 * math.pi / _n_poles
            Vc, Tc = _mesh_stator_sector(polys, r_bore, r_out_iron, r_outer,
                                         n_slip, _span_s, area, air_mm, _Q,
                                         r2_band=r2_band, cell=True,
                                         part_area=part_area,
                                         coil_rel=coil_rel)
            Vs, Ts = _tile_cells(Vc, Tc, _span_s, _n_pairs // _ns)
            Vcr, Tcr = _mesh_rotor_sector(polys, r_od, r_sh, n_slip, _span_r,
                                          area, air_mm, _Q, r1_band=r1_band,
                                          cell_copies=_n_poles,
                                          part_area=part_area,
                                          r_sleeve_in=r_sleeve_in,
                                          skin=skin_layers)
            Vr, Tr = _tile_cells(Vcr, Tcr, _span_r, _n_poles // _ns)
            _rotor_cell = (_span_r, _n_poles // _ns)
            log.info("geo tile: stator %d x pair-cell(%dtri) = %dtri, rotor "
                     "%d x cell(%dtri) = %dtri (1/%d)", _n_pairs // _ns,
                     len(Tc), len(Ts), _n_poles // _ns, len(Tcr), len(Tr), _ns)
        except MeshBudgetExceeded:
            # The whole-wedge fallback re-runs the SAME refinement on the same
            # geometry — it would hit the same cap after burning another capped
            # run.  The budget verdict is about the geometry, not the tiling.
            raise
        except Exception as _te:
            if _EXACT_LABEL_OWNERSHIP.get():
                from .exact_repeated_2d import refuse
                refuse(f"cell tiling failed before material ownership: {_te}")
            # Fail closed on a gmsh/netgen CDT failure: the whole-wedge build
            # is a different mesh (two unique seams), not a repair of this one.
            from motor_ai_sim.simulation.geo_mesh_gmsh import GmshCDTError
            from motor_ai_sim.simulation.geo_mesh_netgen import NetgenCDTError
            if isinstance(_te, (GmshCDTError, NetgenCDTError)):
                raise
            log.warning("geo tile failed (%s) — whole-wedge fallback", _te)
            Vs = None
            _rotor_cell = None
    if Vs is None:
        if _ns > 1:                                    # 1/N wedge
            span = 2.0 * math.pi / _ns
            Vs, Ts = _mesh_stator_sector(polys, r_bore, r_out_iron, r_outer,
                                         n_slip, span, area, air_mm, _Q,
                                         r2_band=r2_band, part_area=part_area,
                                         coil_rel=coil_rel)
            Vr, Tr = _mesh_rotor_sector(polys, r_od, r_sh, n_slip, span,
                                        area, air_mm, _Q, r1_band=r1_band,
                                        part_area=part_area,
                                        r_sleeve_in=r_sleeve_in,
                                        skin=skin_layers)
        else:                                          # full ring
            Vs, Ts = _mesh_stator_half(polys, r_bore, r_out_iron,
                                       r_outer, n_slip, area, air_mm, _Q,
                                       r2_band=r2_band, part_area=part_area,
                                       coil_rel=coil_rel)
            Vr, Tr = _mesh_rotor_half(polys, r_od, r_sh, n_slip, area, air_mm, _Q,
                                      r1_band=r1_band, part_area=part_area,
                                      r_sleeve_in=r_sleeve_in,
                                      skin=skin_layers)
    # Armed budget, second gate: the per-cell Steiner cap bounds each Triangle
    # RUN, but tiling multiplies a cell by its copy count and the two halves
    # add — the number the FEM will actually assemble is checked here, before
    # tagging/solving pays for it.
    _cap = _TRI_BUDGET["v"]
    if _cap and len(Ts) + len(Tr) > int(_cap):
        raise MeshBudgetExceeded(
            "mesh budget: {} stator + {} rotor triangles exceed the {}-triangle "
            "budget. A mesh this size cannot finish inside the optimizer's "
            "per-candidate time cap, so the candidate is rejected before any "
            "FEM time is spent.".format(len(Ts), len(Tr), int(_cap)))
    # Prune UNREFERENCED vertices (Triangle keeps every input point in the output
    # even when no triangle uses it — seen on the sector cut chains in the outer
    # air).  An unreferenced vertex is a zero stiffness row; on the large-format machine they
    # happened to be killed by the outer-circle Dirichlet or merged into a live
    # cut partner, but on the 40/100 mm at least one stayed free → singular
    # matrix ("failed to factorize").  Dropping them is exact: they carry no FEM
    # meaning, and the belt weld / cut pairing / Dirichlet all key on coordinates.
    def _prune(V, T):
        used = np.unique(T)
        if used.size == len(V):
            return V, T
        remap = np.full(len(V), -1, np.int64)
        remap[used] = np.arange(used.size)
        return V[used], remap[T]
    Vs, Ts = _prune(Vs, Ts)
    Vr, Tr = _prune(Vr, Tr)
    # zero-area slivers (defeatured-iron vs magnet-outline chains) crash the
    # FEM assembly — collapse them, protecting the slip/shaft grid rings that
    # the belt welds BY node identity.
    # The moving-band rings R1/R2 are the halves' gap-facing boundary when the
    # harmonic macro owns the gap: the macro couples them node by node on the
    # uniform slip grid, so they are protected like the bore/OD rings (without
    # this the cell-seam node of R2 was collapsed into the radial cut chain —
    # 1002 of 1008 grid nodes, on Triangle and gmsh alike).
    Vs, Ts = _collapse_slivers(Vs, Ts, keep_r=(r_bore,)
                               + ((float(r2_band),) if 0.0 < r2_band < r_bore - 1e-6
                                  else ()))
    _r_bore = _shaft_bore_r(polys, r_sh)
    _keep_r = [r_od, r_sh] + ([_r_bore] if _r_bore > 0.0 else [])         + ([r_sleeve_in] if r_sleeve_in > 0.0 else []) \
        + ([float(r1_band)] if r1_band > r_od + 1e-6 else [])
    Vr, Tr = _collapse_slivers(Vr, Tr, keep_r=tuple(_keep_r))
    Vs, Ts = _prune(Vs, Ts)
    Vr, Tr = _prune(Vr, Tr)

    tags_s = _tag_stator(Vs, Ts, polys, r_out_iron)
    tags_r = _tag_rotor(Vr, Tr, polys, r_sh, cell=_rotor_cell)
    if _EXACT_LABEL_OWNERSHIP.get():
        if _rotor_cell is None:
            from .exact_repeated_2d import refuse
            refuse("material ownership requires actual stator and rotor cell tiling")
        tags_s, tags_r = _canonicalize_exact_tiled_tags(
            Vs, Ts, tags_s, Vr, Tr, tags_r, polys,
            _n_pairs // _ns, _n_poles // _ns,
            _span_s, _span_r, p.get("stator_fillet_r1") or 0.0)
    if Vs is not None and _rotor_cell is not None:
        _LAST_CELL_TILE.set({"stator_copies": int(_n_pairs // _ns),
                             "rotor_copies": int(_n_poles // _ns),
                             "stator_cell_triangles": int(len(Tc)),
                             "rotor_cell_triangles": int(len(Tcr))})

    mesh_s = MeshTri(np.ascontiguousarray(Vs.T) * 1e-3, np.ascontiguousarray(Ts.T))
    mesh_r = MeshTri(np.ascontiguousarray(Vr.T) * 1e-3, np.ascontiguousarray(Tr.T))

    def _cls_s(x, y):
        return DOM_STATOR
    def _cls_r(x, y):
        return DOM_ROTOR
    _cls_s.polys = polys
    _cls_r.polys = polys
    return mesh_s, tags_s, _cls_s, mesh_r, tags_r, _cls_r
