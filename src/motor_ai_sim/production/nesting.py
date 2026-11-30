"""Laser-cut nesting of flat parts (owner 2026-11-30): copper plates and FR4 insulation are placed on a sheet of fixed width
as densely as possible and the result goes into the order package as a ready file for the laser.

Input per group (one material + one thickness, both taken from the part fields, never guessed from a name): one DXF per shape (closed contours, one
outer contour with its holes) and the quantity of each.  Output per group: a DXF with the layers ``CUT`` (the part contours as placed) and ``SHEET``
(the sheet outline), units mm, and a PNG preview.

Geometry.  A DXF is read with ezdxf; LINE / ARC / CIRCLE / LWPOLYLINE (with bulges) / POLYLINE / SPLINE / ELLIPSE become chains of points - arcs and
splines are flattened with the chord tolerance ``CHORD_TOL`` (0.01 mm: a flattened contour is at most that far from the drawn curve); the chains
are joined at endpoints that agree within ``SNAP`` (0.001 mm) and must form closed rings: an open contour is refused with the part named.  Inside the
outer contour the holes are kept; a shape with two outer contours or an island inside a hole is refused.  The placed contours are the ORIGINAL
(flattened) contours moved by a rotation, a mirror and a translation - never the raster.

Placement.  Each shape is inflated by ``gap/2 + CHORD_TOL`` and rasterised CONSERVATIVELY (every cell the inflated shape touches is occupied: a
sub-cell raster plus a margin), the sheet is a grid of ``cell`` mm; the pieces, largest first, are put bottom-left: for every rotation (``rot_step``
degrees) and, if allowed, the mirror image, an FFT cross-correlation of the occupancy with the piece's mask gives every free position, and the one
that gives the shortest sheet (then the lowest, then the leftmost) wins.  Holes are treated as filled (nothing is nested inside a hole).  Everything
is deterministic: the same input gives the same file.

Release check.  Before a result is returned, the EXACT geometry is checked: every piece is inside the sheet with at least ``gap`` to each edge, every
two pieces are at least ``gap`` apart (shapely distance on the placed contours) and every requested piece is placed.  A result that fails is not
released (``NestError("check_failed")``).  The raster is conservative, so the check passes unless the code is wrong.

  python -m motor_ai_sim.production.nesting job.json outdir     (what the worker runs: no network, one process, low priority, a time limit)
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

ALGORITHM = "bl-fft-1"
CHORD_TOL = 0.01          # mm: arcs and splines are flattened with this chord error
SNAP = 0.001              # mm: chain endpoints closer than this are one point
MAX_DXF_BYTES = 5 * 1024 * 1024
MAX_ENTITIES = 20000
MAX_PIECES = 400
DEFAULT_WIDTH = 500.0
DEFAULT_GAP = 1.0
DXF_UNITS_TO_MM = {0: 1.0, 1: 25.4, 2: 304.8, 4: 1.0, 5: 10.0, 6: 1000.0}


class NestError(Exception):
    """A refusal with a stable ``code`` and a message that names the part when there is one; never contains file paths."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


# ── reading a DXF ────────────────────────────────────────────────────────────

