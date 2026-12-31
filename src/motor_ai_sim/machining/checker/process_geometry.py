"""Geometry-derived indexed setups and analytic drill/turning support metadata."""
import math
import numpy as np

def principal_axis(faces):
    cylinders=[f for f in faces if f['type']=='Cylinder']
    if not cylinders:return np.array([0.,0.,1.]),np.zeros(3),0.
    f=max(cylinders,key=lambda f:f['area_mm2']);a=np.array(f['axis']);a*=1 if a[np.argmax(np.abs(a))]>0 else -1
    origin=np.array(f['axis_origin_mm']);radius=max((f['radius_mm'] for f in cylinders if abs(np.dot(f['axis'],a))>.999 and np.linalg.norm(np.cross(np.array(f['axis_origin_mm'])-origin,a))<.01),default=1.)
    return a,origin,radius

def setup_candidates(faces):
    a,origin,radius=principal_axis(faces);raw=[a,-a];evidence=[]
    for f in faces:
        delta=np.array(f['center_mm'])-origin;radial=delta-a*np.dot(delta,a)
        if np.linalg.norm(radial)<max(2.,radius*.45):continue
        if f['type'] in ('Cylinder','Cone'):
            d=np.array(f['axis'])
            if abs(np.dot(d,a))>.05:continue
            if f['type']=='Cylinder' and not f.get('internal'):continue
            if abs(np.dot(d,radial)/np.linalg.norm(radial))<.8:continue
        elif f['type']=='Plane':
            d=np.array(f['normal'])
            if abs(np.dot(d,a))>.05 or abs(np.dot(d,radial)/np.linalg.norm(radial))<.985:continue
        else:continue
        if np.dot(d,radial)<0:d=-d
        if not any(np.dot(d,x)>1-1e-6 for x in raw):raw.append(d)
        evidence.append({'face':f['face'],'type':f['type'],'direction':d.tolist(),'index_degrees':float(math.degrees(math.atan2(d[1],d[0]))%360)})
    # Cartesian side approaches are essential for external waists between
    # flanges. Attach their actual coaxial exterior faces so already accessible
    # outside walls can be pruned without losing recessed necks.
    exterior=[f for f in faces if f['type']=='Cylinder' and not f.get('internal') and abs(np.dot(f['axis'],a))>.99999 and np.linalg.norm(np.cross(np.array(f['axis_origin_mm'])-origin,a))<.01]
    for xyz in [(1,0,0),(-1,0,0),(0,1,0),(0,-1,0),(0,0,1),(0,0,-1)]:
        d=np.array(xyz,float)
        if abs(np.dot(d,a))>.99999:continue
        if not any(np.dot(d,x)>1-1e-6 for x in raw):raw.append(d)
        for f in exterior:evidence.append({'face':f['face'],'type':'external cylinder side access','direction':d.tolist(),'index_degrees':float(math.degrees(math.atan2(d[1],d[0]))%360)})
    for f in faces:
        if f['type']!='Plane' or f['area_mm2']<max(20.,.03*sum(x['area_mm2'] for x in faces)):continue
        d=np.array(f['normal'],float)
        if not any(np.dot(d,x)>1-1e-6 for x in raw):raw.append(d)
        evidence.append({'face':f['face'],'type':'large plane normal','direction':d.tolist(),'index_degrees':float(math.degrees(math.atan2(d[1],d[0]))%360)})
    # Axisymmetric or nearly axisymmetric turned parts start with both axial
    # directions; radial indexed features add their own geometry-derived axes.
    # Non-axial layouts retain the orthogonal alternatives.
    share=sum(f['area_mm2'] for f in faces if (f['type']=='Plane' and abs(np.dot(f['normal'],a))>.999) or (f['type'] in ('Cylinder','Cone','Toroid') and abs(np.dot(f['axis'],a))>.999))/max(1,sum(f['area_mm2'] for f in faces))
    if share<.65 and len(raw)==2:raw.extend([np.array(x,float) for x in [(1,0,0),(-1,0,0),(0,1,0),(0,-1,0)]])
    unique=[]
    for d in raw:
        d=np.asarray(d,float);d/=np.linalg.norm(d)
        if not any(np.dot(d,x)>1-1e-6 for x in unique):unique.append(d)
    return unique,evidence

def geometric_drill_diameters(model):
    # Named geometry-sized drilling/reaming operations; diameter availability and
    # thread intent are drawing/shop inputs, not inferred from a feature name.
    return sorted(set(round(2*f['radius_mm'],9) for f in model['faces'] if f['type']=='Cylinder' and f.get('internal') and f.get('u_span_rad',0)>2*math.pi-1e-5 and 2*f['radius_mm']<=12))
