"""A STEP file as bodies and faces: names, volumes, a signature per face and the triangles for the page.

Runs in a child process only (``child.py``): the file is untrusted.  Next to the description it writes the geometry as one BREP compound
in the order of the bodies, so the mesher reads exactly these bodies and never the STEP itself.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from motor_ai_sim.structural import arrays

MAX_STEP_BYTES = 30 * 1024 * 1024
MAX_BODIES = 300
MAX_FACES = 6000
MAX_TRIANGLES = 1_500_000


class GeometryError(ValueError):
    """The file cannot be used; the text is ours and may be shown."""


def _surface(face):
    """(type, extra) of a face: a plane's normal, a cylinder's axis and radius."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Cone, GeomAbs_Cylinder, GeomAbs_Plane, GeomAbs_Sphere, GeomAbs_Torus
    from OCP.TopAbs import TopAbs_REVERSED
    s = BRepAdaptor_Surface(face)
    t = s.GetType()
    rev = face.Orientation() == TopAbs_REVERSED
    if t == GeomAbs_Plane:
        d = s.Plane().Axis().Direction()
        k = -1.0 if rev != (not s.Plane().Position().Direct()) else 1.0
        return "plane", {"normal": [k * d.X(), k * d.Y(), k * d.Z()]}
    if t in (GeomAbs_Cylinder, GeomAbs_Cone):
        c = s.Cylinder() if t == GeomAbs_Cylinder else s.Cone()
        d, p = c.Axis().Direction(), c.Axis().Location()
        out = {"axis": [d.X(), d.Y(), d.Z()], "point": [p.X(), p.Y(), p.Z()]}
        if t == GeomAbs_Cylinder:
            direct = c.Position().Direct()
            out.update(radius=c.Radius(), hole=bool(rev == direct))        # the material lies outside the cylinder
            return "cylinder", out
        out["radius"] = c.RefRadius()
        return "cone", out
    if t == GeomAbs_Sphere:
        c, p = s.Sphere(), s.Sphere().Location()
        return "sphere", {"radius": c.Radius(), "point": [p.X(), p.Y(), p.Z()]}
    if t == GeomAbs_Torus:
        return "torus", {"radius": s.Torus().MinorRadius()}
    return "other", {}


def _r(v, n=6):
    return [round(float(x), n) for x in v]


