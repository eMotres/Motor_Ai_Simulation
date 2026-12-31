"""Fixed-axis through-drill alternatives, kept separate from milling time budgets."""
import math
import numpy as np
from .kernel import Cutter


def through_drill_options(model,setups,diameters,fit_function):
    options=[]
    for diameter in diameters:
        diameter=float(diameter)
        if not math.isfinite(diameter) or diameter<=0:raise ValueError('Drill diameters must be positive finite mm')
        tip_length=diameter/2/math.tan(math.radians(59))
        # Virtual flat reference at the cylinder end, shifted from the drill tip.
        virtual=Cutter(f'DRILL{diameter:g}',diameter,flute_length=8*diameter-tip_length,
                       stickout=8*diameter+5-tip_length)
        for setup in setups:
            grid=setup['grid'];direction=grid.frame[2]
            _,face_ids=fit_function(model,grid,virtual,np.empty((0,3)),np.empty(0,int),setup['stock_top_mm']-grid.top)
            for f in model['faces']:
                if f['face'] not in face_ids:continue
                axis=np.array(f['axis']);origin=np.array(f['axis_origin_mm'])
                ends=np.array([origin+x*axis for x in f['axial_range_mm']])
                bottom=float((ends@direction).min());xy=(origin@grid.frame.T)[:2]
                radius=diameter/2
                ij0=np.maximum(0,np.floor((xy-radius-grid.origin)/grid.pitch).astype(int))
                ij1=np.minimum(np.array(grid.height.shape[::-1])-1,np.ceil((xy+radius-grid.origin)/grid.pitch).astype(int))
                xx=grid.origin[0]+np.arange(ij0[0],ij1[0]+1)*grid.pitch-xy[0]
                yy=grid.origin[1]+np.arange(ij0[1],ij1[1]+1)*grid.pitch-xy[1]
                rho=np.hypot(xx[None,:],yy[:,None]);inside=rho<max(.01,radius-.075)
                cone=bottom-tip_length+rho/math.tan(math.radians(59))
                h=grid.height[ij0[1]:ij1[1]+1,ij0[0]:ij1[0]+1]
                if np.any(h[inside]>cone[inside]+.025):continue
                options.append({'face':f['face'],'setup':setup['id'],'tool':f'DRILL{diameter:g}',
                    'diameter_mm':diameter,'point_angle_deg':118.,'tip_extension_mm':tip_length,
                    'total_tip_depth_mm':setup['stock_top_mm']-bottom+tip_length,
                    'shank_diameter_mm':virtual.shank_diameter,'flute_length_from_tip_mm':8*diameter,
                    'stickout_from_tip_mm':8*diameter+5,'holder_diameter_mm':virtual.holder_diameter,
                    'evidence':'Full analytic cylinder, sampled conical-tip/entry/shank/holder clearance',
                    'use':'Alternative through-drilling operation; not added to the milling time total. Confirm breakthrough support.'})
    return options


