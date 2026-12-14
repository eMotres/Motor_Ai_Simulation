"""Structured (template) iron mesh — deterministic tooth/pole triangulation.

The free gmsh Delaunay of the iron is the LAST ripple-noise source left after
the belt (structured gap) and the harmonic macroelement: rebuilding the mesh
with a 0.005 mm mesh-size nudge re-rolls the tooth triangulation and moves the
RAW ripple by ±2 pp (measured 14–18 % on 24s20p @ γ30/I100).  pole_copy makes
the copies bit-identical but the TEMPLATE itself is still whatever Delaunay
produced.  This module replaces the template with a deterministic mapped grid:

  * the mesh is a pure function of the geometry parameters + a density knob —
    no meshing heuristics, so identical inputs give identical meshes and a
    geometry optimiser sees smooth derivatives;
  * segment topology is FIXED by product decision (Vadim 2026-07-14): a stator
    segment is ALWAYS 6 slots (three slot-pair units) and a rotor segment
    is 5 OR 7 spoke magnets — the block layout below hardcodes that topology.
    The slot-pair unit spans 360°/(num_slots/2) — 30° on a 24-slot machine,
    60° on a 12-slot one — and is NEVER a constant: it is read from
    stator_unit_frame()["half_ang"].  (It used to be hardcoded to 15°, which
    meshed a 30° unit at a 60° clone pitch: half the stator had no elements
    at all and the wires landed in three clusters.)
  * boundary nodes on the stator bore / rotor OD land exactly on the slip
    angular grid, so the belt (structured gap) welds to the iron by identity.

Layout of one 30° STATOR UNIT (wound tooth axis at the unit centre, local
frame = tooth axis along +Y; x mirrored for the left half):

        y=OD ────────────────────────────────  outer arc (fillet_r corners)
        │           YOKE (core_thickness)
        y=slot_bottom ────────────────────────  straight chord
        │ tooth │ coil column │ slot air │ tooth2/2
        y=throat ─────────────────────────────  slot-opening ledge (fill_r2)
        │ tooth boot │  opening air  │ boot2
        y=bore ───────────────────────────────  bore arc (slip grid, fillet_r1)

Only Coons patches (transfinite quads split into triangles) are used, so the
node count per block is an explicit function of the density knob.
"""
from __future__ import annotations

import math
from typing import Dict, List, Tuple

import numpy as np

__all__ = ["stator_unit_frame", "coons_quad", "mesh_blocks", "stator_unit_blocks",
           "stator_half_mesh",
           "TAG_IRON", "TAG_COIL", "TAG_AIR", "TAG_LINER", "TAG_ENAMEL"]

# local block tags (mapped to solver DOM_* by the integration layer)
TAG_IRON, TAG_COIL, TAG_AIR, TAG_LINER, TAG_ENAMEL = 1, 2, 3, 9, 10


# ──────────────────────────────────────────────────────────────────────────────
# Coons patch: quad grid between four boundary polylines.
# ──────────────────────────────────────────────────────────────────────────────
def _resample_polyline(pts: np.ndarray, n: int) -> np.ndarray:
    """n+1 points uniformly by arc length along the polyline pts (k×2)."""
    pts = np.asarray(pts, float)
    if len(pts) == 2:  # straight segment — exact lerp
        t = np.linspace(0.0, 1.0, n + 1)[:, None]
        return pts[0] * (1 - t) + pts[1] * t
    seg = np.linalg.norm(np.diff(pts, axis=0), axis=1)
    s = np.concatenate([[0.0], np.cumsum(seg)])
    if s[-1] <= 0:
        return np.repeat(pts[:1], n + 1, axis=0)
    st = np.linspace(0.0, s[-1], n + 1)
    x = np.interp(st, s, pts[:, 0])
    y = np.interp(st, s, pts[:, 1])
    return np.stack([x, y], axis=1)


def coons_quad(south: np.ndarray, east: np.ndarray, north: np.ndarray,
               west: np.ndarray, nx: int, ny: int) -> Tuple[np.ndarray, np.ndarray]:
    """Mapped (transfinite) grid in the curvilinear quad S/E/N/W.

    south/north run WEST→EAST (ny-independent), west/east run SOUTH→NORTH.
    Corners must match: south[0]==west[0], south[-1]==east[0],
    north[0]==west[-1], north[-1]==east[-1].
    Returns (verts (nx+1)*(ny+1)×2 row-major [j*(nx+1)+i], tris m×3) with
    CCW triangles; the caller owns domain tagging.
    """
    S = _resample_polyline(south, nx); N = _resample_polyline(north, nx)
    W = _resample_polyline(west, ny);  E = _resample_polyline(east, ny)
    u = np.linspace(0.0, 1.0, nx + 1)[None, :, None]   # 1×(nx+1)×1
    v = np.linspace(0.0, 1.0, ny + 1)[:, None, None]   # (ny+1)×1×1
    Sb = S[None, :, :]; Nb = N[None, :, :]
    Wb = W[:, None, :]; Eb = E[:, None, :]
    P00 = S[0][None, None, :]; P10 = S[-1][None, None, :]
    P01 = N[0][None, None, :]; P11 = N[-1][None, None, :]
    grid = ((1 - v) * Sb + v * Nb + (1 - u) * Wb + u * Eb
            - ((1 - u) * (1 - v) * P00 + u * (1 - v) * P10
               + (1 - u) * v * P01 + u * v * P11))
    verts = grid.reshape(-1, 2)

    idx = np.arange((nx + 1) * (ny + 1)).reshape(ny + 1, nx + 1)
    a = idx[:-1, :-1].ravel(); b = idx[:-1, 1:].ravel()
    c = idx[1:, 1:].ravel();   d = idx[1:, :-1].ravel()
    # split each quad along the shorter diagonal (better angles on curved blocks)
    p = verts
    d1 = np.linalg.norm(p[a] - p[c], axis=1)
    d2 = np.linalg.norm(p[b] - p[d], axis=1)
    use1 = d1 <= d2
    t1 = np.where(use1[:, None], np.stack([a, b, c], 1), np.stack([a, b, d], 1))
    t2 = np.where(use1[:, None], np.stack([a, c, d], 1), np.stack([b, c, d], 1))
    tris = np.concatenate([t1, t2], axis=0)
    # enforce CCW
    v0 = p[tris[:, 1]] - p[tris[:, 0]]
    v1 = p[tris[:, 2]] - p[tris[:, 0]]
    cw = (v0[:, 0] * v1[:, 1] - v0[:, 1] * v1[:, 0]) < 0
    tris[cw] = tris[cw][:, ::-1]
    return verts, tris


def _arc(r: float, a0: float, a1: float, n: int = 32) -> np.ndarray:
    t = np.linspace(a0, a1, max(2, n))
    return np.stack([r * np.cos(t), r * np.sin(t)], axis=1)


# ──────────────────────────────────────────────────────────────────────────────
# Stator unit frame: all block-corner landmarks of the 30° slot-pair unit,
# derived from the SAME parameter algebra as cadquery_geometry (kept in sync
# by the coverage test against get_2d_polygons).
# ──────────────────────────────────────────────────────────────────────────────
def stator_unit_frame(p: Dict) -> Dict:
    """Landmark coordinates of one 30° unit in the LOCAL frame (tooth on +Y).

    Returns a dict of scalars/curves the block builder consumes; every value
    is a pure function of the geometry parameters (no meshing heuristics).
    """
    outer_r = float(p["stator_outer_radius"]); inner_r = float(p["stator_inner_radius"])
    tooth_w = float(p["tooth_width"]);        tooth2_w = float(p.get("tooth2_width", 4.5))
    cut_w   = float(p["cut_width"]);          core_h   = float(p["core_thickness"])
    wire_w  = float(p["wire_width"]);         ins_w    = float(p["insulation_thickness"])
    wire_dx = float(p["wire_spacing_x"]);     wire_dy  = float(p["wire_spacing_y"])
    wire_h  = float(p["wire_height"]);        n_wires  = int(p["num_wires_per_slot"])
    slot_h  = float(p["slot_height"])
    # STRIPS PER WIRE ROW — the template has to lay the same column cadquery_geometry
    # does (N strips of wire_width, 2·wire_spacing_x apart) or the structured
    # thermal mesh carries 1/N of the copper the CAD drew, and the loss map that
    # is normalised on it lands on a machine with one strip per row.
    from motor_ai_sim.winding import (wire_split_from_geo as _ws_geo,
                                      strip_gap_mm as _strip_gap,
                                      winding_footprint_mm as _fp)
    try:
        n_split   = _ws_geo(p)
        strip_gap = _strip_gap(p)
        wire_col  = _fp(p)
    except (ValueError, TypeError):        # unusable knob → one solid wire
        n_split, strip_gap, wire_col = 1, 0.0, wire_w
    num_slots = int(p["num_slots"]); half_slots = num_slots // 2
    unit_deg = 360.0 / half_slots                      # 30° for 24 slots

    # winding feasibility clamp — MUST mirror cadquery_geometry/get_2d_polygons
    from motor_ai_sim.winding import wire_bore_margin_mm, wire_height_bound_mm
    wh_max = wire_height_bound_mm(slot_h, ins_w, wire_dy, n_wires, wire_bore_margin_mm(p))
    if wh_max > 1e-3 and wire_h > wh_max:
        wire_h = wh_max

    # vertical walls (local x, mirrored for the left half)
    x_tooth = tooth_w / 2.0                            # wound-tooth wall
    x_coil0 = x_tooth + ins_w + wire_dx / 2.0          # coil column left (right_x)
    x_coil1 = x_coil0 + wire_col                       # coil column right
    x_cut   = (tooth_w / 2.0 + ins_w * 2.0 + wire_col + wire_dx + tooth2_w)   # Fusion: + coil_w + tooth2
    half_ang = math.radians(unit_deg / 2.0)
    # slot-opening ledge (fill_r2 circle centre) — same algebra as the cutter
    fill_r2 = ((inner_r + cut_w) * math.sin(half_ang) - x_cut) / (1.0 - math.sin(half_ang))
    rr = inner_r + cut_w + fill_r2                     # ledge circle-centre radius
    y_ledge = rr * math.cos(half_ang)                  # trapezoid shoulder y
    y_slot_bottom = outer_r - core_h                   # slot bottom chord (local y)
    # coil stack (top wire top edge at y_top_c + wire_dy/2 = liner inner face)
    y_wire_top = y_slot_bottom - ins_w - wire_dy / 2.0
    y_wire_bot = y_wire_top - (n_wires - 1) * (wire_h + wire_dy) - wire_h

    return {
        "unit_deg": unit_deg, "half_ang": half_ang,
        "outer_r": outer_r, "inner_r": inner_r,
        "x_tooth": x_tooth, "x_coil0": x_coil0, "x_coil1": x_coil1, "x_cut": x_cut,
        "fill_r2": fill_r2, "rr": rr, "y_ledge": y_ledge,
        "y_slot_bottom": y_slot_bottom,
        "y_wire_top": y_wire_top, "y_wire_bot": y_wire_bot,
        "wire_w": wire_w, "wire_h": wire_h, "wire_dx": wire_dx, "wire_dy": wire_dy,
        "ins_w": ins_w, "n_wires": (0 if wire_h <= 1e-3 else n_wires),
        "core_h": core_h, "cut_w": cut_w,
        # the split: how many strips per row, the enamel gap between them, and
        # the column they span (== wire_w at n_split = 1)
        "n_split": int(n_split), "strip_gap": float(strip_gap),
        "wire_col": float(wire_col),
    }


