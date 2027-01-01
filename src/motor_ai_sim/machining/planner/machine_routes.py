"""Machine-only alternatives from saved geometry and cutter coverage, no maps rerun."""
import copy
import itertools
import time
from pathlib import Path
import numpy as np
from .planning import mill_time,drill_feed
from ..tool_selection import process_tool,process_record


def minimum_time_tools(coverage, objective):
    """Bounded time-objective descent over complete covers (no tool-count rule).

    Compare complete route minutes, including the per-unique-tool allowance.
    Remove/add/swap tools until no one-tool move improves that objective;
    also try universal-tool starts. Coverage is never traded for speed.
    """
    keys=list(coverage);universe=0
    for mask in coverage.values():universe|=mask
    if not universe:return []
    def complete(items):
        mask=0
        for key in items:mask|=coverage[key]
        return mask==universe
    cache={}
    def score(items):
        key=frozenset(items)
        if key not in cache:cache[key]=objective(list(items))
        return cache[key]
    current=keys[:]
    starts=[current]+[[key] for key in keys if coverage[key]==universe]
    current=min(starts,key=score);value=score(current)
    while True:
        best=current;best_value=value
        candidates=[current[:i]+current[i+1:] for i in range(len(current))]
        unused=[key for key in keys if key not in current]
        candidates += [current+[key] for key in unused]
        candidates += [current[:i]+[key]+current[i+1:] for i in range(len(current)) for key in unused]
        for trial in candidates:
            if not complete(trial):continue
            cost=score(trial)
            if cost<best_value-1e-8:best,best_value=trial,cost
        if best is current:return current
        current,value=best,best_value


def cover_candidates(coverage, objective, max_keys=9, deadline=None):
    """Enumerate complete covers when tractable; disclose a bounded search."""
    keys=list(coverage);deadline=min(deadline or float('inf'),time.monotonic()+3.)
    universe=0
    for mask in coverage.values():universe|=mask
    if not universe:return [([],0.)],True
    if len(keys)>max_keys:
        def covers(items):
            mask=0
            for item in items:mask|=coverage[item]
            return mask==universe
        proposals={}
        def offer(items, force=False):
            key=frozenset(items)
            if key not in proposals and covers(items) and (force or not proposals or time.monotonic()<deadline):
                proposals[key]=(list(items),objective(list(items)))
        # A universal finisher is the smallest possible checked cover. Test
        # these before any expensive full-set objective or greedy descent;
        # otherwise a short deadline can hide the only two-piece route.
        for key in keys:
            if coverage[key]==universe:offer([key],force=True)
        offer(keys)
        # Generate cardinality-directed complete covers from every forced
        # starter. This gives the model optimizer alternate shared tool sets.
        for starter in [None]+keys:
            if time.monotonic()>deadline:break
            picked=[] if starter is None else [starter]
            mask=0 if starter is None else coverage[starter]
            while mask!=universe:
                remaining=[key for key in keys if key not in picked]
                if not remaining:break
                key=max(remaining,key=lambda item:((coverage[item]&~mask).bit_count(),
                                                  -keys.index(item)))
                picked.append(key);mask|=coverage[key]
            # Eliminate every redundant cutter, retaining the forced starter.
            for key in picked[:]:
                if key==starter:continue
                trial=[item for item in picked if item!=key]
                if covers(trial):picked=trial
            offer(picked)
        # Time-directed deletion/swap from the full checked set may retain a
        # slightly larger but faster cover within the 15 percent part cap.
        baseline=keys[:]
        if frozenset(baseline) in proposals:
            value=proposals[frozenset(baseline)][1]
            for key in keys:
                if time.monotonic()>deadline:break
                trial=[item for item in baseline if item!=key]
                if covers(trial):
                    offer(trial)
                    candidate=proposals.get(frozenset(trial))
                    if candidate and candidate[1]<=value:baseline,value=trial,candidate[1]
        return sorted(proposals.values(),key=lambda item:item[1]),False
    complete=[]
    proven=True
    for count in range(1,len(keys)+1):
        for selected in itertools.combinations(keys,count):
            if time.monotonic()>deadline:
                proven=False;break
            mask=0
            for key in selected:mask|=coverage[key]
            if mask==universe:complete.append((list(selected),objective(selected)))
        if not proven:break
    if not complete:
        selected=keys[:]
        complete=[(selected,objective(selected))]
        proven=False
    complete.sort(key=lambda item:item[1])
    return complete,proven


def physical_piece_slot(op):
    """One catalogue article occupies one physical magazine slot in every mode."""
    catalogue_id = op.get('catalogue_id') or op.get('tool') or 'unselected:' + op.get('type', 'operation')
    return str(catalogue_id)


def machine_totals(operations, machine, tool_cost_min=2.):
    """Cutting, rapids, exchanges and one setting allowance per unique tool."""
    rapid=float(machine.get('rapid_fraction',.15));change=float(machine.get('tool_change_min',.4))
    setups={};tools=set();used_slots=set();missing_slots=set();previous={}
    for index,op in enumerate(operations,1):
        key=op['setup'];spindle=op.get('machine') or ('lathe' if str(op.get('type','')).startswith('turning') else 'mill');cut=op.get('cutting_min');tool=op.get('tool')
        slots=op.get('tool_slots') or [physical_piece_slot(op)]
        # Normalize a single legacy stage slot to the catalogue article.
        # Distinct unselected OD and boring placeholders remain two inserts.
        if op.get('stage') in ('rough','finish') and len(slots)==1 and (op.get('catalogue_id') or tool):
            slots=[physical_piece_slot(op)]
        op['tool_slots']=list(slots)
        if len(slots)==1:op['tool_piece_slot']=slots[0]
        else:op.pop('tool_piece_slot',None)
        exchange=0.;allowance=0.
        for slot in slots:
            if previous.get(spindle)!=slot:exchange+=change
            if slot not in used_slots:allowance+=tool_cost_min
            previous[spindle]=slot;used_slots.add(slot)
            if op.get('required_tool') or not tool or (op.get('type')=='engraving' and not op.get('catalogue_id')):
                missing_slots.add(slot)
        if tool:tools.add(tool)
        if cut is None:
            other=None
        elif op.get('path_time_certified'):
            def _nonnegative(value, name):
                import math
                value = float(value)
                if not math.isfinite(value) or value < 0:
                    raise ValueError(f'{name} must be finite and nonnegative')
                return value
            measured_cut=_nonnegative(cut,'cutting_min')
            plunge=_nonnegative(op.get('plunge_min'),'plunge_min')
            path_rapid=_nonnegative(op.get('rapid_min'),'rapid_min')
            cut=measured_cut
            other=plunge+path_rapid+exchange+allowance
        else:
            other=cut*rapid+exchange+allowance
        op.update(id=f'M{index:02d}',sequence=index,tool_change_min=exchange,other_min=other,
                  total_min=None if cut is None else cut+other)
        subtotal=setups.setdefault(key,{'setup':key,'cutting_min':0.,'other_min':0.,'total_min':0.,'complete':True})
        if op.get('stage_review_required'):subtotal['complete']=False
        if cut is None:subtotal['complete']=False
        else:
            for field in ('cutting_min','other_min','total_min'):subtotal[field]+=op[field]
    total={field:sum(s[field] for s in setups.values()) for field in ('cutting_min','other_min','total_min')}
    rough_slots={slot for op in operations if op.get('stage')=='rough' or op.get('combined_small_passes') for slot in op['tool_slots']}
    finish_slots={slot for op in operations if op.get('stage')=='finish' for slot in op['tool_slots']}
    milling_ids={op['catalogue_id'] for op in operations if op.get('milling_selection') and op.get('catalogue_id')}
    total.update(tool_allowance_min=len(used_slots)*tool_cost_min,tool_allowance_assumed=True,setup_count=len(setups),tool_count=len(used_slots),tools=sorted(tools),missing_tool_count=len(missing_slots),
                 physical_piece_slots=sorted(used_slots),
                 rough_tool_count=len(rough_slots),finish_tool_count=len(finish_slots),milling_cutter_count=len(milling_ids),milling_cutter_ids=sorted(milling_ids),
                 complete=all(s['complete'] for s in setups.values()),setups=list(setups.values()))
    return total


