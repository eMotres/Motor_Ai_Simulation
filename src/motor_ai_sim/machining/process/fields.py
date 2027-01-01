"""Selected-route machining replay on the checker's dexel geometry.

The full raster of cutter centres is implicit: every grid centre is visited in
serpentine order. A disk minimum filter over those centres is the discrete
cutter sweep at each stock layer. Only sparse path witnesses are serialized;
the implicit raster is a spatial/timing approximation, not executable NC.
"""
from __future__ import annotations

import base64
from collections import OrderedDict
from dataclasses import replace
import hashlib
import math
import time
import zlib

import numpy as np
from scipy import ndimage as ndi
from scipy.spatial import cKDTree

from ..checker.kernel import Cutter, Dexel, cutter_envelope, disk_max, profile_layers, raster_triangles, ray_crossings
from ..checker.volume import remaining_material
from .build import _route
from .ancillary import stock_geometry, fixtures, hole_paths, turning_path
from .primitives import drill_swept_mask, drill_contact_fraction, turning_remaining_mask
from .paths import milling_path
from .contacts import assembly_contacts
from .volume import integrate_boundary, removed_target_cell_depth


RETAINED = np.uint16(65535)
PITCH_LIMIT = .2
TIME_QUANTUM_TICKS = 16


def _encoded(field):
    return base64.b64encode(zlib.compress(np.asarray(field, dtype='<u2').tobytes(), 9)).decode('ascii')


def _box(part, result, model):
    route = next((r for r in part.get('machine_routes', [])
                  if r.get('id') == part.get('selected_machine_route')), {})
    variant_id = route.get('stock_variant') or part.get('selected_stock_variant')
    variant = next((v for v in part.get('stock_variants', []) if v.get('id') == variant_id), {})
    stock = variant.get('stock') or {}
    raw = stock.get('bbox_mm') or result.get('input', {}).get('stock_bbox_mm') or model.get('stock_bbox_mm')
    box = np.asarray(raw, float)
    if box.shape != (2, 3) or not np.isfinite(box).all() or np.any(box[1] <= box[0]):
        raise ValueError('Selected stock has no finite bounding box')
    return box, stock


def _cutter(source, part):
    ident = source.get('catalogue_id')
    name = source.get('tool')
    row = next((r for r in part.get('process_tools', [])
                if (ident and r.get('catalogue_id') == ident) or
                (not ident and name and r.get('name') == name)), None)
    if row is None or row.get('kind', 'endmill') != 'endmill':
        return None
    keys = Cutter.__dataclass_fields__.keys()
    tool = Cutter(**{k: row[k] for k in keys if k in row})
    stickout = source.get('needed_stickout_mm')
    if stickout is not None:
        if float(stickout) < max(tool.reach, tool.flute_length)-1e-8:
            return None
        tool = replace(tool, stickout=float(stickout))
    if source.get('needs_slim_nut') and tool.slim_holder_steps:
        tool = replace(tool, holder_steps=tool.slim_holder_steps)
    return tool


