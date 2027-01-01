"""Bounded, sampled milling replay from retained checker Dexel fields.

This is a display sweep, not controller code. Every removed voxel is assigned
the first cutter-pose sample that intersects it. Missing geometry stays unknown.
"""
from __future__ import annotations

import base64
import math
import struct
import time
import zlib

import numpy as np
from scipy import ndimage as ndi
from scipy.spatial import cKDTree

from ..checker.kernel import disk_max, ray_crossings
from .build import _route


MAX_CELLS = 180_000
MAX_PATH = 40_000
RETAINED = np.uint32(0xffffffff)


def _number(value, fallback=None):
    try:
        value = float(value)
        return value if math.isfinite(value) else fallback
    except (TypeError, ValueError):
        return fallback


def _grid(setup):
    grid = setup.get('grid')
    if grid is None:
        return None
    try:
        frame = np.asarray(grid.frame if hasattr(grid, 'frame') else grid['frame'], float)
        origin = np.asarray(grid.origin if hasattr(grid, 'origin') else grid['origin'], float)
        height = np.asarray(grid.height if hasattr(grid, 'height') else grid['height'], float)
        pitch = float(grid.pitch if hasattr(grid, 'pitch') else grid['pitch'])
        top = float(grid.top if hasattr(grid, 'top') else grid['top'])
        bottom = float(grid.bottom if hasattr(grid, 'bottom') else grid['bottom'])
        if frame.shape != (3, 3) or origin.shape != (2,) or height.ndim != 2 or pitch <= 0:
            return None
        return frame, origin, height, pitch, top, bottom
    except (KeyError, AttributeError, TypeError, ValueError):
        return None


def _stock_box(payload, result, model):
    for candidate in (result.get('input', {}).get('stock_bbox_mm'), model.get('stock_bbox_mm')):
        try:
            box = np.asarray(candidate, float)
            if box.shape == (2, 3) and np.isfinite(box).all() and (box[1] > box[0]).all():
                return box
        except (TypeError, ValueError):
            pass
    return None


def _voxel_box(box, requested):
    span = box[1] - box[0]
    pitch = max(_number(requested, 0) or 0, float(np.cbrt(np.prod(span) / MAX_CELLS)))
    shape = np.maximum(1, np.ceil(span / pitch).astype(int))
    while int(np.prod(shape)) > MAX_CELLS:
        pitch *= 1.03
        shape = np.maximum(1, np.ceil(span / pitch).astype(int))
    return pitch, shape


def _surface_at(frame, origin, height, grid_pitch, points, bottom):
    local = points @ frame.T
    ij = np.rint((local[:, :2] - origin) / grid_pitch).astype(int)
    valid = (ij[:, 0] >= 0) & (ij[:, 1] >= 0) & (ij[:, 0] < height.shape[1]) & (ij[:, 1] < height.shape[0])
    target = np.full(len(points), bottom - 1000., float)
    target[valid] = height[ij[valid, 1], ij[valid, 0]]
    return local, target, valid