def read_step(step_path: str) -> list[tuple]:
    """``[(cadquery solid, name), ...]`` in the order of the file, placed; refuses references to other files."""
    from motor_ai_sim.production import step_glb
    if Path(step_path).stat().st_size > MAX_STEP_BYTES:
        raise GeometryError("The STEP file is larger than %d MB" % (MAX_STEP_BYTES // 1048576))
    if step_glb.step_entities(step_path, step_glb.EXTERNAL_ENTITIES):
        raise GeometryError("The STEP file refers to other files. Export it as one complete file")
    try:
        found = step_glb.coloured_solids(step_path, with_paths=True, always=True)
    except step_glb.StepConversionError as ex:
        raise GeometryError(ex.detail)
    except Exception as ex:                                  # noqa: BLE001
        raise GeometryError("The STEP file could not be read") from ex
    out, seen = [], {}
    for solid, _faces, name, path in found or []:
        # a surface without a thickness comes as a face or a shell, and its "volume" is then its area
        if solid.ShapeType() != "Solid" or not solid.isValid() and solid.Volume() == 0:
            continue
        name = name or (path[-1] if path else "") or "Body"
        seen[name] = seen.get(name, 0) + 1
        out.append((solid, name if seen[name] == 1 else "%s (%d)" % (name, seen[name])))
    return out


def describe(step_path: str, out_dir: str, bodies: list[int] | None = None) -> dict:
    """Writes ``surface.bin`` (triangles) and ``bodies.brep`` into ``out_dir`` and returns the description.  ``bodies`` keeps only
    these positions of the file (the parts of a larger model somebody picked)."""
    import cadquery as cq
    from OCP.BRepGProp import BRepGProp
    from OCP.BRepTools import BRepTools
    from OCP.GProp import GProp_GProps
    solids = read_step(step_path)
    total = len(solids)
    if bodies is not None:
        solids = [s for i, s in enumerate(solids) if i in set(bodies)]
    if not solids:
        raise GeometryError("The STEP file has no solid body. Surfaces without a thickness cannot be computed: export the part as a solid")
    if len(solids) > MAX_BODIES:
        raise GeometryError("The STEP file has %d bodies; the limit is %d. Pick the bodies that carry the load" % (len(solids), MAX_BODIES))
    n_faces = sum(len(s.Faces()) for s, _ in solids)
    if n_faces > MAX_FACES:
        raise GeometryError("The bodies have %d faces; the limit is %d" % (n_faces, MAX_FACES))
    box = cq.Compound.makeCompound([s for s, _ in solids]).BoundingBox()
    diag = max(box.DiagonalLength, 1e-3)
    tol = min(0.2, max(0.002, diag * 0.0005))
    pos, tri, tri_face, rows, brows = [], [], [], [], []
    base = 0
    for b, (solid, name) in enumerate(solids):
        area = 0.0
        first = len(rows)
        for face in solid.Faces():
            kind, extra = _surface(face.wrapped)
            g = GProp_GProps(); BRepGProp.SurfaceProperties_s(face.wrapped, g)
            c, a = g.CentreOfMass(), g.Mass()
            fb = face.BoundingBox()
            area += a
            rows.append({"id": len(rows), "body": b, "type": kind, "area": round(a, 6), "centre": _r((c.X(), c.Y(), c.Z())),
                         "box": _r((fb.xmin, fb.ymin, fb.zmin, fb.xmax, fb.ymax, fb.zmax), 4),
                         **{k: (_r(v) if isinstance(v, list) else round(v, 6) if isinstance(v, float) else v) for k, v in extra.items()}})
            verts, tris = face.tessellate(tol, 0.15)
            if verts and tris:
                pos.append(np.array([(v.x, v.y, v.z) for v in verts], dtype="<f4"))
                tri.append(np.array(tris, dtype="<u4") + base)
                tri_face.append(np.full(len(tris), len(rows) - 1, dtype="<u4"))
                base += len(verts)
            if base > 3 * MAX_TRIANGLES:
                raise GeometryError("The bodies are too detailed for the page (more than %d triangles)" % MAX_TRIANGLES)
        bb = solid.BoundingBox()
        vol = solid.Volume()
        if not vol > 0:
            raise GeometryError("The body %s has no volume" % name)
        brows.append({"id": b, "name": name, "volume": round(vol, 3), "area": round(area, 3), "faces": [first, len(rows)],
                      "centre": _r((solid.Center().x, solid.Center().y, solid.Center().z), 4),
                      "box": _r((bb.xmin, bb.ymin, bb.zmin, bb.xmax, bb.ymax, bb.zmax), 4)})
    if not pos:
        raise GeometryError("The STEP file has no solid body")
    _hole_ends(rows, pos, tri_face)
    out = Path(out_dir)
    arrays.write(out / "surface.bin", [("pos", np.concatenate(pos), "<f4"), ("tri", np.concatenate(tri), "<u4"), ("face", np.concatenate(tri_face), "<u4")])
    comp = cq.Compound.makeCompound([s for s, _ in solids])
    BRepTools.Write_s(comp.wrapped, str(out / "bodies.brep"))
    wall = 2 * sum(b["volume"] for b in brows) / max(sum(b["area"] for b in brows), 1e-9)
    return {"schema": "structural-geometry-1", "bodies": brows, "faces": rows, "bodies_in_file": total,
            "box": _r((box.xmin, box.ymin, box.zmin, box.xmax, box.ymax, box.zmax), 4), "diagonal": round(diag, 4),
            "wall": round(wall, 4), "size": suggested_size(wall, diag, sum(b["area"] for b in brows), len(rows))}


def _hole_ends(rows, pos, tri_face) -> None:
    """``ends`` of every hole: where its axis leaves the part and the flat face there, if there is one (a bolt head or a mating flange
    presses on that face)."""
    points = {int(f[0]): p for f, p in zip(tri_face, pos)}
    planes: dict = {}
    for r in rows:
        if r["type"] == "plane":
            planes.setdefault(r["body"], []).append(r)
    for r in rows:
        if not r.get("hole") or r["id"] not in points:
            continue
        a, p = np.array(r["axis"]), np.array(r["point"])
        t = (points[r["id"]] - p) @ a
        r["ends"] = []
        for v, sign in ((float(t.min()), -1.0), (float(t.max()), 1.0)):
            c = p + v * a
            best = None
            for f in planes.get(r["body"], ()):
                n = np.array(f["normal"])
                if n @ a * sign < 0.999 or abs((np.array(f["centre"]) - c) @ a) > 1e-2:
                    continue
                b = f["box"]
                if all(b[k] - 1e-2 <= c[k] <= b[k + 3] + 1e-2 for k in range(3)) and (best is None or f["area"] < best["area"]):
                    best = f
            r["ends"].append({"centre": _r(c), "normal": _r(sign * a), "plane": best["id"] if best else None})


def suggested_size(wall: float, diag: float, area: float = 0.0, faces: int = 0) -> float:
    """The element size a new set-up starts with, mm, two digits: about 60,000 points (measured: 11 for every element side on the surface
    and 165 for every face), from half the mean wall thickness to one and a half of it."""
    spare = 6e4 - 165.0 * faces
    h = min(max(math.sqrt(11.0 * area / spare), 0.5 * wall), 1.5 * wall) if area > 0 and spare > 0 else 1.5 * wall
    h = min(max(h, diag / 120), diag / 12)
    k = 10 ** (math.floor(math.log10(h)) - 1)
    return round(round(h / k) * k, 6)
