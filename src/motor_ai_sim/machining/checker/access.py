"""Continuous full-width contacts and geometry versus inventory evidence."""
import numpy as np


def disk_height(grid,point,radius):
    q=np.asarray(point)@grid.frame.T;xy=q[:2]
    lo=np.maximum(0,np.floor((xy-radius-grid.origin)/grid.pitch).astype(int))
    hi=np.minimum(np.array(grid.height.shape[::-1])-1,np.ceil((xy+radius-grid.origin)/grid.pitch).astype(int))
    if np.any(hi<lo):return grid.bottom-1000
    x=grid.origin[0]+np.arange(lo[0],hi[0]+1)*grid.pitch-xy[0]
    y=grid.origin[1]+np.arange(lo[1],hi[1]+1)*grid.pitch-xy[1]
    mask=x[None,:]**2+y[:,None]**2<=radius**2
    patch=grid.height[lo[1]:hi[1]+1,lo[0]:hi[0]+1]
    return float(patch[mask].max(initial=grid.bottom-1000))


def clear_approach(points,direction,triangles):
    """Every contact ray must reach free space; no setup raster is required."""
    direction=np.asarray(direction);triangles=np.asarray(triangles)
    e1=triangles[:,1]-triangles[:,0];e2=triangles[:,2]-triangles[:,0]
    h=np.cross(direction,e2);det=np.einsum('ij,ij->i',e1,h)
    valid=np.abs(det)>1e-10
    inverse=np.zeros_like(det);inverse[valid]=1/det[valid]
    for point in points:
        delta=point-triangles[:,0];u=inverse*np.einsum('ij,ij->i',delta,h)
        q=np.cross(delta,e1);v=inverse*(q@direction);distance=inverse*np.einsum('ij,ij->i',e2,q)
        if np.any(valid&(u>=-1e-8)&(v>=-1e-8)&(u+v<=1+1e-8)&(distance>1e-5)):return False
    return True


def edge_contact(edge,grid,tool,*,setups=None,directions=None,triangles=None):
    normals=np.asarray(edge['normals']);points=np.asarray(edge['samples_mm'])
    if setups is not None:
        bisector=normals.sum(0);bisector/=max(np.linalg.norm(bisector),1e-12)
        candidates=[d for d in directions if any(np.dot(n,d)>1-1e-5 and np.dot(m,d)>-1e-5 for n,m in (normals,normals[::-1]))]
        visible=[];untested=[];blocked=[];depths=[]
        for d in candidates:
            setup=next((s for s in setups if np.dot(s['direction'],d)>1-1e-6),None)
            if setup is None:
                # An untested axis is not automatically an available approach.
                # Exact triangle rays reject walls that close an R0 pocket.
                target=untested if triangles is None or clear_approach(points+bisector*.05,d,triangles) else blocked
                target.append(np.asarray(d).tolist());continue
            g=setup['grid'];tol=max(.075,1.5*g.pitch)
            if np.all(g.query(g.height,points+bisector*tol)>=-tol):
                visible.append(setup['id'])
                depths.append(max(0.,max(disk_height(g,p,.5)-float(p@d) for p in points)))
        return dict(compatible_axes=len(candidates),visible_setups=visible,untested_directions=untested,
                    blocked_untested_directions=blocked,required_reach_mm=min(depths) if depths else None)
    direction=grid.frame[2]
    side=next((m for n,m in (normals,normals[::-1]) if np.dot(n,direction)>1-1e-5 and abs(np.dot(m,direction))<1e-5),None)
    if side is None:return False
    if any(np.dot(width['axis'],direction)>1-1e-6 and tool.diameter>width['width_mm']+1e-6 for width in edge.get('slot_widths',[])):return False
    radius=tool.diameter/2;tol=.04 if grid.pitch<=.050001 else 1.5*grid.pitch
    # The contact position is supplied by the B-rep tangent planes, not snapped
    # to grid centers. The existing bore-fit raster uncertainty applies only
    # to the cutting perimeter; neck/shank/nut use their full radii.
    poses=points+side*radius
    for p in poses:
        z=float(p@direction)
        if disk_height(grid,p,max(.01,radius-max(.075,1.5*grid.pitch)))>z+tol:return False
        steps=[(tool.neck_diameter,tool.flute_length),(tool.shank_diameter,tool.reach)]
        steps += [(diameter,tool.stickout+offset-1.) for diameter,offset in tool.holder_steps]
        if any(z+axial+tol<grid.top and disk_height(grid,p,diameter/2)>z+axial+tol for diameter,axial in steps):return False
    return True


def tool_requirement(issue,model,result):
    """Explicit tooling requirement; never a fabricated catalogue article."""
    point=np.asarray(issue['point_mm']);face_ids=set(issue.get('faces',[]))
    cylinders=[f for f in model['faces'] if f['type']=='Cylinder' and f.get('internal')]
    def distance(face):
        axis=np.asarray(face['axis']);q=point-np.asarray(face['axis_origin_mm']);z=float(q@axis)
        return abs(float(np.linalg.norm(q-z*axis))-face['radius_mm'])+max(face['axial_range_mm'][0]-z,z-face['axial_range_mm'][1],0)
    nearby=min(cylinders,key=distance,default=None)
    diameter=min((t['diameter'] for t in result['input']['cutters'] if not t.get('corner_radius')),default=1.)
    reach=issue.get('approach_evidence',{}).get('required_reach_mm')
    if nearby and (nearby['face'] in face_ids or distance(nearby)<.2):
        diameter=min(2.,2*nearby['radius_mm'])
        reach=float(np.ptp(nearby['axial_range_mm']))
    if reach is None:
        sizes=issue.get('size_mm') or [0.]
        reach=max(sizes)
        if not reach and face_ids:
            bounds=[f.get('bbox_mm') for f in model['faces'] if f['face'] in face_ids and f.get('bbox_mm')]
            if bounds:reach=max(float(np.ptp(np.asarray(b),axis=0).max()) for b in bounds)
    reach=round(max(.05,float(reach)),3)
    return dict(diameter_mm=diameter,reach_mm=reach,faces=sorted(face_ids),point_mm=point.tolist(),
                area_mm2=issue.get('area_mm2',issue.get('length_mm',diameter)*diameter),
                volume_mm3=issue.get('volume_mm3',0),source='geometric requirement; availability unverified',
                text=f'not in the catalogue: D{diameter:g}, reach {reach:g} mm')


def slot_widths(edge,edges):
    """Opposing B-rep wall/floor rims give an exact full-width slot limit."""
    widths=[];normals=np.asarray(edge['normals']);point=np.asarray(edge['point_mm']);tangent=np.asarray(edge['tangent'])
    for i,(axis,side) in enumerate(((normals[0],normals[1]),(normals[1],normals[0]))):
        floor=edge['faces'][i]
        for other in edges:
            if other is edge or floor not in other['faces'] or abs(np.dot(tangent,other['tangent']))<1-1e-6:continue
            j=other['faces'].index(floor);opposed=np.asarray(other['normals'][1-j])
            if np.dot(side,opposed)>-1+1e-6:continue
            delta=np.asarray(other['point_mm'])-point
            width=float(delta@side)
            if width<=1e-6 or abs(float(delta@axis))>1e-5:continue
            if abs(float(delta@tangent))>(edge['length_mm']+other['length_mm'])/2:continue
            widths.append(dict(axis=axis.tolist(),width_mm=width))
    return widths