def _snap_endpoints(lines: list) -> list:
    """Move every chain end that lies within ``SNAP`` of another chain end onto the cluster's mean point, so entities that meet within the snap tolerance
    meet EXACTLY (and polygonize closes the ring).  Rounding every coordinate to a ``SNAP`` grid instead does not do this: two ends 6e-5 mm apart that
    straddle a rounding boundary land on different grid points and the contour stays open (real exporter files: arcs joined to lines)."""
    from shapely.geometry import LineString
    ends = []                                                        # (line index, 0 = first / -1 = last, x, y)
    for i, ln in enumerate(lines):
        c = list(ln.coords)
        if len(c) < 2 or math.dist(c[0], c[-1]) <= SNAP:             # a ring entity closes itself
            continue
        ends.append((i, 0, c[0][0], c[0][1]))
        ends.append((i, -1, c[-1][0], c[-1][1]))
    parent = list(range(len(ends)))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a
    cells: dict = {}
    for k, (_i, _w, x, y) in enumerate(ends):
        cx, cy = int(math.floor(x / SNAP)), int(math.floor(y / SNAP))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for j in cells.get((cx + dx, cy + dy), ()):
                    if math.dist((x, y), (ends[j][2], ends[j][3])) <= SNAP:
                        parent[find(k)] = find(j)
        cells.setdefault((cx, cy), []).append(k)
    groups: dict = {}
    for k in range(len(ends)):
        groups.setdefault(find(k), []).append(k)
    coords = [list(ln.coords) for ln in lines]
    for members in groups.values():
        if len(members) < 2:
            continue
        mx = sum(ends[k][2] for k in members) / len(members)
        my = sum(ends[k][3] for k in members) / len(members)
        for k in members:
            i, w = ends[k][0], ends[k][1]
            coords[i][w] = (mx, my)
    return [LineString(c) for c in coords]


