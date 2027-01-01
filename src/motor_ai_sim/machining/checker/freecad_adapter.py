"""The only module importing FreeCAD/Part. Returns ordinary arrays and JSON data.

Run with FreeCAD's bundled Python, or export geometry.npz plus geometry.json for
the portable worker. Face and edge IDs are one-based STEP import topology IDs.
"""
import hashlib
import json
import time
from pathlib import Path
import numpy as np


def load_step(path,deflection=.02):
    import FreeCAD as App
    import Part
    import MeshPart
    t=time.perf_counter(); path=Path(path)
    shape=Part.Shape();shape.read(str(path))
    if len(shape.Solids)!=1 or not shape.isValid():
        raise ValueError('Input must be one valid closed solid')
    # Mesh the connected solid first. Meshing faces in isolation can choose
    # different edge polygons on opposite sides of a shared STEP seam.
    # Populate OCC's shared triangulations before extracting each face's IDs.
    # Explicit absolute deflection avoids the much denser default STEP mesh on
    # heavily split B-reps while retaining shared OCC edge triangulations.
    MeshPart.meshFromShape(Shape=shape,LinearDeflection=deflection,AngularDeflection=.35,Relative=False)
    faces=shape.Faces; edges=shape.Edges
    tri=[]; face_ids=[]; metadata=[]; lookup={};surfaces=[];normal_functions=[]
    for i,f in enumerate(faces):
        surf=f.Surface;typ=type(surf).__name__
        uv=f.ParameterRange
        p=f.valueAt((uv[0]+uv[1])/2,(uv[2]+uv[3])/2)
        normal=f.normalAt((uv[0]+uv[1])/2,(uv[2]+uv[3])/2)
        surfaces.append(surf)
        # Analytic normals avoid repeated inverse surface parameter solves on
        # hundreds of split cylinders/tori. Calibrate to oriented normalAt once.
        axis_value=surf.Axis if typ in ('Plane','Cylinder','Cone','Toroid') else None
        center_value=surf.Center if typ in ('Cylinder','Cone','Toroid') else None
        angle_value=surf.SemiAngle if typ=='Cone' else 0.
        major_value=surf.MajorRadius if typ=='Toroid' else 0.
        def raw_normal(q,kind=typ,axis=axis_value,center=center_value,angle=angle_value,major=major_value):
            if kind=='Plane':return axis
            if kind in ('Cylinder','Cone','Toroid'):
                delta=q-center;radial=delta-axis*delta.dot(axis)
                radial.normalize()
                if kind=='Cylinder':return radial
                if kind=='Cone':
                    import math
                    return radial*math.cos(angle)-axis*math.sin(angle)
                n=delta-radial*major;n.normalize();return n
            return None
        rn=raw_normal(p)
        sign=1 if rn is None or rn.dot(normal)>0 else -1
        if rn is None:normal_functions.append(lambda q,f=f,s=surf:f.normalAt(*s.parameter(q)))
        else:normal_functions.append(lambda q,fn=raw_normal,sign=sign:fn(q)*sign)
        info={'face':i+1,'type':typ,'area_mm2':f.Area,
              'center_mm':list(p),'center_source':'area-weighted display triangulation','normal':list(normal)}
        if typ in ('Cylinder','Cone','Toroid'):
            info['axis']=list(surf.Axis);info['axis_origin_mm']=list(surf.Center)
        if typ=='Cylinder':
            info['radius_mm']=surf.Radius
            info['u_span_rad']=uv[1]-uv[0]
            radial=p-surf.Center-surf.Axis*((p-surf.Center).dot(surf.Axis))
            info['internal']=normal.dot(radial)<0
        if typ=='Toroid':
            info['major_radius_mm']=surf.MajorRadius
            info['minor_radius_mm']=surf.MinorRadius
            info['u_range_rad']=[uv[0],uv[1]];info['v_range_rad']=[uv[2],uv[3]]
        if typ=='Cone':
            info['semi_angle_rad']=surf.SemiAngle
        if typ=='Plane': info['plane_point_mm']=list(p)
        metadata.append(info)
        points,indices=f.tessellate(deflection)
        points=np.array([list(v) for v in points]);indices=np.array(indices,dtype=int)
        if typ=='Cylinder' and len(points):
            axial=(points-np.array(list(surf.Center)))@np.array(list(surf.Axis))
            info['axial_range_mm']=[float(axial.min()),float(axial.max())]
        if len(indices):
            ts=points[indices]
            weights=np.linalg.norm(np.cross(ts[:,1]-ts[:,0],ts[:,2]-ts[:,0]),axis=1)
            if weights.sum()>0:info['center_mm']=np.average(ts.mean(axis=1),axis=0,weights=weights).tolist()
            # FreeCAD face tessellation winding depends on orientation; normalAt
            # is the authoritative outward normal on the oriented solid.
            for sample in ts:
                cross=np.cross(sample[1]-sample[0],sample[2]-sample[0])
                if np.linalg.norm(cross)>1e-10:
                    q=App.Vector(*sample.mean(axis=0))
                    n=normal_functions[i](q)
                    if np.dot(cross,list(n))<0: ts=ts[:,[0,2,1]]
                    break
            tri.extend(ts);face_ids.extend([i+1]*len(ts))
        for e in f.Edges:lookup.setdefault(e.hashCode(),[]).append((i,e))
    concave=[]
    def edge_normal(index,edge,point,parameter):
        if metadata[index]['type'] in ('Plane','Cylinder','Cone','Toroid'):return normal_functions[index](point)
        # STEP edges already carry exact UV curves. Avoid solving an inverse
        # B-spline surface parameter problem at every thread flank edge.
        try:
            curve,first,last=faces[index].curveOnSurface(edge)
            uv=curve.value(parameter)
            if (faces[index].valueAt(uv.x,uv.y)-point).Length<1e-5:
                return faces[index].normalAt(uv.x,uv.y)
        except Exception:pass
        return normal_functions[index](point)
    for j,e in enumerate(edges):
        adj=[a for a in lookup.get(e.hashCode(),[]) if a[1].isSame(e)]
        if len(adj)!=2 or adj[0][0]==adj[1][0]:continue
        (i,fe),(k,_) = adj
        v=(e.FirstParameter+e.LastParameter)/2;p=e.valueAt(v)
        try:
            n=edge_normal(i,e,p,v)
            m=edge_normal(k,e,p,v)
        except Exception:continue
        if n.dot(m)>1-1e-7:continue
        tangent=fe.tangentAt((fe.FirstParameter+fe.LastParameter)/2)
        if fe.Orientation=='Reversed':tangent=-tangent
        # Face.Edges already carries orientation inherited from its face.
        # Do not reverse a second time for Face.Orientation == Reversed.
        sign=m.dot(n.cross(tangent))
        if sign<=1e-6:continue
        samples=[list(e.valueAt(e.FirstParameter+(e.LastParameter-e.FirstParameter)*a)) for a in (.1,.5,.9)]
        concave.append({'edge':j+1,'faces':[i+1,k+1],'curve':type(e.Curve).__name__,
                        'point_mm':list(p),'samples_mm':samples,'length_mm':e.Length,
                        'tangent':list(e.tangentAt(v)),'normals':[list(n),list(m)],
                        'radius_mm':0.,'dihedral_sine':sign})
    bb=shape.BoundBox
    model={'name':path.stem,'input':str(path.resolve()),'input_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
           'kernel':'FreeCAD '+'.'.join(App.Version()[:3]),'deflection_mm':deflection,
           'volume_mm3':shape.Volume,'area_mm2':sum(f['area_mm2'] for f in metadata),
           'bbox_mm':[[bb.XMin,bb.YMin,bb.ZMin],[bb.XMax,bb.YMax,bb.ZMax]],
           'faces':metadata,'concave_edges':concave,'valid_solid':True,
           'extraction_seconds':time.perf_counter()-t}
    from .engraving_geometry import detect_markings
    model['engravings']=detect_markings(shape,metadata)
    return model,np.array(tri,float),np.array(face_ids,np.int32)


def export_geometry(folder,model,triangles,face_ids):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    (folder/'geometry.json').write_text(json.dumps(model,indent=2),encoding='utf-8')
    np.savez_compressed(folder/'geometry.npz',triangles=triangles,face_ids=face_ids)


def load_geometry(folder):
    folder=Path(folder)
    model=json.loads((folder/'geometry.json').read_text(encoding='utf-8'))
    with np.load(folder/'geometry.npz',allow_pickle=False) as data:
        return model,data['triangles'],data['face_ids']
