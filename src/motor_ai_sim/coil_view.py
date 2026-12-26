# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""The winding as the 3-D view of Geometry > Active and Materials draws it (``GET /api/geometry/mesh_extruded?coils=wound``).

Three kinds, told in ``_coils`` of the answer:

* ``wound``    - the real coil (:mod:`motor_ai_sim.simulation.static3d.strip_coil`): the straight legs are the copper of the solver's own
  section, with the end turns, the crossings from layer to layer and the two leads.  Drawn only when ``require_no_intersections`` passes;
* ``envelope`` - the straight sides of the section and ONE smooth body for each end turn, as high as the end turn the application bills.  For
  what the builder does not wind (round wire, strands in hand) and for what it refuses; ``reason`` says which;
* ``straight`` - the section extruded, as before, when even the envelope would run into something.

The coils of a machine are one body: ``coil_0`` carries it, every other coil says ``same_as`` and its angle.  A picture only: mass, copper
length, resistance and end-winding factor are computed elsewhere (:mod:`motor_ai_sim.masses`) and are not touched."""
from __future__ import annotations

import logging
import math
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

log = logging.getLogger(__name__)

#: turning angle of one facet of a bend [deg]: the chord is 0.2 % of the bend radius away from the arc
FACET_DEG = 7.5
#: most facets across the strip where a crossing changes its layer
CROSS_ROWS = 3
#: part of the cache key: bump when the same machine is drawn differently
VERSION = "coils-1"


def resolve(params: Mapping[str, Any]) -> Dict[str, Any]:
    """What the picture depends on beside the geometry itself (goes into the cache key): bend radius, overhang and leads by the one rule of the
    application (:func:`coil_build.coil_parameters`, the configuration's own values included) and whether the conductor is round wire.

    The lead edits of Geometry > Full are construction data: who may not open the full construction sees the leads of the general rule."""
    from motor_ai_sim.coil_build import COIL_KEYS, clear_cache, coil_parameters
    from motor_ai_sim.construction_privacy import may_see_full_construction
    clear_cache()                                       # a lead saved, or a configuration loaded, a moment ago is drawn at once
    coil = coil_parameters(params, cad_overrides=None if may_see_full_construction() else {})
    return {**{k: round(float(coil[k]), 4) for k in COIL_KEYS}, "round_wire": _round_wire(params, coil), "version": VERSION}


def _round_wire(params: Mapping[str, Any], coil: Mapping[str, Any]) -> bool:
    """A square conductor stands for round wire (:mod:`motor_designation`), so does a configuration marked as built with it."""
    from motor_ai_sim import built_conductor
    wh = built_conductor.modelled(params)
    if wh and abs(wh[0] - wh[1]) < 1e-9:
        return True
    if not (coil.get("die") and coil.get("config")):
        return False
    try:
        from motor_ai_sim.routes.family import config_doc
        mark = built_conductor.read(config_doc(coil["die"], coil["config"]) or {}, params)
    except Exception:                                   # noqa: BLE001 - an unreadable document marks nothing
        return False
    return bool(mark and mark.get("valid"))


# ── triangles ────────────────────────────────────────────────────────────────────────────────────────────────────────────
class _Body:
    """Vertices, triangles (outward) and the strip's own edges, collected piece by piece."""

    def __init__(self) -> None:
        self.v: List[np.ndarray] = []
        self.f: List[np.ndarray] = []
        self.edges: List[List[int]] = []               # [first vertex, count] of a run of vertices that is one line
        self.n = 0

    def points(self, p: np.ndarray) -> np.ndarray:
        p = np.asarray(p, float).reshape(-1, 3)
        ids = np.arange(self.n, self.n + len(p))
        self.v.append(p)
        self.n += len(p)
        return ids

    def wall(self, a: np.ndarray, b: np.ndarray) -> None:
        """Quads between two rows of points along the strip; the outward side is ``along x (b - a)``."""
        self.f += [np.c_[a[:-1], a[1:], b[1:]], np.c_[a[:-1], b[1:], b[:-1]]]

    def fan(self, loop: np.ndarray) -> None:
        self.f.append(np.c_[np.full(len(loop) - 2, loop[0]), loop[1:-1], loop[2:]])

    def mesh(self, lift: float) -> Dict[str, Any]:
        """The payload entry, moved by ``lift`` along the shaft; triangles without an area are left out."""
        v = np.round(np.vstack(self.v) + np.array([0.0, 0.0, lift]), 4)
        f = np.vstack(self.f)
        a, b, c = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
        f = f[np.linalg.norm(np.cross(b - a, c - a), axis=1) > 1e-9]
        out = {"vertices": v.tolist(), "faces": f.tolist(), "vertex_count": len(v), "face_count": len(f)}
        if self.edges:
            out["edges"] = self.edges
        return out


def _bend(b: float, extra: Tuple[float, ...] = (), pieces: int = 1) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Stations of an end turn from the +x leg to the -x leg: ``x0, cos, sin`` with the point at bend radius ``R`` = ``(x0 + R cos, R sin)``."""
    n = int(round(90.0 / FACET_DEG))
    a = np.unique(np.round(np.r_[np.linspace(0.0, math.pi / 2.0, n + 1), [e for e in extra if 0.0 < e < math.pi / 2.0]], 9))
    a = a[np.r_[True, np.diff(a) > 1e-3]]
    a[-1] = math.pi / 2.0
    c, s = np.cos(a), np.sin(a)
    c[-1] = 0.0
    mid = np.linspace(b, -b, pieces + 1)[1:-1]
    left = slice(None, None, -1) if b > 1e-9 else slice(-2, None, -1)       # without a bridge both bends share the top station
    return (np.r_[np.full(len(a), b), mid, np.full(len(a), -b)[left]], np.r_[c, 0.0 * mid, -c[left]], np.r_[s, 0.0 * mid + 1.0, s[left]])


def _wind(body: _Body, coil: Any, column: int, leads: Tuple[float, float]) -> None:
    """One helix of the strip, lead to lead: the contour of ``StripCoil.wound_edges``, with the crossings resolved across the strip.

    The strip is flat for ``|x| >= x_in`` (that is what keeps a crossing off the lead beside it), so ``|x| = x_in`` is a line of the mesh there."""
    layers = coil.column_layers(column)
    if not layers:
        return
    d0, d1 = column * coil.column_pitch, column * coil.column_pitch + coil.strip_w
    h, zl, xi = coil.strip_h, coil.z_leg, coil.x_in
    rp, rn = coil.corner_radius(+1), coil.corner_radius(-1)
    bp, bn = xi - rp, xi - rn
    far, facet = coil.columns_width, math.radians(FACET_DEG)
    # one set of stations for all strips of a layer only where the arrow of a facet could reach the strip beside it
    alone = coil.columns == 1 or (rn + far) * (1.0 - math.cos(facet / 2.0)) < 0.5 * (coil.column_pitch - coil.strip_w)
    reach = tuple(math.acos(min(1.0, rn / (rn + c * coil.column_pitch + w))) for c in ([column] if alone else range(coil.columns)) for w in (0.0, coil.strip_w))
    pieces = int(np.clip(math.ceil(2.0 * bn / (facet * (rn + far))), 1, 24))
    across = int(np.clip(math.ceil(coil.strip_w / (facet * (rn + d1))), 1, CROSS_ROWS))
    px, pc, ps = _bend(bp)
    nx, nc, ns = _bend(bn, reach, pieces if bn > 1e-9 else 1)
    xo = {d0: xi + d0, d1: xi + d1}

    edge: Dict[Tuple[float, int], List[np.ndarray]] = {(d, s): [] for d in (d0, d1) for s in (0, 1)}      # s: 0 upper side, 1 lower side
    grids: List[Tuple[int, np.ndarray, np.ndarray]] = []                                                 # (first station, upper rows, lower rows)
    at = 0

    def line(sx: float, z: float, y: float) -> None:
        nonlocal at
        for (d, s), out in edge.items():
            out.append(np.array([[sx * xo[d], y - s * h, z]]))
        at += 1

    if leads[0] > 0.0:
        line(-1.0, -zl - leads[0], coil.layer_top[layers[0]])
    line(-1.0, -zl, coil.layer_top[layers[0]])
    for i, k in enumerate(layers):
        y = coil.layer_top[k]
        for (d, s), out in edge.items():                                     # the +z end turn, from the -x leg to the +x leg
            x = (px + (rp + d) * pc)[::-1]
            out.append(np.c_[x, np.full(len(x), y - s * h), (zl + (rp + d) * ps)[::-1]])
        at += len(px)
        line(+1.0, -zl, y)
        if i + 1 == len(layers):
            break
        ramp, off = coil.crossing_curve(k, layers[i + 1])
        with np.errstate(divide="ignore"):
            reach_in = np.where(np.abs(nc) > 1e-12, (xi - np.abs(nx)) / np.maximum(np.abs(nc), 1e-12) - rn, np.inf)
        inner = np.clip(reach_in, d0, d1)                                    # the strip changes its height up to here only
        rows = np.vstack([d0 + (inner - d0) * j / across for j in range(across + 1)] + [np.full(len(nx), d1)])
        x, z = nx + (rn + rows) * nc, -zl - (rn + rows) * ns
        up, lo = (np.stack([x, ramp.height(x, off + side * h), z], axis=2) for side in (+0.5, -0.5))
        # station 0 is the end of the leg just drawn and the last one the beginning of the next leg
        grids.append((at - 1, up, lo))
        for (d, s), out in edge.items():
            out.append((up if s == 0 else lo)[0 if d == d0 else -1, 1:])
        at += len(nx) - 1
    if leads[1] > 0.0:
        line(+1.0, -zl - leads[1], coil.layer_top[layers[-1]])

    ui, uo, lo_o, lo_i = (body.points(np.vstack(edge[q])) for q in ((d0, 0), (d1, 0), (d1, 1), (d0, 1)))
    n = len(ui)
    body.edges += [[int(e[0]), n] for e in (ui, uo, lo_o, lo_i)]
    body.wall(ui, lo_i)
    body.wall(lo_o, uo)
    flat = np.ones(n - 1, bool)
    for first, up, lo in grids:
        m = up.shape[1]
        flat[first:first + m - 1] = False
        st = slice(first, first + m)
        for rows, inner_edge, outer_edge, upper in ((up, ui, uo, True), (lo, lo_i, lo_o, False)):
            ids = [inner_edge[st]] + [body.points(r) for r in rows[1:-1]] + [outer_edge[st]]
            for p, q in zip(ids[:-1], ids[1:]):
                body.wall(q, p) if upper else body.wall(p, q)
    for i0, i1 in _runs(flat):
        body.wall(uo[i0:i1 + 1], ui[i0:i1 + 1])
        body.wall(lo_i[i0:i1 + 1], lo_o[i0:i1 + 1])
    body.fan(np.array([lo_i[0], lo_o[0], uo[0], ui[0]]))
    body.fan(np.array([lo_i[-1], ui[-1], uo[-1], lo_o[-1]]))
    for e in (0, -1):                                                       # the two cut ends of the strip, as closed lines
        loop = body.points(np.vstack([np.vstack(edge[q])[e] for q in ((d0, 0), (d1, 0), (d1, 1), (d0, 1), (d0, 0))]))
        body.edges.append([int(loop[0]), 5])


def _runs(mask: np.ndarray) -> List[Tuple[int, int]]:
    """``(first, last + 1)`` of every run of True."""
    m = np.r_[False, mask, False].astype(int)
    d = np.diff(m)
    return list(zip(np.flatnonzero(d == 1).tolist(), np.flatnonzero(d == -1).tolist()))


def wound_mesh(coil: Any, stack: float) -> Dict[str, Any]:
    """The coil of a :class:`StripCoil` in the frame of the viewer (the stack from z = 0 down to -stack), standing on the tooth at +Y.

    Strips side by side in a layer are turns in series: the coil has two leads, the first end of the first strip and the last end of the last.
    The other ends stop with the leg, because the links between them are not known to the application."""
    body = _Body()
    used = [c for c in range(coil.columns) if coil.column_layers(c)]
    for c in used:
        _wind(body, coil, c, (coil.lead_of(c, False) if c == used[0] else 0.0, coil.lead_of(c, True) if c == used[-1] else 0.0))
    return body.mesh(-stack / 2.0)


def envelope_mesh(block: Any, sides: Mapping[str, Any], stack: float) -> Dict[str, Any]:
    """The straight sides of the section (``sides`` = the extruded coil) and one smooth end turn at each end, the size of ``block`` (a coil of one
    layer that fills the rectangle of the whole coil)."""
    body = _Body()
    v = np.array(sides["vertices"], float)
    over = block.z_leg - block.stack_half
    v[:, 2] += np.where(v[:, 2] > -stack / 2.0, over, -over) + stack / 2.0
    f = np.asarray(sides["faces"], int)
    if np.einsum("ij,ij->", v[f[:, 0]], np.cross(v[f[:, 1]], v[f[:, 2]])) < 0.0:
        f = f[:, ::-1]                                  # outward, like the end turns
    body.f.append(body.points(v)[f])
    w, h, y0 = block.strip_w, block.strip_h, block.layer_top[0] - block.strip_h
    rho = 0.25 * min(w, h)
    a = np.linspace(0.0, math.pi / 2.0, 5)
    d, y = [], []
    for cx, cy, turn in ((rho, h - rho, math.pi), (w - rho, h - rho, math.pi / 2.0), (w - rho, rho, 0.0), (rho, rho, -math.pi / 2.0)):
        d.append(cx + rho * np.cos(turn - a))
        y.append(cy + rho * np.sin(turn - a))
    d, y = np.concatenate(d), y0 + np.concatenate(y)
    r = block.corner_radius(+1)
    x0, c, s = _bend(block.x_in - r)
    for end in (+1, -1):
        rows = [np.c_[x0 + (r + di) * c, np.full(len(x0), yi), end * (block.z_leg + (r + di) * s)][::-end] for di, yi in zip(d, y)]
        ids = [body.points(q) for q in rows]
        for p, q in zip(ids, ids[1:] + ids[:1]):
            body.wall(q, p)
        body.fan(np.array([q[-1] for q in ids]))
        body.fan(np.array([q[0] for q in ids])[::-1])
    return body.mesh(-stack / 2.0)


# ── the machine ──────────────────────────────────────────────────────────────────────────────────────────────────────────
def _reason(exc: Exception) -> str:
    """The code of a refusal (the web part has the words, in both languages)."""
    if isinstance(exc, NotImplementedError):
        return "strands_in_hand"
    pair = str(getattr(exc, "pair", ""))
    if not pair:
        return "not_buildable"
    if "neighbour coil" in pair:
        return "touches_neighbour"
    if "stator iron" in pair:
        return "touches_stator"
    return "touches_rotor" if pair.startswith("coil with end turns") else "touches_itself"


def _outlines(mesh: Mapping[str, Any]) -> List[Any]:
    """The polygons an extruded part was made from, in the order of their vertices: the edges its upper side has only once, closed to areas."""
    import shapely
    v, f = np.asarray(mesh["vertices"], float)[:, :2], np.asarray(mesh["faces"], int)
    n = len(v) // 2                                     # the upper side comes first, the lower one is the same again
    f = f[(f < n).all(axis=1)]
    e = np.vstack([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]])
    _, first, times = np.unique(np.sort(e, axis=1) @ np.array([n, 1]), return_index=True, return_counts=True)
    parts = shapely.get_parts(shapely.build_area(shapely.multilinestrings(shapely.linestrings(v[e[first[times == 1]]]))))
    at = {p: i for i, p in reversed(list(enumerate(map(tuple, v[:n].tolist()))))}
    return sorted(parts, key=lambda q: min(at[c] for c in q.exterior.coords))


def _section(data: Mapping[str, Any], coils: List[str], angles_deg: Sequence[float]) -> Dict[str, Any]:
    """The section in the form of ``CadQueryMotor.get_2d_polygons``, read back from the parts of the picture: building it anew costs up to 0.6 s.

    The copper in the order of that function: coil by coil, the +x side of the tooth and then the -x side (the picture has them turn by turn)."""
    import shapely
    out: Dict[str, Any] = {k: shapely.multipolygons(_outlines(data[name])) if name in data else None
                           for k, name in (("stator", "stator_core"), ("rotor", "rotor_core"), ("shaft", "shaft"))}
    out["magnets"] = [(q, 0) for k in data if k.startswith("magnet_") for q in _outlines(data[k])]
    out["coils"] = []
    for k, a in zip(coils, np.radians(angles_deg)):
        out["coils"] += sorted(_outlines(data[k]), key=lambda q: q.centroid.x * math.cos(a) + q.centroid.y * math.sin(a) < 0.0)
    return out


def _check(coil: Any, polys: Mapping[str, Any], params: Mapping[str, Any]) -> None:
    """``require_no_intersections``, with the copper in the slots measured against the iron in one go: that row is the slow one (one cut of the
    whole stator per strip), and the straight legs ARE the section's own copper polygons, which the function verifies."""
    import shapely
    from motor_ai_sim.simulation.static3d.strip_coil import TOUCH_MM, require_no_intersections
    iron = polys["stator"]
    shapely.prepare(iron)
    if iron is not None and float(shapely.distance(np.array(polys["coils"], dtype=object), iron).min()) > TOUCH_MM:
        polys = {**polys, "stator": None}
    require_no_intersections(coil, polys, params)


def _block(polys: Mapping[str, Any], n_coils: int, z_leg: float, r_bend: float, stack: float) -> Any:
    """The rectangle the first coil fills in the section, as a coil of one layer."""
    from motor_ai_sim.simulation.static3d.strip_coil import StripCoil
    own = polys["coils"][:len(polys["coils"]) // n_coils]
    q = np.vstack([np.asarray(p.exterior.coords) for p in own])
    x0, x1 = float(np.abs(q[:, 0]).min()), float(np.abs(q[:, 0]).max())
    y0, y1 = float(q[:, 1].min()), float(q[:, 1].max())
    return StripCoil(x_in=x0, strip_w=x1 - x0, strip_h=y1 - y0, layer_top=(y1,), z_leg=z_leg, r_bend=min(r_bend, x0), stack_half=stack / 2.0)


def draw(data: Dict[str, Any], params: Mapping[str, Any], how: Mapping[str, Any], stack: float) -> Dict[str, Any]:
    """The extruded machine ``data`` with its coils drawn as the module says; never fails, never loses a coil.

    ``data`` is the section the solver uses, extruded; ``how`` = :func:`resolve`."""
    keys = sorted((k for k in data if k.startswith("coil_")), key=lambda k: int(k[5:]))
    if not keys:
        return data
    from motor_ai_sim.simulation.static3d import strip_coil as sc
    kind, reason, mesh, links = "straight", None, None, False
    try:
        angles = sc.coil_angles_deg(params)
        if keys != ["coil_%d" % i for i in range(len(angles))]:
            raise ValueError("%d coils in the section, %d expected" % (len(keys), len(angles)))
        polys = _section(data, keys, angles)
        try:
            if how["round_wire"]:
                reason = "round_wire"
            else:
                coil = sc.strip_coil_from_geo(params, how, stack_mm=stack)
                _check(coil, polys, params)
                mesh, kind, links = wound_mesh(coil, stack), "wound", coil.columns > 1
        except Exception as exc:                        # noqa: BLE001 - every refusal has the envelope to fall back to
            reason = _reason(exc)
            log.info("3-D view: end turns simplified (%s): %s", reason, exc)
        if mesh is None:
            block = _block(polys, len(angles), (stack + float(how["coil_straight_extra"])) / 2.0, float(how["wire_beng_r"]), stack)
            for c in sc.machine_clearances(block, polys, params):
                if c["pair"].startswith("coil") and c["gap_mm"] <= sc.TOUCH_MM:
                    raise sc.CoilIntersection(c["pair"], c["place"], c["gap_mm"])
            mesh, kind = envelope_mesh(block, data["coil_0"], stack), "envelope"
    except Exception as exc:                            # noqa: BLE001 - the section itself is drawable: the coils stay as they are
        kind, reason = "straight", _reason(exc)
        log.warning("3-D view: coils drawn without end turns: %s", exc)
    out = dict(data)
    if mesh is not None:
        out["coil_0"] = mesh
        for k, a in zip(keys[1:], angles[1:]):
            out[k] = {"same_as": "coil_0", "rotation_deg": round(float(a), 6)}
    out["_coils"] = {"kind": kind, "reason": reason, "links_not_drawn": links}
    return out
