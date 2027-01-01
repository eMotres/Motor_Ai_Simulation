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
        def offer(items):
            key=frozenset(items)
            if key not in proposals and covers(items) and (not proposals or time.monotonic()<deadline):
                proposals[key]=(list(items),objective(list(items)))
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


def machine_totals(operations, machine, tool_cost_min=2.):
    """Cutting, rapids, exchanges and one setting allowance per unique tool."""
    rapid=float(machine.get('rapid_fraction',.15));change=float(machine.get('tool_change_min',.4))
    setups={};tools=set();used_slots=set();missing_slots=set();previous={}
    for index,op in enumerate(operations,1):
        key=op['setup'];cut=op.get('cutting_min');tool=op.get('tool')
        slots=op.get('tool_slots') or [tool or 'unselected:'+op.get('type','operation')]
        exchange=0.;allowance=0.
        for slot in slots:
            if previous.get(key)!=slot:exchange+=change
            if slot not in used_slots:allowance+=tool_cost_min
            previous[key]=slot;used_slots.add(slot)
            if op.get('required_tool') or not tool:missing_slots.add(slot)
        if tool:tools.add(tool)
        other=None if cut is None else cut*rapid+exchange+allowance
        op.update(id=f'M{index:02d}',sequence=index,other_min=other,
                  total_min=None if cut is None else cut+other)
        subtotal=setups.setdefault(key,{'setup':key,'cutting_min':0.,'other_min':0.,'total_min':0.,'complete':True})
        if op.get('stage_review_required'):subtotal['complete']=False
        if cut is None:subtotal['complete']=False
        else:
            for field in ('cutting_min','other_min','total_min'):subtotal[field]+=op[field]
    total={field:sum(s[field] for s in setups.values()) for field in ('cutting_min','other_min','total_min')}
    rough_slots={slot for op in operations if op.get('stage')=='rough' for slot in (op.get('tool_slots') or [])}
    finish_slots={slot for op in operations if op.get('stage')=='finish' for slot in (op.get('tool_slots') or [])}
    milling_ids={op['catalogue_id'] for op in operations if op.get('milling_selection') and op.get('catalogue_id')}
    total.update(tool_allowance_min=len(used_slots)*tool_cost_min,tool_allowance_assumed=True,setup_count=len(setups),tool_count=len(used_slots),tools=sorted(tools),missing_tool_count=len(missing_slots),
                 rough_tool_count=len(rough_slots),finish_tool_count=len(finish_slots),milling_cutter_count=len(milling_ids),milling_cutter_ids=sorted(milling_ids),
                 complete=all(s['complete'] for s in setups.values()),setups=list(setups.values()))
    return total


def _annotate_stages(operations, rates):
    """Attach the machining stage contract without changing legacy fields.

    ``roughing`` rows remove bulk stock and ``milling`` rows own the remaining
    allowance/finished area.  The latter deliberately carries a separate
    physical-piece label even when the catalogue cutter geometry is identical.
    Non-milling processes remain ``other`` (their existing process choice is
    not silently replaced).
    """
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
                piece['tool_slots'] = [f'{slot}:{stage}' for slot in slots]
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
        # A rough and a finish cutter are separate physical pieces.  Preserve
        # ``tool`` (catalogue identity) for compatibility while making the
        # machine accounting distinguish the two pieces.
        if stage in ('rough', 'finish'):
            slots=op.get('tool_slots') or ([op['tool']] if op.get('tool') else ['unselected:'+kind])
            op['tool_slots']=[slot if slot.endswith(':'+stage) else f'{slot}:{stage}' for slot in slots]
        staged.append(op)
    return staged


def merge_operations(operations):
    merged={};order={'turning':0,'roughing':0,'milling':1,'countersink':1,'reaming':2,'drilling':2,'threading':3}
    for op in operations:
        key=(op['machine'],op['setup'],op.get('tool') or op['id'],op.get('stage'))
        if key not in merged:merged[key]=copy.deepcopy(op);continue
        row=merged[key]
        for field in ('cutting_min','removed_mm3','finished_area_mm2'):
            a,b=row.get(field),op.get(field)
            row[field]=None if field=='cutting_min' and (a is None or b is None) else (a or 0)+(b or 0)
        row['regions']=sorted(set(row.get('regions',[])+op.get('regions',[])))
        for region,weight in op.get('region_weights',{}).items():row.setdefault('region_weights',{})[region]=row.get('region_weights',{}).get(region,0)+weight
        row['operations']=sorted(set(row.get('operations',[row['type']])+[op['type']]),key=lambda k:order.get(k,1))
        row['holes']=row.get('holes',0)+op.get('holes',0)
        for field in ('needed_stickout_mm','required_reach_mm','depth_mm'):
            if op.get(field) is not None:row[field]=max(row.get(field) or 0,op[field])
        row['needs_slim_nut']=row.get('needs_slim_nut',False) or op.get('needs_slim_nut',False)
    return sorted(merged.values(),key=lambda o:(o['machine']!='lathe',int(''.join(c for c in o['setup'] if c.isdigit()) or 0),order.get(o['type'],1),o.get('tool') or ''))


