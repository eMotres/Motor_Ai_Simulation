"""Independent, grid-explicit material and finishing contact certificate.

This is a scratch verifier. The required mask comes from the unchanged replay
obligation; the removed mask must come from the actual primitive sweep. A
one-cell 26-neighbour allowance is reported separately from exact differences.
It never permits target or unowned stock removal.
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

import numpy as np
from scipy import ndimage as ndi

from motor_ai_sim.machining.planner.path_time import time_path
from motor_ai_sim.machining.process.path_sweep import _arc_contact, _circular_bounds


def _mask(value, name):
    array = np.asarray(value)
    if array.ndim != 3 or array.dtype != np.dtype(bool) or not array.size:
        raise ValueError(f"{name} must be a nonempty ZYX bool mask")
    return array


def _first(mask):
    found = np.argwhere(mask)
    return found[0].tolist() if len(found) else None


def _line_hit(p, xyz, radius, offset, flute, tolerance):
    start = np.asarray(p["start_mm"], float)
    delta = np.asarray(p["end_mm"], float) - start
    z = xyz[:, 2]
    if abs(delta[2]) < 1e-14:
        active = (z >= start[2] + offset - tolerance - 1e-10) & (
            z <= start[2] + flute + tolerance + 1e-10)
        lo = np.zeros(len(z))
        hi = np.ones(len(z))
    else:
        a = (z - flute - tolerance - start[2]) / delta[2]
        b = (z - offset + tolerance - start[2]) / delta[2]
        lo = np.maximum(0., np.minimum(a, b))
        hi = np.minimum(1., np.maximum(a, b))
        active = lo <= hi + 1e-12
    dxy = delta[:2]
    squared = float(dxy @ dxy)
    projection = np.zeros(len(z)) if squared <= 1e-20 else (
        (xyz[:, :2] - start[:2]) @ dxy) / squared
    t = np.clip(projection, lo, hi)
    xy = start[:2] + t[:, None] * dxy
    distance2 = np.sum((xyz[:, :2] - xy) ** 2, axis=1)
    return active & (distance2 <= (radius + tolerance) ** 2 + 1e-10)


def _helix_hit(p, xyz, radius, offset, flute, tolerance):
    """Vectorized arbitrary-Z version of helix_contact's interval proof."""
    start = np.asarray(p["start_mm"], float)
    end = np.asarray(p["end_mm"], float)
    dz = end[2] - start[2]
    z = xyz[:, 2]
    if abs(dz) < 1e-14:
        active = (z >= start[2] + offset - tolerance - 1e-10) & (
            z <= start[2] + flute + tolerance + 1e-10)
        lo = np.zeros(len(z))
        hi = np.ones(len(z))
    else:
        a = (z - flute - tolerance - start[2]) / dz
        b = (z - offset + tolerance - start[2]) / dz
        lo = np.maximum(0., np.minimum(a, b))
        hi = np.minimum(1., np.maximum(a, b))
        active = lo <= hi + 1e-12
    centre = np.asarray(p["center_xy_mm"], float)
    path_radius = float(np.linalg.norm(start[:2] - centre))
    sweep = float(p["sweep_rad"])
    theta0 = math.atan2(start[1] - centre[1], start[0] - centre[0])
    dx, dy = xyz[:, 0] - centre[0], xyz[:, 1] - centre[1]
    rho = np.hypot(dx, dy)
    cutter_radius = radius + tolerance
    singular = rho < 1e-14
    axis_hit = singular & (path_radius <= cutter_radius + 1e-10)
    valid = ~singular & (np.abs(rho - path_radius) <= cutter_radius + 1e-10)
    q = np.clip(rho, 1e-14, None)
    cosine = (q * q + path_radius * path_radius - cutter_radius * cutter_radius) / (
        2 * q * path_radius)
    halfwidth = np.arccos(np.clip(cosine, -1., 1.))
    phase = np.mod(np.sign(sweep) * (
        np.arctan2(dy, dx) - (theta0 + sweep * lo)), 2 * math.pi)
    inside = (phase <= halfwidth + 1e-12) | (
        phase >= 2 * math.pi - halfwidth - 1e-12)
    first_sweep = np.where(inside, 0., phase - halfwidth)
    first = lo + first_sweep / abs(sweep)
    return active & (axis_hit | (valid & (first <= hi + 1e-12)))


