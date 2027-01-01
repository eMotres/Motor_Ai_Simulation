"""Small analytic removal primitives for source-linked drill and turning paths."""
from __future__ import annotations

import math

import numpy as np


def _vector(value, label: str) -> np.ndarray:
    result = np.asarray(value, dtype=float)
    if result.shape != (3,) or not np.isfinite(result).all():
        raise ValueError(f"{label} must be a finite XYZ vector")
    return result


def _unit(value, label: str) -> np.ndarray:
    vector = _vector(value, label)
    norm = float(np.linalg.norm(vector))
    if not math.isfinite(norm) or norm <= 1e-12:
        raise ValueError(f"{label} must have non-zero length")
    return vector / norm


def _points(value) -> np.ndarray:
    points = np.asarray(value, dtype=float)
    if points.ndim < 1 or points.shape[-1] != 3 or not np.isfinite(points).all():
        raise ValueError("points must be a finite array with final dimension XYZ")
    return points


def _drill_setup(axis, tip_start_mm, tip_end_mm, diameter_mm,
                 flute_length_mm, tip_angle_deg):
    nominal_axis = _unit(axis, "drill axis")
    start = _vector(tip_start_mm, "drill tip start")
    end = _vector(tip_end_mm, "drill tip end")
    travel = end - start
    travel_length = float(np.linalg.norm(travel))
    move_axis = travel / travel_length if travel_length > 1e-12 else nominal_axis
    if abs(float(np.dot(move_axis, nominal_axis))) < 1. - 1e-6:
        raise ValueError("drill tip path must be parallel to the supplied axis")
    try:
        diameter = float(diameter_mm)
        flute = float(flute_length_mm)
        angle = float(tip_angle_deg)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("drill diameter, flute length, and tip angle must be supplied") from exc
    if not math.isfinite(diameter) or diameter <= 0:
        raise ValueError("drill diameter must be positive")
    if not math.isfinite(flute) or flute <= 0:
        raise ValueError("drill flute length must be positive")
    if not math.isfinite(angle) or not 0. < angle < 180.:
        raise ValueError("drill tip angle must be supplied in degrees between 0 and 180")
    radius = diameter / 2.
    tip_length = radius / math.tan(math.radians(angle) / 2.)
    return move_axis, start, travel_length, radius, flute, tip_length


def drill_swept_mask(points, axis, tip_start_mm, tip_end_mm,
                     diameter_mm, flute_length_mm, tip_angle_deg) -> np.ndarray:
    """Return which arbitrary world points intersect the moving drill.

    Tip positions define a straight axial sweep. The cutter consists of the
    supplied point-angle cone followed by a full-diameter flute cylinder. The
    point angle is mandatory; no library/default angle is inferred.
    """
    xyz = _points(points)
    move_axis, start, travel_length, radius, flute, tip_length = _drill_setup(
        axis, tip_start_mm, tip_end_mm, diameter_mm, flute_length_mm, tip_angle_deg)
    delta = xyz - start
    along = np.sum(delta * move_axis, axis=-1)
    radial_squared = np.maximum(0., np.sum(delta * delta, axis=-1) - along * along)
    # At travel parameter t, a point lies h=t-along behind the conical tip.
    # Since cutter radius grows monotonically from the tip to the flute body,
    # the maximum valid h over the path determines whether the point is swept.
    h_min = np.maximum(0., -along)
    h_max = np.minimum(travel_length - along, flute)
    valid = (h_max >= h_min - 1e-10) & (h_max >= 0.)
    local_radius = np.minimum(radius, np.maximum(0., h_max) * math.tan(math.radians(tip_angle_deg) / 2.))
    # Beyond the drill point's full-diameter height, the cylindrical flute
    # keeps the same radius.
    local_radius = np.where(h_max >= tip_length, radius, local_radius)
    return valid & (radial_squared <= local_radius * local_radius + 1e-12)


