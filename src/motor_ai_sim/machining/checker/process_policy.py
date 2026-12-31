"""Manufacturing operation ownership and resolution-aware verdict policy."""
import copy
import numpy as np
from .internal_turning import assess_internal_turning
from .process_geometry import setup_candidates

def below_resolution(issue,pitch):
    if pitch<=.050001:return False
    sizes=issue.get('size_mm',[])
    if not sizes and issue.get('bbox_mm'):sizes=np.ptp(np.array(issue['bbox_mm']),axis=0).tolist()
    if issue.get('length_mm') is not None:sizes=[*sizes,issue['length_mm']]
    positive=[v for v in sizes if v>0]
    return bool(positive and min(positive)<2*pitch) or (0<issue.get('area_mm2',0)<(2*pitch)**2)


def rebuild_strategy(result,model,samples):
    ps,ns,fs,areas,chosen,owner=samples;tools=result['process_tools'];stock=np.array(result['input']['stock_bbox_mm']);volume=max(0,float(np.prod(stock[1]-stock[0]))-model['volume_mm3'])
    total=float(areas[chosen>=0].sum());rows=[];small=[]
    for si,s in enumerate(result['setups']):
        used=False
        for ti,t in enumerate(tools):
            mask=(owner==si)&(chosen==ti)
            if not mask.any():continue
            used=True;area=float(areas[mask].sum());d=np.array(s['direction']);top=max(np.dot(np.array([stock[ix,0],stock[iy,1],stock[iz,2]]),d) for ix in [0,1] for iy in [0,1] for iz in [0,1]);depth=max(0.,top-float((ps[mask]@d).min()));diam=t.get('diameter',0)
            row={'setup':s['id'],'side_up':s['direction'],'cutter':t['name'],'process':t.get('kind','endmill'),'faces':sorted(set(int(f) for f in fs[mask])),'finished_area_mm2':area,'allocated_removed_volume_mm3':volume*area/max(total,1e-9),'region_bbox_mm':[ps[mask].min(0).tolist(),ps[mask].max(0).tolist()],'depth_mm':depth,'depth_to_diameter':depth/diam if diam else None,'warning':'depth/D > 4' if diam and depth/diam>4 else None,'estimated_minutes':0.,'cutting_data':{'source':'step 3 rates table; recomputed in route'}}
            rows.append(row)
            row['face_areas_mm2']={str(fid):float(areas[mask&(fs==fid)].sum()) for fid in row['faces']}
            if t.get('kind','endmill')=='endmill' and diam<4:small.append({'cutter':t['name'],'faces':row['faces'],'setup':s['id'],'area_mm2':area,'bbox_mm':row['region_bbox_mm'],'point_mm':ps[mask].mean(0).tolist()})
        s['selected']=used
    result['strategy']=rows;result['small_cutter_regions']=small;result['setup_selection']['ids']=[s['id'] for s in result['setups'] if s['selected']]
    for row in rows:row['estimated_minutes']=None
    result['estimated_cutting_minutes']=None
    result['timing_assumption']='Time is calculated in part.json / ROUTE.md from rates.json after comparing full one-part stock routes. Null is not zero machining time.'

