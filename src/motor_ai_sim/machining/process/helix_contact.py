"""First exact cutter-disk contact on a constant-radius 3-D helix.

For a fixed stock slice, a profile layer is active only while the cutter tip
Z plus its axial offset is at or below that slice. XY contact is a circular
angular interval. Intersect its first directed occurrence with the active
parameter interval; no polyline sampling or closest-approach approximation is
used to assign a contact time.
"""
from __future__ import annotations

import math
import numpy as np

from motor_ai_sim.machining.process.strategy_path import validate_primitive


def helix_contact(primitive, x_mesh, y_mesh, axial_level_mm,
                  profile_radius_mm, profile_offset_mm, flute_length_mm):
    """Return (hit, first parameter t in [0,1]) for every XY stock centre.

    This solves repeated positive or negative turns and either axial travel
    direction. A centre at the helix axis is treated without dividing by its
    zero polar radius. Out-of-contact parameters are zero and must be masked
    by the returned hit array.
    """
    validate_primitive(primitive)
    if primitive['kind'] != 'helix':
        raise ValueError('helix_contact requires a helix primitive')
    x = np.asarray(x_mesh, float)
    y = np.asarray(y_mesh, float)
    if x.shape != y.shape or not np.isfinite(x).all() or not np.isfinite(y).all():
        raise ValueError('finite equal-shape XY arrays required')
    axial = float(axial_level_mm)
    radius = float(profile_radius_mm)
    offset = float(profile_offset_mm)
    flute = float(flute_length_mm)
    if (not all(math.isfinite(v) for v in (axial, radius, offset, flute)) or
            radius < 0 or offset < 0 or flute <= 0 or offset > flute):
        raise ValueError('finite axial slice, offset, radius, and flute extent required')
    parameter = np.zeros(x.shape, float)
    no_hit = np.zeros(x.shape, bool)
    start = np.asarray(primitive['start_mm'], float)
    end = np.asarray(primitive['end_mm'], float)
    dz = end[2]-start[2]
    lower, upper = 0., 1.
    low_z, high_z = axial-flute, axial-offset
    if abs(dz) < 1e-14:
        if start[2] < low_z-1e-10 or start[2] > high_z+1e-10:
            return no_hit, parameter
    else:
        if dz > 0:
            lower = max(lower, (low_z-start[2])/dz)
            upper = min(upper, (high_z-start[2])/dz)
        else:
            lower = max(lower, (high_z-start[2])/dz)
            upper = min(upper, (low_z-start[2])/dz)
        if lower > upper+1e-12 or upper < -1e-12 or lower > 1.+1e-12:
            return no_hit, parameter
        lower = max(0., min(1., lower))
        upper = max(0., min(1., upper))
    center = np.asarray(primitive['center_xy_mm'], float)
    path_radius = math.hypot(*(start[:2]-center))
    sweep = float(primitive['sweep_rad'])
    theta0 = math.atan2(start[1]-center[1], start[0]-center[0])
    dx, dy = x-center[0], y-center[1]
    rho = np.hypot(dx, dy)
    singular = rho < 1e-14
    # At the axis every helix angle is at the same distance.
    axis_hit = singular & (path_radius <= radius+1e-10)
    parameter[axis_hit] = lower
    valid = ~singular & (np.abs(rho-path_radius) <= radius+1e-10)
    if not np.any(valid):
        return axis_hit, parameter
    q = np.clip(rho[valid], 1e-14, None)
    cosine = (q*q+path_radius*path_radius-radius*radius)/(2*q*path_radius)
    halfwidth = np.arccos(np.clip(cosine, -1., 1.))
    theta = np.arctan2(dy[valid], dx[valid])
    direction = 1. if sweep > 0 else -1.
    angle_at_lower = theta0+sweep*lower
    phase = np.mod(direction*(theta-angle_at_lower), 2*math.pi)
    inside = (phase <= halfwidth+1e-12) | (phase >= 2*math.pi-halfwidth-1e-12)
    first_sweep = np.where(inside, 0., phase-halfwidth)
    first = lower+first_sweep/abs(sweep)
    reached = first <= upper+1e-12
    valid_indices = np.flatnonzero(valid.ravel())
    hit = axis_hit.copy().ravel()
    times = parameter.ravel()
    hit[valid_indices[reached]] = True
    times[valid_indices[reached]] = np.clip(first[reached], lower, upper)
    return hit.reshape(x.shape), times.reshape(x.shape)
