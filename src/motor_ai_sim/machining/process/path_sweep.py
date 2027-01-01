"""Exact local-XY swept-grid event kernel for line, arc, and helix primitives.

Each event is the first point on the *actual* commanded primitive whose cutter
disk reaches a checker cell at the requested axial level.  It is independent
of raster-centre ordering; a helix uses an axial interval and repeated-angle
first-contact solver.
"""
from __future__ import annotations

import math
import numpy as np
from motor_ai_sim.machining.process.strategy_path import sample_primitive
from motor_ai_sim.machining.process.helix_contact import helix_contact

RETAINED = np.uint16(65535)


def certify_tip_path(primitives, *, tip_map, grid_origin_xy, pitch_mm,
                     stock_top_mm, rapid_clearance_mm=0.0,
                     map_semantics='four_neighbor'):
    """Prove every cut/plunge subsegment stays above the safe-tip envelope.

    For each path subsegment shorter than a quarter cell, examine every
    relevant retained-map cell in its conservative XY envelope. The default
    four-neighbour mode bounds surrounding centres. ``checker_nearest``
    follows Dexel.query's nearest-cell lookup continuously, including both
    sides of a half-cell boundary. The lower endpoint Z must clear every
    relevant tip height, including during a descending helix.
    Rapids are admitted only when their whole segment is above the supplied
    stock top plus clearance; same-level rapids need a separate residual-stock
    proof and are rejected by this entry point.
    """
    tip=np.asarray(tip_map,float)
    origin=np.asarray(grid_origin_xy,float)
    pitch=float(pitch_mm)
    stock_top=float(stock_top_mm)
    clearance=float(rapid_clearance_mm)
    if (tip.ndim!=2 or tip.size==0 or origin.shape!=(2,) or not math.isfinite(pitch)
            or pitch<=0 or not np.isfinite(origin).all() or not math.isfinite(stock_top)
            or not math.isfinite(clearance) or clearance<0):
        raise ValueError('invalid safe-tip grid')
    if map_semantics not in ('four_neighbor','checker_nearest'):
        raise ValueError('unknown safe-tip map semantics')
    for primitive_index,p in enumerate(primitives):
        points=np.asarray(sample_primitive(p,pitch/2.),float)
        if p['motion']=='rapid':
            if np.min(points[:,2]) < stock_top+clearance-1e-9:
                return {'certified':False,'reason':'rapid below known stock clearance',
                        'primitive_index':primitive_index}
            continue
        uv=(points[:,:2]-origin)/pitch
        # A commanded cutter centre on a checker lattice site can round to
        # 95.99999999999999 in binary. Treat only that numerical noise as the
        # exact site; an actual offset still examines both adjacent sites.
        nearest=np.rint(uv)
        uv=np.where(np.abs(uv-nearest)<=1e-8,nearest,uv)
        sagitta=0.
        if p['kind'] in ('arc','helix'):
            centre=np.asarray(p['center_xy_mm'],float)
            radius=float(np.linalg.norm(points[0,:2]-centre))
            sagitta=radius*(1.-math.cos(abs(float(p['sweep_rad']))/(2.*max(1,len(points)-1))))
            angle0=math.atan2(points[0,1]-centre[1],points[0,0]-centre[0])
            end_angle=angle0+float(p['sweep_rad'])
            parametric_end=centre+radius*np.array((math.cos(end_angle),math.sin(end_angle)))
            # validate_primitive permits a tiny closure tolerance. Sampling
            # snaps the last pose to the declared endpoint, so bound the
            # analytic arc and its final closure by the measured mismatch.
            sagitta+=float(np.linalg.norm(parametric_end-points[-1,:2]))+pitch*1e-10
        if map_semantics=='checker_nearest':
            # np.rint chooses a nearest checker cell. Include both cells at
            # an exact half-cell tie and account for arc chord sagitta.
            start=np.floor(np.minimum(uv[:-1],uv[1:])-sagitta/pitch+.5-1e-8).astype(int)
            stop=np.floor(np.maximum(uv[:-1],uv[1:])+sagitta/pitch+.5+1e-8).astype(int)
        else:
            start=np.floor(np.minimum(uv[:-1],uv[1:])-sagitta/pitch).astype(int)
            stop=np.ceil(np.maximum(uv[:-1],uv[1:])+sagitta/pitch).astype(int)
        min_z=np.minimum(points[:-1,2],points[1:,2])
        # Half-cell sampling plus sagitta bounds each axis to four sites.
        if np.any(stop-start>3):
            raise ValueError('path sampler exceeded conservative cell interval')
        maximum=np.full(len(start),-np.inf,float)
        for dy in range(4):
            for dx in range(4):
                ix=start[:,0]+dx
                iy=start[:,1]+dy
                relevant=(ix<=stop[:,0])&(iy<=stop[:,1])
                inside=(ix>=0)&(iy>=0)&(ix<tip.shape[1])&(iy<tip.shape[0])
                if np.any(relevant&~inside):
                    first=int(np.flatnonzero(relevant&~inside)[0])
                    return {'certified':False,'reason':'cut segment exits retained tip map',
                            'primitive_index':primitive_index,'subsegment_index':first}
                selected=relevant&inside
                values=tip[iy[selected],ix[selected]]
                if np.any(np.isnan(values)):
                    first=int(np.flatnonzero(selected)[np.flatnonzero(np.isnan(values))[0]])
                    return {'certified':False,'reason':'NaN safe-tip cell',
                            'primitive_index':primitive_index,'subsegment_index':first}
                maximum[selected]=np.maximum(maximum[selected],values)
        unsafe=np.flatnonzero(min_z+1e-9<maximum)
        if len(unsafe):
            i=int(unsafe[0])
            return {'certified':False,'reason':'cut below continuous safe-tip envelope',
                    'primitive_index':primitive_index,'subsegment_index':i,
                    'tip_required_mm':float(maximum[i]),'path_min_z_mm':float(min_z[i])}
    return {'certified':True,'reason':None}


