"""Source-linked metric threads and standard tap-drill sizes, all lengths mm."""
import re
import numpy as np

TAP_DRILLS={2.:1.6,2.5:2.05,3.:2.5,4.:3.3,5.:4.2,6.:5.0}


def metric_thread(text):
    m=re.fullmatch(r'M([0-9.]+)[xX\u00d7]([0-9.]+)',str(text or '').replace(' ',''))
    return tuple(map(float,m.groups())) if m else None


def declared_threads(model,setups=None,triangles=None,face_ids=None):
    """Match stored wall locations to coaxial STEP faces, including seam halves."""
    result=[]
    for feature in model.get('design_features',[]):
        if 'thread' not in str(feature.get('type',feature.get('kind',''))).lower() and not feature.get('thread'):continue
        size=feature.get('designation') or feature.get('size') or feature.get('thread') or feature.get('m')
        metric=metric_thread(size)
        if not metric:continue
        nominal,pitch=metric
        positions=[feature.get('face') or feature.get('point_mm') or feature.get('center_mm') or feature.get('position') or feature.get('center')]
        positions+=feature.get('additional_faces',[])
        for position in positions:
            if not isinstance(position,(list,tuple)) or len(position)!=3:continue
            point=np.asarray(position,float);matches=[]
            for f in model['faces']:
                if f['type']!='Cylinder' or not f.get('internal') or not .65*nominal<2*f['radius_mm']<=nominal+.05:continue
                a=np.asarray(f['axis']);o=np.asarray(f['axis_origin_mm']);q=point-o;z=float(q@a)
                gap=max(f['axial_range_mm'][0]-z,z-f['axial_range_mm'][1],0)
                radial=float(np.linalg.norm(q-z*a))
                wall=min(abs(radial-f['radius_mm']),abs(radial-nominal/2),radial)
                if wall<.06 and gap<=2.:matches.append((wall+gap,f))
            if not matches:continue
            matches.sort(key=lambda pair:pair[0]);f=matches[0][1]
            a=np.asarray(f['axis']);o=np.asarray(f['axis_origin_mm'])
            group=[g for g in model['faces'] if g['type']=='Cylinder' and g.get('internal') and
                   abs(abs(np.dot(g['axis'],a))-1)<1e-5 and
                   np.linalg.norm(np.cross(np.asarray(g['axis_origin_mm'])-o,a))<.01 and
                   abs(g['radius_mm']-f['radius_mm'])<.01]
            endpoints=[float((np.asarray(g['axis_origin_mm'])+z*np.asarray(g['axis']))@a) for g in group for z in g['axial_range_mm']]
            low,high=min(endpoints),max(endpoints);axis_point=o-a*float(o@a)
            if any(np.linalg.norm(np.cross(np.asarray(r['origin_mm'])-axis_point,a))<.01 and abs(abs(np.dot(r['axis'],a))-1)<1e-5 for r in result):continue
            depth=feature.get('depth_mm',feature.get('depth'))
            try:depth=float(depth) if depth is not None else high-low
            except (TypeError,ValueError):depth=high-low
            hole_type=feature.get('hole_type')
            if hole_type not in ('blind','through'):
                hole_type='through' if feature.get('through') is True else 'blind' if feature.get('through') is False else None
            if hole_type is None and setups:
                clear=[]
                for sign,level in ((1,low),(-1,high)):
                    compatible=[s for s in setups if np.dot(s['grid'].frame[2],a*sign)>1-1e-5]
                    clear.append(any(s['grid'].query(s['grid'].height,np.array([axis_point+a*level]))[0]>=-.075 for s in compatible))
                hole_type='through' if all(clear) else 'blind'
            process_low,process_high=low,high
            process_faces=[g['face'] for g in group]
            if triangles is not None and face_ids is not None:
                # Include only a measured, coaxial mouth chamfer that joins the
                # core cylinder and stays inside the declared nominal thread.
                for cone in model['faces']:
                    if cone['type']!='Cone' or abs(abs(np.dot(cone.get('axis',[0,0,0]),a))-1)>1e-5:continue
                    if np.linalg.norm(np.cross(np.asarray(cone['axis_origin_mm'])-o,a))>.01:continue
                    vertices=triangles[face_ids==cone['face']].reshape(-1,3)
                    if not len(vertices):continue
                    zc=vertices@a;q=vertices-axis_point;rc=np.linalg.norm(q-(q@a)[:,None]*a,axis=1)
                    if abs(float(rc.min())-f['radius_mm'])>.05 or rc.max()>nominal/2+.05:continue
                    if min(abs(float(zc.min())-high),abs(float(zc.max())-low))>.05:continue
                    process_low=min(process_low,float(zc.min()));process_high=max(process_high,float(zc.max()));process_faces.append(cone['face'])
            result.append({'thread':size,'nominal_mm':nominal,'pitch_mm':pitch,'drill_diameter_mm':TAP_DRILLS.get(nominal),
                           'model_core_diameter_mm':2*f['radius_mm'],'depth_mm':depth,'depth_source':'design' if feature.get('depth_mm',feature.get('depth')) is not None else 'STEP bore',
                           'axis':a.tolist(),'origin_mm':axis_point.tolist(),'axial_range_mm':[low,high],
                           'faces':[g['face'] for g in group],'process_faces':process_faces,'process_axial_range_mm':[process_low,process_high],'hole_type':hole_type,'source_feature_id':feature.get('id')})
    return result