def _bits(mask):return int.from_bytes(np.packbits(mask).tobytes(),'little')


def add_machine_routes(data,check,model,witnesses,source,rates):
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
                'source_url':row.get('source_url'),'diameter_mm':tool.get('diameter')}
    def converted(op,kind):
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
            if not row.get('tool'):
                row['tool_slots']=['unselected:'+kind for key,kind in [('outside_volume_mm3','external turning'),('bore_volume_mm3','boring')] if basis.get(key,0)>0] or ['unselected:external turning']
        return row
    variants={v['id']:v for v in data['stock_variants']};routes=[]
    search_deadline=time.monotonic()+3.
    for rid,vid in [('lathe','round_turn_mill'),('mill','box_milling'),('lathe_mill','round_turn_mill')]:
        route_deadline=min(search_deadline,time.monotonic()+1.4)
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
                    ops.append(converted(op,'lathe'))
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
        local_faces={key:set(np.unique(faces[mask])) for key,mask in local.items()}
        def milling_operations(selection, evidence=True):
            chosen=[key for key in selection if isinstance(key,int)]
            chosen_drills=mandatory|{key for key in selection if isinstance(key,str)}
            drill_owned=forced.copy()
            for key in chosen_drills:
                if key in drill_masks:drill_owned|=drill_masks[key]
            budget=volume
            for hole in drilling:
                key='drill:'+str(hole.get('tool_record',{}).get('catalogue_id'))
                if key in drill_masks and key not in chosen_drills:
                    f=model_faces[hole['face']];budget+=np.pi*(hole['diameter_mm']/2)**2*float(np.ptp(f['axial_range_mm']))
            for thread in threads:
                if thread.get('tools',{}).get('drill') and not set(thread['faces'])&{d['face'] for d in drilling}:
                    budget=max(0.,budget-np.pi*(thread['drill_diameter_mm']/2)**2*thread['depth_mm'])
            rows=[];remaining=eligible&~drill_owned;allocation=[]
            # Surface ownership is local: larger tools finish their reachable
            # wall/floor witnesses; the corner cutter receives only the rest.
            for ti in sorted(chosen,key=lambda t:-tools[t]['diameter']):
                options=[(si,mask) for (si,t),mask in local.items() if t==ti]
                while options:
                    si,mask=max(options,key=lambda pair:float(areas[pair[1]&remaining].sum()))
                    options=[pair for pair in options if pair[0]!=si];take=mask&remaining
                    if not take.any():continue
                    allocation.append((ti,si,take));remaining[take]=False
            total_area=sum(float(areas[take].sum()) for ti,si,take in allocation)
            roughers={}
            for si in {si for _,si,_ in allocation}:
                take=np.logical_or.reduce([take for _,s,take in allocation if s==si])
                candidates=[ti for (s,ti),mask in local.items() if s==si and ti in chosen and np.any(mask&take)]
                roughers[si]=max(candidates,key=lambda ti:bases[ti]['mrr_mm3_min'])
            rest_requests=[];skin_requests=[];finish_areas=[]
            for ti,si,take in allocation:
                tool=tools[ti];rougher=roughers[si];large=tools[rougher]['diameter'];small=tool['diameter']
                area=float(areas[take].sum());skin=area*rates['roughing']['rest_skin_mm'];finish_area=0.
                corner_stock=0.;floor_stock=0.
                local_depth=max((r.get('depth_mm',0) for r in check.get('strategy',[])
                    if r['setup']==check['setups'][si]['id'] and np.any(np.isin(faces,list(r.get('faces',[])))&take)),default=0.)
                if not local_depth:
                    local_depth=max((r.get('depth_mm',0) for r in check.get('strategy',[])
                        if r['setup']==check['setups'][si]['id']),default=0.)
                face_sums=np.bincount(face_lookup,weights=areas*take,minlength=len(face_values))
                for fi in np.flatnonzero(face_sums):
                    fid=face_values[fi];face=model_faces.get(int(fid),{});face_area=float(face_sums[fi]);finish=face_area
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
                    # Every assigned witness remains a finished surface. A
                    # smaller cutter may need less local rest stock, but it
                    # cannot leave the remaining assigned face unowned.
                    finish_area+=finish
                # Floor prisms and wall/corner estimates describe the same
                # stock. Use the larger, never count both volumes twice.
                rest_requests.append(max(corner_stock,floor_stock));skin_requests.append(skin);finish_areas.append(finish_area)
            # Geometric narrow-pocket/corner stock plus finishing skin. Allocate
            # once, conservatively capped by the containing-stock budget.
            requested=sum(rest_requests)+sum(skin_requests);rest=min(budget,requested);bulk=max(0.,budget-rest)
            def row(ti,si,removed,area,take,kind):
                tool=tools[ti];setup=check['setups'][si];basis=bases[ti]
                holding=next((r for r in setup['cutter_coverage'] if r['cutter']==tool['name']),{})
                weights={key:float(areas[take&mask].sum()) for key,mask in region_masks.items() if np.any(take&mask)} if evidence else {}
                return dict(id=f'{kind}-{si}-{ti}',type=kind,title='Bulk roughing' if kind=='roughing' else 'Finishing',
                    setup=setup['id'],side_up=setup['direction'],machine='mill',regions=list(weights),region_weights=weights,
                    cutting_min=removed/basis['mrr_mm3_min']+area/basis['finish_rate_mm2_min'],removed_mm3=removed,finished_area_mm2=area,
                    mrr_mm3_min=basis['mrr_mm3_min'],finish_rate_mm2_min=basis['finish_rate_mm2_min'],
                    assumed=True,rpm=basis['rpm'],feed_mm_min=basis['feed_mm_min'],ap_mm=basis['ap_mm'],ae_mm=basis['ae_mm'],
                    stock_basis='narrow feature / corner rest stock plus finishing skin; assumed allocation' if kind=='milling' else 'bulk after preceding roughing; allocated once per setup',
                    needed_stickout_mm=holding.get('needed_stickout_mm'),collet_size=tool.get('collet_size'),
                    needs_slim_nut=holding.get('needs_slim_nut',False),milling_selection=True,
                    stage='rough' if kind=='roughing' else 'finish',**details(tool))
            for si in sorted({si for _,si,_ in allocation}):
                take=np.logical_or.reduce([take for _,s,take in allocation if s==si])
                # Any rougher must have checked coverage in this setup. The
                # maximum MRR determines bulk time, not the corner tool's size.
                rougher=roughers[si]
                removed=bulk*float(areas[take].sum())/max(total_area,1e-12)
                if removed>0:rows.append(row(rougher,si,removed,0.,take,'roughing'))
            for (ti,si,take),request,area in zip(allocation,rest_requests,finish_areas):
                removed=rest*request/max(requested,1e-12)
                if removed>0:rows.append(row(ti,si,removed,0.,take,'roughing'))
                skin=rest*skin_requests[len([r for r in rows if r.get('type')=='milling'])]/max(requested,1e-12)
                rows.append(row(ti,si,skin,area,take,'milling'))
            return rows
        def objective(selection):
            rows=milling_operations(selection,evidence=False)+copy.deepcopy(ops)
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
            candidate_covers=[candidate_covers[0]]+sorted(candidate_covers[1:],
                key=lambda item:(len([key for key in item[0] if isinstance(key,int)]),item[1]))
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
        for candidate,score in candidate_covers:
            if candidate_frontier and time.monotonic()>frontier_deadline:
                frontier_truncated=True;break
            if {key for key in candidate if isinstance(key,str)}!=fixed_drills:continue
            if helix_signature(candidate)!=original_helix:continue
            mill_rows=milling_operations(candidate)
            candidate_ops=merge_operations(_annotate_stages(mill_rows+copy.deepcopy(non_milling),rates))
            candidate_totals=machine_totals(candidate_ops,machine,tool_cost)
            ids=sorted({op['catalogue_id'] for op in candidate_ops
                        if op.get('milling_selection') and op.get('catalogue_id')})
            candidate_frontier.append(dict(operations=candidate_ops,totals=candidate_totals,
                milling_tool_ids=ids,coverage_complete=coverage_complete,
                checked_coverage_witnesses=int(np.count_nonzero(covered&eligible)),
                raw_uncovered_witnesses=raw_uncovered_witnesses,
                optimality_proven=cover_proven))
            if len(candidate_frontier)>=128:
                frontier_truncated=True;break
        if not candidate_frontier:
            candidate_frontier=[dict(operations=copy.deepcopy(ops),totals=copy.deepcopy(totals),
                milling_tool_ids=sorted({op['catalogue_id'] for op in ops if op.get('milling_selection') and op.get('catalogue_id')}),
                coverage_complete=coverage_complete,
                checked_coverage_witnesses=int(np.count_nonzero(covered&eligible)),
                raw_uncovered_witnesses=raw_uncovered_witnesses,
                optimality_proven=False)]
        candidate_frontier.sort(key=lambda c:c['totals']['total_min'])
        fastest_candidate=candidate_frontier[0]['totals']['total_min']
        candidate_frontier=[c for c in candidate_frontier if c['totals']['total_min']<=1.15*fastest_candidate+1e-8]
        ops=copy.deepcopy(candidate_frontier[0]['operations']);totals=copy.deepcopy(candidate_frontier[0]['totals'])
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
                           optimality_proven=cover_proven and not frontier_truncated and not drill_masks,
                           region_colors=colors,tool_colors=toolcolors,
                           tool_selection='fewest catalogue milling types within 15 percent of fastest checked separated route; bounded search',tool_allowance_each_min=tool_cost,unknown_tool_count=unknown_tools,
                           owner_cost=variant['estimate'].get('owner_cost')))
    feasible=[r for r in routes if r['feasible']]
    fastest=min(feasible,key=lambda r:r['totals']['total_min'],default=None)
    for r in routes:r['fastest']=r is fastest
    data['thread_tools']=threads
    data['machine_routes']=routes;data['selected_machine_route']=fastest['id'] if fastest else None
    from ..model_tools import select_model_routes
    data['part_cutter_optimization']=select_model_routes([data])
    return data
