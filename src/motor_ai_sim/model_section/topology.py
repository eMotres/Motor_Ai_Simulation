"""Build material interfaces from one noded planar boundary network."""
from __future__ import annotations

import math


def _parts(shape):
    if shape.geom_type == "Polygon":
        return [shape]
    if shape.geom_type == "MultiPolygon":
        return list(shape.geoms)
    raise ValueError("a section region must contain only polygons")


def _vertices(shape):
    return {tuple(p) for poly in _parts(shape)
            for ring in [poly.exterior, *poly.interiors] for p in ring.coords}


def check_rings(shape):
    """Reject invalid, open, nonfinite or repeated ring coordinates."""
    if shape.is_empty or not shape.is_valid or shape.area <= 0:
        raise ValueError("section region is empty or invalid")
    for poly in _parts(shape):
        for ring in [poly.exterior, *poly.interiors]:
            points = list(ring.coords)
            if len(points) < 4 or points[0] != points[-1]:
                raise ValueError("section ring is not closed")
            if not all(math.isfinite(v) for p in points for v in p):
                raise ValueError("section ring has a nonfinite coordinate")
            if len(set(points[:-1])) != len(points) - 1:
                raise ValueError("section ring repeats a vertex")


def shaft_from_bore(rotor, inner_disk, nominal_radius, tolerance):
    """Reuse the rotor's central bore contour as the shaft exterior."""
    from shapely.geometry import Point, Polygon
    origin = Point(0, 0)
    holes = [Polygon(ring) for poly in _parts(rotor) for ring in poly.interiors
             if Polygon(ring).contains(origin)]
    if len(holes) != 1:
        raise ValueError("model rotor needs one central bore for the nominal shaft")
    bore = holes[0]
    if any(abs(math.hypot(x, y) - nominal_radius) > tolerance
           for x, y in bore.exterior.coords):
        raise ValueError("rotor bore includes a key or differs from the nominal shaft radius")
    if inner_disk is None:
        return bore
    if not bore.covers(inner_disk):
        raise ValueError("shaft inner bore exceeds the model rotor bore")
    result = bore.difference(inner_disk)
    check_rings(result)
    return result


def check_sleeve_contact(rotor, sleeve, radius, tolerance):
    """Reject chord gaps along rotor edges that must touch the sleeve."""
    from shapely.geometry import LineString
    found = False
    for poly in _parts(rotor):
        points = list(poly.exterior.coords)
        for a, b in zip(points, points[1:]):
            if any(abs(math.hypot(*p) - radius) > tolerance for p in (a, b)):
                continue
            edge = LineString([a, b])
            if edge.length <= tolerance:
                continue
            found = True
            if edge.difference(sleeve.boundary).length > tolerance:
                raise ValueError("rotor and sleeve have independently sampled contact borders")
    if not found:
        raise ValueError("model rotor has no contact at the nominal sleeve radius")


def conform(output, scale_mm):
    """Node material and air boundaries together; reject overlaps or lost regions."""
    from shapely import set_precision, unary_union
    from shapely.geometry import Point
    from shapely.geometry.polygon import orient
    from shapely.ops import polygonize
    from shapely.strtree import STRtree

    # This precision is far below the existing chord error. One network owns
    # both sides of each material interface, including collinear subdivisions.
    grid = max(1e-10, float(scale_mm) * 1e-11)
    entries = []
    for key in ("stator", "rotor", "shaft", "sleeve", "magnets", "coils", "in_band", "out_band"):
        value = output[key]
        if value is None:
            continue
        values = value if isinstance(value, list) else [value]
        for index, item in enumerate(values):
            shape = item[0] if key == "magnets" else item
            check_rings(shape)
            precise = set_precision(shape, grid)
            check_rings(precise)
            entries.append((key, index, shape, precise))
    sources = [entry[3] for entry in entries]
    tree = STRtree(sources)
    network = unary_union([s.boundary for s in sources], grid_size=grid)
    faces = [[] for _ in entries]
    for face in polygonize(network):
        owners = tree.query(face.representative_point(), predicate="within")
        if len(owners) > 1:
            raise ValueError("section materials or air regions overlap")
        if len(owners) == 1:
            faces[int(owners[0])].append(face)
    rebuilt = []
    for (key, index, original, precise), cells in zip(entries, faces):
        shape = unary_union(cells)
        check_rings(shape)
        allowed = max(grid * original.length * 4, 1e-10)
        if original.symmetric_difference(shape).area > allowed:
            raise ValueError("common boundary construction changed a section region")
        # A consistent winding convention is safe: consumers identify holes
        # using interiors, not the signed direction of the old builder.
        if shape.geom_type == "Polygon":
            shape = orient(shape, sign=1.0)
        else:
            from shapely.geometry import MultiPolygon
            shape = MultiPolygon([orient(p, sign=1.0) for p in shape.geoms])
        rebuilt.append(shape)
    borders = [g.boundary for g in rebuilt]
    border_tree = STRtree(borders)
    vertices = [_vertices(g) for g in rebuilt]
    for i, boundary in enumerate(borders):
        for j in border_tree.query(boundary):
            j = int(j)
            if j <= i:
                continue
            common = boundary.intersection(borders[j])
            if common.length <= grid:
                continue
            left = {p for p in vertices[i] if common.distance(Point(p)) <= grid / 10}
            right = {p for p in vertices[j] if common.distance(Point(p)) <= grid / 10}
            if left != right:
                raise ValueError("shared section boundary has unmatched vertices")
    result = dict(output)
    for key in ("magnets", "coils"):
        result[key] = list(output[key])
    for (key, index, _, _), shape in zip(entries, rebuilt):
        if key == "magnets":
            result[key][index] = (shape, output[key][index][1])
        elif key == "coils":
            result[key][index] = shape
        else:
            result[key] = shape
    return result