def apply_process_policy(result,model,triangles,face_ids,samples,setups=None):
    ps,ns,fs,areas,chosen,owner=samples
    result['milling_evidence']={'verdict':result['verdict'],'issues':copy.deepcopy(result['issues']),'small_cutter_regions':result['small_cutter_regions']}
    tools=copy.deepcopy(result['input']['cutters']);result['process_tools']=tools
    byface={f['face']:f for f in model['faces']};selected=[]
    for fid in sorted(set(d['face'] for d in result['drill_options'])):
        options=[d for d in result['drill_options'] if d['face']==fid];drill=min(options,key=lambda d:d['total_tip_depth_mm'])
        name=drill['tool'];ti=next((i for i,t in enumerate(tools) if t['name']==name),None)
        if ti is None:ti=len(tools);tools.append(drill.get('tool_record') or {'name':name,'diameter':drill['diameter_mm'],'kind':'drill','corner_radius':0.,'source':'geometry-sized drill/ream operation; shop tooling and thread callout required'})
        si=next(i for i,s in enumerate(result['setups']) if s['id']==drill['setup']);mask=fs==fid;chosen[mask]=ti;owner[mask]=si
        selected.append(dict(drill,selected=True,source='calculated cylinder and entry; process/tool availability assumed'))
        f=byface[fid];axis=np.array(f['axis']);origin=np.array(f['axis_origin_mm']);lo,hi=f['axial_range_mm']
        for cone in ([] if result.get('catalogue_only') else model['faces']):
            if cone['type']!='Cone' or abs(np.dot(cone['axis'],axis))<.99999 or np.linalg.norm(np.cross(np.array(cone['axis_origin_mm'])-origin,axis))>.001:continue
            if abs(abs(cone.get('semi_angle_rad',0))-np.pi/4)>.001:continue
            tri=triangles[face_ids==cone['face']];q=tri-origin;z=q@axis;rad=np.linalg.norm(q-z[:,:,None]*axis,axis=2)
            if z.min()<lo-.7 or z.max()>hi+.7 or rad.max()>f['radius_mm']+.65:continue
            ci=next((i for i,t in enumerate(tools) if t['name']=='CSINK90'),None)
            if ci is None:ci=len(tools);tools.append({'name':'CSINK90','diameter':12.,'kind':'countersink','corner_radius':0.,'source':'assumed 90 degree countersink; conical face angle requires drawing confirmation'})
            cmask=fs==cone['face'];chosen[cmask]=ci;owner[cmask]=si
    result['selected_drilling']=selected
    from .periodic_bores import periodic_bores
    threads=periodic_bores(model,triangles,face_ids)
    declared=[feature for feature in model.get('design_features', [])
              if 'thread' in str(feature.get('type', feature.get('kind', ''))).lower()
              and (feature.get('size') or feature.get('designation') or feature.get('m'))]
    declared_faces={int(fid) for feature in declared
                    for fid in feature.get('faces', feature.get('face_ids', []))}
    threads=[hole for hole in threads if not set(hole['faces']).issubset(declared_faces)]
    # SolidCraft thread features often lack STEP face IDs. Equal explicit
    # callout and periodic-bore counts provide bounded ownership evidence;
    # mismatched counts remain drawing warnings instead of being erased.
    unlinked=[f for f in declared if not f.get('faces', f.get('face_ids', []))]
    if unlinked and len(unlinked)==len(threads):
        threads=[]
    result['periodic_bores']=threads
    for hole in threads:
        name=f"TAP_DRAWING_D{2*hole['radius_mm']:.3f}"
        ti=next((i for i,t in enumerate(tools) if t['name']==name),None)
        if ti is None:ti=len(tools);tools.append({'name':name,'diameter':2*hole['radius_mm'],'kind':'tap_pending','corner_radius':0.,'source':'drawing required; periodic geometry is not a certified thread'})
        mask=np.isin(fs,hole['faces']);sides=[(i,s) for i,s in enumerate(result['setups']) if abs(s['direction'][2])>.999]
        if sides:
            si=min(sides,key=lambda pair:max(0,np.dot(np.array(model['bbox_mm'])[1 if pair[1]['direction'][2]>0 else 0],pair[1]['direction'])-np.dot(hole['point_mm'],pair[1]['direction'])))[0]
            chosen[mask]=ti;owner[mask]=si
    if setups is not None:
        from .bullnose import bullnose_contacts
        from .kernel import Cutter
        result['bullnose_evidence']=[]
        for ti,t in enumerate(tools):
            if t.get('kind','endmill')!='endmill' or t.get('diameter')!=4 or t.get('corner_radius')!=1:continue
            mask,side,evidence=bullnose_contacts(model,setups,samples,Cutter(**t))
            chosen[mask]=ti;owner[mask]=side[mask]
            result['bullnose_evidence'] += [dict(e,tool=t['name']) for e in evidence]
    turning=assess_internal_turning(model,triangles,face_ids,catalogue=result.get('catalogue_snapshot'),material=result['input']['material']);result['internal_turning']=turning
    # Exact evidence remains a refusal. Small numerical components only warn;
    # their volumes are retained, never silently zeroed or called makeable.
    hard=[];small=[];noise=[]
    for issue in result['issues']:
        x=dict(issue)
        point=np.array(x['point_mm'])
        if any(np.linalg.norm(point[:2]-h['origin_mm'][:2])<=h['radius_mm']+.15 and h['z_range_mm'][0]-.15<=point[2]<=h['z_range_mm'][1]+.15 for h in threads):continue
        pitch=result['resolution']['reach_grid_mm']
        if below_resolution(x,pitch):
            x.update(severity='note',reason='not judged at this resolution',kind='resolution_limit')
            small.append(x);continue
        if x['kind']=='sharp_concave_edge':x['severity']='refuse';hard.append(x)
        elif x['kind']=='swept_residual' and x.get('volume_mm3',1)<.001 and max(x.get('size_mm',[1]))<=.10001:
            noise.append(dict(x,reason='At most 0.1 mm extent and below 0.001 mm3: isolated sampling speck; retained numerically, not a feature verdict'))
        elif x['kind']=='unreached_surface':x['severity']='check';small.append(x)
        elif x.get('diagnosis')=='occluded ledge / undercut':x['severity']='refuse';hard.append(x)
        elif x.get('volume_mm3',0)<=1.:
            x['severity']='check';x['reason']='Below the declared 1 mm3 component reporting floor; sampled residual is not proof of impossibility.';small.append(x)
        else:x['severity']='refuse';hard.append(x)
    if turning['required'] and turning['credited']:
        origin=np.array(turning['origin_mm']);axis=np.array(turning['axis']);zz=np.array(turning['profile_z_mm']);rr=np.array(turning['profile_radius_mm'])
        def in_bore(point):
            q=np.array(point)-origin;z=float(q@axis);r=float(np.linalg.norm(q-z*axis));return zz[0]-.2<=z<=zz[-1]+.2 and r<=np.interp(z,zz,rr)+.15
        hard=[i for i in hard if not in_bore(i['point_mm'])];small=[i for i in small if not in_bore(i['point_mm'])]
        for reg in turning['regions']:small.append(dict(reg,severity='owner_restriction',kind='internal_turning_required'))
    result['issues']=hard+small
    result['issues'] += [dict(h,severity='drawing_required') for h in threads]
    result['sampling_specks']=noise
    for i,x in enumerate(result['issues']):x['id']=i+1
    result['resolution']['component_reporting_floor_mm3']=1.
    result['resolution']['component_reporting_note']='A reporting threshold, not a geometric resolution or proof of reach. Exact R0 remains refused regardless of volume.'
    rebuild_strategy(result,model,samples)
    if setups is not None and result.get('catalogue_only'):
        from ..tool_selection import needed_stickout,contact_tips
        from .kernel import Cutter
        from dataclasses import fields
        allowed={f.name for f in fields(Cutter)}
        previous_grid=None
        for row in result['strategy']:
            ti=next(i for i,t in enumerate(tools) if t['name']==row['cutter'])
            si=next(i for i,s in enumerate(setups) if s['id']==row['setup'])
            if previous_grid is not None and previous_grid is not setups[si]['grid']:previous_grid.dilation_cache.clear()
            previous_grid=setups[si]['grid']
            tool=tools[ti];mask=(owner==si)&(chosen==ti)
            if tool.get('kind','endmill')=='endmill' and tool.get('catalogue_id'):
                cutter=Cutter(**{k:v for k,v in tool.items() if k in allowed})
                tips=contact_tips(setups[si]['grid'],ps[mask],ns[mask],cutter)
                standard=needed_stickout(setups[si]['grid'],tips,cutter)
                slim=bool(cutter.slim_holder_steps and (standard>cutter.stickout or
                          np.any(setups[si].get('holding',{}).get(ti,np.zeros(len(ps),bool))[mask])))
                needed=needed_stickout(setups[si]['grid'],tips,cutter,cutter.slim_holder_steps) if slim else standard
                row.update(needed_stickout_mm=round(needed,3),maximum_stickout_mm=cutter.stickout,
                           collet_size=cutter.collet_size,needs_slim_nut=slim)
            elif tool.get('kind')=='drill':
                evidence=[d for d in selected if d['tool']==row['cutter'] and d['setup']==row['setup']]
                if evidence:row.update(needed_stickout_mm=max(d.get('needed_stickout_mm',0) for d in evidence),
                    collet_size=evidence[0].get('collet_size'),needs_slim_nut=any(d.get('needs_slim_nut') for d in evidence))
    if setups is not None:
        for setup in setups:setup['grid'].dilation_cache.clear()
    if hard:result['verdict']=f'not makeable: {len(hard)} places'
    elif turning['required'] and turning['credited']:result['verdict']='only by internal turning'
    elif threads:result['verdict']=f'check: {len(small)+len(threads)} places (thread callouts required)'
    elif small:result['verdict']=f'check: {len(small)} small places'
    elif result['small_cutter_regions']:result['verdict']='needs small cutter: '+', '.join(sorted(set(x['cutter'] for x in result['small_cutter_regions'])))
    else:result['verdict']='ready'
    result['setup_candidate_evidence']=setup_candidates(model['faces'])[1]
    result['indexing']={'kind':'indexed 3-axis / optional 4th-axis positioning','continuous_4axis_simulated':False,'fixture_verified':False}
    result['optimisation_questions']=[q for q in result['optimisation_questions'] if not q.startswith('Can face ') or not any(f"face {d['face']} " in q for d in selected)]
    from .integration import stamp
    stamp(result)
    return result
