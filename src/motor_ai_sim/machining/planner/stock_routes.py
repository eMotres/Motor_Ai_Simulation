"""One-part box-milling versus round-stock turning/milling planning budgets."""
import ast,copy,math,operator
import numpy as np

_ARITHMETIC = {ast.Add: operator.add, ast.Sub: operator.sub,
               ast.Mult: operator.mul, ast.Div: operator.truediv}

def design_number(value,allow_zero=False):
    """Resolve constant arithmetic in a design dimension; reject names/calls."""
    if type(value) in (int, float):
        answer = float(value)
        if not math.isfinite(answer) or answer < 0 or (answer == 0 and not allow_zero): raise ValueError(f'Invalid design dimension: {value}')
        return answer
    node = ast.parse(str(value), mode='eval').body
    def evaluate(n):
        if isinstance(n, ast.Constant) and type(n.value) in (int, float): return float(n.value)
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.USub): return -evaluate(n.operand)
        if isinstance(n, ast.BinOp) and type(n.op) in _ARITHMETIC:
            return _ARITHMETIC[type(n.op)](evaluate(n.left), evaluate(n.right))
        raise ValueError(f'Unsupported design dimension: {value}')
    answer = evaluate(node)
    if not math.isfinite(answer) or answer < 0 or (answer == 0 and not allow_zero): raise ValueError(f'Invalid design dimension: {value}')
    return answer

def exact_drill(tools, diameter):
    """Return a declared drill only for an equal nominal diameter."""
    return next((t for t in tools if t.get('kind')=='drill' and
                 abs(float(t['diameter'])-diameter)<1e-6),None)

def feature_cylinder(feature, faces):
    """Match a named hole/thread to one analytic STEP bore by face centre."""
    kind=str(feature.get('type',feature.get('kind',''))).lower()
    if kind in ('hole','solid.hole') and isinstance(feature.get('position'),(list,tuple)):
        point=feature['position'];direction=feature.get('direction') or feature.get('axis')
        if not isinstance(point,(list,tuple)) or len(point)!=3 or not isinstance(direction,(list,tuple)) or len(direction)!=3:return None
        vector=np.array(direction,float);norm=float(np.linalg.norm(vector))
        if not np.isfinite(vector).all() or norm<1e-9:return None
        vector/=norm
        diameter=feature.get('diameter_mm',feature.get('diameter'))
        if diameter is None:return None
        try:diameter=design_number(diameter)
        except (ValueError,SyntaxError,TypeError):return None
        matches=[]
        for face in faces:
            if face.get('type')!='Cylinder' or not face.get('internal'):continue
            axis=np.array(face['axis'],float);origin=np.array(face['axis_origin_mm'],float)
            delta=np.array(point,float)-origin;axial=float(np.dot(delta,axis));lo,hi=face['axial_range_mm']
            offset=float(np.linalg.norm(delta-axial*axis));gap=max(float(lo)-axial,axial-float(hi),0.)
            if (offset<=.1 and gap<=.5 and abs(float(np.dot(vector,axis)))>=.995 and
                    abs(2*float(face['radius_mm'])-diameter)<=max(.1,.02*diameter)):
                matches.append(face)
        counterbore=feature.get('hole') or {}
        if isinstance(counterbore,dict) and counterbore.get('type')=='countersink':
            # A drawing entry can sit above its actual chamfer. Credit it only
            # when a unique, analytic conical lead-in joins the internal bore.
            # The source clearance itself is uncut space, not bore depth.
            try:
                clearance=design_number(counterbore.get('head_clearance'),allow_zero=True)
                angle=design_number(counterbore.get('cs_angle'))
            except (ValueError,SyntaxError,TypeError,ZeroDivisionError):return None
            if abs(angle-90.)>.1:return None
            entry=np.array(point,float);mouth=entry+vector*clearance
            candidates=[]
            for bore in faces:
                if bore.get('type')!='Cylinder' or not bore.get('internal'):continue
                axis=np.array(bore['axis'],float);origin=np.array(bore['axis_origin_mm'],float)
                if abs(float(np.dot(vector,axis)))<.995:continue
                if abs(2*float(bore['radius_mm'])-diameter)>max(.1,.02*diameter):continue
                if float(np.linalg.norm(np.cross(entry-origin,axis)))>.1:continue
                lo,hi=bore['axial_range_mm']
                ends=sorted((origin+axis*float(lo),origin+axis*float(hi)),key=lambda p:float(np.dot(p-entry,vector)))
                bore_entry,bore_exit=ends
                if float(np.dot(bore_exit-bore_entry,vector))<=.1:continue
                lead=float(np.dot(bore_entry-mouth,vector))
                if not .01<lead<=2.:continue
                cones=[]
                for cone in faces:
                    if cone.get('type')!='Cone' or not cone.get('mesh_internal'):continue
                    cone_axis=np.array(cone['axis'],float);cone_origin=np.array(cone['axis_origin_mm'],float)
                    if abs(float(np.dot(cone_axis,axis)))<.99999 or float(np.linalg.norm(np.cross(cone_origin-origin,axis)))>.01:continue
                    if abs(abs(float(cone.get('semi_angle_rad',0)))-math.pi/4)>.001:continue
                    axial=cone.get('mesh_axial_range_mm');radii=cone.get('mesh_end_radius_mm')
                    if not isinstance(axial,list) or len(axial)!=2 or not isinstance(radii,list) or len(radii)!=2:continue
                    paired=sorted(((cone_origin+cone_axis*float(z),float(r)) for z,r in zip(axial,radii)),key=lambda pair:float(np.dot(pair[0]-entry,vector)))
                    (outer,outer_radius),(inner,inner_radius)=paired
                    tolerance=min(.1,.1*lead)
                    if float(np.linalg.norm(outer-mouth))>tolerance or float(np.linalg.norm(inner-bore_entry))>tolerance:continue
                    if abs(inner_radius-float(bore['radius_mm']))>tolerance:continue
                    rise=lead*math.tan(abs(float(cone['semi_angle_rad'])))
                    if outer_radius<=inner_radius or abs((outer_radius-inner_radius)-rise)>tolerance:continue
                    full_area=math.pi*(outer_radius+inner_radius)*math.hypot(lead,rise)
                    if abs(float(cone['area_mm2'])-full_area)>.005*max(1.,full_area):continue
                    cones.append(cone)
                if len(cones)==1:candidates.append(bore)
            return candidates[0] if len(candidates)==1 else None
        if not (isinstance(counterbore,dict) and counterbore.get('type')=='counterbore'):
            if len(matches)==1:return matches[0]
            if len(matches)>1:
                # Intersecting pockets can split one analytic cylinder into
                # several faces.  A common axis, radius and axial interval
                # still identify one STEP hole, not several operations.
                first=matches[0];axis=np.asarray(first['axis'],float);origin=np.asarray(first['axis_origin_mm'],float)
                endpoints=lambda f: sorted(float(np.dot(np.asarray(f['axis_origin_mm'],float)+
                                                 np.asarray(f['axis'],float)*z,axis))
                                           for z in f['axial_range_mm'])
                same=all(abs(float(f['radius_mm'])-float(first['radius_mm']))<.01 and
                         abs(float(np.dot(np.asarray(f['axis'],float),axis)))>.99999 and
                         np.linalg.norm(np.cross(np.asarray(f['axis_origin_mm'],float)-origin,axis))<.01 and
                         np.allclose(endpoints(f),endpoints(first),atol=.01)
                         for f in matches[1:])
                if same:return dict(first,group_faces=[f['face'] for f in matches])
            return None
        if matches:return None
        # A declared counterbore puts the smaller drill bore below its entry.
        # Require the STEP to contain the intervening larger coaxial cylinder;
        # otherwise an arbitrary axial gap cannot become a trusted hole match.
        try:
            cb_depth=design_number(counterbore.get('cb_depth'))
            cb_diameter=design_number(counterbore.get('cb_diameter'))
        except (ValueError,SyntaxError,TypeError,ZeroDivisionError):return None
        if cb_diameter<=diameter:return None
        entry=np.array(point,float);shoulder=entry+vector*cb_depth
        inner=[];outer=[]
        for face in faces:
            if face.get('type')!='Cylinder' or not face.get('internal'):continue
            axis=np.array(face['axis'],float);origin=np.array(face['axis_origin_mm'],float)
            if abs(float(np.dot(vector,axis)))<.995:continue
            distance=lambda p: float(np.linalg.norm(np.cross(np.array(p,float)-origin,axis)))
            if distance(entry)>.1 or distance(shoulder)>.1:continue
            lo,hi=face['axial_range_mm'];ends=sorted((origin+axis*float(lo),origin+axis*float(hi)),key=lambda p:float(np.dot(p-entry,vector)))
            first,last=ends
            measured=2*float(face['radius_mm'])
            if (abs(measured-diameter)<=max(.1,.02*diameter) and
                    float(np.linalg.norm(first-shoulder))<=.1 and
                    float(np.dot(last-first,vector))>.1):
                inner.append(face)
            if abs(measured-cb_diameter)<=max(.1,.02*cb_diameter) and float(np.linalg.norm(first-entry))<=.1 and float(np.linalg.norm(last-shoulder))<=.1:
                outer.append(face)
        # Counterbore wall may be partitioned into coplanar analytic faces.
        return inner[0] if len(inner)==1 and outer else None
    linked=set(feature.get('faces', feature.get('face_ids', [])))
    point=feature.get('face') or feature.get('point_mm') or feature.get('center_mm')
    candidates=[]
    for face in faces:
        if face.get('type')!='Cylinder' or not face.get('internal'): continue
        if linked and face.get('face') in linked:
            candidates.append((0.,face));continue
        if isinstance(point,(list,tuple)) and len(point)==3:
            axis=np.array(face['axis'],float);origin=np.array(face['axis_origin_mm'],float)
            delta=np.array(point,float)-origin
            offset=float(np.linalg.norm(delta-np.dot(delta,axis)*axis))
            axial=float(np.dot(delta,axis));lo,hi=face['axial_range_mm']
            axial_gap=max(float(lo)-axial,axial-float(hi),0.)
            if offset<.1 and axial_gap<.5: candidates.append((offset+axial_gap,face))
    if len(candidates)==1:
        return candidates[0][1]
    return None