def _seg(p0, p1) -> np.ndarray:
    return np.array([p0, p1], float)


def _arc_xy(r: float, x0: float, x1: float, n: int = 24, sign: float = 1.0) -> np.ndarray:
    """Arc of radius r sampled between the x-coordinates x0→x1 (upper half,
    y = +sqrt(r²−x²)); local tooth frame has the bore/OD arcs y-up."""
    xs = np.linspace(x0, x1, max(2, n))
    ys = sign * np.sqrt(np.maximum(r * r - xs * xs, 0.0))
    return np.stack([xs, ys], axis=1)


def stator_half_mesh(p: Dict, density: float = 1.0):
    """HALF a slot-pair unit — local theta in [0 .. unit/2], wound-tooth axis
    on +Y (local theta = 0), tooth2/V-notch axis on the theta = unit/2 ray.
    Two warped tensor grids (premeshed), conforming by construction:

      T1 [0 .. wall] x [bore arc .. OD arc]: x-columns anchored on every
         vertical wall (tooth, liner, wire column, tooth2 wall x_cut); rows
         blend bore arc -> exact envelope/wire levels -> slot bottom -> OD
         arc.  Domain tags per cell from the (column, row) intervals.  Below
         the V apex `wall` is the unit ray, above it the x_cut wall.
      T2 [x_cut .. unit/2 axis] x [apex .. OD arc]: the V-notch air; columns
         warp from the vertical wall (+ OD fillet arc above y_tan) to the
         unit axis; shares T1's row levels on the wall so the seam welds.

    Sub-mm bore fillets (r1) and the fill_r2 apex rounding stay deferred
    (coverage ~ -0.3% iron).  Returns (V, T, G).
    """
    f = stator_unit_frame(p)
    R_o, R_i = f["outer_r"], f["inner_r"]
    xt = f["x_tooth"]
    ww, wh, wdx, wdy = f["wire_w"], f["wire_h"], f["wire_dx"], f["wire_dy"]
    ins, nw = f["ins_w"], f["n_wires"]
    y_sb = f["y_slot_bottom"]
    y_wt, y_wb = f["y_wire_top"], f["y_wire_bot"]
    # The wire COLUMN (N strips + their gaps), not one strip — same number
    # cadquery_geometry cuts the pocket with.  n_split = 1 → wcol == ww.
    n_split, sgap, wcol = f["n_split"], f["strip_gap"], f["wire_col"]
    slot_w = wcol + 2.0 * ins + wdx
    xs2 = xt + slot_w
    xc0 = xt + ins + wdx / 2.0
    xc1 = xc0 + wcol
    # x span of every STRIP in a row, left to right — the copper intervals
    # inside [xc0, xc1]; the (N−1) gaps between them are enamel.
    # EMPTY grid positions (geometry.wire_omit), as (row under the yoke = 0, column next to the tooth = 0)
    from motor_ai_sim.winding import wire_omit_error as _om_err, wire_omit_positions as _om_pos
    if p.get("wire_omit"):
        _e = _om_err(p)
        if _e:
            raise ValueError(_e)
    _omit = frozenset(_om_pos(p)) if p.get("wire_omit") else frozenset()
    strips = [(xc0 + i * (ww + sgap), xc0 + i * (ww + sgap) + ww)
              for i in range(max(1, n_split))]
    x_env0, x_env1 = xt + ins, xs2 - ins
    # HALF the slot-pair unit — 360/(num_slots/2)/2, NOT a constant.  The
    # frame (and cadquery_geometry's slot cutter) derive every wall from this
    # angle; hardcoding 15 deg silently built a 30 deg unit for a machine whose
    # unit is 60 deg (12 slots), so the assembler's 360/half_slots clone pitch
    # left a hole between every pair of units.
    unit_half = float(f["half_ang"])
    sa = math.sin(unit_half)
    tan_half = math.tan(unit_half)
    x_cut = f["x_cut"]
    apex_y = x_cut / tan_half
    fill_od = float(p.get("stator_fillet_r", 0.0) or 0.0)
    if fill_od > 1e-6 and p.get("_od_r"):
        # fillet arc measured from the REAL CadQuery contour (circle fit) —
        # the tangent-circle formula below runs ~0.5 mm off along the OD
        fill_od = float(p["_od_r"])
        cx_f = float(p["_od_cx"]); cy_f = float(p["_od_cy"])
        y_tan = float(p.get("_od_y_tan", cy_f))
        od_tan_x = float(p.get("_od_tan_x", cx_f * R_o / (R_o - fill_od)))
    elif fill_od > 1e-6:
        cx_f = x_cut - fill_od
        cy_f = math.sqrt(max((R_o - fill_od) ** 2 - cx_f ** 2, 0.0))
        y_tan = cy_f
        od_tan_x = cx_f * R_o / (R_o - fill_od)
    else:
        y_tan = math.sqrt(R_o ** 2 - x_cut ** 2)
        od_tan_x = x_cut

    def n_of(L, lo=1):
        return max(lo, int(round(abs(L) * density)))

    def ybore(x):
        return math.sqrt(max(R_i * R_i - x * x, 0.0))

    def yod(x):
        return math.sqrt(max(R_o * R_o - x * x, 0.0))

    # ── column grid (x anchors + fill) ─────────────────────────────────────
    # every strip edge is an anchor, or a split's enamel gap would be straddled
    # by a cell and half the copper would be tagged as coating
    anchors = sorted(set([0.0, xt, x_env0, xc0, xc1, x_env1, xs2, x_cut]
                         + [v for pair in strips for v in pair]))
    xs = [0.0]
    for a, b in zip(anchors[:-1], anchors[1:]):
        k = n_of((b - a) * 1.2, 1)
        xs.extend(np.linspace(a, b, k + 1)[1:])
    xg = np.array(xs)

    # ── row levels (v-parameter bands) ─────────────────────────────────────
    # band A: bore(x) -> envelope bottom (warped rows)
    y_env_bot = y_wb - wdy / 2.0
    nA = max(2, n_of(y_env_bot - ybore(xs2), 2))
    # band B: exact envelope levels (liner/enamel/wires) — FIXED y levels
    levB = [y_env_bot]
    y = y_wb
    for k in range(nw):
        levB.append(y); levB.append(y + wh)
        y += wh + wdy
    levB.append(y_sb - ins)
    levB.append(y_sb)
    levB = sorted(set(round(v, 9) for v in levB))
    if apex_y > levB[0] and apex_y < y_sb:
        levB = sorted(set(levB + [round(apex_y, 9)]))
    # band C: slot bottom -> OD(x) (warped rows)
    nC = max(2, n_of(R_o - y_sb, 2))

    rows = []           # list of callables y(x)
    for i in range(nA):
        t = i / nA
        rows.append(lambda x, t=t: ybore(x) * (1 - t) + y_env_bot * t)
    for lv in levB[:-1]:
        rows.append(lambda x, lv=lv: lv)
    for i in range(nC + 1):
        t = i / nC
        rows.append(lambda x, t=t: y_sb * (1 - t) + yod(x) * t)
    n_rows = len(rows)

    def wall_x(y):
        # tooth2 outer wall: vertical x_cut, blended into the OD fillet arc
        if fill_od > 1e-6 and y > y_tan:
            return cx_f + math.sqrt(max(fill_od ** 2 - (y - cy_f) ** 2, 0.0))
        return x_cut

    def row_wall(fy):
        """Where row `fy` leaves the UNIT — (x, y) of its outermost node.

        Above the V apex the unit's outer boundary is the vertical tooth2 wall
        x = x_cut.  BELOW the apex that wall has already crossed the unit axis
        (r·sin(unit_half) < x_cut for r < r_apex), so the row must stop on the
        RAY theta = unit_half instead — otherwise the half overshoots into its
        own mirror and the clones overlap near the bore.  Root of
        x − fy(x)·tan(unit_half) on [0, x_cut] (monotone: fy decays with x).
        """
        y_cut = fy(x_cut)
        if y_cut >= apex_y - 1e-12:
            return x_cut, y_cut
        lo, hi = 0.0, x_cut
        for _ in range(80):
            mid = 0.5 * (lo + hi)
            if mid - fy(mid) * tan_half > 0.0:
                hi = mid
            else:
                lo = mid
        xw = 0.5 * (lo + hi)
        return xw, fy(xw)

    V1 = np.empty((n_rows * len(xg), 2))
    iC0 = n_rows - (nC + 1)                   # first row of zone C (yoke blend)
    wall_pts: List[Tuple[float, float]] = []   # tooth2-wall node per row (shared with T2)
    y_top_wall = math.sqrt(max(R_o ** 2 - od_tan_x ** 2, 0.0))  # fillet end on OD
    for i, fy in enumerate(rows):
        xr = xg.copy()
        # last column follows the tooth2 wall + OD fillet; in zone C its row
        # levels blend to the FILLET END on the OD (not the vertical's OD).
        if i >= iC0:
            t = (i - iC0) / nC
            yw = y_sb * (1 - t) + y_top_wall * t
            xw = wall_x(yw)
            ys = np.array([fy(x) for x in xg])
        else:
            xw, yw = row_wall(fy)
            if xw < x_cut - 1e-12:
                # ray-clipped row: squeeze ONLY the columns outside the slot
                # ([xs2 .. x_cut] → [xs2 .. xw]) so the column set stays
                # monotone.  The slot columns (tooth wall, liner faces, wire
                # faces) keep their EXACT x — that is what makes every wire
                # cell the true wire_w × wire_h rectangle.
                out = xg > xs2 + 1e-12
                xr[out] = xs2 + (xg[out] - xs2) * (xw - xs2) / (x_cut - xs2)
            ys = np.array([fy(x) for x in xr])
        xr[-1] = xw
        ys[-1] = yw
        wall_pts.append((xr[-1], yw))
        V1[i * len(xg):(i + 1) * len(xg), 0] = xr
        V1[i * len(xg):(i + 1) * len(xg), 1] = ys
    idx = np.arange(n_rows * len(xg)).reshape(n_rows, len(xg))
    a_ = idx[:-1, :-1].ravel(); b_ = idx[:-1, 1:].ravel()
    c_ = idx[1:, 1:].ravel();   d_ = idx[1:, :-1].ravel()
    T1 = np.concatenate([np.stack([a_, b_, c_], 1), np.stack([a_, c_, d_], 1)])

    # cell tags
    xc_ = 0.5 * (xg[:-1] + xg[1:])
    nx_ = len(xg) - 1
    tag_rows = []
    yb_mid = [0.5 * (rows[i](0.0) + rows[i + 1](0.0)) for i in range(n_rows - 1)]
    for i in range(n_rows - 1):
        ymid_at = lambda x: 0.5 * (rows[i](x) + rows[i + 1](x))
        row_tags = np.empty(nx_, np.int16)
        for j, xm in enumerate(xc_):
            ym = ymid_at(xm)
            if ym >= y_sb - 1e-9:
                tg = TAG_IRON                       # yoke
            elif xm <= xt:
                tg = TAG_IRON                       # wound tooth
            elif xm >= xs2:
                # tooth2 body vs V apex region: above the line through apex it
                # is still iron up to the wall (T2 handles beyond x_cut)
                tg = TAG_IRON
            else:
                # slot interior
                if ym < y_env_bot - 1e-9:
                    tg = TAG_AIR
                elif ym >= y_sb - ins - 1e-9:
                    tg = TAG_LINER                  # liner top strip
                elif xm <= x_env0 or xm >= x_env1:
                    tg = TAG_LINER                  # liner side strips
                elif xm <= xc0 or xm >= xc1:
                    tg = TAG_ENAMEL                 # enamel margins
                elif not any(a - 1e-9 <= xm <= b + 1e-9 for a, b in strips):
                    # between two strips of the SAME turn: that gap is the
                    # wire's own coating (2·wire_spacing_x of it), never slot air
                    tg = TAG_ENAMEL
                else:
                    # inside a strip column: is it inside a wire level too?
                    tg = TAG_ENAMEL
                    yy = y_wb
                    for k in range(nw):
                        if yy - 1e-9 <= ym <= yy + wh + 1e-9:
                            # `wire_omit`: an EMPTY grid position stays coating.  Level k counts from the bore side,
                            # the winding's row 0 is under the yoke; column 0 is the strip next to the tooth.
                            _col = next(i for i, (a, b) in enumerate(strips) if a - 1e-9 <= xm <= b + 1e-9)
                            if (nw - 1 - k, _col) not in _omit:
                                tg = TAG_COIL
                            break
                        yy += wh + wdy
            row_tags[j] = tg
        tag_rows.append(row_tags)
    G1 = np.concatenate([np.stack(tag_rows).ravel()] * 2)

    # ── T2: V half-notch air [x_cut .. axis] x [apex .. OD] ───────────────
    # the apex is T2's bottom vertex only when it lies OUTSIDE the bore; when
    # the wall meets the axis inside the bore (r_apex < R_i) the notch simply
    # starts at the bore row (an apex vertex there would mesh air inside the
    # rotor bore).
    r_apex_r = math.hypot(x_cut, apex_y)
    wallV = ([(x_cut, apex_y)] if r_apex_r > R_i + 1e-9 else []) \
        + [(xw, yw) for (xw, yw) in wall_pts if yw > apex_y + 1e-9]
    nV = len(wallV)
    mcols = max(2, n_of((R_o * sa - x_cut) * 1.2, 2))
    V2 = np.empty((nV * (mcols + 1), 2))
    ca_u = math.cos(unit_half)
    for i, (xw, yw) in enumerate(wallV):
        if i == nV - 1:
            # TOP row: exactly on the OD arc, fillet end → unit axis
            ph0 = math.atan2(od_tan_x, math.sqrt(R_o ** 2 - od_tan_x ** 2))
            ph = np.linspace(ph0, unit_half, mcols + 1)
            V2[i * (mcols + 1):(i + 1) * (mcols + 1), 0] = R_o * np.sin(ph)
            V2[i * (mcols + 1):(i + 1) * (mcols + 1), 1] = R_o * np.cos(ph)
            continue
        # axis point at the same RADIUS as the wall point (keeps rows radial-ish)
        rr_ = math.hypot(xw, yw)
        ax_x, ax_y = rr_ * sa, rr_ * ca_u
        ts = np.linspace(0.0, 1.0, mcols + 1)
        V2[i * (mcols + 1):(i + 1) * (mcols + 1), 0] = xw * (1 - ts) + ax_x * ts
        V2[i * (mcols + 1):(i + 1) * (mcols + 1), 1] = yw * (1 - ts) + ax_y * ts
    idx2 = np.arange(nV * (mcols + 1)).reshape(nV, mcols + 1)
    a2 = idx2[:-1, :-1].ravel(); b2 = idx2[:-1, 1:].ravel()
    c2 = idx2[1:, 1:].ravel();   d2 = idx2[1:, :-1].ravel()
    T2b = np.concatenate([np.stack([a2, b2, c2], 1), np.stack([a2, c2, d2], 1)])
    G2 = np.full(len(T2b), TAG_AIR, np.int16)

    # NOTE — there is deliberately no third block under the V apex.  The old
    # T3 ("iron wedge [wall .. axis] × [bore .. r_apex]") spanned theta from
    # asin(x_cut/r) DOWN to unit_half, i.e. a reversed interval for every
    # r < r_apex: that strip is on the far side of the unit axis and is already
    # meshed by the mirrored half, so it laid a second (and, with the T1
    # overshoot, a third) copy of the same iron on top of itself.  row_wall()
    # now stops T1 exactly on the axis below the apex, so [0 .. unit_half] is
    # covered once and the clones tile without gap or overlap.
    V = np.concatenate([V1, V2])
    T = np.concatenate([T1, T2b + len(V1)])
    G = np.concatenate([G1, G2])
    p0, p1, p2 = V[T[:, 0]], V[T[:, 1]], V[T[:, 2]]
    ar2 = (p1[:, 0] - p0[:, 0]) * (p2[:, 1] - p0[:, 1]) - \
          (p1[:, 1] - p0[:, 1]) * (p2[:, 0] - p0[:, 0])
    cw = ar2 < 0
    T[cw] = T[cw][:, ::-1]
    keep = np.abs(ar2) > 1e-12
    T = T[keep]; G = G[keep]
    return V, T, G


