"""Shared, route-dependent stock and holding context for planning and replay.

This module computes the world grid layout without voxelizing the target. A
planner may reuse a StockContext across cover candidates with identical stock,
setup order, and pitch; replay materializes the target only once afterward.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import math

import numpy as np

from .ancillary import stock_geometry, fixtures
from ..checker.kernel import raster_triangles, ray_crossings


PITCH_LIMIT = .2


def selected_route_row(part):
    """Resolve the same dict, ID, and selected-flag forms as process.build."""
    selected = part.get('selected_machine_route')
    if isinstance(selected, dict):
        return selected
    routes = part.get('machine_routes', part.get('routes'))
    if isinstance(routes, dict):
        candidates = routes.get('routes', routes.get('options', []))
    elif isinstance(routes, list):
        candidates = routes
    else:
        candidates = []
    return (next((r for r in candidates if r.get('id') == selected), None) or
            next((r for r in candidates if r.get('selected')), {}))


@dataclass(frozen=True)
class StockContext:
    box: np.ndarray
    original_box: np.ndarray
    stock: dict
    stock_mask: object
    pitch: float
    origin: np.ndarray
    origin_policy: str
    shape: np.ndarray
    auto_refined: bool
    extension_axis: tuple[int, float, float] | None
    base_setup_id: str | None
    release_setup_id: str | None
    first_release_ordinal: int | None
    route: tuple[dict, ...]


def stock_grid_origin(box, original_box, triangles, pitch, part_volume, extension_axis):
    """Place a voxel face on a thin part's exact lower support boundary."""
    origin = np.floor(box[0]/pitch)*pitch
    policy = 'world-zero floor lattice'
    if extension_axis is None or triangles is None or part_volume <= 0:
        return origin, policy
    axis, sign, _added = extension_axis
    original_span = original_box[1]-original_box[0]
    stock_volume = float(np.prod(original_span))
    if (stock_volume <= 0 or axis != int(np.argmin(original_span)) or
            original_span[axis]/float(np.max(original_span)) > .2 or
            part_volume/stock_volume >= .1):
        return origin, policy
    points = np.asarray(triangles, float).reshape(-1, 3)
    if sign > 0:
        face = float(np.min(points[:, axis]))
        steps = max(0, int(math.ceil((face-box[0, axis])/pitch-1e-10)))
        origin[axis] = face-steps*pitch
        if origin[axis] > box[0, axis]+1e-9:
            origin[axis] -= pitch
    else:
        face = float(np.max(points[:, axis]))
        steps_above = max(0, int(math.ceil((box[1, axis]-face)/pitch-1e-10)))
        upper_face = face+steps_above*pitch
        total_steps = max(1, int(math.ceil((upper_face-box[0, axis])/pitch-1e-10)))
        origin[axis] = upper_face-total_steps*pitch
        if origin[axis] > box[0, axis]+1e-9:
            origin[axis] -= pitch
    return origin, 'thin low-fill support: voxel face aligned to exact CAD support face'


