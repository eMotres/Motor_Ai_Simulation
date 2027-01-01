"""Boundary quadrature for a fixed checker-grid machining sweep.

This changes integration only. STEP-derived retained triangle rays resolve
target occupancy at finer sample points. A caller may query the fixed sweep at
those points; without that callback, occupancy is constant inside each coarse
cell. Triangle-mesh distance does not certify analytic STEP B-rep clearance.
"""
from __future__ import annotations

import math
import time

import numpy as np
from scipy import ndimage as ndi

from ..checker.kernel import ray_crossings


def _segment_distance_squared(points, a, b):
    edge = b - a
    length_squared = float(edge @ edge)
    if length_squared <= 1e-20:
        delta = points - a
    else:
        fraction = np.clip((points - a) @ edge / length_squared, 0., 1.)
        delta = points - (a + fraction[:, None] * edge)
    return np.einsum('ij,ij->i', delta, delta)


def _surface_shallow(points, triangles, threshold):
    """Point-to-retained-triangle distance <= threshold, with AABB pruning."""
    shallow = np.zeros(len(points), bool)
    threshold_squared = (threshold + 1e-9)**2
    for tri in triangles:
        remaining = np.flatnonzero(~shallow)
        if not len(remaining):
            break
        lo = tri.min(axis=0) - threshold - 1e-9
        hi = tri.max(axis=0) + threshold + 1e-9
        candidate = remaining[np.all((points[remaining] >= lo) & (points[remaining] <= hi), axis=1)]
        if not len(candidate):
            continue
        p = points[candidate]
        a, b, c = tri
        ab, ac = b - a, c - a
        normal = np.cross(ab, ac)
        normal_squared = float(normal @ normal)
        distance_squared = np.minimum.reduce((_segment_distance_squared(p, a, b),
                                               _segment_distance_squared(p, b, c),
                                               _segment_distance_squared(p, c, a)))
        if normal_squared > 1e-20:
            pa = p - a
            plane_ratio = (pa @ normal) / normal_squared
            projected = p - plane_ratio[:, None] * normal
            q = projected - a
            d00 = float(ab @ ab)
            d01 = float(ab @ ac)
            d11 = float(ac @ ac)
            denominator = d00*d11 - d01*d01
            if denominator > 1e-20:
                d20 = q @ ab
                d21 = q @ ac
                v = (d11*d20 - d01*d21) / denominator
                w = (d00*d21 - d01*d20) / denominator
                inside = (v >= -1e-10) & (w >= -1e-10) & (v+w <= 1.+1e-10)
                plane_distance_squared = (pa @ normal)**2 / normal_squared
                distance_squared = np.where(inside, np.minimum(distance_squared, plane_distance_squared),
                                            distance_squared)
        shallow[candidate] = distance_squared <= threshold_squared
    return shallow


def removed_target_cell_depth(initial, remaining, target, triangles, origin, pitch,
                              depth_threshold_mm, *, max_points=250_000,
                              max_seconds=5.):
    """Classify removed target cell *centres* against the retained mesh surface.

    This is the literal checker-grid cell-depth test, separate from subcell
    quadrature. A zero result does not certify continuous cutter clearance.
    """
    started = time.perf_counter()
    initial = np.asarray(initial, bool)
    remaining = np.asarray(remaining, bool)
    target = np.asarray(target, bool)
    triangles = np.asarray(triangles, float)
    origin = np.asarray(origin, float)
    pitch = float(pitch)
    threshold = float(depth_threshold_mm)
    if initial.ndim != 3 or remaining.shape != initial.shape or target.shape != initial.shape:
        raise ValueError('initial, remaining, target must share [z,y,x] shape')
    if triangles.ndim != 3 or triangles.shape[1:] != (3, 3) or origin.shape != (3,):
        raise ValueError('triangle mesh and grid origin have invalid shape')
    if not (np.isfinite(triangles).all() and np.isfinite(origin).all() and
            math.isfinite(pitch) and pitch > 0 and math.isfinite(threshold) and threshold >= 0):
        raise ValueError('finite geometry and nonnegative depth threshold required')
    indices = np.nonzero(initial & ~remaining & target)
    count = len(indices[0])
    base = {'removed_target_cells': count, 'depth_threshold_mm': threshold,
            'method': 'removed target cell centres to retained STEP-derived triangle mesh'}
    if count > max_points:
        return {**base, 'status': 'indeterminate', 'deep_target_cells': None,
                'reason': 'removed target cell point cap exceeded', 'seconds': time.perf_counter()-started}
    if time.perf_counter() - started >= max_seconds:
        return {**base, 'status': 'indeterminate', 'deep_target_cells': None,
                'reason': 'time budget before depth check', 'seconds': time.perf_counter()-started}
    points = origin + (np.column_stack(indices[::-1]) + .5)*pitch
    shallow = _surface_shallow(points, triangles, threshold)
    elapsed = time.perf_counter()-started
    if elapsed > max_seconds:
        return {**base, 'status': 'indeterminate', 'deep_target_cells': None,
                'reason': 'time budget during depth check', 'seconds': elapsed}
    return {**base, 'status': 'complete', 'deep_target_cells': int(np.count_nonzero(~shallow)),
            'seconds': elapsed}