def thread_owning_issue(issue,threads,pitch):
    # This qualifies process ownership only, never claims a cutting path.
    box=np.asarray(issue.get('bbox_mm',[]),float)
    if issue.get('kind') not in ('swept_residual','unreached_surface') or box.shape!=(2,3):return None
    corners=np.array([[box[i,0],box[j,1],box[k,2]] for i in (0,1) for j in (0,1) for k in (0,1)])
    for thread in threads:
        a=np.asarray(thread['axis']);o=np.asarray(thread['origin_mm']);q=corners-o;z=q@a
        lo,hi=thread.get('process_axial_range_mm',thread['axial_range_mm']);tolerance=max(.075,1.5*pitch)
        radial=q-z[:,None]*a
        point=issue.get('point_mm')
        if point is not None:
            delta=np.asarray(point)-o
            if np.linalg.norm(delta-(delta@a)*a)>thread['nominal_mm']/2+tolerance:continue
        # All extents must stay inside the source thread's containing square;
        # use its local frame for non-Z bores as well.
        from .checker.kernel import basis
        xy=radial@basis(a)[:2].T
        if np.max(np.abs(xy))<=thread['nominal_mm']/2+tolerance and z.min()>=lo-tolerance and z.max()<=hi+tolerance:
            return thread
    return None

def thread_tool_options(threads,setups,catalogue,material):
    """One holding check per source-linked hole, shared by every route.

    The tap's cutting profile is not simulated. The catalogue supplies size,
    hole type, available reach and shank; the saved height raster checks entry
    and the installed nut/body at the deepest pose. No new reach map is made.
    """
    from .tool_selection import process_tool,process_record
    machine=catalogue['machine']
    nuts=[r for r in catalogue['tools'] if r['enabled'] and r['kind']=='nut' and r.get('collet_size')==machine['collet_size'] and r.get('diameter_mm') and (r['id']==machine['nut_id'] or r['diameter_mm']==28)]
    nuts.sort(key=lambda r:r['id']!=machine['nut_id'])
    for thread in threads:
        thread['tools']={};thread['tool_failures']=[]
        a=np.asarray(thread['axis']);o=np.asarray(thread['origin_mm']);lo,hi=thread['axial_range_mm']
        for kind in ('drill','tap'):
            req={'diameter':thread['drill_diameter_mm']} if kind=='drill' else {'thread':thread['thread'],'hole_type':thread['hole_type']}
            if kind=='drill' and not thread['drill_diameter_mm']:continue
            row=process_tool(catalogue,material,kind,depth=thread['depth_mm'],**req)
            if not row:continue
            candidates=[]
            for setup in setups:
                grid=setup['grid'];direction=grid.frame[2]
                if abs(np.dot(direction,a))<1-1e-5:continue
                ends=np.array([o+a*lo,o+a*hi]);point=ends[np.argmin(ends@direction)]
                entry=ends[np.argmax(ends@direction)]
                if grid.query(grid.height,np.array([entry]))[0]<-max(.075,1.5*grid.pitch):continue
                q=point@grid.frame.T;xy=q[:2];height=grid.height
                for nut in nuts:
                    needed=max(thread['depth_mm'],row.get('flute_length_mm') or 0.)
                    obstruction=None
                    for diameter,offset in [(nut['diameter_mm'],0.),(machine['body_diameter_mm'],machine['body_start_mm'])]:
                        radius=diameter/2
                        lower=np.maximum(0,np.floor((xy-radius-grid.origin)/grid.pitch).astype(int))
                        upper=np.minimum(np.array(height.shape[::-1])-1,np.ceil((xy+radius-grid.origin)/grid.pitch).astype(int))
                        if np.any(upper<lower):continue
                        xx=grid.origin[0]+np.arange(lower[0],upper[0]+1)*grid.pitch
                        yy=grid.origin[1]+np.arange(lower[1],upper[1]+1)*grid.pitch
                        disk=(xx[None,:]-xy[0])**2+(yy[:,None]-xy[1])**2<=radius**2
                        patch=np.where(disk,height[lower[1]:upper[1]+1,lower[0]:upper[0]+1],-np.inf)
                        iy,ix=np.unravel_index(np.argmax(patch),patch.shape);high=float(patch[iy,ix])
                        value=high-q[2]+1.-offset
                        if value>needed:needed=value;obstruction=(np.array([xx[ix],yy[iy],high])@grid.frame).tolist()
                    from .tool_selection import minimum_grip
                    maximum=row['overall_length_mm']-minimum_grip(row['shank_mm'])
                    if needed>maximum+1e-6:
                        thread['tool_failures'].append({'tool':row['article'],'setup':setup['id'],'nut_diameter_mm':nut['diameter_mm'],'needed_mm':needed,'available_mm':maximum,'blocking_point_mm':obstruction})
                        continue
                    record=process_record(row)
                    candidates.append({'record':record,'setup':setup['id'],'side_up':setup['direction'].tolist() if hasattr(setup['direction'],'tolist') else setup['direction'],
                                       'needed_stickout_mm':needed,'maximum_stickout_mm':maximum,'collet_size':machine['collet_size'],
                                       'needs_slim_nut':nut['id']!=machine['nut_id']})
                    break
            if candidates:thread['tools'][kind]=min(candidates,key=lambda r:(r['needs_slim_nut'],r['needed_stickout_mm']))
    return threads
