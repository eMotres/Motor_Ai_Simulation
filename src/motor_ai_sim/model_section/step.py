"""Export a SolidCraft model and read exact mid-stack STEP sections.

OCP and Shapely are imported only for a server run.  Every failure is a refusal.
"""
from __future__ import annotations

import hashlib
import json
import math
import subprocess
import tempfile
import time
from collections.abc import Mapping
from pathlib import Path


class StepSectionError(ValueError):
    """The model cannot supply an exact closed planar section."""


def _wire_points(wire, scale_mm, sagitta=None, period_count=1):
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.BRepTools import BRepTools_WireExplorer
    from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Line
    from OCP.TopAbs import TopAbs_REVERSED
    from OCP.TopoDS import TopoDS
    from motor_ai_sim.cadquery_geometry import _WELD_DIV, _arc_n_segments

    if not isinstance(period_count, int) or period_count < 1:
        raise StepSectionError("sampling period count must be a positive integer")
    walker = BRepTools_WireExplorer(TopoDS.Wire_s(wire))
    edges = []
    while walker.More():
        edge = walker.Current()
        curve = BRepAdaptor_Curve(TopoDS.Edge_s(edge))
        kind = curve.GetType()
        if kind not in (GeomAbs_Line, GeomAbs_Circle):
            raise StepSectionError("section contains a non-line, non-circle curve")
        u0, u1 = curve.FirstParameter(), curve.LastParameter()
        if not math.isfinite(u0) or not math.isfinite(u1):
            raise StepSectionError("section edge has unbounded parameters")
        a, b = curve.Value(u0), curve.Value(u1)
        reversed_edge = edge.Orientation() == TopAbs_REVERSED
        edges.append((curve, kind, u0, u1, (a.X(), a.Y()), (b.X(), b.Y()), reversed_edge))
        walker.Next()
    if not edges:
        raise StepSectionError("section wire has no edges")
    tol = max(1e-8, scale_mm * 1e-9)
    close = lambda a, b: math.dist(a, b) <= tol
    quantum = max(scale_mm * 1e-11, 1e-12)
    quantize = lambda x: round(x / quantum) * quantum
    initial = edges[0][5] if edges[0][6] else edges[0][4]
    points = [(quantize(initial[0]), quantize(initial[1])) if edges[0][1] == GeomAbs_Circle else initial]
    for curve, kind, u0, u1, a, b, reversed_edge in edges:
        start, end, first, terminal = (u1, u0, b, a) if reversed_edge else (u0, u1, a, b)
        if not close(points[-1], first):
            raise StepSectionError("section wire edges are unordered or disconnected")
        if kind == GeomAbs_Circle:
            circle = curve.Circle()
            normal_z = circle.Axis().Direction().Z()
            if abs(abs(normal_z) - 1) > 1e-9:
                raise StepSectionError("section circle is not in the XY plane")
            cx, cy = quantize(circle.Location().X()), quantize(circle.Location().Y())
            radius = quantize(circle.Radius())
            sweep = abs(end - start)
            if radius <= 0 or sweep > 2 * math.pi + 1e-8:
                raise StepSectionError("section circle has an invalid sweep")
            n = _arc_n_segments(radius, 2 * math.pi, scale_mm)
            n = ((n + period_count - 1) // period_count) * period_count
            direction = 1 if normal_z * (end - start) > 0 else -1
            theta0 = math.atan2(first[1] - cy, first[0] - cx)
            full = abs(sweep - 2 * math.pi) < 1e-8
            # A full circle has no meaningful exporter start vertex.  Begin
            # at the common +X station for all co-circular boundaries.
            if full and len(edges) == 1:
                points[:] = [(quantize(cx + radius), cy)]
                theta0 = 0.0
                steps = [2 * math.pi * i / n for i in range(1, n)]
                terminal = points[0]
            else:
                steps = []
                for k in range(n):
                    station = 2 * math.pi * k / n
                    delta = (direction * (station - theta0)) % (2 * math.pi)
                    # A station closer to a corner than the builder's weld tolerance would leave an edge the mesher
                    # cannot use; the corner itself stays.
                    near = max(1e-10, scale_mm / _WELD_DIV / radius)
                    if near < delta < sweep - near:
                        steps.append(delta)
                steps.sort()
            for delta in steps:
                station_index = round((theta0 + direction * delta) * n / (2 * math.pi)) % n
                theta = 2 * math.pi * station_index / n
                xy = (quantize(cx + radius * math.cos(theta)),
                      quantize(cy + radius * math.sin(theta)))
                if not close(points[-1], xy):
                    points.append(xy)
            if sagitta is not None:
                widths = [b - a for a, b in zip([0.0] + steps, steps + [sweep])]
                sagitta.append(radius * (1 - math.cos(max(widths) / 2)))
        if not close(points[-1], terminal):
            points.append((quantize(terminal[0]), quantize(terminal[1])) if kind == GeomAbs_Circle else terminal)
    if not close(points[0], points[-1]):
        raise StepSectionError("section wire is open")
    points[-1] = points[0]
    if len(points) < 4 or any(close(a, b) for a, b in zip(points, points[1:])):
        raise StepSectionError("section ring has duplicate points")
    return points


def _cut_solid(solid, z_mm, scale_mm, accuracy=None, period_count=1):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from OCP.TopAbs import TopAbs_FACE, TopAbs_WIRE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS
    from OCP.gp import gp_Dir, gp_Pln, gp_Pnt
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from shapely.geometry import Polygon
    from shapely.ops import unary_union

    extent = max(1000.0, scale_mm * 2)
    face = BRepBuilderAPI_MakeFace(gp_Pln(gp_Pnt(0, 0, z_mm), gp_Dir(0, 0, 1)),
                                  -extent, extent, -extent, extent).Face()
    common = BRepAlgoAPI_Common(solid.wrapped, face)
    common.Build()
    if not common.IsDone():
        raise StepSectionError("OCP section intersection failed")
    polys = []
    faces = TopExp_Explorer(common.Shape(), TopAbs_FACE)
    while faces.More():
        mass = GProp_GProps()
        BRepGProp.SurfaceProperties_s(TopoDS.Face_s(faces.Current()), mass)
        rings, sagittas = [], []
        wires = TopExp_Explorer(faces.Current(), TopAbs_WIRE)
        while wires.More():
            rings.append(_wire_points(TopoDS.Wire_s(wires.Current()), scale_mm, sagittas, period_count))
            wires.Next()
        if rings:
            rings.sort(key=lambda r: abs(Polygon(r).area), reverse=True)
            poly = Polygon(rings[0], rings[1:])
            if poly.is_empty or not poly.is_valid or poly.area <= 0:
                raise StepSectionError("section face has invalid ring or hole")
            polys.append(poly)
            if accuracy is not None:
                accuracy.append({"exact_area_mm2": mass.Mass(), "chord_area_mm2": poly.area,
                                 "abs_area_error_mm2": abs(mass.Mass() - poly.area),
                                 "max_chord_sagitta_mm": max(sagittas, default=0.0)})
        faces.Next()
    if not polys:
        raise StepSectionError("selected body has no mid-stack section")
    result = unary_union(polys)
    if result.is_empty or not result.is_valid:
        raise StepSectionError("joined section faces are invalid")
    return result


def _section_edges(solid, z_mm, scale_mm, accuracy=None, period_count=1):
    """Build planar polygon rings from the STEP solid's section edges."""
    import cadquery as cq
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS
    from OCP.gp import gp_Dir, gp_Pln, gp_Pnt
    from shapely.geometry import Polygon
    from shapely.ops import unary_union

    extent = max(1000.0, scale_mm * 2)
    face = BRepBuilderAPI_MakeFace(gp_Pln(gp_Pnt(0, 0, z_mm), gp_Dir(0, 0, 1)),
                                  -extent, extent, -extent, extent).Face()
    section = BRepAlgoAPI_Section(solid.wrapped, face)
    section.Build()
    if not section.IsDone():
        raise StepSectionError("OCP section edge calculation failed")
    edge_shapes = []
    explorer = TopExp_Explorer(section.Shape(), TopAbs_EDGE)
    while explorer.More():
        edge_shapes.append(cq.Edge(TopoDS.Edge_s(explorer.Current())))
        explorer.Next()
    if not edge_shapes:
        raise StepSectionError("selected body has no mid-stack section edges")
    # CadQuery combines separate connected edge chains into ordered wires.
    # A missing or open chain is refused by _wire_points below.
    wires = cq.Wire.combine([cq.Wire.assembleEdges([edge]) for edge in edge_shapes])
    rings, sagittas = [], []
    for wire in wires:
        points = _wire_points(wire.wrapped, scale_mm, sagittas, period_count)
        ring = Polygon(points)
        if ring.is_empty or not ring.is_valid or ring.area <= 0:
            raise StepSectionError("section edges form an invalid ring")
        rings.append((points, ring))
    if not rings:
        raise StepSectionError("section edges did not close into wires")
    # Immediate containment parent gives shells, holes and islands without
    # trusting wire orientation or the order in which OCP reports the edges.
    parent = []
    for i, (_, ring) in enumerate(rings):
        containers = [j for j, (_, other) in enumerate(rings)
                      if i != j and other.area > ring.area and other.contains(ring.representative_point())]
        parent.append(min(containers, key=lambda j: rings[j][1].area) if containers else None)

    def depth(index):
        count, seen = 0, set()
        while parent[index] is not None:
            index = parent[index]
            if index in seen:
                raise StepSectionError("section rings have cyclic containment")
            seen.add(index)
            count += 1
        return count

    polys = []
    for i, (points, _) in enumerate(rings):
        if depth(i) % 2:
            continue
        holes = [rings[j][0] for j in range(len(rings)) if parent[j] == i and depth(j) % 2]
        polygon = Polygon(points, holes)
        if polygon.is_empty or not polygon.is_valid or polygon.area <= 0:
            raise StepSectionError("section edges have invalid shell/hole nesting")
        polys.append(polygon)
        if accuracy is not None:
            accuracy.append({"exact_area_mm2": None, "chord_area_mm2": polygon.area,
                             "abs_area_error_mm2": None,
                             "max_chord_sagitta_mm": max(sagittas, default=0.0)})
    result = unary_union(polys)
    if result.is_empty or not result.is_valid:
        raise StepSectionError("section edge polygons are invalid")
    return result


def _select(regions, rows):
    if not isinstance(regions, Mapping) or set(regions) != {"stator", "rotor", "magnets"}:
        raise StepSectionError("spec needs stator, rotor, magnets selectors")
    selected, used = {}, set()
    for region, choices in regions.items():
        if not isinstance(choices, list) or not choices:
            raise StepSectionError("region %s has no explicit bodies" % region)
        selected[region] = []
        for choice in choices:
            if not isinstance(choice, Mapping) or not choice.get("component"):
                raise StepSectionError("each body selector must pin a component label")
            index = choice.get("solid_index")
            if index is None and isinstance(choice, Mapping) and "component" in choice:
                matches = [i + 1 for i, row in enumerate(rows) if row[2] == choice["component"]]
                if len(matches) != 1:
                    raise StepSectionError("component selector is missing or ambiguous")
                index = matches[0]
            if not isinstance(index, int) or index < 1 or index > len(rows) or index in used:
                raise StepSectionError("invalid or repeated STEP solid index: %s" % index)
            if isinstance(choice, Mapping) and choice.get("component") and rows[index - 1][2] != choice["component"]:
                raise StepSectionError("pinned body index changed component")
            used.add(index)
            selected[region].append(rows[index - 1][0])
    return selected


def section_from_step(model: str, parameters: Mapping, spec: Mapping, cli: str | None = None) -> dict:
    """Return native millimetre XY stator, rotor, magnet polygons and provenance.

    The spec pins ``solid_count``, ``regions`` and ``plane_fraction``.  The
    caller owns periodic replication and rotor rotation.
    """
    if not Path(model).is_file() or not isinstance(parameters, Mapping) or not isinstance(spec, Mapping):
        raise StepSectionError("model, parameters, and section spec are required")
    if "motor_length" not in parameters:
        raise StepSectionError("motor_length must be explicit")
    if "solid_count" not in spec or "plane_fraction" not in spec:
        raise StepSectionError("pinned solid count and plane fraction are required")
    try:
        from motor_ai_sim.cad import solidcraft as SC
        from motor_ai_sim.production.step_glb import coloured_solids
        from shapely.ops import unary_union

        params = dict(parameters)
        # A model whose rotor offset IS the pocket clearance gets it through that key; a second value would cut the link.
        if "magnet_pocket_clearance" not in params:
            params["offset_rotor"] = "0 mm"
        length = float(str(params["motor_length"]).split()[0])
        fraction = float(spec["plane_fraction"])
        scale = float(spec.get("scale_mm", 150.0))
        period_count = spec.get("sampling_period_count", 1)
        cut_method = spec.get("cut_method", "common_face")
        if length <= 0 or fraction != 0.5 or scale <= 0 or not isinstance(period_count, int) or period_count < 1:
            raise StepSectionError("invalid stack length, plane, or section scale")
        if cut_method not in ("common_face", "section_edges"):
            raise StepSectionError("unknown STEP cut method")
        raw = Path(model).read_bytes()
        begun = time.perf_counter()
        graph, doc = SC.run(model, [{"command": "parameters.graph", "params": {}},
                                   {"command": "document.inspect", "params": {"measure": True}}], params, cli)
        preflight_s = time.perf_counter() - begun
        if Path(model).read_bytes() != raw:
            raise StepSectionError("model changed during section preflight")
        if any(s.get("error") for s in doc.get("timeline", [])):
            raise StepSectionError("SolidCraft timeline contains a failed step")
        raw_known = doc.get("params", {})
        known = ({p["name"] for p in raw_known if isinstance(p, Mapping) and "name" in p}
                 if isinstance(raw_known, list) else set(raw_known))
        if not set(params).issubset(known):
            raise StepSectionError("SolidCraft has an unknown parameter")
        # A graph edge is (consumer, dependency).  Every supplied geometry key
        # must reach a model feature, including through formula parameters.
        users = {}
        for consumer, dependency in graph.get("edges", []):
            users.setdefault(dependency, []).append(consumer)
        for key in params:
            pending, visited = [key], set()
            while pending:
                current = pending.pop()
                if current in visited:
                    continue
                visited.add(current)
                pending.extend(users.get(current, []))
            if not any(str(node).startswith("Feature:") for node in visited):
                raise StepSectionError("parameter draws nothing in SolidCraft: %s" % key)
        first, more = SC.sizes(model, params)
        if Path(model).read_bytes() != raw:
            raise StepSectionError("model changed while resolving configuration")
        with tempfile.TemporaryDirectory(prefix="sc_section_") as tmp:
            source = Path(tmp, "source.json" if raw.lstrip()[:1] == b"{" else "source.sc")
            source.write_bytes(raw)
            script = None
            if first:
                script = Path(tmp, "row.json")
                script.write_text(json.dumps({"commands": first}), encoding="utf-8")
            step = Path(tmp, "active.step")
            argv = SC.command_line(cli) + ["run"] + ([str(script)] if script else []) + ["--in", str(source), "--out", str(step)] + more
            begun = time.perf_counter()
            try:
                done = subprocess.run(argv, capture_output=True, text=True, timeout=SC.DEFAULT_TIMEOUT_S)
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise StepSectionError("SolidCraft STEP export failed: %s" % exc) from None
            if done.returncode or not step.is_file() or step.stat().st_size == 0:
                raise StepSectionError("SolidCraft STEP export failed (code %s): %s" %
                                       (done.returncode, (done.stderr or "")[-600:]))
            if Path(model).read_bytes() != raw:
                raise StepSectionError("model changed during STEP export")
            export_s = time.perf_counter() - begun
            begun = time.perf_counter()
            rows = coloured_solids(str(step), always=True)
            if not rows or len(rows) != int(spec["solid_count"]):
                raise StepSectionError("STEP solid count differs from pinned spec")
            expected_hash = spec.get("step_sha256")
            if expected_hash and hashlib.sha256(step.read_bytes()).hexdigest() != expected_hash:
                raise StepSectionError("STEP hash differs from pinned spec")
            selected = _select(spec.get("regions"), rows)
            z_min = min(s.BoundingBox().zmin for s in selected["stator"])
            z_max = max(s.BoundingBox().zmax for s in selected["stator"])
            if abs((z_max - z_min) - length) > max(0.01, length * 1e-3):
                raise StepSectionError("selected stator stack length differs from motor_length")
            z_mm = (z_min + z_max) / 2
            accuracy = []
            cutter = _cut_solid if cut_method == "common_face" else _section_edges
            result = {name: unary_union([cutter(s, z_mm, scale, accuracy, period_count) for s in solids])
                      for name, solids in selected.items()}
            if any(g.is_empty or not g.is_valid for g in result.values()):
                raise StepSectionError("one or more section regions are invalid")
            magnets = result["magnets"]
            result["magnets"] = list(magnets.geoms) if hasattr(magnets, "geoms") else [magnets]
            result["provenance"] = {"source": "solidcraft-step", "plane_z_mm": z_mm,
                                    "model_sha256": hashlib.sha256(raw).hexdigest(),
                                    "solid_count": len(rows), "offset_rotor_mm": 0.0,
                                    "sampling_period_count": period_count,
                                    "cut_method": cut_method,
                                    "cut_accuracy": accuracy,
                                    "preflight_seconds": preflight_s, "export_seconds": export_s,
                                    "read_and_cut_seconds": time.perf_counter() - begun}
            if Path(model).read_bytes() != raw:
                raise StepSectionError("model changed during section extraction")
            return result
    except StepSectionError:
        raise
    except Exception as exc:
        raise StepSectionError("SolidCraft section failed: %s" % exc) from exc
