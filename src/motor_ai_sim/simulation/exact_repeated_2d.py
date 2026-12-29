"""Private, fail-closed repairs for the experimental repeated-cell P2 solve."""
from __future__ import annotations

import math


PUBLIC_CELLS = {(12, 14), (24, 20), (24, 28)}


def refuse(reason):
    from .sixth_static_2d import SixthStaticRefused
    message = "exact repeated-cell mesh: " + str(reason)
    from .fem_solver_2d import _SIXTH_STATIC_2D
    state = _SIXTH_STATIC_2D.get()
    if isinstance(state, dict):
        state["refusal"] = message
    raise SixthStaticRefused(message)


def exact_segmented_motor(base_cls):
    """Private CAD builder whose segmented pieces are exact pole copies.

    The native splitter is applied once to a validated parent pole. Its
    output is rotated, preserving its slice count, order, area and polarity.
    The normal polygon cache has no class discriminator, so this builder
    bypasses it entirely in both directions.
    """
    class ExactSegmentedMotor(base_cls):
        def get_2d_polygons(self, rotor_angle_deg=0.0):
            from motor_ai_sim.cadquery_geometry import _extended_pocket
            if _extended_pocket(self.parameters):
                refuse("exact segmented grid does not support extended rotor pockets")
            return self._get_2d_polygons_built(rotor_angle_deg)

        def _polygon_circle_count(self):
            """Use one station grid shared by slot-pair and pole rotations."""
            params = self.parameters
            slots = int(params.get("num_slots") or (
                int(params.get("num_seg") or 0) *
                int(params.get("num_slots_per_segment") or 0)))
            poles = int(params.get("num_poles") or (
                int(params.get("num_seg") or 0) *
                int(params.get("num_poles_per_segment") or 0)))
            if slots < 2 or slots % 2 or poles < 2:
                refuse("exact segmented grid needs even slots and repeated poles")
            period = math.lcm(slots // 2, poles)
            return ((256 + period - 1) // period) * period

        @staticmethod
        def _laminate_magnets(mag_polys, seg_mm, num_poles):
            from shapely.affinity import rotate

            parents = list(mag_polys)
            poles = int(num_poles)
            if len(parents) != poles or poles < 2 or poles % 2:
                refuse("segmented CAD has no even set of parent poles")
            first, sign = parents[0]
            if first is None or first.is_empty or not first.is_valid or first.area <= 0:
                refuse("segmented CAD first parent pole is invalid")
            for i, (polygon, polarity) in enumerate(parents):
                if (polygon is None or polygon.is_empty or not polygon.is_valid
                        or int(polarity) != int(sign) * (-1 if i % 2 else 1)):
                    refuse("segmented CAD parent polarity or outline is invalid")
                copy = rotate(first, 360.0 * i / poles, origin=(0, 0))
                # The unsplit rotor must already be a repeated cell. Cloning
                # a merely similar pole would otherwise change its machine.
                if (polygon.hausdorff_distance(copy) > 1e-6
                        or polygon.symmetric_difference(copy).area
                        > 1e-8 * first.area):
                    refuse("segmented CAD parent poles are not exact rotations")
            first_pieces = base_cls._laminate_magnets(
                [parents[0]], seg_mm, poles)
            if not first_pieces or any(
                    piece is None or piece.is_empty or not piece.is_valid
                    for piece, _ in first_pieces):
                refuse("native magnet splitter returned invalid pieces")
            out = []
            for i, (_parent, polarity) in enumerate(parents):
                for piece, _ in first_pieces:
                    out.append((rotate(piece, 360.0 * i / poles, origin=(0, 0)),
                                polarity))
            return out

    return ExactSegmentedMotor


def prepare_projection(native, *, centre_vertex, master_cut_vertices,
                       slave_cut_vertices, mesh_points=None,
                       mesh_facets=None, boundary_facet_mask=None,
                       n_sectors=None):
    """Complete the first radial P2 edge and anti-periodic centre BC.

    Call on a private native SlipProjection before its first build.  The
    centre is shared by the cuts and must not enter a signed self-union.
    """
    import numpy as np

    if native.full_ring:
        refuse("a radial-cut projection is required")
    master = np.asarray(master_cut_vertices, dtype=int)
    slave = np.asarray(slave_cut_vertices, dtype=int)
    if master.ndim != 1 or slave.ndim != 1 or len(master) != len(slave) or not len(master):
        refuse("cut vertex pairing is incomplete")
    centre = int(centre_vertex)
    if centre in master or centre in slave or not (0 <= centre < len(native.vdof)):
        refuse("shared centre vertex is absent or ambiguous")
    if not np.isclose(abs(float(native.bc_sign)), 1.0):
        refuse("cut sign is invalid")
    if mesh_points is None or mesh_facets is None or boundary_facet_mask is None or n_sectors is None:
        refuse("post-mesh cut coverage is unavailable")
    points = np.asarray(mesh_points, dtype=float)
    facets = np.asarray(mesh_facets, dtype=int)
    boundary = np.asarray(boundary_facet_mask, dtype=bool)
    if points.shape[0] != 2 or facets.shape[0] != 2 or len(boundary) != facets.shape[1]:
        refuse("post-mesh cut topology has invalid dimensions")
    if int(n_sectors) <= 1 or not np.all(np.isfinite(points)):
        refuse("post-mesh cut geometry is invalid")
    if np.hypot(*points[:, centre]) > 1e-12:
        refuse("the alleged shared centre is not at the mesh origin")
    span = math.tau / int(n_sectors)
    ca, sa = math.cos(span), math.sin(span)
    radius = np.hypot(points[0], points[1])
    tolerance = max(1e-12, 1e-8 * float(np.max(radius)))
    master_ray = ((np.abs(points[1]) <= tolerance)
                  & (points[0] >= -tolerance))
    slave_ray = ((np.abs(points[0] * sa - points[1] * ca) <= tolerance)
                 & (points[0] * ca + points[1] * sa >= -tolerance))
    def boundary_cut_vertices(on_ray):
        selected = boundary & np.all(on_ray[facets], axis=0)
        return set(int(v) for v in facets[:, selected].ravel())
    if boundary_cut_vertices(master_ray) != set(map(int, master)) | {centre}:
        refuse("native master cut pairing omits boundary vertices")
    if boundary_cut_vertices(slave_ray) != set(map(int, slave)) | {centre}:
        refuse("native slave cut pairing omits boundary vertices")
    for a, b in zip(master, slave):
        if abs(float(radius[a] - radius[b])) > tolerance:
            refuse("paired cut radii differ after mesh welding")
    m = np.concatenate(([centre], master))
    s = np.concatenate(([centre], slave))
    expected = []
    positions_m = {int(v): i for i, v in enumerate(m)}
    positions_s = {int(v): i for i, v in enumerate(s)}
    for (va, vb), facet in native._emap.items():
        if not boundary[facet]:
            continue
        ia, ib = positions_m.get(va), positions_m.get(vb)
        if ia is not None and ib is not None:
            sd = native.edge_dof(int(s[ia]), int(s[ib]))
            if sd is None:
                refuse("a master cut P2 edge has no matching midpoint")
            expected.append((int(sd), int(native.fdof[facet]), float(native.bc_sign)))
        ia, ib = positions_s.get(va), positions_s.get(vb)
        if ia is not None and ib is not None:
            md = native.edge_dof(int(m[ia]), int(m[ib]))
            if md is None:
                refuse("a slave cut P2 edge has no matching midpoint")
            expected.append((int(native.fdof[facet]), int(md), float(native.bc_sign)))
    first_m = native.edge_dof(centre, int(master[0]))
    first_s = native.edge_dof(centre, int(slave[0]))
    if first_m is None or first_s is None:
        refuse("the first cut P2 edge is missing")
    first = (int(first_s), int(first_m), float(native.bc_sign))
    if first not in expected:
        refuse("first radial P2 edges were not detected on both cuts")
    expected = sorted(set(expected))
    existing = set(native._cut_e)
    for pair in expected:
        if pair not in existing:
            native._cut_e.append(pair)
            existing.add(pair)
    native.n_cut_e = len(native._cut_e)
    if native.n_cut_e_unmatched:
        refuse("the native cut has unmatched P2 edges")
    centre_dof = int(native.vdof[centre])
    if float(native.bc_sign) < 0.0:
        native.D_ids = np.unique(np.append(np.asarray(native.D_ids, dtype=int), centre_dof))
    elif centre_dof in native.D_ids:
        refuse("periodic centre was unexpectedly constrained")
    native.exact_repeated_centre_dof = centre_dof
    native.exact_repeated_first_edges = first[:2]
    return native


def canonical_pm_vectors(polys, num_poles=None):
    """Signed magnet directions, retaining separate insulated CAD pieces."""
    magnets = polys.get("magnets") or []
    n = len(magnets)
    if n < 2:
        refuse("the magnet list has fewer than two bodies")
    groups = []
    for polygon, polarity in magnets:
        if polygon is None or polygon.is_empty or int(polarity) not in (-1, 1):
            refuse("a magnet piece is absent or has invalid polarity")
        if not groups or groups[-1][0] != int(polarity):
            groups.append((int(polarity), []))
        groups[-1][1].append(polygon)
    poles = len(groups)
    if poles < 2 or poles % 2 or (num_poles is not None and poles != int(num_poles)):
        refuse("magnet pieces do not form the requested even pole count")
    pieces_per_pole = len(groups[0][1])
    if any(len(pieces) != pieces_per_pole for _, pieces in groups):
        refuse("segmented magnet piece counts differ between poles")
    first, first_polarity = magnets[0]
    if first is None or first.is_empty:
        refuse("canonical magnet polygon is absent")
    if not math.isfinite(float(first.area)) or float(first.area) <= 0.0:
        refuse("canonical magnet area is invalid")
    cx, cy = float(first.centroid.x), float(first.centroid.y)
    radius = math.hypot(cx, cy)
    if not math.isfinite(radius) or radius <= 1e-9:
        refuse("canonical magnet centroid is invalid")
    out = []
    for i, (polarity, pieces) in enumerate(groups):
        if polarity != int(first_polarity) * (-1 if i % 2 else 1):
            refuse("magnet polarity does not alternate between poles")
        angle = math.tau * i / poles
        c, s = math.cos(angle), math.sin(angle)
        for j, polygon in enumerate(pieces):
            reference = groups[0][1][j]
            rx, ry = float(reference.centroid.x), float(reference.centroid.y)
            px, py = float(polygon.centroid.x), float(polygon.centroid.y)
            if not all(math.isfinite(v) for v in (px, py, float(polygon.area))):
                refuse("a magnet piece has nonfinite geometry")
            predicted_x, predicted_y = c * rx - s * ry, s * rx + c * ry
            if math.hypot(px - predicted_x, py - predicted_y) > max(0.01, 1e-3 * radius):
                refuse("magnet pieces are not ordered pole rotations")
            if abs(float(polygon.area) / float(reference.area) - 1.0) > 1e-3:
                refuse("magnet piece areas differ between poles")
            # Use the first piece's direction under exact pole rotation, as
            # the unsliced image path does for its single body per pole.
            length = math.hypot(rx, ry)
            if length <= 1e-9:
                refuse("magnet piece centroid is invalid")
            ux, uy = -ry / length, rx / length
            out.append((polarity * (c * ux - s * uy),
                        polarity * (s * ux + c * uy)))
    return tuple(out)


def audit_cell_images(element_dofs, doflocs, tags, nu_base, nst, curves,
                      *, n_sectors, stator_angle, rotor_angle):
    """Audit all P2 triangles geometrically, including duplicate cut aliases."""
    import numpy as np
    from scipy.spatial import cKDTree
    from .rotor_window import _nearest_images

    edofs = np.asarray(element_dofs, dtype=int)
    xy = np.asarray(doflocs, dtype=float)
    tags = np.asarray(tags, dtype=int)
    nu = np.asarray(nu_base, dtype=float)
    if not np.all(np.isfinite(xy)) or not np.all(np.isfinite(nu)):
        refuse("P2 image geometry or material contains nonfinite values")
    if edofs.shape[0] != 6 or edofs.shape[1] != len(tags) or len(nu) != len(tags):
        refuse("element image audit has incompatible dimensions")
    report = []
    sector = math.tau / int(n_sectors)
    for label, region, angle, curve in (
            ("stator", slice(0, nst), stator_angle, curves[0]),
            ("rotor", slice(nst, edofs.shape[1]), rotor_angle, curves[1])):
        elements = edofs[:, region]
        coords = xy[:, elements]
        centres = coords.mean(axis=1)
        tree = cKDTree(centres.T)
        scale = max(float(np.max(np.hypot(centres[0], centres[1]))), 1e-6)
        tol = max(1e-11, 1e-9 * scale)
        offset = 0 if label == "stator" else nst
        for sixth in range(1, 6):
            distance, target, folds = _nearest_images(
                centres, tree, sixth * angle, int(n_sectors))
            if (not np.all(np.isfinite(distance)) or np.any(distance > tol)
                    or len(set(map(int, target))) != elements.shape[1]):
                refuse("%s triangle centroids lack a bijective sixth-%d image" % (label, sixth))
            rotation = sixth * angle - folds * sector
            cos = np.cos(rotation)[None, :]
            sin = np.sin(rotation)[None, :]
            rotated = np.stack((cos * coords[0] - sin * coords[1],
                                sin * coords[0] + cos * coords[1]))
            for i, j in enumerate(target):
                source_six = rotated[:, :, i].T
                target_six = coords[:, :, int(j)].T
                separations = np.linalg.norm(
                    source_six[:, None, :] - target_six[None, :, :], axis=2)
                if (not np.all(np.isfinite(separations))
                        or np.max(np.min(separations, axis=0)) > tol
                        or np.max(np.min(separations, axis=1)) > tol):
                    refuse("P2 triangle geometry differs across a sixth image")
                ii, jj = offset + i, offset + int(j)
                if not np.isclose(nu[ii], nu[jj], rtol=1e-12, atol=0.0):
                    refuse("base reluctivity differs across a P2 triangle image")
                ti, tj = int(tags[ii]), int(tags[jj])
                if curve.get(ti) != curve.get(tj):
                    refuse("B-H curve differs across a P2 triangle image")
                category = lambda t: ("magnet" if 100 <= t < 200 else
                                      "coil" if t >= 200 else t)
                if category(ti) != category(tj):
                    refuse("material domain differs across a P2 triangle image")
            report.append({"sixth": sixth, "half": label,
                           "mapped_elements": int(elements.shape[1]),
                           "unmapped_elements": 0,
                           "max_centroid_error_m": float(np.max(distance))})
    return report


def audit_reduced_covariance(*, frame, sixth, maps, sign, source_projection,
                             source_free, projection, free, matrix,
                             rhs_reference, rhs_current,
                             pm_reference, pm_current):
    """Audit the full reduced constant matrix and dual sources at an image."""
    import numpy as np
    from scipy import sparse

    n = matrix.shape[0]
    columns = np.arange(n)
    weights = np.ones(n)
    for ids, shifts in maps:
        src, folded = shifts[sixth - 1]
        ids = np.asarray(ids, dtype=int)
        columns[ids] = ids[np.asarray(src, dtype=int)]
        weights[ids] = float(sign) ** sixth * np.asarray(folded, dtype=float)
    basis_image = source_projection[columns, :].multiply(weights[:, None]).tocsr()
    counts = np.asarray(projection.multiply(projection).sum(axis=0)).ravel()
    g = (sparse.diags(1.0 / np.maximum(counts, 1.0))
         @ projection.T @ basis_image).tocsr()
    g = g[np.asarray(free, int), :][:, np.asarray(source_free, int)].tocsr()
    g.eliminate_zeros()
    row_nnz = np.diff(g.indptr)
    col_nnz = np.diff(g.tocsc().indptr)
    permutation = (g.shape[0] == g.shape[1]
                   and np.all(row_nnz == 1) and np.all(col_nnz == 1)
                   and np.allclose(np.abs(g.data), 1.0, atol=1e-10, rtol=0.0))
    defect = (basis_image[:, source_free] - projection[:, free] @ g).tocsr()
    defect.eliminate_zeros()
    max_defect = float(np.max(np.abs(defect.data))) if defect.nnz else 0.0
    if not np.isfinite(max_defect) or not permutation or max_defect > 1e-10:
        refuse("reduced field image is not a signed permutation at frame %d" % frame)
    p0 = source_projection[:, source_free]
    p1 = projection[:, free]
    k0 = (p0.T @ matrix @ p0).tocsr()
    k1 = (p1.T @ matrix @ p1).tocsr()
    kd = (k1 - g @ k0 @ g.T).tocsr()
    matrix_error = float(sparse.linalg.norm(kd) / max(float(sparse.linalg.norm(k1)), 1e-30))

    def dual_error(reference, current):
        r0 = np.asarray(p0.T @ reference).ravel()
        r1 = np.asarray(p1.T @ current).ravel()
        return float(np.linalg.norm(r1 - g @ r0) / max(np.linalg.norm(r1), 1e-30))

    result = {"frame": int(frame), "signed_permutation": True,
              "max_constraint_defect": max_defect,
              "moved_dofs": int(np.count_nonzero(g.indices != np.arange(g.shape[0]))),
              "negative_dofs": int(np.count_nonzero(g.data < 0.0)),
              "operator_constant_reduced": matrix_error,
              "rhs_reduced": dual_error(rhs_reference, rhs_current),
              "pm_rhs_reduced": dual_error(pm_reference, pm_current),
              "coil_rhs_reduced": dual_error(np.asarray(rhs_reference) - pm_reference,
                                             np.asarray(rhs_current) - pm_current)}
    values = [result[k] for k in ("operator_constant_reduced", "rhs_reduced",
                                  "pm_rhs_reduced", "coil_rhs_reduced")]
    if not np.all(np.isfinite(values)) or max(values) > 1e-9:
        refuse("reduced operator/source covariance failed at frame %d" % frame)
    return result