def catalogue_drill_options(model,setups,catalogue,material,fit_function):
    """Catalogue drills; blind flat bottoms retain an explicit point allowance."""
    from ..catalogue import active,label
    from ..tool_selection import matching_collet,process_record,minimum_grip
    from .access import disk_height
    options=[];notes=[];machine=catalogue['machine']
    nuts=[r for r in catalogue['tools'] if r['enabled'] and r['kind']=='nut'
          and r.get('collet_size')==machine['collet_size'] and r.get('diameter_mm')
          and (r['id']==machine['nut_id'] or r['diameter_mm']==28)]
    nuts.sort(key=lambda r:r['id']!=machine['nut_id'])
    drills=[r for r in active(catalogue,material) if r['kind']=='drill']
    for face in model['faces']:
        if face['type']!='Cylinder' or not face.get('internal') or face.get('u_span_rad',0)<2*np.pi-1e-5:continue
        diameter=2*face['radius_mm'];matching=[r for r in drills if r.get('diameter_mm') and abs(r['diameter_mm']-diameter)<1e-5]
        matching.sort(key=lambda r:r.get('flute_length_mm') or float('inf'))
        failures=[]
        for setup in setups:
            grid=setup['grid'];direction=grid.frame[2]
            if abs(np.dot(face['axis'],direction))<1-1e-6:continue
            origin=np.array(face['axis_origin_mm']);axis=np.array(face['axis'])
            ends=np.array([origin+x*axis for x in face['axial_range_mm']])
            bottom=float((ends@direction).min());point=ends[np.argmin(ends@direction)]
            accepted=False
            for row in matching:
                def fail(reason,**values):
                    failures.append(dict(tool=label(row),setup=setup['id'],reason=reason,**values))
                if not all(row.get(k) for k in ('flute_length_mm','overall_length_mm','shank_mm')):
                    fail('missing_dimensions');continue
                if not matching_collet(catalogue,row['shank_mm']):
                    fail('no_collet',shank_mm=row['shank_mm']);continue
                angle=row.get('point_angle_deg') or 140.
                tip=diameter/2/math.tan(math.radians(angle/2))
                depth=float(np.ptp(ends@direction))+tip
                maximum=row['overall_length_mm']-minimum_grip(row['shank_mm'])
                if depth>row['flute_length_mm']:
                    fail('flute_length',needed_mm=round(depth,3),available_mm=row['flute_length_mm']);continue
                if maximum<row['flute_length_mm']:
                    fail('clamping_length',needed_mm=row['flute_length_mm'],available_mm=maximum);continue
                for nut in nuts:
                    # Reference plane is the full-diameter end, behind the tip.
                    steps=[(nut['diameter_mm'],0.),(machine['body_diameter_mm'],machine['body_start_mm'])]
                    virtual=Cutter(label(row),diameter,flute_length=row['flute_length_mm']-tip,
                        shank_diameter=row['shank_mm'],stickout=maximum-tip,reach=row['flute_length_mm']-tip,
                        long_reach=True,holder_diameter=max(d for d,_ in steps),holder_steps=steps,catalogue_id=row['id'])
                    # A bore has one continuous center pose. Query its actual nut
                    # disks locally instead of dilating the entire setup for
                    # every individual hole (same stepped holding geometry).
                    z=float(point@direction)
                    need=max([virtual.flute_length]+[disk_height(grid,point,d/2)-z+1.-offset
                             for d,offset in steps if grid.top-z+1.-offset>virtual.flute_length])+tip
                    if need>maximum+1e-7:
                        fail('holder_clearance',needed_mm=round(need,3),available_mm=maximum,
                             nut_diameter_mm=nut['diameter_mm'],point_mm=point.tolist(),face=face['face'])
                        continue
                    _,ids=fit_function({'faces':[face]},grid,virtual,np.empty((0,3)),np.empty(0,int),setup['stock_top_mm']-grid.top)
                    if face['face'] not in ids:
                        fail('bore_or_shank_clearance',nut_diameter_mm=nut['diameter_mm'],shank_mm=row['shank_mm'],face=face['face'])
                        continue
                    xy=(origin@grid.frame.T)[:2];radius=diameter/2
                    ij0=np.maximum(0,np.floor((xy-radius-grid.origin)/grid.pitch).astype(int))
                    ij1=np.minimum(np.array(grid.height.shape[::-1])-1,np.ceil((xy+radius-grid.origin)/grid.pitch).astype(int))
                    xx=grid.origin[0]+np.arange(ij0[0],ij1[0]+1)*grid.pitch-xy[0]
                    yy=grid.origin[1]+np.arange(ij0[1],ij1[1]+1)*grid.pitch-xy[1]
                    rho=np.hypot(xx[None,:],yy[:,None]);inside=rho<max(.01,radius-.075)
                    cone=bottom-tip+rho/math.tan(math.radians(angle/2))
                    h=grid.height[ij0[1]:ij1[1]+1,ij0[0]:ij1[0]+1]
                    tol=.025 if grid.pitch<=.050001 else max(.025,1.5*grid.pitch)
                    flat_bottom=bool(np.any(h[inside]>cone[inside]+tol))
                    record=process_record(row);record.update(collet_size=machine['collet_size'],stickout=maximum)
                    options.append({'face':face['face'],'setup':setup['id'],'tool':label(row),'tool_record':record,
                        'diameter_mm':diameter,'point_angle_deg':angle,'tip_angle_assumed':not bool(row.get('point_angle_deg')),
                        'tip_extension_mm':tip,'flat_bottom':flat_bottom,'total_tip_depth_mm':depth,'needed_stickout_mm':need,
                        'maximum_stickout_mm':maximum,'collet_size':machine['collet_size'],
                        'needs_slim_nut':nut['id']!=machine['nut_id'],
                        'flute_length_from_tip_mm':row['flute_length_mm'],'stickout_from_tip_mm':maximum,
                        'holder_diameter_mm':nut['diameter_mm'],'shank_diameter_mm':row['shank_mm'],
                        'evidence':'Catalogue dimensions; analytic bore and stepped holder clearance; drill point allowance recorded separately'})
                    if flat_bottom:
                        notes.append(dict(face=face['face'],severity='note',kind='tool_choice',code='flat_bottom',
                            diameter_mm=diameter,tip_extension_mm=tip,
                            text=f'flat bottom: drill point {tip:.2f} mm deeper, or a flat-bottom drill'))
                    accepted=True;break
                if accepted:break
        for setup in setups:setup['grid'].dilation_cache.clear()
        if not any(o['face']==face['face'] for o in options):
            notes.append({'face':face['face'],'severity':'note','kind':'tool_choice',
                          'diameter_mm':diameter,'failures':failures,'code':'no_drill' if not matching else 'drill_access',
                          'text':f'no drill D {diameter:g} in the catalogue' if not matching else
                                 f'No drill D {diameter:g} clears the depth and holder; use a checked end mill or choose a longer tool'})
    return options,notes