def _coarse_grid(grid, pitch):
    """Max-pool the exact checker top map, preserving a safe target skin."""
    h = np.asarray(grid.height)
    if grid.pitch >= pitch - 1e-8:
        return grid
    factor = max(1, int(math.floor(pitch / grid.pitch + 1e-8)))
    if factor == 1:
        return grid
    ny, nx = h.shape
    pad = ((0, -ny % factor), (0, -nx % factor))
    padded = np.pad(h, pad, mode='constant', constant_values=grid.bottom-1000.)
    coarse = padded.reshape(padded.shape[0]//factor, factor,
                            padded.shape[1]//factor, factor).max(axis=(1, 3))
    return Dexel(np.asarray(grid.frame), np.asarray(grid.origin)+(factor-1)*grid.pitch/2,
                 grid.pitch*factor, coarse.astype(np.float32), grid.top, grid.bottom)


def _tip_map(grid, tool, allowance):
    """The same dilation and assembly limits as checker.cutter_envelope."""
    tip = np.full_like(grid.height, -np.inf)
    for radius, axial in profile_layers(tool, grid.pitch):
        np.maximum(tip, grid.height_dilation(radius)-axial, out=tip)
    span = grid.top-grid.bottom+2*allowance
    floor = grid.bottom-1000. if tool.catalogue_id else grid.top+allowance-(tool.reach if tool.long_reach else min(tool.reach, 8*tool.diameter))
    if tool.flute_length < span and grid.top-tool.flute_length > floor:
        np.maximum(tip, grid.height_dilation(tool.neck_diameter/2)-tool.flute_length, out=tip)
    if tool.reach < span and grid.top-tool.reach > floor:
        np.maximum(tip, grid.height_dilation(tool.shank_diameter/2)-tool.reach, out=tip)
    for diameter, offset in tool.holder_steps:
        if tool.stickout+offset < span and grid.top-tool.stickout-offset+(1. if tool.catalogue_id else 0.) > floor:
            np.maximum(tip, grid.height_dilation(diameter/2)-tool.stickout-offset+(1. if tool.catalogue_id else 0.), out=tip)
    if not tool.catalogue_id:
        np.maximum(tip, floor, out=tip)
    return tip


def _disk_min(field, radius):
    # Exact disk erosion, including missing centres. The checker uses the same
    # discrete disk in its envelope erosion.
    return -disk_max(-field.astype(np.float32), radius)


def _swept_level(tip, grid, layers, step_down, order, start_tick, tick_span,
                 axial_level, order_span=None, rough_levels=None):
    rows, cols = tip.shape
    order_span = int(order_span or (int(order.max())+1))
    sweep = np.full(tip.shape, RETAINED, np.uint16)
    for radius, offset in layers:
        if step_down:
            if rough_levels is not None:
                levels = np.asarray(rough_levels, float)
                candidate = np.flatnonzero(levels <= axial_level-offset+1e-8)
                if not candidate.size:
                    continue
                level_index = int(candidate[0])
                cut_height = float(levels[level_index])
                nlevels = len(levels)
            else:
                level_index = max(0, int(math.ceil((grid.top-(axial_level-offset))/step_down-1e-8)))
                cut_height = grid.top-level_index*step_down
                nlevels = max(1, int(math.ceil((grid.top-grid.bottom+2.)/step_down)))
            denominator = nlevels*order_span
            numerator = (level_index*order_span+order.astype(np.uint64))*tick_span
            level_ticks = start_tick+np.maximum(1, np.minimum(
                tick_span-1, (numerator+denominator-1)//denominator))
            centres = np.where(tip <= cut_height+grid.pitch*.5,
                               level_ticks, RETAINED).astype(np.uint16)
        else:
            ticks = start_tick+np.maximum(1, np.minimum(tick_span-1,
                                           (order.astype(np.uint64)*tick_span+max(1, order_span)-1)//max(1, order_span)))
            centres = np.where(tip+offset <= axial_level+1e-8,
                               ticks, RETAINED).astype(np.uint16)
        first = _disk_min(centres, radius/grid.pitch).astype(np.uint16)
        np.minimum(sweep, first, out=sweep)
    return sweep


def _reference_floor(tip, grid, layers):
    """Spatial footprint of the live sweep, without disposable raster times."""
    return [(offset, _disk_min(tip, radius/grid.pitch)) for radius, offset in layers]


def _reference_presence(floors, grid, step_down, axial_level, rough_levels=None):
    hit = np.zeros(floors[0][1].shape, bool)
    for offset, floor in floors:
        if step_down:
            if rough_levels is not None:
                levels = np.asarray(rough_levels, float)
                eligible = np.flatnonzero(levels <= axial_level-offset+1e-8)
                if not len(eligible):
                    continue
                cut_height = float(levels[eligible[0]])
            else:
                index = max(0, int(math.ceil((grid.top-(axial_level-offset))/step_down-1e-8)))
                cut_height = grid.top-index*step_down
            hit |= floor <= cut_height+grid.pitch*.5
        else:
            hit |= floor+offset <= axial_level+1e-8
    return hit


def _motion_clock(raw_events, start_tick, end_tick):
    """Schedule actual cutter visits over an operation's unchanged machine time.

    Both the cutter pose and the removal field consume these same monotone
    knots.  Air travel remains in the motion, but real cutting occupies the
    operation rather than being concentrated at its beginning.
    """
    span = max(1, end_tick-start_tick)
    fractions = np.clip((np.asarray(raw_events, dtype=float)-start_tick)/span, 0., 1.)
    if not fractions.size:
        return [[0., 0.], [1., 1.]]
    values = np.quantile(fractions, [.1, .25, .5, .75, .9, 1.])
    desired = [.1, .25, .5, .75, .9, .95]
    knots = [[0., 0.]]
    for raw, timed in zip(values, desired):
        raw = float(raw)
        if raw <= 0.:
            continue
        if raw <= knots[-1][0]+1e-12:
            knots[-1][1] = max(knots[-1][1], timed)
        else:
            knots.append([raw, timed])
    if knots[-1][0] >= 1.-1e-12:
        knots[-1][1] = 1.
    else:
        knots.append([1., 1.])
    return knots


def _clock_ticks(raw_ticks, start_tick, end_tick, knots):
    span = max(1, end_tick-start_tick)
    raw = (np.asarray(raw_ticks, dtype=float)-start_tick)/span
    timed = np.interp(raw, [row[0] for row in knots], [row[1] for row in knots])
    # Ceil ensures conversion cannot report material gone before its pose.
    return np.clip(np.ceil(start_tick+timed*span-1e-10), start_tick, end_tick-1).astype(np.uint16)


def _target_mask(triangles, origin, shape, pitch):
    if triangles is None:
        return None
    hits = ray_crossings(np.asarray(triangles, float),
                         (origin[:2]+pitch/2, shape[:2]), pitch)
    z = origin[2]+(np.arange(shape[2])+.5)*pitch
    target = np.zeros((shape[2], shape[1], shape[0]), bool)
    for low, high in zip(hits[0::2], hits[1::2]):
        target |= (z[:, None, None] >= low[None]) & (z[:, None, None] <= high[None])
    return target


def _stock_grid_origin(box, original_box, triangles, pitch, part_volume, extension_axis):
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
    # The assumed support is five millimetres from the exact CAD face. Step
    # back by whole cells so the aligned face covers the entire stock box.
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


def _clamp_contacts(grid, tip, tool, source, clamp):
    """Check every admitted cutter-centre pose against assumed fixture AABBs.

    This is a conservative assembly-envelope test at cutter centres. Continuous
    interpolation along safe links is tracked as a remaining coverage limit.
    """
    if not clamp:
        return []
    rows, cols = tip.shape
    yy, xx = np.indices((rows, cols), dtype=np.float32)
    step_down = float(source.get('ap_mm') or 0.) if source.get('type') == 'roughing' else 0.
    if step_down > 0:
        level_index = np.floor((grid.top-tip+grid.pitch*.5)/step_down)
        valid = np.isfinite(tip) & (level_index >= 0)
        cut_z = grid.top-np.maximum(0, level_index)*step_down
    else:
        valid = np.isfinite(tip)
        cut_z = tip
    local = np.stack((grid.origin[0]+xx*grid.pitch,
                      grid.origin[1]+yy*grid.pitch, cut_z), axis=-1)
    world = local @ grid.frame
    axis = np.asarray(grid.frame[2], float)
    checks = [('cutter', 0., tool.diameter/2.),
              ('shank', float(tool.flute_length), float(tool.shank_diameter)/2.)]
    checks.extend(('holder', float(tool.stickout)+float(offset), float(diameter)/2.)
                  for diameter, offset in tool.holder_steps)
    contacts = []
    for solid_index, solid in enumerate((clamp.get('solid') or {}).get('fixtures') or []):
        bounds = np.asarray(solid.get('bbox_mm'), float)
        if bounds.shape != (2, 3):
            continue
        hit = np.zeros((rows, cols), bool)
        component = None
        for label, offset, radius in checks:
            probe = world+axis*offset
            this_hit = valid & np.all((probe >= bounds[0]-radius) &
                                      (probe <= bounds[1]+radius), axis=-1)
            if component is None and np.any(this_hit):
                component = label
            hit |= this_hit
        count = int(np.count_nonzero(hit))
        if count:
            row, col = np.argwhere(hit)[0]
            contacts.append({'solid_index': solid_index, 'component': component,
                             'sampled_cutter_poses': count,
                             'point_mm': [round(float(v), 3) for v in world[row, col]]})
    return contacts


def populate_replay(payload, part, result, setups, model, catalogue, rates, *,
                    triangles=None, pitch_mm=None, quadrature_seconds=8.):
    """Replay exactly the selected mill route on checker-derived target maps."""
    started = time.perf_counter()
    phases = {}
    phase_started = started
    box, stock, stock_mask = stock_geometry(part, result, model)
    original_box = box.copy()
    route, _ = _route(part)
    mill_setup_ids = list(dict.fromkeys(source.get('setup') for source in route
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
    # Added holding stock must not silently lower the accepted target grid.
    ordinary_shape = np.ceil((original_box[1]-np.floor(original_box[0]/pitch)*pitch)/pitch).astype(int)
    auto_refined = bool(triangles is not None and len(triangles) > 0 and
                        span.max() <= 90 and pitch >= .2-1e-8 and
                        int(np.prod(ordinary_shape)) <= 250_000 and
                        int(np.prod(ordinary_shape))*8 < 2_000_000)
    if auto_refined:
        pitch = .1
    origin, origin_policy = _stock_grid_origin(
        box, original_box, triangles, pitch,
        float(model.get('volume_mm3') or (part.get('geometry') or {}).get('volume_mm3') or 0.),
        extension_axis)
    shape = np.ceil((box[1]-origin)/pitch).astype(int)
    if int(np.prod(shape)) >= 60_000_000:
        raise ValueError('Selected stock exceeds the bounded replay grid')
    nx, ny, nz = map(int, shape)
    z_values = origin[2]+(np.arange(nz)+.5)*pitch
    world_x = origin[0]+(np.arange(nx)+.5)*pitch
    world_y = origin[1]+(np.arange(ny)+.5)*pitch
    shared = part.get('_strategy_reference_cache')
    target_key = ('target',tuple(origin),tuple(shape),pitch)
    if shared is not None and target_key in shared:
        target = shared[target_key]
    else:
        target = _target_mask(triangles, origin, shape, pitch)
        if shared is not None:
            shared[target_key] = target
    is_round = str(stock.get('form', '')).lower().startswith('round')
    stock_key=('stock',repr(stock),tuple(origin),tuple(shape),pitch)
    original_initial=shared.get(stock_key) if shared is not None else None
    if original_initial is None:
        original_initial=stock_mask((nz, ny, nx), pitch, origin)
        if shared is not None:
            shared[stock_key]=original_initial
    initial=original_initial.copy() if extension_axis is not None else original_initial
    original_stock_cells = int(np.count_nonzero(initial))
    if extension_axis is not None:
        axis, sign, _added = extension_axis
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
    removed = np.full((nz, ny, nx), RETAINED, np.uint16)
    if len(route) != len(payload['operations']):
        raise ValueError('Selected route changed during replay')
    payload.setdefault('collisions', [])
    setup_lookup = {s.get('id'): (i, s) for i, s in enumerate(setups)}
    fixture_setups = list(setups)
    fixture_ids = {row.get('id') for row in fixture_setups}
    fixture_setups.extend(row for row in part.get('setups', [])
                          if row.get('id') not in fixture_ids)
    selected_route = next((r for r in part.get('machine_routes', [])
                           if r.get('id') == part.get('selected_machine_route')), {})
    clamp_rows = fixtures(part, selected_route, fixture_setups, box)
    payload['clamps'] = clamp_rows
    # A sampled zero-clearance outline is cut from each assumed soft jaw.
    # An empty contact band is reported as no safe grip, not drawn as contact.
    for clamp in clamp_rows:
        if clamp.get('setup_id') != release_setup_id or clamp.get('type') not in ('vice', 'soft_jaws'):
            continue
        clamp['type'] = 'soft_jaws'
        frame = np.asarray(clamp['frame'], float)
        jaw_solids = (clamp.get('solid') or {}).get('fixtures') or []
        if target is not None and len(jaw_solids) == 2:
            first_box = np.asarray(jaw_solids[0].get('local_bbox_mm'), float)
            second_box = np.asarray(jaw_solids[1].get('local_bbox_mm'), float)
            if first_box.shape == (2, 3) and second_box.shape == (2, 3):
                axial_xy = world_x[None, :]*frame[2, 0]+world_y[:, None]*frame[2, 1]
                local_y_xy = world_x[None, :]*frame[1, 0]+world_y[:, None]*frame[1, 1]
                contact_y = []
                for zi, zv in enumerate(z_values):
                    axial = axial_xy+zv*frame[2, 2]
                    band = target[zi] & (axial >= first_box[0, 2]-pitch*.5) & (axial <= first_box[1, 2]+pitch*.5)
                    if np.any(band):
                        contact_y.append((local_y_xy+zv*frame[1, 2])[band])
                if contact_y:
                    split_y = float(np.median(np.concatenate(contact_y)))
                    first_box[1, 1] = split_y
                    second_box[0, 1] = split_y
                    for solid, bounds_local in zip(jaw_solids, (first_box, second_box)):
                        solid['local_bbox_mm'] = bounds_local.tolist()
                        corners_local = np.asarray([[bounds_local[i, 0], bounds_local[j, 1], bounds_local[k, 2]]
                                                    for i in (0, 1) for j in (0, 1) for k in (0, 1)])
                        corners_world = corners_local @ frame
                        solid['bbox_mm'] = [corners_world.min(axis=0).tolist(), corners_world.max(axis=0).tolist()]
        for solid in jaw_solids:
            local_box = np.asarray(solid.get('local_bbox_mm'), float)
            if local_box.shape != (2, 3) or target is None:
                clamp['status'] = 'no_safe_grip'
                continue
            mask_origin = np.floor(local_box[0, :2]/pitch)*pitch
            width = max(1, int(math.ceil((local_box[1, 0]-mask_origin[0])/pitch)))
            depth = max(1, int(math.ceil((local_box[1, 1]-mask_origin[1])/pitch)))
            mask = np.zeros((depth, width), np.uint8)
            sampled_target_cells = 0
            contact_witness = None
            xy_x = world_x[None, :]*frame[0, 0]+world_y[:, None]*frame[0, 1]
            xy_y = world_x[None, :]*frame[1, 0]+world_y[:, None]*frame[1, 1]
            axial_xy = world_x[None, :]*frame[2, 0]+world_y[:, None]*frame[2, 1]
            for zi, zv in enumerate(z_values):
                axial = axial_xy+zv*frame[2, 2]
                inside = (target[zi] &
                          (axial >= local_box[0, 2]-pitch*.5) &
                          (axial <= local_box[1, 2]+pitch*.5))
                local_x = xy_x+zv*frame[0, 2]
                local_y = xy_y+zv*frame[1, 2]
                inside &= ((local_x >= local_box[0, 0]-pitch*.5) &
                           (local_x <= local_box[1, 0]+pitch*.5) &
                           (local_y >= local_box[0, 1]-pitch*.5) &
                           (local_y <= local_box[1, 1]+pitch*.5))
                if not np.any(inside):
                    continue
                centres_x, centres_y = local_x[inside], local_y[inside]
                sampled_target_cells += len(centres_x)
                if contact_witness is None and len(centres_x):
                    contact_witness = [float(centres_x[0]), float(centres_y[0]), float(axial[inside][0])]
                # Mark every jaw cell touched by a target voxel footprint.
                # This is conservative at the retained sampling pitch.
                ix0 = np.floor((centres_x-pitch*.5-mask_origin[0])/pitch).astype(int)
                ix1 = np.floor((centres_x+pitch*.5-mask_origin[0]-1e-10)/pitch).astype(int)
                iy0 = np.floor((centres_y-pitch*.5-mask_origin[1])/pitch).astype(int)
                iy1 = np.floor((centres_y+pitch*.5-mask_origin[1]-1e-10)/pitch).astype(int)
                for ix in (ix0, ix1):
                    for iy in (iy0, iy1):
                        good = (ix >= 0) & (ix < width) & (iy >= 0) & (iy < depth)
                        mask[iy[good], ix[good]] = 1
            solid['soft_jaw_cutout'] = {
                'origin_local_xy_mm': mask_origin.tolist(),
                'pitch_mm': pitch, 'shape_yx': [depth, width],
                'encoding': 'bitset+base64',
                'mask_base64': base64.b64encode(np.packbits(mask.ravel(), bitorder='little').tobytes()).decode('ascii'),
                'clearance_mm': 0., 'frame': frame.tolist(),
                'sampled_target_cells': sampled_target_cells,
                'contact_witness_local_mm': contact_witness,
                'sampling_gap_bound_mm': float(math.sqrt(2.)*pitch)}
            solid['shape_assumption'] = 'soft jaw with sampled part-outline cutout'
            if not np.any(mask) or np.all(mask):
                clamp['status'] = 'no_safe_grip'
    base_clamp = next((c for c in clamp_rows if c.get('setup_id') == base_setup_id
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
    base_region = None
    base_deferred = None
    if base_top is not None:
        base_region = np.empty_like(initial)
        axial_xy = (world_x[None, :]*base_frame[2, 0]+
                    world_y[:, None]*base_frame[2, 1])
        for zi, zv in enumerate(z_values):
            base_region[zi] = initial[zi] & (axial_xy+zv*base_frame[2, 2] <= base_top+1e-8)
            if target is not None:
                base_region[zi] &= ~target[zi]
        base_deferred = base_region.copy()
        payload['workholding'] = {
            'status': 'assumed_base_then_second_setup_removal',
            'setup_1_id': base_setup_id, 'setup_2_id': release_setup_id,
            'jaw_top_local_z_mm': base_top-1., 'base_top_local_z_mm': base_top,
            'base_volume_mm3': None, 'extra_minutes_estimate': None,
            'route_minutes_unchanged': True,
            'original_stock_bbox_mm': original_box.tolist(),
            'assumed_stock_bbox_mm': box.tolist(),
            'voxel_origin_policy': origin_policy,
            'assumed_stock_extension_mm': float(extension_axis[2]) if extension_axis else 0.,
            'assumed_stock_extension_axis_world': (
                (np.eye(3)[extension_axis[0]]*-extension_axis[1]).tolist()
                if extension_axis else None),
            'assumed_extension_volume_mm3': float(
                (np.count_nonzero(initial)-original_stock_cells)*pitch**3),
            'assumed_support_depth_below_target_mm': 5.,
            'meaning': 'Non-target stock below setup-1 jaw top plus 1 mm is retained until setup 2.'}
        payload['limits'].append('Holding base below setup-1 jaw top plus 1 mm is assumed; route machine minutes are unchanged.')
    payload['limits'] = [limit for limit in payload.get('limits', [])
                         if not limit.startswith('Fixture geometry is absent')]
    payload['limits'].append('Fixture solids are assumed from the selected setup; check clamp placement before machining.')
    for setup_row in payload.get('setups', []):
        matching = [c for c in clamp_rows if c['setup_id'] == setup_row.get('id')]
        if matching:
            setup_row['clamp_geometry_status'] = 'assumed; check clamp'
            display_fixtures = []
            for clamp in matching:
                for solid in (clamp.get('solid') or {}).get('fixtures') or []:
                    bounds = np.asarray(solid.get('bbox_mm'), float)
                    if bounds.shape != (2, 3):
                        continue
                    display_fixtures.append({
                        'kind': 'box', 'frame': np.eye(3).tolist(),
                        'center_world_mm': bounds.mean(axis=0).tolist(),
                        'size_mm': (bounds[1]-bounds[0]).tolist(),
                        'assumed': True, 'label': 'check clamp',
                        'shape_assumption': solid.get('shape_assumption'),
                        'local_bbox_mm': solid.get('local_bbox_mm'),
                        'soft_jaw_cutout': solid.get('soft_jaw_cutout'),
                        'no_safe_grip': clamp.get('status') == 'no_safe_grip'})
            setup_row['fixtures'] = display_fixtures
            if any(c.get('status') == 'no_safe_grip' for c in matching):
                setup_row['clamp_geometry_status'] = 'no safe grip at sampled jaw contact band'
    reconstructed = []
    route_setup_ids = {s.get('setup') for s in route if s.get('setup')}
    for sid in sorted(route_setup_ids-set(setup_lookup)):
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
        grid = raster_triangles(np.asarray(triangles), frame, pitch, margin)
        setup_lookup[sid] = (len(setup_lookup), {'id': sid, 'grid': grid})
        reconstructed.append({'setup_id': sid, 'source': 'checker.kernel.raster_triangles on exact STEP triangles',
                              'pitch_mm': pitch, 'frame': frame.tolist(),
                              'height_sha256': hashlib.sha256(np.asarray(grid.height, dtype='<f4').tobytes()).hexdigest(),
                              'input_sha256': result.get('input_sha256')})
    if reconstructed:
        payload.setdefault('provenance', {})['reconstructed_source_route_maps'] = reconstructed
    cache = {}
    tool_maps = shared.setdefault('tool_maps',{}) if shared is not None else {}
    expected_keep = initial.copy()
    operation_maps = []
    first_release_ordinal = next((i for i, row in enumerate(route)
                                  if row.get('setup') == release_setup_id and
                                  str(row.get('type') or '').lower() == 'roughing'), None)
    for ordinal, (source, op) in enumerate(zip(route, payload['operations'])):
        setup_id = source.get('setup')
        tool = _cutter(source, part)
        if tool is None or setup_id not in setup_lookup:
            op['unsupported_reason'] = 'No selected catalogue end mill or retained checker setup for this operation.'
            operation_maps.append(None)
            continue
        si, setup = setup_lookup[setup_id]
        if setup.get('grid') is None:
            operation_maps.append(None)
            continue
        grid = cache.setdefault(si, _coarse_grid(setup['grid'], pitch))
        # Match the checker's stock allowance along the selected spindle axis.
        corners = np.array([[box[i, 0], box[j, 1], box[k, 2]] for i in (0, 1) for j in (0, 1) for k in (0, 1)])
        allowance = float((corners @ grid.frame[2]).max()-grid.top)
        map_key = (si, tuple(grid.frame.ravel()), tuple(grid.origin), grid.pitch,
                   tool.name, tool.stickout, repr(tool.holder_steps), allowance)
        if map_key not in tool_maps:
            tool_maps[map_key] = (_tip_map(grid, tool, allowance),
                                  cutter_envelope(grid, tool, allowance))
        raw_tip, raw_expected = tool_maps[map_key]
        tip = raw_tip
        rough = str(op.get('stage')) == 'rough'
        rest_skin = float((rates.get('roughing') or {}).get('rest_skin_mm') or .15) if rough else 0.
        step_down = float(source.get('ap_mm') or (source.get('basis') or {}).get('ap_mm') or 0.) if rough else 0.
        if rough and step_down <= 0:
            op['unsupported_reason'] = 'Positive catalogue roughing step-down is required.'
            operation_maps.append(None)
            continue
        if rest_skin:
            tip = tip+rest_skin
        if source.get('setup') == base_setup_id and base_top is not None:
            # The actual setup-1 cutter path cannot descend through its grip.
            tip = np.maximum(tip, base_top)
        if ordinal == first_release_ordinal and base_top is not None and step_down > 0:
            stock_top = float((corners @ grid.frame[2]).max())
            if stock_top > grid.top+rest_skin+grid.pitch:
                facing = list(np.arange(stock_top, grid.top+rest_skin, -step_down))
                facing.append(grid.top+rest_skin)
                ordinary = [grid.top-i*step_down for i in range(max(1, int(math.ceil(
                    (grid.top-grid.bottom+2.)/step_down))))]
                source = dict(source, replay_rough_levels_mm=facing+ordinary)
                grid = replace(grid, top=stock_top, dilation_cache={})
                op['assumed_base_facing_levels_mm'] = facing
        # Independent checker-side expected map uses the original kernel,
        # separate from the path-time sweep below.
        expected = raw_expected+rest_skin
        operation_maps.append((si, grid, tool, tip, expected, source, step_down))
        op['unsupported_reason'] = None
    # A full raster centre path is compressed to timestamps; each voxel gets
    # the earliest centre whose cutting profile intersects it. Separate setup
    # fields are omitted because the global field already records route order.
    mill_ops = [m for m in operation_maps if m is not None]
    full_motion = [None] * len(route)
    query_specs = []
    payload.setdefault('provenance', {})['sweep'] = (
        'selected-route ae/ap checker safe-tip raster, full-grid cleanup, wall/floor finish, safe lead-ins and links; '
        'display path thinned, full centre ordering and checker-map hashes retained')
    payload['verdict']['coverage'] = ('selected route incomplete' if len(mill_ops) != len(route)
                                      else 'all selected milling operations have grid sweeps')
    payload['verdict']['animation_collision_verdict'] = 'unknown'
    payload['verdict']['agrees'] = None
    payload['verdict']['notes'] = [note for note in payload['verdict'].get('notes', [])
                                   if not note.startswith('No collision sweep was calculated')]
    payload['verdict'].setdefault('notes', []).append(
        'Paths include deterministic ramps and links; they are visual process reconstructions, not NC commands. '
        'Continuous assembly and undeclared-fixture clearance remains unverified.')
    durations = np.asarray([max(0., float(op.get('cutting_minutes') or op.get('total_minutes') or 0.))
                            for op in payload['operations']], float)
    if part.get('fixed_strategies'):
        # Producer clocks carry physical minutes independently. Reserve an
        # equal tick interval for every operation: tiny/zero-work rows must
        # not round to an empty interval and donate their cells to the next.
        if len(durations)>32766:
            raise ValueError('Too many operations for disjoint uint16 intervals')
        durations[:]=1.
    if not durations.any():
        durations[:] = 1.
    else:
        durations[durations == 0] = max(.001, durations[durations > 0].min()*.01)
    cumulative = np.r_[0., np.cumsum(durations)]/durations.sum()
    phases['prepare_seconds'] = time.perf_counter()-phase_started
    phase_started = time.perf_counter()
    for ordinal, (op, mapped) in enumerate(zip(payload['operations'], operation_maps)):
        if part.get('_strategy_deadline') and time.perf_counter()>part['_strategy_deadline']:
            from .fixed_strategy import PathBudgetExceeded
            raise PathBudgetExceeded('Candidate scoring budget exhausted')
        source = route[ordinal]
        op['time_start_tick'] = 1+min(65533, int(cumulative[ordinal]*65533))
        op['time_end_tick'] = 1+min(65533, int(cumulative[ordinal+1]*65533))
        if mapped is None:
            kind = str(source.get('type') or '').lower()
            if kind in ('drilling', 'threading'):
                path = hole_paths(part, source, op)
                span_ticks = max(1, op['time_end_tick']-op['time_start_tick'])
                for index, point in enumerate(path):
                    point['tick'] = int(op['time_start_tick']+
                                        min(span_ticks-1, index*span_ticks//max(1, len(path))))
                op['path'] = path
                op['path_source'] = 'source-linked feature axis and process axial range'
                op['volumetric_removal_supported'] = False
                if kind == 'threading':
                    op['unsupported_reason'] = ('Thread-form removal is not modelled: the exact CAD core '
                                                'does not contain a resolved flank form.')
                elif not path:
                    op['unsupported_reason'] = ('No source-feature and selected-tool linked drill axis '
                                                'was retained for this operation.')
                elif not source.get('catalogue_id'):
                    op['unsupported_reason'] = ('Source-linked drill axes are displayed, but no selected '
                                                'catalogue drill geometry is available for volumetric removal.')
                else:
                    op['unsupported_reason'] = ('Drill motion is source-linked, but the drill tip/profile '
                                                'is not yet included in the volumetric checker sweep.')
                if kind == 'drilling' and path and source.get('catalogue_id'):
                    drill_row = next((row for row in catalogue.get('tools', [])
                                      if row.get('id') == source['catalogue_id'] and
                                      row.get('kind') == 'drill'), None)
                    angle = drill_row.get('point_angle_deg') if drill_row else None
                    flute = drill_row.get('flute_length_mm') if drill_row else None
                    diameter = drill_row.get('diameter_mm') if drill_row else None
                    if all(value is not None for value in (angle, flute, diameter)) and abs(
                            float(diameter)-float(source.get('diameter_mm') or diameter)) < 1e-4:
                        segments = []
                        segment = []
                        for point in path:
                            if point['kind'] == 'cut':
                                segment.append(point)
                            elif segment:
                                segments.append(segment)
                                segment = []
                        if segment:
                            segments.append(segment)
                        drill_removed = 0
                        drill_target_removed = 0
                        for segment in segments:
                            tip_start = np.asarray([segment[0][key] for key in ('x', 'y', 'z')], float)
                            tip_end = np.asarray([segment[-1][key] for key in ('x', 'y', 'z')], float)
                            direction = tip_end-tip_start
                            direction /= max(np.linalg.norm(direction), 1e-12)
                            extent = float(diameter)/2+float(flute)*np.abs(direction)
                            lower = np.floor((np.minimum(tip_start, tip_end)-extent-origin)/pitch).astype(int)
                            upper = np.ceil((np.maximum(tip_start, tip_end)+extent-origin)/pitch).astype(int)+1
                            lower = np.maximum(0, lower)
                            upper = np.minimum(shape, upper)
                            if np.any(upper <= lower):
                                continue
                            xs = world_x[lower[0]:upper[0]]
                            ys = world_y[lower[1]:upper[1]]
                            zs = z_values[lower[2]:upper[2]]
                            zz, yy, xx = np.meshgrid(zs, ys, xs, indexing='ij')
                            xyz = np.stack((xx, yy, zz), axis=-1)
                            hit = drill_swept_mask(xyz, direction, tip_start, tip_end,
                                                   diameter, flute, angle)
                            block = (slice(lower[2], upper[2]), slice(lower[1], upper[1]),
                                     slice(lower[0], upper[0]))
                            new = hit & initial[block] & (removed[block] == RETAINED)
                            if not np.any(new):
                                continue
                            fraction = drill_contact_fraction(xyz, direction, tip_start, tip_end,
                                                               diameter, flute, angle)
                            start_tick = int(segment[0]['tick'])
                            end_tick = int(segment[-1]['tick'])
                            raw_events = np.clip(start_tick+np.nan_to_num(fraction, nan=1.)*
                                                 max(1, end_tick-start_tick), 1, 65534)
                            events = (start_tick+((raw_events.astype(np.uint32)-start_tick)//
                                                  TIME_QUANTUM_TICKS)*TIME_QUANTUM_TICKS).astype(np.uint16)
                            removed[block][new] = events[new]
                            drill_removed += int(np.count_nonzero(new))
                            if target is not None:
                                drill_target_removed += int(np.count_nonzero(new & target[block]))
                        op['removed_cells'] = drill_removed
                        op['target_cells_removed'] = drill_target_removed if target is not None else None
                        op['volumetric_removal_supported'] = True
                        op['drill_profile_source'] = 'selected catalogue point angle, diameter and flute length'
                        op['unsupported_reason'] = None
                        if drill_target_removed:
                            payload['collisions'].append({
                                'operation_id': op['id'], 'component': 'cutter', 'against': 'part',
                                'point_mm': [float(v) for v in tip_end], 'color': 'red',
                                'detail': f'{drill_target_removed} target voxel centres removed by selected drill.'})
                    else:
                        op['unsupported_reason'] = ('Selected drill lacks a matching catalogue diameter, '
                                                    'flute length or published point angle.')
            elif kind.startswith('turning'):
                op.pop('motion_clock', None)
                turn_result = dict(result)
                turn_result['triangles'] = triangles
                turn_part = dict(part)
                turn_part['stock'] = dict(stock, **{key: value for key, value in (part.get('stock') or {}).items()
                                                    if key not in stock})
                turning_rates = rates.get('turning') or {}
                if str(op.get('stage')) == 'rough':
                    turn_allowance = turning_rates.get('radial_stock_left_mm')
                    if turn_allowance is None:
                        turn_allowance = source.get('allowance_mm')
                    if turn_allowance is None:
                        turn_allowance = next((row.get('allowance_mm') for row in route[ordinal+1:]
                                               if str(row.get('type') or '').startswith('turning') and
                                               row.get('allowance_mm') is not None), None)
                    if turn_allowance is None:
                        op['turning_allowance_status'] = 'unknown; roughing radial stock allowance absent'
                        turn_allowance = 0.
                else:
                    turn_allowance = 0.
                turn_allowance = float(turn_allowance)
                if not math.isfinite(turn_allowance) or turn_allowance < 0:
                    raise ValueError(f'Invalid selected turning allowance for {op.get("id")}')
                turn_source = dict(source, allowance_mm=turn_allowance, replay_pitch_mm=pitch)
                turning = turning_path(turn_part, turn_result, turn_source, op)
                path = turning.get('path') or []
                span_ticks = max(1, op['time_end_tick']-op['time_start_tick'])
                # Ticks follow the displayed pass stream, including retracts
                # and rapids.  Repeated profile passes therefore remain
                # chronological instead of collapsing onto one axial tick.
                for index, point in enumerate(path):
                    point['tick'] = float(op['time_start_tick'] +
                                          (index / max(1, len(path)-1)) * span_ticks)
                op['path'] = path
                op['turning_profile'] = {key: value for key, value in turning.items() if key != 'path'}
                op['turning_profile']['radial_allowance_mm'] = turn_allowance
                feed = op.get('feed_mm_min') or source.get('feed_mm_min') or (source.get('basis') or {}).get('feed_mm_min')
                if feed and float(feed) > 0 and path:
                    feed_length = 0.
                    previous = None
                    for point in path:
                        if point.get('kind') == 'cut':
                            if previous is not None and previous.get('kind') == 'cut' and previous.get('pass_index') == point.get('pass_index'):
                                feed_length += float(np.linalg.norm(np.asarray([point[k]-previous[k] for k in ('x', 'y', 'z')])))
                        previous = point
                    estimated = feed_length / float(feed)
                    op['turning_feed_path_mm'] = feed_length
                    op['turning_feed_time_min'] = estimated
                    planned = op.get('cutting_minutes')
                    if planned and abs(estimated-float(planned)) > max(.05, .2*float(planned)):
                        op['turning_time_mismatch'] = {
                            'planned_cutting_min': float(planned), 'path_feed_min': estimated,
                            'reason': 'Pass feed distance at selected feed differs from planner cutting time.'}
                op['volumetric_removal_supported'] = False
                op['unsupported_reason'] = turning.get('missing_reason') or (
                    'Turning profile is displayed, but insert-swept stock removal is unverified.')
                if len(path) >= 2 and turning.get('axis') and turning.get('axis_origin_mm'):
                    axial_values = [float(row['axial_mm']) for row in path if row.get('kind') == 'cut']
                    if len(axial_values) >= 2:
                        axis = np.asarray(turning['axis'], float)
                        axis_origin = np.asarray(turning['axis_origin_mm'], float)
                        cut_cells = 0
                        cut_target = 0
                        for pass_index in range(int(turning.get('pass_count') or 0)):
                            cuts = [p for p in path if p.get('kind') == 'cut' and p.get('pass_index') == pass_index]
                            if len(cuts) < 2:
                                continue
                            pass_axial = np.asarray([float(p['axial_mm']) for p in cuts])
                            pass_radius = [float(p['target_radius_mm']) for p in cuts]
                            sort = np.argsort(pass_axial)
                            pass_ticks = np.asarray([float(p['tick']) for p in cuts])
                            for zi, zv in enumerate(z_values):
                                yyw, xxw = np.meshgrid(world_y, world_x, indexing='ij')
                                xyz = np.stack((xxw, yyw, np.full_like(xxw, zv)), axis=-1)
                                if cuts[0].get('pass_kind') == 'face':
                                    from .turning_face import facing_contact
                                    hit, event = facing_contact(xyz, axis, axis_origin, cuts)
                                    keep = ~hit
                                else:
                                    keep = turning_remaining_mask(xyz, axis, axis_origin,
                                                                  pass_axial, pass_radius,
                                                                  internal=bool(turning.get('internal')))
                                new = initial[zi] & (removed[zi] == RETAINED) & ~keep
                                axial_at = np.sum((xyz-axis_origin)*axis, axis=-1)
                                grip_lo, grip_hi = turning['grip_axial_interval_mm']
                                jaw_guard = float(turning['jaw_clearance_axial_mm'])
                                new &= ~((axial_at >= grip_lo-jaw_guard) &
                                         (axial_at <= grip_hi+jaw_guard))
                                if target is not None:
                                    cut_target += int(np.count_nonzero(new & target[zi]))
                                    new &= ~target[zi]
                                if not np.any(new):
                                    continue
                                if cuts[0].get('pass_kind') != 'face':
                                    event = np.interp(axial_at, pass_axial[sort], pass_ticks[sort])
                                events = np.clip(np.ceil(event), op['time_start_tick']+1,
                                                 op['time_end_tick']-1).astype(np.uint16)
                                removed[zi][new] = events[new]
                                cut_cells += int(np.count_nonzero(new))
                        op['turning_profile']['clock'] = 'cut_pass_contact_v1'
                        op['removed_cells'] = cut_cells
                        op['target_cells_removed'] = 0 if target is not None else None
                        op['target_cells_intersected'] = cut_target if target is not None else None
                        op['volumetric_removal_supported'] = True
                        op['unsupported_reason'] = None
                        op['turning_removal_source'] = 'exact STEP radial profile and selected round-stock axis'
                        if cut_target:
                            payload['collisions'].append({
                                'operation_id': op['id'], 'component': 'cutter', 'against': 'part',
                                'point_mm': [float(v) for v in axis_origin], 'color': 'red',
                                'detail': f'{cut_target} target voxel centres intersect the conservative cut profile; retained.'})
            else:
                op.setdefault('path', [])
            continue
        si, grid, tool, tip, expected, source, step_down = mapped
        clamp = next((row for row in clamp_rows if row.get('setup_id') == source.get('setup')), None)
        for contact in _clamp_contacts(grid, tip, tool, source, clamp):
            payload['collisions'].append({
                'operation_id': op.get('id'), 'setup_id': source.get('setup'),
                'category': 'clamp', 'against': 'clamp',
                'severity': 'check clamp', 'color': 'yellow',
                'assumed': True, 'fixture_type': clamp.get('type') if clamp else None,
                'detail': 'Sampled cutter-centre assembly envelope overlaps assumed clamp.',
                **contact})
        rows, cols = tip.shape
        yy, xx = np.indices(tip.shape)
        tick_span = max(1, op['time_end_tick']-op['time_start_tick'])
        if part.get('fixed_strategies'):
            # Only the chosen producer path is used. Retain a simple complete
            # centre order for occupancy queries; do not build/compress a
            # disposable legacy raster path for every scoring candidate.
            reference_order=np.arange(rows*cols,dtype=np.uint32).reshape(rows,cols)
            recovered_path={'path':[],'path_spec':None,'full_path_centres':rows*cols,
                'order':reference_order,'order_span':rows*cols,
                'nlevels':max(1,int(math.ceil((grid.top-grid.bottom+2.)/step_down))) if step_down else 1}
        else:
            recovered_path = milling_path(tip, grid, source,
                                          start_tick=op['time_start_tick'],
                                          end_tick=op['time_end_tick'])
        op['path'] = recovered_path['path']
        op['full_path_spec'] = recovered_path['path_spec']
        op['full_path_centres'] = recovered_path['full_path_centres']
        op['path_source'] = 'selected-route ae/ap checker safe-tip raster with safe links and ramps'
        op['path_sample_start'] = int(op['time_start_tick'])
        order = recovered_path['order']
        order_span = recovered_path['order_span']
        nlevels = recovered_path['nlevels']
        full_motion[ordinal] = {'grid': grid, 'tip': tip, 'tool': tool,
                                'source': source, 'order': order,
                                'order_span': order_span, 'step_down': step_down,
                                'start_tick': op['time_start_tick'],
                                'tick_span': tick_span}
        # Profile layers are swept at every admitted full-raster centre. The
        # thinned displayed path retains the same ordered lead-ins and links.
        layers = profile_layers(tool, grid.pitch)
        reference_floors = _reference_floor(tip, grid, layers) if part.get('fixed_strategies') else None
        swept_cache = {}
        query_specs.append({'grid': grid, 'tip': tip, 'expected': expected,
                            'layers': layers, 'step_down': step_down,
                            'rough_levels': source.get('replay_rough_levels_mm'),
                            'order': order, 'start_tick': op['time_start_tick'],
                            'tick_span': tick_span, 'order_span': order_span,
                            'tree_cache': OrderedDict(),
                            'centres_xy': np.column_stack((
                                (grid.origin[0]+xx.ravel()*grid.pitch),
                                (grid.origin[1]+yy.ravel()*grid.pitch)))})
        cardinal_axis = bool(np.max(np.abs(grid.frame[2])) > 1-1e-7)
        if not cardinal_axis:
            op['axial_sampling_note'] = 'Oblique setup axial layers quantized conservatively to the replay pitch.'
        op_target_removed = 0
        op_target_witness = None
        op_removed = 0
        op_event_ticks = []
        # Evaluate every stock cell. The checker envelope is used only for the
        # independent expected integration; removal is a disk sweep of path
        # centres admitted by the actual tip positions and cutter profile.
        # A cardinal side setup can be sliced in its own axial direction.
        # Views retain the same world cells, avoiding a scan of every axial
        # bin in every world-Z slice. Oblique setups keep the original order.
        world_axes = [2, 1, 0]
        sliced_axis = int(np.argmax(np.abs(grid.frame[2]))) if cardinal_axis else 2
        swap_axis = 2-sliced_axis
        world_axes[0], world_axes[swap_axis] = world_axes[swap_axis], world_axes[0]
        view = lambda field: None if field is None else np.swapaxes(field, 0, swap_axis)
        init_view, removed_view, expected_view = map(view, (initial, removed, expected_keep))
        target_view, base_view = map(view, (target, base_region))
        world_values = (world_x, world_y, z_values)
        footprints=shared.setdefault('footprints',{}) if shared is not None and part.get('fixed_strategies') else None
        footprint_key=(stock_key,tuple(grid.frame.ravel()),tuple(grid.origin),grid.pitch,grid.top,
                       step_down,repr(source.get('replay_rough_levels_mm')),repr(layers),
                       base_top if source.get('setup')==base_setup_id else None,
                       hashlib.sha256(tip.tobytes()+expected.tobytes()).hexdigest())
        cached_footprint=footprints.get(footprint_key) if footprints is not None else None
        record_hit=np.zeros_like(initial) if footprints is not None and cached_footprint is None else None
        record_expected=np.zeros_like(initial) if record_hit is not None else None
        hit_view,expected_hit_view=map(view,(record_hit,record_expected))
        rr, cc = np.meshgrid(world_values[world_axes[1]], world_values[world_axes[2]], indexing='ij')
        for zi, zv in enumerate([] if cached_footprint is not None else world_values[sliced_axis]):
            coordinates = [None, None, None]
            coordinates[world_axes[0]] = np.full_like(rr, zv)
            coordinates[world_axes[1]], coordinates[world_axes[2]] = rr, cc
            world = np.stack(coordinates, axis=-1)
            local = world @ grid.frame.T
            ij = np.rint((local[..., :2]-grid.origin)/grid.pitch).astype(np.int32)
            valid = ((ij[..., 0]>=0)&(ij[..., 0]<cols)&(ij[..., 1]>=0)&(ij[..., 1]<rows))
            ii = np.clip(ij[..., 0], 0, cols-1)
            jj = np.clip(ij[..., 1], 0, rows-1)
            axial = local[..., 2]
            hit = np.zeros_like(valid)
            events = np.full(valid.shape, RETAINED, np.uint16)
            # Every target stock cell is grouped by its own spindle-coordinate
            # layer. This matters when a side setup is viewed on world Z slices.
            bins = (np.rint(axial*1e8).astype(np.int64) if cardinal_axis else
                    np.floor((axial-1e-8)/grid.pitch).astype(np.int64))
            for level in np.unique(bins[valid & init_view[zi]]):
                if level not in swept_cache:
                    axial_level = float(level)/1e8 if cardinal_axis else float(level)*grid.pitch
                    if reference_floors is not None:
                        present = _reference_presence(reference_floors, grid, step_down, axial_level,
                            source.get('replay_rough_levels_mm'))
                        swept_cache[level] = np.where(present, op['time_start_tick']+1, RETAINED).astype(np.uint16)
                    else:
                        swept_cache[level] = _swept_level(
                            tip, grid, layers, step_down, order, op['time_start_tick'],
                            tick_span, axial_level, order_span,
                            source.get('replay_rough_levels_mm'))
                belonging = valid & (bins == level) & init_view[zi]
                sampled = swept_cache[level][jj[belonging], ii[belonging]]
                events[belonging] = sampled
                hit[belonging] = sampled != RETAINED
            if base_region is not None and source.get('setup') == base_setup_id:
                hit &= ~base_view[zi]
            new = hit & (removed_view[zi] == RETAINED)
            if base_region is not None and source.get('setup') == base_setup_id:
                new &= ~base_view[zi]
            op_removed += int(np.count_nonzero(new))
            if target is not None:
                cut_target = new & target_view[zi]
                count_target = int(np.count_nonzero(cut_target))
                op_target_removed += count_target
                if count_target and op_target_witness is None:
                    row, col = np.argwhere(cut_target)[0]
                    op_target_witness = world[row, col].astype(float).tolist()
            removed_view[zi][new] = events[new]
            if np.any(new):
                op_event_ticks.append(events[new].astype(np.uint32))
            expected_view[zi] &= ~(valid & (axial > expected[jj, ii]+1e-8))
            if hit_view is not None:
                hit_view[zi]=hit
                expected_hit_view[zi]=valid & (axial > expected[jj,ii]+1e-8)
        if cached_footprint is not None:
            hit=np.unpackbits(cached_footprint[0],count=initial.size).reshape(initial.shape).astype(bool)
            expected_hit=np.unpackbits(cached_footprint[1],count=initial.size).reshape(initial.shape).astype(bool)
            new=hit & (removed==RETAINED)
            op_removed=int(np.count_nonzero(new))
            if target is not None:
                cut_target=new & target
                op_target_removed=int(np.count_nonzero(cut_target))
                if op_target_removed:
                    k,j,i=np.argwhere(cut_target)[0]
                    op_target_witness=(origin+(np.array([i,j,k])+.5)*pitch).tolist()
            removed[new]=op['time_start_tick']+1
            expected_keep &= ~expected_hit
        elif record_hit is not None:
            packed=(np.packbits(record_hit),np.packbits(record_expected))
            while footprints and sum(a.nbytes+b.nbytes for a,b in footprints.values())+sum(x.nbytes for x in packed)>128_000_000:
                footprints.pop(next(iter(footprints)))
            footprints[footprint_key]=packed
        op['removed_cells'] = op_removed
        if part.get('fixed_strategies'):
            route[ordinal]['removed_cells'] = op_removed
        op['target_cells_removed'] = op_target_removed if target is not None else None
        if part.get('fixed_strategies'):
            from .strategy_replay import build_operation_path
            chosen, positions, timed, audit = build_operation_path(
                op, source, grid, tip, tool, layers, model, removed, origin, pitch,
                admission=part.get('centre_admission', 'legacy'),
                timing_only=bool(part.get('_strategy_timing_only')), path_cache=part.get('_strategy_path_cache'))
            if timed is not None:
                removed.ravel()[positions] = timed
            full_motion[ordinal]['timed_path'] = chosen
            op.update({k: chosen[k] for k in ('strategy', 'strategy_id', 'strategy_axis')})
            op['strategy_path'] = chosen['encoded']
            op.pop('full_path_spec', None)
            op['path_timing'] = {k: v for k, v in chosen['timing'].items() if k != 'records'}
            op['path_audit'] = audit
            op['cutting_minutes'] = chosen['timing'].get('cutting_minutes', 0.)
            op['total_minutes'] = chosen['timing']['total_minutes']
            op['path_source'] = 'fastest suitable path over work-bearing admitted centres'
            op['full_path_centres'] = chosen['work_centres']
            op['motion_clock'] = [[0., 0.], [1., 1.]]
            path = []
            for primitive, record in zip(chosen['primitives'], chosen['timing']['records']):
                world = np.asarray(primitive['end_mm']) @ grid.frame
                tick = op['time_start_tick']+(op['time_end_tick']-op['time_start_tick'])*record['end_min']/max(op['total_minutes'], 1e-12)
                path.append(dict(zip(('x', 'y', 'z'), map(float, world)), kind=primitive['motion'], tick=int(tick)))
            # Display witness only; the compact producer path is authoritative.
            op['path'] = path[::max(1, int(math.ceil(len(path)/360)))]
            if path and op['path'][-1] != path[-1]:
                op['path'].append(path[-1])
            route[ordinal].update({k: op[k] for k in ('strategy', 'strategy_id', 'strategy_axis')})
            route[ordinal].update(cutting_min=op['cutting_minutes'],
                rapid_min=chosen['timing'].get('rapid_minutes', 0.),
                plunge_min=chosen['timing'].get('plunge_minutes', 0.),
                path_time_certified=True, path_length_mm=chosen['length_mm'],
                path_time_source='fastest suitable admitted-centre polyline',
                automatic_path_key=chosen['automatic_path_key'])
        elif op_removed:
            # A compact audit of the same event clock consumed by the viewer.
            # It makes chronology testable without serialising one field per
            # frame and prevents a late sweep from being mistaken for an
            # instantaneous removal.
            op_events = np.concatenate(op_event_ticks) if op_event_ticks else np.empty(0, dtype=np.uint32)
            lo, hi = int(op['time_start_tick']), int(op['time_end_tick'])
            op_events = op_events[(op_events >= lo) & (op_events < hi)]
            knots = _motion_clock(op_events, lo, hi)
            op['motion_clock'] = knots
            full_motion[ordinal]['motion_clock'] = knots
            # Operation intervals are disjoint. Only cells first removed in
            # this interval are transformed; earlier cuts keep their clock.
            affected = initial & (removed >= lo) & (removed < hi)
            removed[affected] = _clock_ticks(removed[affected], lo, hi, knots)
            op_events = _clock_ticks(op_events, lo, hi, knots)
            for point in op['path']:
                point['tick'] = int(_clock_ticks(point['tick'], lo, hi, knots))
            progress = {}
            for fraction in (0.25, 0.5, 0.75):
                cut = lo + fraction * max(1, hi - lo)
                progress[str(int(fraction * 100))] = {
                    'tick': int(cut),
                    'removed_cells': int(np.count_nonzero(op_events <= cut)),
                    'removed_volume_mm3': float(np.count_nonzero(op_events <= cut) * pitch ** 3),
                }
            op['removal_progress'] = progress
            op['real_volume_completion_tick'] = int(np.max(op_events)) if op_events.size else None
            op['real_volume_not_before_80pct'] = bool(
                not op_events.size or np.max(op_events) >= lo + .8 * max(1, hi - lo))
        if op_target_removed:
            payload['collisions'].append({
                'operation_id': op.get('id'), 'setup_id': source.get('setup'),
                'category': 'part', 'against': 'part', 'component': 'cutter',
                'point_mm': op_target_witness, 'detail': 'A target voxel centre was removed by the sweep.',
                'severity': 'target cell removed', 'color': 'red',
                'sampled_target_cells': op_target_removed})
    if part.get('fixed_strategies'):
        if part.get('_prune_empty_strategy_operations'):
            keep=[i for i,(source,op) in enumerate(zip(route,payload['operations']))
                  if source.get('type') not in ('roughing','milling') or op.get('removed_cells')!=0]
            payload['omitted_empty_operation_ids']=[op['id'] for i,op in enumerate(payload['operations']) if i not in keep]
            route[:]=[route[i] for i in keep]
            payload['operations']=[payload['operations'][i] for i in keep]
            full_motion=[full_motion[i] for i in keep]
            # _route returns a shallow list copy. Publish the filtered list
            # before totals/signature are recomputed, retaining row identity.
            selected_id=part.get('selected_machine_route')
            selected=next((r for r in part.get('machine_routes',[]) if r.get('id')==selected_id),None)
            if selected is not None:
                selected['operations']=route
        from .strategy_replay import finalize_path_times
        finalize_path_times(part, payload, rates)
        if part.get('_strategy_timing_only'):
            payload['calculation']['seconds']=time.perf_counter()-started
            payload['calculation']['timing_only']=True
            return payload
    if base_deferred is not None:
        base_volume = float(np.count_nonzero(base_deferred)*pitch**3)
        payload['workholding']['base_volume_mm3'] = base_volume
        first_release = next((source for source in route
                              if source.get('setup') == release_setup_id and
                              str(source.get('type') or '').lower() in ('milling', 'roughing')), {})
        mrr = float(first_release.get('mrr_mm3_min') or
                    (first_release.get('basis') or {}).get('mrr_mm3_min') or 0.)
        mrr_basis = 'first setup-2 source MRR mm3/min'
        if mrr <= 0:
            feed = float(first_release.get('feed_mm_min') or 0.)
            ap = float(first_release.get('ap_mm') or 0.)
            ae = float(first_release.get('ae_mm') or 0.)
            mrr = feed*ap*ae
            mrr_basis = 'assumed full-engagement feed × axial depth × radial width, mm3/min'
        payload['workholding']['extra_minutes_estimate'] = (base_volume/mrr if mrr > 0 else None)
        payload['workholding']['estimate_basis'] = (mrr_basis if mrr > 0
                                                   else 'unavailable; no source MRR')
        payload['workholding']['base_removed_in_setup_2_mm3'] = float(np.count_nonzero(
            base_deferred & (removed != RETAINED))*pitch**3)
        if payload['workholding']['base_removed_in_setup_2_mm3']+1e-8 < base_volume:
            payload['workholding']['status'] = 'no_safe_grip_or_base_removal_incomplete'
            payload['limits'].append('Assumed base is not fully removed by selected setup-2 cutter sweep; safe grip is unverified.')
    # Check source-linked non-cutting assembly cylinders at timed full-path
    # poses and interpolated lead-ins/links. The helper reports time-budget and
    # missing-catalogue coverage explicitly instead of inferring dimensions.
    phases['paths_and_removal_seconds'] = time.perf_counter()-phase_started
    phase_started = time.perf_counter()
    remaining_contact_seconds = max(.1, 54.5 - (time.perf_counter()-started))
    contact_budget_per_operation = max(.1 if part.get('fixed_strategies') else 0.,
        min(2., remaining_contact_seconds/max(1, len(route))))
    contact_input = [dict(op, catalogue_id=source.get('catalogue_id'))
                     for op, source in zip(payload['operations'], route)]
    contact_result = assembly_contacts(
        contact_input, route, catalogue, fixture_setups, initial, removed, origin, pitch,
        target=target, clamps=clamp_rows, full_motion=full_motion,
        max_contacts=1000, max_poses=50_000,
        time_budget_seconds=contact_budget_per_operation)
    payload['collisions'].extend(contact_result['collisions'])
    payload['verdict']['assembly_coverage'] = contact_result['coverage']
    # Rapid witness tips are checked against the stock state at their route
    # ticks. Full cutter-centre poses were checked against clamp envelopes
    # above; continuous links and undeclared fixtures remain unverified.
    for op in payload['operations']:
        rapid_contacts = 0
        rapid_witness = None
        for point in op.get('path') or []:
            if point.get('kind') != 'rapid':
                continue
            xyz = np.asarray([point.get('x'), point.get('y'), point.get('z')], float)
            ijk = np.floor((xyz-origin)/pitch).astype(int)
            if np.any(ijk < 0) or np.any(ijk >= shape):
                continue
            cell = tuple(ijk[::-1])
            at = int(removed[cell])
            if initial[cell] and (at == int(RETAINED) or at > int(point.get('tick') or 0)):
                rapid_contacts += 1
                if rapid_witness is None:
                    rapid_witness = [float(point[k]) for k in ('x', 'y', 'z')]
        if rapid_contacts:
            payload['collisions'].append({'operation_id': op.get('id'),
                                          'setup_id': op.get('setup_id'),
                                          'category': 'stock', 'against': 'stock',
                                          'component': 'cutter',
                                          'point_mm': rapid_witness,
                                          'detail': 'Rapid witness tip occupies stock at this route tick.',
                                          'severity': 'rapid tip in stock',
                                          'color': 'red', 'sampled_rapid_points': rapid_contacts})
    payload['verdict']['collision_coverage'] = (
        'catalogue assembly components versus timed remaining stock and assumed fixture solids '
        'along admitted full cutter centres and pitch-sampled ramps/links; per-operation '
        'truncation and unknown dimensions reported in assembly_coverage')
    red_contacts = [row for row in payload['collisions']
                    if row.get('against') == 'stock' or
                    (row.get('against') == 'part' and row.get('component') != 'cutter')]
    yellow_contacts = [row for row in payload['collisions']
                       if row.get('against') in ('clamp', 'fixture')]
    checker_statement = str(payload['verdict'].get('checker_verdict') or '')
    payload['verdict']['collision_comparison'] = {
        'checker_statement': checker_statement,
        'sampled_stock_or_part_contacts': len(red_contacts),
        'assumed_fixture_contacts': len(yellow_contacts),
        'same_claim_supported': False,
        'reason': ('Sampled red stock/part contact conflicts with the checker statement; '
                   'assembly geometry or path chronology needs review.'
                   if red_contacts and 'can be made' in checker_statement.lower() else
                   'Incomplete component, fixture or path sampling prevents an equivalent collision verdict.')}
    phases['contacts_seconds'] = time.perf_counter()-phase_started
    phase_started = time.perf_counter()
    removed[~initial] = np.uint16(0)
    remaining = initial & (removed == RETAINED)
    expected_grid_volume = float(np.count_nonzero(expected_keep)*pitch**3)
    replay_volume = float(np.count_nonzero(remaining)*pitch**3)
    target_removed = int(np.count_nonzero(target & initial & (removed != RETAINED))) if target is not None else None
    target_deep_erosion = (int(np.count_nonzero(ndi.binary_erosion(target, iterations=1,
                                     border_value=0) & initial & (removed != RETAINED)))
                           if target is not None else None)
    original_checker_pitch = min((float(row['grid'].pitch) for row in setups
                                  if row.get('grid') is not None), default=pitch)
    target_depth = (removed_target_cell_depth(initial, remaining, target,
                    np.asarray(triangles), origin, pitch, original_checker_pitch)
                    if target is not None else {'status': 'indeterminate',
                                                 'deep_target_cells': None})
    target_deep = target_depth.get('deep_target_cells')
    part_volume = float(model.get('volume_mm3') or (part.get('geometry') or {}).get('volume_mm3') or 0.)
    expected_residual = float(np.count_nonzero(expected_keep & ~target)*pitch**3) if target is not None else None
    independent_residual = None
    if target is not None and not is_round:
        selected_setups = {}
        for mapped in operation_maps:
            if mapped is None:
                continue
            si, grid, _tool, _tip, envelope, _source, _step = mapped
            if si not in selected_setups:
                selected_setups[si] = {'grid': grid, 'envelope': envelope.copy()}
            else:
                np.minimum(selected_setups[si]['envelope'], envelope,
                           out=selected_setups[si]['envelope'])
        if selected_setups:
            checker_rows = []
            for row in selected_setups.values():
                row['relaxed_envelope'] = ndi.minimum_filter(row['envelope'], size=3)
                checker_rows.append(row)
            checker_model = dict(model)
            checker_model['stock_bbox_mm'] = box.tolist()
            # Keep the independent checker reference on its original setup
            # lattice even when the displayed stock field uses finer cells.
            checker_pitch = min(float(row['grid'].pitch) for row in checker_rows)
            independent_residual = remaining_material(
                checker_model, np.asarray(triangles), checker_rows,
                pitch=checker_pitch, allowance=0.)
    robust_residual = (float(independent_residual['volume_mm3'])
                       if independent_residual is not None else None)
    expected_volume = part_volume+robust_residual if robust_residual is not None else None
    difference = abs(replay_volume-expected_volume)/part_volume*100 if part_volume and expected_volume is not None else None
    volume = payload['calculation']['volume_check']
    full_milling_reference = len(mill_ops) == len(route)
    volume.update(checker_mm3=expected_volume, expected_mm3=expected_volume,
                  checker_grid_mm3=expected_grid_volume if full_milling_reference else None,
                  checker_grid_partial_milling_mm3=(expected_grid_volume
                                                    if not full_milling_reference else None),
                  replay_vs_checker_grid_pct=(abs(replay_volume-expected_grid_volume)/part_volume*100
                                              if part_volume and full_milling_reference else None),
                  selected_route_residual_mm3=robust_residual,
                  selected_route_discrete_outside_target_mm3=expected_residual,
                  checker_selected_raw_residual_mm3=(float(independent_residual['raw_discrete_volume_mm3'])
                                                    if independent_residual is not None else None),
                  checker_selected_uncertain_skin_mm3=(float(independent_residual['uncertain_skin_volume_mm3'])
                                                       if independent_residual is not None else None),
                  checker_residual_method=('checker.volume.remaining_material with selected-route envelope union'
                                           if full_milling_reference else
                                           'partial milling envelope union; non-milling operations unverified'),
                  replay_mm3=replay_volume, relative_difference_pct=difference,
                  within_2_percent=(difference < 2 if difference is not None else None),
                  target_cells_removed=target_removed,
                  target_cells_removed_beyond_one_cell=target_deep,
                  target_cells_removed_one_cell_erosion_diagnostic=target_deep_erosion,
                  target_cell_depth_check=target_depth,
                  target_grid_volume_mm3=float(np.count_nonzero(target)*pitch**3) if target is not None else None,
                  part_volume_mm3=part_volume,
                  method='selected-route checker envelopes versus full raster cutter-centre sweep')
    volume['comparison_complete'] = bool(len(mill_ops) == len(route) and target is not None)
    volume['grid_acceptance'] = bool(
        volume['comparison_complete'] and volume['within_2_percent'] is True and
        target_depth.get('status') == 'complete' and target_deep == 0)
    volume['grid_acceptance_basis'] = (
        'Decoded raw remaining stock versus CAD plus robust selected checker residual; '
        'removed target-cell centers measured against retained exact STEP triangles '
        'at the original checker-cell depth threshold.')
    volume['pass_claim'] = None
    volume['pass_claim_basis'] = ('discrete raw-volume and target-cell checks only; '
                                  'continuous clearance and fixture collision unverified')
    if target is not None and part_volume > 0:
        def query_fields(points):
            points = np.asarray(points, float)
            present = np.all((points >= box[0]) & (points <= box[1]), axis=1)
            if is_round:
                axis = np.asarray(stock['axis'], float)
                center = np.asarray(stock['center_mm'], float)
                delta = points-center
                axial_stock = delta @ axis
                radial = delta-axial_stock[:, None]*axis
                present &= ((np.abs(axial_stock) <= float(stock['length_mm'])/2.) &
                            (np.einsum('ij,ij->i', radial, radial) <=
                             (float(stock['diameter_mm'])/2.)**2))
            replay = present.copy()
            checker = present.copy()
            for spec in query_specs:
                grid = spec['grid']
                local = points @ grid.frame.T
                ij = np.rint((local[:, :2]-grid.origin)/grid.pitch).astype(np.int32)
                rows, cols = spec['tip'].shape
                valid = ((ij[:, 0] >= 0) & (ij[:, 0] < cols) &
                         (ij[:, 1] >= 0) & (ij[:, 1] < rows) & present)
                if not np.any(valid):
                    continue
                ii = np.clip(ij[:, 0], 0, cols-1)
                jj = np.clip(ij[:, 1], 0, rows-1)
                axial = local[:, 2]
                checker &= ~(valid & (axial > spec['expected'][jj, ii]+1e-8))
                cardinal = bool(np.max(np.abs(grid.frame[2])) > 1-1e-7)
                bins = (np.rint(axial*1e8).astype(np.int64) if cardinal else
                        np.floor((axial-1e-8)/grid.pitch).astype(np.int64))
                for level in np.unique(bins[valid & replay]):
                    axial_level = float(level)/1e8 if cardinal else float(level)*grid.pitch
                    chosen = np.flatnonzero(valid & replay & (bins == level))
                    if not len(chosen):
                        continue
                    local_xy = local[chosen, :2]
                    cut = np.zeros(len(chosen), bool)
                    for layer_index, (radius, offset) in enumerate(spec['layers']):
                        if spec['step_down']:
                            if spec['rough_levels'] is not None:
                                candidate = [v for v in spec['rough_levels']
                                             if v <= axial_level-offset+1e-8]
                                active = (spec['tip'] <= candidate[0]+grid.pitch*.5
                                          if candidate else np.zeros_like(spec['tip'], bool))
                            else:
                                level_index = max(0, int(math.ceil(
                                    (grid.top-(axial_level-offset))/spec['step_down']-1e-8)))
                                height = grid.top-level_index*spec['step_down']
                                active = spec['tip'] <= height+grid.pitch*.5
                        else:
                            active = spec['tip']+offset <= axial_level+1e-8
                        key = (int(level), layer_index)
                        trees = spec['tree_cache']
                        if key not in trees:
                            # A raster traverses between adjacent admitted
                            # cutter centres. Quarter-point samples cover the
                            # continuous straight cut rather than treating
                            # poses as isolated stationary disks.
                            coords = spec['centres_xy'][active.ravel()]
                            adjacent = active[:, :-1] & active[:, 1:]
                            if np.any(adjacent):
                                rows_a, cols_a = np.nonzero(adjacent)
                                x0 = grid.origin[0]+cols_a*grid.pitch
                                y0 = grid.origin[1]+rows_a*grid.pitch
                                interior = np.column_stack((
                                    (x0[:, None]+grid.pitch*np.asarray([.25, .5, .75])).ravel(),
                                    np.repeat(y0, 3)))
                                coords = np.concatenate((coords, interior), axis=0)
                            trees[key] = cKDTree(coords) if len(coords) else None
                            if len(trees) > 2:
                                trees.popitem(last=False)
                        tree = trees[key]
                        if tree is not None:
                            distances, _ = tree.query(local_xy, k=1,
                                                      distance_upper_bound=radius+1e-10)
                            cut |= np.isfinite(distances)
                    replay[chosen] &= ~cut
            return present, replay, checker

        volume['boundary_quadrature'] = integrate_boundary(
            initial, remaining, expected_keep, triangles, origin, pitch,
            part_volume, max_seconds=max(1., min(float(quadrature_seconds),
                                                55. - (time.perf_counter()-started))),
            target_mask=target, query_fields=query_fields)
        fine = volume['boundary_quadrature']['fine']
        if fine and expected_volume is not None:
            refined = fine[-1]['replay_cad_corrected_mm3']
            volume['replay_refined_mm3'] = refined
            volume['refined_vs_checker_robust_pct'] = abs(refined-expected_volume)/part_volume*100
            volume['deep_target_gouge_mm3'] = fine[-1].get('deep_target_gouge_mm3')
            volume['depth_threshold_mm'] = fine[-1].get('deep_gouge_depth_threshold_mm')
            volume['target_depth_check_complete'] = fine[-1].get('deep_gouge_classification_complete', False)
            volume['refined_within_2_percent'] = (
                volume['boundary_quadrature']['status'] == 'converged_diagnostic' and
                volume['refined_vs_checker_robust_pct'] < 2)
            volume['pass_claim'] = bool(
                volume['within_2_percent'] is True and
                volume['refined_within_2_percent'] and volume['comparison_complete'] and
                volume['target_depth_check_complete'] and
                volume['deep_target_gouge_mm3'] is not None and
                volume['deep_target_gouge_mm3'] <= 1e-12 and
                not any(c.get('against') in ('stock', 'part') for c in payload['collisions']))
            volume['pass_claim_basis'] = ('Checker robust selected-route residual; raw and converged fixed-path '
                                          'volume checks; no deep gouge relative to the retained STEP triangle mesh or sampled red contact. '
                                          'Undeclared fixtures and link interpolation remain unverified.')
    phases['volume_checks_seconds'] = time.perf_counter()-phase_started
    phase_started = time.perf_counter()
    payload['stock'] = {'origin_mm': origin.tolist(), 'shape': shape.tolist(),
                        'pitch_mm': pitch, 'stock_shape': 'round' if is_round else 'box',
                        'time_quantum_ticks': 16 if part.get('fixed_strategies') else 1,
                        'encoding': 'zlib+uint16le', 'removed_at_base64': _encoded(removed),
                        'valid': bool(np.any(removed != RETAINED)), 'reason': None}
    payload['resolution_mm'] = pitch
    payload.setdefault('provenance', {})['stock_grid_rule'] = (
        '0.1 mm for at most 250,000 cells on the original 0.2 mm stock grid; '
        'exact checker setup maps remain at their retained source pitch'
        if auto_refined else 'selected checker-grid resolution or explicit finer pitch')
    phases['encode_seconds'] = time.perf_counter()-phase_started
    payload['calculation']['phase_seconds'] = phases
    payload['calculation']['seconds'] = time.perf_counter()-started
    payload['calculation']['path_samples'] = int(sum(
        op.get('full_path_centres') or len(op.get('path') or [])
        for op in payload['operations']))
    payload['calculation']['over_one_minute'] = payload['calculation']['seconds'] > 60
    if difference is None:
        payload['limits'].append('Replay and checker have not been compared.')
    elif difference >= 2 or (target_deep or 0):
        payload['limits'].append('Selected-route replay and checker differ by at least 2% or remove target cells; inspect Details.')
    return payload