def _target_grid(triangles, origin, shape, pitch):
    hits = ray_crossings(triangles, (origin[:2] + pitch / 2, shape[:2]), pitch)
    z = origin[2] + (np.arange(shape[2]) + .5) * pitch
    target = np.zeros((shape[2], shape[1], shape[0]), bool)
    for low, high in zip(hits[0::2], hits[1::2]):
        target |= (z[:, None, None] >= low[None]) & (z[:, None, None] <= high[None])
    return target


def _boundary_cells(initial, remaining, expected, target, triangles, origin, pitch):
    """Include exact triangle boxes, even when a thin feature misses centers."""
    boundary = np.zeros_like(initial, bool)
    shape = np.array(initial.shape[::-1], int)
    for triangle in triangles:
        lo = np.maximum(0, np.floor((triangle.min(axis=0) - origin) / pitch).astype(int))
        hi = np.minimum(shape - 1, np.floor((triangle.max(axis=0) - origin) / pitch).astype(int))
        if np.all(hi >= lo):
            boundary[lo[2]:hi[2]+1, lo[1]:hi[1]+1, lo[0]:hi[0]+1] = True
    structure = ndi.generate_binary_structure(3, 1)
    for field in (target, initial, remaining, expected):
        transition = ndi.binary_dilation(field, structure=structure) ^ ndi.binary_erosion(
            field, structure=structure, border_value=0)
        boundary |= transition
    return ndi.binary_dilation(boundary, structure=structure)


def _ray_work_estimate(triangles, origin, fine_shape, step):
    """Upper-bound projected triangle raster visits before an uninterruptible ray pass."""
    fine_shape = np.asarray(fine_shape, int)
    ray_origin = np.asarray(origin[:2], float) + step / 2.
    low = np.maximum(0, np.ceil((triangles[:, :, :2].min(axis=1)-ray_origin)/step-1e-7).astype(int))
    high = np.minimum(fine_shape-1,
                      np.floor((triangles[:, :, :2].max(axis=1)-ray_origin)/step+1e-7).astype(int))
    valid = np.all(high >= low, axis=1)
    visits = np.prod(np.maximum(high-low+1, 0), axis=1, dtype=np.int64)
    return int(np.sum(visits[valid], dtype=np.int64) + 64*np.count_nonzero(valid))


