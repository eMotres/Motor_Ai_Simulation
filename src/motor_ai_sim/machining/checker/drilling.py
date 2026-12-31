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
    """Real through drills, 140-degree assumed tip where not published."""
    from ..catalogue import active,label
    from ..tool_selection import matching_collet,needed_stickout,process_record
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
        for setup in setups:
            grid=setup['grid'];direction=grid.frame[2]
            if abs(np.dot(face['axis'],direction))<1-1e-6:continue
            origin=np.array(face['axis_origin_mm']);axis=np.array(face['axis'])
            ends=np.array([origin+x*axis for x in face['axial_range_mm']])
            bottom=float((ends@direction).min());point=ends[np.argmin(ends@direction)]
            accepted=False
            for row in matching:
                if not all(row.get(k) for k in ('flute_length_mm','overall_length_mm','shank_mm')) or not matching_collet(catalogue,row['shank_mm']):continue
                angle=row.get('point_angle_deg') or 140.
                tip=diameter/2/math.tan(math.radians(angle/2))
                depth=setup['stock_top_mm']-bottom+tip
                maximum=row['overall_length_mm']-machine['clamping_length_mm']
                if depth>row['flute_length_mm'] or maximum<row['flute_length_mm']:continue
                for nut in nuts:
                    # Reference plane is the full-diameter end, behind the tip.
                    steps=[(nut['diameter_mm'],0.),(machine['body_diameter_mm'],machine['body_start_mm'])]
                    virtual=Cutter(label(row),diameter,flute_length=row['flute_length_mm']-tip,
                        shank_diameter=row['shank_mm'],stickout=maximum-tip,reach=row['flute_length_mm']-tip,
                        long_reach=True,holder_diameter=max(d for d,_ in steps),holder_steps=steps)
                    need=needed_stickout(grid,np.array([point]),virtual)+tip
                    if need>maximum+1e-7:continue
                    _,ids=fit_function({'faces':[face]},grid,virtual,np.empty((0,3)),np.empty(0,int),setup['stock_top_mm']-grid.top)
                    if face['face'] not in ids:continue
                    xy=(origin@grid.frame.T)[:2];radius=diameter/2
                    ij0=np.maximum(0,np.floor((xy-radius-grid.origin)/grid.pitch).astype(int))
                    ij1=np.minimum(np.array(grid.height.shape[::-1])-1,np.ceil((xy+radius-grid.origin)/grid.pitch).astype(int))
                    xx=grid.origin[0]+np.arange(ij0[0],ij1[0]+1)*grid.pitch-xy[0]
                    yy=grid.origin[1]+np.arange(ij0[1],ij1[1]+1)*grid.pitch-xy[1]
                    rho=np.hypot(xx[None,:],yy[:,None]);inside=rho<max(.01,radius-.075)
                    cone=bottom-tip+rho/math.tan(math.radians(angle/2))
                    h=grid.height[ij0[1]:ij1[1]+1,ij0[0]:ij1[0]+1]
                    tol=.025 if grid.pitch<=.050001 else max(.025,1.5*grid.pitch)
                    if np.any(h[inside]>cone[inside]+tol):continue
                    record=process_record(row);record.update(collet_size=machine['collet_size'],stickout=maximum)
                    options.append({'face':face['face'],'setup':setup['id'],'tool':label(row),'tool_record':record,
                        'diameter_mm':diameter,'point_angle_deg':angle,'tip_angle_assumed':not bool(row.get('point_angle_deg')),
                        'tip_extension_mm':tip,'total_tip_depth_mm':depth,'needed_stickout_mm':need,
                        'maximum_stickout_mm':maximum,'collet_size':machine['collet_size'],
                        'needs_slim_nut':nut['id']!=machine['nut_id'],
                        'flute_length_from_tip_mm':row['flute_length_mm'],'stickout_from_tip_mm':maximum,
                        'holder_diameter_mm':nut['diameter_mm'],'shank_diameter_mm':row['shank_mm'],
                        'evidence':'Catalogue dimensions; analytic bore, tip breakthrough and stepped holder clearance'})
                    accepted=True;break
                if accepted:break
        for setup in setups:setup['grid'].dilation_cache.clear()
        if not any(o['face']==face['face'] for o in options):
            notes.append({'face':face['face'],'severity':'note','kind':'tool_choice',
                          'diameter_mm':diameter,'code':'no_drill' if not matching else 'drill_access',
                          'text':f'no drill D {diameter:g} in the catalogue' if not matching else
                                 f'No drill D {diameter:g} clears the depth and holder; use a checked end mill or choose a longer tool'})
    return options,notes
