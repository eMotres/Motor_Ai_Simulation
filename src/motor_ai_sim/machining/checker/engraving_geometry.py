"""Recognise shallow closed markings from STEP topology, without part names.

This is process classification, not a font recogniser or a laser qualification.
Only a small planar cap bounded entirely by shallow walls on one larger support
face qualifies. Wide/deep pockets, open slots and isolated edge remnants do not.
"""
import math
import numpy as np


def _narrow_cap(face, maximum=1.5):
    """Upper bound on stroke width from closed boundaries and triangle cells."""
    from scipy.spatial import cKDTree
    boundary=[]
    for edge in face.Edges:
        boundary.extend([list(p) for p in edge.discretize(Number=max(2,math.ceil(edge.Length/.025)+1))])
    if not boundary:return None
    tree=cKDTree(np.asarray(boundary))
    vertices,indices=face.tessellate(.01)
    if not indices:return None
    pending=np.asarray([list(p) for p in vertices])[np.asarray(indices)]
    bound=0.;cells=0
    while len(pending):
        centers=pending.mean(1)
        radius=np.linalg.norm(pending-centers[:,None,:],axis=2).max(1)
        distances=tree.query(centers)[0]
        if np.any(distances>maximum/2+.01):return None
        # Refine only uncertain cells. This accepts the 1.5 mm boundary to
        # 0.01 mm, instead of rejecting a stroke because of its sampling cell.
        upper=distances+radius
        done=(upper<=maximum/2+.005)|(radius<=.001)
        if np.any(done&(upper>maximum/2+.005)):return None
        if done.any():bound=max(bound,float((distances[done]+radius[done]).max()))
        cells+=int(done.sum())
        if cells+4*int((~done).sum())>200000:return None
        q=pending[~done]
        if not len(q):break
        a,b,c=q[:,0],q[:,1],q[:,2];ab=(a+b)/2;bc=(b+c)/2;ca=(c+a)/2
        pending=np.concatenate([np.stack(v,axis=1) for v in ((a,ab,ca),(ab,b,bc),(ca,bc,c),(ab,bc,ca))])
    width=2*bound
    return width if width<=maximum+.01 else None


def detect_markings(shape, metadata):
    """Exact shared-edge ownership plus measured <=0.6 mm depth / 1.5 mm stroke."""
    faces=shape.Faces;edges=shape.Edges
    links={};edge_ids={}
    for ei,edge in enumerate(edges,1):edge_ids.setdefault(edge.hashCode(),[]).append((ei,edge))
    for fi,face in enumerate(faces):
        for edge in face.Edges:links.setdefault(edge.hashCode(),[]).append((fi,edge))
    def adjacent(edge):return {i for i,e in links.get(edge.hashCode(),[]) if e.isSame(edge)}
    def ids(edge):return [i for i,e in edge_ids.get(edge.hashCode(),[]) if e.isSame(edge)]
    result=[]
    for ci,(cap,meta) in enumerate(zip(faces,metadata)):
        if meta['type']!='Plane' or not .01<cap.Area<=100 or not cap.Wires or not all(w.isClosed() for w in cap.Wires):continue
        normal=np.asarray(meta['normal']);origin=np.asarray(meta['center_mm'])
        vertices=np.asarray([list(v.Point) for v in cap.Vertexes])
        if not len(vertices) or np.linalg.norm(np.ptp(vertices,axis=0))>25:continue
        walls=set();valid=True
        for edge in cap.Edges:
            other=adjacent(edge)-{ci}
            if len(other)!=1:valid=False;break
            walls.update(other)
        if not valid or not walls:continue
        levels=[];supports=set()
        for wi in walls:
            wall=faces[wi];wm=metadata[wi]
            if abs(float(np.dot(wm['normal'],normal)))>.02:valid=False;break
            pts=np.asarray([list(v.Point) for v in wall.Vertexes])
            if not len(pts):valid=False;break
            z=(pts-origin)@normal
            lo,hi=float(z.min()),float(z.max())
            if (hi-lo)>.60001 or hi-lo<.005 or min(abs(lo),abs(hi))>1e-4:valid=False;break
            level=hi if abs(lo)<1e-4 else lo;levels.append(level)
            neighbours=set()
            for edge in wall.Edges:neighbours |= adjacent(edge)
            parents={i for i in neighbours-{ci}-walls if metadata[i]['type']=='Plane'
                     and np.dot(metadata[i]['normal'],normal)>.99999
                     and abs(float((np.asarray(metadata[i]['center_mm'])-origin)@normal)-level)<1e-4}
            if not parents:valid=False;break
            supports |= parents
        if not valid or not supports or max(levels)-min(levels)>1e-4:continue
        # Counters inside 0/8 are separate coplanar support faces. The outer
        # contour must still meet a substantially larger surrounding face.
        parent=max(supports,key=lambda i:faces[i].Area)
        if faces[parent].Area<=4*cap.Area:continue
        width=_narrow_cap(cap)
        if width is None:continue
        owned={ci}|walls
        owned_edges=sorted({eid for wi in walls for edge in faces[wi].Edges
                            if adjacent(edge).issubset(owned|supports) for eid in ids(edge)})
        allpts=np.asarray([list(v.Point) for wi in owned for v in faces[wi].Vertexes])
        result.append({'id':f'engraving-{ci+1}','kind':'engraving','cap_face':ci+1,
                       'faces':sorted(i+1 for i in owned),'edges':owned_edges,'support_face':parent+1,
                       'depth_mm':abs(levels[0]),'raised':levels[0]<0,'stroke_width_mm':width,'stroke_tolerance_mm':.01,
                       'point_mm':meta['center_mm'],'direction':normal.tolist(),
                       'bbox_mm':[allpts.min(0).tolist(),allpts.max(0).tolist()],
                       'outline_length_mm':sum(e.Length for e in cap.Edges),
                       'cap_area_mm2':cap.Area,'method':'closed STEP cap, shallow shared walls, one support, bounded stroke width'})
    return result