def _box(origin, pitch, shape, points, radius):
    xy = np.asarray(points, float)
    low = np.floor((xy.min(axis=0)-radius-origin)/pitch).astype(int)
    high = np.ceil((xy.max(axis=0)+radius-origin)/pitch).astype(int)+1
    x0,y0 = np.maximum(0,low)
    x1,y1 = np.minimum(np.asarray(shape)[::-1],high)
    return int(x0),int(x1),int(y0),int(y1)


def _circular_bounds(primitive):
    start=np.asarray(primitive['start_mm'][:2],float)
    end=np.asarray(primitive['end_mm'][:2],float)
    center=np.asarray(primitive['center_xy_mm'],float)
    radius=float(np.linalg.norm(start-center))
    sweep=float(primitive['sweep_rad'])
    if abs(sweep)>=2*math.pi-1e-12:
        return np.stack((center-[radius,radius],center+[radius,radius]))
    angle0=math.atan2(start[1]-center[1],start[0]-center[0])
    direction=1. if sweep>0 else -1.
    cardinal=np.arange(4)*math.pi/2
    phase=np.mod(direction*(cardinal-angle0),2*math.pi)
    selected=cardinal[phase<=abs(sweep)+1e-12]
    extrema=center+radius*np.column_stack((np.cos(selected),np.sin(selected)))
    return np.concatenate((start[None],end[None],extrema),axis=0)


def _line_contact(p, x, y, axial_level, radius, offset, flute):
    start = np.asarray(p['start_mm'],float)
    end = np.asarray(p['end_mm'],float)
    delta = end-start
    squared = float(delta[0]*delta[0]+delta[1]*delta[1])
    # The finite flute intersects a slice only while the tip lies between
    # slice minus flute length and slice minus this profile layer's offset.
    lower_z,upper_z=axial_level-flute,axial_level-offset
    if abs(delta[2]) < 1e-12:
        if start[2]<lower_z-1e-9 or start[2]>upper_z+1e-9:
            return np.zeros(x.shape,bool),np.zeros(x.shape,float)
        lo,hi = 0.,1.
    else:
        a=(lower_z-start[2])/delta[2]
        b=(upper_z-start[2])/delta[2]
        lo,hi=max(0.,min(a,b)),min(1.,max(a,b))
        if lo > hi+1e-12:
            return np.zeros(x.shape,bool),np.zeros(x.shape,float)
    rx=x-start[0]
    ry=y-start[1]
    if squared<=1e-20:
        parameter=np.full(x.shape,lo,float)
        return rx*rx+ry*ry<=radius*radius+1e-10,parameter
    projection=rx*delta[0]+ry*delta[1]
    c=rx*rx+ry*ry-radius*radius
    discriminant=projection*projection-squared*c
    root=np.sqrt(np.maximum(0.,discriminant))
    entry=(projection-root)/squared
    exit_=(projection+root)/squared
    parameter=np.maximum(lo,entry)
    hit=(discriminant>=-1e-9)&(parameter<=np.minimum(hi,exit_)+1e-10)
    return hit,parameter


