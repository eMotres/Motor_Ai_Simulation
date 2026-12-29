"""Explain why a node-exact sixth image fails the native field equation."""

import math

import numpy as np
from scipy import sparse


def image_failure(*, frame, sixth, source_frame, maps, sign, doflocs,
                  element_dofs, nst, n_sectors, nu_base, tags, sat_curves,
                  rhs_reference, pm_reference, operator_reference,
                  rhs_current, pm_current, operator_current,
                  projection, free, source_projection, source_free,
                  residual, allowed, constraint,
                  stator_angle, rotor_angle, p2=None,
                  reference_field=None, current_field=None,
                  source_residual=None, magnet_br_state=None,
                  magnetization_xy=None):
    """Return source, operator and element covariance diagnostics.

    Raw assembled rows are compared away from sector cuts.  Reduced dual rows
    are compared only when the projected field image is a signed permutation.
    Field acceptance always uses the native nonlinear residual in the caller.
    """
    columns = np.arange(len(rhs_current))
    weights = np.ones(len(rhs_current))
    def transform(vector):
        out = np.asarray(vector, float).copy()
        for ids, shifts in maps:
            source, fold_sign = shifts[sixth - 1]
            columns[ids] = ids[source]
            weights[ids] = sign ** sixth * fold_sign
            out[ids] = weights[ids] * vector[columns[ids]]
        return out

    xy = np.asarray(doflocs, float)
    sector = 2.0 * math.pi / int(n_sectors)
    phi = np.mod(np.arctan2(xy[1], xy[0]), sector)
    geometric_interior = (np.ones(xy.shape[1], dtype=bool) if int(n_sectors) == 1
                          else np.minimum(phi, sector - phi) > 1e-5)
    # A target row whose source is a seam row is also excluded: assembly
    # splits that row between sector copies even when interior target is exact.
    transform(np.asarray(rhs_reference, float))
    interior = geometric_interior & geometric_interior[columns]
    edofs = np.asarray(element_dofs, int)
    tag_array = np.asarray(tags, int)
    nu_array = np.asarray(nu_base, float)
    groups = (("stator", slice(0, nst)),
              ("rotor", slice(nst, edofs.shape[1])))
    out = {
        "frame": int(frame), "source_frame": int(source_frame),
        "sixth": int(sixth), "sign": float(sign ** sixth),
        "stator_angle_deg": math.degrees(stator_angle * sixth),
        "rotor_angle_deg": math.degrees(rotor_angle * sixth),
        "nonlinear_residual": float(residual), "allowed": float(allowed),
        "band_constraint": float(constraint),
    }
    if source_residual is not None:
        out["source_nonlinear_residual"] = float(source_residual)
    if magnet_br_state is not None:
        out["magnet_br_state"] = dict(magnet_br_state)

    # U maps source-frame full fields to target-frame full fields.  On the
    # constraint spaces the same image must be a signed permutation G; only
    # then does G also map reduced *dual* loads and operator actions.
    image_basis = source_projection[columns, :].multiply(weights[:, None]).tocsr()
    counts = np.asarray(projection.multiply(projection).sum(axis=0)).ravel()
    inverse_counts = sparse.diags(1.0 / np.maximum(counts, 1.0))
    reduced_map = (inverse_counts @ projection.T @ image_basis).tocsr()
    reduced_map = reduced_map[free, :][:, source_free].tocsr()
    reduced_map.eliminate_zeros()
    row_nnz = np.diff(reduced_map.indptr)
    col_nnz = np.diff(reduced_map.tocsc().indptr)
    signed_permutation = bool(
        reduced_map.shape[0] == reduced_map.shape[1]
        and np.all(row_nnz == 1) and np.all(col_nnz == 1)
        and np.allclose(np.abs(reduced_map.data), 1.0, rtol=0.0, atol=1e-10))
    defect = (image_basis[:, source_free]
              - projection[:, free] @ reduced_map).tocsr()
    defect.eliminate_zeros()
    max_defect = float(np.max(np.abs(defect.data))) if defect.nnz else 0.0
    signed_permutation &= max_defect <= 1e-10
    out["reduced_image_signed_permutation"] = signed_permutation
    out["reduced_image_max_constraint_defect"] = max_defect

    def compare(name, reference, current):
        target = np.asarray(current, float)
        mapped = transform(np.asarray(reference, float))
        delta = target - mapped
        out[name + "_interior"] = float(np.linalg.norm(delta[interior]) /
                                        max(np.linalg.norm(target[interior]), 1e-30))
        # A raw nodal dual vector is not covariant at welded seam rows;
        # its projected comparison would be misleading, so report only rows
        # where both source and target are true mesh interiors.
        out[name + "_interior_rows"] = int(np.count_nonzero(interior))
        if signed_permutation:
            source_dual = np.asarray(source_projection.T @ reference).ravel()[source_free]
            target_dual = np.asarray(projection.T @ target).ravel()[free]
            reduced_delta = target_dual - reduced_map @ source_dual
            out[name + "_reduced"] = float(np.linalg.norm(reduced_delta) /
                                           max(np.linalg.norm(target_dual), 1e-30))
        for label, region in groups:
            ids = np.unique(edofs[:, region].ravel())
            ids = ids[interior[ids]]
            out[name + "_" + label] = float(np.linalg.norm(delta[ids]) /
                                            max(np.linalg.norm(target[ids]), 1e-30))
        if np.any(interior):
            worst = int(np.argmax(np.where(interior, np.abs(delta), -1.0)))
            out[name + "_worst_dof"] = worst
            out[name + "_worst_xy_m"] = [float(xy[0, worst]), float(xy[1, worst])]
            out[name + "_worst_abs"] = float(abs(delta[worst]))
            out[name + "_worst_tags"] = sorted(set(int(tag_array[e]) for e in
                np.where(np.any(edofs == worst, axis=0))[0]))

    compare("rhs", rhs_reference, rhs_current)
    compare("pm_rhs", pm_reference, pm_current)
    compare("coil_rhs", np.asarray(rhs_reference) - pm_reference,
            np.asarray(rhs_current) - pm_current)
    compare("operator", operator_reference, operator_current)
    if magnetization_xy is not None and out.get("pm_rhs_worst_dof") is not None:
        mx, my = (np.asarray(component, float) for component in magnetization_xy)
        lookup = {tuple(sorted(edofs[:, e])): e for e in range(edofs.shape[1])}
        incident = np.flatnonzero(np.any(
            edofs == int(out["pm_rhs_worst_dof"]), axis=0))
        out["pm_rhs_worst_star_magnetization"] = [dict(
            element=int(e), tag=int(tag_array[e]),
            target_xy_Apm=[float(mx[e]), float(my[e])],
            mapped_source_element=(None if (j := lookup.get(tuple(sorted(
                columns[edofs[:, e]])))) is None else int(j)),
            mapped_source_xy_Apm=(None if j is None else
                                   [float(mx[j]), float(my[j])]),
        ) for e in incident[:24]]
    if p2 is not None and reference_field is not None and current_field is not None:
        origin = np.flatnonzero(np.hypot(xy[0], xy[1]) <= 1e-12)
        free_set = set(int(c) for c in np.asarray(free, int))
        out["origin_dofs"] = [{
            "dof": int(node),
            "source_dof": int(columns[node]),
            "reference_field": float(reference_field[columns[node]]),
            "current_field": float(current_field[node]),
            "projection_columns": [int(col) for col in
                                   projection.getrow(int(node)).indices],
            "free_projection_columns": [int(col) for col in
                                        projection.getrow(int(node)).indices
                                        if int(col) in free_set],
        } for node in origin]
        # K_const contains every nonsaturable element.  Subtracting its action
        # from Kpw(A)@A leaves precisely the pointwise B-H contribution; the
        # element-mean nu used by Picard and loss reporting is irrelevant here.
        constant_reference = np.asarray(p2.K_const @ reference_field).ravel()
        constant_current = np.asarray(p2.K_const @ current_field).ravel()
        compare("operator_constant", constant_reference, constant_current)
        # Linear commutator on the same assembled operator.  Isolating source
        # values on the unpaired cut DOFs measures their contribution to the
        # *raw interior covariance defect*, not a corrected field residual.
        # Every reported norm uses the full target constant action as scale.
        cut_dofs = set(int(node) for node in origin)
        first_mid = []
        mesh = getattr(getattr(p2, "basis", None), "mesh", None)
        if mesh is not None and int(n_sectors) > 1:
            vertices = np.asarray(mesh.p, float)
            facets = np.asarray(mesh.facets, int)
            f_dofs = np.asarray(p2.basis.facet_dofs[0], int)
            origin_vertices = set(int(v) for v in np.flatnonzero(
                np.hypot(vertices[0], vertices[1]) <= 1e-12))
            for facet in range(facets.shape[1]):
                va, vb = (int(v) for v in facets[:, facet])
                if (va in origin_vertices) == (vb in origin_vertices):
                    continue
                outer = vb if va in origin_vertices else va
                angle = math.atan2(vertices[1, outer], vertices[0, outer])
                angle = angle % (2.0 * math.pi)
                if min(abs(angle), abs(angle - sector),
                       abs(angle - 2.0 * math.pi)) <= 1e-8:
                    first_mid.append(int(f_dofs[facet]))
            cut_dofs.update(first_mid)
        out["first_cut_edge_midpoint_dofs"] = sorted(set(first_mid))
        out["first_cut_edge_midpoints"] = [{
            "dof": int(node),
            "xy_m": [float(xy[0, node]), float(xy[1, node])],
            "source_dof": int(columns[node]),
            "source_field": float(reference_field[columns[node]]),
            "current_field": float(current_field[node]),
            "projection_columns": [int(col) for col in
                                   projection.getrow(int(node)).indices],
            "free_projection_columns": [int(col) for col in
                                        projection.getrow(int(node)).indices
                                        if int(col) in free_set],
        } for node in sorted(set(first_mid))[:8]]
        out["unpaired_cut_source_dofs"] = sorted(cut_dofs)
        scale = max(float(np.linalg.norm(constant_current[interior])), 1e-30)
        full_defect = constant_current - transform(constant_reference)
        isolated = np.zeros_like(reference_field, dtype=float)
        if cut_dofs:
            isolated[list(cut_dofs)] = np.asarray(reference_field)[list(cut_dofs)]
        contribution = (np.asarray(p2.K_const @ transform(isolated)).ravel()
                        - transform(np.asarray(p2.K_const @ isolated).ravel()))
        out["constant_commutator_interior"] = float(
            np.linalg.norm(full_defect[interior]) / scale)
        out["constant_unpaired_cut_contribution_interior"] = float(
            np.linalg.norm(contribution[interior]) / scale)
        out["constant_after_unpaired_cut_removal_interior"] = float(
            np.linalg.norm((full_defect - contribution)[interior]) / scale)
        out["constant_commutator_scope"] = (
            "raw interior covariance; common full constant-action denominator; "
            "not native projected field residual")
        compare("operator_nonlinear",
                np.asarray(operator_reference) - constant_reference,
                np.asarray(operator_current) - constant_current)

    # This is the native failed residual, split by the actual moving-band
    # projection.  Unlike the raw covariance probes above it is authoritative.
    physical = np.asarray(operator_current) - np.asarray(rhs_current)
    reduced = np.asarray(projection.T @ physical).ravel()[free]
    denominator = max(np.linalg.norm(np.asarray(projection.T @ rhs_current).ravel()[free]),
                      1e-30)
    seam_dofs = np.flatnonzero(~geometric_interior)
    seam_columns = np.asarray(projection[seam_dofs, :].getnnz(axis=0)).ravel() > 0
    seam_free = seam_columns[free]
    out["native_residual_seam"] = float(np.linalg.norm(reduced[seam_free]) / denominator)
    out["native_residual_bulk"] = float(np.linalg.norm(reduced[~seam_free]) / denominator)

    for (label, region), (ids, shifts) in zip(groups, maps):
        # A P2 node map need not preserve its six-node triangles or materials.
        # Match complete element DOF sets, independent of local orientation.
        source, _ = shifts[sixth - 1]
        elements = edofs[:, region]
        lookup = {tuple(sorted(elements[:, i])): i
                  for i in range(elements.shape[1])}
        missing = 0
        changed_nu = 0
        changed_tag = 0
        changed_bh = 0
        skipped_seam = 0
        seam_unmapped = 0
        tested = 0
        curves = sat_curves[0 if label == "stator" else 1]
        for i in range(elements.shape[1]):
            positions = np.searchsorted(ids, elements[:, i])
            mapped = ids[source[positions]]
            if not (np.all(geometric_interior[elements[:, i]])
                    and np.all(geometric_interior[mapped])):
                skipped_seam += 1
                if tuple(sorted(mapped)) not in lookup:
                    seam_unmapped += 1
                continue
            tested += 1
            j = lookup.get(tuple(sorted(mapped)))
            if j is None:
                missing += 1
                continue
            offset = 0 if label == "stator" else nst
            if not np.isclose(nu_array[offset + i], nu_array[offset + j],
                              rtol=1e-12, atol=0.0):
                changed_nu += 1
            if tag_array[offset + i] != tag_array[offset + j]:
                changed_tag += 1
            if curves.get(int(tag_array[offset + i])) != curves.get(int(tag_array[offset + j])):
                changed_bh += 1
        out[label + "_elements"] = int(elements.shape[1])
        out[label + "_tested_elements"] = int(tested)
        out[label + "_seam_skipped_elements"] = int(skipped_seam)
        out[label + "_seam_unmapped_elements"] = int(seam_unmapped)
        out[label + "_unmapped_elements"] = int(missing)
        out[label + "_changed_base_nu"] = int(changed_nu)
        out[label + "_changed_bh_curve"] = int(changed_bh)
        out[label + "_changed_tag"] = int(changed_tag)

    if p2 is not None and reference_field is not None and current_field is not None:
        # Include the seam triangles excluded by the global covariance probe.
        # The worst interior row may have a cut triangle in its element star.
        worst = out.get("operator_worst_dof")
        if worst is not None:
            incident = np.flatnonzero(np.any(edofs == worst, axis=0))
            out["operator_worst_star_total"] = int(len(incident))
            limit = 24
            out["operator_worst_star_truncated"] = max(0, int(len(incident)) - limit)
            area = np.asarray(p2.basis.dx).sum(axis=1)
            # Kpw's info is (group, global element ids, curve, gradA,
            # |B|, pointwise nu).  It uses the same quadrature for both fields.
            _, reference_info = p2.Kpw(np.asarray(reference_field))
            _, current_info = p2.Kpw(np.asarray(current_field))
            pointwise = {}
            for ref, cur in zip(reference_info, current_info):
                element_ids = np.asarray(ref[1], int)
                for position, element in enumerate(element_ids):
                    pointwise[int(element)] = (
                        np.asarray(ref[5][position], float),
                        np.asarray(cur[5][position], float))
            lookup = {tuple(sorted(edofs[:, e])): e
                      for e in range(edofs.shape[1])}
            star = []
            for element in incident[:limit]:
                nodes = edofs[:, element]
                mapped = columns[nodes]
                matched = lookup.get(tuple(sorted(mapped)))
                _, cur_nu = pointwise.get(int(element), (None, None))
                paired_nu = pointwise.get(matched, (None, None))[0]
                row = {
                    "element": int(element), "tag": int(tag_array[element]),
                    "base_nu": float(nu_array[element]),
                    "area_m2": float(area[element]),
                    "seam_touching": bool(not np.all(geometric_interior[nodes])),
                    "dofs": [int(n) for n in nodes],
                    "dof_xy_m": [[float(xy[0, n]), float(xy[1, n])]
                                 for n in nodes],
                    "dof_field": [float(current_field[n]) for n in nodes],
                    "vertices_xy_m": [[float(xy[0, n]), float(xy[1, n])]
                                      for n in nodes[:3]],
                    "mapped_dofs": [int(n) for n in mapped],
                    "mapped_dof_xy_m": [[float(xy[0, n]), float(xy[1, n])]
                                        for n in mapped],
                    "mapped_source_field": [float(reference_field[n])
                                            for n in mapped],
                    "mapped_signs": [float(s) for s in weights[nodes]],
                    "source_element": None if matched is None else int(matched),
                    "source_area_m2": None if matched is None else float(area[matched]),
                    "source_vertices_xy_m": (None if matched is None else
                        [[float(xy[0, n]), float(xy[1, n])]
                         for n in edofs[:3, matched]]),
                    "source_tag": None if matched is None else int(tag_array[matched]),
                    "source_base_nu": None if matched is None else float(nu_array[matched]),
                    "pointwise_nu_target": None if cur_nu is None else [float(v) for v in cur_nu],
                    "pointwise_nu_source": None if paired_nu is None else [float(v) for v in paired_nu],
                }
                star.append(row)
            out["operator_worst_star"] = star
    return out
