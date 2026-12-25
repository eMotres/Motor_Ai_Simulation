# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""STEP solids of the gears of a gearbox: one file per different gear, plus the table that says how to place them.

The tooth form is the assembly's own (``outline.build_chain_assembly``), so a file and the 3-D view never differ.  The outline points are
turned back into curves: tip and root circles become arcs, every flank one spline through exact involute points, every root fillet one spline.

Each gear is written in its OWN frame: axis = Z, tooth 0 centred on +X, z from 0 to the face width.  ``GearFile.placements`` gives, for each
installed gear, the centre and the rotation about its own axis that make the teeth mesh.  A copy of a planet turned about the sun without its
own rotation does NOT mesh, so the table is part of the result.

A sun or planet gets a plain bore through its whole width when its own ``bore_diameter_mm`` says so; a sun on the
unit's ``through_bore_mm`` gets the larger of the two, and a bore that does not pass inside the root circle is refused.
Not modelled: bearing shoulders, hubs, keys, tip chamfers, profile and lead modifications.  The root fillet of an internal
ring is the approximation the outline states in ``root_fillet_model``.
"""
from __future__ import annotations

import csv
import io
import math
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .common import inv
from .outline import GearOutline, GearPlacement, build_chain_assembly

Point = Tuple[float, float]
POINTS_PER_FLANK = 16                     # points of one flank spline; the spline stays within 0.1 um of the involute (test_gears_step_export)
POINTS_PER_FILLET = 12
_ON_CIRCLE = 1e-6                         # mm
_SAME = 1e-7                              # mm


@dataclass
class GearFile:
    """One gear solid and the places it is installed at."""
    part: str                             # "S1_sun"
    stage: int                            # 1-based
    role: str
    outline: GearOutline
    x: float
    tooth_thickness_allowance_mm: float
    alpha_n_deg: float
    accuracy_grade: Optional[int]
    ring_outer_diameter_mm: Optional[float]
    bore_mm: Optional[float]
    placements: List[Dict[str, float]]


def _involute_half_angle(o: GearOutline, r: float) -> float:
    """Half tooth angle [rad] of the exact involute at radius ``r`` (r >= base radius)."""
    a_ref = math.acos(o.d_b_mm / o.d_mm)
    a = math.acos(min(1.0, 0.5 * o.d_b_mm / r))
    sign = 1.0 if o.is_internal else -1.0
    return o.s_t_pitch_mm / o.d_mm + sign * (inv(a) - inv(a_ref))


def _on_involute(o: GearOutline, p: Point) -> bool:
    r = math.hypot(*p)
    if r < 0.5 * o.d_b_mm - _ON_CIRCLE:
        return False
    pitch = 2.0 * math.pi / o.z
    ang = math.atan2(p[1], p[0])
    off = abs(ang - round(ang / pitch) * pitch)
    return abs(off - _involute_half_angle(o, r)) * r < _ON_CIRCLE


def outline_curves(o: GearOutline) -> List[Tuple[str, List[Point]]]:
    """The closed outline as ("arc" | "spline", points) pieces, end to end."""
    pts: List[Point] = []
    for p in o.outline_mm:
        if not pts or math.dist(p, pts[-1]) > _SAME:
            pts.append((float(p[0]), float(p[1])))
    if len(pts) > 1 and math.dist(pts[0], pts[-1]) <= _SAME:
        pts.pop()
    r_a, r_f = 0.5 * o.d_a_mm, 0.5 * o.d_f_mm
    n = len(pts)

    def kind(p: Point, q: Point) -> str:
        rp, rq = math.hypot(*p), math.hypot(*q)
        for name, r in (("tip", r_a), ("root", r_f)):
            if abs(rp - r) < _ON_CIRCLE and abs(rq - r) < _ON_CIRCLE:
                return name
        return "involute" if _on_involute(o, p) and _on_involute(o, q) else "fillet"

    kinds = [kind(pts[i], pts[(i + 1) % n]) for i in range(n)]
    start = next((i for i in range(n) if kinds[i] != kinds[i - 1]), 0)          # begin at a change of kind, so no piece is cut in two
    pieces: List[Tuple[str, List[Point]]] = []
    i = 0
    while i < n:
        k = kinds[(start + i) % n]
        run = [pts[(start + i) % n]]
        while i < n and kinds[(start + i) % n] == k:
            i += 1
            run.append(pts[(start + i) % n])
        pieces.append(("arc" if k in ("tip", "root") else "spline", run))
    return pieces


def _wire(cq: Any, o: GearOutline) -> Any:
    edges = []
    for kind, run in outline_curves(o):
        v = [cq.Vector(x, y, 0.0) for x, y in run]
        if len(v) == 2:
            edges.append(cq.Edge.makeLine(v[0], v[1]) if kind == "spline" else _arc(cq, run))
        elif kind == "arc":
            edges.append(_arc(cq, run))
        else:
            edges.append(cq.Edge.makeSpline(v))
    return cq.Wire.assembleEdges(edges)


def _arc(cq: Any, run: Sequence[Point]) -> Any:
    (x0, y0), (x1, y1) = run[0], run[-1]
    r = 0.5 * (math.hypot(x0, y0) + math.hypot(x1, y1))
    a0 = math.atan2(y0, x0)
    mid = a0 + 0.5 * math.remainder(math.atan2(y1, x1) - a0, 2.0 * math.pi)
    return cq.Edge.makeThreePointArc(cq.Vector(x0, y0, 0.0), cq.Vector(r * math.cos(mid), r * math.sin(mid), 0.0), cq.Vector(x1, y1, 0.0))


def gear_solid(g: GearFile) -> Any:
    """The cadquery solid of one gear in its own frame."""
    import cadquery as cq

    o = g.outline
    if g.bore_mm and not o.is_internal and g.bore_mm >= o.d_f_mm:
        raise ValueError(f"{g.part}: bore {g.bore_mm} mm must be smaller than the root diameter {o.d_f_mm:.3f} mm")
    teeth = _wire(cq, o)
    circle = lambda d: cq.Wire.makeCircle(0.5 * d, cq.Vector(0, 0, 0), cq.Vector(0, 0, 1))
    if o.is_internal:
        d_out = g.ring_outer_diameter_mm or o.outer_diameter_mm
        if not d_out or d_out <= o.d_f_mm:
            raise ValueError(f"{g.part}: ring outer diameter {d_out} mm must be larger than the root diameter {o.d_f_mm:.3f} mm")
        outer, inner = circle(d_out), [teeth]
    else:
        outer, inner = teeth, ([circle(g.bore_mm)] if g.bore_mm else [])
    if abs(o.twist_across_face_deg) > 1e-9:
        s = cq.Solid.extrudeLinearWithRotation(outer, inner, cq.Vector(0, 0, 0), cq.Vector(0, 0, o.b_mm), o.twist_across_face_deg)
    else:
        s = cq.Solid.extrudeLinear(outer, inner, cq.Vector(0, 0, o.b_mm))
    if not s.isValid():
        raise ValueError(f"{g.part}: the tooth outline does not make a valid solid")
    return s


def gear_files(stages: Sequence[Any], *, through_bore_mm: Optional[float] = None, ring_outer_diameters_mm: Optional[Sequence[Optional[float]]] = None,
               points_per_flank: int = POINTS_PER_FLANK, points_per_fillet: int = POINTS_PER_FILLET) -> List[GearFile]:
    """One ``GearFile`` per different gear, in chain order.  ``ring_outer_diameters_mm``: one value per stage, None keeps the assembly's own blank."""
    rings = list(ring_outer_diameters_mm or [])
    if rings and len(rings) != len(stages):
        raise ValueError(f"ring_outer_diameters_mm needs one value per stage ({len(stages)}), got {len(rings)}")
    asm = build_chain_assembly(stages, points_per_flank=points_per_flank, points_per_fillet=points_per_fillet, through_bore_mm=through_bore_mm)
    out: Dict[Tuple[int, str], GearFile] = {}
    for m in asm.members:
        key = (m.stage_index, m.role)
        if key not in out:
            spec = getattr(stages[m.stage_index], m.role)
            if "bore_exceeds_member" in m.flags:                                    # the 3-D view leaves it out; a file must not hide it
                raise ValueError(f"S{m.stage_index + 1}_{m.role}: through bore {through_bore_mm} mm must be smaller than the root diameter {m.outline.d_f_mm:.3f} mm")
            ring_d = (rings[m.stage_index] if rings else None) if m.outline.is_internal else None
            out[key] = GearFile(f"S{m.stage_index + 1}_{m.role}", m.stage_index + 1, m.role, m.outline, spec.x, spec.tooth_thickness_allowance_mm,
                                spec.alpha_n_deg, spec.accuracy_grade, ring_d or m.outline.outer_diameter_mm,
                                None if m.outline.is_internal else max(m.bore_mm or 0., spec.bore_diameter_mm or 0.) or None, [])
        out[key].placements.append(_placement(m, len(out[key].placements) + 1))
    return list(out.values())


