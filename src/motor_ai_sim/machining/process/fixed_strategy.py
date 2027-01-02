"""Timed strategies over work-bearing checker centres (mm, minutes).

Admission and operation ownership are caller inputs. Candidate paths
are grid-scale polylines, not NC; all cutting links sample the safe-tip map.
"""
from __future__ import annotations

import math
import time
import numpy as np
from scipy import ndimage as ndi
from scipy.spatial import cKDTree

from .point_codec import encode_points

STRATEGIES = ('linear_x', 'linear_y', 'spiral', 'contour', 'slot', 'circular')
LABELS = {'linear_x': 'Linear clearing', 'linear_y': 'Linear clearing',
          'spiral': 'Spiral', 'contour': 'Contour', 'slot': 'Slot', 'circular': 'Circular'}


def _link_cells(start, end, origin, pitch):
    """All nearest-centre grid cells touched by a link, including corner ties."""
    a=(np.asarray(start[:2])-origin)/pitch
    b=(np.asarray(end[:2])-origin)/pitch
    delta=b-a
    crossings=[np.array([0.,1.])]
    for axis in (0,1):
        if abs(delta[axis])<1e-12:
            continue
        low,high=sorted((a[axis],b[axis]))
        edges=np.arange(math.ceil(low-.5),math.floor(high-.5)+1)+.5
        crossings.append((edges-a[axis])/delta[axis])
    times=np.unique(np.clip(np.concatenate(crossings),0.,1.))
    times=np.concatenate((times,(times[:-1]+times[1:])*.5))
    points=a+times[:,None]*delta
    low=np.floor(points+.5-1e-8).astype(int)
    high=np.floor(points+.5+1e-8).astype(int)
    return np.concatenate((low,high,np.column_stack((low[:,0],high[:,1])),
                           np.column_stack((high[:,0],low[:,1]))))


def feature_for(source, model, grid):
    """Use analytic STEP faces; no part-name heuristics or display GLB."""
    ids = set(source.get('surface_faces') or source.get('faces') or [])
    faces = [f for f in model.get('faces', []) if not ids or f.get('face') in ids]
    cylinders = [f for f in faces if f.get('type') == 'Cylinder'
                 and abs(float(np.dot(f.get('axis', [0, 0, 0]), grid.frame[2]))) > .999]
    main = max(cylinders, key=lambda f: float(f.get('area_mm2') or 0), default=None)
    center = (np.asarray(model.get('bbox_mm'), float).mean(axis=0) @ grid.frame.T)[:2]
    kind, radius = 'other', None
    if main:
        center = (np.asarray(main['axis_origin_mm']) @ grid.frame.T)[:2]
        radius = float(main.get('radius_mm') or 0)
        p = np.asarray(main.get('center_mm', main['axis_origin_mm']), dtype=float)
        n = np.asarray(main.get('normal', [0, 0, 0]))
        radial = p-np.asarray(main['axis_origin_mm'])
        radial -= np.dot(radial, grid.frame[2])*grid.frame[2]
        kind = 'bore' if main.get('internal', np.dot(radial, n) < 0) else 'boss'
    if source.get('feature_kind'):
        kind = source['feature_kind']
    if source.get('feature_center_xy_mm') is not None:
        center = np.asarray(source['feature_center_xy_mm'], float)
    if source.get('feature_radius_mm') is not None:
        radius = float(source['feature_radius_mm'])
    # Floor operations often name planar faces only. The setup axis comes
    # from all aligned analytic cylinders, including concentric inner walls.
    groups = []
    for face in model.get('faces', []):
        if face.get('type') != 'Cylinder' or abs(float(np.dot(face.get('axis', [0,0,0]), grid.frame[2]))) <= .999:
            continue
        xy = (np.asarray(face['axis_origin_mm']) @ grid.frame.T)[:2]
        group = next((g for g in groups if np.linalg.norm(xy-g['center_xy_mm']) <= grid.pitch*.25), None)
        if group is None:
            group = {'center_xy_mm':xy.tolist(), 'walls':[], 'area_mm2':0.}
            groups.append(group)
        radial = np.asarray(face.get('center_mm', face['axis_origin_mm']), dtype=float)-np.asarray(face['axis_origin_mm'])
        radial -= np.dot(radial, grid.frame[2])*grid.frame[2]
        internal = bool(face.get('internal', np.dot(radial, face.get('normal',[0,0,0])) < 0))
        wall = {'radius_mm':float(face.get('radius_mm') or 0), 'internal':internal, 'span_rad':float(face.get('u_span_rad') or 2*math.pi)}
        existing = next((w for w in group['walls'] if abs(w['radius_mm']-wall['radius_mm'])<grid.pitch*.25 and w['internal']==internal),None)
        if existing:
            existing['span_rad'] += wall['span_rad']
        else:
            group['walls'].append(wall)
        group['area_mm2'] += float(face.get('area_mm2') or 0)
    groups.sort(key=lambda g:g['area_mm2'], reverse=True)
    if groups and main is None and source.get('feature_center_xy_mm') is None:
        center = np.asarray(groups[0]['center_xy_mm'])
    return {'kind': kind, 'center_xy_mm': center.tolist(), 'radius_mm': radius,
            'round_centres':groups}