def _pass(scale, boundary_indices, initial, remaining, expected, target,
          triangles, origin, pitch, cad_volume, coarse_residuals, coarse_gouges,
          query_fields=None, deadline=None, max_depth_points=250_000):
    shape = np.array(initial.shape[::-1], int)
    fine_shape = shape[:2] * scale
    if int(np.prod(fine_shape)) > 8_000_000:
        raise ValueError('fine XY ray grid exceeds checker 8-million-ray limit')
    step = pitch / scale
    hits = ray_crossings(triangles, (origin[:2] + step / 2, fine_shape), step)
    coarse_cell_volume = pitch**3
    fine_cell_volume = step**3
    bz, by, bx = boundary_indices
    # Remove the coarse boundary contribution before inserting fine samples.
    boundary_coarse_replay = int(np.count_nonzero(initial[bz, by, bx] & remaining[bz, by, bx] & ~target[bz, by, bx]))
    boundary_coarse_expected = int(np.count_nonzero(initial[bz, by, bx] & expected[bz, by, bx] & ~target[bz, by, bx]))
    boundary_coarse_gouge = int(np.count_nonzero(initial[bz, by, bx] & ~remaining[bz, by, bx] & target[bz, by, bx]))
    boundary_coarse_expected_gouge = int(np.count_nonzero(initial[bz, by, bx] & ~expected[bz, by, bx] & target[bz, by, bx]))
    boundary_coarse_missing_stock = int(np.count_nonzero(~initial[bz, by, bx] & target[bz, by, bx]))
    replay_residual = coarse_residuals[0] - boundary_coarse_replay * coarse_cell_volume
    expected_residual = coarse_residuals[1] - boundary_coarse_expected * coarse_cell_volume
    gouge = coarse_gouges[0] - boundary_coarse_gouge * coarse_cell_volume
    expected_gouge = coarse_gouges[1] - boundary_coarse_expected_gouge * coarse_cell_volume
    missing_stock = coarse_gouges[2] - boundary_coarse_missing_stock * coarse_cell_volume
    deep_gouge_count = 0
    depth_points = 0
    depth_complete = True
    offsets = np.indices((scale, scale, scale), dtype=np.int16).reshape(3, -1)
    samples = 0
    # Keep one callback batch short when the optional oracle has only a few
    # seconds left. The fixed sweep can be much costlier than voxel counting.
    short_budget = deadline is not None and deadline - time.perf_counter() <= 10.
    batch = (64 if scale == 2 else 32 if scale == 4 else 8) if short_budget else (
        4096 if scale == 2 else 512 if scale == 4 else 128)
    for start in range(0, len(bz), batch):
        if deadline is not None and time.perf_counter() >= deadline:
            raise TimeoutError('time budget during boundary sampling')
        stop = min(start + batch, len(bz))
        zz = bz[start:stop, None] * scale + offsets[0]
        yy = by[start:stop, None] * scale + offsets[1]
        xx = bx[start:stop, None] * scale + offsets[2]
        z_world = origin[2] + (zz + .5) * step
        target_fine = np.zeros_like(z_world, bool)
        for low, high in zip(hits[0::2], hits[1::2]):
            target_fine |= (z_world >= low[yy, xx]) & (z_world <= high[yy, xx])
        if query_fields is None:
            present = initial[bz[start:stop], by[start:stop], bx[start:stop], None]
            replay = remaining[bz[start:stop], by[start:stop], bx[start:stop], None]
            checker = expected[bz[start:stop], by[start:stop], bx[start:stop], None]
        else:
            points = np.column_stack((origin[0] + (xx.ravel() + .5) * step,
                                      origin[1] + (yy.ravel() + .5) * step,
                                      z_world.ravel()))
            fields = query_fields(points)
            if deadline is not None and time.perf_counter() >= deadline:
                raise TimeoutError('time budget during fixed-sweep query')
            if len(fields) != 3:
                raise ValueError('query_fields must return initial, replay, expected')
            present, replay, checker = (np.asarray(field, bool).reshape(z_world.shape)
                                        for field in fields)
        replay_residual += int(np.count_nonzero(present & replay & ~target_fine)) * fine_cell_volume
        expected_residual += int(np.count_nonzero(present & checker & ~target_fine)) * fine_cell_volume
        gouge += int(np.count_nonzero(present & ~replay & target_fine)) * fine_cell_volume
        expected_gouge += int(np.count_nonzero(present & ~checker & target_fine)) * fine_cell_volume
        missing_stock += int(np.count_nonzero(~present & target_fine)) * fine_cell_volume
        gouged = np.broadcast_to(present & ~replay, target_fine.shape) & target_fine
        count_gouged = int(np.count_nonzero(gouged))
        if count_gouged:
            if depth_points + count_gouged > max_depth_points:
                depth_complete = False
            elif depth_complete:
                if deadline is not None and time.perf_counter() >= deadline:
                    depth_complete = False
                else:
                    gouged_points = np.column_stack((origin[0] + (xx[gouged] + .5)*step,
                                                     origin[1] + (yy[gouged] + .5)*step,
                                                     z_world[gouged]))
                    deep_gouge_count += int(np.count_nonzero(
                        ~_surface_shallow(gouged_points, triangles, pitch)))
                    depth_points += count_gouged
        samples += target_fine.size
    return {'pitch_mm': step, 'sampled_points': samples,
            'replay_outside_target_mm3': replay_residual,
            'expected_outside_target_mm3': expected_residual,
            'target_gouge_mm3': gouge,
            'expected_target_gouge_mm3': expected_gouge,
            'target_outside_stock_mm3': missing_stock,
            'deep_target_gouge_mm3': (deep_gouge_count*fine_cell_volume if depth_complete else None),
            'deep_gouge_depth_threshold_mm': pitch,
            'deep_gouge_classification_complete': depth_complete,
            'deep_gouge_points_checked': depth_points,
            'replay_cad_corrected_mm3': cad_volume + replay_residual - gouge - missing_stock,
            'expected_cad_plus_residual_mm3': cad_volume + expected_residual,
            'expected_envelope_integral_diagnostic_mm3': cad_volume + expected_residual - expected_gouge - missing_stock}


