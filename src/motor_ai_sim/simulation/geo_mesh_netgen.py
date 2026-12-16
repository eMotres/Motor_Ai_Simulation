# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""Netgen backend for the geometry-driven mesher's constrained triangulation.

Netgen (NGSolve project, LGPL-2.1, pip package `netgen-mesher`) is the third
CDT backend next to Triangle and gmsh (docs/MESHER_NETGEN_2026-09-30.md).  Being
LGPL it can run in-process next to Intel MKL/PARDISO under any project licence.
Like `geo_mesh_gmsh.triangulate_gmsh` it replaces exactly ONE call of the
geometry mesher, `geo_mesh._triangulate`: the quality triangulation of the
planar straight-line graph (PSLG) that `geo_mesh.py` builds itself.  Every
other feature (skin layers, per-part sizes, wire cells, cusp/sliver guards,
tiling, tagging, moving-band rings, mesh budget) is shared code.

Contract (the same as the gmsh backend and Triangle `-Y`):

* the returned vertex array STARTS with the input vertices, in input order
  (unused ones included; `geo_mesh_halves` prunes them), bit-exact;
* no point is inserted on a DOMAIN-BOUNDARY segment (cut rays, gap rings, rims
  of the structured skin/wire patches, hole outlines, embedded dangling
  segments): each is an OCC edge with an EMPTY netgen partition, so its two
  end vertices are its only mesh nodes.  INTERIOR segments (material
  interfaces between two meshed faces) get a fixed uniform partition at their
  target size;
* free PSLG vertices inside a face (wire lattices, the iron grading next to
  the shaft skin) are mesh nodes: they are glued into the face as internal
  vertices, and so are dangling segments;
* holes are the faces holding a hole marker; region seeds set a per-region
  maximum cell edge (last seed inside a face wins); a face without a seed has
  no cap;
* triangles are counter-clockwise.

Why OCC and not `netgen.geom2d`: the spline geometry has no way to keep a
segment whole.  Its 1-D partition re-divides every spline by the local mesh
size, which a finer neighbour or a domain cap drives below the segment length
(measured on the 40 mm stator cell: 54 of 278 boundary segments split at the
default grading, 36 still at grading 10).  The OCC geometry takes an explicit
per-edge partition (`Edge.partition`, normalized curve parameters in (0, 1)),
which netgen honours exactly.

Sizing: the 1-D mesh is fixed as above; netgen's 2-D advancing front then
grades the interior from that boundary with `grading` (h may grow by about
`grading` x the distance) under the per-face caps (`Face.maxh`).  The
per-segment target of an interior interface is the gmsh backend's
(`geo_mesh_gmsh._segment_sizes`: min(length, 2.5 x local feature size), never
finer than a frozen segment facing it), capped by the adjacent faces' targets.