def prepare_stock_context(part, result, model, route, *, triangles=None, pitch_mm=None):
    """Derive the exact replay stock layout for an explicit candidate route.

    ``route`` is the complete route row with its stock variant and operations.
    No voxel target or setup grid is calculated here.
    """
    selected = dict(part)
    if route:
        selected['selected_machine_route'] = route
        selected['machine_routes'] = [route]
    box, stock, stock_mask = stock_geometry(selected, result, model)
    original_box = box.copy()
    route_ops = tuple((route.get('operations') if route else part.get('route')) or ())
    mill_setup_ids = list(dict.fromkeys(source.get('setup') for source in route_ops
                                         if str(source.get('type') or '').lower() in ('milling', 'roughing')))
    base_setup_id = mill_setup_ids[0] if len(mill_setup_ids) >= 2 else None
    release_setup_id = mill_setup_ids[1] if len(mill_setup_ids) >= 2 else None
    extension_axis = None
    if base_setup_id and triangles is not None and not str(stock.get('form', '')).lower().startswith('round'):
        source_setup = next((s for s in part.get('setups', []) if s.get('id') == base_setup_id), {})
        frame = np.asarray(source_setup.get('frame'), float)
        if frame.shape == (3, 3) and np.max(np.abs(frame[2])) > 1.-1e-8:
            axis = int(np.argmax(np.abs(frame[2])))
            sign = float(np.sign(frame[2, axis]))
            target_min = float(np.min(np.asarray(triangles, float).reshape(-1, 3) @ frame[2]))
            stock_min = float(np.min(np.asarray([[original_box[i, 0], original_box[j, 1], original_box[k, 2]]
                              for i in (0, 1) for j in (0, 1) for k in (0, 1)]) @ frame[2]))
            added = max(0., 5.-(target_min-stock_min))
            if added > 0:
                box = original_box.copy()
                box[0 if sign > 0 else 1, axis] += -sign*added
                extension_axis = (axis, sign, added)
    span = box[1]-box[0]
    pitch = min(PITCH_LIMIT, max(.05, float(pitch_mm or .2))) if span.max() <= 90 else max(.25, float(pitch_mm or .25))
    ordinary_shape = np.ceil((original_box[1]-np.floor(original_box[0]/pitch)*pitch)/pitch).astype(int)
    auto_refined = bool(triangles is not None and len(triangles) > 0 and
                        span.max() <= 90 and pitch >= .2-1e-8 and
                        int(np.prod(ordinary_shape)) <= 250_000 and
                        int(np.prod(ordinary_shape))*8 < 2_000_000)
    if auto_refined:
        pitch = .1
    origin, origin_policy = stock_grid_origin(
        box, original_box, triangles, pitch,
        float(model.get('volume_mm3') or (part.get('geometry') or {}).get('volume_mm3') or 0.),
        extension_axis)
    shape = np.ceil((box[1]-origin)/pitch).astype(int)
    if int(np.prod(shape)) >= 60_000_000:
        raise ValueError('Selected stock exceeds the bounded replay grid')
    first_release_ordinal = next((i for i, row in enumerate(route_ops)
                                  if row.get('setup') == release_setup_id and
                                  str(row.get('type') or '').lower() == 'roughing'), None)
    return StockContext(box, original_box, stock, stock_mask, pitch, origin, origin_policy,
                        shape, auto_refined, extension_axis, base_setup_id, release_setup_id,
                        first_release_ordinal, route_ops)


def target_mask(triangles, context: StockContext):
    """Voxelize target once for an exact route stock lattice."""
    if triangles is None:
        return None
    origin, shape, pitch = context.origin, context.shape, context.pitch
    hits = ray_crossings(np.asarray(triangles, float),
                         (origin[:2]+pitch/2, shape[:2]), pitch)
    z = origin[2]+(np.arange(shape[2])+.5)*pitch
    target = np.zeros((shape[2], shape[1], shape[0]), bool)
    for low, high in zip(hits[0::2], hits[1::2]):
        target |= (z[:, None, None] >= low[None]) & (z[:, None, None] <= high[None])
    return target


def initial_stock_mask(context: StockContext):
    """Sample original stock and the same assumed holding extension as replay."""
    nx, ny, nz = map(int, context.shape)
    pitch, origin, box = context.pitch, context.origin, context.box
    original_box = context.original_box
    world_x = origin[0]+(np.arange(nx)+.5)*pitch
    world_y = origin[1]+(np.arange(ny)+.5)*pitch
    z_values = origin[2]+(np.arange(nz)+.5)*pitch
    initial = context.stock_mask((nz, ny, nx), pitch, origin)
    original_stock_cells = int(np.count_nonzero(initial))
    if context.extension_axis is not None:
        axis, sign, _added = context.extension_axis
        coordinates = (world_x, world_y, z_values)
        lo = min(original_box[0, axis], box[0, axis])
        hi = max(original_box[1, axis], box[1, axis])
        extension = ((coordinates[axis] >= lo) & (coordinates[axis] <= hi) &
                     ((coordinates[axis] < original_box[0, axis]) if sign > 0
                      else (coordinates[axis] > original_box[1, axis])))
        if axis == 0:
            initial |= (extension[None, None, :] &
                        (world_y[None, :, None] >= original_box[0, 1]) &
                        (world_y[None, :, None] <= original_box[1, 1]) &
                        (z_values[:, None, None] >= original_box[0, 2]) &
                        (z_values[:, None, None] <= original_box[1, 2]))
        elif axis == 1:
            initial |= (extension[None, :, None] &
                        (world_x[None, None, :] >= original_box[0, 0]) &
                        (world_x[None, None, :] <= original_box[1, 0]) &
                        (z_values[:, None, None] >= original_box[0, 2]) &
                        (z_values[:, None, None] <= original_box[1, 2]))
        else:
            initial |= (extension[:, None, None] &
                        (world_x[None, None, :] >= original_box[0, 0]) &
                        (world_x[None, None, :] <= original_box[1, 0]) &
                        (world_y[None, :, None] >= original_box[0, 1]) &
                        (world_y[None, :, None] <= original_box[1, 1]))
    return initial, original_stock_cells


