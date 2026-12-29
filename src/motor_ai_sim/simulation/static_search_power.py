"""Source-work partition for the settled static search's native loss models.

The tangent fields have units of dA/dt [V/m], not A.  They represent only
the changing imposed currents with rotor position held fixed.  Image maps
must be the same exact maps that reconstructed the accepted static fields.
"""
from __future__ import annotations

import math
import numpy as np


def native_magnet_segmentation(geometry, points_by_body, stack_length_m,
                               polygons_by_body=None):
    """Return the native magnet segmentation treatment for static search.

    ``magnet_lamination`` is an axial slice and uses the same
    Russell--Norsworthy ratio as the coupled solver.  ``magnet_lamination_tan``
    is already represented by separate CAD bodies; those bodies are insulated
    by the native assembly, so search must preserve that fact rather than
    collapsing them into one conductor.  Body widths and outlines come from
    the native mesher before the first field assembly.
    """
    geo = dict(geometry or {})
    try:
        axial = float(geo.get("magnet_lamination", 0.0) or 0.0)
        tangential = float(geo.get("magnet_lamination_tan", 0.0) or 0.0)
        stack = float(stack_length_m)
    except (TypeError, ValueError) as exc:
        raise ValueError("magnet segmentation values must be numeric") from exc
    if not all(math.isfinite(v) for v in (axial, tangential, stack)):
        raise ValueError("magnet segmentation values must be finite")
    if axial < 0.0 or tangential < 0.0 or stack <= 0.0:
        raise ValueError("magnet slices must be nonnegative and stack length positive")
    from motor_ai_sim.simulation.losses import magnet_segmentation
    factor, report = magnet_segmentation(
        geo, points_by_body, stack_length_m, polygons_by_body=polygons_by_body)
    return {
        "axial_factor": factor,
        "report": report,
        "tangential_mm": tangential,
        "tangential_insulated": tangential > 0.1,
    }


def sine_current_push_history(p2, fields, projections, free_columns,
                              image_maps, image_sign, source, angles_deg,
                              pole_pairs, electrical_hz, coil_sources,
                              linear_rtol=1e-7):
    """Eight P2 differential solves, followed by forty exact sixth images.

    Returns the 48-frame dA/dt history in the full P2 DOF ordering.  The
    caller supplies only the eight *final settled* source fields.
    """
    if not (len(fields) == len(projections) == len(free_columns)
            == len(angles_deg) == 8):
        raise ValueError("current push needs eight final settled source frames")
    if not (math.isfinite(electrical_hz) and electrical_hz > 0):
        raise ValueError("current push needs a positive electrical frequency")
    if pole_pairs <= 0 or len(image_maps) != 2:
        raise ValueError("current push needs the verified sixth-image maps")
    omega = 2.0 * math.pi * electrical_hz
    push = []
    for field, pro, free, angle in zip(fields, projections,
                                       free_columns, angles_deg):
        # A cosine current shifted by +90 electrical degrees is its derivative
        # divided by omega.  SineCurrentSource is required by the caller.
        shifted = source.currents(float(angle) + 90.0 / pole_pairs)
        rhs = omega * sum(float(shifted[ph]) * coil_sources[ph]
                          for ph in "ABC")
        K, info = p2.Kpw(field)
        tangent = p2.tangent2(info, clamp=False) if info is not None else None
        dhdb = getattr(p2, "last_dhdb_min_rel", None) if info is not None else None
        if dhdb is not None and not (math.isfinite(dhdb) and dhdb > 0.0):
            raise ValueError("current-push differential reluctivity is nonpositive")
        J = K if tangent is None else K + tangent
        reduced = (pro.T @ J @ pro).tocsr()[free][:, free].tocsc()
        b = np.asarray(pro.T @ rhs).ravel()[free]
        solution = np.asarray(p2.solve_ff(reduced, b, spd=True)).ravel()
        residual = np.linalg.norm(reduced @ solution - b) / max(np.linalg.norm(b), 1e-30)
        if not math.isfinite(residual) or residual > linear_rtol:
            raise ValueError("current-push linear residual exceeds field tolerance")
        dadt = p2.pad2(pro, free, solution)
        if not np.all(np.isfinite(dadt)):
            raise ValueError("current-push tangent solution is nonfinite")
        push.append(np.asarray(dadt, float))
    for sixth in range(1, 6):
        for at in range(8):
            image = push[at].copy()
            for ids, maps in image_maps:
                index, sign = maps[sixth - 1]
                image[ids] = (image_sign ** sixth) * sign * push[at][ids[index]]
            push.append(image)
    return np.stack(push)


def copper_terminal_series(total_x, total_y, push_x_dt, push_y_dt,
                           centroids, areas, coil_idx, sigma, d_r, d_t,
                           stack_length, sector_scale, derivative,
                           native_proximity):
    """Polarize the native resistance-limited proximity law for source work."""
    x, y = np.asarray(total_x), np.asarray(total_y)
    px, py = np.asarray(push_x_dt), np.asarray(push_y_dt)
    if x.shape != y.shape or x.shape != px.shape or x.shape != py.shape:
        raise ValueError("copper source-work histories have different shapes")
    if x.ndim != 2 or x.shape[1] != len(coil_idx):
        raise ValueError("copper source-work element ordering differs")
    if x.shape[1] == 0:
        return [0.0] * x.shape[0]
    # Native proximity first differentiates each Cartesian field history.
    # Its quadratic operator then sees rates through the identity derivative;
    # Q(a+b)-Q(a-b) over four is its exact bilinear cross term.
    dx, dy = derivative(x), derivative(y)
    plus, _ = native_proximity(dx + px, dy + py, coil_idx, centroids,
                               areas, sigma, d_r, d_t, stack_length,
                               x.shape[0], lambda value: value,
                               scale=sector_scale)
    minus, _ = native_proximity(dx - px, dy - py, coil_idx, centroids,
                                areas, sigma, d_r, d_t, stack_length,
                                x.shape[0], lambda value: value,
                                scale=sector_scale)
    work = 0.25 * (np.asarray(plus) - np.asarray(minus))
    if not np.all(np.isfinite(work)):
        raise ValueError("copper terminal work is nonfinite")
    return work.tolist()