def read_shape(path: str | Path, label: str = "") -> "object":
    """The part outline of one DXF: a shapely Polygon (outer contour with holes), millimetres.  ``NestError`` for an unreadable or oversized file,
    no closed contour, an open contour, two outer contours, or an island inside a hole."""
    import ezdxf
    from ezdxf import path as dxfpath
    from shapely.geometry import LineString, Polygon
    from shapely.ops import polygonize_full, unary_union
    import shapely

    who = (" (%s)" % label) if label else ""
    p = Path(path)
    try:
        if p.stat().st_size > MAX_DXF_BYTES:
            raise NestError("dxf_too_large", "The DXF%s is larger than %d MB." % (who, MAX_DXF_BYTES // (1024 * 1024)))
        doc = ezdxf.readfile(str(p))
    except NestError:
        raise
    except Exception:                                                # noqa: BLE001 - ezdxf raises many kinds; the detail is not shown
        raise NestError("dxf_unreadable", "The DXF%s cannot be read." % who) from None
    scale = DXF_UNITS_TO_MM.get(int(doc.header.get("$INSUNITS", 0) or 0))
    if scale is None:
        raise NestError("dxf_units", "The DXF%s has units that are not millimetres, inches, centimetres, metres or feet." % who)
    entities = list(doc.modelspace().query("LINE ARC CIRCLE LWPOLYLINE POLYLINE SPLINE ELLIPSE"))
    if not entities:
        raise NestError("dxf_empty", "The DXF%s has no contour." % who)
    if len(entities) > MAX_ENTITIES:
        raise NestError("dxf_too_large", "The DXF%s has too many entities." % who)
    lines = []
    for e in entities:
        try:
            pts = [(v.x * scale, v.y * scale) for v in dxfpath.make_path(e).flattening(CHORD_TOL / max(scale, 1e-9))]
        except Exception:                                            # noqa: BLE001
            raise NestError("dxf_unreadable", "The DXF%s has an entity that cannot be read." % who) from None
        if len(pts) >= 2:
            lines.append(LineString(pts))
    if not lines:
        raise NestError("dxf_empty", "The DXF%s has no contour." % who)
    merged = unary_union(_snap_endpoints(lines))
    faces, dangles, cuts, invalid = polygonize_full(merged)
    if (dangles is not None and not dangles.is_empty) or (cuts is not None and not cuts.is_empty) or (invalid is not None and not invalid.is_empty):
        raise NestError("open_contour", "The DXF%s has an open contour: every contour must be closed." % who)
    rings = sorted((Polygon(f.exterior) for f in faces.geoms), key=lambda g: -g.area)
    if not rings:
        raise NestError("open_contour", "The DXF%s has no closed contour." % who)
    outer = rings[0]
    holes, islands = [], []
    for r in rings[1:]:
        if not outer.contains(r.representative_point()):
            raise NestError("two_outer_contours", "The DXF%s has more than one outer contour: one shape per DXF." % who)
        inside = [h for h in holes if h.contains(r.representative_point())]
        (islands if inside else holes).append(r)
    if islands:
        raise NestError("island", "The DXF%s has a contour inside a hole: not supported." % who)
    shape = Polygon(outer.exterior, [h.exterior for h in holes])
    if not shape.is_valid or shape.area <= 0:
        raise NestError("invalid_contour", "The DXF%s has a contour that crosses itself." % who)
    return shape


# ── rasters ──────────────────────────────────────────────────────────────────

def _mask(poly, cell: float, margin: float):
    """Conservative occupancy mask of ``poly`` (already translated so that its inflated bounds start at 0, 0): every cell the polygon, widened by
    ``margin`` plus the sub-cell raster error, touches.  Returns a bool array (rows = y, cols = x)."""
    import numpy as np
    from PIL import Image, ImageDraw
    sub = 3
    f = cell / sub
    fat = poly.buffer(margin + 1.5 * f, join_style=2)
    minx, miny, maxx, maxy = fat.bounds
    w = int(math.ceil((maxx - 0.0) / f)) + sub
    h = int(math.ceil((maxy - 0.0) / f)) + sub
    w += (-w) % sub
    h += (-h) % sub
    img = Image.new("1", (w, h), 0)
    d = ImageDraw.Draw(img)
    geoms = list(fat.geoms) if hasattr(fat, "geoms") else [fat]
    for g in geoms:
        d.polygon([(x / f, y / f) for x, y in g.exterior.coords], fill=1)
    a = np.asarray(img, dtype=bool)
    a = a.reshape(h // sub, sub, w // sub, sub).any(axis=(1, 3))
    return a, fat.bounds


@dataclass
class Piece:
    id: str                  # a stable id of the shape (the part)
    shape: Any               # the original polygon
    qty: int
    label: str = ""


@dataclass
class Placed:
    piece: str
    index: int
    polygon: Any
    angle: float
    mirrored: bool
    dx: float
    dy: float


@dataclass
class Nest:
    width: float
    length: float
    gap: float
    placed: list = field(default_factory=list)
    area: float = 0.0
    utilisation: float = 0.0
    seconds: float = 0.0


def _oriented(shape, angle: float, mirror: bool):
    from shapely import affinity
    g = affinity.scale(shape, xfact=-1.0, yfact=1.0, origin=(0, 0)) if mirror else shape
    return affinity.rotate(g, angle, origin=(0, 0))


def nest(pieces: list[Piece], width: float = DEFAULT_WIDTH, gap: float = DEFAULT_GAP, mirror: bool = True, rot_step: float = 15.0,
         cell: Optional[float] = None, deadline: Optional[float] = None) -> Nest:
    """Place every piece of every quantity on a sheet ``width`` mm wide; the sheet is as long as needed.  ``NestError`` when a piece is wider than
    the sheet, there are too many pieces, the time is out, or the exact check fails."""
    import numpy as np
    from scipy.signal import fftconvolve
    from shapely import affinity

    t0 = time.time()
    total = sum(p.qty for p in pieces)
    if total <= 0:
        raise NestError("nothing", "There is nothing to nest.")
    if total > MAX_PIECES:
        raise NestError("too_many", "More than %d pieces in one group." % MAX_PIECES)
    if width <= 2 * gap or gap < 0:
        raise NestError("bad_settings", "The sheet width must be larger than twice the gap.")
    cell = cell or (0.5 if total <= 60 else 1.0)
    margin = gap / 2.0 + CHORD_TOL
    x0 = int(math.ceil(gap / 2.0 / cell))
    ncols = int(math.floor((width - gap / 2.0) / cell))
    angles = [a * rot_step for a in range(int(round(360.0 / rot_step)))] if rot_step < 360 else [0.0]
    flips = (False, True) if mirror else (False,)
    # the orientations of each shape: (angle, mirrored, mask, anchor) - computed once per shape, not per piece
    orient: dict[str, list] = {}
    for p in sorted(pieces, key=lambda q: q.id):
        seen, out = set(), []
        for fl in flips:
            for ang in angles:
                g = _oriented(p.shape, ang, fl)
                key = tuple(round(c, 3) for c in g.bounds) + (round(g.area, 3),)
                m, b = _mask(affinity.translate(g, -g.bounds[0] + margin + 1.5 * cell / 3, -g.bounds[1] + margin + 1.5 * cell / 3), cell, margin)
                sig = (m.shape, hashlib.md5(np.packbits(m).tobytes()).hexdigest())
                if sig in seen:
                    continue
                seen.add(sig)
                out.append((ang, fl, m, g))
        orient[p.id] = out
    order = []
    for p in sorted(pieces, key=lambda q: (-q.shape.area, q.id)):
        order += [(p, i) for i in range(p.qty)]
    occ = np.zeros((0, ncols), dtype=np.float32)
    y0 = int(math.ceil(gap / 2.0 / cell))
    top = y0                                  # the first row a piece may use is also the lowest 'top' (nothing above yet)
    placed_cells = []
    for p, idx in order:
        if deadline is not None and time.time() > deadline:
            raise NestError("timeout", "The nesting ran out of time.")
        best = None
        for oi, (ang, fl, m, g) in enumerate(orient[p.id]):
            mh, mw = m.shape
            if mw > ncols - x0:
                continue
            rows_needed = top + mh + 1
            if occ.shape[0] < rows_needed:
                occ = np.vstack([occ, np.zeros((rows_needed - occ.shape[0], ncols), dtype=np.float32)])
            region = occ[y0:top + mh + 1, x0:]
            if region.shape[0] < mh:
                continue
            hits = fftconvolve(region, m[::-1, ::-1].astype(np.float32), mode="valid")
            ok = hits < 0.5
            if not ok.any():
                continue
            ys, xs = np.nonzero(ok)
            new_top = np.maximum(top, ys + y0 + mh)
            k = np.lexsort((xs, ys, new_top))[0]
            cand = (int(new_top[k]), int(ys[k]), int(xs[k]), oi)
            if best is None or cand < best[0]:
                best = (cand, oi, ang, fl, m, g, int(ys[k]) + y0, int(xs[k]) + x0)
        if best is None:
            raise NestError("too_wide", "A piece does not fit the sheet width of %g mm (with the gap)." % width)
        _c, oi, ang, fl, m, g, gy, gx = best
        mh, mw = m.shape
        if occ.shape[0] < gy + mh:
            occ = np.vstack([occ, np.zeros((gy + mh - occ.shape[0], ncols), dtype=np.float32)])
        occ[gy:gy + mh, gx:gx + mw] = np.maximum(occ[gy:gy + mh, gx:gx + mw], m.astype(np.float32))
        top = max(top, gy + mh)
        placed_cells.append((p, idx, ang, fl, g, gx, gy))
    placed = []
    for p, idx, ang, fl, g, gx, gy in placed_cells:
        pad = margin + 1.5 * cell / 3
        # g translated by (-minx + pad, -miny + pad) has its inflated bounds at the cell origin; then by (gx*cell, gy*cell)
        tx, ty = -g.bounds[0] + pad + gx * cell, -g.bounds[1] + pad + gy * cell
        placed.append(Placed(p.id, idx, affinity.translate(g, tx, ty), ang, fl, tx, ty))
    maxy = max(pl.polygon.bounds[3] for pl in placed)
    length = math.ceil((maxy + gap) * 1000) / 1000.0
    area = sum(pl.polygon.area for pl in placed)
    result = Nest(width=width, length=length, gap=gap, placed=placed, area=area, utilisation=area / (width * length), seconds=round(time.time() - t0, 2))
    check(result, total)
    return result


def check(result: Nest, expected: int, eps: float = 1e-6) -> None:
    """The EXACT geometry check that releases a nesting: every piece placed, inside the sheet with ``gap`` to every edge, and ``gap`` between any two
    pieces.  ``NestError("check_failed")`` otherwise."""
    from shapely import STRtree
    pls = result.placed
    if len(pls) != expected:
        raise NestError("check_failed", "Not every piece was placed (%d of %d)." % (len(pls), expected))
    g = result.gap
    for pl in pls:
        x0, y0, x1, y1 = pl.polygon.bounds
        if x0 < g - eps or y0 < g - eps or x1 > result.width - g + eps or y1 > result.length - g + eps:
            raise NestError("check_failed", "A piece is too close to the sheet edge.")
    polys = [pl.polygon for pl in pls]
    tree = STRtree(polys)
    for i, poly in enumerate(polys):
        for j in tree.query(poly.buffer(g + 1e-3)):
            if j > i and poly.distance(polys[j]) < g - eps:
                raise NestError("check_failed", "Two pieces are closer than the gap.")


# ── the files ────────────────────────────────────────────────────────────────

def write_dxf(result: Nest, path: str | Path, names: Optional[dict] = None) -> None:
    """The nesting as a DXF (R2010, mm): layer ``SHEET`` the sheet rectangle, layer ``CUT`` every placed contour (outer and holes) as a closed
    polyline - the original contour, moved by the placement."""
    import ezdxf
    doc = ezdxf.new("R2010", setup=True)
    doc.header["$INSUNITS"] = 4
    for k in ("$TDCREATE", "$TDUCREATE", "$TDUPDATE", "$TDUUPDATE"):          # the same nesting gives the same bytes (no clock, no random id in the file)
        doc.header[k] = 2461000.0
    doc.header["$FINGERPRINTGUID"] = doc.header["$VERSIONGUID"] = "{00000000-0000-0000-0000-000000000000}"
    doc.layers.add("CUT", color=1)
    doc.layers.add("SHEET", color=5)
    msp = doc.modelspace()
    msp.add_lwpolyline([(0, 0), (result.width, 0), (result.width, result.length), (0, result.length)], close=True, dxfattribs={"layer": "SHEET"})
    for pl in result.placed:
        msp.add_lwpolyline(list(pl.polygon.exterior.coords)[:-1], close=True, dxfattribs={"layer": "CUT"})
        for h in pl.polygon.interiors:
            msp.add_lwpolyline(list(h.coords)[:-1], close=True, dxfattribs={"layer": "CUT"})
    doc.saveas(str(path))
    import re                                                      # ezdxf stamps the version GUID and the write time on save: fixed, so the bytes are repeatable
    text = Path(path).read_text(encoding="utf-8")
    text = re.sub(r"(\$(?:VERSIONGUID|FINGERPRINTGUID)\r?\n\s*2\r?\n)\{[0-9A-Fa-f-]{36}\}", r"\1{00000000-0000-0000-0000-000000000000}", text)
    text = re.sub(r"(\$(?:TDUPDATE|TDUUPDATE)\r?\n\s*40\r?\n)[0-9.]+", r"\g<1>2461000.0", text)
    text = re.sub(r"(\d+\.\d+\.\d+) @ \d{4}-\d{2}-\d{2}T[\d:.]+\+\d{2}:\d{2}", r"\1 @ 2026-01-01T00:00:00+00:00", text)
    Path(path).write_text(text, encoding="utf-8")


def write_png(result: Nest, path: str | Path, title: str = "") -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import PathPatch, Rectangle
    from matplotlib.path import Path as MPath
    h = max(2.0, min(12.0, 6.0 * result.length / result.width * 1.0 + 1.0))
    fig, ax = plt.subplots(figsize=(9, h), dpi=90)
    ax.add_patch(Rectangle((0, 0), result.width, result.length, fill=False, edgecolor="#2563eb", linewidth=1.0))
    for pl in result.placed:
        rings = [list(pl.polygon.exterior.coords)] + [list(i.coords) for i in pl.polygon.interiors]
        verts, codes = [], []
        for r in rings:
            verts += r
            codes += [MPath.MOVETO] + [MPath.LINETO] * (len(r) - 2) + [MPath.CLOSEPOLY]
        ax.add_patch(PathPatch(MPath(verts, codes), facecolor="#fbbf24", edgecolor="#b45309", linewidth=0.6))
    ax.set_xlim(-10, result.width + 10)
    ax.set_ylim(-10, result.length + 10)
    ax.set_aspect("equal")
    ax.set_title("%s  %g x %.1f mm  %.1f %%" % (title, result.width, result.length, 100.0 * result.utilisation), fontsize=9)
    fig.tight_layout()
    fig.savefig(str(path))
    plt.close(fig)


def sha256_of(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def run_group(group: dict, settings: dict, outdir: Path, deadline: Optional[float] = None) -> dict:
    """One group of a job: ``{"key", "material", "thickness_mm", "parts": [{"part_id", "name", "dxf", "qty"}]}`` -> files in ``outdir`` and the
    record of the result."""
    pieces = [Piece(p["part_id"], read_shape(p["dxf"], p.get("name", "")), int(p["qty"]), p.get("name", "")) for p in group["parts"]]
    width = float(settings.get("sheet_width_mm", {}).get(group["key"], settings.get("default_width_mm", DEFAULT_WIDTH)))
    res = nest(pieces, width=width, gap=float(settings.get("gap_mm", DEFAULT_GAP)), mirror=bool(settings.get("mirror", True)),
               rot_step=float(settings.get("rot_step") or adaptive_rot_step(sum(p.qty for p in pieces))), deadline=deadline)
    stem = "".join(c if c.isalnum() or c in "-_." else "_" for c in "%s_%gmm" % (group["material"], group["thickness_mm"]))[:80] or "group"
    dxf, png = outdir / ("nesting_%s.dxf" % stem), outdir / ("nesting_%s.png" % stem)
    write_dxf(res, dxf)
    write_png(res, png, "%s %g mm" % (group["material"], group["thickness_mm"]))
    return {"key": group["key"], "material": group["material"], "thickness_mm": group["thickness_mm"], "width_mm": res.width, "length_mm": res.length,
            "gap_mm": res.gap, "utilisation": round(res.utilisation, 4), "parts": len(res.placed), "seconds": res.seconds, "chord_tol_mm": CHORD_TOL,
            "files": {"dxf": {"name": dxf.name, "sha256": sha256_of(dxf)}, "png": {"name": png.name, "sha256": sha256_of(png)}}}


def adaptive_rot_step(pieces: int) -> float:
    """The rotation step when none is set: finer for few pieces (5 degrees up to 40 pieces, 10 up to 150, else 15)."""
    return 5.0 if pieces <= 40 else (10.0 if pieces <= 150 else 15.0)


def main(argv: Optional[list[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 2:
        print("usage: python -m motor_ai_sim.production.nesting job.json outdir", file=sys.stderr)
        return 2
    job = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
    out = Path(argv[1])
    out.mkdir(parents=True, exist_ok=True)
    deadline = time.time() + float(job.get("time_limit_s", 540))
    results, failed = [], []
    for group in job["groups"]:                              # a group that cannot be nested does not stop the others
        try:
            results.append(run_group(group, job["settings"], out, deadline))
        except NestError as exc:
            failed.append({"key": group["key"], "code": exc.code, "message": str(exc), "material": group.get("material"),
                           "thickness_mm": group.get("thickness_mm")})
    doc = {"groups": results, "failed": failed, "algorithm": ALGORITHM}
    if failed and not results:
        doc["error"] = {"code": failed[0]["code"], "message": failed[0]["message"]}
    print(json.dumps(doc))
    return 3 if (failed and not results) else 0


if __name__ == "__main__":
    sys.exit(main())