def _surface_contact(points_local, primitives, layers, flute, tolerance):
    hit = np.zeros(len(points_local), bool)
    max_radius = max(radius for radius, _ in layers) + tolerance
    for p in primitives:
        # A finishing wall/floor requires cutting contact. A plunge may clear
        # entry stock, but cannot stand in for the specified surface pass.
        if p["motion"] != "cut" or not np.any(~hit):
            continue
        start = np.asarray(p["start_mm"], float)
        end = np.asarray(p["end_mm"], float)
        bounds = (_circular_bounds(p) if p["kind"] != "line" else
                  np.stack((start[:2], end[:2])))
        unhit = np.flatnonzero(~hit)
        xyz = points_local[unhit]
        nearby = np.all((xyz[:, :2] >= bounds.min(axis=0) - max_radius - 1e-9) &
                        (xyz[:, :2] <= bounds.max(axis=0) + max_radius + 1e-9), axis=1)
        nearby &= (xyz[:, 2] >= min(start[2], end[2]) - tolerance - 1e-9)
        nearby &= (xyz[:, 2] <= max(start[2], end[2]) + flute + tolerance + 1e-9)
        candidates = unhit[nearby]
        if not len(candidates):
            continue
        xyz = points_local[candidates]
        for radius, offset in layers:
            if p["kind"] == "line":
                contact = _line_hit(p, xyz, radius, offset, flute, tolerance)
            elif p["kind"] == "arc":
                z_active = (xyz[:, 2] >= start[2] + offset - tolerance - 1e-10) & (
                    xyz[:, 2] <= start[2] + flute + tolerance + 1e-10)
                # The existing exact angular disk solver is independent of
                # query Z once finite flute reach has been checked above.
                angular, _ = _arc_contact(p, xyz[:, 0], xyz[:, 1],
                                          start[2] + offset, radius + tolerance,
                                          offset, flute)
                contact = z_active & angular
            else:
                contact = _helix_hit(p, xyz, radius, offset, flute, tolerance)
            hit[candidates[contact]] = True
            if np.all(hit[candidates]):
                break
    return hit