def thread_bore(feature, features, faces):
    """Use an explicitly linked design hole before a thread's wall point."""
    hole_id=feature.get('hole_id')
    if hole_id is not None:
        holes=[h for h in features if str(h.get('id'))==str(hole_id) and
               str(h.get('type',h.get('kind',''))).lower() in ('hole','solid.hole')]
        if len(holes)!=1:return None
        return feature_cylinder(holes[0],faces)
    # A missing location must not borrow the part's only, possibly unrelated,
    # bore and turn an external or unresolved thread into a tapping operation.
    if not (feature.get('faces') or feature.get('face_ids') or feature.get('face') or
            feature.get('point_mm') or feature.get('center_mm')):
        return None
    return feature_cylinder(feature,faces)

def stock_options(data,check,model,tri,rates):
    box=np.array(check['input']['stock_bbox_mm']);axis=np.array(check['turning'].get('axis',[0,0,1]));origin=np.array(check['turning'].get('axis_origin_mm',[0,0,0]));axis*=1 if axis[2]>=0 else -1
    result=[{'id':'box_milling','form':'rectangular billet','volume_mm3':float(np.prod(box[1]-box[0])),'dimensions_mm':(box[1]-box[0]).tolist(),'turning_removed_volume_mm3':0.,'boring_removed_volume_mm3':0.,'turned_faces':[],'source':'assumed stock and process; dimensions calculated'}]
    if abs(axis[2])<.99999:return result
    q=tri-origin;z=q@axis;rad=np.linalg.norm(q-z[:,:,None]*axis,axis=2);radius=math.ceil(2*rad.max()+2)/2;length=math.ceil((z.max()-z.min()+2)*2)/2
    pitch=rates['turning']['profile_pitch_mm'];zz=np.arange(z.min()+pitch/2,z.max(),pitch);zlo=z.min(1);zhi=z.max(1);rhi=rad.max(1);profile=[]
    for level in zz:
        hit=(zlo<=level+pitch/2)&(zhi>=level-pitch/2);profile.append(min(radius,float(rhi[hit].max(initial=0))+rates['turning']['radial_stock_left_mm']))
    # Each bin uses the maximum radius of every crossing triangle. This is a
    # containing rough-turn envelope, including interrupted/non-round features.
    from scipy import ndimage as ndi
    profile=ndi.maximum_filter1d(np.array(profile),7,mode='nearest')
    envelope=float(np.sum(profile**2)*pitch*math.pi)+(length-len(profile)*pitch)*math.pi*max(profile.max(initial=0),radius-.7)**2
    volume=math.pi*radius**2*length;outside=max(0,volume-envelope)
    internal=check.get('internal_turning',{});bore=0.;bore_faces=[]
    if internal.get('verified') and internal.get('minimum_bore_radius_mm',0)>2.7 and 'profile_z_mm' in internal and np.ptp(internal['profile_z_mm'])<=59.:
        rr=np.maximum(0,np.array(internal['profile_radius_mm'])-.3)
        if not internal.get('required') or internal.get('credited'):
            bore=float(np.sum(rr**2)*.05*math.pi);bore_faces=internal.get('faces',[])
    turned=[]
    for f in model['faces']:
        if f['type']=='Plane' and abs(np.dot(f['normal'],axis))>.99999:
            level=float((np.array(f['center_mm'])-origin)@axis)
            if min(abs(level-float(z.min())),abs(level-float(z.max())))<.025:turned.append(f['face'])
        if f['type']=='Cylinder' and f.get('u_span_rad',0)>2*math.pi-1e-5 and abs(np.dot(f['axis'],axis))>.99999 and np.linalg.norm(np.cross(np.array(f['axis_origin_mm'])-origin,axis))<.001:
            if not f.get('internal') or f['face'] in bore_faces:turned.append(f['face'])
        if f['type'] in ('Cone','Toroid') and 'mesh_radius_range_mm' in f and abs(np.dot(f['axis'],axis))>.99999 and np.linalg.norm(np.cross(np.array(f['axis_origin_mm'])-origin,axis))<.001:
            if f['type']=='Cone':
                r0,r1=f['mesh_radius_range_mm'];full_area=math.pi*(r0+r1)*math.hypot(f['mesh_axial_length_mm'],r1-r0)
                full=abs(f['area_mm2']-full_area)<.005*max(1.,full_area)
            else:full=abs(np.diff(f.get('u_range_rad',[0,0]))[0]-2*math.pi)<1e-5
            if full and (not f['mesh_internal'] or f['face'] in bore_faces):turned.append(f['face'])
    removed=max(0,volume-model['volume_mm3']);outside=min(outside,removed);bore=min(bore,removed-outside)
    if set(turned)=={f['face'] for f in model['faces']}:
        # A completely turned body also loses the finishing allowance on the
        # lathe; do not leave unallocated milling volume with zero mill rows.
        outside=removed-bore
    result.append({'id':'round_turn_mill','form':'round bar','diameter_mm':2*radius,'length_mm':length,'axis':axis.tolist(),'origin_mm':origin.tolist(),'volume_mm3':volume,'turning_removed_volume_mm3':outside,'boring_removed_volume_mm3':bore,'turned_faces':turned,'source':'calculated containing envelope; turning sequence, allowance and cutting data assumed','limitation':'Rough envelope leaves non-round features. Fixtures, continuous paths and turning forces unverified.'})
    return result