def drill_contact_fraction(points, axis, tip_start_mm, tip_end_mm,
                           diameter_mm, flute_length_mm, tip_angle_deg) -> np.ndarray:
    """Return first-contact fraction along the drill tip segment, NaN if untouched."""
    xyz = _points(points)
    move_axis, start, travel_length, radius, flute, tip_length = _drill_setup(
        axis, tip_start_mm, tip_end_mm, diameter_mm, flute_length_mm, tip_angle_deg)
    delta = xyz - start
    along = np.sum(delta * move_axis, axis=-1)
    radial = np.sqrt(np.maximum(0., np.sum(delta * delta, axis=-1) - along * along))
    tangent = math.tan(math.radians(tip_angle_deg) / 2.)
    required_h = np.where(radial <= radius, np.minimum(tip_length, radial / tangent), np.inf)
    start_h = -along
    initially_contacting = (start_h >= required_h - 1e-10) & (start_h <= flute + 1e-10)
    first_t = np.where(initially_contacting, 0., along + required_h)
    contact_h = first_t - along
    hit = (radial <= radius + 1e-10) & (first_t >= -1e-10) & (first_t <= travel_length + 1e-10) & (
        contact_h >= -1e-10) & (contact_h <= flute + 1e-10)
    fraction = np.full(np.shape(along), np.nan, dtype=float)
    if travel_length > 1e-12:
        fraction[hit] = np.clip(first_t[hit] / travel_length, 0., 1.)
    else:
        fraction[hit] = 0.
    return fraction


def turning_remaining_mask(points, axis, origin_mm, profile_axial_mm,
                           profile_radius_mm, allowance_mm=0., *, internal=False) -> np.ndarray:
    """Keep points inside a target's axial radial envelope plus stock allowance.

    Profile axial coordinates are millimetres measured from ``origin_mm`` along
    ``axis``. External turning removes points outside the interpolated radius.
    This does not claim holder/insert assembly clearance or model thread form.
    """
    xyz = _points(points)
    direction = _unit(axis, "turning axis")
    origin = _vector(origin_mm, "turning origin")
    axial = np.asarray(profile_axial_mm, dtype=float)
    radius = np.asarray(profile_radius_mm, dtype=float)
    if axial.ndim != 1 or radius.ndim != 1 or axial.size < 2 or radius.shape != axial.shape:
        raise ValueError("turning profile needs matching axial and radius vectors with at least two rows")
    if not np.isfinite(axial).all() or not np.isfinite(radius).all() or np.any(radius < 0):
        raise ValueError("turning profile values must be finite and radii non-negative")
    allowance = float(allowance_mm)
    if not math.isfinite(allowance) or allowance < 0:
        raise ValueError("turning allowance must be finite and non-negative")
    order = np.argsort(axial, kind="stable")
    axial, radius = axial[order], radius[order]
    unique, inverse = np.unique(axial, return_inverse=True)
    if unique.size != axial.size:
        collapsed = np.zeros(unique.size, dtype=float)
        np.maximum.at(collapsed, inverse, radius)
        axial, radius = unique, collapsed
    delta = xyz - origin
    point_axial = np.sum(delta * direction, axis=-1)
    radial_vector = delta - point_axial[..., None] * direction
    point_radius = np.linalg.norm(radial_vector, axis=-1)
    in_profile = (point_axial >= axial[0] - 1e-10) & (point_axial <= axial[-1] + 1e-10)
    if internal:
        limit = np.maximum(0., np.interp(point_axial, axial, radius)-allowance)
        return (~in_profile) | (point_radius >= limit-1e-10)
    limit = np.interp(point_axial, axial, radius) + allowance
    # This profile describes only the declared axial turning interval. Holding
    # endpoint radii outside it would silently remove material beyond the
    # target's end faces (face turning needs its own explicit path).
    limit = np.where(in_profile, limit, 0.)
    return (~in_profile) | (point_radius <= limit + 1e-10)