def _annotate_stages(operations, rates):
    """Attach rough and finish process modes while retaining legacy fields."""
    allowance = rates.get('roughing', {}).get('rest_skin_mm')
    allowance_source = 'active material rates (roughing.rest_skin_mm); default_rates.json assumption'
    staged = []
    for op in operations:
        kind = op.get('type')
        if kind == 'turning' and not op.get('stage'):
            removed=float(op.get('removed_mm3') or 0)
            area=float(op.get('finished_area_mm2') or 0)
            if removed>0 and area<=0:op['stage']='rough'
            elif area>0 and removed<=0:op['stage']='finish'
        if kind == 'turning' and not op.get('stage') and op.get('removed_mm3') and op.get('finished_area_mm2') and op.get('cutting_min'):
            rough = copy.deepcopy(op); finish = copy.deepcopy(op)
            rough['type'] = 'turning_rough'; finish['type'] = 'turning_finish'
            rough['finished_area_mm2'] = 0.0; finish['removed_mm3'] = 0.0
            # The stock route reports a combined cutting estimate. Its split
            # is inferred from the same material-specific turning rate.
            finish_rate = float(rates['turning']['finish_area_mm2_min'])
            finish_cut = min(float(op['cutting_min']), float(op['finished_area_mm2']) / finish_rate)
            rough['cutting_min'] = float(op['cutting_min']) - finish_cut
            finish['cutting_min'] = finish_cut
            for piece, stage in ((rough, 'rough'), (finish, 'finish')):
                piece['stage'] = stage; piece['tool_piece'] = stage
                slots = op.get('tool_slots') or [op.get('tool') or 'unselected:turning']
                piece['tool_slots'] = list(slots)
            finish['allowance_mm'] = rates['turning']['radial_stock_left_mm']
            finish['allowance_source'] = 'active material rates (turning.radial_stock_left_mm); default_rates.json assumption'
            staged.extend((rough, finish)); continue
        # A legacy rest-and-finish row contains two physical passes.  Keep its
        # public fields, but expose the passes as distinct route steps so the
        # animation and tool accounting cannot mistake a rougher for a finisher.
        if kind == 'milling' and not op.get('stage') and op.get('removed_mm3') and op.get('finished_area_mm2') and op.get('cutting_min'):
            if not (float(op.get('mrr_mm3_min') or 0) > 0 and float(op.get('finish_rate_mm2_min') or 0) > 0):
                op.update(stage='other', stage_review_required=True,
                          stage_note='Combined legacy pass: missing cutting rates prevent a verified rough/finish split')
                staged.append(op)
                continue
            rough = copy.deepcopy(op); finish = copy.deepcopy(op)
            rough['id'] = f"{op.get('id', 'milling')}-rough"
            finish['id'] = f"{op.get('id', 'milling')}-finish"
            rough['type'] = 'roughing'; finish['type'] = 'milling'
            mrr = float(op.get('mrr_mm3_min') or 0)
            fr = float(op.get('finish_rate_mm2_min') or 0)
            if mrr > 0 and fr > 0:
                rough['cutting_min'] = float(op['removed_mm3']) / mrr
                finish['cutting_min'] = float(op['finished_area_mm2']) / fr
                rough['finished_area_mm2'] = 0.0
                finish['removed_mm3'] = 0.0
            rough['stage'] = 'rough'; rough['tool_piece'] = 'rough'
            finish['stage'] = 'finish'; finish['tool_piece'] = 'finish'
            if op.get('tool'):
                rough['tool_slots'] = [f"{op['tool']}:rough"]
                finish['tool_slots'] = [f"{op['tool']}:finish"]
            finish['allowance_mm'] = allowance
            finish['allowance_source'] = allowance_source
            staged.extend((rough, finish))
            continue
        stage = op.get('stage') or ('rough' if kind in ('roughing', 'turning_rough') else ('finish' if kind in ('milling', 'turning_finish') and not op.get('required_tool') else 'other'))
        op['stage'] = stage
        if stage == 'rough':
            op.setdefault('tool_piece', 'rough')
        elif stage == 'finish':
            op.setdefault('tool_piece', 'finish')
            turning_finish=kind in ('turning','turning_finish') and op.get('machine')=='lathe'
            op.setdefault('allowance_mm', rates['turning']['radial_stock_left_mm'] if turning_finish else allowance)
            op.setdefault('allowance_source', 'active material rates (turning.radial_stock_left_mm); default_rates.json assumption' if turning_finish else allowance_source)
        else:
            op.setdefault('tool_piece', 'process')
        # Legacy stage suffixes are normalized to one physical catalogue slot
        # by machine_totals; retain the route's named tool for compatibility.
        if stage in ('rough', 'finish') and op.get('machine') != 'lathe':
            slots=op.get('tool_slots') or ([op['tool']] if op.get('tool') else ['unselected:'+kind])
            op['tool_slots']=[slot if slot.endswith(':'+stage) else f'{slot}:{stage}' for slot in slots]
        staged.append(op)
    return staged


def combine_small_shared_passes(operations):
    """One checked small cutter may rough and finish one narrow surface.

    Keep both pass amounts and stages as evidence on a single setup operation.
    This is applied before merging, so unrelated open finish faces cannot be
    hidden inside the small narrow operation.
    """
    setup_tools={}
    for op in operations:
        if op.get('milling_selection'):
            setup_tools.setdefault(op.get('setup'),set()).add(op.get('catalogue_id') or op.get('tool'))
    finish={(op.get('setup'),op.get('tool'),op.get('catalogue_id')):op
            for op in operations if op.get('milling_selection') and op.get('stage')=='finish'
            and op.get('small_place_checked')}
    result=[]
    for op in operations:
        if not (op.get('milling_selection') and op.get('stage')=='rough'
                and op.get('small_place_checked')
                and len(setup_tools.get(op.get('setup'),()))==1):
            result.append(op);continue
        target=finish.get((op.get('setup'),op.get('tool'),op.get('catalogue_id')))
        if target is None:
            result.append(op);continue
        if 'stage_passes' not in target:
            target['stage_passes']=[dict(stage='finish',removed_mm3=float(target.get('removed_mm3') or 0),
                cutting_min=float(target.get('cutting_min') or 0),
                finished_area_mm2=float(target.get('finished_area_mm2') or 0),
                surface_faces=target.get('surface_faces',[]))]
        target['stage_passes'].insert(-1,dict(stage='rough',removed_mm3=float(op.get('removed_mm3') or 0),
            cutting_min=float(op.get('cutting_min') or 0),surface_faces=op.get('surface_faces',[])))
        target['removed_mm3']=float(target.get('removed_mm3') or 0)+float(op.get('removed_mm3') or 0)
        target['cutting_min']=float(target.get('cutting_min') or 0)+float(op.get('cutting_min') or 0)
        target['combined_small_passes']=True
    return result


def merge_operations(operations):
    merged={};order={'turning':0,'turning_rough':0,'roughing':0,'turning_finish':1,'milling':1,'countersink':1,'reaming':2,'drilling':2,'threading':3}
    def rest_pass(op):
        return {key:op.get(key) for key in ('rest_removed_mm3','allowance_removed_mm3',
            'rest_requested_mm3','rest_allocated_mm3','rest_volume_source',
            'rougher_reachable_area_fraction',
            'rest_width_mm','rest_depth_mm','rest_width_passes','rest_depth_passes',
            'rest_path_mm','rest_ae_mm','rest_ap_mm','rest_cutting_min',
            'rest_width_source','rest_depth_source','unquantified_rest_area_mm2') if key in op}
    for op in operations:
        key=(op['machine'],op['setup'],op.get('tool') or op['id'],op.get('stage'),
             bool(op.get('small_place_checked')),bool(op.get('rest_removed_mm3')))
        if key not in merged:
            merged[key]=copy.deepcopy(op)
            if op.get('rest_removed_mm3') or op.get('rest_cutting_min') or op.get('allowance_removed_mm3') or op.get('unquantified_rest_area_mm2'):
                merged[key]['rest_passes']=[rest_pass(op)]
            continue
        row=merged[key]
        for field in ('cutting_min','removed_mm3','finished_area_mm2'):
            a,b=row.get(field),op.get(field)
            row[field]=None if field=='cutting_min' and (a is None or b is None) else (a or 0)+(b or 0)
        if op.get('rest_removed_mm3') or op.get('rest_cutting_min') or op.get('allowance_removed_mm3') or op.get('unquantified_rest_area_mm2'):
            row.setdefault('rest_passes',[]).append(rest_pass(op))
            for field in ('rest_removed_mm3','allowance_removed_mm3','rest_cutting_min',
                          'rest_requested_mm3','rest_allocated_mm3','unquantified_rest_area_mm2'):
                row[field]=float(row.get(field) or 0)+float(op.get(field) or 0)
            for field in ('rest_width_mm','rest_depth_mm','rest_width_passes',
                          'rest_depth_passes','rest_path_mm','rest_ae_mm','rest_ap_mm'):
                row[field]=max(float(row.get(field) or 0),float(op.get(field) or 0))
            row['rest_width_source']='maximum of subpasses; see rest_passes'
        row['regions']=sorted(set(row.get('regions',[])+op.get('regions',[])))
        row['surface_faces']=sorted(set(row.get('surface_faces',[])+op.get('surface_faces',[])))
        if op.get('stage_passes'):row.setdefault('stage_passes',[]).extend(op['stage_passes'])
        row['surface_witness_area_mm2']=float(row.get('surface_witness_area_mm2') or 0)+float(op.get('surface_witness_area_mm2') or 0)
        for region,weight in op.get('region_weights',{}).items():row.setdefault('region_weights',{})[region]=row.get('region_weights',{}).get(region,0)+weight
        row['operations']=sorted(set(row.get('operations',[row['type']])+[op['type']]),key=lambda k:order.get(k,1))
        row['holes']=row.get('holes',0)+op.get('holes',0)
        for field in ('needed_stickout_mm','required_reach_mm','depth_mm','remaining_stock_before_mm'):
            if op.get(field) is not None:row[field]=max(row.get(field) or 0,op[field])
        row['needs_slim_nut']=row.get('needs_slim_nut',False) or op.get('needs_slim_nut',False)
    return sorted(merged.values(),key=lambda o:(o['machine']!='lathe',int(''.join(c for c in o['setup'] if c.isdigit()) or 0),order.get(o['type'],1),-float(o.get('diameter_mm') or 0) if o.get('stage')=='rough' else 0,o.get('tool') or ''))