def make_route(data,check,model,tri,rates):
    try:from .planning import interval,mill_time
    except ImportError:from planning import interval,mill_time
    tools={t['name']:t for t in check.get('process_tools',check['input']['cutters'])};variants=[];allroutes={}
    catalogue=check.get('catalogue_snapshot')
    from ..tool_selection import process_tool,process_record
    from .planning import drill_feed
    def choose(kind,**requirements):
        row=process_tool(catalogue,rates['material'],kind,**requirements) if catalogue else None
        if row:
            record=process_record(row)
            from ..catalogue import material_group
            if material_group(rates['material']) not in (row.get('feed_material') or ''):record['cutting_source']=None
            tools[record['name']]=record
            return record['name']
        return None
    tooth_faces=set((data.get('gear_scope') or {}).get('face_ids',[]))
    groove_faces={g['face_id'] for g in data.get('annular_groove_reviews', [])}
    for stock in stock_options(data,check,model,tri,rates):
        ops=[];setup_ids=[];tool_ids=set();hotspots=[];turned=set(stock['turned_faces']);round_stock=stock['id']=='round_turn_mill';index_clamped=False
        def clamp_time(sid):
            nonlocal index_clamped
            direction=next(s['direction'] for s in data['setups'] if s['id']==sid)
            axis=np.array(check['turning'].get('axis',[0,0,1]))
            if abs(np.dot(direction,axis))<.05:
                value=rates['index_min_per_angle']+(0 if index_clamped else rates['clamp_min_per_setup']);index_clamped=True;return value
            return rates['clamp_min_per_setup']
        def add(kind,title,minutes,rate='bench',setup=None,tool=None,regions=None,depth=None,basis=None,note='',included=True,source='assumed'):
            if included and setup and setup not in setup_ids:setup_ids.append(setup)
            if included and tool:tool_ids.add(tool)
            o={'id':f'O{len(ops)+1:02d}','sequence':len(ops)+1,'type':kind,'title':title,'source':source,'included':included,'setup':setup,'side_up':next((s['direction'] for s in data['setups'] if s['id']==setup),None),'clamping':'Assumed jaws/support; fixture to confirm' if setup else None,'tool':tool,'regions':regions or [],'depth_mm':depth,'minutes':interval(minutes if included else 0,rates),'conditional_minutes':interval(minutes,rates) if not included else None,'time_source':'assumed','check_result':'geometry screening; process not released','note':note,'basis':basis or {},'rate_class':rate};ops.append(o);return o
        add('stock','Saw one '+stock['form'],rates['stock_saw_min'],basis={'stock':stock})
        add('preparation','Prepare program, tools and first-part sheet',rates['preparation_min'],note='Full preparation charged once to this one part; no batches.')
        turn_area=sum(f['area_mm2'] for f in model['faces'] if f['face'] in turned and f['face'] not in groove_faces)
        if round_stock:
            from ..catalogue import material_group
            machine=rates.get('machine',{});group=material_group(rates['material'])
            kc=machine.get('specific_cutting_force_N_mm2',{}).get(group,2100 if group=='steel' else 800)
            power_mrr=machine.get('spindle_power_kw',2.2)*60e6*machine.get('efficiency',.8)/kc
            finish_rate=min(rates['turning']['finish_area_mm2_min'],math.pi*stock['diameter_mm']/2*rates['turning']['rpm_cap']*rates['turning']['finish_feed_mm_rev'])
            turning=stock['turning_removed_volume_mm3']/min(rates['turning']['rough_mrr_mm3_min'],power_mrr)+stock['boring_removed_volume_mm3']/min(rates['turning']['bore_mrr_mm3_min'],power_mrr)+turn_area/finish_rate
            related=[r['id'] for r in data['regions'] if turned.intersection(r['faces'])]
            for i in [1,2]:
                add('turning',f'Rough/finish round blank, chucking {i}',turning*.5*1.15+rates['clamp_min_per_setup']+rates['tool_change_min'],'machine',f'T{i}','TURN_OD / BORING_BAR' if stock['boring_removed_volume_mm3'] else 'TURN_OD',related,
                    basis={'outside_volume_mm3':stock['turning_removed_volume_mm3']/2,'bore_volume_mm3':stock['boring_removed_volume_mm3']/2,'finish_area_mm2':turn_area/2,'cutting_min':turning/2,'clamp_min':rates['clamp_min_per_setup']},note='Containing revolved envelope leaves interrupted features for milling. Coaxial cylinder finishing credited once; bar access from geometry, fixtures and cutting data assumed.')
        else:add('turning','Turning alternative',0,included=False,note='Compared with the round-bar route; choose the lower nominal complete one-part time.')
        drill_volume=0.;drill_faces=set()
        for d in check.get('selected_drilling',[]):
            if d['face'] in turned:continue
            f=next(f for f in model['faces'] if f['face']==d['face']);drill_volume+=f['area_mm2']*f['radius_mm']/2;drill_faces.add(d['face'])
        # Identify additional STEP bores before splitting the removed volume
        # between drilling and milling. A face is credited at most once.
        fallback_holes={}
        for feature in model.get('design_features',[]):
            if str(feature.get('type',feature.get('kind',''))).lower() not in ('hole','solid.hole'):continue
            bore=feature_cylinder(feature,model['faces'])
            if not bore:continue
            faces_owned=set(bore.get('group_faces',[bore['face']]))
            if faces_owned & (drill_faces|turned|set(fallback_holes)):continue
            diameter=2*float(bore['radius_mm'])
            depth=abs(float(bore['axial_range_mm'][1])-float(bore['axial_range_mm'][0]))
            declared_tool=exact_drill(tools.values(),diameter)
            setups=[s for s in data['setups'] if abs(float(np.dot(s['direction'],bore['axis'])))>.995]
            if not setups or depth<=0:continue
            if not declared_tool and rates.get('catalogue_only'):continue
            if not declared_tool:
                # The matching diameter is an assumed planning tool; it is
                # never represented as a checked or stocked cutter.
                assumed_name=f'DRILL{diameter:g}_ASSUMED'
                tools.setdefault(assumed_name,{'name':assumed_name,'kind':'drill','diameter':diameter})
                declared_tool=tools[assumed_name]
            surface_volume=min(math.pi*(diameter/2)**2*depth,
                               sum(float(f['area_mm2'])*float(f['radius_mm'])/2 for f in model['faces'] if f['face'] in faces_owned))
            fallback_holes[bore['face']]={'face':bore['face'],'diameter_mm':diameter,'depth_mm':depth,
                                          'tool':declared_tool['name'],'setup':setups[0]['id'],
                                          'group_faces':sorted(faces_owned),'volume_mm3':surface_volume,
                                          'tool_assumed':not any(t.get('name')==declared_tool['name'] for t in check.get('process_tools',check['input']['cutters']))}
            drill_volume+=surface_volume
        # A stale design coordinate cannot veto a unique, otherwise unowned
        # STEP bore.  Infer directly from geometry only when exactly one hole
        # association is unresolved and exactly one cylinder group remains.
        independent_unmatched=sum(i.get('kind')=='design_hole_unmatched' for i in data.get('not_checked',[]))
        independent_candidates={}
        if independent_unmatched==1 and not rates.get('catalogue_only'):
            excluded=drill_faces|turned|{f for h in fallback_holes.values() for f in h['group_faces']}
            for f in model['faces']:
                if f.get('type')!='Cylinder' or not f.get('internal') or f['face'] in excluded:continue
                axis=np.asarray(f['axis'],float);origin=np.asarray(f['axis_origin_mm'],float)
                mouth=origin+axis*float(f['axial_range_mm'][1])
                synthetic={'type':'hole','position':mouth.tolist(),'direction':(-axis).tolist(),
                           'diameter_mm':2*float(f['radius_mm'])}
                bore=feature_cylinder(synthetic,model['faces'])
                if not bore:continue
                owned=set(bore.get('group_faces',[bore['face']]))
                if owned & excluded:continue
                independent_candidates[tuple(sorted(owned))]=bore
            if len(independent_candidates)==1:
                bore=next(iter(independent_candidates.values()))
                diameter=2*float(bore['radius_mm']);depth=abs(float(np.diff(bore['axial_range_mm'])[0]))
                setups=[s for s in data['setups'] if abs(float(np.dot(s['direction'],bore['axis'])))>.995]
                if setups and depth>0:
                    faces_owned=set(bore.get('group_faces',[bore['face']]))
                    tool_name=f'DRILL{diameter:g}_ASSUMED'
                    tools.setdefault(tool_name,{'name':tool_name,'kind':'drill','diameter':diameter})
                    surface_volume=min(math.pi*(diameter/2)**2*depth,
                                       sum(float(x['area_mm2'])*float(x['radius_mm'])/2 for x in model['faces'] if x['face'] in faces_owned))
                    fallback_holes[bore['face']]={'face':bore['face'],'diameter_mm':diameter,'depth_mm':depth,
                        'tool':tool_name,'setup':setups[0]['id'],'group_faces':sorted(faces_owned),
                        'volume_mm3':surface_volume,'tool_assumed':True,'independent':True}
                    drill_volume+=surface_volume
        removed=max(0,stock['volume_mm3']-model['volume_mm3']-check['remaining_material']['volume_mm3']);turn_volume=min(removed,stock['turning_removed_volume_mm3']+stock['boring_removed_volume_mm3'])
        drill_volume=min(drill_volume,max(0,removed-turn_volume));mill_volume=max(0,removed-turn_volume-drill_volume)
        groove_volumes=[math.pi*abs(g['entry_radius_mm']**2-g['floor_radius_mm']**2)*g['width_mm']
                        for g in data.get('annular_groove_reviews', [])]
        groove_budget=min(mill_volume,sum(groove_volumes))
        mill_volume-=groove_budget
        fallback_faces={face for hole in fallback_holes.values() for face in hole['group_faces']}
        effective=[]
        for r in data['regions']:
            area=sum(a for f,a in r.get('face_areas_mm2',{str(f):r['finished_area_mm2']/len(r['faces']) for f in r['faces']}).items() if int(f) not in turned and int(f) not in tooth_faces and int(f) not in fallback_faces and int(f) not in groove_faces)
            if area>.001:effective.append((r,area))
        milling=[(r,a) for r,a in effective if tools[r['cutter']].get('kind','endmill')=='endmill']
        finish_area=sum(a for r,a in milling);rest=min(mill_volume,finish_area*rates['roughing']['rest_skin_mm']);bulk=max(0,mill_volume-rest)
        unestimated_bulk=bulk if tooth_faces else 0.
        rough=rates['roughing'];rpm=min(rough['rpm_cap'],1000*rough['vc_m_min']/(math.pi*10));feed=rpm*rough['teeth']*rough['fz_mm'];mrr=feed*rough['ap_mm']*rough['ae_mm']
        used=set();rough_setups=sorted(set(r['setup'] for r,a in milling));bulk_minutes=bulk/mrr
        if rates.get('catalogue_only'):
            for sid in ([] if tooth_faces else rough_setups):
                rows=[(r,a) for r,a in milling if r['setup']==sid]
                rough_tool=max((tools[r['cutter']] for r,a in rows),key=lambda tool:tool['diameter'])
                share=sum(a for r,a in rows)/max(finish_area,1e-12)
                basis=mill_time(bulk*share,0,rough_tool['diameter'],rates,rough_tool)
                cut=basis['rough_min'];clamp=clamp_time(sid);used.add(sid)
                add('roughing','Bulk rough '+sid,cut*1.15+clamp+rates['tool_change_min'],'machine',sid,
                    rough_tool['name'],[r['id'] for r,a in rows],basis=dict(basis,clamp_min=clamp),
                    note='Assumed bulk allocation to the largest catalogue cutter checked in this setup.')
        for sid in ([] if tooth_faces or rates.get('catalogue_only') else rough_setups):
            rows=[(r,a) for r,a in milling if r['setup']==sid];share=sum(a for r,a in rows)/max(finish_area,1e-12);clamp=clamp_time(sid);minutes=bulk_minutes*share*1.15+clamp+rates['tool_change_min'];used.add(sid)
            op=add('roughing','Bulk rough '+sid,minutes,'machine',sid,'D10',[r['id'] for r,a in rows],basis={'allocated_removed_volume_mm3':bulk*share,'mrr_mm3_min':mrr,'rpm':rpm,'feed_mm_min':feed,'ap_mm':rough['ap_mm'],'ae_mm':rough['ae_mm'],'cutting_min':bulk_minutes*share,'clamp_min':clamp},note='Assumed adaptive roughing allocation. Small tools receive only the finishing/rest skin, never a share of the entire blank.')
            hotspots.append({'region':'bulk stock','setup':sid,'cutter':'D10','minutes':interval(bulk_minutes*share,rates),'operation':op['id'],'region_ids':op['regions'],'small_cutter':False})
        for r,area in effective:
            tool=tools[r['cutter']];kind=tool.get('kind','endmill');sid=r['setup'];clamp=0 if sid in used else clamp_time(sid);used.add(sid);basis={};note=''
            if kind=='tap_pending':
                add('threads','Confirm tap and core drill: '+r['cutter'],rates['threads']['min_per_hole'],'machine',sid,r['cutter'],[r['id']],r['depth_mm'],note='Periodic bore details calculated. Thread designation, gauge, drill breakthrough and tap reach from drawing; excluded until specified.',included=False,source='from drawing');continue
            if kind=='drill':
                holes=[d for d in check['selected_drilling'] if d['face'] in r['faces'] and d['face'] not in turned];rpm,feed=drill_feed(tool['diameter'],rates,tool);cut=sum(d['total_tip_depth_mm'] for d in holes)/max(feed,1)*rates['drilling']['peck_factor']+len(holes)*rates['drilling']['position_min_per_hole'];basis={'holes':len(holes),'feed_mm_min':feed,'cutting_min':cut};title='Drill / ream '+r['cutter'];kind='drilling';note='Cylinder and entry calculated. Geometry-sized hole; drill/ream availability, tolerance and any tap callout require drawing/shop confirmation.'
            elif kind=='countersink':cut=len(r['faces'])*rates['drilling']['countersink_min_per_face'];title='Chamfer hole entries';basis={'faces':r['faces'],'cutting_min':cut};note='Conical entry geometry calculated; countersink angle and depth must match drawing.'
            else:
                volume=rest*area/max(finish_area,1e-12);basis=mill_time(volume,area,tool['diameter'],rates,tool);cut=basis['rough_min']+basis['finish_min'];basis.update({'allocated_removed_volume_mm3':volume,'finished_area_mm2':area});title='Finish '+sid+' / '+r['cutter'];kind='milling';note='Milling ownership calculated. R1 feet use the named D4/R1 bull-nose where true contact-pose clearance passed.'
            basis.update({'clamp_min':clamp,'tool_change_min':rates['tool_change_min'],'rapid_min':cut*.15});op=add(kind,title,cut*1.15+clamp+rates['tool_change_min'],'machine',sid,r['cutter'],[r['id']],r['depth_mm'],basis,note,source='calculated')
            if basis.get('unestimated'):
                op.update(minutes=None,conditional_minutes=None,time_source='unestimated',included=False)
            if tool.get('catalogue_id'):
                op['basis'].update(needed_stickout_mm=r.get('needed_stickout_mm'),needs_slim_nut=r.get('needs_slim_nut',False),collet_size=r.get('collet_size') or tool.get('collet_size'),
                                   maximum_stickout_mm=tool.get('stickout'),
                                   holding_source='catalogue dimensions; installation assumptions in machine profile')
            hotspots.append({'region':r['id'],'setup':sid,'cutter':r['cutter'],'minutes':interval(cut,rates),'operation':op['id'],'small_cutter':kind=='milling' and tool['diameter']<4})
        explicit_threads = []
        credited_fallback_faces=set()
        independent_credit_available=any(h.get('independent') for h in fallback_holes.values())
        for feature in model.get('design_features', []):
            kind = str(feature.get('type', feature.get('kind', ''))).lower()
            if kind not in ('solid.hole', 'solid.thread', 'hole', 'thread'):
                continue
            axis = feature.get('axis') or feature.get('direction') or [0, 0, 1]
            radial = abs(float(axis[2])) < .5
            depth = feature.get('depth_mm', feature.get('depth'))
            if depth is not None:
                try:depth = design_number(depth)
                except (ValueError,SyntaxError,TypeError,ZeroDivisionError):depth = None
            bore=(thread_bore(feature,model.get('design_features',[]),model['faces'])
                  if 'thread' in kind else feature_cylinder(feature,model['faces']))
            face_set = set(feature.get('faces', feature.get('face_ids', [])))
            suffix = ' with 4th-axis indexing or live tools' if radial else ''
            if 'thread' in kind:
                size = feature.get('size') or feature.get('designation') or feature.get('m')
                explicit_threads.append(feature)
                if size and bore and depth is not None:
                    hole_type=feature.get('hole_type') or ('through' if feature.get('through') is True else 'blind' if feature.get('through') is False else None)
                    chosen_thread=choose('tap',thread=size,depth=depth,hole_type=hole_type) if hole_type else None
                    if not chosen_thread:chosen_thread=choose('thread_mill',thread=size,depth=depth)
                    if not chosen_thread and bore:chosen_thread=choose('thread_turning',thread=size,depth=depth,bore=2*bore['radius_mm'],internal=True)
                    add('threading', f'Thread {size}, depth {depth:g} mm' + suffix,
                        rates['threads']['min_per_hole'], 'machine',
                        tool=chosen_thread or (None if catalogue else f'TAP_{size}'), depth=depth, source='from design',
                        basis={'thread':size,'tool_to_be_chosen':not bool(chosen_thread)},
                        note='Internal STEP bore and design depth matched; tapping feed and tooling assumed.')
                else:
                    row=add('threading', f'Thread {size or "designation unresolved"}, process to confirm' + suffix,
                            0, 'machine', included=False, source='from design',
                            note='Thread bore, depth or designation is unresolved; no tool, process or time credited.')
                    row['minutes']=None;row['conditional_minutes']=None;row['time_source']='unestimated'
            else:
                diameter = feature.get('diameter_mm', feature.get('diameter'))
                if bore and bore['face'] in credited_fallback_faces:
                    continue
                # The matched bore may already be made by the checked drill,
                # a finishing region, or the verified turning allocation.
                # Annotate that operation instead of charging a second drill.
                owners=[]
                if bore:
                    for op in ops:
                        if not op['included'] or op['type'] not in ('drilling','milling','turning'):continue
                        region_owned=(bore['face'] not in turned and bore['face'] not in fallback_faces and
                                      any(bore['face'] in next((r['faces'] for r in data['regions'] if r['id']==rid), []) for rid in op['regions']))
                        if region_owned or (op['type']=='turning' and bore['face'] in turned):owners.append(op)
                owners.sort(key=lambda op:('drilling','milling','turning').index(op['type']))
                if owners:
                    owner=owners[0]
                    owner['source']='calculated geometry; dimensions from design'
                    owner['basis'].setdefault('design_holes',[]).append({'id':feature.get('id'),'bore_face':bore['face'],'diameter_mm':diameter,'depth_mm':depth})
                    continue
                if bore and bore['face'] in fallback_holes:
                    hole=fallback_holes.pop(bore['face']);tool=tools[hole['tool']]
                    credited_fallback_faces.update(hole['group_faces'])
                    rpm=min(rates['drilling']['rpm_cap'],1000*rates['drilling']['vc_m_min']/(math.pi*hole['diameter_mm']))
                    feed=rpm*rates['drilling']['feed_mm_rev']
                    cut=hole['depth_mm']/max(feed,1)*rates['drilling']['peck_factor']+rates['drilling']['position_min_per_hole']
                    clamp=0 if hole['setup'] in used else clamp_time(hole['setup']);used.add(hole['setup'])
                    add('drilling',f"Drill {hole['diameter_mm']:g} mm",cut*1.15+clamp+rates['tool_change_min'],
                        'machine',setup=hole['setup'],tool=tool['name'],depth=hole['depth_mm'],
                        regions=[r['id'] for r in data['regions'] if set(r['faces']) & set(hole['group_faces'])],
                        basis={'bore_faces':hole['group_faces'],'holes':1,'allocated_removed_volume_mm3':hole['volume_mm3'],
                               'feed_mm_min':feed,'cutting_min':cut},source='STEP geometry',
                        note=('STEP cylinder diameter and axial depth used; matching drill assumed, shop availability unverified.'
                              if hole['tool_assumed'] else 'STEP cylinder diameter and axial depth used; cutting data assumed.'))
                    continue
                if bore is None and independent_credit_available:
                    independent_credit_available=False
                    continue
                row=add('drilling','Design hole, checked process unresolved' + suffix,0,
                        'machine',included=False,source='from design',
                        note='No unique STEP bore owned by a checked operation; no additional drill or time credited.')
                row['minutes']=None;row['conditional_minutes']=None;row['time_source']='unestimated'
        for hole in list(fallback_holes.values()):
            if not hole.get('independent'):continue
            rpm=min(rates['drilling']['rpm_cap'],1000*rates['drilling']['vc_m_min']/(math.pi*hole['diameter_mm']))
            feed=rpm*rates['drilling']['feed_mm_rev']
            cut=hole['depth_mm']/max(feed,1)*rates['drilling']['peck_factor']+rates['drilling']['position_min_per_hole']
            clamp=0 if hole['setup'] in used else clamp_time(hole['setup']);used.add(hole['setup'])
            add('drilling',f"Drill {hole['diameter_mm']:g} mm",cut*1.15+clamp+rates['tool_change_min'],
                'machine',setup=hole['setup'],tool=hole['tool'],depth=hole['depth_mm'],
                regions=[r['id'] for r in data['regions'] if set(r['faces']) & set(hole['group_faces'])],
                basis={'bore_faces':hole['group_faces'],'holes':1,'allocated_removed_volume_mm3':hole['volume_mm3'],
                       'feed_mm_min':feed,'cutting_min':cut},source='STEP geometry',
                note='Unique unowned STEP cylinder; design association unverified. Matching drill assumed; shop availability unverified.')
        if catalogue:
            for feature in model.get('design_features',[]):
                feature_type=str(feature.get('type',feature.get('kind',''))).lower()
                if 'ream' not in feature_type and str(feature.get('tolerance',feature.get('fit',''))).upper()!='H7':continue
                bore=feature_cylinder(feature,model['faces'])
                if not bore:continue
                diameter=2*bore['radius_mm'];depth=abs(float(np.diff(bore['axial_range_mm'])[0]))
                chosen_reamer=choose('reamer',diameter=diameter,depth=depth)
                selected_record=tools.get(chosen_reamer,{})
                rpm,feed=drill_feed(diameter,rates,selected_record)
                minutes=depth/max(feed,1)+rates['drilling']['position_min_per_hole']
                add('reaming',f'Ream D{diameter:g} H7',minutes,'machine',tool=chosen_reamer,depth=depth,
                    basis={'diameter_mm':diameter,'fit':'H7','tool_to_be_chosen':not bool(chosen_reamer),
                           'rpm':rpm,'feed_mm_min':feed,'cutting_source':selected_record.get('cutting_source') or 'default_rates.json (assumed)'},
                    note='Drawing fit; cutting data assumed. Confirm allowance before reaming.')
        if not explicit_threads:
            add('threads','Thread callouts / gauges',0,included=False,note='No thread intent is inferred from hole diameters. Drawing required for count, pitch, class and depth.')
        # Tooth flanks and roots are intentionally outside the checked milling
        # estimate once positive periodic design geometry has qualified them.
        # Keep one visible ownership row with null time; ordinary bores,
        # shoulders and non-tooth grooves continue through the normal route.
        gear_review=check.get('gear_cutting_review') or data.get('gear_cutting_review')
        if data.get('gear_scope'):
            add('gear_cutting','Gear cutting',0,included=False,
                source='periodic STEP tooth geometry',
                note='Tooth flanks and roots excluded from milling issues and totals; gear method, tooling and cycle time are unverified.')
            ops[-1]['minutes']=None;ops[-1]['conditional_minutes']=None;ops[-1]['time_source']='unestimated'
            ops[-1]['required']=True;ops[-1]['unestimated']=True
        for proof in data.get('turning_residual_proofs', []):
            row=add('od_grooving','External annular groove',0,'machine',
                    'T1' if round_stock else None,proof['tool'],included=False,
                    source='STEP surface and residual clearance proof',
                    note='Catalogue groove tool; confirm shoulder radius, holder, setup and cycle time.' if catalogue else 'Assumed radial OD blade; confirm dimensions and cycle time.')
            row['minutes']=None;row['conditional_minutes']=None
            row['time_source']='unestimated';row['required']=True;row['unestimated']=True
            row['basis']=proof
            tool_ids.add(proof['tool'])
            if round_stock and 'T1' not in setup_ids:setup_ids.append('T1')
        for groove,geometric_volume in zip(data.get('annular_groove_reviews', []),groove_volumes):
            internal = bool(groove.get('internal'))
            width = float(groove['width_mm']); depth = float(groove['depth_mm'])
            tool = groove.get('tool') or ('INTERNAL_GROOVE_W_MATCH' if internal else 'EXTERNAL_GROOVE_W_MATCH')
            if tool not in tools:
                tools[tool]={'name':tool,'kind':'grooving','width_mm':width,'source':'assumed matching grooving insert'}
            allocated=groove_budget*geometric_volume/max(sum(groove_volumes),1e-12)
            finish_area=2*math.pi*groove['floor_radius_mm']*width
            mrr=(rates['turning']['bore_mrr_mm3_min'] if internal else rates['turning']['rough_mrr_mm3_min'])
            finish_rate=rates['turning']['finish_area_mm2_min']
            cutting=allocated/mrr+finish_area/finish_rate
            setup='T1'
            clamp=0 if round_stock else rates['clamp_min_per_setup']
            if setup:used.add(setup)
            basis=dict(groove,geometric_volume_mm3=geometric_volume,
                       allocated_removed_volume_mm3=allocated,
                       cutting_min=cutting,mrr_mm3_min=mrr,finish_area_mm2=finish_area,
                       finish_area_mm2_min=finish_rate,clamp_min=clamp,
                       tool_change_min=rates['tool_change_min'])
            row = add('id_grooving' if internal else 'od_grooving',
                      ('Internal' if internal else 'External') + f' grooving {width:g} mm wide x {depth:g} mm deep',
                      cutting*1.15+clamp+rates['tool_change_min'], 'machine', setup, tool,
                      [r['id'] for r in data['regions'] if groove['face_id'] in r['faces']],
                      depth, basis=basis,
                      source='STEP geometry; assumed grooving rate',
                      note=('Measured full-ring relief; insert width, reach, engagement and cutting data require shop confirmation.'))
        if catalogue:
            for operation in ops:
                name=operation.get('tool');named=tools.get(name,{})
                kind=operation['type'];basis=operation['basis']
                if name and not named.get('catalogue_id'):
                    selected=None
                    if kind=='turning':
                        selected=choose('turning_insert')
                        holder=choose('turning_holder')
                        if not holder:selected=None
                        if basis.get('bore_volume_mm3'):
                            bore_data=check.get('internal_turning',{})
                            minimum=2*bore_data.get('minimum_bore_radius_mm',0)
                            reach=float(np.ptp(bore_data.get('profile_z_mm',[0,0])))
                            bar=choose('boring_bar',bore=minimum,depth=reach)
                            basis['boring_tool']=bar or 'tool to be chosen'
                            if not bar:basis['tool_to_be_chosen']=True
                        basis['turning_holder']=holder
                    elif kind in ('id_grooving','od_grooving'):
                        internal=kind=='id_grooving';width=basis.get('width_mm') or basis.get('insert_width_mm') or basis.get('tool_width_mm')
                        reach=basis.get('reach_mm') or basis.get('depth_mm') or basis.get('radial_reach_mm') or operation.get('depth_mm')
                        minimum=basis.get('minimum_entry_aperture_mm') if internal else None
                        if width is not None and reach is not None:
                            selected=choose('grooving',width=width,depth=reach,bore=minimum,internal=internal)
                    elif kind=='threading':
                        selected=choose('thread_turning',thread=basis.get('thread'),depth=operation.get('depth_mm'),internal=True)
                    operation['tool']=selected
                    if not selected:
                        basis['tool_to_be_chosen']=True
                        operation['note']='tool to be chosen'
                        # Keep the existing assumed process budget, even when
                        # inventory cannot establish the exact turning tool.
                        operation['time_source']='assumed'
                if operation.get('tool'):
                    operation['catalogue_id']=tools[operation['tool']].get('catalogue_id')
                    operation['title'] += ' / '+operation['tool']
                if kind in ('roughing','milling','drilling') and operation.get('tool'):
                    owned=[r for r in data['regions'] if r['id'] in operation['regions'] and r['cutter']==operation['tool']]
                    needed=[r.get('needed_stickout_mm') for r in owned if r.get('needed_stickout_mm') is not None]
                    if needed:
                        basis['needed_stickout_mm']=max(needed)
                        basis['maximum_stickout_mm']=tools[operation['tool']].get('stickout')
                        basis['collet_size']=catalogue['machine']['collet_size']
                        basis['needs_slim_nut']=any(r.get('needs_slim_nut') for r in owned)
                        operation['title']+=f", stickout {max(needed):g} mm"
                        if basis['needs_slim_nut']:
                            operation['note']='needs the slim nut D28; matching slim chuck assembly required'
            tool_ids={o['tool'] for o in ops if o['included'] and o.get('tool')}
        from ..checker.engraving import engraving_operations
        for engraving in engraving_operations(data.get('engravings',[]),rates):
            row=add('engraving','Engraving',engraving['cutting_min'],'machine',engraving['setup'],engraving['tool'],
                    depth=engraving['depth_mm'],basis=engraving,
                    note='Assumed engraving feed and passes; confirm the engraving cutter or laser process.')
            row['side_up']=engraving['side_up']
        tooth_area=sum(f['area_mm2'] for f in model['faces'] if f['face'] in tooth_faces)
        add('deburring','Deburr and clean',rates['deburr']['fixed_min']+max(0,model['area_mm2']-tooth_area)/1000*rates['deburr']['min_per_1000_mm2'])
        masks=[{'face':f['face'],'reason':'Confirm fitted-bore mask from drawing'} for f in model['faces'] if f['type']=='Cylinder' and f.get('internal')][:3]
        add('coating','Coating and masking',rates['coating']['mask_min']+rates['coating']['process_min'],included=False,basis={'candidate_masks':masks,'before_coating_external':'final diameter - 2*growth','before_coating_internal':'final diameter + 2*growth','growth_mm':None,'conditional_fixed_EUR':rates['coating']['fixed_EUR']},note='Finish, masks and coating growth missing from drawing; excluded from base estimate.')
        dimensions=np.diff(np.array(model['bbox_mm']),axis=0)[0].tolist();points=[{'dimension':'Overall X/Y/Z','nominal_mm':dimensions,'instrument':'Caliper / height gauge','tolerance':None}]
        points += [{'dimension':f"Bore face {f['face']}",'nominal_mm':2*f['radius_mm'],'instrument':'Bore gauge / CMM','tolerance':None} for f in model['faces'] if f['type']=='Cylinder' and f.get('internal')][:3]
        add('inspection','Inspect and record',rates['inspection']['base_min']+len(points)*rates['inspection']['min_per_point'],'inspection',basis={'points':points},note='Nominal dimensions calculated; datums, tolerances and acceptance limits from drawing are missing.')
        nominal=sum(o['minutes']['nominal'] for o in ops if o['included'] and o['minutes'] is not None);material=stock['volume_mm3']*rates['density_kg_mm3']*rates['material_EUR_kg'];process=sum(o['minutes']['nominal']/60*rates['hourly_EUR'][o['rate_class']] for o in ops if o['included'] and o['minutes'] is not None)
        estimate={'scope':'ONE part, full preparation once','source':'assumed','minutes':interval(nominal,rates),'operation_count':sum(o['included'] for o in ops),'route_row_count':len(ops),'setup_count':len(setup_ids),'setup_ids':setup_ids,'tool_count':len(tool_ids),'tools':sorted(tool_ids),'hotspots':sorted(hotspots,key=lambda x:x['minutes']['nominal'],reverse=True),'owner_cost':{'visibility':'project_owner_only','currency':rates['currency'],'source':'assumed','material':interval(material,rates),'process':interval(process,rates),'total':interval(material+process,rates)},'turning_removed_volume_mm3':turn_volume,'drilling_removed_volume_mm3':drill_volume,'milling_removed_volume_mm3':mill_volume,'rough_bulk_volume_mm3':bulk,'rest_skin_volume_mm3':rest,'robust_residual_mm3':check['remaining_material']['volume_mm3'],'uncertainty':'Assumed 6061 planning envelope 0.7–1.7 × nominal, not measured cycle time. Engagement, fixturing, drawing requirements and finish can move the result outside it.','completion':'Drawing, fixture, threading and coating decisions remain open. Geometry warnings are shown separately.'}
        estimate['uncertainty']=estimate['uncertainty'].replace('6061',str(rates['material']))
        if tooth_faces:
            estimate['milling_removed_volume_mm3']=rest
            estimate['rough_bulk_volume_mm3']=0.
            estimate['unestimated_bulk_volume_mm3']=unestimated_bulk
            estimate['estimated_operations_scope']='Includes only non-tooth finished surfaces and listed handling; bulk stock separation allocated with gear cutting is unestimated.'
        estimate['indexing_assumption']='Setups count spindle orientations/chuckings. Radial orientations share one assumed index fixture: 3 min initial clamp plus 0.4 min each angle. Fixtures unverified.'
        estimate['operation_hotspots']=[{'operation':o['id'],'region':o['title'],'setup':o['setup'] or 'bench','cutter':o['tool'] or 'handling','minutes':o['minutes'],'small_cutter':False} for o in sorted((o for o in ops if o['included']),key=lambda o:(o.get('minutes') or {}).get('nominal',0),reverse=True)]
        staged=[]
        for op in ops:
            kind=op['type'];basis=op.get('basis') or {}
            if op.get('included') and kind in ('turning','milling') and op.get('minutes') and basis.get('cutting_min'):
                cut=float(basis['cutting_min'])
                if kind=='turning':
                    allowance=rates['turning']['radial_stock_left_mm']
                    area=float(basis.get('finish_area_mm2') or 0)
                    total_volume=sum(float(basis.get(k) or 0) for k in ('outside_volume_mm3','bore_volume_mm3'))
                    finish_volume=min(total_volume,area*allowance)
                    area_cut=min(cut,area/rates['turning']['finish_area_mm2_min'])
                    finish_cut=area_cut+(cut-area_cut)*finish_volume/max(total_volume,1e-12)
                else:
                    allowance=rates['roughing']['rest_skin_mm']
                    area=float(basis.get('finished_area_mm2') or 0)
                    total_volume=float(basis.get('allocated_removed_volume_mm3') or 0)
                    finish_volume=min(total_volume,area*allowance)
                    finish_cut=float(basis.get('finish_min') or 0)+float(basis.get('rough_min') or 0)*finish_volume/max(total_volume,1e-12)
                finish_cut=min(cut,finish_cut)
                if kind=='turning' and area<=0 and total_volume>0:
                    op['stage']='rough';op['tool_piece']='rough'
                    staged.append(op);continue
                if kind=='turning' and finish_cut>=cut and area>0:
                    op['stage']='finish';op['tool_piece']='finish'
                    op['allowance_mm']=allowance
                    op['allowance_source']='active material rates (turning.radial_stock_left_mm); default_rates.json assumption'
                    staged.append(op);continue
                if 0<finish_cut<cut:
                    rough=copy.deepcopy(op);finish=copy.deepcopy(op)
                    rough['id']+='R';finish['id']+='F'
                    rough['stage']='rough';finish['stage']='finish'
                    rough['tool_piece']='rough';finish['tool_piece']='finish'
                    rough['type']='roughing' if kind=='milling' else 'turning_rough'
                    finish['type']='milling' if kind=='milling' else 'turning_finish'
                    rough['basis']=dict(basis,cutting_min=cut-finish_cut,finish_area_mm2=0,
                        finished_area_mm2=0,finish_min=0,rough_min=cut-finish_cut,
                        allocated_removed_volume_mm3=max(0,total_volume-finish_volume))
                    finish['basis']=dict(basis,cutting_min=finish_cut,rough_min=0,
                        allocated_removed_volume_mm3=finish_volume)
                    if kind=='turning':
                        fraction_volume=finish_volume/max(total_volume,1e-12)
                        for key in ('outside_volume_mm3','bore_volume_mm3'):
                            rough['basis'][key]=float(basis.get(key) or 0)*(1-fraction_volume)
                            finish['basis'][key]=float(basis.get(key) or 0)*fraction_volume
                    fraction=finish_cut/cut
                    for field in ('minutes','conditional_minutes'):
                        if op.get(field):
                            rough[field]={key:value*(1-fraction) for key,value in op[field].items()}
                            finish[field]={key:value*fraction for key,value in op[field].items()}
                    finish['allowance_mm']=allowance
                    finish['allowance_source']=('active material rates (turning.radial_stock_left_mm); default_rates.json assumption' if kind=='turning' else 'active material rates (roughing.rest_skin_mm); default_rates.json assumption')
                    staged.extend((rough,finish));continue
            op['stage']=op.get('stage') or ('rough' if kind=='roughing' else ('finish' if kind=='milling' else 'other'))
            if op['stage'] in ('rough','finish'):op['tool_piece']=op['stage']
            if op['stage']=='finish':
                op['allowance_mm']=rates['roughing']['rest_skin_mm']
                op['allowance_source']='active material rates (roughing.rest_skin_mm); default_rates.json assumption'
            staged.append(op)
        for sequence,op in enumerate(staged,1):op['sequence']=sequence
        estimate['operation_count']=sum(o['included'] for o in staged)
        estimate['route_row_count']=len(staged)
        estimate['operation_hotspots']=[{'operation':o['id'],'region':o['title'],
            'setup':o['setup'] or 'bench','cutter':o['tool'] or 'handling',
            'minutes':o['minutes'],'small_cutter':False}
            for o in sorted((o for o in staged if o['included']),
                            key=lambda o:(o.get('minutes') or {}).get('nominal',0),reverse=True)]
        variant={'id':stock['id'],'stock':stock,'estimate':estimate,'route':staged,'selected':False};variants.append(variant);allroutes[stock['id']]=staged
    # A predominantly coaxial part belongs on a lathe first. Cost comparison
    # alone can otherwise choose box milling for short shafts and carriers.
    predominantly_round=(check.get('turning',{}).get('coaxial_surface_fraction',0)>=.6 or bool(groove_faces))
    round_variants=[v for v in variants if v['id']=='round_turn_mill']
    chosen=(round_variants[0] if predominantly_round and round_variants else
            min(variants,key=lambda v:v['estimate']['minutes']['nominal']))
    chosen['selected']=True
    data['stock_variants']=variants;data['selected_stock_variant']=chosen['id'];data['stock']=dict(chosen['stock'],mass_kg=chosen['stock']['volume_mm3']*rates['density_kg_mm3']);data['estimate']=chosen['estimate'];data['route']=allroutes[chosen['id']]
    data['process_tools']=[tool for tool in tools.values() if not rates.get('catalogue_only') or tool.get('catalogue_id')]
    data['stock_choice']=('Predominantly coaxial geometry selects the turning route; full one-part time includes all setup handling.'
                          if predominantly_round and round_variants else
                          'Lower nominal total for ONE part, including all operations and setup handling; ranges overlap, shop confirmation required.')
    # A geometric refusal or an unverified alternate process leaves work out of
    # every stock route. Keep measured subtotals, never label them full totals.
    unresolved=[i for i in data.get('issues',[]) if i.get('severity') in ('refuse','blocked','owner_restriction') or i.get('process_review') or i.get('process_unresolved')]
    unestimated=any(o.get('time_source')=='unestimated' and o.get('type')!='gear_cutting' for o in chosen['route'])
    gear_unestimated=bool(data.get('gear_cutting_review') or check.get('gear_cutting_review'))
    if gear_unestimated:
        data['estimate']['without_teeth']=True
        for variant in variants:variant['estimate']['without_teeth']=True
    data['route_complete']=not bool(unresolved or unestimated or gear_unestimated)
    if unresolved or unestimated or gear_unestimated:
        reason=('Gear tooth cutting needs an unverified alternative process; no cycle time or tooling has been established.'
                if gear_unestimated and not unresolved and not unestimated else
                'Gear tooth cutting needs an unverified alternative process; no cycle time or tooling has been established.'
                if unresolved and all(i.get('process_review') for i in unresolved) else
                'Declared hole or thread lacks verified geometry, depth or process; its time is unestimated.'
                if unestimated or any(i.get('process_unresolved') for i in unresolved) else
                'Numbered geometry is not cleared by the checked tooling; the missing operation or design change has no estimate.')
        for variant in variants:
            estimate=variant['estimate'];owner=estimate['owner_cost']
            estimate['route_complete']=False
            estimate['estimated_operations_minutes']=estimate['minutes']
            estimate['estimated_operations_cost']=owner['total']
            estimate['estimated_cost_scope']='Stock material and included operations only; missing process excluded.'
            estimate['minutes']=None;owner['process']=None;owner['total']=None
            estimate['scope']='ONE part, included operations only; without teeth' if gear_unestimated else 'ONE part, included operations only; route incomplete'
            estimate['completion']=reason
            estimate['uncertainty']=reason+' '+estimate['uncertainty']
        data['stock_choice']='Stock option selected by the estimated included operations; complete-route comparison unavailable.'
    else:
        for variant in variants:
            variant['estimate']['route_complete']=True
    data['material'].update({'density_kg_mm3':rates['density_kg_mm3'],'finished_mass_kg':model['volume_mm3']*rates['density_kg_mm3'],'stock_to_finished_mass_ratio':chosen['stock']['volume_mm3']/model['volume_mm3'],'removed_fraction':1-model['volume_mm3']/chosen['stock']['volume_mm3']})
    data['drawing']['required_fields']=['datums and tolerances','thread callouts','coating and masking','fitted surfaces','inspection acceptance']
    if any('thread' in str(f.get('type',f.get('kind',''))).lower() for f in model.get('design_features',[])):
        data['drawing']['required_fields'].remove('thread callouts')
    for r in data['regions']:
        related=[o for o in data['route'] if r['id'] in o['regions']];r['route_operations']=[o['id'] for o in related];r['minutes']=interval(sum(o['minutes']['nominal']/max(1,len(o['regions'])) for o in related if o.get('minutes') is not None),rates)
    return data