def certify_material(required_mask_zyx, current_stock_zyx, target_mask_zyx,
                     removed_mask_zyx, *, primitives, profile_layers,
                     flute_length_mm, pitch_mm, feed_mm_min, plunge_feed_mm_min,
                     rapid_mm_min, finishing=False, owned_geometry=None,
                     grid_frame=None, tolerance_cells=1):
    """Return exact differences, bounded one-grid differences, and witnesses.

    ``owned_geometry`` has ``points_mm`` in world coordinates and an ownership
    ``mask``; only those points are tested. Frame rows transform world to setup
    local coordinates. The tolerance enlarges contact only, not stock removal.
    """
    required = _mask(required_mask_zyx, "required_mask_zyx")
    current = _mask(current_stock_zyx, "current_stock_zyx")
    target = _mask(target_mask_zyx, "target_mask_zyx")
    removed = _mask(removed_mask_zyx, "removed_mask_zyx")
    if any(a.shape != required.shape for a in (current, target, removed)):
        raise ValueError("material masks must have equal ZYX shape")
    if isinstance(tolerance_cells, bool) or tolerance_cells not in (0, 1):
        raise ValueError("explicit boundary tolerance must be zero or one cell")
    pitch = float(pitch_mm)
    flute = float(flute_length_mm)
    if not math.isfinite(pitch) or pitch <= 0 or not math.isfinite(flute) or flute <= 0:
        raise ValueError("positive finite pitch and flute required")
    layers = tuple((float(radius), float(offset)) for radius, offset in profile_layers)
    if not layers or any(not math.isfinite(r) or not math.isfinite(o) or
                         r <= 0 or o < 0 or o > flute for r, o in layers):
        raise ValueError("finite cutter profile within flute required")
    if not isinstance(primitives, Sequence) or not primitives:
        raise ValueError("nonempty actual primitive path required")
    timing = time_path(primitives, feed_mm_min, plunge_feed_mm_min, rapid_mm_min)
    missing = required & ~removed
    extra = removed & ~required
    target_hit = removed & target
    outside = removed & ~current
    invalid_required = required & (~current | target)
    if tolerance_cells == 1 and np.any(missing):
        neighbourhood = np.ones((3, 3, 3), bool)
        # A missing cell may deviate by one lattice site only at the REQUIRED
        # boundary and only when actual removal is within that distance.
        # Using the actual boundary alone would accept isolated internal holes.
        deep_required = ndi.binary_erosion(required, structure=neighbourhood,
                                          border_value=0)
        near_removed = ndi.binary_dilation(removed, structure=neighbourhood)
        interior_missing = missing & (deep_required | ~near_removed)
    else:
        interior_missing = missing
    if tolerance_cells == 1 and np.any(extra):
        exterior_extra = extra & ~ndi.binary_dilation(required, structure=np.ones((3, 3, 3), bool))
    else:
        exterior_extra = extra
    surface_total = surface_missed = 0
    first_surface_world = None
    if finishing:
        if not isinstance(owned_geometry, Mapping) or grid_frame is None:
            raise ValueError("finishing requires owned geometry and setup frame")
        points = np.asarray(owned_geometry.get("points_mm"), float)
        ownership = np.asarray(owned_geometry.get("mask"))
        frame = np.asarray(grid_frame, float)
        if (points.ndim != 2 or points.shape[1] != 3 or not np.isfinite(points).all() or
                ownership.shape != (len(points),) or ownership.dtype != np.dtype(bool) or
                frame.shape != (3, 3) or not np.isfinite(frame).all() or
                not np.allclose(frame @ frame.T, np.eye(3), atol=1e-6)):
            raise ValueError("finite owned world points and orthonormal frame required")
        owned_world = points[ownership]
        surface_total = len(owned_world)
        if surface_total:
            hit = _surface_contact(owned_world @ frame.T, primitives, layers, flute,
                                   pitch * tolerance_cells / 2.)
            surface_missed = int(np.count_nonzero(~hit))
            if surface_missed:
                first_surface_world = owned_world[np.flatnonzero(~hit)[0]].tolist()
    result = {
        "required_cells": int(np.count_nonzero(required)),
        "removed_cells": int(np.count_nonzero(removed)),
        "missing_cells_exact": int(np.count_nonzero(missing)),
        "extra_cells_exact": int(np.count_nonzero(extra)),
        "missing_cells_beyond_boundary": int(np.count_nonzero(interior_missing)),
        "extra_cells_beyond_boundary": int(np.count_nonzero(exterior_extra)),
        "target_cells_removed": int(np.count_nonzero(target_hit)),
        "outside_current_cells_removed": int(np.count_nonzero(outside)),
        "invalid_required_cells": int(np.count_nonzero(invalid_required)),
        "owned_surface_points": surface_total,
        "owned_surface_missed": surface_missed,
        "first_missing_zyx": _first(missing),
        "first_extra_zyx": _first(extra),
        "first_target_zyx": _first(target_hit),
        "first_surface_world_xyz_mm": first_surface_world,
        "boundary_tolerance_cells_26_neighbour": tolerance_cells,
        "surface_contact_tolerance_mm": pitch * tolerance_cells / 2.,
        "path_time": timing,
    }
    result["accepted"] = bool(
        not result["invalid_required_cells"] and not result["target_cells_removed"] and
        not result["outside_current_cells_removed"] and
        not result["missing_cells_beyond_boundary"] and
        not result["extra_cells_beyond_boundary"] and
        timing["cutting_length_mm"] > 0 and timing["total_minutes"] > 0 and
        (not finishing or (surface_total > 0 and surface_missed == 0))
    )
    return result