def prepare_holding_context(part, route, setups, stock_context):
    """Return assumed clamps and the exact local base-top used by replay."""
    fixture_setups = list(setups)
    fixture_ids = {row.get('id') for row in fixture_setups}
    fixture_setups.extend(row for row in part.get('setups', [])
                          if row.get('id') not in fixture_ids)
    clamp_rows = fixtures(part, route, fixture_setups, stock_context.box)
    base_clamp = next((c for c in clamp_rows if c.get('setup_id') == stock_context.base_setup_id
                       and c.get('type') in ('vice', 'soft_jaws')), None)
    base_top = None
    base_frame = None
    if base_clamp:
        jaw_boxes = [(s.get('local_bbox_mm') or []) for s in
                     (base_clamp.get('solid') or {}).get('fixtures') or []]
        jaw_tops = [float(b[1][2]) for b in jaw_boxes if len(b) == 2]
        if jaw_tops:
            base_top = max(jaw_tops)+1.
            base_frame = np.asarray(base_clamp['frame'], float)
    return clamp_rows, base_top, base_frame, fixture_setups


def prepare_setup_lookup(part, result, setups, route, stock_context, triangles, *, grid_cache=None):
    """Use retained checker maps and reconstruct only missing route setup maps.

    A caller may share ``grid_cache`` across candidate covers of the same part.
    Its key contains triangle-array identity, setup frame, pitch, and margin;
    holding and stock-dependent limits remain in the later operation map.
    """
    lookup = {s.get('id'): (i, s) for i, s in enumerate(setups)}
    reconstructed = []
    route_setup_ids = {s.get('setup') for s in route if s.get('setup')}
    cache = grid_cache if grid_cache is not None else {}
    for sid in sorted(route_setup_ids-set(lookup)):
        source_setup = next((s for s in part.get('setups', []) if s.get('id') == sid), None)
        if source_setup is None or triangles is None:
            continue
        frame = np.asarray(source_setup.get('frame'), float)
        direction = np.asarray(source_setup.get('direction'), float)
        route_axes = [np.asarray(s['side_up'], float) for s in route
                      if s.get('setup') == sid and s.get('side_up') is not None]
        if (frame.shape != (3, 3) or direction.shape != (3,) or
                np.linalg.norm(frame[2]-direction) > 1e-6 or
                any(np.linalg.norm(direction-axis) > 1e-6 for axis in route_axes)):
            raise ValueError(f'Selected route setup {sid} disagrees with source frame/direction')
        margin = max((float(t.get('diameter') or t.get('diameter_mm') or 0.)/2
                      for t in part.get('process_tools', [])), default=1.)
        margin += float(result.get('input', {}).get('stock_allowance_each_side_mm') or 1.)
        key = (id(triangles), sid, tuple(frame.ravel()), stock_context.pitch, margin)
        grid = cache.get(key)
        if grid is None:
            grid = raster_triangles(np.asarray(triangles), frame, stock_context.pitch, margin)
            cache[key] = grid
        lookup[sid] = (len(lookup), {'id': sid, 'grid': grid})
        reconstructed.append({'setup_id': sid, 'source': 'checker.kernel.raster_triangles on exact STEP triangles',
                              'pitch_mm': stock_context.pitch, 'frame': frame.tolist(),
                              'height_sha256': hashlib.sha256(np.asarray(grid.height, dtype='<f4').tobytes()).hexdigest(),
                              'input_sha256': result.get('input_sha256')})
    return lookup, reconstructed