def _runs(indices, mask):
    """Split a sampled polyline at omitted centres, retaining consecutive order."""
    run, last = [], None
    ny, nx = mask.shape
    for i, j in indices:
        p = (int(i), int(j))
        valid = 0 <= i < nx and 0 <= j < ny and mask[j, i]
        if valid:
            if last is not None and max(abs(p[k]-last[k]) for k in (0, 1)) > 2:
                if run:
                    yield np.asarray(run)
                run = []
            if p != last:
                run.append(p)
            last = p
        else:
            if run:
                yield np.asarray(run)
            run, last = [], None
    if run:
        yield np.asarray(run)


def _linear(mask, stride, along_x=True):
    # Finish a connected work island before crossing a forbidden gap. A
    # whole-box raster otherwise retracts between the same islands on every
    # row. Extract occupied runs in arrays instead of iterating empty cells.
    transposed = mask if along_x else mask.T
    labels,_=ndi.label(transposed,np.ones((3,3),bool))
    for label,bounds in enumerate(ndi.find_objects(labels),1):
        if bounds is None:continue
        yslice,xslice=bounds
        rows=list(range(yslice.start,yslice.stop,stride))
        if rows[-1]!=yslice.stop-1:rows.append(yslice.stop-1)
        for n,y in enumerate(rows):
            xs=np.flatnonzero(labels[y,xslice]==label)+xslice.start
            if not len(xs):continue
            if n%2:xs=xs[::-1]
            for segment in np.split(xs,np.flatnonzero(np.abs(np.diff(xs))>1)+1):
                run=np.column_stack((segment,np.full(len(segment),y)))
                yield run if along_x else run[:,::-1]


def _boundary(mask):
    """Trace adjacent boundary centres; disconnected chains retract separately."""
    boundary = mask & ~ndi.binary_erosion(mask)
    points = {(int(x), int(y)) for y, x in zip(*np.nonzero(boundary))}
    for seed in sorted(points, key=lambda v: (v[1], v[0])):
        if seed not in points:
            continue
        p = seed
        run = []
        while p in points:
            points.remove(p)
            run.append(p)
            neighbours = [(p[0]+dx, p[1]+dy) for dx, dy in
                          [(1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1)]]
            following = next((q for q in neighbours if q in points), None)
            if following is None:
                if len(run)>2 and max(abs(p[k]-run[0][k]) for k in (0, 1)) <= 1:
                    run.append(run[0])
                break
            p = following
        yield np.asarray(run)


