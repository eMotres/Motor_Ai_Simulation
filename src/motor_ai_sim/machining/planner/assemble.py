"""Portable page builder. Input: accepted result folder with saved witnesses.npz."""
import argparse,base64,hashlib,json,math,re,time
from pathlib import Path
import numpy as np
try:
    from .mesh_export import export_mesh,read_glb
    from .planning import route,public_part
    from .split import propose,picture
except ImportError:
    from mesh_export import export_mesh,read_glb
    from planning import route,public_part
    from split import propose,picture

def atomic(path,raw):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True);temp=path.with_suffix(path.suffix+'.tmp');temp.write_bytes(raw);temp.replace(path)

def source_hash():
    h=hashlib.sha256()
    for path in sorted(list(Path(__file__).parent.glob('*.py'))+list(Path(__file__).parent.glob('*.html'))):h.update(path.name.encode());h.update(path.read_bytes())
    return h.hexdigest()

def knowledge_gap(issue):
    """Only process evidence and sub-floor samples leave physical place counts."""
    if issue.get('kind') in ('design_hole_unmatched','thread_process_unresolved'):
        return True
    if issue.get('kind')!='swept_residual' or issue.get('severity')!='check':
        return False
    reason=str(issue.get('reason',''))
    return (reason.startswith('External coaxial shoulder candidate is outside the checked end-mill sweep;') or
            reason.startswith('Below the declared 1 mm3 component reporting floor;'))

def qualify_gear_tooth_issues(issues, model):
    """Qualify only a source-linked, periodic axial tooth-edge pattern.

    This does not certify gear manufacture. It changes the scope of a cutter-set
    refusal to an unestimated alternative-process review; the check file keeps
    the original hard finding unchanged.
    """
    qualified=[]
    patterns=[f for f in model.get('design_features',[])
              if f.get('type')=='gear_tooth_pattern' and f.get('count')==f.get('tool_count')
              and re.search(r'\b(?:tooth|teeth)\b',str(f.get('pattern_name',''))+' '+str(f.get('combine_name','')),re.I)]
    for pattern in patterns:
        try:
            count=int(pattern['count']);origin=np.asarray(pattern['origin'],float)
            axis=np.asarray(pattern['axis'],float)
            if count<12 or origin.shape!=(3,) or axis.shape!=(3,) or not np.isfinite(origin).all() or not np.isfinite(axis).all():continue
            axis_norm=float(np.linalg.norm(axis))
            if axis_norm<1e-9:continue
            axis/=axis_norm
            ref=np.array([1.,0.,0.]) if abs(axis[0])<.9 else np.array([0.,1.,0.])
            u=np.cross(axis,ref);u/=np.linalg.norm(u);v=np.cross(axis,u)
            box=np.asarray(model['bbox_mm'],float)
            corners=np.array([[box[i,0],box[j,1],box[k,2]] for i in (0,1) for j in (0,1) for k in (0,1)])
            thickness=float(np.ptp(corners@axis))
            if not math.isfinite(thickness) or thickness<=0:continue
            rows=[]
            for issue in issues:
                if issue.get('severity')!='refuse' or issue.get('kind')!='sharp_concave_edge':continue
                edge_axis=np.asarray(issue.get('axis'),float);point=np.asarray(issue.get('point_mm'),float)
                if edge_axis.shape!=(3,) or point.shape!=(3,) or not np.isfinite(edge_axis).all() or not np.isfinite(point).all():continue
                length=float(issue.get('length_mm',0))
                if abs(float(edge_axis@axis))/max(float(np.linalg.norm(edge_axis)),1e-12)<.999 or not .9*thickness<=length<=1.1*thickness:continue
                q=point-origin;xy=np.array([q@u,q@v]);radius=float(np.linalg.norm(xy))
                if radius<=0:continue
                angle=float(math.atan2(xy[1],xy[0])%(2*math.pi))
                rows.append((issue,radius,int(angle*count/(2*math.pi))%count))
            if len(rows)<count:continue
            radii=[r for _,r,_ in rows];median=float(np.median(radii))
            if max(radii)-min(radii)>max(.01*median,.05):continue
            if len({cell for _,_,cell in rows})<math.ceil(.95*count):continue
            provenance={'pattern_feature_id':pattern['pattern_feature_id'],
                        'combine_feature_id':pattern['combine_feature_id'],
                        'tooth_count':count,'evidence':'source-linked subtractive tooth pattern and periodic axial STEP edges',
                        'scope':'supplied end mills only; gear-cutting method and time unverified'}
            for issue,_,_ in rows:
                issue['original_severity']=issue['severity']
                issue['severity']='process_review'
                issue['process_review']=True
                issue['process_provenance']=provenance
                issue['gear_scope']='tooth_flank_or_root'
                qualified.append(issue)
        except (KeyError,TypeError,ValueError,ZeroDivisionError):
            continue
    return qualified

