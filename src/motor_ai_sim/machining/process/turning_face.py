"""Explicit free-end facing passes, in axial/radial millimetres."""
import math
import numpy as np


def prepend_facing(path, stock, axis, origin, radial, target_interval, reverse, ap):
    length = float(stock.get('length_mm') or 0.)
    radius = float(stock.get('diameter_mm') or 0.)/2
    lo, hi = target_interval
    center = stock.get('center_mm')
    axial_center = float((np.asarray(center)-origin) @ axis) if center is not None else (lo+hi)/2
    end = axial_center+length/2 if reverse else axial_center-length/2
    target = hi if reverse else lo
    amount = end-target if reverse else target-end
    if amount <= 1e-8 or radius <= 0 or ap <= 0:
        return path, 0, None
    count = int(math.ceil(amount/ap-1e-10))
    facing = []
    previous = end
    clearance = radius+max(1.,ap)
    for index in range(count):
        plane = max(target, end-(index+1)*ap) if reverse else min(target,end+(index+1)*ap)
        slab = sorted((previous,plane))
        for kind, r in (('rapid',clearance),('cut',radius),('cut',0.),('retract',clearance)):
            xyz = origin+axis*plane+radial*r
            facing.append(dict(zip(('x','y','z'),map(float,xyz)),kind=kind,
                axial_mm=float(plane),target_radius_mm=float(r),finished_radius_mm=0.,
                pass_index=index,pass_kind='face',face_slab_mm=slab,face_stock_radius_mm=radius))
        previous=plane
    shifted=[dict(point,pass_index=point['pass_index']+count) for point in path]
    return facing+shifted,count,sorted((end,target))


def facing_contact(points, axis, origin, cuts):
    """Return slab occupancy and radial first-contact tick for an inward face."""
    delta=points-origin
    axial=np.sum(delta*axis,axis=-1)
    radial=np.linalg.norm(delta-axial[...,None]*axis,axis=-1)
    lo,hi=cuts[0]['face_slab_mm']
    radius=float(cuts[0]['face_stock_radius_mm'])
    hit=(axial>=lo-1e-10)&(axial<=hi+1e-10)&(radial<=radius+1e-10)
    fraction=np.clip((radius-radial)/radius,0.,1.)
    event=cuts[0]['tick']+fraction*(cuts[-1]['tick']-cuts[0]['tick'])
    return hit,event