def _round(mask, grid, feature, spacing, circular=False):
    center = (np.asarray(feature['center_xy_mm'])-grid.origin)/grid.pitch
    yy, xx = np.nonzero(mask)
    if not len(xx):
        return
    rr = np.hypot(xx-center[0], yy-center[1])
    lo, hi = max(0., float(rr.min())), float(rr.max())
    if circular:
        # Include every analytic wall that actually intersects this level,
        # and both ends of each occupied radial band. Floors use ae spacing.
        step = max(1., spacing/grid.pitch)
        bins = np.unique(np.rint(rr).astype(int))
        bands = np.split(bins, np.flatnonzero(np.diff(bins)>1)+1)
        radii = []
        for band in bands:
            low, high = max(lo,float(band[0])), min(hi,float(band[-1]))
            if high < low: low = high = float(np.median(rr))
            radii.extend([low, high])
            radii.extend(np.arange(low+step,high,step))
        for wall in feature.get('walls', []):
            desired = (wall['radius_mm']+(-feature['tool_radius_mm'] if wall['internal'] else feature['tool_radius_mm']))/grid.pitch
            if desired >= 0 and np.min(np.abs(rr-desired)) <= 1.:
                radii.append(float(rr[np.argmin(np.abs(rr-desired))]))
        radii = sorted(set(round(r,6) for r in radii), reverse=True)
        radii = [r for i,r in enumerate(radii) if i==0 or radii[i-1]-r>.75]
        if feature['kind'] in ('bore','pocket'):
            radii.sort(key=lambda r:abs(r-float(np.median(rr))))
        for desired in radii:
            angles = np.linspace(0, -2*math.pi, max(24, int(math.ceil(2*math.pi*desired/.65)))+1)
            samples = np.rint(center+desired*np.column_stack((np.cos(angles), np.sin(angles)))).astype(int)
            yield from _runs(samples, mask)
        return
    outward = feature['kind'] in ('bore', 'pocket')
    step = max(spacing/grid.pitch, 1.)
    # Intersect an Archimedean spiral with admitted grid centres directly.
    # This avoids sampling hundreds of thousands of points in empty sectors.
    phase = np.mod(-np.arctan2(yy-center[1], xx-center[0]), 2*math.pi)/(2*math.pi)
    turns = np.rint((hi-rr)/step-phase)
    parameter = turns+phase
    on_path = (np.abs(hi-step*parameter-rr) <= .65) & (parameter >= 0)
    selected = np.flatnonzero(on_path)
    selected = selected[np.argsort(parameter[selected], kind='stable')]
    if outward:
        selected = selected[::-1]
    yield from _runs(np.column_stack((xx[selected], yy[selected])), mask)


def build_path(tip, grid, source, feature, level_work):
    """Compare suitable path times only; encode and sweep only the winner."""
    finish = source.get('stage') == 'finish' or source.get('type') == 'milling'
    round_feature = bool(feature.get('round_centres')) or feature['kind'] in ('boss', 'bore', 'pocket', 'ring', 'round_face')
    strategies = (['circular'] if round_feature else ['contour']) if finish else ['linear_x', 'linear_y', 'contour']
    if round_feature and not finish:
        # Guarantee the concentric candidate; optional searches stay bounded.
        strategies = ['circular', 'linear_x', 'linear_y', 'contour', 'spiral']
    if feature['kind'] == 'slot':
        strategies.append('slot')
    winner = None
    measured = {}
    round_best = None
    for strategy in strategies:
        try:
            # Always obtain one usable path. Optional candidates have a small
            # build budget; expired candidates never reach the sweep or UI.
            deadline = time.perf_counter()+1. if winner is not None and strategy!='linear_x' else None
            path = build_candidate(tip, grid, source, feature, level_work, strategy, deadline=deadline)
        except PathBudgetExceeded:
            continue
        minutes = path['timing']['total_minutes']
        measured[strategy] = minutes
        if strategy in ('circular','spiral') and (round_best is None or minutes < round_best['timing']['total_minutes']):
            round_best = path
        if winner is None or minutes < winner['timing']['total_minutes']-1e-10:
            winner = path
    linear = [measured[k] for k in ('linear_x','linear_y') if k in measured]
    if round_feature and not finish and round_best is not None and linear and round_best['timing']['total_minutes'] <= 1.1*min(linear):
        winner = round_best
    if winner is None:
        raise PathBudgetExceeded('No suitable strategy could be built within the path budget')
    winner['encoded'] = encode_points(winner['primitives'], winner['timing'], frame=grid.frame.tolist()) if winner['primitives'] else None
    winner['candidate_minutes'] = measured  # numeric evidence, never a UI choice
    return winner


class PathBudgetExceeded(Exception):
    pass