def stator_unit_blocks(p: Dict, density: float = 1.0) -> List[Tuple]:
    """ONE slot-pair unit = half + its mirror about the tooth2 axis, i.e. the
    span [tooth axis .. tooth axis] with the V-notch at the centre."""
    V, T, G = stator_half_mesh(p, density)
    a2m = math.pi / 2.0 - float(stator_unit_frame(p)["half_ang"])
    Rm = np.array([[math.cos(2 * a2m), math.sin(2 * a2m)],
                   [math.sin(2 * a2m), -math.cos(2 * a2m)]])
    Vm = V @ Rm.T
    Tm = (T + len(V))[:, ::-1]
    return [("premeshed", np.concatenate([V, Vm]),
             np.concatenate([T, Tm]), np.concatenate([G, G]))]


TAG_MAGNET = 4


def _rotate(V: np.ndarray, ang: float) -> np.ndarray:
    c, s = math.cos(ang), math.sin(ang)
    return V @ np.array([[c, s], [-s, c]])   # CCW rotation of row-vectors


def _weld(V: np.ndarray, T: np.ndarray, G: np.ndarray, tol: float = 1e-6):
    """Merge nodes closer than tol — KDTree pair union (grid-quantisation
    keys split pairs straddling a cell boundary, so NOT round-based)."""
    from scipy.spatial import cKDTree
    parent = np.arange(len(V))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, j in cKDTree(V).query_pairs(tol):
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[max(ri, rj)] = min(ri, rj)
    root = np.array([find(i) for i in range(len(V))])
    uniq, inv = np.unique(root, return_inverse=True)
    V2 = V[uniq]
    T2 = inv[T]
    p0, p1, p2 = V2[T2[:, 0]], V2[T2[:, 1]], V2[T2[:, 2]]
    a2 = (p1[:, 0] - p0[:, 0]) * (p2[:, 1] - p0[:, 1]) - \
         (p1[:, 1] - p0[:, 1]) * (p2[:, 0] - p0[:, 0])
    good = np.abs(a2) > 1e-12
    return V2, T2[good], G[good]