def _path_for_mill(op, source, grid, budget, box, rates):
    frame, origin, height, pitch, top, bottom = grid
    dims = op['tool'].get('dimensions_mm') or {}
    diameter = _number(dims.get('cutting_diameter')) or _number(source.get('diameter_mm'))
    if not diameter or diameter <= 0:
        return [], 'Cutting diameter is missing.'
    ap = _number(source.get('ap_mm'))
    ae = _number(source.get('ae_mm'))
    if ap is None or ae is None or ap <= 0 or ae <= 0:
        return [], 'Positive catalogue cutting step-down and step-over are required.'
    radius = diameter / 2
    # Checker grids can hold millions of 0.05 mm cells. Preserve a conservative
    # upper envelope when reducing them for the display path budget.
    factor = max(1, int(math.ceil(math.sqrt(height.size / 500_000))))
    if factor > 1:
        rows, cols = height.shape
        padded = np.pad(height, ((0, (-rows) % factor), (0, (-cols) % factor)),
                        mode='constant', constant_values=bottom - 1000.)
        height = padded.reshape(padded.shape[0] // factor, factor,
                                padded.shape[1] // factor, factor).max(axis=(1, 3))
        origin = origin + (factor - 1) * pitch / 2
        pitch *= factor
        op['path_height_field_coarsening'] = factor
    # The checker height is the finish boundary. The centre pose respects the
    # full cutter disk, so the sampled flat-end sweep cannot cross that field.
    safe = disk_max(height.astype(np.float32), (radius + math.sqrt(2)*pitch) / pitch)
    skin = _number((rates.get('roughing') or {}).get('rest_skin_mm'))
    if op.get('stage') == 'rough' and skin is None:
        return [], 'Roughing skin allowance is missing from cutting rates.'
    allowance = max(0., skin or 0.) if op.get('stage') == 'rough' else 0.
    step = max(pitch, min(ae, diameter * .65))
    corners = np.array([[box[i, 0], box[j, 1], box[k, 2]]
                        for i in (0, 1) for j in (0, 1) for k in (0, 1)]) @ frame.T
    lo = corners[:, :2].min(axis=0) - radius
    hi = corners[:, :2].max(axis=0) + radius
    min_x, min_y = np.maximum(origin, lo)
    max_x, max_y = np.minimum(origin + (np.array(height.shape[::-1])-1)*pitch, hi)
    if max_x <= min_x or max_y <= min_y:
        return [], 'Stock and retained height field do not overlap.'
    nx = max(2, int(math.ceil((max_x - min_x) / min(step, max(radius/2, pitch)))) + 1)
    ny = max(1, int(math.ceil((max_y - min_y) / step)) + 1)
    xs = np.linspace(min_x, max_x, nx)
    ys = np.linspace(min_y, max_y, ny)
    if op.get('stage') == 'rough':
        levels = np.arange(top, bottom - ap, -ap)
    else:
        levels = [bottom - 1000.]
    path = []
    def add(x, y, z, kind):
        world = np.array([x, y, z]) @ frame
        path.append({'x': round(float(world[0]), 3), 'y': round(float(world[1]), 3),
                     'z': round(float(world[2]), 3), 'kind': kind})
    lift = max(top, float(corners[:, 2].max())) + max(3., diameter)
    for level in levels:
        for row, y in enumerate(ys):
            x_iter = xs if row % 2 == 0 else xs[::-1]
            run = []
            for x in x_iter:
                ix = int(np.clip(round((x - origin[0]) / pitch), 0, height.shape[1] - 1))
                iy = int(np.clip(round((y - origin[1]) / pitch), 0, height.shape[0] - 1))
                z = max(float(level), float(safe[iy, ix]) + allowance,
                        float(corners[:, 2].min()) if op.get('stage') != 'rough' else -math.inf)
                allowed = math.isfinite(z) and z <= top + 1e-6
                if op.get('stage') == 'rough' and z > float(level) + 1e-6:
                    allowed = False
                if allowed:
                    run.append((x, z))
                if (not allowed or x == x_iter[-1]) and run:
                    a, b = run[0], run[-1]
                    add(a[0], y, lift, 'rapid')
                    add(a[0], y, a[1], 'cut')
                    if op.get('stage') == 'rough':
                        add(b[0], y, b[1], 'cut')
                    else:
                        # Every sampled safety peak stays in the interpolated
                        # finish trajectory; flat runs may be compressed later.
                        keep = [run[0]]
                        anchor = 0
                        while anchor < len(run)-1:
                            chosen = anchor+1
                            for k in range(anchor+2, len(run)):
                                start_x, start_z = run[anchor]
                                end_x, end_z = run[k]
                                between = run[anchor+1:k]
                                if any(z > start_z + (end_z-start_z)*(x-start_x)/(end_x-start_x) + 1e-6
                                       for x, z in between):
                                    break
                                chosen = k
                            keep.append(run[chosen])
                            anchor = chosen
                        for xz in keep[1:]:
                            add(xz[0], y, xz[1], 'cut')
                    add(b[0], y, lift, 'rapid')
                    run = []
                if len(path) > budget:
                    return [], f'Computed scanline path exceeds {budget} point budget.'
    return path, None if path else 'No finite reachable cutter centres exist in the retained height field.'


def _path_for_holes(op, part, budget):
    threads = part.get('thread_tools') or []
    if not threads:
        return [], 'No source-linked hole axis and axial range are retained.'
    path = []
    operation_id = op['tool'].get('catalogue_id')
    role = 'tap' if str(op.get('kind')).lower() == 'threading' else 'drill'
    for thread in threads:
        ownership = (thread.get('tools') or {}).get(role) or {}
        record = ownership.get('record') or {}
        if (not operation_id or record.get('catalogue_id') != operation_id or
                ownership.get('setup') != op.get('setup_id')):
            continue
        try:
            axis = np.asarray(thread['axis'], float)
            axis /= np.linalg.norm(axis)
            origin = np.asarray(thread['origin_mm'], float)
            low, high = thread.get('process_axial_range_mm', thread['axial_range_mm'])
            setup_axis = np.asarray(op.get('axis_world') or [0., 0., 1.], float)
            direction = -1 if np.dot(axis, setup_axis) > 0 else 1
            start, end = (high, low) if direction < 0 else (low, high)
            extent = np.linspace(float(start), float(end), max(2, int(math.ceil((high-low)/.5))+1))
            clearance = origin + axis * (start - direction*3.)
            path.append({'x': round(float(clearance[0]), 3), 'y': round(float(clearance[1]), 3),
                         'z': round(float(clearance[2]), 3), 'kind': 'rapid'})
            for axial in extent:
                xyz = origin + axis * axial
                path.append({'x': round(float(xyz[0]), 3), 'y': round(float(xyz[1]), 3),
                             'z': round(float(xyz[2]), 3), 'kind': 'cut'})
            path.append({'x': round(float(clearance[0]), 3), 'y': round(float(clearance[1]), 3),
                         'z': round(float(clearance[2]), 3), 'kind': 'rapid'})
        except (KeyError, TypeError, ValueError, ZeroDivisionError):
            continue
        if len(path) > budget:
            return [], 'Source-linked drilling path exceeds the bounded replay limit.'
    return path, None if path else 'No hole with this catalogue tool and setup is source-linked.'


def populate_replay(payload, part, result, setups, model, catalogue, rates, *, triangles=None, pitch_mm=None):
    """Populate only defensible replay data; preserve route order, tools and times."""
    started = time.perf_counter()
    box = _stock_box(payload, result, model)
    if box is None:
        payload['limits'].append('Stock bounding box is missing; sampled removal cannot be shown.')
        return
    pitch, shape = _voxel_box(box, pitch_mm)
    x = box[0, 0] + (np.arange(shape[0]) + .5) * pitch
    y = box[0, 1] + (np.arange(shape[1]) + .5) * pitch
    z = box[0, 2] + (np.arange(shape[2]) + .5) * pitch
    zz, yy, xx = np.meshgrid(z, y, x, indexing='ij')
    voxel_points = np.stack((xx.ravel(), yy.ravel(), zz.ravel()), axis=1)
    removed = np.full(len(voxel_points), RETAINED, np.uint32)
    sources, _ = _route(part)
    if len(sources) != len(payload['operations']) or any(
        op.get('id') != source.get('id', f'op-{i+1}')
        for i, (op, source) in enumerate(zip(payload['operations'], sources))
    ):
        payload['limits'].append('Route operation identity changed; no sweep was calculated.')
        return
    by_id = {s.get('id'): s for s in setups}
    total_samples = 0
    swept = 0
    collisions = []
    field_cache = {}
    fixture_by_setup = {}
    world_corners = np.array([[box[i, 0], box[j, 1], box[k, 2]]
                              for i in (0, 1) for j in (0, 1) for k in (0, 1)])
    for setup_index, setup in enumerate(setups):
        grid_data = _grid(setup)
        if grid_data is None or setup_index >= len(payload.get('setups', [])):
            continue
        fixture_frame = grid_data[0]
        local_corners = world_corners @ fixture_frame.T
        low, high = local_corners.min(axis=0), local_corners.max(axis=0)
        grip_top = low[2] + 3.
        fixture_rows = []
        for side in (-1, 1):
            local_center = np.array([(low[0]+high[0])/2,
                                     low[1]-4. if side < 0 else high[1]+4.,
                                     grip_top-5.])
            center_world = local_center @ fixture_frame
            fixture_rows.append({'kind': 'box', 'frame': fixture_frame.tolist(),
                                 'center_world_mm': center_world.tolist(),
                                 'size_mm': [float(high[0]-low[0]+10), 8., 10.],
                                 'assumed': True,
                                 'note': 'Illustrative vise jaw, not a measured fixture.'})
        payload['setups'][setup_index]['fixtures'] = fixture_rows
        fixture_by_setup[setup_index] = fixture_rows
    for op, source in zip(payload['operations'], sources):
        op['path_sample_start'] = total_samples
        si = op.get('setup_index')
        live = setups[si] if isinstance(si, int) and 0 <= si < len(setups) else by_id.get(op.get('setup_id'))
        grid = _grid(live) if live else None
        kind = str(op.get('kind') or '').lower()
        budget = MAX_PATH - total_samples
        if budget <= 0:
            op['unsupported_reason'] = 'Total replay path limit reached; remaining material is not claimed.'
            continue
        if kind in ('drilling', 'threading'):
            path, reason = _path_for_holes(op, part, budget)
        elif kind == 'turning':
            path, reason = [], 'Turning stock and insert trajectory require a retained lathe profile.'
        elif grid is not None:
            path, reason = _path_for_mill(op, source, grid, budget, box, rates)
            if (path and source.get('stage') is None and op.get('stage') == 'rough' and
                    'milling' in (source.get('operations') or [])):
                finish_op = dict(op, stage='finish')
                finish_path, finish_reason = _path_for_mill(finish_op, source, grid,
                                                            budget-len(path), box, rates)
                if finish_path:
                    for row in path:
                        row['stage'] = 'rough'
                    for row in finish_path:
                        row['stage'] = 'finish'
                    path.extend(finish_path)
                else:
                    reason = 'Combined route finish pass unavailable: ' + str(finish_reason)
        else:
            path, reason = [], 'Retained checker height field is missing for this setup.'
        op['path'] = path
        op['unsupported_reason'] = reason
        if not path:
            continue
        dims = op['tool'].get('dimensions_mm') or {}
        radius = (_number(dims.get('cutting_diameter')) or _number(source.get('diameter_mm')) or 0.) / 2
        if radius <= 0 or grid is None:
            op['unsupported_reason'] = 'Cutter diameter or setup field is missing; path is display only.'
            total_samples += len(path)
            continue
        frame, origin, height, grid_pitch, top, bottom = grid
        limit = _number(dims.get('cutting_length'))
        if limit is None or limit <= 0:
            op['unsupported_reason'] = 'Cutting length is missing; path is display only.'
            total_samples += len(path)
            continue
        cache_key = si if isinstance(si, int) else op.get('setup_id')
        if cache_key not in field_cache:
            projected, target, valid = _surface_at(frame, origin, height, grid_pitch, voxel_points, bottom)
            field_cache[cache_key] = (projected, target, valid, cKDTree(projected[:, :2]))
        projected, target, valid, tree = field_cache[cache_key]
        assembly = op['tool'].get('assembly') or {}
        free = _number(dims.get('free_length'))
        envelopes = []
        if free is not None:
            for label in ('collet', 'nut', 'holder'):
                row = assembly.get(label) or {}
                outer = _number((row.get('dimensions_mm') or {}).get('outer_diameter'))
                length = _number((row.get('dimensions_mm') or {}).get('length'))
                if outer is not None and length is not None:
                    envelopes.append((label, outer/2, free, free+length))
        gouges = 0
        previous = None
        previous_kind = None
        for point_row in path:
            endpoint = np.array([point_row['x'], point_row['y'], point_row['z']])
            kind_point = point_row.get('kind', 'cut')
            if previous is not None:
                travel = np.linalg.norm(endpoint-previous)
                spacing = max(pitch*.75, radius*.7) if kind_point == 'cut' and previous_kind == 'cut' else max(2., radius)
                divisions = max(1, int(math.ceil(travel/spacing)))
                poses = [previous+(endpoint-previous)*fraction/divisions for fraction in range(1,divisions+1)]
            else:
                poses = [endpoint]
            for pose_index, point in enumerate(poses):
                q = point @ frame.T
                if len(collisions) < 30:
                    for component, outer_radius, axial_lo, axial_hi in envelopes:
                        if q[2] + axial_lo > top + pitch:
                            continue
                        nearby = np.asarray(tree.query_ball_point(q[:2], outer_radius + pitch*.5), dtype=np.intp)
                        if not len(nearby):
                            continue
                        axial = projected[nearby, 2] - q[2]
                        touching = nearby[(removed[nearby] == RETAINED) &
                                          (axial >= axial_lo-pitch*.5) & (axial <= axial_hi+pitch*.5)]
                        if len(touching):
                            collisions.append({'operation_id': op.get('id'), 'sample_index': total_samples,
                                               'component': component, 'against': 'remaining stock',
                                               'point_mm': point.tolist(), 'approximation_mm': pitch})
                            break
                    for fixture in fixture_by_setup.get(si, []):
                        if len(collisions) >= 30:
                            break
                        center = np.asarray(fixture['center_world_mm']) @ frame.T
                        half = np.asarray(fixture['size_mm'])/2
                        radial_gap = np.linalg.norm(np.maximum(np.abs(q[:2]-center[:2])-half[:2], 0.))
                        for component, outer_radius, axial_lo, axial_hi in envelopes:
                            overlaps_z = q[2]+axial_hi >= center[2]-half[2] and q[2]+axial_lo <= center[2]+half[2]
                            if radial_gap <= outer_radius and overlaps_z:
                                collisions.append({'operation_id': op.get('id'), 'sample_index': total_samples,
                                                   'component': component, 'against': 'assumed vise jaw',
                                                   'point_mm': point.tolist(), 'approximation_mm': pitch,
                                                   'assumed_fixture': True})
                                break
                if kind_point != 'cut' or kind == 'threading':
                    continue
                indices = np.asarray(tree.query_ball_point(q[:2], radius), dtype=np.intp)
                if len(indices):
                    axial = projected[indices, 2] - q[2]
                    hit = ((removed[indices] == RETAINED) & valid[indices] &
                           (axial >= 0) & (axial <= limit))
                    chosen = indices[hit]
                    gouges += int(np.count_nonzero(projected[chosen, 2] < target[chosen]-pitch*.5))
                    swept += len(chosen)
                    removed[chosen] = np.uint32(total_samples)
            previous, previous_kind = endpoint, kind_point
            total_samples += 1
        op['sampled_height_field_crossings'] = gouges
        if kind == 'threading':
            op['material_removal_note'] = 'Thread form is below the voxel pitch; tap motion shown without sampled removal.'
        if gouges:
            payload['limits'].append(f"{op.get('id')}: {gouges} removed voxels lie below the top height field; enclosed cavities may be valid. Mesh solid classification is reported separately.")
    # This array describes a rectangular initial stock. If the selected route
    # specifies round bar, the absent initial-solid mask must remain explicit.
    variant = next((v for v in part.get('stock_variants', []) if v.get('selected')), None)
    if variant and 'round' in str(variant.get('id', '')).lower():
        payload['limits'].append('Initial round-bar mask is unavailable; volume uses its bounding box.')
    payload['stock'] = {'origin_mm': box[0].tolist(), 'shape': shape.tolist(), 'pitch_mm': pitch,
                        'encoding': 'zlib+uint32le', 'removed_at_base64': base64.b64encode(zlib.compress(removed.astype('<u4').tobytes(), 6)).decode('ascii'),
                        'valid': swept > 0, 'reason': None if swept else 'No material was removed by an executable cutter sweep.'}
    replay_volume = float(np.count_nonzero(removed == RETAINED) * pitch ** 3)
    if triangles is not None:
        try:
            crossings = ray_crossings(np.asarray(triangles, float),
                                      (box[0, :2]+pitch/2, shape[:2]), pitch)
            target = np.zeros(removed.shape, bool)
            voxel_z = voxel_points[:, 2]
            for layer in range(0, len(crossings)-1, 2):
                low = crossings[layer].ravel()
                high = crossings[layer+1].ravel()
                xy_index = np.arange(len(voxel_points)) % (shape[0]*shape[1])
                target |= (voxel_z >= low[xy_index]) & (voxel_z <= high[xy_index])
            payload['calculation']['mesh_target'] = {
                'source': 'supplied triangles; voxel-center ray parity',
                'volume_mm3': float(np.count_nonzero(target)*pitch**3),
                'removed_target_voxels': int(np.count_nonzero(target & (removed != RETAINED))),
                'unremoved_outside_target_voxels': int(np.count_nonzero(~target & (removed == RETAINED))),
            }
        except (ValueError, IndexError) as error:
            payload['calculation']['mesh_target'] = {'available': False, 'reason': str(error)}
    expected_part = _number((part.get('geometry') or {}).get('volume_mm3')) or _number(model.get('volume_mm3'))
    expected_residual = _number((result.get('remaining_material') or {}).get('raw_discrete_volume_mm3'), 0.) or 0.
    expected = expected_part + expected_residual if expected_part is not None else None
    difference = abs(replay_volume-expected) / expected * 100 if expected and expected > 0 else None
    volume = payload['calculation']['volume_check']
    volume.update(checker_mm3=expected, replay_mm3=replay_volume,
                  relative_difference_pct=difference,
                  within_2_percent=(difference < 2) if difference is not None else None,
                  method='rectangular stock voxel sweep; checker part volume plus raw discrete residual')
    if difference is None or difference >= 2:
        payload['limits'].append('Sampled remaining volume does not agree with the checker within 2%; replay is incomplete.')
    payload['resolution_mm'] = pitch
    payload['calculation']['seconds'] = time.perf_counter()-started
    payload['calculation']['swept_voxels'] = swept
    payload['calculation']['path_samples'] = total_samples
    payload['calculation']['over_one_minute'] = payload['calculation']['seconds'] > 60
    payload['calculation']['collision_report_limit_reached'] = len(collisions) >= 30
    payload['collisions'] = collisions
    payload['verdict']['animation_collision_verdict'] = 'collision' if collisions else 'unknown'
    payload['verdict']['coverage'] = 'sampled stock and available assembly diameters; fixture geometry unverified'
    payload['verdict']['notes'] = [
        'Sampled assembly sweep; unknown component lengths are not certified.',
        'Checker residual combines candidate setups; selected-route replay is a different domain. Collision agreement is unknown.',
    ]
    payload['limits'].append('Removal uses flat cylindrical cutter envelopes; corner and drill-tip profiles are not resolved. Playback distributes the recorded operation time across samples.')
    if len(collisions) >= 30:
        payload['limits'].append('Collision report reached 30 entries; further contacts are not enumerated.')
    if not collisions:
        payload['limits'].append('No sampled assembly collision found; missing fixture solids prevent a safe verdict.')