def build_part(source,out,rates_path):
    start=time.perf_counter();source,out=Path(source),Path(out);rates_path=Path(rates_path)
    c=json.loads((source/'check.json').read_text());m=json.loads((source/'geometry.json').read_text());rates=json.loads(rates_path.read_text())
    assert c['input_sha256']==m['input_sha256'] and c['analysis_complete'],'Stale or incomplete geometry'
    meta=json.loads((source/'witnesses_meta.json').read_text())
    assert meta['input_sha256']==c['input_sha256'] and meta['engine_source_sha256']==c['engine_source_sha256'] and meta['config_sha256']==c['config_sha256'],'Stale witness ownership'
    assert meta['witnesses_sha256']==hashlib.sha256((source/'witnesses.npz').read_bytes()).hexdigest(),'Witness payload changed'
    with np.load(source/'geometry.npz') as z:t=z['triangles'];face_ids=z['face_ids']
    for face in m['faces']:
        if face['type'] not in ('Cone','Toroid'):continue
        ft=t[face_ids==face['face']];axis=np.array(face['axis']);q=ft-np.array(face['axis_origin_mm']);axial=q@axis;radial=q-axial[:,:,None]*axis
        rr=np.linalg.norm(radial,axis=2);nn=np.cross(ft[:,1]-ft[:,0],ft[:,2]-ft[:,0])
        lo,hi=float(axial.min()),float(axial.max())
        face['mesh_radius_range_mm']=[float(rr.min()),float(rr.max())];face['mesh_axial_length_mm']=hi-lo;face['mesh_axial_range_mm']=[lo,hi]
        face['mesh_end_radius_mm']=[float(np.median(rr[np.abs(axial-lo)<1e-4])),float(np.median(rr[np.abs(axial-hi)<1e-4]))]
        face['mesh_internal']=bool(np.einsum('ij,ij->i',radial.mean(1),nn).sum()<0)
    with np.load(source/'witnesses.npz') as z:w={k:z[k] for k in z.files}
    with np.load(source/'residual_points.npz') as z:res=z['points_mm']
    from .geometry_scope import (gear_tooth_scope,gear_issue_owned,
                                 gear_missing_sample_fallback,annotate_pin_grooves,
                                 annotate_planar_recesses,turning_residual_proof,
                                 annular_process_review,annular_groove_proof)
    gear_scope=gear_tooth_scope(m,t,face_ids)
    annotate_pin_grooves(c['issues'],m)
    annotate_planar_recesses(c['issues'],m)
    turned_residuals=[]
    for issue in c['issues']:
        if (issue.get('severity')!='refuse' and not issue.get('tool_requirement')) or issue.get('feature_kind')=='pin_groove':continue
        if gear_scope:continue
        proof=turning_residual_proof(issue,m,res,t,face_ids,catalogue=c.get('catalogue_snapshot'),material=rates['material'])
        if proof:
            turned_residuals.append((issue,proof))
        elif annular_process_review(issue,m,res,t,face_ids):
            issue.update(severity='check',process_unresolved=True,
                         reason='External coaxial shoulder candidate is outside the checked end-mill sweep; insert access and complete residual ownership remain unverified.')
    if turned_residuals:
        c['turning_residual_proofs']=[proof for _,proof in turned_residuals]
        c['issues']=[issue for issue in c['issues'] if all(issue is not source for source,_ in turned_residuals)]
        for issue,_ in turned_residuals:
            bbox=np.asarray(issue['bbox_mm'],float)
            res=res[~np.all((res>=bbox[0]-.001)&(res<=bbox[1]+.001),axis=1)]
    # Apply turning ownership before scene export so GLB colors and issue
    # markers agree with the page record and the selected round-bar route.
    from .stock_routes import stock_options,feature_cylinder,thread_bore,design_number
    options=stock_options({},c,m,t,rates)
    turned=set()
    if c.get('turning',{}).get('coaxial_surface_fraction',0)>=.6:
        turned=set(next((o['turned_faces'] for o in options if o['id']=='round_turn_mill'),[]))
    c['issues']=[i for i in c['issues'] if not (i.get('kind')=='sharp_concave_edge' and i.get('faces') and set(i['faces']).issubset(turned))]
    for feature in m.get('design_features',[]):
        kind=str(feature.get('type',feature.get('kind',''))).lower()
        if 'thread' not in kind and 'hole' not in kind:
            continue
        if any(row.get('source_feature_id') == feature.get('id') for row in c.get('declared_threads', [])):
            continue
        bore=(thread_bore(feature,m.get('design_features',[]),m['faces'])
              if 'thread' in kind else feature_cylinder(feature,m['faces']))
        explicit_depth=feature.get('depth_mm',feature.get('depth'))
        if explicit_depth is not None:
            try:explicit_depth=design_number(explicit_depth)
            except (ValueError,SyntaxError,TypeError,ZeroDivisionError):explicit_depth=None
        if 'thread' in kind:
            if any(row.get('source_feature_id') == feature.get('id') for row in c.get('declared_threads', [])):
                continue
            unresolved=explicit_depth is None or bore is None or not (feature.get('designation') or feature.get('size') or feature.get('m'))
            issue_kind='thread_process_unresolved'
            reason='Stored thread requires a unique internal STEP bore, designation and explicit depth; no time credited.'
        else:
            drilled_faces={d['face'] for d in c.get('selected_drilling',[])}
            owned_faces=drilled_faces | turned | {f for region in c.get('strategy',[]) for f in region.get('faces',[])}
            unresolved=bore is None or bore['face'] not in owned_faces
            issue_kind='design_hole_unmatched'
            reason='Stored hole lacks a unique STEP bore owned by a checked operation; route requires review.'
        if not unresolved:
            continue
        point=feature.get('position') or feature.get('face') or feature.get('point_mm') or feature.get('center_mm')
        if not isinstance(point,(list,tuple)) or len(point)!=3:
            point=[(a+b)/2 for a,b in zip(*m['bbox_mm'])]
        c['issues'].append({'id':max((int(i['id']) for i in c['issues']),default=0)+1,'kind':issue_kind,
                            'severity':'check','process_unresolved':True,'point_mm':point,
                            'feature':feature.get('designation') or feature.get('size') or feature.get('m'),
                            'reason':reason})
    missing_drills={note['face']:note for note in c.get('tool_notes',[]) if note.get('code')=='no_drill'}
    for issue in c['issues']:
        linked=set(issue.get('faces',[]))
        if linked and linked.issubset(missing_drills) and issue.get('kind')=='unreached_surface':
            issue.update(severity='note',reason=missing_drills[next(iter(linked))]['text'],process_unresolved=False)
    gear_issues=[issue for issue in c['issues'] if gear_scope and gear_issue_owned(issue,gear_scope,m,res)]
    if gear_scope:
        # checker.volume retains at most 250000 picture samples; without
        # that cap, missing points are absent evidence rather than truncation.
        cap_reached=(len(res)>=250000 and
                     c.get('remaining_material',{}).get('picture_samples')==len(res))
        gear_issues += gear_missing_sample_fallback(
            c['issues'],gear_scope,res,sample_cap_reached=cap_reached)
    partial_tooth=[]
    if gear_scope:
        radial=gear_scope['radial_band_mm'];axial=gear_scope['axial_band_mm']
        for issue in c['issues']:
            if issue in gear_issues or issue.get('kind')!='swept_residual' or issue.get('severity') not in ('refuse','check'):
                continue
            bbox=np.asarray(issue.get('bbox_mm'),float)
            if bbox.shape!=(2,3):continue
            contained=np.all((res>=bbox[0]-.001)&(res<=bbox[1]+.001),axis=1)
            pts=res[contained]
            if len(pts)<100:continue
            rr=np.linalg.norm(pts[:,:2],axis=1)
            tooth=(rr>=radial[0]-.6)&(rr<=radial[1]+.6)&(pts[:,2]>=axial[0]-.12)&(pts[:,2]<=axial[1]+.12)
            if tooth.sum()<100 or tooth.all():continue
            outside=pts[~tooth]
            if len(outside)<100:continue
            # A finite end-mill limit on a mixed tooth/non-tooth component
            # needs process review. A true occluded undercut remains hard.
            remainder_severity=('check' if issue.get('diagnosis') ==
                                'finite cutter, shank/holder or depth limit'
                                else issue['severity'])
            remainder=dict(issue,id=max(i['id'] for i in c['issues'])+1+len(partial_tooth),
                           severity=remainder_severity,process_unresolved=True,
                           point_mm=outside.mean(0).tolist(),
                           bbox_mm=[outside.min(0).tolist(),outside.max(0).tolist()],
                           reason='A sampled remainder extends beyond the periodic tooth band; separate non-tooth process review required.',
                           source_issue_id=issue['id'],volume_mm3=None)
            partial_tooth.append((issue,remainder,contained,tooth))
    # The finite milling witness remains in milling_evidence, while the
    # customer issue list contains only concerns owned by this checked route.
    # Tooth flanks/roots belong to a separate, unestimated gear process.
    if gear_scope:
        c['gear_scope']=gear_scope
        c['gear_cutting_review']={'count':len(gear_issues),'scope':'without_teeth'}
        c['tooth_milling_evidence']=gear_issues+[row[0] for row in partial_tooth]
        c['issues']=[i for i in c['issues'] if i not in gear_issues]
        partial_keep=np.ones(len(res),bool)
        for original,remainder,contained,tooth in partial_tooth:
            c['issues'].remove(original)
            c['issues'].append(remainder)
            indices=np.flatnonzero(contained)
            partial_keep[indices[tooth]]=False
        res=res[partial_keep]
        for issue in gear_issues:
            if issue.get('kind')!='swept_residual':continue
            bbox=np.asarray(issue['bbox_mm'],float)
            keep=~np.all((res>=bbox[0]-.001)&(res<=bbox[1]+.001),axis=1)
            res=res[keep]
        # A gear machine owns these surfaces.  Do not paint the old end-mill
        # witness blue as if it were an included milling operation.
        w['cutter']=w['cutter'].copy();w['setup']=w['setup'].copy()
        tooth_samples=np.isin(w['faces'],gear_scope['face_ids'])
        w['cutter'][tooth_samples]=-1;w['setup'][tooth_samples]=-1
    annular_grooves=[]
    for issue in list(c['issues']):
        proof=annular_groove_proof(issue,m,res,t,face_ids)
        if not proof:
            continue
        if not any(row['face_id']==proof['face_id'] for row in annular_grooves):
            annular_grooves.append(proof)
        if proof['amber']:
            issue.update(severity='check',process_unresolved=False,process_review=False,
                         feature_kind='annular_groove',
                         reason='Measured annular groove exceeds the width/depth planning limit; tool reach needs review.')
        else:
            c['issues'].remove(issue)
        bbox=np.asarray(issue['bbox_mm'],float)
        res=res[~np.all((res>=bbox[0]-.001)&(res<=bbox[1]+.001),axis=1)]
    if annular_grooves:
        c['annular_groove_reviews']=annular_grooves
    if any(i.get('process_review') for i in c['issues']) and not any(
            i.get('severity') in ('refuse','blocked','owner_restriction') for i in c['issues']):
        n=sum(bool(i.get('process_review')) for i in c['issues'])
        c['verdict']=f'Gear-cutting process review: {n} places'
    for row in c['strategy']:
        tool=next(x for x in c.get('process_tools',c['input']['cutters']) if x['name']==row['cutter'])
        candidate_diameters=[x['diameter'] for x in c.get('process_tools',c['input']['cutters']) if x.get('kind','endmill')=='endmill']
        corners=[r for r in c.get('inner_radii',[]) if r.get('face') in row['faces'] and r.get('radius_mm',99)<2
                 and tool['diameter']<=2*r['radius_mm']+1e-6
                 and not any(tool['diameter']<d<=2*r['radius_mm']+1e-6 for d in candidate_diameters)]
        row['small_cutter']=bool(tool['diameter']<4 and tool.get('kind','endmill')=='endmill' and corners and not set(row['faces']).issubset(turned))
        if row['small_cutter']:
            corner=corners[0]
            row['small_cutter_feature']=f"Milled inner corner R{corner['radius_mm']:g} on face {corner['face']}"
            row['small_cutter_point_mm']=corner['point_mm']
            row['small_cutter_locations']=[{'face':r['face'],'radius_mm':r['radius_mm'],'point_mm':r['point_mm']} for r in corners]
    # These are process-knowledge gaps, not physical places.  Keep the raw
    # checker file intact and classify the planner's final issue list before
    # producing either the scene colours or the customer verdict.
    resolved_holes=set()
    for issue in c['issues']:
        if issue.get('kind')!='design_hole_unmatched':continue
        point=np.asarray(issue.get('point_mm',[]),float)
        if point.shape!=(3,):continue
        matches=[]
        for feature in m.get('design_features',[]):
            if str(feature.get('type',feature.get('kind',''))).lower() not in ('hole','solid.hole'):continue
            position=np.asarray(feature.get('position',[]),float)
            if position.shape!=(3,) or np.linalg.norm(point-position)>.01:continue
            bore=feature_cylinder(feature,m['faces'])
            if bore and any(abs(float(np.dot(s['direction'],bore['axis'])))>.995 for s in c['setups']):matches.append(bore)
        if len(matches)==1:resolved_holes.add(issue.get('id'))
    not_checked=[{'id':i.get('id'),'kind':i.get('kind','unknown'),'reason':i.get('reason',''),
                  'point_mm':i.get('point_mm')} for i in c['issues'] if knowledge_gap(i)]
    not_checked=[i for i in not_checked if i['id'] not in resolved_holes]
    c['issues']=[i for i in c['issues'] if not knowledge_gap(i)]
    raw,nodes,pitch=export_mesh(m,t,c,w,res);read_glb(raw)
    regions=[]
    for i,r in enumerate(c['strategy']):
        tool=next(x for x in c.get('process_tools',c['input']['cutters']) if x['name']==r['cutter'])
        regions.append(dict(r,id=f'R{i+1}',mesh_node=nodes.get(f'region_{i+1}'),source='calculated',small_cutter=r['small_cutter']))
    p={'schema_version':'machining.part/2','id':c['name'],'name':c['name'],'category':'own_machined','verdict':c['verdict'],'input_sha256':c['input_sha256'],'engine_source_sha256':c['engine_source_sha256'],
       'page_source_sha256':source_hash(),'rates_sha256':hashlib.sha256(rates_path.read_bytes()).hexdigest(),
       'witnesses_sha256':meta['witnesses_sha256'],
       'units':{'dimensions':'mm','volume':'mm3','time':'min','mass':'kg','mesh':'m'},
       'geometry':{'bbox_mm':m['bbox_mm'],'volume_mm3':m['volume_mm3'],'area_mm2':m['area_mm2'],'source':'calculated'},
       'stock':{'bbox_mm':c['input']['stock_bbox_mm'],'source':'assumed','form':'plate / rectangular billet'},'material':{'name':c['input']['material'],'source':'assumed'},
       'mesh':{'format':'glb','uri':'data:model/gltf-binary;base64,'+base64.b64encode(raw).decode(),'bytes':len(raw),'sha256':hashlib.sha256(raw).hexdigest(),'nodes':nodes,
               'display_coordinate_rounding_mm':.001,'residual_display_cell_mm':pitch,
               'region_method':('Original STEP triangles; dominant checked-tool colour per triangle, unresolved triangles grey. Fine colour boundaries omitted to fit the display budget.' if c.get('coarse_region_display') else 'Witness-cell tessellation on STEP triangles; homogeneous triangles merged. Boundaries sampled at 1 mm, not toolpaths.'),
               'residual_method':'Boundary of occupied display cells from retained robust samples; sample cap can omit detail. Use numerical check volumes, never mesh volume.',
               'remaining_scope':'Final union residual after all candidate setups; red is unresolved hard geometry, amber is process review, grey is unassigned display evidence.'},
       'setups':[dict(s,part_node=nodes.get('part'),remaining_node=nodes.get('remaining'),review_node=nodes.get('remaining_review'),region_ids=[r['id'] for r in regions if r['setup']==s['id']]) for s in c['setups']],
       'regions':regions,'issues':c['issues'],'remaining_material':c['remaining_material'],'thin_sections':c['thin_sections'],'questions':c['optimisation_questions'],'limits':c['limitations'],
       'drawing':{'provided':False,'status':'Required to confirm threads, coating, fits and inspection limits.'}}
    p['name']=c['name'].replace('manufacturing','').replace('_',' ').strip()
    pending_faces={f for h in c.get('periodic_bores',[]) for f in h['faces']}
    p['questions']=[q for q in p['questions'] if not q.startswith('Can the ') and not (q.startswith('Can face ') and int(q.split()[2]) in pending_faces)]
    if any(i.get('severity')=='refuse' for i in c['issues']):p['questions'].insert(0,'Can the numbered blocked regions receive relief, an accessible setup or suitable tooling? Recheck any proposed geometry change.')
    if any(i.get('process_review') for i in c['issues']):p['questions'].insert(0,'Which gear-cutting process can form the numbered tooth edges, with verified setup, tool and cycle time?')
    if pending_faces:p['questions'].insert(0,'Which thread designation, core drill, tap reach and gauge apply to the numbered periodic bore details? Confirm from the drawing; do not enlarge them as milling corners.')
    p['internal_turning']=c.get('internal_turning',{});p['indexing']=c.get('indexing',{});p['process_tools']=c.get('process_tools',c['input']['cutters']);p['resolution']=c['resolution'];p['sampling_specks']=c.get('sampling_specks',[])
    # Presentation contract: checker uncertainty is retained as evidence but
    # is folded into neutral metadata rather than becoming a physical verdict.
    # Keep requirements only for regions not owned by turning, drilling or gears.
    requirements={}
    for issue in c['issues']:
        req=issue.get('tool_requirement')
        if not req:continue
        key=req['diameter_mm']
        if key not in requirements:requirements[key]=dict(req)
        else:
            row=requirements[key];row['reach_mm']=max(row['reach_mm'],req['reach_mm'])
            row['area_mm2']+=req.get('area_mm2',0);row['volume_mm3']+=req.get('volume_mm3',0)
            row['faces']=sorted(set(row['faces'])|set(req['faces']))
    p['tool_requirements']=list(requirements.values())
    for req in p['tool_requirements']:req['text']=f"not in the catalogue: D{req['diameter_mm']:g}, reach {req['reach_mm']:g} mm"
    p['not_checked']=not_checked
    p['not_counted']=[]
    if c.get('gear_scope'):
        p['not_counted'].append({'kind':'gear teeth','count':int(c.get('gear_scope',{}).get('tooth_count',0) or 0)})
    if c.get('gear_scope'):
        p['gear_cutting_review']=c['gear_cutting_review']
        p['gear_scope']=c['gear_scope']
    if c.get('turning_residual_proofs'):
        p['turning_residual_proofs']=c['turning_residual_proofs']
    if c.get('annular_groove_reviews'):
        p['annular_groove_reviews']=c['annular_groove_reviews']
    p=route(p,c,m,t,rates)
    from .machine_routes import add_machine_routes
    p=add_machine_routes(p,c,m,w,source,rates)
    selected_machine=next((r for r in p.get('machine_routes',[]) if r['id']==p.get('selected_machine_route')),None)
    omitted=([o for o in selected_machine['operations'] if o.get('cutting_min') is None] if selected_machine else
             [o for o in p.get('route',[]) if o.get('time_source')=='unestimated' and o.get('type')!='gear_cutting'])
    for kind,label in (('threading','threads'),('drilling','holes'),('od_grooving','annular grooves')):
        count=sum(o.get('type')==kind for o in omitted)
        if count:p['not_counted'].append({'kind':label,'count':count})
    other_omitted=len(omitted)-sum(o.get('type') in ('threading','drilling','od_grooving') for o in omitted)
    if other_omitted:p['not_counted'].append({'kind':'other operations','count':other_omitted})
    unresolved_physical=[i for i in p.get('issues',[]) if i.get('severity') in
                         ('refuse','blocked','owner_restriction') or i.get('process_unresolved') or i.get('process_review')]
    physical_places={i.get('place_id') or f"issue_{i.get('id')}" for i in unresolved_physical}
    if physical_places:p['not_counted'].append({'kind':'unresolved machining','count':len(physical_places)})
    from ..engine import _plain_verdict
    _plain_verdict(p)
    p['split_comparison']=propose(p,c,m,t,rates)
    if p['split_comparison']['evaluated']:
        out.mkdir(parents=True,exist_ok=True);picture(p,t,out/'split.png');p['split_comparison']['picture_uri']='data:image/png;base64,'+base64.b64encode((out/'split.png').read_bytes()).decode()
    p['page_build_seconds']=time.perf_counter()-start
    assert p['page_build_seconds']<180,'Page build exceeded worker deadline'
    atomic(out/'scene.glb',raw)
    atomic(out/'public.part.json',json.dumps(public_part(p),separators=(',',':'),allow_nan=False).encode())
    lines=[f"# {p['name']} â€” one-part route",'',f"Geometry: **{p['verdict']}**. Planning assumptions; drawing and fixture review pending.",'',
           '| # | Operation | Provenance | Setup / tool | Minutes lowâ€“high |','|---:|---|---|---|---:|']
    for o in p['route']:
        estimate=f"{o['minutes']['low']:.1f}â€“{o['minutes']['high']:.1f}" if o['included'] and o.get('minutes') else 'Unestimated / alternative'
        lines.append(f"| {o['sequence']} | {o['title']} | {o['source']}; time assumed | {o['setup'] or 'â€”'} / {o['tool'] or 'â€”'} | {estimate} |")
    total=(f"Total: {p['estimate']['minutes']['low']:.0f}â€“{p['estimate']['minutes']['high']:.0f} min; nominal {p['estimate']['minutes']['nominal']:.1f} min."
           if p['estimate']['route_complete'] else
           f"Total unavailable. Included operations only: {p['estimate']['estimated_operations_minutes']['low']:.0f}â€“{p['estimate']['estimated_operations_minutes']['high']:.0f} min; missing process unestimated.")
    lines+=['',p['estimate']['uncertainty'],'',f"Included: {p['estimate']['operation_count']} operations, {p['estimate']['setup_count']} setups, {p['estimate']['tool_count']} unique cutting tools.",
            '',total,
            '', 'Owner cost is in owner part.json only. No monetary values in this route sheet.', '', '## Operation notes','']
    if p['estimate'].get('without_teeth'):
        lines.insert(lines.index(total)+1,'Gear teeth and associated bulk stock removal are excluded from all estimated totals.')
    lines += [f"- {o['id']}: {o['note']}" for o in p['route']]
    atomic(out/'ROUTE.md',('\n'.join(lines)+'\n').encode())
    strategy=[f"# {p['name']} â€” machining strategy",'',f"**{p['verdict']}**. Selected planning stock: {p['stock']['form']}; one part; cutting data assumed in rates.json.",'','| Setup / side up | Tool | Operation / regions | Depth mm | Minutes lowâ€“high |','|---|---|---|---:|---:|']
    for o in p['route']:
        if not o['tool']:continue
        depth='â€”' if o['depth_mm'] is None else f"{o['depth_mm']:.2f}"
        minutes=f"{o['minutes']['low']:.1f}â€“{o['minutes']['high']:.1f}" if o['included'] and o.get('minutes') else 'From drawing / unestimated'
        strategy.append(f"| {o['setup']} / {o['side_up']} | {o['tool']} | {o['title']} / {', '.join(o['regions'])} | {depth} | {minutes} |")
    strategy+=['','Numbers include allocated handling for included operations; see ROUTE.md for stock routes and completeness. Geometry reach is screening, not an NC path.','','Numbered places:']+[f"- {i['id']}: {i['kind']} â€” {i.get('severity','check')} at {i['point_mm']} mm." for i in p['issues']]
    strategy+=['','Questions only:']+['- '+q for q in p['questions']]
    atomic(out/'STRATEGY.md',('\n'.join(strategy)+'\n').encode())
    atomic(out/'part.json',json.dumps(p,separators=(',',':'),allow_nan=False).encode())
    return p