def integrate_boundary(initial, remaining, expected_keep, triangles, origin, pitch,
                       cad_volume_mm3, *, max_seconds=15., target_mask=None,
                       max_boundary_cells=750_000, query_fields=None,
                       convergence_tol_pct=.25, adaptive_third=True,
                       max_depth_points=250_000):
    """Return diagnostic .1/.05-mm integration without changing the .2-mm sweep.

    Arrays use [z,y,x], with `remaining` and `expected_keep` true for material.
    `query_fields(points[N,3])` may evaluate the fixed sweep continuously at
    refined sample points. Without it, fields are piecewise constant per coarse
    cell. `max_seconds` is soft: a checker ray pass cannot be interrupted.
    A converged result is diagnostic, never an automatic safety/pass verdict.
    """
    started = time.perf_counter()
    deadline = started + max_seconds
    initial = np.asarray(initial, bool)
    remaining = np.asarray(remaining, bool)
    expected_keep = np.asarray(expected_keep, bool)
    triangles = np.asarray(triangles, float)
    origin = np.asarray(origin, float)
    pitch = float(pitch)
    if initial.ndim != 3 or remaining.shape != initial.shape or expected_keep.shape != initial.shape:
        raise ValueError('occupancy arrays must share [z,y,x] shape')
    if triangles.ndim != 3 or triangles.shape[1:] != (3, 3):
        raise ValueError('exact target triangles must have shape [n,3,3]')
    if origin.shape != (3,) or not np.isfinite(origin).all() or not (pitch > 0 and math.isfinite(pitch)):
        raise ValueError('finite grid origin and positive pitch required')
    if not (math.isfinite(cad_volume_mm3) and cad_volume_mm3 >= 0):
        raise ValueError('finite nonnegative CAD volume required')
    shape = np.array(initial.shape[::-1], int)
    target = (np.asarray(target_mask, bool) if target_mask is not None else
              _target_grid(triangles, origin, shape, pitch))
    if target.shape != initial.shape:
        raise ValueError('target mask shape differs from occupancy grid')
    cell_volume = pitch**3
    coarse_residuals = (float(np.count_nonzero(initial & remaining & ~target) * cell_volume),
                        float(np.count_nonzero(initial & expected_keep & ~target) * cell_volume))
    coarse_gouges = (float(np.count_nonzero(initial & ~remaining & target) * cell_volume),
                     float(np.count_nonzero(initial & ~expected_keep & target) * cell_volume),
                     float(np.count_nonzero(~initial & target) * cell_volume))
    coarse = {'pitch_mm': pitch,
              'replay_raw_mm3': float(np.count_nonzero(initial & remaining) * cell_volume),
              'expected_raw_mm3': float(np.count_nonzero(initial & expected_keep) * cell_volume),
              'replay_outside_target_mm3': coarse_residuals[0],
              'expected_outside_target_mm3': coarse_residuals[1],
              'target_gouge_mm3': coarse_gouges[0],
              'expected_target_gouge_mm3': coarse_gouges[1],
              'target_outside_stock_mm3': coarse_gouges[2],
              'target_grid_mm3': float(np.count_nonzero(target) * cell_volume)}
    output = {'status': 'indeterminate', 'method': ('STEP-derived triangle boundary quadrature; caller-supplied fixed-map sweep query'
                                                     if query_fields is not None else
                                                     'STEP-derived triangle boundary quadrature; piecewise-constant checker-grid sweep'),
              'coarse': coarse, 'fine': [], 'boundary_cells': None,
              'limitation': 'Caller may quantize lateral sweep; subcell integration does not prove continuous cutter-to-STEP clearance.'}
    if time.perf_counter() - started >= max_seconds:
        output['reason'] = 'time budget before refinement'
    else:
        boundary = _boundary_cells(initial, remaining, expected_keep, target, triangles, origin, pitch)
        count = int(np.count_nonzero(boundary))
        output['boundary_cells'] = count
        if count > max_boundary_cells:
            output['reason'] = 'boundary cell budget exceeded'
        else:
            indices = np.nonzero(boundary)
            scales = (2, 4, 8) if adaptive_third else (2, 4)
            for scale in scales:
                elapsed = time.perf_counter() - started
                if elapsed >= max_seconds:
                    output['reason'] = 'time budget before next refinement'
                    break
                # Each refinement has four times the XY rays and eight times
                # the volume samples. Avoid an expensive pass if the last
                # completed pass predicts a budget overrun.
                if scale >= 4 and output['fine']:
                    last_duration = output['fine'][-1]['pass_seconds']
                    if last_duration * 8 > max_seconds - elapsed:
                        output['reason'] = 'predicted fine pass exceeds time budget'
                        break
                if scale == 8 and output.get('converged'):
                    break
                # ray_crossings is inherited from the checker kernel and has
                # no cancellation hook. Under a short diagnostic budget,
                # decline an expensive pass before entering it. The estimate
                # counts projected triangle-raster visits, with a small cost
                # per active triangle; it intentionally errs toward unknown.
                remaining_seconds = max_seconds - elapsed
                fine_shape = np.array(initial.shape[::-1][:2], int) * scale
                estimated_work = _ray_work_estimate(triangles, origin, fine_shape,
                                                    pitch / scale)
                if remaining_seconds <= 10. and estimated_work > max(40_000, 15_000*remaining_seconds):
                    output['reason'] = 'predicted ray pass exceeds time budget'
                    output['estimated_ray_work'] = estimated_work
                    break
                pass_started = time.perf_counter()
                try:
                    entry = _pass(scale, indices, initial, remaining, expected_keep, target,
                                  triangles, origin, pitch, cad_volume_mm3, coarse_residuals, coarse_gouges,
                                  query_fields=query_fields, deadline=deadline,
                                  max_depth_points=max_depth_points)
                except (ValueError, TimeoutError) as exc:
                    output['reason'] = str(exc)
                    break
                entry['pass_seconds'] = time.perf_counter() - pass_started
                entry['seconds_cumulative'] = time.perf_counter() - started
                output['fine'].append(entry)
                if len(output['fine']) >= 2:
                    first, second = output['fine'][-2:]
                    drift = max(abs(first[k] - second[k]) for k in
                                ('replay_cad_corrected_mm3', 'expected_cad_plus_residual_mm3',
                                 'target_gouge_mm3', 'expected_target_gouge_mm3',
                                 'target_outside_stock_mm3'))
                    output['convergence_drift_mm3'] = drift
                    output['convergence_drift_pct_of_cad'] = 100 * drift / cad_volume_mm3 if cad_volume_mm3 else None
                    output['converged'] = bool(cad_volume_mm3 and
                                               output['convergence_drift_pct_of_cad'] <= convergence_tol_pct)
                    output['status'] = 'converged_diagnostic' if output['converged'] else 'unconverged'
                    if output['converged']:
                        break
    output['seconds'] = time.perf_counter() - started
    return output
