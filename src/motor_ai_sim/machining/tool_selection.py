"""Bounded per-setup selection and explicit catalogue process matching."""
import math
import re


def minimum_grip(shank):
    """Usual minimum grip, an installation assumption in mm (not maker data)."""
    return max(2.5*float(shank),12.)


def matching_collet(catalogue, shank):
    return next((r for r in catalogue['tools'] if r['enabled'] and r['kind']=='collet'
                 and r.get('collet_size')==catalogue['machine']['collet_size']
                 and r.get('clamp_min_mm') is not None and r.get('clamp_max_mm') is not None
                 and shank is not None and r['clamp_min_mm']<=shank<=r['clamp_max_mm']),None)


def obstacle_height(grid, points, radius):
    """Highest finished-part obstacle within the nut disk at each contact XY."""
    import numpy as np
    field=grid.height_dilation(radius)
    q=np.asarray(points)@grid.frame.T
    return q[:,2]-grid.query(field,points)


def stickout_requirements(grid, points, tool, steps=None):
    import numpy as np
    points=np.asarray(points)
    if not len(points): return np.empty(0)
    q=points@grid.frame.T
    # points are tool-tip poses, derived from the surface contact normal.
    contour=steps or tool.holder_steps
    need=np.full(len(points),tool.flute_length,dtype=float)
    for diameter,offset in contour:
        # Skip a contour step already above the highest possible obstacle.
        # In particular the spindle body needs no dilation on shallow parts.
        if float((grid.top-q[:,2]+1.-offset).max()) <= float(need.min()):continue
        high=obstacle_height(grid,points,diameter/2)
        np.maximum(need,high-q[:,2]+1.-offset,out=need)
    return need


def needed_stickout(grid, points, tool, steps=None):
    """Maximum pose requirement, reusing an exact local maximum when bounded.

    Most operations reach the global height bound at their deepest contact.
    Avoid building a whole wide-holder map just to reduce it to one number.
    After 32 unresolved poses, use the existing full-map calculation.
    """
    import numpy as np
    points=np.asarray(points)
    if not len(points):return tool.flute_length
    if getattr(grid,'parent',None) is not None:
        return float(stickout_requirements(grid,points,tool,steps).max())
    q=points@grid.frame.T;order=np.argsort(q[:,2]);height=grid.height
    need=float(tool.flute_length)
    for diameter,offset in (steps or tool.holder_steps):
        radius=diameter/(2*grid.pitch);count=0
        for index in order:
            if grid.top-q[index,2]+1.-offset<=need:break
            ix,iy=np.rint((q[index,:2]-grid.origin)/grid.pitch).astype(int)
            if not (0<=ix<height.shape[1] and 0<=iy<height.shape[0]):continue
            if count>=32:
                return float(stickout_requirements(grid,points,tool,steps).max())
            count+=1;pad=int(math.ceil(radius))
            x0=max(0,ix-pad);x1=min(height.shape[1],ix+pad+1)
            y0=max(0,iy-pad);y1=min(height.shape[0],iy+pad+1)
            x=np.arange(x0,x1)-ix;y=np.arange(y0,y1)-iy
            disk=x[None,:]**2+y[:,None]**2<=radius**2
            high=float(height[y0:y1,x0:x1][disk].max(initial=-np.inf))
            need=max(need,high-q[index,2]+1.-offset)
    return need


def preselect(cutters, model, grid, points, normals, stock_top, limit=8):
    """At most eight profiles; choose long only when short fails witnesses.

    This cheap depth/shank/holder screen precedes swept envelopes. Equal
    diameters share grid dilation maps. Full geometry remains authoritative.
    """
    import numpy as np
    # The neck/shank envelope tests the remaining walls after roughing.
    # Raw stock height is not a flute engagement length.
    depth=np.zeros(len(points))
    facing=np.asarray(normals)@grid.frame[2]>=-.03
    groups={}
    radii={round(float(f.get('minor_radius_mm',0)),6) for f in model['faces'] if f['type']=='Toroid'}
    for i,c in enumerate(cutters):
        if c.corner_radius and round(c.corner_radius,6) not in radii:continue
        groups.setdefault((c.diameter,c.corner_radius),[]).append((i,c))
    selected=[]
    for profile,rows in groups.items():
        best=None;best_score=-1
        for i,c in sorted(rows,key=lambda pair:(pair[1].reach,pair[1].stickout,pair[1].name)):
            feasible=facing&(depth<=c.reach+1e-7)
            q=np.asarray(points)@grid.frame.T
            for diameter,offset in [(c.neck_diameter,c.flute_length),(c.shank_diameter,c.reach)]:
                if offset>=grid.top-grid.bottom:continue
                high=obstacle_height(grid,points,diameter/2)
                feasible &= high<=q[:,2]+offset+.04
            # Preselection uses the containing height bound only. Computing
            # wide-nut maps for every inventory row would defeat the cap.
            feasible &= np.maximum(c.flute_length,grid.top-q[:,2]+1.)<=c.stickout+1e-7
            score=int(feasible.sum())
            if score>best_score:best=(i,c);best_score=score
        selected.append(best)
    flats=[pair for pair in selected if pair[1].corner_radius==0]
    rounded=[pair for pair in selected if pair[1].corner_radius]
    # Retain exact small-bore sizes and wide diameter coverage before spending
    # slots on intermediate diameters. D4 R1 feet have an explicit priority.
    bores={round(2*f['radius_mm'],6) for f in model['faces'] if f['type']=='Cylinder' and f.get('internal')}
    largest=max((c.diameter for _,c in flats),default=0)
    priority=lambda pair:(0 if pair[1].diameter==largest else
                          1 if round(pair[1].diameter,6) in bores and pair[1].diameter<=6 else
                          2 if pair[1].diameter in (1,2,3,4,6) else 3, pair[1].diameter)
    rounded.sort(key=lambda pair:(pair[1].diameter!=4 or pair[1].corner_radius!=1,pair[1].diameter))
    rounded=rounded[:min(3,limit-1)]
    chosen=rounded+sorted(flats,key=priority)[:limit-len(rounded)]
    return sorted(chosen,key=lambda pair:(-pair[1].diameter,pair[1].corner_radius))