def build_candidate(tip, grid, source, feature, level_work, strategy, *, deadline=None):
    """Build one timed path. level_work = [(cut_z or None, admitted_work_mask)].

    None follows safe-tip height for a finishing operation. An empty mask has
    zero motion. All work masks must already obey the chosen admission rule.
    """
    union = np.zeros(tip.shape, bool)
    for _, mask in level_work:
        union |= mask
    if strategy not in STRATEGIES:
        raise ValueError('Unknown strategy')
    selection = {'strategy_id': strategy}
    feed = float(source.get('feed_mm_min') or (source.get('basis') or {}).get('feed_mm_min') or 0)
    if not math.isfinite(feed) or feed <= 0:
        raise ValueError('A positive cutter feed is required')
    radius = float(source.get('diameter_mm') or 0)/2
    if radius <= 0:
        raise ValueError('A positive cutter diameter is required')
    spacing = float(source.get('ae_mm') or grid.pitch)
    if not math.isfinite(spacing) or spacing <= 0:
        raise ValueError('A positive radial spacing is required')
    spacing = max(grid.pitch, min(spacing, radius*2))
    safe = max(grid.top, float(np.max(tip[np.isfinite(tip)])))+3.
    primitives, samples, last = [], [], None
    entry_done = False
    level_ranges = []

    def append(point, motion, level, factor=1.):
        nonlocal last
        point = np.asarray(point, float)
        if last is not None and sum((point[k]-last[k])**2 for k in (0,1,2)) > 1e-18:
            p = {'kind': 'line', 'motion': motion, 'level': level,
                 'start_mm': last.tolist(), 'end_mm': point.tolist()}
            if motion == 'cut' and factor != 1.:
                p['feed_factor'] = factor
            primitives.append(p)
            if len(primitives) > 250_000:
                raise PathBudgetExceeded()
            if deadline is not None and len(primitives)%512==0 and time.perf_counter()>deadline:
                raise PathBudgetExceeded()
        last = point

    for level, (height, mask) in enumerate(level_work):
        if deadline is not None and time.perf_counter()>deadline:
            raise PathBudgetExceeded()
        if not mask.any():
            continue
        start = len(primitives)
        stride = max(1, int(math.floor(spacing/grid.pitch)))
        if strategy in ('spiral', 'circular'):
            groups = feature.get('round_centres') or [dict(feature, walls=[])]
            # Offset features get their own local disks; all other work uses
            # the main axis. Assignment is disjoint, including overlapping holes.
            assigned = np.zeros(mask.shape, np.int32)
            yy_all, xx_all = np.indices(mask.shape)
            for index in reversed(range(1,len(groups))):
                group = groups[index]
                center = (np.asarray(group['center_xy_mm'])-grid.origin)/grid.pitch
                local_walls = [w for w in group['walls'] if w.get('span_rad',2*math.pi)>=2*math.pi-.05 and (not w['internal'] or w['radius_mm']>=radius)]
                if not local_walls:
                    continue
                reach = max(w['radius_mm']+(-radius if w['internal'] else radius) for w in local_walls)
                assigned[np.hypot(xx_all-center[0],yy_all-center[1])*grid.pitch <= max(grid.pitch,reach)+grid.pitch] = index
            runs = []
            for index,group in enumerate(groups):
                local = dict(feature, **{k:v for k,v in group.items() if k != 'kind'}, tool_radius_mm=radius)
                if group.get('walls'):
                    local['kind'] = 'bore' if all(w['internal'] for w in group['walls']) else 'boss'
                runs.extend((run, strategy, local) for run in _round(mask & (assigned==index), grid, local, spacing, strategy=='circular'))
        elif strategy in ('contour','slot'):
            runs = [(run,'contour',feature) for run in _boundary(mask)]
        else:
            runs = [(run,'raster',feature) for run in _linear(mask, stride, strategy != 'linear_y')]
        # Cover the remaining admitted centres by successive boundary contours.
        # Only an explicitly Linear clearing operation may use straight rows.
        points = np.concatenate([run for run,_,_ in runs]) if runs else np.empty((0,2))
        yy, xx = np.nonzero(mask)
        target = np.column_stack((xx,yy))
        limit = max(grid.pitch,min(spacing,radius))
        distance = cKDTree(points).query(target,workers=1)[0]*grid.pitch if len(points) else np.full(len(target),np.inf)
        missing = np.zeros_like(mask)
        missing[yy[distance>limit+1e-9],xx[distance>limit+1e-9]] = True
        cleanup_stride = max(1,int(limit/grid.pitch))
        while missing.any():
            if deadline is not None and time.perf_counter()>deadline:
                raise PathBudgetExceeded()
            extra = list(_linear(missing,cleanup_stride,True)) if strategy.startswith('linear_') else list(_boundary(missing))
            cleanup_stride = 1
            runs.extend((run,'raster' if strategy.startswith('linear_') else 'contour',feature) for run in extra)
            points = np.concatenate(extra)
            yy,xx = np.nonzero(missing)
            covered = cKDTree(points).query(np.column_stack((xx,yy)),workers=1)[0]*grid.pitch <= limit+1e-9
            missing[yy[covered],xx[covered]] = False
        for run, pattern, run_feature in runs:
            xy = grid.origin+run*grid.pitch
            safe_tips = np.asarray(tip[run[:, 1], run[:, 0]], dtype=float)
            heights = safe_tips if height is None else np.maximum(float(height), safe_tips)
            xyz = np.column_stack((xy, heights))
            first = xyz[0]
            initial_entry=last is None
            if last is None:
                last = np.asarray([*first[:2], safe])
            # Direct cutting links only if all intermediate centres belong to
            # this level's work/admission mask and have a safe interpolated Z.
            delta = first-last
            ij = _link_cells(last,first,grid.origin,grid.pitch)
            inside = np.all((ij >= 0) & (ij < np.array(mask.shape[::-1])), axis=1)
            direct = bool(not initial_entry and inside.all() and min(float(last[2]), float(first[2]))+1e-8 >=
                          float(np.max(tip[ij[:, 1], ij[:, 0]])))
            clearance=max(float(last[2]),float(first[2]),float(np.max(tip[ij[:,1],ij[:,0]]))) if inside.all() else safe
            plunge_feed=float(source.get('plunge_feed_mm_min') or feed*.3)
            local_cost=(2*clearance-last[2]-first[2])/plunge_feed+float(np.linalg.norm(delta[:2]))/feed
            retract_cost=(safe-last[2]+float(np.linalg.norm(delta[:2])))/5000.+(safe-first[2])/plunge_feed
            local_link=bool(not initial_entry and inside.all() and mask[ij[:,1],ij[:,0]].all() and local_cost<retract_cost)
            if direct:
                append(first, 'cut', level)
            elif local_link:
                # Adjacent work runs need only a local raise over the safe-tip
                # step, not a return to the global stock-clearance plane.
                # Every traversed centre belongs to this admitted work mask.
                append([*last[:2],clearance], 'plunge', level)
                append([*first[:2],clearance], 'cut', level)
                append(first, 'plunge', level)
            else:
                append([*last[:2], safe], 'rapid', level)
                append([*first[:2], safe], 'rapid', level)
                entry_z=safe
                if source.get('_entry_height_maps'):
                    top=float(source['_entry_height_maps'][level][run[0,1],run[0,0]])
                    if math.isfinite(top):
                        entry_z=min(safe,max(float(first[2]),top))
                        append([*first[:2],entry_z], 'rapid',level)
                # Bore entry descends on a full circle only where that circle
                # stays admitted; otherwise this clipped piece needs a plunge.
                center = np.asarray(run_feature['center_xy_mm'])
                entry_radius = float(np.linalg.norm(first[:2]-center))
                helix = None
                if not entry_done and run_feature['kind'] in ('bore', 'pocket') and entry_radius >= grid.pitch:
                    angle0 = math.atan2(first[1]-center[1], first[0]-center[0])
                    turns = max(1, int(math.ceil((entry_z-first[2])/max(grid.pitch, float(source.get('ap_mm') or 1.)))))
                    count = max(16, int(math.ceil(2*math.pi*entry_radius/grid.pitch*2))) * turns
                    angles = np.linspace(angle0, angle0-2*math.pi*turns, count+1)
                    circle = center+entry_radius*np.column_stack((np.cos(angles), np.sin(angles)))
                    cells = np.rint((circle-grid.origin)/grid.pitch).astype(int)
                    valid = np.all((cells >= 0) & (cells < np.asarray(mask.shape[::-1])), axis=1)
                    if valid.all() and mask[cells[:, 1], cells[:, 0]].all():
                        floor = max(float(first[2]), float(tip[cells[:, 1], cells[:, 0]].max()))
                        helix = np.column_stack((circle, np.linspace(entry_z, floor, count+1)))
                        if np.any(helix[:, 2]+1e-8 < tip[cells[:, 1], cells[:, 0]]):
                            helix = None
                if helix is None:
                    append(first, 'plunge', level)
                else:
                    for point in helix[1:]:
                        append(point, 'cut', level, entry_radius/(entry_radius+radius))
                    append(first, 'plunge', level)
                entry_done = True
            low = np.minimum(run[:-1], run[1:])
            high = np.maximum(run[:-1], run[1:])
            clearances = np.maximum(heights[:-1], heights[1:])
            for dx in range(3):
                for dy in range(3):
                    ii = np.minimum(low[:,0]+dx,high[:,0])
                    jj = np.minimum(low[:,1]+dy,high[:,1])
                    np.maximum(clearances, tip[jj,ii], out=clearances)
            radii = np.linalg.norm(xy[1:]-run_feature['center_xy_mm'], axis=1)
            factors = np.maximum(.01, radii/(radii+radius)) if run_feature['kind'] in ('bore','pocket') else np.ones(len(radii))
            # Emit the raise/traverse/lower sequence in arrays. Flat runs
            # discard zero-length raises and lowers in one vector operation.
            if len(xyz)>1:
                vertices=np.empty((len(xyz)-1,3,3),float)
                vertices[:,0,:2]=xyz[:-1,:2]; vertices[:,0,2]=clearances
                vertices[:,1,:2]=xyz[1:,:2]; vertices[:,1,2]=clearances
                vertices[:,2]=xyz[1:]
                ends=vertices.reshape(-1,3)
                starts=np.vstack((last,ends[:-1]))
                nonzero=np.flatnonzero(np.sum((ends-starts)**2,axis=1)>1e-18)
                starts_list, ends_list=starts[nonzero].tolist(), ends[nonzero].tolist()
                for index,a,b in zip(nonzero,starts_list,ends_list):
                    cutting=index%3==1
                    primitive={'kind':'line','motion':'cut' if cutting else 'plunge',
                               'level':level,'start_mm':a,'end_mm':b,'pattern':pattern}
                    if cutting and factors[index//3]!=1.:
                        primitive['feed_factor']=float(factors[index//3])
                    primitives.append(primitive)
                last=xyz[-1]
                if len(primitives)>250_000 or deadline is not None and time.perf_counter()>deadline:
                    raise PathBudgetExceeded()
            samples.append((level, run, len(primitives)))
        level_ranges.append((level, start, len(primitives)))
    if last is not None:
        append([*last[:2], safe], 'rapid', max(0, len(level_work)-1))
    timing = _line_timing(primitives, feed, float(source.get('plunge_feed_mm_min') or feed*.3)) if primitives else {
        'total_minutes': 0., 'records': []}
    cut_length = sum(row['length_mm'] for row in timing['records'] if row['motion'] == 'cut')
    pattern_lengths = {}
    for primitive,row in zip(primitives,timing['records']):
        if row['motion']=='cut':
            pattern = primitive.get('pattern','link')
            pattern_lengths[pattern] = pattern_lengths.get(pattern,0.)+row['length_mm']
    straight_share = pattern_lengths.get('raster',0.)/cut_length if cut_length else 0.
    if strategy in ('circular','spiral') and straight_share > .2:
        raise ValueError('Round strategy contains more than 20 percent straight raster rows')
    return {**selection, 'straight_rows_share':straight_share, 'cut_pattern_length_mm':pattern_lengths,
            'strategy': LABELS[strategy], 'strategy_axis': strategy[-1].upper() if strategy.startswith('linear_') else None,
            'feature': feature, 'primitives': primitives, 'timing': timing,
            'encoded': None,
            'cut_length_mm': cut_length, 'length_mm': sum(row['length_mm'] for row in timing['records']),
            'work_centres': int(union.sum()), 'level_ranges': level_ranges}


def _line_timing(primitives, feed, plunge):
    """Vectorised length/feed for generated lines; same units as time_path."""
    starts = np.asarray([p['start_mm'] for p in primitives])
    ends = np.asarray([p['end_mm'] for p in primitives])
    lengths = np.linalg.norm(ends-starts, axis=1)
    rates = np.asarray([5000. if p['motion']=='rapid' else plunge if p['motion']=='plunge'
                        else feed*p.get('feed_factor', 1.) for p in primitives])
    if not np.isfinite(rates).all() or np.any(rates <= 0) or not np.isfinite(lengths).all():
        raise ValueError('Nonfinite generated path or feed')
    minutes = lengths/rates
    ends_t = np.cumsum(minutes)
    starts_t = np.r_[0., ends_t[:-1]]
    records = [{'motion': p['motion'], 'level': p['level'], 'length_mm': float(lengths[i]),
                'feed_mm_min': float(rates[i]), 'minutes': float(minutes[i]),
                'start_min': float(starts_t[i]), 'end_min': float(ends_t[i])}
               for i, p in enumerate(primitives)]
    result = {'total_minutes': float(ends_t[-1]), 'records': records, 'path_length_mm': float(lengths.sum())}
    for motion, name in [('cut','cutting'), ('plunge','plunge'), ('rapid','rapid')]:
        mask = np.asarray([p['motion']==motion for p in primitives])
        result[name+'_length_mm'] = float(lengths[mask].sum())
        result[name+'_minutes'] = float(minutes[mask].sum())
    return result