def _graded_outer_ring(angles: np.ndarray, r0: float, r1: float, tag: int,
                       closed: bool = True, min_count: int = 64):
    """Air annulus [r0..r1] whose INNER arc conforms 1:1 to `angles` (so it
    welds to the iron OD/bore nodes) but coarsens angularly by 2× each radial
    layer (2:1 graded) out to the boundary — no fine angular grid wasted in
    the far air.  ~6× fewer triangles than a full-resolution ring.  Full-ring
    only; a sector's outer air is already cheap, so it uses the plain ring."""
    ang = np.asarray(angles, float)
    N = len(ang)
    levels = 0
    while (N % (2 ** (levels + 1)) == 0
           and N // (2 ** (levels + 1)) >= min_count and levels < 3):
        levels += 1
    if levels == 0 or not closed:
        return _ring_grid(ang, r0, r1, 2, tag, closed)
    sets = [ang[::(2 ** k)] for k in range(levels + 1)]     # each = prev[::2]
    rs = np.linspace(r0, r1, levels + 1)
    Vs = []; base = [0]
    for k, s in enumerate(sets):
        Vs.append(np.stack([rs[k] * np.sin(s), rs[k] * np.cos(s)], axis=1))
        base.append(base[-1] + len(Vs[-1]))
    V = np.concatenate(Vs)
    tris = []
    for k in range(levels):
        nf = len(sets[k]); nc = len(sets[k + 1]); of = base[k]; oc = base[k + 1]
        for j in range(nc):
            a = of + (2 * j) % nf; m = of + (2 * j + 1) % nf; b = of + (2 * j + 2) % nf
            A = oc + j; B = oc + (j + 1) % nc
            tris += [[a, m, A], [m, b, B], [m, B, A]]
    T = np.array(tris, np.int64)
    p0, p1, p2 = V[T[:, 0]], V[T[:, 1]], V[T[:, 2]]
    cw = ((p1[:, 0] - p0[:, 0]) * (p2[:, 1] - p0[:, 1])
          - (p1[:, 1] - p0[:, 1]) * (p2[:, 0] - p0[:, 0])) < 0
    T[cw] = T[cw][:, ::-1]
    return V, T, np.full(len(T), tag, np.int16)


def _ring_grid(angles: np.ndarray, r0: float, r1: float, n_r: int, tag: int,
               closed: bool = True):
    """Polar quad ring on EXACTLY the given sorted angle set (matches an
    existing boundary node ring 1:1) — verts, tris, tags.  closed=False
    builds an OPEN fan [angles[0]..angles[-1]] (sector wedge)."""
    na = len(angles) if closed else len(angles) - 1
    rs = np.linspace(r0, r1, n_r + 1)
    th = np.concatenate([angles, angles[:1]]) if closed else angles
    V = np.stack([(rs[:, None] * np.sin(th[None, :])).ravel(),
                  (rs[:, None] * np.cos(th[None, :])).ravel()], axis=1)
    idx = np.arange((n_r + 1) * (na + 1)).reshape(n_r + 1, na + 1)
    a = idx[:-1, :-1].ravel(); b = idx[:-1, 1:].ravel()
    c = idx[1:, 1:].ravel();   d = idx[1:, :-1].ravel()
    T = np.concatenate([np.stack([a, b, c], 1), np.stack([a, c, d], 1)])
    p0, p1, p2 = V[T[:, 0]], V[T[:, 1]], V[T[:, 2]]
    cw = ((p1[:, 0] - p0[:, 0]) * (p2[:, 1] - p0[:, 1])
          - (p1[:, 1] - p0[:, 1]) * (p2[:, 0] - p0[:, 0])) < 0
    T[cw] = T[cw][:, ::-1]
    return V, T, np.full(len(T), tag, np.int16)


def _snap_to_contours(V: np.ndarray, T: np.ndarray, G: np.ndarray,
                      polys: Dict, kind: str,
                      protect_r=(), sector_rays=(), frac: float = 0.45) -> np.ndarray:
    """Fillets v2 step 2: project class-boundary nodes onto the REAL CadQuery
    contours (fillet arcs, pocket walls) so the staircase becomes a smooth
    polyline.  Only nodes whose incident cells are all in {IRON, AIR, MAGNET}
    move; nodes on protected circles (belt spec radii, shaft, outer border)
    and on the sector cut rays stay put.  A move is rolled back if it flips
    any incident triangle."""
    try:
        from shapely.ops import nearest_points
        from shapely.geometry import Point
    except Exception:
        return V
    iron_geom = polys.get("stator" if kind == "s" else "rotor")
    if iron_geom is None:
        return V
    boundary = iron_geom.boundary
    mag_bounds = []
    if kind == "r":
        mag_bounds = [mg.boundary for mg, _pol in polys.get("magnets") or []]

    # class-boundary edges among swap-able tags
    swap_tags = (TAG_IRON, TAG_AIR, TAG_MAGNET)
    edge_cls: Dict[Tuple[int, int], set] = {}
    node_tags: Dict[int, set] = {}
    for ti, t in enumerate(T):
        g = int(G[ti])
        for a, b in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
            edge_cls.setdefault((min(a, b), max(a, b)), set()).add(g)
        for v in t:
            node_tags.setdefault(int(v), set()).add(g)
    cand = set()
    for (a, b), cls in edge_cls.items():
        if len(cls & set(swap_tags)) >= 2:
            cand.add(a); cand.add(b)
    cand = [v for v in cand if node_tags[v] <= set(swap_tags)]
    if not cand:
        return V

    # local scale = shortest incident edge per node
    scale = np.full(len(V), np.inf)
    for (a, b) in edge_cls:
        L = float(np.hypot(*(V[a] - V[b])))
        if L < scale[a]: scale[a] = L
        if L < scale[b]: scale[b] = L

    r_all = np.hypot(V[:, 0], V[:, 1])
    incident: Dict[int, List[int]] = {}
    for ti, t in enumerate(T):
        for v in t:
            incident.setdefault(int(v), []).append(ti)

    def tri_ok(ti, Vw):
        a, b, c = T[ti]
        return abs((Vw[b][0] - Vw[a][0]) * (Vw[c][1] - Vw[a][1])
                   - (Vw[b][1] - Vw[a][1]) * (Vw[c][0] - Vw[a][0])) > 1e-12

    V = V.copy()
    moved = 0
    for v in cand:
        rv = r_all[v]
        if any(abs(rv - pr) < 5e-4 for pr in protect_r):
            continue
        if sector_rays:
            x, y = V[v]
            on_ray = any(abs(x * math.sin(a) - y * math.cos(a)) < 1e-6
                         and (x * math.cos(a) + y * math.sin(a)) > 0
                         for a in sector_rays)
            if on_ray:
                continue
        pt = Point(V[v, 0], V[v, 1])
        if kind == "r" and TAG_MAGNET in node_tags[v]:
            # magnet-wall nodes snap ONLY to the magnet contour — the pocket
            # wall runs a fraction of a mm away and would steal them
            best, dd = None, np.inf
            for mb in mag_bounds:
                q = nearest_points(mb, pt)[0]
                if pt.distance(q) < dd:
                    best, dd = q, pt.distance(q)
            if best is None:
                continue
        else:
            best = nearest_points(boundary, pt)[0]
            dd = pt.distance(best)
        if dd < 1e-9 or dd > frac * scale[v]:
            continue
        old = V[v].copy()
        V[v, 0], V[v, 1] = best.x, best.y
        if all(tri_ok(ti, V) for ti in incident[v]):
            moved += 1
        else:
            V[v] = old
    return V


def _despike_tag(V, T, G, tag, protect_r=(), turn_thresh=95.0, n_pass=3):
    """Flatten needle spikes on a domain boundary: a boundary node whose two
    boundary edges fold back sharply (convex turn > turn_thresh) is a tensor
    corner poking past the rounded CadQuery contour.  Slide it toward the
    midpoint of its two boundary neighbours (flip-guarded) so the fillet corner
    reads as a rounding, not a needle; a true needle (turn>150°) the relax
    can't move is edge-collapsed onto a neighbour.  Protected-radius nodes are
    pinned.  Returns (V, T, G)."""
    V = V.astype(float).copy(); T = T.copy(); G = G.copy()
    for _ in range(n_pass):
        # boundary edges of the `tag` domain: used by exactly one `tag` tri
        cnt: Dict[Tuple[int, int], int] = {}
        for ti, t in enumerate(T):
            if int(G[ti]) != tag:
                continue
            for e in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
                k = (min(e), max(e)); cnt[k] = cnt.get(k, 0) + 1
        nbr: Dict[int, List[int]] = {}
        for (a, b), n in cnt.items():
            if n == 1:
                nbr.setdefault(a, []).append(b); nbr.setdefault(b, []).append(a)
        incident: Dict[int, List[int]] = {}
        for ti, t in enumerate(T):
            for v in t:
                incident.setdefault(int(v), []).append(ti)
        r_all = np.hypot(V[:, 0], V[:, 1])

        def tri_ok(ti, Vw):
            a, b, c = T[ti]
            return abs((Vw[b, 0] - Vw[a, 0]) * (Vw[c, 1] - Vw[a, 1])
                       - (Vw[b, 1] - Vw[a, 1]) * (Vw[c, 0] - Vw[a, 0])) > 1e-9
        moved = 0; collapse: Dict[int, int] = {}
        for v, nb in nbr.items():
            if any(abs(r_all[v] - pr) < 0.02 for pr in protect_r):
                continue
            if len(nb) == 2:
                p, q = V[nb[0]], V[nb[1]]
                a = p - V[v]; b = q - V[v]
                ca = float(a @ b) / (np.hypot(*a) * np.hypot(*b) + 1e-12)
                turn = 180.0 - math.degrees(math.acos(max(-1.0, min(1.0, ca))))
                if turn < turn_thresh:
                    continue
                old = V[v].copy()
                V[v] = 0.5 * old + 0.5 * (0.5 * (p + q))   # under-relax to chord
                if all(tri_ok(ti, V) for ti in incident[v]):
                    moved += 1
                    continue
                V[v] = old
                needle = turn > 150.0
                tgt = nb[0] if np.hypot(*(p - old)) <= np.hypot(*(q - old)) else nb[1]
            else:
                # a stitch-fan junction node (>2 boundary edges): a needle here
                # is a fold-back spike; collapse onto the boundary neighbour it
                # is nearest to.  turn undefined → treat as collapse candidate.
                needle = True
                d = [(np.hypot(*(V[u] - V[v])), u) for u in nb]
                d.sort(); tgt = d[0][1]
            if needle and not any(abs(r_all[tgt] - pr) < 0.02 for pr in protect_r):
                collapse[v] = tgt
        if collapse:
            # chase collapse chains so no target is itself collapsed
            remap = np.arange(len(V))
            for v, tgt in collapse.items():
                t = tgt
                while t in collapse:
                    t = collapse[t]
                remap[v] = t
            T = remap[T]
            p0, p1, p2 = V[T[:, 0]], V[T[:, 1]], V[T[:, 2]]
            ar2 = ((p1[:, 0] - p0[:, 0]) * (p2[:, 1] - p0[:, 1])
                   - (p1[:, 1] - p0[:, 1]) * (p2[:, 0] - p0[:, 0]))
            keep = np.abs(ar2) > 1e-10
            T = T[keep]; G = G[keep]; moved += len(collapse)
        if not moved:
            break
    return V, T, G


def _densify_fillets(V, T, G, iron_bnd, mag_bnd=(), protect_r=(), sector_rays=(),
                     swap_tags=(TAG_IRON, TAG_AIR, TAG_MAGNET),
                     tol=0.10, min_edge=0.35, max_pass=3):
    """Round the tag-staircase into real fillet arcs: on every class-boundary
    edge (tags differ, both meshable) whose midpoint sits >tol off the nearest
    RELEVANT CadQuery contour — i.e. the contour BOWS (a fillet) — insert a node
    on the contour and split the two incident triangles.  The contour is chosen
    by the edge's tags: a magnet|X edge snaps to the MAGNET outline (the true
    separator), everything else to the iron outline — mixing them let a magnet
    edge grab the rotor pocket wall and dent the flat magnet base.  Protected
    circle radii (belt spec, shaft, OD) and sector rays are never moved onto."""
    try:
        from shapely.geometry import Point
        from shapely.ops import nearest_points
    except Exception:
        return V, T, G
    iron_bnd = list(iron_bnd); mag_bnd = list(mag_bnd)
    V = V.astype(float).copy(); T = T.copy(); G = G.copy()
    for _ in range(max_pass):
        edge_tris: Dict[Tuple[int, int], List[int]] = {}
        for ti, t in enumerate(T):
            for a, b in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
                edge_tris.setdefault((min(a, b), max(a, b)), []).append(ti)
        inserts = []
        for (a, b), tis in edge_tris.items():
            if len(tis) != 2:
                continue
            g1, g2 = int(G[tis[0]]), int(G[tis[1]])
            if g1 == g2 or g1 not in swap_tags or g2 not in swap_tags:
                continue
            pa, pb = V[a], V[b]
            L = float(np.hypot(*(pb - pa)))
            if L < min_edge:
                continue
            mid = 0.5 * (pa + pb)
            conts = mag_bnd if (TAG_MAGNET in (g1, g2) and mag_bnd) else iron_bnd
            best, dd = None, 1e18
            for cont in conts:
                q = nearest_points(cont, Point(mid[0], mid[1]))[0]
                d = float(np.hypot(q.x - mid[0], q.y - mid[1]))
                if d < dd:
                    dd, best = d, (q.x, q.y)
            if best is None or dd < tol or dd > 0.6 * L:
                continue
            rr = float(np.hypot(*best))
            if any(abs(rr - pr) < 0.02 for pr in protect_r):
                continue
            # a node landing on an endpoint makes a zero-area sliver — skip
            if (np.hypot(best[0] - pa[0], best[1] - pa[1]) < 0.2
                    or np.hypot(best[0] - pb[0], best[1] - pb[1]) < 0.2):
                continue
            if sector_rays:
                bx, by = best
                if any(abs(bx * math.sin(ar) - by * math.cos(ar)) < 1e-4
                       and (bx * math.cos(ar) + by * math.sin(ar)) > 0
                       for ar in sector_rays):
                    continue
            inserts.append((a, b, tis[0], tis[1], best))
        if not inserts:
            break
        drop = set(); new_tris = []; new_tags = []; newV = []
        base = len(V)
        for (a, b, t1, t2, pt) in inserts:
            if t1 in drop or t2 in drop:
                continue
            pidx = base + len(newV); newV.append(pt)
            for ti in (t1, t2):
                c = int([x for x in T[ti] if x != a and x != b][0])
                new_tris.append([a, pidx, c]); new_tags.append(int(G[ti]))
                new_tris.append([pidx, b, c]); new_tags.append(int(G[ti]))
                drop.add(ti)
        if not newV:
            break
        V = np.vstack([V, np.array(newV, float)])
        keep = np.array([i for i in range(len(T)) if i not in drop], int)
        T = np.vstack([T[keep], np.array(new_tris, T.dtype)])
        G = np.concatenate([G[keep], np.array(new_tags, G.dtype)])
        p0, p1, p2 = V[T[:, 0]], V[T[:, 1]], V[T[:, 2]]
        ar2 = ((p1[:, 0] - p0[:, 0]) * (p2[:, 1] - p0[:, 1])
               - (p1[:, 1] - p0[:, 1]) * (p2[:, 0] - p0[:, 0]))
        cw = ar2 < 0
        T[cw] = T[cw][:, ::-1]
        good = np.abs(ar2) > 1e-10          # drop slivers the split may spawn
        T = T[good]; G = G[good]
    return V, T, G


def template_solver_halves(p: Dict, polys: Dict, outer_air_factor: float = 1.2,
                           density: float = 1.2, n_sectors: int = 1):
    """Solver-ready halves in DOM_* tags: (mesh_s, tags_s, cls_s,
    mesh_r, tags_r, cls_r) — full ring (n_sectors=1) or one [0..360/ns]
    wedge with clone-identical radial cuts.  Coil/magnet domains are
    renumbered by centroid against the CadQuery lists so the winding
    circuit and pole polarities stay identical to the gmsh build.

    A stator WITHOUT outer notches (``stator_outer_notches: false``) is
    refused: the unit blocks carry the V-notch by construction.  Every caller
    falls back on a ValueError (the mesher routes such a stator to the
    geometry-driven mesher before it gets here)."""
    from motor_ai_sim.geometry.motor_geometry import stator_outer_notches
    if not stator_outer_notches(p) or (polys or {}).get("stator_outer_notches") is False:
        raise ValueError("the iron template builds the stator's outer notches "
                         "into its blocks; a notch-free stator OD needs the "
                         "geometry-driven mesher")
    from skfem import MeshTri
    from scipy.spatial import cKDTree
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    DOM_AIR, DOM_STATOR, DOM_ROTOR, DOM_SHAFT, DOM_OUTER = 0, 1, 5, 6, 8
    DOM_LINER, DOM_ENAMEL = 9, 10
    DOM_MAG_BASE, DOM_COIL_BASE = 100, 200

    def _components(T, mask):
        """Connected components of the triangle subset (edge adjacency)."""
        idx = np.where(mask)[0]
        if not len(idx):
            return np.array([]), 0
        edge_map: Dict[Tuple[int, int], int] = {}
        rows = []; cols = []
        for k, ti in enumerate(idx):
            t = T[ti]
            for a, b in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
                e = (min(a, b), max(a, b))
                if e in edge_map:
                    rows.append(edge_map[e]); cols.append(k)
                else:
                    edge_map[e] = k
        n = len(idx)
        adj = coo_matrix((np.ones(len(rows)), (rows, cols)), shape=(n, n))
        ncomp, lab = connected_components(adj + adj.T, directed=False)
        return lab, ncomp

    def _centroids(V, T, idx):
        return (V[T[idx, 0]] + V[T[idx, 1]] + V[T[idx, 2]]) / 3.0

    def _refine_by_polys(V, T, G, kind):
        """Fillets v2: re-classify iron<->air (and magnet<->air) cells by the
        REAL CadQuery polygons, so pocket fillets, side gaps, the true vent
        contour, bore r1 and slot-bottom roundings all appear in the tags
        (staircase at the local cell size).  Wires/liner/enamel/markers keep
        their exact template tags."""
        try:
            from shapely import contains_xy
        except Exception:
            return G                          # old shapely: keep template tags
        iron_geom = polys.get("stator" if kind == "s" else "rotor")
        if iron_geom is None:
            return G
        G = G.copy()
        C = (V[T[:, 0]] + V[T[:, 1]] + V[T[:, 2]]) / 3.0
        swap = np.where(np.isin(G, (TAG_IRON, TAG_AIR, TAG_MAGNET)))[0]
        if not len(swap):
            return G
        cx, cy = C[swap, 0], C[swap, 1]
        in_iron = contains_xy(iron_geom, cx, cy)
        new = np.where(in_iron, TAG_IRON, TAG_AIR).astype(G.dtype)
        if kind == "r":
            in_mag = np.zeros(len(swap), bool)
            for mg, _pol in polys.get("magnets") or []:
                in_mag |= contains_xy(mg, cx, cy)
            new[in_mag] = TAG_MAGNET
        G[swap] = new
        return G

    def _finish(V, T, G, kind):
        G = _refine_by_polys(V, T, G, kind)
        tags = np.empty(len(T), np.int16)
        if kind == "s":
            tags[G == TAG_IRON] = DOM_STATOR
            tags[G == TAG_AIR] = DOM_AIR
            tags[G == TAG_AIR + 100] = DOM_OUTER
            tags[G == TAG_LINER] = DOM_LINER
            tags[G == TAG_ENAMEL] = DOM_ENAMEL
            # coils: per-triangle nearest CadQuery coil centroid (wires are
            # thicker than the enamel gaps, so centroids never cross over)
            mask = G == TAG_COIL
            idx = np.where(mask)[0]
            ref = np.array([[c.centroid.x, c.centroid.y] for c in polys["coils"]])
            _, j = cKDTree(ref).query(_centroids(V, T, idx))
            tags[idx] = (DOM_COIL_BASE + j).astype(np.int16)
        else:
            tags[G == TAG_IRON] = DOM_ROTOR
            tags[G == TAG_AIR] = DOM_AIR
            tags[G == TAG_IRON + 100] = DOM_SHAFT
            mask = G == TAG_MAGNET
            idx = np.where(mask)[0]
            ref = np.array([[mg.centroid.x, mg.centroid.y]
                            for mg, _pol in polys["magnets"]])
            _, j = cKDTree(ref).query(_centroids(V, T, idx))
            tags[idx] = (DOM_MAG_BASE + j).astype(np.int16)
        mesh = MeshTri(np.ascontiguousarray(V.T) * 1e-3,     # mm → m (solver units)
                       np.ascontiguousarray(T.T))
        def _cls(x, y, _k=kind):
            return DOM_STATOR if _k == "s" else DOM_ROTOR
        _cls.polys = polys
        return mesh, tags, _cls

    # measure rotor-magnet landmarks from the FIRST CadQuery magnet: the true
    # top radius and the wall angle at that radius (linear fit of the slanted
    # wall away from the corner fillets) — parametric guesses are ~0.1 mm off
    p = dict(p)
    try:
        mg0 = polys["magnets"][0][0]
        Vm = np.asarray(mg0.exterior.coords)
        rm = np.hypot(Vm[:, 0], Vm[:, 1])
        ax0 = math.atan2(mg0.centroid.y, mg0.centroid.x)
        dth = np.abs((np.arctan2(Vm[:, 1], Vm[:, 0]) - ax0 + math.pi)
                     % (2 * math.pi) - math.pi)
        r_top_m = float(rm.max())
        r_mag1_g = (float(p["rotor_inner_radius"]) + float(p["rotor_house_height"])
                    + float(p["magnet_down_height"]))
        wall = (rm > r_mag1_g + 0.8) & (rm < r_top_m - 2.0) & (dth > 0.01)
        if wall.sum() >= 4:
            cf = np.polyfit(rm[wall], dth[wall], 1)
            p["_mag_a_up"] = float(np.polyval(cf, r_top_m))
            p["_mag_a_dn"] = float(np.polyval(cf, r_mag1_g))  # slant base (wall foot)
        p["_mag_r_top"] = r_top_m
    except Exception:
        pass
    # measure the stator OD fillet from the REAL contour (unit k=0 frame ==
    # world — CadQuery puts a wound-tooth axis on +Y): circle-fit of the arc
    # that rounds the corner where the V-notch wall x=x_cut meets the OD.
    # The window is FILLET-sized around that corner and drops the vertices
    # that lie on the OD circle / on the wall line, so only the arc itself is
    # fitted — a window scaled to the unit (as before) swallows the whole OD
    # run and the wall, and the least-squares circle through that mix came out
    # ~3x the real fillet radius, which pushed the T2 notch block over the
    # yoke (measured 3.6 % of the wedge meshed twice).
    try:
        f0 = stator_unit_frame(p)
        x_cut0, R_o0 = f0["x_cut"], f0["outer_r"]
        rf0 = float(p.get("stator_fillet_r", 0.0) or 0.0)
        y_c0 = math.sqrt(max(R_o0 ** 2 - x_cut0 ** 2, 0.0))
        win = 2.2 * rf0 + 0.1
        g = polys["stator"]
        # analytic tangent circle (vertical wall + OD) as the prior: only the
        # vertices that already sit within 0.2·r of it are arc candidates, so
        # a slot corner or a stray OD vertex inside the window cannot drag the
        # least-squares fit.
        cx_a = x_cut0 - rf0
        cy_a = math.sqrt(max((R_o0 - rf0) ** 2 - cx_a ** 2, 0.0))
        pts = []
        if rf0 > 1e-6:
            for gg in getattr(g, "geoms", [g]):
                for ring in [gg.exterior] + list(gg.interiors):
                    Vc = np.asarray(ring.coords)
                    rr = np.hypot(Vc[:, 0], Vc[:, 1])
                    d_a = np.hypot(Vc[:, 0] - cx_a, Vc[:, 1] - cy_a)
                    sel = ((np.hypot(Vc[:, 0] - x_cut0, Vc[:, 1] - y_c0) < win)
                           & (rr < R_o0 - 1e-6)               # off the OD
                           & (Vc[:, 0] < x_cut0 - 1e-6)       # off the wall
                           & (np.abs(d_a - rf0) < 0.2 * rf0))  # on the fillet
                    pts.extend(Vc[sel].tolist())
        pts = np.asarray(pts)
        if len(pts) >= 6:
            A = np.c_[2 * pts[:, 0], 2 * pts[:, 1], np.ones(len(pts))]
            (cx, cy, c0), *_ = np.linalg.lstsq(A, (pts ** 2).sum(1), rcond=None)
            r_fit = float(math.sqrt(c0 + cx * cx + cy * cy))
            # accept only a plausible fillet (a tangent circle sits at
            # cx = x_cut − r, |c| = R_o − r); otherwise keep the parametric
            # construction in stator_half_mesh
            if (abs(r_fit - rf0) < 0.35 * rf0
                    and abs(float(cx) - (x_cut0 - rf0)) < 0.35 * rf0):
                p["_od_cx"], p["_od_cy"] = float(cx), float(cy)
                p["_od_r"] = r_fit
                rc = math.hypot(cx, cy)
                # tangency points OF THE FITTED CIRCLE: on the OD along the
                # centre ray, on the wall at the centre height
                p["_od_tan_x"] = float(cx) * R_o0 / rc if rc > 1e-9 else x_cut0
                p["_od_y_tan"] = float(cy)
    except Exception:
        pass
    Vs, Ts, Gs = stitch_hanging(*assemble_stator_half(
        p, density=density, outer_air_factor=outer_air_factor,
        n_sectors=n_sectors))
    Vr, Tr, Gr = stitch_hanging(*assemble_rotor_half(
        p, density=density, n_sectors=n_sectors))
    rays = () if n_sectors <= 1 else (0.0, 2.0 * math.pi / n_sectors)
    pr_s = (float(p["stator_inner_radius"]), float(p["stator_outer_radius"]))
    pr_r = (float(p["rotor_outer_radius"]), float(p["rotor_inner_radius"]),
            float(p["shaft_inner_radius"]))
    # fillet arcs (visible + physical): real-poly tags → snap staircase onto
    # the contours → insert arc nodes where the contour bows (fillet) → snap
    # the fresh nodes.  Stator boundary = OD/V-notch/tooth; rotor = iron +
    # each magnet contour (corner fillets, pocket, vent).
    st_cont = list(getattr(polys["stator"], "geoms", [polys["stator"]]))
    st_bnd = [g.boundary for g in st_cont]
    ro_cont = list(getattr(polys["rotor"], "geoms", [polys["rotor"]]))
    ro_bnd = [g.boundary for g in ro_cont]
    mag_bnd = [mg.boundary for mg, _pol in (polys.get("magnets") or [])]

    Gs = _refine_by_polys(Vs, Ts, Gs, "s")
    Vs = _snap_to_contours(Vs, Ts, Gs, polys, "s", protect_r=pr_s, sector_rays=rays)
    Vs, Ts, Gs = _densify_fillets(Vs, Ts, Gs, st_bnd,
                                  protect_r=pr_s, sector_rays=rays)
    Vs = _snap_to_contours(Vs, Ts, Gs, polys, "s", protect_r=pr_s, sector_rays=rays)

    Gr = _refine_by_polys(Vr, Tr, Gr, "r")
    Vr = _snap_to_contours(Vr, Tr, Gr, polys, "r", protect_r=pr_r, sector_rays=rays)
    Vr, Tr, Gr = _densify_fillets(Vr, Tr, Gr, ro_bnd, mag_bnd=mag_bnd,
                                  protect_r=pr_r, sector_rays=rays)
    Vr = _snap_to_contours(Vr, Tr, Gr, polys, "r", protect_r=pr_r, sector_rays=rays)
    # magnet top/bottom corners can leave a tensor node poking past the rounded
    # CQ contour (a needle); flatten those spikes into the rounding
    Vr, Tr, Gr = _despike_tag(Vr, Tr, Gr, TAG_MAGNET, protect_r=pr_r)

    ms, ts, cs = _finish(Vs, Ts, Gs, "s")
    mr, tr, cr = _finish(Vr, Tr, Gr, "r")
    return ms, ts, cs, mr, tr, cr


def stitch_hanging(V: np.ndarray, T: np.ndarray, G: np.ndarray,
                   tol: float = 1e-7, max_pass: int = 4):
    """Fix T-junctions: for every boundary edge that has other mesh nodes
    lying ON it, split the owning triangle into a fan through those nodes.
    Neighbouring Coons blocks discretise shared curves at their own density,
    so hanging nodes are expected — this makes the assembly conforming."""
    from scipy.spatial import cKDTree
    for _ in range(max_pass):
        edge_owner: Dict[Tuple[int, int], List[int]] = {}
        for ti, t in enumerate(T):
            for a, b in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
                edge_owner.setdefault((min(a, b), max(a, b)), []).append(ti)
        bnd = [e for e, o in edge_owner.items() if len(o) == 1]
        if not bnd:
            break
        tree = cKDTree(V)
        new_tris: List[np.ndarray] = []
        new_tags: List[int] = []
        drop = np.zeros(len(T), bool)
        n_fix = 0
        for (a, b) in bnd:
            ti = edge_owner[(a, b)][0]
            if drop[ti]:
                continue
            pa, pb = V[a], V[b]
            L = float(np.linalg.norm(pb - pa))
            if L < tol:
                continue
            cand = tree.query_ball_point((pa + pb) / 2.0, L / 2.0 + 10 * tol)
            d = (pb - pa) / L
            ra, rb = float(np.hypot(*pa)), float(np.hypot(*pb))
            arc_edge = abs(ra - rb) < 1e-6          # circular (r=const) edge
            on: List[Tuple[float, int]] = []
            for j in cand:
                if j == a or j == b:
                    continue
                v = V[j] - pa
                s = float(v @ d)
                if not (tol < s < L - tol):
                    continue
                if abs(v[0] * d[1] - v[1] * d[0]) < tol:
                    on.append((s, j))
                elif arc_edge and abs(float(np.hypot(*V[j])) - ra) < 1e-6:
                    on.append((s, j))                # node on the SAME circle
            if not on:
                continue
            on.sort()
            t = T[ti]
            c = [x for x in t if x != a and x != b][0]
            chain = [a] + [j for _, j in on] + [b]
            # orientation of the original triangle (keep it for the fan)
            e1 = V[t[1]] - V[t[0]]; e2 = V[t[2]] - V[t[0]]
            ccw = (e1[0] * e2[1] - e1[1] * e2[0]) > 0
            for u, w in zip(chain[:-1], chain[1:]):
                tri = [u, w, c]
                f1 = V[w] - V[u]; f2 = V[c] - V[u]
                if ((f1[0] * f2[1] - f1[1] * f2[0]) > 0) != ccw:
                    tri = [w, u, c]
                new_tris.append(np.array(tri)); new_tags.append(int(G[ti]))
            drop[ti] = True
            n_fix += 1
        if n_fix == 0:
            break
        T = np.concatenate([T[~drop]] + ([np.stack(new_tris)] if new_tris else []))
        G = np.concatenate([G[~drop], np.array(new_tags, np.int16)])
    return V, T, G


def assemble_stator_half(p: Dict, density: float = 1.0,
                         outer_air_factor: float = 1.2, n_sectors: int = 1):
    """Stator half [bore..outer air] from rotated HALF-unit clones — full 360°
    (n_sectors=1) or one [0..360/n_sectors] wedge.

    The clone grid is anchored on the CadQuery wound-tooth axes, which sit at
    90° + k·unit (get_2d_polygons rotates the +Y slot pair by i·slot_angle).
    Depending on num_slots that lands the θ=0 cut either ON a tooth axis
    (90 ≡ 0 mod unit, e.g. 24 slots) or on a V-notch axis (90 ≡ unit/2, e.g.
    12 slots) — placing whole tooth-to-tooth units is only correct in the
    first case.  Cloning HALVES covers both: every half-cell [j·unit/2 ..
    (j+1)·unit/2] gets the direct or the mirrored half depending on which of
    its two edges is the tooth axis.  The wedge cut rays therefore always land
    on a mirror axis with clone-identical node sets (the solver master-slave
    pairs them by radius).  Local template tags; the solver integration remaps
    to DOM_* and renumbers coils by centroid."""
    ns = max(1, int(n_sectors))
    half_slots = int(p["num_slots"]) // 2
    if half_slots % ns:
        raise ValueError(f"stator: {half_slots} units not divisible by {ns} sectors")
    unit = math.radians(360.0 / half_slots)
    uh = 0.5 * unit
    Vh, Th, Gh = stator_half_mesh(p, density)
    Vhm = Vh @ np.array([[-1.0, 0.0], [0.0, 1.0]])   # mirror about the tooth axis
    Thm = Th[:, ::-1]
    phi0 = (math.pi / 2.0) % unit                    # first tooth axis ≥ 0

    def _on_axis(a):                                 # a ≡ phi0 (mod unit)?
        r = (a - phi0) % unit
        return min(r, unit - r) < 1e-9

    n_half = 2 * half_slots // ns
    Vs = []; Ts = []; Gs = []; off = 0
    for j in range(n_half):
        lo = j * uh
        if _on_axis(lo):
            a_t, Vu, Tu = lo, Vhm, Thm          # tooth on the CW edge  → mirror
        elif _on_axis(lo + uh):
            a_t, Vu, Tu = lo + uh, Vh, Th       # tooth on the CCW edge → direct
        else:
            raise ValueError("stator: tooth axes (90°+k·%.3f°) are not aligned "
                             "with the θ=0 cut — no half-cell tiling"
                             % math.degrees(unit))
        Vs.append(_rotate(Vu, a_t - math.pi / 2.0))
        Ts.append(Tu + off); Gs.append(Gh); off += len(Vu)
    V = np.concatenate(Vs); T = np.concatenate(Ts); G = np.concatenate(Gs)
    V, T, G = _weld(V, T, G)
    # outer air ring on the OD node angles.  _ring_grid's angle convention is
    # "from +Y, clockwise" (x=r·sin, y=r·cos).  For a wedge that range is
    # continuous WITHOUT the 2π wrap — applying mod would split the arc at +Y
    # and the open fan would jump straight across the disk (degenerate tris).
    R_o = float(p["stator_outer_radius"])
    on_od = np.where(np.abs(np.hypot(V[:, 0], V[:, 1]) - R_o) < 1e-6)[0]
    raw = np.arctan2(V[on_od, 0], V[on_od, 1])
    ang = np.unique(np.round(np.mod(raw, 2 * math.pi) if ns == 1 else raw, 12))
    r_out = R_o * float(outer_air_factor)
    Vo, To, Go = _graded_outer_ring(ang, R_o, r_out, TAG_AIR + 100,
                                    closed=(ns == 1))
    V2 = np.concatenate([V, Vo]); T2 = np.concatenate([T, To + len(V)])
    G2 = np.concatenate([G, Go])
    return _weld(V2, T2, G2)


def assemble_rotor_half(p: Dict, density: float = 1.0, n_sectors: int = 1):
    """Rotor half [shaft bore..rotor OD] from rotated pole clones plus the
    shaft ring — full 360° (n_sectors=1) or one [0..360/n_sectors] wedge
    (cuts on inter-pole axes at 0°+pitch·k, clone-identical node sets)."""
    ns = max(1, int(n_sectors))
    n_p = int(p["num_poles"])
    if n_p % ns:
        raise ValueError(f"rotor: {n_p} poles not divisible by {ns} sectors")
    n_units = n_p // ns
    unit = math.radians(360.0 / n_p)
    # CadQuery zero-position: first magnet axis at 90deg + ZERO_OFFSET, i.e.
    # rotated by -(90 - pole_pitch/2) from the +Y axis (see get_2d_polygons).
    ang0 = -math.radians(90.0 - 360.0 / n_p / 2.0)
    Vu, Tu, Gu = mesh_blocks(rotor_unit_blocks(p, density))
    Vs = []; Ts = []; Gs = []; off = 0
    for k in range(n_units):
        if ns == 1:
            rot = -(k * unit) - ang0
        else:
            # wedge: unit m covers world [m·pitch .. (m+1)·pitch]
            rot = ang0 + k * unit
        Vs.append(_rotate(Vu, rot))
        Ts.append(Tu + off); Gs.append(Gu); off += len(Vu)
    V = np.concatenate(Vs); T = np.concatenate(Ts); G = np.concatenate(Gs)
    V, T, G = _weld(V, T, G)
    R_i = float(p["rotor_inner_radius"]); r_sh = float(p["shaft_inner_radius"])
    on_ir = np.where(np.abs(np.hypot(V[:, 0], V[:, 1]) - R_i) < 1e-6)[0]
    raw = np.arctan2(V[on_ir, 0], V[on_ir, 1])
    ang = np.unique(np.round(np.mod(raw, 2 * math.pi) if ns == 1 else raw, 12))
    Vo, To, Go = _ring_grid(ang, r_sh, R_i,
                            max(1, int(round((R_i - r_sh) * density * 0.6))),
                            TAG_IRON + 100, closed=(ns == 1))
    V2 = np.concatenate([V, Vo]); T2 = np.concatenate([T, To + len(V)])
    G2 = np.concatenate([G, Go])
    return _weld(V2, T2, G2)


def rotor_unit_blocks(p: Dict, density: float = 1.0) -> List[Tuple]:
    """Blocks for ONE rotor pole unit (spoke-PM), half [magnet axis..+pitch/2]
    mirrored about the magnet axis.  Local frame: magnet axis along +Y.

    Measured topology (polar scans): yoke ring → magnet lower bar (walls from
    ±pole·fill_down/2 parallel to the half-pole lines) → magnet trapezoid
    narrowing toward the OD point at ±pole·fill_up/2, cut at r_top = OD−up_gap
    (Fusion's construction, cadquery_geometry._magnet_side_local) → bridge band [r_top..OD] with the
    rectangular vent (air) of half-angle fu·hole/2 on the axis; inter-pole
    iron is the hourglass between neighbouring magnet walls.  The magnet
    corner fillet (magnet_fill_radius) and rotor_fill_r are deferred (v2).

    The magnet TOP is the constant-radius row r_top of grid A, i.e. an arc on
    the circle — which is what CadQuery now builds too (user 2026-09-06: "let's
    make arc the only default and drop the straight chord entirely").  Until that day
    the CAD top was the straight chord between the two corners and this row sat
    a sagitta ABOVE it (0.615 mm on the Ø200), so `_snap_to_contours` and
    `_despike_tag` had to drag the whole top row down onto the chord on every
    build.  The two now agree by construction and the snap has nothing to pull
    there — the same reason the magnet BOTTOM is explicitly flattened below,
    only in the other direction.
    """
    from motor_ai_sim.geometry.motor_geometry import optional_value
    if optional_value("magnet_width", p) > 0.0:
        raise ValueError("magnet_width (rectangular block magnet): the template rotor wedge is built on the arc-topped "
                         "spoke magnet; solve the full ring (geo mesh)")
    R_o = float(p["rotor_outer_radius"]); R_i = float(p["rotor_inner_radius"])
    house = float(p["rotor_house_height"]); pole = 360.0 / int(p["num_poles"])
    r_mag0 = R_i + house                       # magnet bottom radius
    dn_h = float(p["magnet_down_height"])
    up_gap = float(p["magnet_up_gap"]); r_top = R_o - up_gap
    # Fusion's magnet corners (cadquery_geometry._magnet_side_local): bottom
    # corner P4 at fill_down, knee K = P4 + down_height along the half-pole
    # line, top corner C where the K→(OD at fill_up) side meets r_top.
    from motor_ai_sim.cadquery_geometry import _magnet_side_local
    _P4, _K, _C = _magnet_side_local(R_o, r_mag0, int(p["num_poles"]),
                                     float(p["magnet_fill_down"]),
                                     float(p["magnet_fill_up"]), dn_h, up_gap)
    a_dn = math.atan2(_P4[0], _P4[1])
    r_mag1 = math.hypot(*_K)                   # knee radius
    a_up = math.atan2(_C[0], _C[1])
    # landmarks measured from the REAL CadQuery magnet override the
    # parametric guesses (the CQ boolean chain shifts the magnet top by
    # ~0.1 mm vs R_o-up_gap — a systematic wall offset otherwise)
    if p.get("_mag_r_top"):
        r_top = float(p["_mag_r_top"])
    if p.get("_mag_a_up"):
        a_up = float(p["_mag_a_up"])
    a_vent = math.radians(pole * float(p["magnet_fill_up"]) * float(p["rotor_hole"]) / 2.0)
    half = math.radians(pole / 2.0)

    def n_of(length_mm, lo=1):
        return max(lo, int(round(abs(length_mm) * density)))

    # ── TWO warped tensor grids: the magnet wall constrains columns only up
    # to r_top, so the unit is split there.  Grid A [R_i..r_top] squeezes its
    # columns to follow the slanted wall; grid B [r_top..R_o] (bridge band with
    # the vent) keeps the UNIFORM columns — the vent sits at its true ±a_vent
    # and the inter-pole bridge gets full column coverage.  The seam on the
    # r_top arc has hanging nodes on both sides; the assembler's weld +
    # stitch_hanging (arc-aware fans) makes it conforming.
    n_ang = max(8, int(round(R_o * half * density)))
    tg_u = np.linspace(0.0, half, n_ang + 1)
    # drop interior uniform columns that nearly coincide with the landmark
    # angles — micron-wide twin columns become needle triangles downstream
    step = half / n_ang
    spec = np.array([a_vent, a_dn])
    keep = np.ones(len(tg_u), bool)
    keep[1:-1] = np.min(np.abs(tg_u[1:-1, None] - spec[None, :]), axis=1) > 0.35 * step
    tg = np.unique(np.concatenate([tg_u[keep], spec]))
    rows_A = np.unique(np.concatenate([
        np.linspace(R_i, r_mag0, max(1, n_of(house)) + 1),
        np.linspace(r_mag0, r_mag1, max(1, n_of(dn_h)) + 1),
        np.linspace(r_mag1, r_top, max(3, n_of(r_top - r_mag1)) + 1)]))
    rows_B = np.linspace(r_top, R_o, max(3, n_of(up_gap)) + 1)

    # the magnet slant wall is a STRAIGHT line in xy from (a_dn, r_mag1) to
    # (a_up, r_top) — NOT a linear angle-in-radius ramp.  Building it as the
    # true segment makes the tensor column coincide with the CadQuery wall, so
    # the poly re-tag no longer flips cells across it (that mismatch produced a
    # sawtooth on the magnet flank).  wall_ang(r) = angle where the segment
    # crosses radius r.
    # The foot P4→K is a straight segment too (parallel to the half-pole line,
    # Fusion), so below the knee the wall follows it the same way.
    _a_dn_wall = float(p.get("_mag_a_dn", math.atan2(_K[0], _K[1])))   # measured knee angle
    _Ax, _Ay = r_mag1 * math.sin(_a_dn_wall), r_mag1 * math.cos(_a_dn_wall)
    _Bx, _By = r_top * math.sin(a_up), r_top * math.cos(a_up)

    def _seg_ang(x0, y0, x1, y1, r):            # angle where segment 0→1 crosses r
        dx, dy = x1 - x0, y1 - y0
        aa = dx * dx + dy * dy
        if aa <= 0.0:
            return math.atan2(x0, y0)
        bb = 2.0 * (x0 * dx + y0 * dy)
        cc = x0 * x0 + y0 * y0 - r * r
        disc = max(bb * bb - 4.0 * aa * cc, 0.0)
        t = (-bb + math.sqrt(disc)) / (2.0 * aa)
        return math.atan2(x0 + t * dx, y0 + t * dy)

    def wall_ang(r):                                # magnet wall angle at r
        if r <= r_mag0:
            return a_dn
        if r <= r_mag1:
            return _seg_ang(_P4[0], _P4[1], _Ax, _Ay, r)
        if r >= r_top:
            return a_up
        return _seg_ang(_Ax, _Ay, _Bx, _By, r)

    def theta_row(r):
        w = wall_ang(r)
        th = tg.copy()
        inside = tg <= a_dn + 1e-15
        th[inside] = tg[inside] * (w / a_dn)        # squeeze magnet span
        th[~inside] = w + (tg[~inside] - a_dn) * (half - w) / (half - a_dn)
        return th

    def tensor(r_rows, tgrid, warp):
        nr = len(r_rows) - 1; na = len(tgrid) - 1
        V = np.empty(((nr + 1) * (na + 1), 2))
        for i, r in enumerate(r_rows):
            th = theta_row(r) if warp else tgrid
            V[i * (na + 1):(i + 1) * (na + 1), 0] = r * np.sin(th)
            V[i * (na + 1):(i + 1) * (na + 1), 1] = r * np.cos(th)
        idx = np.arange((nr + 1) * (na + 1)).reshape(nr + 1, na + 1)
        a_ = idx[:-1, :-1].ravel(); b_ = idx[:-1, 1:].ravel()
        c_ = idx[1:, 1:].ravel();   d_ = idx[1:, :-1].ravel()
        T = np.concatenate([np.stack([a_, b_, c_], 1), np.stack([a_, c_, d_], 1)])
        rc = 0.5 * (r_rows[:-1] + r_rows[1:])[:, None] * np.ones((1, na))
        tc = 0.25 * (tgrid[:-1] + tgrid[1:])[None, :] * np.ones((nr, 1)) * 2.0
        return V, T, rc, tc

    # grid A: yoke + magnet span (wall-warped columns)
    V_A, T_A, rc, tc = tensor(rows_A, tg, warp=True)
    # the magnet BOTTOM is a FLAT chord in CadQuery (its mid dips to
    # r_mag0·cos(a_dn) ≈ 0.4 mm below the r_mag0 arc), not a constant-radius
    # arc.  Build it flat here so the poly snap has nothing to pull — a
    # constant-r row + partial flip-guarded snap was the magnet-base sawtooth.
    ncol = len(tg)
    i_bot = int(np.argmin(np.abs(rows_A - r_mag0)))
    if abs(rows_A[i_bot] - r_mag0) < 1e-6:
        th_b = theta_row(r_mag0)
        y0 = _P4[1]                                 # the bottom chord through P4
        magc = th_b <= wall_ang(r_mag0) + 1e-9
        sl = slice(i_bot * ncol, (i_bot + 1) * ncol)
        xb = V_A[sl, 0].copy(); yb = V_A[sl, 1].copy()
        yb[magc] = y0; xb[magc] = y0 * np.tan(th_b[magc])
        V_A[sl, 0] = xb; V_A[sl, 1] = yb
    tag = np.full(rc.shape, TAG_IRON, np.int16)
    tag[(rc >= r_mag0 - 1e-9) & (tc <= a_dn + 1e-12)] = TAG_MAGNET
    G_A = np.concatenate([tag.ravel(), tag.ravel()])
    # grid B: bridge band with the rectangular vent (uniform columns).  Free
    # (non-landmark) columns that land within 0.35 steps of a squeezed grid-A
    # node on the r_top seam SNAP to it — the weld then merges the pair
    # exactly, instead of stitch fans building micron-base needle triangles.
    th_top = theta_row(r_top)
    tg_B = tg.copy()
    locked = {0.0, float(a_vent), float(half)}
    for j in range(1, len(tg_B) - 1):
        if float(tg_B[j]) in locked:
            continue
        k = int(np.argmin(np.abs(th_top - tg_B[j])))
        if abs(float(th_top[k] - tg_B[j])) < 0.35 * step:
            tg_B[j] = th_top[k]
    tg_B = np.unique(tg_B)
    V_B, T_B, rc, tc = tensor(rows_B, tg_B, warp=False)
    tag = np.full(rc.shape, TAG_IRON, np.int16)
    tag[tc <= a_vent + 1e-12] = TAG_AIR
    G_B = np.concatenate([tag.ravel(), tag.ravel()])

    V = np.concatenate([V_A, V_B])
    T = np.concatenate([T_A, T_B + len(V_A)])
    G = np.concatenate([G_A, G_B])
    p0, p1, p2 = V[T[:, 0]], V[T[:, 1]], V[T[:, 2]]
    cw = ((p1[:, 0] - p0[:, 0]) * (p2[:, 1] - p0[:, 1])
          - (p1[:, 1] - p0[:, 1]) * (p2[:, 0] - p0[:, 0])) < 0
    T[cw] = T[cw][:, ::-1]
    # mirror about the axis and return as ONE pre-meshed "block" pair via a
    # sentinel: the assembler detects ndarray triples.
    M = np.array([[-1.0, 0.0], [0.0, 1.0]])
    V2 = np.concatenate([V, V @ M])
    T2 = np.concatenate([T, (T + len(V))[:, ::-1]])
    G2 = np.concatenate([G, G])
    return [("premeshed", V2, T2, G2)]

    def P(a, r):                               # polar → local xy (axis = +Y)
        return (r * math.sin(a), r * math.cos(a))

    def arc(r, a0, a1, n=None):
        t = np.linspace(a0, a1, max(2, n))
        return np.stack([r * np.sin(t), r * np.cos(t)], axis=1)

    def rad(a, r0, r1):
        return np.array([P(a, r0), P(a, r1)])

    blocks: List[Tuple] = []

    def polarq(a0, a1, r0, r1, tag, na=None, nr=None):
        na = na or n_of((a1 - a0) * (r0 + r1) / 2, 2)
        nr = nr or n_of(r1 - r0, 1)
        blocks.append((arc(r0, a0, a1, na + 1), rad(a1, r0, r1),
                       arc(r1, a0, a1, na + 1), rad(a0, r0, r1),
                       na, nr, tag))

    # 1) yoke ring
    polarq(0.0, half, R_i, r_mag0, TAG_IRON, nr=n_of(house, 1))
    # 2) magnet lower bar + inter-pole iron beside it
    polarq(0.0, a_dn, r_mag0, r_mag1, TAG_MAGNET)
    polarq(a_dn, half, r_mag0, r_mag1, TAG_IRON)
    # 3) magnet trapezoid: straight wall from (a_dn, r_mag1) to (a_up, r_top)
    w0 = P(a_dn, r_mag1); w1 = P(a_up, r_top)
    nwall = n_of(math.dist(w0, w1), 3)
    wall = np.stack([np.linspace(w0[0], w1[0], nwall + 1),
                     np.linspace(w0[1], w1[1], nwall + 1)], axis=1)
    na_m = n_of(a_dn * (r_mag1 + r_top) / 2, 2)
    blocks.append((arc(r_mag1, 0.0, a_dn, na_m + 1), wall,
                   arc(r_top, 0.0, a_up, na_m + 1), rad(0.0, r_mag1, r_top),
                   na_m, nwall, TAG_MAGNET))
    # 4) inter-pole hourglass iron: wall .. unit edge
    blocks.append((arc(r_mag1, a_dn, half, na_m + 1), rad(half, r_mag1, r_top),
                   arc(r_top, a_up, half, na_m + 1), wall,
                   na_m, nwall, TAG_IRON))
    # 5) bridge band with the vent
    polarq(0.0, a_vent, r_top, R_o, TAG_AIR, nr=max(1, n_of(up_gap, 1)))
    polarq(a_vent, half, r_top, R_o, TAG_IRON, nr=max(1, n_of(up_gap, 1)))

    # mirror about the magnet axis (x → −x)
    M = np.array([[-1.0, 0.0], [0.0, 1.0]])
    mirrored = [(S @ M, E @ M, N @ M, W @ M, nx, ny, tag)
                for (S, E, N, W, nx, ny, tag) in blocks]
    return blocks + mirrored


def mesh_blocks(blocks: List[Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray,
                                   int, int, int]],
                weld_tol: float = 1e-7) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Mesh a list of Coons blocks (S,E,N,W,nx,ny,tag) and weld shared nodes.

    Returns (verts n×2, tris m×3, tag_per_tri m).  Welding is by coordinate
    rounding (weld_tol) — block boundaries are built from the SAME landmark
    curves, so shared edges coincide exactly by construction.
    """
    all_v: List[np.ndarray] = []; all_t: List[np.ndarray] = []; all_tag: List[np.ndarray] = []
    off = 0
    for blk in blocks:
        if len(blk) == 4 and isinstance(blk[0], str) and blk[0] == "premeshed":
            _, v, t, g = blk                     # tensor-meshed unit (rotor)
            all_v.append(v); all_t.append(t + off); all_tag.append(np.asarray(g, np.int16))
            off += len(v)
            continue
        (S, E, N, W, nx, ny, tag) = blk
        v, t = coons_quad(S, E, N, W, nx, ny)
        all_v.append(v); all_t.append(t + off); all_tag.append(np.full(len(t), tag, np.int16))
        off += len(v)
    V = np.concatenate(all_v); T = np.concatenate(all_t); G = np.concatenate(all_tag)
    key = np.round(V / weld_tol).astype(np.int64)
    _, first, inv = np.unique(key, axis=0, return_index=True, return_inverse=True)
    V2 = V[np.sort(first)]
    # map unique-order → sorted-first order
    order = np.argsort(first)
    rank = np.empty_like(order); rank[order] = np.arange(len(order))
    T2 = rank[inv][T]
    # drop degenerate tris (welded corners can collapse a sliver quad edge)
    p0, p1, p2 = V2[T2[:, 0]], V2[T2[:, 1]], V2[T2[:, 2]]
    area2 = (p1[:, 0] - p0[:, 0]) * (p2[:, 1] - p0[:, 1]) - \
            (p1[:, 1] - p0[:, 1]) * (p2[:, 0] - p0[:, 0])
    good = np.abs(area2) > 1e-12
    return V2, T2[good], G[good]