def process_tool(catalogue, material, kind, *, diameter=None, depth=None,
                 width=None, bore=None, thread=None, hole_type=None, internal=None):
    """Inventory match only. Unknown required dimensions never become facts."""
    from .catalogue import material_group
    group=material_group(material);found=[]
    designation=lambda value:re.sub(r'\s+','',str(value or '')).lower().replace('×','x')
    for row in catalogue['tools']:
        if not row['enabled'] or row['kind']!=kind:continue
        if row.get('material_group') not in (group,'both'):
            if not (row.get('material_group') is None and kind in ('turning_holder','boring_bar')):continue
        if diameter is not None and (row.get('diameter_mm') is None or abs(row['diameter_mm']-diameter)>1e-5):continue
        if width is not None and (row.get('groove_width_mm') is None or row['groove_width_mm']>width+1e-6):continue
        if internal is not None and kind in ('grooving','thread_turning'):
            if (row.get('min_bore_mm') is not None)!=internal:continue
        if bore is not None and (row.get('min_bore_mm') is None or row['min_bore_mm']>bore):continue
        if depth is not None:
            reach=row.get('reach_mm') or row.get('flute_length_mm')
            if reach is None or reach<depth:continue
        if hole_type is not None and row.get('hole_type')!=hole_type:continue
        if thread:
            if kind=='tap':
                supplied=designation(thread);published=designation(row.get('thread'))
                if supplied!=published and not ('x' not in supplied and published.split('x')[0]==supplied):continue
            if kind in ('thread_mill','thread_turning'):
                match=re.fullmatch(r'm([0-9.]+)x([0-9.]+)',designation(thread))
                if not match:continue
                nominal,pitch=map(float,match.groups())
                lo=row.get('pitch_min_mm') or row.get('pitch_mm');hi=row.get('pitch_max_mm') or row.get('pitch_mm')
                if lo is None or hi is None or not lo<=pitch<=hi:continue
                if row.get('min_bore_mm') is None or row['min_bore_mm']>nominal:continue
        if kind in ('tap','thread_mill','reamer','drill','chamfer'):
            if not matching_collet(catalogue,row.get('shank_mm')):continue
            length=row.get('overall_length_mm')
            if not length or (depth is not None and depth>length-minimum_grip(row['shank_mm'])):continue
        found.append(row)
    return min(found,key=lambda r:(r.get('reach_mm') or r.get('flute_length_mm') or math.inf,r['id']),default=None)


def process_record(row):
    from .catalogue import label
    return {'name':label(row),'catalogue_id':row['id'],'kind':row['kind'],
            'diameter':row.get('diameter_mm'),'flute_length':row.get('flute_length_mm'),
            'reach':row.get('reach_mm'),'overall_length':row.get('overall_length_mm'),
            'vc_m_min':row.get('vc_m_min'),'fz_mm':row.get('fz_mm'),'teeth':row.get('teeth'),
            'cutting_source':row.get('cutting_source_url'),'source':row.get('source_url')}


def contact_tips(grid,points,normals,tool):
    """Flat/bull/ball contact pose; direction points toward the spindle."""
    import numpy as np
    q=np.asarray(points)@grid.frame.T;n=np.asarray(normals)@grid.frame.T
    radial=np.linalg.norm(n[:,:2],axis=1)
    offset=tool.diameter/2-tool.corner_radius+tool.corner_radius*radial
    q[:,:2]+=n[:,:2]*(offset/np.maximum(radial,1e-12))[:,None]
    q[:,2]-=tool.corner_radius*(1.-n[:,2])
    return q@grid.frame