def _arc_contact(p, x, y, axial_level, radius, offset, flute):
    start=np.asarray(p['start_mm'],float)
    end=np.asarray(p['end_mm'],float)
    if abs(end[2]-start[2])>1e-10:
        raise ValueError('helix requires the 3-D repeated-angle solver')
    if start[2]+offset>axial_level+1e-9 or start[2]+flute<axial_level-1e-9:
        return np.zeros(x.shape,bool),np.zeros(x.shape,float)
    center=np.asarray(p['center_xy_mm'],float)
    sweep=float(p['sweep_rad'])
    path_radius=float(np.linalg.norm(start[:2]-center))
    angle0=math.atan2(start[1]-center[1],start[0]-center[0])
    angle=np.arctan2(y-center[1],x-center[0])
    travel=np.mod((angle-angle0) if sweep>0 else (angle0-angle),2*math.pi)
    span=abs(sweep)
    radial=np.hypot(x-center[0],y-center[1])
    potential=np.abs(radial-path_radius)<=radius+1e-10
    all_angles=radius>=radial+path_radius-1e-10
    nonzero=radial>1e-12
    denominator=np.maximum(2*radial*path_radius,1e-300)
    cosine=(radial*radial+path_radius*path_radius-radius*radius)/denominator
    halfwidth=np.arccos(np.clip(cosine,-1.,1.))
    halfwidth=np.where(all_angles,math.pi,halfwidth)
    # Directed angular intervals repeat every revolution.  The first
    # interval intersecting zero gives first physical disk contact, including
    # a start disk and a wrap across the 2*pi branch cut.
    winding=np.ceil(-(travel+halfwidth)/(2*math.pi))
    interval_start=travel-halfwidth+winding*2*math.pi
    interval_end=travel+halfwidth+winding*2*math.pi
    entry=np.maximum(0.,interval_start)
    hit=potential&nonzero&(entry<=np.minimum(span,interval_end)+1e-10)
    hit=np.where(~nonzero,all_angles,hit)
    entry=np.where(~nonzero,0.,entry)
    return hit,np.clip(entry/span,0.,1.)


def swept_level(primitives, timing_rows, *, grid_origin_xy, pitch_mm, shape_yx,
                axial_level_mm, profile_layers, flute_length_mm, start_tick, end_tick):
    """Return first cutter-contact ticks at one local axial stock slice.

    ``timing_rows`` are the ``time_path`` per-primitive records; their cumulative
    minutes drive the same physical path used by the viewer and contacts.
    Rapid moves never remove material.  The caller must separately certify
    safe-tip and stock clearance of every motion segment.
    """
    if len(primitives)!=len(timing_rows):
        raise ValueError('one timing row per primitive required')
    origin=np.asarray(grid_origin_xy,float)
    pitch=float(pitch_mm)
    shape=tuple(map(int,shape_yx))
    if (origin.shape!=(2,) or not np.isfinite(origin).all() or not math.isfinite(pitch)
            or pitch<=0 or len(shape)!=2 or any(v<=0 for v in shape)):
        raise ValueError('invalid sweep grid')
    flute=float(flute_length_mm)
    axial=float(axial_level_mm)
    if not math.isfinite(flute) or flute<=0 or not math.isfinite(axial):
        raise ValueError('finite positive flute and axial slice required')
    if not (0<=start_tick<end_tick<=65534):
        raise ValueError('operation tick interval must fit the retained sentinel')
    layers=tuple((float(r),float(o)) for r,o in profile_layers)
    if not layers or any(not math.isfinite(r) or not math.isfinite(o) or r<=0 or o<0 or o>flute
                         for r,o in layers):
        raise ValueError('finite positive cutter profile layers required')
    events=np.full(shape,RETAINED,np.uint16)
    total=float(timing_rows[-1]['end_min']) if timing_rows else 0.
    if not math.isfinite(total) or total<0:
        raise ValueError('finite path duration required')
    if total==0:
        return events
    prior=0.
    for row in timing_rows:
        start_min=float(row['start_min'])
        end_min=float(row['end_min'])
        if (not math.isfinite(start_min) or not math.isfinite(end_min)
                or start_min<prior-1e-9 or end_min<start_min-1e-9):
            raise ValueError('finite monotone primitive timing required')
        prior=end_min
    max_radius=max(r for r,_ in layers)
    for p,timing in zip(primitives,timing_rows):
        if p['motion']=='rapid':
            continue
        start=np.asarray(p['start_mm'],float)
        end=np.asarray(p['end_mm'],float)
        if p['kind'] in ('arc','helix'):
            bounds=_circular_bounds(p)
        else:
            bounds=np.stack((start[:2],end[:2]))
        x0,x1,y0,y1=_box(origin,pitch,shape,bounds,max_radius)
        if x1<=x0 or y1<=y0:
            continue
        xx=origin[0]+np.arange(x0,x1)*pitch
        yy=origin[1]+np.arange(y0,y1)*pitch
        x,y=np.meshgrid(xx,yy)
        for radius,offset in layers:
            if p['kind']=='line':
                hit,parameter=_line_contact(p,x,y,axial,float(radius),float(offset),flute)
            elif p['kind']=='arc':
                hit,parameter=_arc_contact(p,x,y,axial,float(radius),float(offset),flute)
            else:
                hit,parameter=helix_contact(p,x,y,axial,float(radius),float(offset),flute)
            if not np.any(hit):
                continue
            minutes=float(timing['start_min'])+parameter*(float(timing['end_min'])-float(timing['start_min']))
            ticks=np.clip(np.ceil(start_tick+minutes/total*(end_tick-start_tick)-1e-10),
                          start_tick+1,end_tick).astype(np.uint16)
            block=events[y0:y1,x0:x1]
            np.minimum(block,np.where(hit,ticks,RETAINED),out=block)
    return events
