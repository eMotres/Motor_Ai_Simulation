"""Assign only verified shallow marking faces/edges to the engraving process."""
import numpy as np


def marking_points(points, markings, triangles, face_ids):
    """Volume ownership: union of the measured cap extrusions, including holes."""
    from .kernel import basis
    points=np.asarray(points);owned=np.zeros(len(points),bool)
    for mark in markings:
        frame=basis(mark['direction']);origin=np.asarray(mark['point_mm'])
        q=(points-origin)@frame.T;depth=mark['depth_mm']
        low,high=(-depth,0.) if mark['raised'] else (0.,depth)
        candidates=np.flatnonzero(~owned&(q[:,2]>=low-1e-5)&(q[:,2]<=high+1e-5))
        if not len(candidates):continue
        tri=(triangles[face_ids==mark['cap_face']]-origin)@frame.T
        for t in tri:
            a,b,c=t[:,:2];v=b-a;w=c-a;det=v[0]*w[1]-v[1]*w[0]
            if abs(det)<1e-12:continue
            d=q[candidates,:2]-a
            u=(d[:,0]*w[1]-d[:,1]*w[0])/det;vv=(v[0]*d[:,1]-v[1]*d[:,0])/det
            owned[candidates[(u>=-1e-7)&(vv>=-1e-7)&(u+vv<=1+1e-7)]]=True
    return owned


def engraving_issue(issue, markings, residual_points, triangles, face_ids, complete):
    owned_faces={f for m in markings for f in m['faces']}
    if issue.get('kind')=='sharp_concave_edge':
        return any(issue.get('edge') in m['edges'] for m in markings)
    faces=set(issue.get('faces',[]))
    if issue.get('kind')=='unreached_surface':return bool(faces and faces.issubset(owned_faces))
    if issue.get('kind')!='swept_residual' or not complete:return False
    box=np.asarray(issue.get('bbox_mm',[]),float)
    if box.shape!=(2,3):return False
    pts=residual_points[np.all((residual_points>=box[0]-1e-5)&(residual_points<=box[1]+1e-5),axis=1)]
    return bool(len(pts) and marking_points(pts,markings,triangles,face_ids).all())


def engraving_operations(markings, rates):
    """Separate assumed engraving pass; never a fictitious catalogue cutter."""
    if not markings:return []
    profile=rates.get('engraving',{})
    feed=float(profile.get('feed_mm_min',300.));step=float(profile.get('depth_per_pass_mm',.1))
    if not np.isfinite(feed) or feed<=0 or not np.isfinite(step) or step<=0:
        raise ValueError('Positive engraving feed and depth per pass are required')
    groups={}
    for mark in markings:
        key=tuple(round(float(x),6) for x in mark['direction'])
        groups.setdefault(key,[]).append(mark)
    ops=[]
    for i,(direction,rows) in enumerate(groups.items(),1):
        # Perimeter/2 estimates the centreline of a narrow closed stroke.
        # Raised text also clears the surrounding footprint; this is a budget,
        # not a certified laser/cutter toolpath or a catalogue feed recommendation.
        length=sum(m['outline_length_mm']/(1 if m['raised'] else 2)*np.ceil(m['depth_mm']/step) for m in rows)
        ops.append({'id':f'engraving-{i}','type':'engraving','title':'Engraving','machine':'engraving',
                    'setup':f'E{i}','side_up':list(direction),'regions':[],
                    'tool':'Engraving cutter / laser','assumed':True,'cutting_min':float(length/feed),
                    'feed_mm_min':feed,'ap_mm':step,'depth_mm':max(m['depth_mm'] for m in rows),
                    'faces':sorted({f for m in rows for f in m['faces']}),'mark_count':len(rows),
                    'path_length_mm':float(length),'time_source':'assumed engraving process; confirm equipment and passes',
                    'rpm':None,'diameter_mm':None,'needed_stickout_mm':None,'collet_size':None})
    return ops