def _placement(m: GearPlacement, n: int) -> Dict[str, float]:
    pitch = 360.0 / m.outline.z
    turn = m.reference_angle_deg % 360.0
    least = math.fmod(turn, pitch)
    return {"no": n, "x_mm": m.center_mm[0], "y_mm": m.center_mm[1], "z_mm": m.center_mm[2], "position_angle_deg": m.orbital_angle_ref_deg or 0.0,
            "own_rotation_deg": 0.0 if pitch - least < 1e-9 else least}      # the smallest equal turn: a gear repeats after one tooth pitch


def _name(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9.\-]+", "_", text).strip("_")


def file_name(g: GearFile, unit: str, revision: str) -> str:
    """``<Part>_<Unit>_3d_rev<R>.step`` (the owner's file naming standard)."""
    return "_".join(x for x in (_name(g.part), _name(unit), "3d", "rev" + (_name(revision) or "A")) if x) + ".step"


GEAR_COLUMNS = ("file", "part", "stage", "role", "quantity", "teeth", "module_mm", "pressure_angle_deg", "helix_angle_deg", "hand", "profile_shift_x",
                "face_width_mm", "pitch_diameter_mm", "base_diameter_mm", "tip_diameter_mm", "root_diameter_mm", "tooth_thickness_at_pitch_mm",
                "tooth_thickness_allowance_mm", "ring_outer_diameter_mm", "bore_mm", "accuracy_grade", "root_fillet", "volume_mm3")