Determinism: one thread (`parallel_meshing=False`), a fixed build order, and a
process lock; the same PSLG gives the same mesh node for node.
"""
from __future__ import annotations

import logging
import math
import os
import threading
import time
from typing import Dict, List, Optional, Tuple

import numpy as np

log = logging.getLogger(__name__)

#: The netgen-mesher release this backend was validated on
#: (docs/MESHER_NETGEN_2026-09-30.md).  Another release still runs; provenance
#: flags it.
NETGEN_VALIDATED = "6.2.2607"
# Netgen grading (h grows by about GRADING x distance from the boundary).
# Measured on the production builds of L12, L13 @ 0.61 mm and L155
# (docs/MESHER_NETGEN_2026-09-30.md): 0.3 (netgen's default) gives 1.15-1.35x
# gmsh's element count, 0.5 the same count as gmsh (0.97-1.03x) with a better
# worst angle, 1.0 fewer elements but rotor slivers (0.9 deg on L12).
_GRADING = 0.5
# Interior interface segments are partitioned by their LOCAL feature size (growth in mm per mm away from a narrow spot), not by their narrowest spot over
# their whole length.  SB_NETGEN_GRADED_INTERFACE=0 restores the uniform partition (A/B comparisons).
_GRADE_INTERFACES = os.environ.get("SB_NETGEN_GRADED_INTERFACE", "1").lower() not in ("0", "false")
_GROWTH_G = 0.5
_LOCK = threading.Lock()


class NetgenCDTError(RuntimeError):
    """The netgen backend could not triangulate the PSLG (loud, never silent).

    FAIL CLOSED (owner 2026-10-01, netgen is the default mesher): this is a
    mesh REJECT.  Nothing retries on gmsh or Triangle.  ``provenance`` names
    the backend and library version that rejected the mesh, and the same text
    is appended to the message so it reaches the API error / optimizer log."""

    def __init__(self, msg: str = "") -> None:
        self.provenance = {"backend": "netgen", "netgen": netgen_version(),
                           "validated": NETGEN_VALIDATED, "rejected": True}
        super().__init__("%s [mesh rejected; backend=netgen %s]"
                         % (msg, self.provenance["netgen"]))


def _env_float(name: str, default: float) -> float:
    try:
        v = float(os.environ.get(name, "") or default)
    except ValueError:
        return default
    return v if v > 0 else default


def netgen_version() -> Optional[str]:
    try:
        import netgen
        return str(getattr(netgen, "__version__", "?"))
    except Exception:  # noqa: BLE001
        return None


def _graded_partition(P0, P1, h_side, lines, tree, skip_ids, K, growth, seg_len, frozen):
    """Normalized partition (parameters in (0, 1)) of ONE interior interface segment, graded by the LOCAL feature size.

    The uniform partition of the whole segment used the size of its narrowest spot (K x the distance to the nearest foreign segment): a 21 mm tooth wall that
    passes 0.12 mm from a winding patch for 1 mm was cut every 0.3 mm over its whole length, and the empty slot below the coil showed a dense band of sliver
    triangles down both walls.  Here the size at a point is the segment rule of ``geo_mesh_gmsh._segment_sizes`` taken at the point's OWN nearest foreign segment
    (min(length, K x distance), never finer than a frozen segment facing it), capped by the adjacent faces' targets ``h_side``, then grown away from a narrow spot
    by ``growth`` (mm per mm) and integrated into nodes.  Never finer than the uniform partition; where the distance is constant it IS that partition, so a short
    or evenly spaced segment keeps exactly its old nodes."""
    from shapely.geometry import Point
    P0 = np.asarray(P0, float)
    P1 = np.asarray(P1, float)
    Ls = float(np.hypot(*(P1 - P0)))
    cap = min(Ls, h_side)
    m = int(min(400, max(8, math.ceil(Ls / max(0.25 * min(cap, 1.0), 1e-3)))))
    ds = Ls / m
    sm = np.arange(m + 1) * ds
    h = np.full(m + 1, cap)
    r = cap / K
    for i in range(m + 1):
        pt = Point(P0 + (P1 - P0) * (i / m))
        d, near = np.inf, -1
        for c in tree.query(pt.buffer(r)):
            c = int(c)
            if c in skip_ids:
                continue
            dc = float(pt.distance(lines[c]))
            if dc < d:
                d, near = dc, c
        if near >= 0:
            hl = min(Ls, K * d)
            if frozen[near]:
                hl = min(Ls, max(hl, float(seg_len[near])))
            h[i] = min(cap, max(hl, 1e-4))
    for i in range(1, m + 1):                       # growth envelope, forward and back
        h[i] = min(h[i], h[i - 1] + growth * ds)
    for i in range(m - 1, -1, -1):
        h[i] = min(h[i], h[i + 1] + growth * ds)
    inv = 0.5 * (1.0 / h[:-1] + 1.0 / h[1:]) * ds      # elements along the segment: integral of ds / h
    cum = np.concatenate([[0.0], np.cumsum(inv)])
    n = max(1, int(math.ceil(cum[-1] - 1e-9)))
    if n == 1:
        return np.array([], float)
    t = np.interp(cum[-1] * np.arange(1, n) / n, cum, sm) / Ls
    uniform = np.arange(1, n) / n
    return uniform if np.allclose(t, uniform, atol=1e-9) else t         # evenly spaced: bit-identical to the uniform partition


def triangulate_netgen(V, S, area: float, hole_pts=None, regions=None,
                       budget: Optional[int] = None, fixed_segments=None,
                       segment_sizes=None
                       ) -> Tuple[np.ndarray, np.ndarray]:
    """Constrained quality triangulation of the PSLG (V mm, S index pairs).

    See the module docstring for the contract.  `budget` (triangles) arms the
    optimizer fence: a predicted or actual count above it raises
    geo_mesh.MeshBudgetExceeded before/after meshing."""
    import netgen.meshing as ngm
    import netgen.occ as occ
    from shapely.geometry import Point
    from shapely.geometry.polygon import orient
    from shapely.prepared import prep
    from motor_ai_sim.simulation.geo_mesh import MeshBudgetExceeded
    # The PSLG analysis is the gmsh backend's (pure shapely/numpy; gmsh itself
    # is imported only inside triangulate_gmsh).
    from motor_ai_sim.simulation.geo_mesh_gmsh import (
        _EQ, _LFS_K, _edge_of_area, _faces, _feature_sizes, _ring_use_counts,
        _segment_sizes)

    V = np.asarray(V, float).reshape(-1, 2)
    S = np.asarray(S, np.int64).reshape(-1, 2)
    S = S[S[:, 0] != S[:, 1]]
    S = np.unique(np.sort(S, axis=1), axis=0)
    fixed_keys = {tuple(sorted(map(int, row))) for row in
                  np.asarray(fixed_segments if fixed_segments is not None else [],
                             np.int64).reshape(-1, 2)}
    size_by_edge = {tuple(sorted((int(row[0]), int(row[1])))): float(row[2])
                    for row in np.asarray(
                        segment_sizes if segment_sizes is not None else [],
                        float).reshape(-1, 3)}
    nV = len(V)
    holes = np.zeros((0, 2)) if hole_pts is None else \
        np.asarray(hole_pts, float).reshape(-1, 2)
    grading = _env_float("SB_NETGEN_CDT_GRADING", _GRADING)
    K = _env_float("SB_GMSH_CDT_LFS_K", _LFS_K)

    try:
        faces = _faces(V, S)
    except Exception as e:  # noqa: BLE001 — GmshCDTError from the shared helper
        raise NetgenCDTError(str(e)) from e
    if not faces:
        raise NetgenCDTError("PSLG encloses no face")
    pf = [prep(f) for f in faces]
    keep = [not any(pf[i].contains(Point(h)) for h in holes)
            for i in range(len(faces))]
    tgt: List[Optional[float]] = [None] * len(faces)
    if regions is not None and len(regions):
        for row in np.asarray(regions, float):
            pt = Point(row[0], row[1])
            for i in range(len(faces)):
                if keep[i] and pf[i].contains(pt):
                    tgt[i] = _edge_of_area(row[3]) if row[3] > 0 else None
                    break
    elif area and area > 0:
        tgt = [_edge_of_area(area)] * len(faces)

    # budget PREFLIGHT, before any netgen work (the gmsh backend's rule)
    pred = sum(faces[i].area / (_EQ * tgt[i] ** 2)
               for i in range(len(faces)) if keep[i] and tgt[i])
    _t0 = time.time()
    if budget and pred > 2.0 * budget:
        raise MeshBudgetExceeded(
            "mesh budget: this cross-section needs ~{:.0f} triangles at its "
            "target sizes (budget {}); rejected before meshing."
            .format(pred, int(budget)))

    key = {(float(x), float(y)): i for i, (x, y) in
           reversed(list(enumerate(V)))}          # first index wins on dups
    seg_id = {(int(a), int(b)): k for k, (a, b) in enumerate(S)}
    L = np.linalg.norm(V[S[:, 0]] - V[S[:, 1]], axis=1)
    lfs, near = _feature_sizes(V, S)
    uses = _ring_use_counts(S, faces, keep, key, seg_id)
    frozen = uses != 2
    h_seg = _segment_sizes(L, lfs, near, frozen, K)
    fixed = np.asarray([tuple(map(int, row)) in fixed_keys for row in S], bool)
    if size_by_edge:
        missing = [tuple(map(int, row)) for row in S
                   if tuple(map(int, row)) not in size_by_edge]
        if missing:
            raise NetgenCDTError("explicit segment sizing misses %d normalized "
                                 "edge(s)" % len(missing))
        h_seg = np.asarray([size_by_edge[tuple(map(int, row))] for row in S])

    def _vid(c):
        i = key.get((float(c[0]), float(c[1])))
        if i is None:
            raise NetgenCDTError("face ring vertex (%.6f, %.6f) is not a PSLG "
                                 "vertex" % (c[0], c[1]))
        return i

    with _LOCK:
        try:
            ngm.SetMessageImportance(0)
            vx: Dict[int, object] = {}
            ed: Dict[int, object] = {}
            side_tgt: Dict[int, List[float]] = {}

            def _VX(i):
                v = vx.get(i)
                if v is None:
                    v = occ.Vertex(occ.gp_Pnt(float(V[i, 0]), float(V[i, 1]), 0.0))
                    vx[i] = v
                return v

            def _ED(k):
                e = ed.get(k)
                if e is None:
                    e = occ.Edge(_VX(int(S[k, 0])), _VX(int(S[k, 1])))
                    ed[k] = e
                return e

            occ_faces = []
            kept = []
            for i, f in enumerate(faces):
                if not keep[i]:
                    continue
                fo = orient(f, 1.0)          # exterior CCW, interiors CW
                wires = []
                for ring in [fo.exterior] + list(fo.interiors):
                    c = list(ring.coords)
                    es = []
                    for j in range(len(c) - 1):
                        a, b = _vid(c[j]), _vid(c[j + 1])
                        k = seg_id.get((min(a, b), max(a, b)))
                        if k is None:
                            raise NetgenCDTError("face ring edge %d-%d is not a "
                                                 "PSLG segment" % (a, b))
                        if tgt[i]:
                            side_tgt.setdefault(k, []).append(float(tgt[i]))
                        e = _ED(k)
                        es.append(e if a < b else e.Reversed())
                    wires.append(occ.Wire(es))
                F = occ.Face(wires[0])
                if len(wires) > 1:
                    F0 = F
                    F = occ.Face(F0, wires)
                    if abs(F.mass - f.area) > 1e-6 * f.area:
                        F = occ.Face(F0, [wires[0]] + [w.Reversed() for w in wires[1:]])
                if abs(F.mass - f.area) > 1e-6 * f.area:
                    raise NetgenCDTError("face %d: the OCC face (area %.6g) does "
                                         "not match the PSLG face (area %.6g)"
                                         % (i, F.mass, f.area))
                F.name = "f%d" % i
                if tgt[i]:
                    F.maxh = float(tgt[i])
                occ_faces.append(F)
                kept.append(i)
            # 1-D mesh fixed here: boundary segments whole, interfaces graded by the local feature size
            npiece = 0
            _lines = _tree = _share = None
            if _GRADE_INTERFACES and not size_by_edge:
                import shapely
                from shapely.geometry import LineString
                _lines = [LineString([V[a], V[b]]) for a, b in S]
                _tree = shapely.STRtree(_lines)
                _share = {}
                for _k, (_a, _b) in enumerate(S):
                    _share.setdefault(int(_a), []).append(_k)
                    _share.setdefault(int(_b), []).append(_k)
                _share = {i: _share.get(i, []) for i in range(nV)}
            for k, e in ed.items():
                n = 1
                part = None
                if not frozen[k] and not fixed[k]:
                    h = min([float(h_seg[k])] + side_tgt.get(k, []))
                    n = max(1, int(math.ceil(L[k] / h - 1e-9)))
                    if _GRADE_INTERFACES and not size_by_edge and n > 3:
                        part = _graded_partition(
                            V[S[k, 0]], V[S[k, 1]], min(side_tgt.get(k, [np.inf])), _lines, _tree,
                            {k} | set(_share[int(S[k, 0])]) | set(_share[int(S[k, 1])]),
                            K, _GROWTH_G, L, frozen)
                        n = len(part) + 1
                if part is None:
                    part = np.array([j / n for j in range(1, n)], float)
                e.partition = part
                npiece += n
            # dangling segments and free vertices inside a kept face: glued
            # in as internal edges/vertices (Triangle and gmsh keep them too)
            extra = []
            n_dangle = 0
            for k in range(len(S)):
                if k in ed:
                    continue
                m = Point(0.5 * (V[S[k, 0]] + V[S[k, 1]]))
                if any(pf[i].contains(m) for i in kept):
                    e = _ED(k)
                    e.partition = np.array([], float)
                    extra.append(e)
                    n_dangle += 1
            on_seg = np.zeros(nV, bool)
            on_seg[S.ravel()] = True
            n_free = 0
            free_in = []
            for v in np.where(~on_seg)[0]:
                pt = Point(V[v])
                if any(pf[i].contains(pt) for i in kept):
                    extra.append(_VX(int(v)))
                    free_in.append(int(v))
                    n_free += 1
            shape = occ.Compound(occ_faces)
            if extra:
                shape = occ.Glue([shape] + extra)
            geo = occ.OCCGeometry(shape, dim=2)
            try:
                mesh = geo.GenerateMesh(maxh=1e6, grading=grading,
                                        parallel_meshing=False)
            except Exception as e:  # noqa: BLE001 — re-raised loudly
                raise NetgenCDTError("netgen failed to mesh the PSLG (%d vertices, "
                                     "%d segments, %d faces): %s"
                                     % (nV, len(S), len(occ_faces), e)) from e
            P = np.array([[p[0], p[1]] for p in mesh.Points()], float)
            els = mesh.Elements2D()
            T = np.empty((len(els), 3), np.int64)
            fidx = np.empty(len(els), np.int64)
            for n_, el in enumerate(els):
                vs = el.vertices
                if len(vs) != 3:
                    raise NetgenCDTError("netgen produced a non-triangle element "
                                         "(%d nodes)" % len(vs))
                T[n_] = (vs[0].nr - 1, vs[1].nr - 1, vs[2].nr - 1)
                fidx[n_] = el.index
            mat = {int(ix): mesh.GetMaterial(int(ix)) for ix in np.unique(fidx)}
        finally:
            try:
                occ.ResetGlobalShapeProperties()
            except Exception:  # noqa: BLE001
                pass

    if not len(T):
        raise NetgenCDTError("netgen produced no triangle")
    # every kept face meshed in full (netgen reports a failed face on stdout
    # only, so the areas are the check)
    p = P[T]
    sa = 0.5 * ((p[:, 1, 0] - p[:, 0, 0]) * (p[:, 2, 1] - p[:, 0, 1])
                - (p[:, 2, 0] - p[:, 0, 0]) * (p[:, 1, 1] - p[:, 0, 1]))
    got: Dict[int, float] = {}
    for ix, nm in mat.items():
        try:
            fi = int(str(nm).lstrip("f"))
        except ValueError:
            raise NetgenCDTError("netgen returned an unknown face %r" % nm)
        got[fi] = got.get(fi, 0.0) + float(np.abs(sa[fidx == ix]).sum())
    for i in kept:
        want = faces[i].area
        if abs(got.get(i, 0.0) - want) > 1e-7 * max(want, 1e-12) + 1e-12:
            raise NetgenCDTError("netgen left face %d incompletely meshed "
                                 "(meshed %.6g of %.6g mm^2)"
                                 % (i, got.get(i, 0.0), want))

    # input vertices first, bit-exact: map each netgen node back to its input
    # vertex (netgen may return a vertex 1 ulp off after the OCC round trip)
    from scipy.spatial import cKDTree
    scale = float(np.abs(V).max()) if nV else 1.0
    tol = 1e-9 * max(scale, 1.0)
    d, j = cKDTree(P).query(V)
    out_idx = np.full(len(P), -1, np.int64)
    for i in range(nV):                      # first input index wins on dups
        if d[i] <= tol and out_idx[j[i]] < 0:
            out_idx[j[i]] = i
    need = np.zeros(nV, bool)                # vertices that must be nodes
    for k in ed:
        need[S[k]] = True
    need[free_in] = True
    miss = np.where(need & (d > tol))[0]
    if len(miss):
        raise NetgenCDTError("%d input vertices are not mesh nodes (first at "
                             "(%.6f, %.6f))" % (len(miss), V[miss[0], 0], V[miss[0], 1]))
    rest = np.where(out_idx < 0)[0]
    out_idx[rest] = nV + np.arange(len(rest))
    Vo = np.vstack([V, P[rest]])
    To = out_idx[T]
    # the contract: every boundary segment is a mesh edge (never split)
    E = np.sort(np.vstack([To[:, [0, 1]], To[:, [1, 2]], To[:, [0, 2]]]), axis=1)
    Es = set(map(tuple, E.tolist()))
    split = [k for k in ed if frozen[k] and (int(S[k, 0]), int(S[k, 1])) not in Es]
    if split:
        raise NetgenCDTError("netgen split %d boundary segment(s) (first %d-%d)"
                             % (len(split), S[split[0], 0], S[split[0], 1]))
    q = Vo[To]
    sa = ((q[:, 1, 0] - q[:, 0, 0]) * (q[:, 2, 1] - q[:, 0, 1])
          - (q[:, 2, 0] - q[:, 0, 0]) * (q[:, 1, 1] - q[:, 0, 1]))
    flip = sa < 0
    To[flip] = To[flip][:, [0, 2, 1]]
    if np.any(np.abs(sa) <= 1e-14):
        raise NetgenCDTError("netgen produced %d zero-area triangle(s)"
                             % int(np.sum(np.abs(sa) <= 1e-14)))
    log.info("netgen CDT: %d faces, %d segments (%d pieces, %d embedded, %d free "
             "pts), predicted >= %.0f tris, built %d in %.2f s", len(kept), len(S),
             npiece, n_dangle, n_free, pred, len(To), time.time() - _t0)
    if budget and len(To) > budget:
        raise MeshBudgetExceeded(
            "mesh budget: {} triangles in one cell exceed the {}-triangle "
            "budget; rejected before any FEM time is spent."
            .format(len(To), int(budget)))
    return Vo, To