def _bits(mask):return int.from_bytes(np.packbits(mask).tobytes(),'little')


def _rest_pass_time(volume_mm3, surface_mm2, depth_mm, ae_mm, ap_mm, feed_mm_min, diameter_mm):
    """Estimate full traverse time for a rectangular rest-stock band.

    The band width is inferred from volume / finished surface area, not a
    measured maximum. Each width and depth pass traverses the full inferred
    path, including the final partial pass. This errs toward more time than
    the continuous MRR estimate without multiplying volume by depth twice.
    """
    if volume_mm3<=0:return dict(cutting_min=0.,width_mm=0.,width_passes=0,depth_passes=0,path_mm=0.)
    width=min(float(diameter_mm),float(volume_mm3)/max(float(surface_mm2),1e-9))
    width=max(width,1e-9);depth=max(float(depth_mm),1e-9)
    nwidth=max(1,int(np.ceil(width/max(float(ae_mm),1e-9))))
    ndepth=max(1,int(np.ceil(depth/max(float(ap_mm),1e-9))))
    path=float(volume_mm3)/(width*depth)
    return dict(cutting_min=nwidth*ndepth*path/max(float(feed_mm_min),1e-9),
                width_mm=width,width_passes=nwidth,depth_passes=ndepth,path_mm=path)


