"""Recognise periodic bore geometry as a drawing task, never certify a thread."""
import numpy as np

def periodic_bores(model,triangles,face_ids):
    groups={}
    for f in model['faces']:
        if f['type']!='Cylinder' or not f.get('internal') or not 1<=f['radius_mm']<=3.2 or abs(f['axis'][2])<.99999:continue
        o=f['axis_origin_mm'];key=(round(o[0],4),round(o[1],4),round(f['radius_mm'],5))
        groups.setdefault(key,[]).append(f)
    result=[]
    for (x,y,r),faces in groups.items():
        if any(np.linalg.norm(np.array(h['origin_mm'][:2])-[x,y])<.001 for h in result):continue
        pitch=None
        for span in (2*np.pi,np.pi):
            full=[f for f in faces if abs(f.get('u_span_rad',0)-span)<1e-4]
            levels=np.array(sorted(set(round(sum(f['axial_range_mm'])/2*f['axis'][2]+f['axis_origin_mm'][2],4) for f in full)))
            if len(levels)<4:continue
            gap=np.diff(levels);core=gap[1:-1] if len(gap)>=5 else gap;candidate=float(np.median(core))
            # End bands can be axially trimmed while keeping their angular
            # span. Require a periodic interior, and bounded end gaps.
            if .249<=candidate<=1.5 and np.max(np.abs(core-candidate))<.01 and np.all(gap>0) and np.max(gap)<candidate*1.5:pitch=candidate;break
        if pitch is None:continue
        coax=[f for (xx,yy,rr),ff in groups.items() if abs(xx-x)<.001 and abs(yy-y)<.001 and abs(rr-r)<.5 for f in ff]
        r=max(f['radius_mm'] for f in coax)
        zz=[v*f['axis'][2]+f['axis_origin_mm'][2] for f in coax for v in f['axial_range_mm']];lo,hi=min(zz),max(zz)
        owned=[];flanks=[]
        for f in model['faces']:
            if f['type'] not in ('Cylinder','BSplineSurface','Cone'):continue
            if np.linalg.norm(np.array(f['center_mm'][:2])-[x,y])>r+.1:continue
            t=triangles[face_ids==f['face']]
            if not len(t):continue
            if t[:,:,2].min()<lo-.1 or t[:,:,2].max()>hi+.1:continue
            rad=np.linalg.norm(t[:,:,:2]-[x,y],axis=2)
            if rad.max()>r+.1:continue
            owned.append(f['face'])
            if f['type']=='BSplineSurface':flanks.append(f['face'])
        if len(flanks)<2:continue
        result.append({'axis':[0.,0.,1.],'origin_mm':[x,y,0.],'radius_mm':r,'z_range_mm':[lo,hi],'repeat_pitch_mm':pitch,'faces':owned,'flank_faces':flanks,'point_mm':[x+r,y,(lo+hi)/2],'kind':'periodic_bore_drawing_required','source':'calculated periodic cylindrical bands and spline flanks; thread specification from drawing','note':'Possible modelled thread. Tap size/pitch/class, core drill, blind-end clearance and gauges require drawing/shop confirmation. No thread or thread-milling certification.'})
    return result