def bore_owning_residual(issue,model,points,pitch,complete=True):
    """Full analytic bore containing every retained residual witness.

    This is ownership, not drilling certification. Incomplete picture clouds
    never justify downgrading an unrelated residual component.
    """
    if issue.get('kind')=='unreached_surface':
        faces=set(issue.get('faces',[]))
        return next((f for f in model['faces'] if faces=={f['face']} and
                     f['type']=='Cylinder' and f.get('internal') and
                     f.get('u_span_rad',0)>=2*np.pi-1e-5),None)
    if issue.get('kind')!='swept_residual' or not complete or not issue.get('bbox_mm'):return None
    box=np.asarray(issue['bbox_mm']);points=np.asarray(points)
    pts=points[np.all((points>=box[0]-1e-5)&(points<=box[1]+1e-5),axis=1)]
    if not len(pts):return None
    tolerance=.075 if pitch<=.050001 else 1.5*pitch
    for face in model['faces']:
        if face['type']!='Cylinder' or not face.get('internal') or face.get('u_span_rad',0)<2*np.pi-1e-5:continue
        axis=np.asarray(face['axis']);q=pts-np.asarray(face['axis_origin_mm']);z=q@axis
        lo,hi=face['axial_range_mm'];radial=np.linalg.norm(q-z[:,None]*axis,axis=1)
        if np.all((z>=lo-tolerance)&(z<=hi+tolerance)&(radial<=face['radius_mm']+tolerance)):
            return face
    return None


def drill_failure_text(note):
    """Measured failure details remain alongside the short neutral tool note."""
    descriptions=[]
    for f in note.get('failures',[]):
        prefix=f"{f['tool']} in {f['setup']}: "
        reason=f['reason']
        if reason=='flute_length':text=f"needs {f['needed_mm']:g} mm depth; flute is {f['available_mm']:g} mm"
        elif reason=='clamping_length':text=f"needs {f['needed_mm']:g} mm stickout; clamping leaves {f['available_mm']:g} mm"
        elif reason=='holder_clearance':text=f"nut D{f['nut_diameter_mm']:g} above bore face {f['face']} needs {f['needed_mm']:g} mm stickout; tool allows {f['available_mm']:g} mm"
        elif reason=='bore_or_shank_clearance':text=f"bore face {f['face']} fails the shank D{f['shank_mm']:g} / nut D{f['nut_diameter_mm']:g} clearance check"
        elif reason=='tip_clearance':text=f"{f['point_angle_deg']:g} degree tip needs {f['tip_extension_mm']:g} mm beyond bore face {f['face']}; material blocks it"
        elif reason=='no_collet':text=f"no matching collet for shank D{f['shank_mm']:g}"
        else:text='published dimensions are incomplete'
        descriptions.append(prefix+text)
    return '; '.join(dict.fromkeys(descriptions)) or note['text']
