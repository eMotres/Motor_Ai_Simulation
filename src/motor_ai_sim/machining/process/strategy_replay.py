"""Bind fixed paths to existing discrete removal, without changing occupancy."""
from __future__ import annotations

import math
import hashlib
import json
import numpy as np
from scipy import ndimage as ndi
from scipy.spatial import cKDTree

from ..checker.kernel import disk_max
from .fixed_strategy import build_path, build_candidate, feature_for
from .point_codec import encode_points


def build_operation_path(op, source, grid, tip, tool, layers, model, removed,
                         origin, pitch, *, admission='legacy', timing_only=False, path_cache=None):
    """Use only stock first removed by this operation as the work obligation.

    The operation's pre-existing tick interval identifies its new cells. The
    caller owns the admitted-centre convention; legacy includes half a cell.
    No stock field is changed until the full replacement has been checked.
    """
    lo, hi = op['time_start_tick'], op['time_end_tick']
    locations = np.flatnonzero((removed >= lo) & (removed < hi)).astype(np.uint32)
    nz, ny, nx = removed.shape
    cardinal = bool(np.max(np.abs(grid.frame[2])) > 1-1e-7)

    def chunks():
        # Bound working memory even for a bulk pass removing millions of cells.
        for begin in range(0, len(locations), 250_000):
            end = min(len(locations), begin+250_000)
            flat = locations[begin:end]
            xyz = origin+(np.column_stack((flat % nx, (flat//nx) % ny, flat//(nx*ny)))+.5)*pitch
            local = xyz @ grid.frame.T
            if not cardinal:
                local[:, 2] = np.floor((local[:, 2]-1e-8)/grid.pitch)*grid.pitch
            ij = np.rint((local[:, :2]-grid.origin)/grid.pitch).astype(np.int32)
            if not np.all((ij >= 0) & (ij < np.asarray(tip.shape[::-1]))):
                raise ValueError('Operation removed cells outside its retained checker map')
            yield begin, end, local, ij
    step = float(source.get('ap_mm') or 0.) if op['stage'] == 'rough' else 0.
    tolerance = grid.pitch*.5 if admission == 'legacy' else 1e-8
    if admission not in ('legacy', 'strict'):
        raise ValueError('Unknown centre admission convention')
    level_work = []
    entry_maps=[]
    if step:
        supplied_levels = source.get('replay_rough_levels_mm')
        if supplied_levels:
            levels = np.asarray(supplied_levels, float)
        else:
            # The live sweep's nominal nlevels bounds timing, not depth: its
            # level index can extend below grid.bottom for stock allowances.
            # Preserve that same top/ap lattice through every owned cell.
            last_index = max(0, int(math.ceil((grid.top-grid.bottom+2.)/step))-1)
            largest_offset = max(offset for _, offset in layers)
            for _, _, local, _ in chunks():
                last_index = max(last_index, max(0, int(math.ceil(
                    (grid.top-float(local[:, 2].min())+largest_offset)/step-1e-8))))
            levels = grid.top-np.arange(last_index+1)*step
        masks = [np.zeros(tip.shape, bool) for _ in levels]
        raw_masks = {}
        raw_heights = {}
        for _, _, local, ij in chunks():
            for layer, (radius, offset) in enumerate(layers):
                bins = np.searchsorted(-levels, -(local[:, 2]-offset+1e-8))
                for index in np.unique(bins):
                    if index >= len(levels):
                        continue
                    cells = ij[bins == index]
                    key = (layer, int(index))
                    if key not in raw_masks:
                        raw_masks[key] = np.zeros(tip.shape, np.float32)
                        raw_heights[key] = np.full(tip.shape,-np.inf,np.float32)
                    raw_masks[key][cells[:, 1], cells[:, 0]] = 1.
                    np.maximum.at(raw_heights[key],(cells[:,1],cells[:,0]),local[bins==index,2]-offset)
        entry_maps=[np.full(tip.shape,-np.inf,np.float32) for _ in levels]
        for (layer, index), work in raw_masks.items():
            radius = layers[layer][0]
            masks[index] |= (disk_max(work, radius/grid.pitch) > 0) & (tip <= levels[index]+tolerance)
            np.maximum(entry_maps[index],disk_max(raw_heights[layer,index],radius/grid.pitch),out=entry_maps[index])
        level_work = list(zip(levels.tolist(), masks))
    else:
        heights = np.full(tip.shape, -np.inf, np.float32)
        owned_floor = math.inf
        for _, _, local, ij in chunks():
            np.maximum.at(heights, (ij[:, 1], ij[:, 0]), local[:, 2])
            owned_floor=min(owned_floor,float(local[:,2].min())-pitch*.5)
        if math.isfinite(owned_floor):
            # Dexel's bottom-1000 value means no target below the centre,
            # not a machining depth. Never plunge a metre through empty air.
            # Keep all actual surface heights; only replace the sentinel.
            floor=owned_floor-max(offset for _,offset in layers)
            tip=np.where(tip<grid.bottom-500.,floor,tip)
        mask = np.zeros(tip.shape, bool)
        for radius, offset in layers:
            mask |= tip+offset <= disk_max(heights, radius/grid.pitch)+1e-8
        entry_height=np.maximum.reduce([disk_max(heights,radius/grid.pitch)-offset for radius,offset in layers])
        # Visit each finishing centre at its own safe surface once. Group
        # wall bands by the operation's rated finishing depth, never by the
        # stock voxel pitch; planar floors consequently occur in one band.
        # This avoids raster links repeatedly climbing between floor/wall Z.
        finish_depth = float(source.get('ap_mm') or (source.get('basis') or {}).get('ap_mm') or tool.flute_length)
        if mask.any() and finish_depth>0:
            # Flat/gently sloping floor regions are surfaced once at their
            # actual safe height. Only steep wall strips use depth bands;
            # splitting a floor at every small Z variation creates thousands
            # of unnecessary retract/plunge fragments.
            spread=ndi.maximum_filter(tip,size=3)-ndi.minimum_filter(tip,size=3)
            floor_mask=mask & (spread<=2*grid.pitch+1e-8)
            wall_mask=mask & ~floor_mask
            bins=np.zeros(tip.shape,np.int32)
            bins[wall_mask]=np.floor((grid.top-tip[wall_mask])/finish_depth+1e-8).astype(np.int32)
            level_work=([(None,floor_mask)] if floor_mask.any() else [])+[
                (None,wall_mask & (bins==index)) for index in sorted(np.unique(bins[wall_mask]))]
        else:
            level_work = [(None, mask)]
        levels = None
        entry_maps=[entry_height]*len(level_work)
    feature = feature_for(source, model, grid)
    path_source = dict(source, stage=op['stage'], diameter_mm=tool.diameter)
    # The reference ownership already identifies the highest material in
    # each cutter footprint for this pass. Rapid through known air only,
    # then use the declared plunge feed for the short material entry.
    path_source['_entry_height_maps']=[height+pitch*math.sqrt(3)/2 for height in entry_maps]
    identity = {'source':{k:path_source.get(k) for k in ('type','stage','diameter_mm','feed_mm_min','plunge_feed_mm_min','ae_mm','ap_mm')},
                'basis_feed':(path_source.get('basis') or {}).get('feed_mm_min'),
                'feature':feature,'shape':tip.shape,'origin':grid.origin.tolist(),'frame':grid.frame.tolist(),'pitch':grid.pitch,'top':grid.top}
    digest=hashlib.sha256(json.dumps(identity,sort_keys=True).encode())
    digest.update(np.asarray(tip,dtype='<f4').tobytes())
    for level,mask in level_work:
        digest.update(str(level).encode());digest.update(np.packbits(mask).tobytes())
    for height in path_source['_entry_height_maps']:
        digest.update(np.asarray(height,dtype='<f4').tobytes())
    key=digest.hexdigest()
    if source.get('automatic_path_key') and source['automatic_path_key']!=key:
        raise ValueError('Selected strategy work changed after route timing')
    path = path_cache.get(key) if path_cache is not None else None
    if path is None:
        if source.get('automatic_path_key'):
            path=build_candidate(tip,grid,path_source,feature,level_work,source['strategy_id'])
            path['encoded']=encode_points(path['primitives'],path['timing'],grid.frame.tolist()) if path['primitives'] else None
        else:
            path=build_path(tip, grid, path_source, feature, level_work)
        if path_cache is not None:
            while path_cache and sum(len(p['primitives']) for p in path_cache.values())+len(path['primitives'])>500_000:
                path_cache.pop(next(iter(path_cache)))
            path_cache[key]=path
    elif path_cache is not None:
        path_cache[key]=path_cache.pop(key)
    path['automatic_path_key']=key
    if timing_only:
        return path, locations, None, {'removed_cells':len(locations),'admission':admission}
    total = path['timing']['total_minutes']
    orders = []
    max_distance = 0.
    for level, (_, mask) in enumerate(level_work):
        order = np.full(tip.shape, 65535, np.uint16)
        points, times = [], []
        for p, row in zip(path['primitives'], path['timing']['records']):
            if p['level'] == level and p['motion'] in ('cut', 'plunge'):
                # Only low cutter positions map removal, excluding high entry.
                for point, minute in [(p['start_mm'], row['start_min']), (p['end_mm'], row['end_min'])]:
                    i, j = np.rint((np.asarray(point[:2])-grid.origin)/grid.pitch).astype(int)
                    if not (0 <= i < tip.shape[1] and 0 <= j < tip.shape[0] and mask[j, i]):
                        continue
                    target_z = tip[j, i] if level_work[level][0] is None else max(level_work[level][0], tip[j, i])
                    if point[2] > target_z+1e-7:
                        continue
                    points.append(point[:2])
                    times.append(minute)
        if mask.any():
            if not points:
                # Adjacent nominal levels may share the same safe tip pose.
                # A zero-length repeated move inherits its previous contact.
                for p, row in zip(path['primitives'], path['timing']['records']):
                    if p['level'] > level or p['motion'] == 'rapid':
                        continue
                    point = p['end_mm']
                    i, j = np.rint((np.asarray(point[:2])-grid.origin)/grid.pitch).astype(int)
                    if 0 <= i < tip.shape[1] and 0 <= j < tip.shape[0] and mask[j, i]:
                        target_z = tip[j, i] if level_work[level][0] is None else max(level_work[level][0], tip[j, i])
                        if point[2] <= target_z+1e-7:
                            points.append(point[:2]); times.append(row['end_min'])
            if not points or total <= 0:
                raise ValueError(f'{op["id"]} level {level}: {int(mask.sum())} work centres have no timed cutter path; {len(path["primitives"])} primitives, {total} minutes')
            yy, xx = np.nonzero(mask)
            centers = grid.origin+np.column_stack((xx, yy))*grid.pitch
            distances, nearest = cKDTree(points).query(centers, workers=1)
            max_distance = max(max_distance, float(distances.max()))
            limit = max(grid.pitch, min(float(source.get('ae_mm') or grid.pitch), tool.diameter/2))
            if np.any(distances > limit+1e-7):
                raise ValueError('Uncovered work-bearing centre after path cleanup')
            ticks = lo+np.maximum(1, np.minimum(hi-lo-1,
                np.ceil(np.asarray(times)[nearest]/total*(hi-lo)).astype(int)))
            order[yy, xx] = ticks.astype(np.uint16)
        orders.append(order)
    new_ticks = np.full(len(locations), 65535, np.uint16)
    finish_order=np.minimum.reduce(orders) if not step else None
    # This is the original disk-min sweep with producer-supplied centre times.
    swept_orders = {}
    fields = {}

    def field_at(axial_bin):
        if axial_bin in fields:
            return fields[axial_bin]
        axial = float(axial_bin)/1e8
        first = np.full(tip.shape, 65535, np.uint16)
        for radius, offset in layers:
            if step:
                eligible = np.flatnonzero(levels <= axial-offset+1e-8)
                if not len(eligible):
                    continue
                index = int(eligible[0])
                centres = orders[index]
                cache_key = (index, radius)
            else:
                centres = np.where(tip+offset <= axial+1e-8, finish_order, 65535).astype(np.uint16)
                cache_key = None
            if cache_key is not None and cache_key in swept_orders:
                swept = swept_orders[cache_key]
            else:
                swept = -disk_max(-centres.astype(np.float32), radius/grid.pitch)
                if cache_key is not None:
                    swept_orders[cache_key] = swept
            np.minimum(first, swept.astype(np.uint16), out=first)
        fields[axial_bin] = first
        if len(fields) > 256:
            fields.pop(next(iter(fields)))
        return first

    for begin, end, local, ij in chunks():
        axial_bins = np.rint(local[:, 2]*1e8).astype(np.int64)
        part_ticks = new_ticks[begin:end]
        for axial_bin in np.unique(axial_bins):
            belonging = axial_bins == axial_bin
            first = field_at(axial_bin)
            cells = ij[belonging]
            part_ticks[belonging] = first[cells[:, 1], cells[:, 0]]
    uncovered = int(np.count_nonzero(new_ticks == 65535))
    if uncovered:
        missed=[]
        for begin,end,local,ij in chunks():
            absent=new_ticks[begin:end]==65535
            if absent.any():
                missed.append((float(local[absent,2].min()),float(local[absent,2].max())))
        interval=[min(v[0] for v in missed),max(v[1] for v in missed)]
        level_range=[float(levels.min()),float(levels.max())] if levels is not None else None
        raise ValueError(f'{op["id"]}: path order misses {uncovered} prior removed cells; axial range {interval}, rough levels {level_range}, ticks {[lo,hi]}; no state promoted')
    # Bounded timestamp quantisation keeps the stock field within the process
    # budget. Ceil delays removal; clamping retains operation ownership.
    new_ticks = (lo+np.minimum(hi-lo-1, ((new_ticks.astype(np.int64)-lo+15)//16)*16)).astype(np.uint16)
    return path, locations, new_ticks, {'max_nearest_path_distance_mm': max_distance,
                                       'removed_cells': len(locations), 'admission': admission}


def finalize_path_times(part, payload, rates):
    """Publish path-derived operation totals including explicit machine dwell."""
    from ..planner.machine_routes import machine_totals
    from .build import _route, route_signature
    route, route_id = _route(part)
    selected = next((r for r in part.get('machine_routes', []) if r.get('id') == route_id), None)
    allowance = float((selected or {}).get('tool_allowance_each_min', 2.))
    totals = machine_totals(route, rates.get('machine') or part.get('machine') or {}, allowance)
    if selected is not None:
        selected['totals'] = totals
        selected['time_source'] = 'timed strategy paths plus declared tool allowances'
    renamed={op['id']:source['id'] for source,op in zip(route,payload['operations'])}
    for row in payload.get('collisions',[]):
        if row.get('operation_id') in renamed:
            row['operation_id']=renamed[row['operation_id']]
    for source, op in zip(route, payload['operations']):
        op['id']=source['id']
        if source.get('path_time_source'):
            motion = float(op['path_timing']['total_minutes'])
            op['overhead_minutes'] = max(0., source['total_min']-motion)
            op['total_minutes'] = source['total_min']
            op['cutting_minutes'] = source['cutting_min']
    if selected is not None:
        from ..planner.path_routes import refresh_path_cost
        refresh_path_cost(part,selected)
    payload['source_route_sha256'] = route_signature(part)