def add_machine_routes(data,check,model,witnesses,source,rates,*,triangles=None,replay_setups=None):
    catalogue=check.get('catalogue_snapshot')
    if not catalogue:return data
    machine=catalogue['machine'];tool_cost=float(rates.get('tool_cost_min',2.));tools=check['input']['cutters'];faces=witnesses['faces'];areas=witnesses['areas'];n=len(faces)
    definitions={r['id']:r for r in catalogue['tools']}
    records={r['name']:r for r in data['process_tools']}
    threads=check.get('declared_threads',[]);thread_faces={f for row in threads for f in row['faces']}
    model_faces={f['face']:f for f in model['faces']}
    face_values,face_lookup=np.unique(faces,return_inverse=True)
    edges_by_face={}
    for edge in model.get('concave_edges',[]):
        if edge['length_mm']<.05:continue
        for fid in edge['faces']:edges_by_face.setdefault(fid,[]).append(edge)
    axis=np.asarray(check['turning'].get('axis',[0,0,1]));origin=np.asarray(check['turning'].get('axis_origin_mm',[0,0,0]))
    coax=lambda a,o:abs(float(np.dot(a,axis)))>.99999 and np.linalg.norm(np.cross(np.asarray(o)-origin,axis))<.01
    offaxis=[]
    for face in model['faces']:
        if face['type']=='Cylinder' and face.get('internal') and not coax(face['axis'],face['axis_origin_mm']):
            span=sum(f.get('u_span_rad',0) for f in model['faces'] if f['type']=='Cylinder' and f.get('internal') and abs(f['radius_mm']-face['radius_mm'])<.01 and abs(float(np.dot(f['axis'],face['axis'])))>.99999 and np.linalg.norm(np.cross(np.asarray(f['axis_origin_mm'])-face['axis_origin_mm'],face['axis']))<.01)
            if span<2*np.pi-1e-5:continue
            if not any(abs(float(np.dot(face['axis'],f['axis'])))>.99999 and np.linalg.norm(np.cross(np.asarray(face['axis_origin_mm'])-f['axis_origin_mm'],face['axis']))<.01 for f in offaxis):offaxis.append(face)
    maps={}
    path=Path(source)/'tool_reach.npz'
    if path.exists():
        with np.load(path) as saved:
            for key in saved.files:
                si,ti=map(int,key.split('_'));maps[si,ti]=np.unpackbits(saved[key],count=n).astype(bool)
    # Include analytic contact-pose ownership established after the generic
    # envelope, e.g. a matched bull nose at a concave fillet.
    for ti,tool in enumerate(tools):
        for si in range(len(check['setups'])):
            owned=(witnesses['cutter']==ti)&(witnesses['setup']==si)
            if owned.any():maps.setdefault((si,ti),np.zeros(n,bool))[:] |= owned
    # A matched radius cannot be traded for a flat cutter by the cover solver.
    for ti,tool in enumerate(tools):
        if not tool.get('corner_radius'):continue
        radius_faces={f for region in data['regions'] if region['cutter']==tool['name'] for f in region['faces']
                      if model_faces.get(f,{}).get('type')=='Toroid'}
        radius_mask=np.isin(faces,list(radius_faces))
        for (si,other),mask in maps.items():
            if abs(tools[other].get('corner_radius',0)-tool['corner_radius'])>1e-6:mask[radius_mask]=False
    process_indices={tool['name']:i for i,tool in enumerate(check.get('process_tools',tools))}
    setup_indices={setup['id']:i for i,setup in enumerate(check['setups'])}
    region_masks={r['id']:(witnesses['cutter']==process_indices.get(r['cutter'],-2)) &
                  (witnesses['setup']==setup_indices.get(r['setup'],-2)) & np.isin(faces,r['faces']) for r in data['regions']}
    def details(tool):
        row=definitions.get(tool.get('catalogue_id'),{})
        return {'tool':tool.get('name'),'catalogue_id':row.get('id'),'article':row.get('article'),
                'source_url':row.get('source_url'),'diameter_mm':tool.get('diameter'),
                'corner_radius_mm':tool.get('corner_radius',0)}
    def converted(op,kind,stock=None):
        basis=op.get('basis',{});tool=records.get(op.get('tool'),{})
        cut=basis.get('cutting_min')
        if cut is None and ('rough_min' in basis or 'finish_min' in basis):cut=basis.get('rough_min',0)+basis.get('finish_min',0)
        if cut is not None and op['type']=='drilling':
            cut=max(0.,cut-basis.get('holes',1)*rates['drilling']['position_min_per_hole'])
        row={k:copy.deepcopy(op.get(k)) for k in ('id','title','type','setup','side_up','regions','depth_mm','stage','tool_piece','allowance_mm','allowance_source') if k in op}
        row.update(machine=kind,cutting_min=cut,assumed=True,**details(tool))
        for field in ('rpm','feed_mm_min','ap_mm','ae_mm','needed_stickout_mm','collet_size','needs_slim_nut','holes'):row[field]=basis.get(field)
        row['removed_mm3']=basis.get('allocated_removed_volume_mm3')
        row['finished_area_mm2']=basis.get('finished_area_mm2',basis.get('finish_area_mm2'))
        if row['type'] in ('turning','turning_rough','turning_finish'):
            row['removed_mm3']=sum(basis.get(f,0) for f in ('outside_volume_mm3','bore_volume_mm3'))
            turning=rates['turning'];diameter=max(float((stock or {}).get('diameter_mm') or 1.),1.)
            finish=row.get('stage')=='finish' or row['type']=='turning_finish'
            vc=float(turning['finish_vc_m_min'])*(1. if finish else .75)
            rpm=min(float(turning['rpm_cap']),float(machine.get('rpm_max',turning['rpm_cap'])),1000*vc/(np.pi*diameter))
            ap=float(turning['radial_stock_left_mm']) if finish else 1.5
            effective_vc=rpm*np.pi*diameter/1000.
            target_mrr=float(row['removed_mm3'] or 0.)/max(float(cut or 0.),1e-12)
            feed_rev=(float(turning['finish_feed_mm_rev']) if finish else
                      target_mrr/max(1000*effective_vc*ap,1e-12))
            row.update(rpm=rpm,feed_mm_min=rpm*feed_rev,feed_mm_rev=feed_rev,ap_mm=ap,
                       ae_mm=ap,cutting_mode='finish' if finish else 'rough',
                       cutting_source='default_rates.json turning process assumption',cutting_data_assumed=True,
                       cutting_time_source=('stock route finish area and thin allowance estimate; reported feed is material-rate assumption'
                           if finish else 'stock route allocated rough volume/time; feed reconciled to effective capped surface speed'),
                       effective_vc_m_min=effective_vc,estimated_mrr_mm3_min=target_mrr,
                       remaining_stock_before_mm=ap,remaining_stock_after_mm=0. if finish else float(turning['radial_stock_left_mm']),
                       remaining_stock_source='assumed process pass depth and material-rate radial finish allowance; not measured remaining wall')
            if not row.get('tool'):
                row['tool_slots']=['unselected:'+kind for key,kind in [('outside_volume_mm3','external turning'),('bore_volume_mm3','boring')] if basis.get(key,0)>0] or ['unselected:external turning']
        return row
    variants={v['id']:v for v in data['stock_variants']};routes=[]
    search_deadline=time.monotonic()+9.
    for rid,vid in [('lathe','round_turn_mill'),('mill','box_milling'),('lathe_mill','round_turn_mill')]:
        route_deadline=min(search_deadline,time.monotonic()+3.)
        variant=variants.get(vid);reasons=[];ops=[]
        if not variant:
            routes.append({'id':rid,'feasible':False,'reason_code':'no_turning_axis','reason':'No supported turning axis','operations':[],'totals':machine_totals([],machine)});continue
        stock=variant['stock'];turned=set(stock['turned_faces']) if rid!='mill' else set()
        if rid=='lathe':
            if offaxis:reasons.append(('off_axis_holes',len(offaxis)))
            nonround=[f for f in model['faces'] if f['face'] not in turned and not
                      (f['type']=='Plane' and abs(np.dot(f['normal'],axis))>.99999) and not
                      (f['type'] in ('Cylinder','Cone','Toroid') and coax(f.get('axis',[0,0,0]),f.get('axis_origin_mm',[0,0,0])))]
            if nonround and not offaxis:reasons.append(('non_round_faces',len(nonround)))
        hard=[i for i in data['issues'] if i.get('severity') in ('refuse','blocked','owner_restriction') and not (i.get('faces') and set(i['faces']).issubset(turned))]
        if hard:reasons.append(('blocked_places',len(hard)))
        if data.get('gear_scope'):reasons.append(('gear_process',1))
        if rid!='mill':
            for op in variant['route']:
                if op['included'] and op['type'] in ('turning','turning_rough','turning_finish','boring','od_grooving','id_grooving','thread_turning'):
                    ops.append(converted(op,'lathe',stock))
        forbidden=turned|thread_faces|set((data.get('gear_scope') or {}).get('face_ids',[]))
        forbidden |= {f for mark in data.get('engravings',[]) for f in mark['faces']}
        eligible=~np.isin(faces,list(forbidden))
        local={key:mask&eligible for key,mask in maps.items()}
        drilling=check.get('selected_drilling',[])
        # A checked drill participates in the SAME cover as end mills. Merely
        # minimizing mills and adding drills later can retain a redundant mill.
        drill_masks={};drill_costs={};drill_records={};drill_setups={}
        for hole in drilling:
            face=hole['face'];record=hole.get('tool_record',records.get(hole['tool'],{}));ident=record.get('catalogue_id')
            if not ident or face in forbidden:continue
            key='drill:'+ident;mask=(faces==face)&eligible
            drill_masks.setdefault(key,np.zeros(n,bool))[:] |= mask
            rpm,feed=drill_feed(hole['diameter_mm'],rates,record)
            drill_costs[key]=drill_costs.get(key,0)+hole['total_tip_depth_mm']/feed*rates['drilling']['peck_factor']
            drill_records[key]=record
            drill_setups.setdefault(key,set()).add(hole['setup'])
            for (si,ti),coverage in local.items():
                if hole['diameter_mm']<1.3*tools[ti]['diameter'] or hole['total_tip_depth_mm']>tools[ti]['reach']:
                    coverage[mask]=False
        mandatory={'drill:'+t['tools']['drill']['record']['catalogue_id'] for t in threads if t.get('tools',{}).get('drill')}
        forced=np.logical_or.reduce([mask for key,mask in drill_masks.items() if key in mandatory]) if any(key in mandatory for key in drill_masks) else np.zeros(n,bool)
        union={ti:np.logical_or.reduce([mask for (si,t),mask in local.items() if t==ti]) for ti in {t for si,t in local}}
        union={ti:mask for ti,mask in union.items() if mask.any()}
        covered=forced.copy()
        for mask in union.values():covered|=mask
        for mask in drill_masks.values():covered|=mask
        raw_uncovered_witnesses=int(np.count_nonzero(eligible&~covered))
        coverage_complete=True  # Complete relative to the checked cover universe below.
        # The checked witness universe may intentionally omit unresolved raw
        # surfaces. Existing issue evidence, rather than a new route veto,
        # reports those gaps.
        volume=float(variant['estimate'].get('milling_removed_volume_mm3',0))
        volume=max(0.,volume-sum(m['cap_area_mm2']*m['depth_mm'] for m in data.get('engravings',[]) if not m['raised']))
        joint={**{ti:_bits(mask&~forced) for ti,mask in union.items()},**{key:_bits(mask&~forced) for key,mask in drill_masks.items()}}
        joint={key:mask for key,mask in joint.items() if mask}
        bases={ti:mill_time(0,0,tools[ti]['diameter'],rates,tools[ti]) for ti in union}
        finish_bases={ti:mill_time(0,0,tools[ti]['diameter'],rates,tools[ti],mode='finish') for ti in union}
        local_faces={key:set(np.unique(faces[mask])) for key,mask in local.items()}
        def stock_budget(selection):
            chosen_drills=mandatory|{key for key in selection if isinstance(key,str)}
            budget=volume
            for hole in drilling:
                key='drill:'+str(hole.get('tool_record',{}).get('catalogue_id'))
                if key in drill_masks and key not in chosen_drills:
                    f=model_faces[hole['face']];budget+=np.pi*(hole['diameter_mm']/2)**2*float(np.ptp(f['axial_range_mm']))
            for thread in threads:
                if thread.get('tools',{}).get('drill') and not set(thread['faces'])&{d['face'] for d in drilling}:
                    budget=max(0.,budget-np.pi*(thread['drill_diameter_mm']/2)**2*thread['depth_mm'])
            return budget
        def milling_operations(selection, evidence=True, common_rougher=None, allocation_mode="setup_first"):
            if rid=='lathe' or not any(isinstance(key,int) for key in selection):return []
            chosen=[key for key in selection if isinstance(key,int)]
            chosen_drills=mandatory|{key for key in selection if isinstance(key,str)}
            drill_owned=forced.copy()
            for key in chosen_drills:
                if key in drill_masks:drill_owned|=drill_masks[key]
            budget=stock_budget(selection)
            rows=[];remaining=eligible&~drill_owned;allocation=[]
            if allocation_mode == "tool_first":
                # Preserve the previous checked ownership choice as a time
                # alternative. Setup-dependent depth assumptions can make a
                # larger cutter's other valid setup materially faster.
                for ti in sorted(chosen,key=lambda tool:(-tools[tool]['diameter'],tool)):
                    options=[(si,mask) for (si,tool),mask in local.items() if tool==ti]
                    while options:
                        si,mask=max(options,key=lambda pair:float(areas[pair[1]&remaining].sum()))
                        options=[pair for pair in options if pair[0]!=si]
                        take=mask&remaining
                        if take.any():
                            allocation.append((ti,si,take));remaining[take]=False
            else:
                # Select setup ownership across all selected finishing cutters
                # before assigning a tool. This avoids scattering a real surface
                # among side setups merely because a different cutter reached it.
                options={si:np.logical_or.reduce([local[si,ti] for ti in chosen if (si,ti) in local])
                         for si in {si for si,ti in local if ti in chosen}}
                while options:
                    si=max(options,key=lambda setup:(
                        max((float(areas[local[setup,ti]&remaining].sum())*tools[ti]['diameter']
                             for ti in chosen if (setup,ti) in local),default=0.),
                        max((float(areas[local[setup,ti]&remaining].sum()) for ti in chosen
                             if (setup,ti) in local),default=0.),
                        float(areas[options[setup]&remaining].sum()),-setup))
                    owned=options.pop(si)&remaining
                    if not owned.any():continue
                    for ti in sorted(chosen,key=lambda tool:(-tools[tool]['diameter'],tool)):
                        take=local.get((si,ti),np.zeros(n,bool))&owned
                        if take.any():
                            allocation.append((ti,si,take))
                            owned[take]=False;remaining[take]=False
            # Separate genuinely narrow witnesses before stock allocation.
            # One selected small cutter may own both narrow and open surfaces;
            # only the narrow partition may reuse its pre-cut piece.
            partitioned=[]
            for ti,si,take in allocation:
                if tools[ti]['diameter']<=3.+1e-9:
                    large_reach=np.zeros(n,bool)
                    for (setup,other),mask in local.items():
                        if tools[other]['diameter']>3.+1e-9:large_reach|=mask
                    for part in (take&~large_reach,take&large_reach):
                        if part.any():partitioned.append((ti,si,part))
                else:partitioned.append((ti,si,take))
            allocation=partitioned
            total_area=sum(float(areas[take].sum()) for ti,si,take in allocation)
            setups_used={si for _,si,_ in allocation}
            roughers={}
            has_large=any(tools[ti]['diameter']>3.+1e-9 for ti in chosen)
            for si in setups_used:
                take=np.logical_or.reduce([part for _,owner,part in allocation if owner==si])
                candidates=[ti for ti in union if (si,ti) in local and np.any(local[si,ti]&take)
                            and (not has_large or tools[ti]['diameter']>3.+1e-9)]
                if common_rougher in candidates:
                    roughers[si]=common_rougher
                elif candidates:
                    roughers[si]=max(candidates,key=lambda ti:bases[ti]['mrr_mm3_min'])
                else:
                    roughers[si]=None  # real small-only surface: rest and finish
            if common_rougher is not None and any(
                    rougher is not None and rougher!=common_rougher for rougher in roughers.values()):
                return []
            if len(set(rougher for rougher in roughers.values() if rougher is not None))>2:return []
            selected_rough_reach=np.zeros(n,bool)
            for owner,rougher_tool in roughers.items():
                if rougher_tool is not None:selected_rough_reach |= local[owner,rougher_tool]
            rest_requests=[];skin_requests=[];finish_areas=[];rest_areas=[];unquantified_areas=[];small_only=[];depths=[]
            for ti,si,take in allocation:
                tool=tools[ti];rougher=roughers[si];large=tools[rougher]['diameter'] if rougher is not None else max((tools[t]['diameter'] for t in roughers.values() if t is not None),default=tool['diameter']);small=tool['diameter']
                area=float(areas[take].sum());skin=area*rates['roughing']['rest_skin_mm'];finish_area=0.
                corner_stock=0.;floor_stock=0.;generic_stock=0.;unquantified_area=0.
                local_depth=max((r.get('depth_mm',0) for r in check.get('strategy',[])
                    if r['setup']==check['setups'][si]['id'] and np.any(np.isin(faces,list(r.get('faces',[])))&take)),default=0.)
                if not local_depth:
                    local_depth=max((r.get('depth_mm',0) for r in check.get('strategy',[])
                        if r['setup']==check['setups'][si]['id']),default=0.)
                # The rougher has already removed bulk wherever its checked
                # reach mask owns the witness. Charge corner/floor rest stock
                # only on the finish cutter's rougher-inaccessible witnesses.
                rough_reach=selected_rough_reach
                rest_take=take&~rough_reach
                face_sums=np.bincount(face_lookup,weights=areas*rest_take,minlength=len(face_values))
                for fi in np.flatnonzero(face_sums):
                    fid=face_values[fi];face=model_faces.get(int(fid),{});face_area=float(face_sums[fi])
                    if small<large and face.get('type')=='Cylinder' and face.get('internal') and 2*face['radius_mm']<large:
                        radius=face['radius_mm'];angle=face.get('u_span_rad',2*np.pi)
                        if angle>=np.pi-1e-5:
                            # Full bores and round slot ends excluded from the
                            # larger cutter: V = curved wall area * radius / 2.
                            corner_stock+=face_area*radius/2
                        else:
                            height=face_area/max(angle*radius,1e-12)
                            wedge=height*((large/2)**2-radius**2)*(np.tan(angle/2)-angle/2)
                            # An almost semicircular slot end must not extend
                            # its tangent wedge indefinitely into bulk stock.
                            # Bound the local corner band by the rougher radius;
                            # inaccessible floor prisms account for long slots.
                            corner_stock+=min(wedge,face_area*large/2)
                    elif small<large and face.get('type')=='Plane':
                        widths=[width['width_mm'] for edge in edges_by_face.get(fid,[])
                                for width in edge.get('slot_widths',[]) if np.dot(width['axis'],check['setups'][si]['direction'])>1-1e-5
                                and abs(np.dot(face['normal'],width['axis']))<1e-5 and width['width_mm']<large]
                        if widths:corner_stock+=face_area*min(widths)/2
                        if np.dot(face['normal'],check['setups'][si]['direction'])>1-1e-5:
                            floor_stock+=face_area*local_depth
                            if not local_depth:unquantified_area+=face_area
                        elif not widths and local_depth:
                            # A checked unreachable wall has no measured slot
                            # width. Use the checked setup depth as a declared
                            # conservative stock-band assumption.
                            generic_stock+=face_area*local_depth
                        elif not widths:unquantified_area+=face_area
                    elif face.get('type')=='Toroid' and face.get('minor_radius_mm'):
                        generic_stock+=face_area*float(face['minor_radius_mm'])
                    elif local_depth:
                        generic_stock+=face_area*local_depth
                    else:unquantified_area+=face_area
                # Every assigned witness remains a finished surface even
                # where the common rougher pre-cut its floor or wall.
                finish_area=area
                # Floor prisms and wall/corner estimates describe the same
                # stock. Use the larger, never count both volumes twice.
                rest_requests.append(max(corner_stock,floor_stock)+generic_stock);skin_requests.append(skin)
                finish_areas.append(finish_area);rest_areas.append(float(areas[rest_take].sum()))
                unquantified_areas.append(unquantified_area)
                # The shared small cutter is justified only by witnesses that
                # no checked larger cutter in this setup can enter.
                narrow=(small<=3.+1e-9 and not any(np.any(take&mask)
                    for (setup,other),mask in local.items()
                    if tools[other]['diameter']>3.+1e-9))
                small_only.append(narrow);depths.append(local_depth)
            # Geometric narrow-pocket/corner stock plus finishing skin. Allocate
            # once, conservatively capped by the containing-stock budget.
            requested_rest=sum(rest_requests);requested_skin=sum(skin_requests)
            roughable_area=sum(float(areas[take&selected_rough_reach].sum())
                               for _,si,take in allocation)
            roughable_fraction=min(1.,roughable_area/max(total_area,1e-12))
            # The area-proportional stock split is an estimate, not a proof of
            # residual volume. Keep its provenance separate from checked reach.
            skin_total=min(budget,requested_skin)
            rest_volume=min(max(0.,budget-skin_total),requested_rest,
                            budget*(1.-roughable_fraction))
            bulk=max(0.,budget-skin_total-rest_volume)
            def row(ti,si,removed,area,take,kind,shared=False,extra_cut=0.,rest_meta=None):
                tool=tools[ti];setup=check['setups'][si]
                mode='rough' if kind=='roughing' else 'finish'
                basis=bases[ti] if mode=='rough' else finish_bases[ti]
                holding=next((r for r in setup['cutter_coverage'] if r['cutter']==tool['name']),{})
                weights={key:float(areas[take&mask].sum()) for key,mask in region_masks.items() if np.any(take&mask)} if evidence else {}
                output=dict(id=f'{kind}-{si}-{ti}',type=kind,title='Bulk roughing' if kind=='roughing' else 'Finishing',
                    setup=setup['id'],side_up=setup['direction'],machine='mill',regions=list(weights),region_weights=weights,
                    surface_faces=sorted(int(face) for face in np.unique(faces[take])) if evidence else [],
                    surface_witness_area_mm2=float(areas[take].sum()) if evidence else 0.,
                    cutting_min=(removed/basis['mrr_mm3_min']+extra_cut if mode=='rough' else
                        max(removed/basis['mrr_mm3_min'],area/basis['finish_rate_mm2_min'])),removed_mm3=removed,finished_area_mm2=area,
                    mrr_mm3_min=basis['mrr_mm3_min'],finish_rate_mm2_min=basis['finish_rate_mm2_min'],
                    assumed=True,rpm=basis['rpm'],feed_mm_min=basis['feed_mm_min'],ap_mm=basis['ap_mm'],ae_mm=basis['ae_mm'],
                    cutting_mode=mode,cutting_source=basis['cutting_source'],
                    cutting_data_assumed=basis['cutting_data_assumed'],
                    stock_basis=('thin finishing allowance allocated to checked surface; estimated skin volume'
                                 if kind=='milling' else 'bulk stock allocated to nonoverlapping checked rougher reach, largest diameter first; estimated envelope'),
                    needed_stickout_mm=holding.get('needed_stickout_mm'),collet_size=tool.get('collet_size'),
                    needs_slim_nut=holding.get('needs_slim_nut',False),milling_selection=True,
                    stage='rough' if kind=='roughing' else 'finish',
                    allowance_mm=float(rates.get('roughing',{}).get('rest_skin_mm',0.)),
                    remaining_stock_before_mm=(max(float(rates.get('roughing',{}).get('rest_skin_mm',0.)),
                        removed/max(float(areas[take].sum()),1e-9)) if mode=='rough' else
                        float(rates.get('roughing',{}).get('rest_skin_mm',0.))),
                    remaining_stock_after_mm=(float(rates.get('roughing',{}).get('rest_skin_mm',0.)) if mode=='rough' else 0.),
                    remaining_stock_source='estimated allocated stock / checked owned area; finish allowance from material rates',
                    small_place_checked=shared,small_shared_piece=shared,
                    operation_note='one small cutter for both' if shared else None,**details(tool))
                if rest_meta:output.update(rest_meta)
                if rest_meta and mode=='rough':
                    output['ae_mm']=rest_meta['rest_ae_mm']
                    output['stock_basis']='checked narrow feature / corner rest stock; estimated allocation and rest traversals'
                return output
            # Allocate rough stock against checked, nonoverlapping reach. A
            # larger rougher owns a witness first; a second setup receives
            # stock only for witnesses it alone can enter. This lets a main
            # setup pre-cut a surface finished from a side without charging
            # the side for duplicate bulk, while retaining true backside work.
            rougher_owners={};rougher_remaining=np.logical_or.reduce(
                [part for _,_,part in allocation]) if allocation else np.zeros(n,bool)
            rougher_order=sorted((setup for setup in roughers if roughers[setup] is not None),key=lambda setup:(-tools[roughers[setup]]['diameter'],
                -float(areas[local.get((setup,roughers[setup]),np.zeros(n,bool)) & rougher_remaining].sum()),setup))
            for si in rougher_order:
                own=local[si,roughers[si]]&rougher_remaining
                rougher_owners[si]=own
                rougher_remaining[own]=False
            owned_area=sum(float(areas[own].sum()) for own in rougher_owners.values())
            if bulk>1e-9 and owned_area<=0:
                raise ValueError(f'Positive bulk stock has no checked rougher-owned surface: rid={rid}, chosen={chosen}, roughers={roughers}, allocation={[(t,si,int(take.sum())) for t,si,take in allocation]}')
            for si in rougher_order:
                own=rougher_owners[si]
                removed=bulk*float(areas[own].sum())/max(owned_area,1e-12)
                if removed>0:rows.append(row(roughers[si],si,removed,0.,own,'roughing'))
            for index,((ti,si,take),request,area) in enumerate(zip(allocation,rest_requests,finish_areas)):
                removed=rest_volume*request/max(requested_rest,1e-12)
                skin=skin_total*skin_requests[index]/max(requested_skin,1e-12)
                shared=bool(small_only[index] and removed>0)
                # Rest machining with a finishing cutter is limited to 0.3D
                # radial engagement. Count additional width/depth traversals
                # against the same checked MRR rather than treating it as bulk.
                basis=bases[ti];ae_cap=.3*tools[ti]['diameter']
                ae_used=min(float(basis.get('ae_mm') or ae_cap),ae_cap)
                ap_used=max(float(basis.get('ap_mm') or 0),1e-9)
                # The checked strategy supplies depth where available. With
                # no geometric depth, one rated axial pass is an explicit
                # process assumption, not a claimed measured pocket depth.
                depth=depths[index] if depths[index]>0 else ap_used
                passes=_rest_pass_time(removed,rest_areas[index],depth,ae_used,ap_used,
                                       basis['feed_mm_min'],tools[ti]['diameter'])
                rest_cut=passes['cutting_min']
                rest_meta=dict(rest_removed_mm3=removed,allowance_removed_mm3=0.,
                    rest_requested_mm3=request,rest_allocated_mm3=removed,
                    rougher_reachable_area_fraction=roughable_fraction,
                    rest_volume_source='estimate: min(geometry rest requests, stock minus skin, stock * rougher-inaccessible surface fraction); allocated by request',
                    rest_width_mm=passes['width_mm'],rest_depth_mm=depth,
                    rest_width_passes=passes['width_passes'],rest_depth_passes=passes['depth_passes'],
                    rest_path_mm=passes['path_mm'],rest_ae_mm=ae_used,rest_ap_mm=ap_used,
                    rest_cutting_min=rest_cut,
                    unquantified_rest_area_mm2=unquantified_areas[index],
                    rest_width_source='estimated mean rest-band thickness: allocated volume / rougher-inaccessible checked area',
                    rest_depth_source='checked setup strategy' if depths[index]>0 else 'one rated axial pass assumption')
                allowance=rates.get('roughing',{}).get('rest_skin_mm',0.)
                if removed>0:
                    rough=row(ti,si,removed,0.,take,'roughing',shared=shared,
                              extra_cut=rest_cut-removed/max(basis['mrr_mm3_min'],1e-9),rest_meta=rest_meta)
                    rough.update(remaining_stock_before_mm=depth,remaining_stock_after_mm=allowance,
                                 allowance_mm=allowance)
                    rows.append(rough)
                finish=row(ti,si,skin,area,take,'milling',shared=shared)
                finish.update(allowance_removed_mm3=skin,remaining_stock_before_mm=allowance,
                              remaining_stock_after_mm=0.,allowance_mm=allowance)
                rows.append(finish)
            return rows
        def milling_audit(selection, candidate_ops, allocation_mode):
            chosen=[key for key in selection if isinstance(key,int)]
            chosen_drills=mandatory|{key for key in selection if isinstance(key,str)}
            drilled=forced.copy()
            for key in chosen_drills:
                if key in drill_masks:drilled|=drill_masks[key]
            expected=np.zeros(n,bool)
            for ti in chosen:expected|=union[ti]
            expected &= eligible&~drilled
            expected_area=float(areas[expected].sum())
            finished_area=sum(float(op.get('finished_area_mm2') or 0) for op in candidate_ops
                              if op.get('milling_selection') and op.get('stage')=='finish')
            budget=stock_budget(selection)
            allocated=sum(float(op.get('removed_mm3') or 0) for op in candidate_ops
                          if op.get('milling_selection'))
            if not chosen and expected_area==0:
                return dict(status='no_checked_milling_surface',dropped_area_mm2=0.,
                    dropped_volume_mm3=0.,unplanned_stock_mm3=budget,
                    checked_finish_area_mm2=0.,assigned_finish_area_mm2=0.,
                    stock_budget_mm3=budget,assigned_removed_mm3=allocated)
            area_delta=expected_area-finished_area
            volume_delta=budget-allocated
            if abs(area_delta)>1e-7*max(1.,expected_area) or abs(volume_delta)>1e-7*max(1.,budget):
                raise ValueError(f'Milling allocation lost checked area/stock: {area_delta} mm2, {volume_delta} mm3')
            return dict(checked_finish_area_mm2=expected_area,assigned_finish_area_mm2=finished_area,
                stock_budget_mm3=budget,assigned_removed_mm3=allocated,
                dropped_area_mm2=0.,dropped_volume_mm3=0.,
                checked_finish_witnesses=int(np.count_nonzero(expected)),
                allocation_mode=allocation_mode,
                reassignment_source=('selected checked tool reach maps; setup ownership before cutter ownership'
                    if allocation_mode=='setup_first' else
                    'selected checked tool reach maps; largest cutter ownership before setup ownership'))
        def objective(selection):
            alternatives=[milling_operations(selection,evidence=False,allocation_mode=mode)
                for mode in ('tool_first','setup_first')]
            rows=min(alternatives,key=lambda route:machine_totals(
                merge_operations(_annotate_stages(route+copy.deepcopy(ops),rates)),
                machine,tool_cost)['total_min'])+copy.deepcopy(ops)
            for key in mandatory|{key for key in selection if isinstance(key,str)}:
                if key in drill_records:
                    for sid in drill_setups[key]:
                        rows.append(dict(type='drilling',setup=sid,machine='mill',
                                         tool=drill_records[key]['name'],
                                         cutting_min=drill_costs[key]/len(drill_setups[key])))
            rows=merge_operations(_annotate_stages(rows,rates))
            return machine_totals(rows,machine,tool_cost)['total_min']
        candidate_covers,cover_proven=(cover_candidates(joint,objective,deadline=route_deadline-.4) if rid!='lathe' else ([([],0.)],True))
        selection=candidate_covers[0][0]
        chosen=[key for key in selection if isinstance(key,int)]
        chosen_drills=mandatory|{key for key in selection if isinstance(key,str)}
        ops+=milling_operations(selection) if rid!='lathe' else []
        for op in variant['route']:
            if not op['included'] or op['type'] not in ('drilling','reaming','countersink'):continue
            opfaces={f for r in data['regions'] if r['id'] in op.get('regions',[]) for f in r['faces']}
            if opfaces and opfaces.issubset(thread_faces):continue
            tool=records.get(op.get('tool'),{});diameter=tool.get('diameter')
            holes=[d for d in check.get('selected_drilling',[]) if d['face'] in opfaces]
            # Only actual bore witnesses and the explicit diameter/depth rule
            # permit replacing a drill with an already-selected end mill.
            helix=bool(holes) and all(any(d['diameter_mm']>=1.3*tools[ti]['diameter'] and
                    d.get('total_tip_depth_mm',1e30)<=tools[ti]['reach'] and
                    np.all(union[ti][faces==d['face']]) and np.any(faces==d['face']) for ti in chosen) for d in holes)
            if helix and op['type']=='drilling' and 'drill:'+str(tool.get('catalogue_id')) not in chosen_drills:continue
            onaxis=bool(holes) and all(coax(model_faces[d['face']]['axis'],model_faces[d['face']]['axis_origin_mm']) for d in holes)
            if rid=='lathe' and not onaxis:continue
            row=converted(op,'lathe' if rid!='mill' and onaxis else 'mill')
            if row['machine']=='lathe':row['setup']='T1'
            if diameter and row['rpm'] is None:row['rpm'],row['feed_mm_min']=drill_feed(diameter,rates,tool)
            ops.append(row)
        thread_missing=0
        for thread in threads:
            onaxis=coax(thread['axis'],thread['origin_mm'])
            if rid=='lathe' and not onaxis:continue
            mode='lathe' if rid!='mill' and onaxis else 'mill'
            compatible=[s for s in check['setups'] if abs(np.dot(s['direction'],thread['axis']))>.99999]
            sid='T1' if mode=='lathe' else compatible[0]['id'] if compatible else 'S?'
            for kind in ('drill','tap'):
                req={'diameter':thread['drill_diameter_mm']} if kind=='drill' else {'thread':thread['thread'],'hole_type':thread['hole_type']}
                row=process_tool(catalogue,rates['material'],kind,depth=thread['depth_mm'],**req) if (kind!='drill' or thread['drill_diameter_mm']) else None
                checked=thread.get('tools',{}).get(kind)
                if 'tools' in thread and not checked:row=None
                tool=checked['record'] if checked else process_record(row) if row else {}
                if checked and mode=='mill':sid=checked['setup']
                if not row:thread_missing+=1
                if kind=='tap' and row: rpm=machine.get('tap_rpm',300.);feed=rpm*thread['pitch_mm'];cut=2*thread['depth_mm']/feed
                elif row:
                    rpm,feed=drill_feed(row['diameter_mm'],rates,tool);cut=thread['depth_mm']/feed*rates['drilling']['peck_factor']
                else:
                    diameter=thread['drill_diameter_mm'] if kind=='drill' else thread['nominal_mm']
                    if diameter:
                        if kind=='tap':rpm=machine.get('tap_rpm',300.);feed=rpm*thread['pitch_mm'];cut=2*thread['depth_mm']/feed
                        else:rpm,feed=drill_feed(diameter,rates);cut=thread['depth_mm']/feed*rates['drilling']['peck_factor']
                        designation=f'D{diameter:g}' if kind=='drill' else thread['thread']
                        tool={'name':f'not in the catalogue: {kind} {designation}','diameter':diameter}
                    else:rpm=feed=cut=None
                ops.append(dict(id=f'thread-{len(ops)}',type='drilling' if kind=='drill' else 'threading',title=thread['thread'],
                                thread=thread['thread'],setup=sid,machine=mode,side_up=checked['side_up'] if checked else compatible[0]['direction'] if compatible else None,
                                regions=[r['id'] for r in data['regions'] if set(r['faces'])&set(thread['faces'])],
                                cutting_min=cut,rpm=rpm,feed_mm_min=feed,holes=1,required_tool=not bool(row),
                                depth_mm=thread['depth_mm'],needed_stickout_mm=checked.get('needed_stickout_mm') if checked else None,required_reach_mm=thread['depth_mm'],
                                needs_slim_nut=checked.get('needs_slim_nut',False) if checked else False,
                                collet_size=machine['collet_size'] if row else None,assumed=True,**details(tool)))
        if rid!='lathe':
            for i,requirement in enumerate(data.get('tool_requirements',[])):
                diameter=requirement['diameter_mm'];area=requirement.get('area_mm2',diameter**2)
                basis=mill_time(requirement.get('volume_mm3',0),area,diameter,rates)
                ops.append(dict(id=f'required-{i}',type='milling',machine='mill',setup='S?',side_up=None,
                    tool=requirement['text'],catalogue_id=None,article=None,regions=[],required_tool=True,
                    diameter_mm=diameter,required_reach_mm=requirement['reach_mm'],needed_stickout_mm=None,collet_size=machine['collet_size'],
                    cutting_min=basis['rough_min']+basis['finish_min'],assumed=True,
                    rpm=basis['rpm'],feed_mm_min=basis['feed_mm_min'],ap_mm=basis['ap_mm'],ae_mm=basis['ae_mm']))
        from ..checker.engraving import engraving_operations
        ops += engraving_operations(data.get('engravings',[]),rates)
        # Missing ordinary drill/tap matches remain explicitly named requirements.
        ops=_annotate_stages(ops, rates)
        ops=merge_operations(ops)
        totals=machine_totals(ops,machine,tool_cost)
        # Candidate routes retain the checked drill/process assignment of the
        # selected route. Their complete operations and machine totals can be
        # compared by the model-level catalogue union optimizer.
        candidate_frontier=[]
        if candidate_covers:
            fastest_cover=candidate_covers[0]
            ordered=sorted(candidate_covers,
                key=lambda item:(len([key for key in item[0] if isinstance(key,int)]),item[1]))
            candidate_covers=[fastest_cover]+[item for item in ordered if item is not fastest_cover]
        min_finish_count=min((sum(isinstance(key,int) for key in item[0]) for item in candidate_covers),default=0)
        fixed_drills={key for key in selection if isinstance(key,str)}
        non_milling=[copy.deepcopy(op) for op in ops if not op.get('milling_selection')]
        def helix_signature(chosen):
            mill=[key for key in chosen if isinstance(key,int)]
            return tuple(bool(any(d['diameter_mm']>=1.3*tools[ti]['diameter']
                and d.get('total_tip_depth_mm',1e30)<=tools[ti]['reach']
                and np.any(faces==d['face']) and np.all(union[ti][faces==d['face']])
                for ti in mill)) for d in drilling if d['face'] not in forbidden)
        original_helix=helix_signature(selection)
        frontier_deadline=route_deadline
        frontier_truncated=False
        min_cover_attempts=0
        for candidate,score in candidate_covers:
            candidate_finish_count=sum(isinstance(key,int) for key in candidate)
            essential=candidate_finish_count==min_finish_count and min_cover_attempts<8
            if candidate_frontier and time.monotonic()>frontier_deadline and not essential:
                frontier_truncated=True;break
            if essential:min_cover_attempts+=1
            if {key for key in candidate if isinstance(key,str)}!=fixed_drills:continue
            if helix_signature(candidate)!=original_helix:continue
            mill=[key for key in candidate if isinstance(key,int)]
            common=[ti for ti in union if all((si,ti) in local and np.any(local[si,ti])
                for si in {si for (si,other),mask in local.items() if other in mill and np.any(mask)})]
            rougher_choices=[None]+common
            # Interleave ownership modes before the bounded frontier cap so
            # a full first-mode search cannot starve the other checked mode.
            for rougher in rougher_choices:
                for mode in ('tool_first','setup_first'):
                    mill_rows=milling_operations(candidate,common_rougher=rougher,allocation_mode=mode)
                    if mill and not mill_rows:continue
                    candidate_ops=merge_operations(_annotate_stages(mill_rows+copy.deepcopy(non_milling),rates))
                    candidate_totals=machine_totals(candidate_ops,machine,tool_cost)
                    ids=sorted({op['catalogue_id'] for op in candidate_ops
                                if op.get('milling_selection') and op.get('catalogue_id')})
                    audit=(milling_audit(candidate,candidate_ops,mode) if rid!='lathe' else
                           dict(status='not_applicable',reason='lathe-only route has no milling allocation'))
                    candidate_frontier.append(dict(operations=candidate_ops,totals=candidate_totals,milling_assignment_audit=audit,
                        milling_tool_ids=ids,coverage_complete=coverage_complete,allocation_mode=mode,
                        checked_coverage_witnesses=int(np.count_nonzero(covered&eligible)),
                        raw_uncovered_witnesses=raw_uncovered_witnesses,
                        optimality_proven=cover_proven,common_rougher=tools[rougher]['name'] if rougher is not None else None,
                        bulk_rougher_count=len({op.get('catalogue_id') for op in candidate_ops
                            if op.get('milling_selection') and op.get('stage')=='rough' and not op.get('small_place_checked')}),
                        corner_radius_count=len({float(op['corner_radius_mm']) for op in candidate_ops
                            if op.get('milling_selection') and float(op.get('corner_radius_mm') or 0)>0})))
                    if len(candidate_frontier)>=256:
                        frontier_truncated=True;break
                if frontier_truncated:break
            if frontier_truncated:break
        if not candidate_frontier:
            candidate_frontier=[dict(operations=copy.deepcopy(ops),totals=copy.deepcopy(totals),
                milling_tool_ids=sorted({op['catalogue_id'] for op in ops if op.get('milling_selection') and op.get('catalogue_id')}),
                coverage_complete=coverage_complete,
                checked_coverage_witnesses=int(np.count_nonzero(covered&eligible)),
                raw_uncovered_witnesses=raw_uncovered_witnesses,
                optimality_proven=False,milling_assignment_audit=(
                    dict(status='unplanned',reason='no checked milling candidate',
                         dropped_area_mm2=0.,dropped_volume_mm3=0.,
                         unplanned_stock_mm3=stock_budget([])) if rid!='lathe' else
                    dict(status='not_applicable',reason='lathe-only route has no milling allocation')))]
        candidate_frontier.sort(key=lambda c:c['totals']['total_min'])
        all_checked_candidates=candidate_frontier[:]
        fastest_candidate=candidate_frontier[0]['totals']['total_min']
        cap=1.15*fastest_candidate+1e-8
        within=[c for c in candidate_frontier if c['totals']['total_min']<=cap]
        # Preserve the least-piece exception when the checked time cap and
        # piece target conflict; the model selector can disclose that conflict.
        fewest=min(candidate_frontier,key=lambda c:(c['totals']['tool_count'],c['totals']['total_min']))
        if fewest not in within:within.append(dict(fewest,time_cap_exception=True))
        # Equivalent operation sets arise from redundant checked cover subsets.
        unique={}
        for candidate in within:
            signature=(tuple((op.get('setup'),op.get('tool_piece_slot'),op.get('stage'),
                              round(float(op.get('finished_area_mm2') or 0),5)) for op in candidate['operations']),
                       candidate.get('time_cap_exception',False))
            if signature not in unique or candidate['totals']['total_min']<unique[signature]['totals']['total_min']:
                unique[signature]=candidate
        candidate_frontier=sorted(unique.values(),key=lambda c:(c['totals']['tool_count'],c['totals']['total_min']))
        selected=min((c for c in candidate_frontier if not c.get('time_cap_exception')),
                     key=lambda c:(c['totals']['tool_count'],c['totals']['total_min']))
        rejected_by_count={}
        for c in all_checked_candidates:
            count=c['totals']['tool_count']
            if count<selected['totals']['tool_count'] and c['totals']['total_min']>cap:
                previous=rejected_by_count.get(count)
                if previous is None or c['totals']['total_min']<previous['totals']['total_min']:
                    rejected_by_count[count]=c
        rejected_smaller=[dict(physical_piece_slots=c['totals']['physical_piece_slots'],
                tool_count=c['totals']['tool_count'],total_min=c['totals']['total_min'],
                growth_percent=100.*(c['totals']['total_min']/max(fastest_candidate,1e-12)-1.))
            for _,c in sorted(rejected_by_count.items())]
        ops=copy.deepcopy(selected['operations']);totals=copy.deepcopy(selected['totals'])
        unknown_tools=totals['missing_tool_count']
        if not totals['complete']:reasons.append(('unestimated_operations',sum(op['cutting_min'] is None for op in ops)))
        reason_code,count=reasons[0] if reasons else ('possible',0)
        labels={'off_axis_holes':'off-axis holes','non_round_faces':'non-round faces','blocked_places':'blocked places',
                'gear_process':'gear process needed','missing_thread_tools':'missing drill or tap matches','missing_tools':'tools not selected','unestimated_operations':'unestimated operations'}
        colors={r['id']:('#f59e0b' if set(r['faces']).issubset(turned) else '#94a3b8') for r in data['regions']}
        palette=['#2563eb','#059669','#7c3aed','#0891b2','#db2777','#65a30d']
        requirements={op.get('tool') for op in ops if op.get('required_tool')}
        toolcolors={name:palette[i%len(palette)] for i,name in enumerate(totals['tools']) if name not in requirements}
        for op in ops:
            if op['machine']=='lathe' and op.get('tool'):toolcolors[op['tool']]='#f59e0b'
        colored_weight={}
        for op in ops:
            for region in op.get('regions',[]):
                weight=op.get('region_weights',{}).get(region,0.)
                if weight<colored_weight.get(region,-1.):continue
                colored_weight[region]=weight
                colors[region]='#f59e0b' if op['machine']=='lathe' else toolcolors.get(op.get('tool'),'#94a3b8')
        routes.append(dict(id=rid,stock_variant=vid,feasible=not reasons,reason_code=reason_code,reason_count=count,
                           reason='' if not reasons else f'Not possible: {count} {labels.get(reason_code,reason_code)}',
                           operations=ops,totals=totals,candidate_frontier=candidate_frontier,
                           milling_assignment_audit=copy.deepcopy(selected.get('milling_assignment_audit',{})),
                           allocation_mode=selected.get('allocation_mode'),
                           scheduling_basis=('all roughing before finishing within a multi-cutter setup; saved witness reach maps '
                               'do not prove adjacent heavy cuts cannot disturb a finished face; single-cutter setups '
                               'retain consecutive rough and finish modes'),
                           fastest_checked_machine_min=fastest_candidate,
                           time_cap_rejections=rejected_smaller,
                           optimality_proven=cover_proven and not frontier_truncated and not drill_masks,
                           region_colors=colors,tool_colors=toolcolors,
                           tool_selection='fewest physical pieces, then minutes, with checked reach and 15 percent time frontier; bounded search',tool_allowance_each_min=tool_cost,unknown_tool_count=unknown_tools,
                           owner_cost=variant['estimate'].get('owner_cost')))
    feasible=[r for r in routes if r['feasible']]
    fastest=min(feasible,key=lambda r:r['totals']['total_min'],default=None)
    for r in routes:r['fastest']=r is fastest
    data['thread_tools']=threads
    data['machine_routes']=routes;data['selected_machine_route']=fastest['id'] if fastest else None
    from ..model_tools import select_model_routes
    data['part_cutter_optimization']=select_model_routes([data])
    chosen_route=next((route for route in data['machine_routes']
        if route['id']==data.get('selected_machine_route')),None)
    data['milling_assignment_audit']=(copy.deepcopy(chosen_route.get('milling_assignment_audit',{}))
        if chosen_route else {'dropped_area_mm2':0.,'dropped_volume_mm3':0.})
    return data