PLACE_COLUMNS = ("file", "part", "stage", "no", "x_mm", "y_mm", "z_mm", "position_angle_deg", "own_rotation_deg")


def _csv(columns: Sequence[str], rows: Sequence[Dict[str, Any]]) -> str:
    f = io.StringIO()
    w = csv.DictWriter(f, columns, lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow({k: "" if r.get(k) is None else (f"{r[k]:.6f}".rstrip("0").rstrip(".") if isinstance(r[k], float) else r[k]) for k in columns})
    return f.getvalue()


def gear_row(g: GearFile, file: str, volume: Optional[float]) -> Dict[str, Any]:
    o = g.outline
    return dict(zip(GEAR_COLUMNS, (file, g.part, g.stage, g.role, len(g.placements), o.z, o.m_n_mm, g.alpha_n_deg, o.beta_deg, o.hand if o.beta_deg else None, g.x,
                                   o.b_mm, o.d_mm, o.d_b_mm, o.d_a_mm, o.d_f_mm, o.s_t_pitch_mm, g.tooth_thickness_allowance_mm,
                                   g.ring_outer_diameter_mm if o.is_internal else None, g.bore_mm, g.accuracy_grade, o.root_fillet_model, volume)))


README = """STEP files of the gears, revision {rev}

Every file holds one gear in its own frame: axis = Z, tooth 0 centred on +X, z from 0 to the face width.  Units: mm, degrees.
gears.csv      tooth data and diameters of each file.
placement.csv  where each installed gear goes: first turn the file about its own Z axis by own_rotation_deg (counter-clockwise seen from +Z),
               then move it to x, y, z.  Do not make the planets by a circular copy: every planet has its own rotation.
The z of the stages is the application's drawing gap, not a design dimension.
bore_mm in gears.csv is a plain hole through the whole width at its nominal size: fits and tolerances are not in the files.
Not in the files: bearing shoulders, hubs, keys, tip chamfers, profile and lead modifications.
The root fillet of an internal ring is an approximation; the maker's cutter decides the real one.
"""


def write_step_files(files: Sequence[GearFile], out_dir: Path, *, unit: str = "", revision: str = "A") -> List[Path]:
    """Write the STEP files, gears.csv, placement.csv and README.txt into ``out_dir``; returns the paths."""
    import cadquery as cq

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    paths, rows, places = [], [], []
    for g in files:
        solid = gear_solid(g)
        path = out_dir / file_name(g, unit, revision)
        cq.exporters.export(cq.Workplane().add(solid), str(path), exportType="STEP")
        paths.append(path)
        rows.append(gear_row(g, path.name, solid.Volume()))
        places += [dict(p, file=path.name, part=g.part, stage=g.stage) for p in g.placements]
    for name, text in (("gears.csv", _csv(GEAR_COLUMNS, rows)), ("placement.csv", _csv(PLACE_COLUMNS, places)),
                       ("README.txt", README.format(rev=_name(revision) or "A"))):
        (out_dir / name).write_text(text, encoding="utf-8")
        paths.append(out_dir / name)
    return paths


def zip_bytes(paths: Sequence[Path]) -> bytes:
    f = io.BytesIO()
    with zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED) as z:
        for p in paths:
            z.write(p, p.name)
    return f.getvalue()
