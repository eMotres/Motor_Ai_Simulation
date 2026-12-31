"""Manufacturing screening policy, independent of the CAD provider."""
import hashlib
import json
import time
from dataclasses import asdict
from pathlib import Path
import numpy as np
from scipy import ndimage as ndi
from .kernel import (basis,candidate_directions,default_cutters,raster_triangles,
                     cutter_envelope,incremental_envelope,surface_samples,minimum_cover,fitting_pitch)
from .volume import remaining_material,thin_sections


def turning_assessment(model):
    cylinders=[f for f in model['faces'] if f['type']=='Cylinder']
    if not cylinders:return {'body_of_revolution':False,'suggestion':None}
    principal=max(cylinders,key=lambda f:f['area_mm2'])
    axis=np.array(principal['axis']);center=np.array(principal['axis_origin_mm'])
    compatible=[]
    for f in model['faces']:
        if f['type']=='Plane':ok=abs(np.dot(f['normal'],axis))>1-1e-6
        elif f['type'] in ('Cylinder','Cone','Toroid'):
            delta=np.array(f['axis_origin_mm'])-center
            ok=abs(np.dot(f['axis'],axis))>1-1e-6 and np.linalg.norm(np.cross(delta,axis))<1e-5
        else:ok=False
        compatible.append(ok)
    share=sum(f['area_mm2'] for f,ok in zip(model['faces'],compatible) if ok)/model['area_mm2']
    return {'body_of_revolution':all(compatible),'axis':axis.tolist(),'axis_origin_mm':center.tolist(),
            'coaxial_surface_fraction':share,
            'suggestion':'Turn coaxial diameters, bores and shoulders first; groove with a width-matched grooving tool, then mill interrupted details.' if share>.4 else None,
            'verified':False,'limitation':'Lathe tool/holder approach and workholding are not simulated; turning is not credited to the milling verdict.'}


def exact_cylinder_fit(model,grid,tool,ps,fs,stock_allowance):
    """Restore continuous centre positions for an exact-diameter cylindrical bore.

    A grid-centred cutter cannot fit an exactly matching bore whose axis lies
    between grid points. The B-rep full-cylinder identity supplies that position;
    the approach, shank and holder still undergo sampled clearance checks.
    """
    fitted=np.zeros(len(ps),bool);ids=[];d=grid.frame[2]
    if tool.corner_radius!=0:return fitted,ids
    for f in model['faces']:
        if f['type']!='Cylinder' or not f.get('internal') or f.get('u_span_rad',0)<2*np.pi-1e-5:continue
        radius=f['radius_mm']
        if abs(2*radius-tool.diameter)>1e-5 or abs(np.dot(f['axis'],d))<1-1e-6:continue
        low,high=f['axial_range_mm'];length=high-low
        if abs(f['area_mm2']-2*np.pi*radius*length)>1e-4*max(f['area_mm2'],1):continue
        axis=np.array(f['axis']);origin=np.array(f['axis_origin_mm'])
        ends=np.array([origin+low*axis,origin+high*axis]);bottom=float((ends@d).min())
        depth=grid.top+stock_allowance-bottom
        if depth>tool.reach+1e-6 or (depth>8*tool.diameter+1e-6 and not tool.long_reach):continue
        center=origin@grid.frame.T;xy=center[:2]
        def maximum_in_disk(r):
            ij0=np.maximum(0,np.floor((xy-r-grid.origin)/grid.pitch).astype(int))
            ij1=np.minimum(np.array(grid.height.shape[::-1])-1,np.ceil((xy+r-grid.origin)/grid.pitch).astype(int))
            x=grid.origin[0]+np.arange(ij0[0],ij1[0]+1)*grid.pitch-xy[0]
            y=grid.origin[1]+np.arange(ij0[1],ij1[1]+1)*grid.pitch-xy[1]
            mask=x[None,:]**2+y[:,None]**2<=r*r
            patch=grid.height[ij0[1]:ij1[1]+1,ij0[0]:ij1[0]+1]
            return float(patch[mask].max(initial=grid.bottom-1000))
        if maximum_in_disk(max(.01,radius-(.075 if grid.pitch<=.050001 else max(.075,1.5*grid.pitch))))>bottom+(.04 if grid.pitch<=.050001 else max(.04,1.5*grid.pitch)):continue
        tolerance=.04 if grid.pitch<=.050001 else max(.04,1.5*grid.pitch)
        steps=[(tool.neck_diameter,tool.flute_length),(tool.shank_diameter,tool.reach)]
        steps += [(diameter,tool.stickout+offset) for diameter,offset in tool.holder_steps]
        if any(maximum_in_disk(diameter/2)>bottom+axial+tolerance for diameter,axial in steps):continue
        fitted |= fs==f['face'];ids.append(f['face'])
        q=ps@grid.frame.T
        radial=np.linalg.norm(q[:,:2]-xy,axis=1)
        if tool.corner_radius==0:fitted |= (radial<radius+.001)&(np.abs(q[:,2]-bottom)<.001)
    return fitted,ids


def analyse(model,triangles,face_ids,output,cutters=None,allowed=None,material='aluminium',
            pitch=.05,stock_allowance=1.,stock_bbox=None,drills=None,taps=None,
            allow_turning=True,do_volume=True,do_thin=True,progress=print,catalogue=None):
    start=time.perf_counter();output=Path(output);output.mkdir(parents=True,exist_ok=True)
    if drills is None:
        from .process_geometry import geometric_drill_diameters
        drills=geometric_drill_diameters(model)
    cutters=sorted(default_cutters() if cutters is None else cutters,key=lambda c:c.diameter,reverse=True)
    if not cutters:raise ValueError('At least one end mill is required for milling screening')
    if pitch<=0 or pitch>.3:raise ValueError('Reach grid must be 0.3 mm or finer')
    if stock_allowance<0:raise ValueError('Stock allowance must be nonnegative')
    part_bbox=np.array(model['bbox_mm'])
    stock=np.array(stock_bbox,float) if stock_bbox is not None else part_bbox+np.array([[-stock_allowance]*3,[stock_allowance]*3])
    if stock.shape!=(2,3) or not np.isfinite(stock).all() or np.any(stock[0]>part_bbox[0]+1e-6) or np.any(stock[1]<part_bbox[1]-1e-6):
        raise ValueError('Stock must be a finite axis-aligned box containing the part')
    model=dict(model,stock_bbox_mm=stock.tolist())
    corners=np.array([[stock[ix,0],stock[iy,1],stock[iz,2]] for ix in (0,1) for iy in (0,1) for iz in (0,1)])
    directions=candidate_directions(model['faces'],allowed)
    pitch=fitting_pitch(triangles,[basis(d) for d in directions]+[np.eye(3)],pitch,
                        max(c.diameter/2 for c in cutters)+stock_allowance)
    # Preserve the established .05 mm behaviour; coarse checks use a
    # 1.5-pixel uncertainty floor for all height/gap comparisons.
    tolerance=lambda old: old if pitch<=.050001 else max(old,1.5*pitch)
    from ..tool_selection import preselect, stickout_requirements,contact_tips
    from dataclasses import replace
    scale=1.
    ps,ns,fs,areas=surface_samples(triangles,face_ids,1.)
    # Outward witnesses accommodate chordal mesh/raster uncertainty. Every face
    # participates, including the hidden surfaces discarded by a height envelope.
    probes=ps+ns*(tolerance(.06))
    setups=[];cover=[];corner_cover=[]
    edge_points=np.array([e['point_mm'] for e in model['concave_edges']]).reshape(-1,3)
    from .process_geometry import setup_candidates
    direction_evidence=setup_candidates(model['faces'])[1];pruned=[]
    for index,d in enumerate(directions):
        if index>=2 and allowed is None and direction_evidence:
            face_set={e['face'] for e in direction_evidence if np.dot(e['direction'],d)>1-1e-6}
            prior=np.logical_or.reduce([s['covered'] for s in setups])
            needed=np.isin(fs,list(face_set))&~prior
            if face_set and float(areas[needed].sum())<.05:
                pruned.append({'direction':d.tolist(),'reason':'Associated feature faces already covered by tested setups within 0.05 mm2 witness threshold','faces':sorted(face_set)})
                continue
        if len(setups)>=16:
            raise ValueError('More than 16 tested setup directions exceeds this prototype budget')
        t=time.perf_counter()
        grid=raster_triangles(triangles,basis(d),pitch,max(c.diameter/2 for c in cutters)+stock_allowance)
        setup_allowance=float((corners@d).max()-grid.top)
        witness_depth=grid.top+setup_allowance-ps@d
        envelope=np.full_like(grid.height,np.inf)
        assignment=np.full(len(ps),-1,np.int16);covered=np.zeros(len(ps),bool)
        tool_rows=[];holding={}
        selected_tools=preselect(cutters,model,grid,ps,ns,grid.top+setup_allowance) if catalogue else list(enumerate(cutters))
        for ti,tool in selected_tools:
            swept=incremental_envelope(grid,tool,envelope,setup_allowance)
            slim_required=np.zeros(len(ps),bool)
            if tool.slim_holder_steps and np.any((ns@d>=-.03)&(witness_depth<=tool.reach)&(grid.query(ndi.minimum_filter(swept,size=3),probes)<-tolerance(.04))):
                # Same cutter, alternate complete slim chuck assembly. Radius
                # dilation maps are reused, including the spindle body.
                standard=grid.query(ndi.minimum_filter(swept,size=3),probes)>=-tolerance(.04)
                slim=incremental_envelope(grid,replace(tool,holder_steps=tool.slim_holder_steps),envelope,setup_allowance)
                slim_required=(grid.query(ndi.minimum_filter(slim,size=3),probes)>=-tolerance(.04))&~standard
                np.minimum(swept,slim,out=swept)
                del slim
            holding[ti]=slim_required
            np.minimum(envelope,swept,out=envelope)
            reach_field=ndi.minimum_filter(swept,size=3)
            accessible=grid.query(reach_field,probes)>=-(tolerance(.04))
            # A flat end mill cannot cut a back-facing patch with its bottom;
            # its cylindrical side can contact normals perpendicular to the axis.
            accessible &= (ns@d)>=-.03
            analytic,analytic_ids=exact_cylinder_fit(model,grid,tool,ps,fs,setup_allowance)
            accessible|=analytic
            # Geometric sampling relaxation must never relax the explicit 8D
            # policy or the supplied flute length at a physical surface witness.
            depth_limit=tool.reach if tool.long_reach else min(tool.reach,8*tool.diameter)
            accessible &= witness_depth<=depth_limit+1e-7
            if catalogue:
                candidates=np.flatnonzero(accessible)
                tips=contact_tips(grid,ps[candidates],ns[candidates],tool)
                normal_clear=stickout_requirements(grid,tips,tool)<=tool.stickout+1e-7
                slim_clear=stickout_requirements(grid,tips,tool,tool.slim_holder_steps)<=tool.stickout+1e-7 if tool.slim_holder_steps else np.zeros(len(candidates),bool)
                accessible[candidates] &= normal_clear|slim_clear
                holding[ti][candidates] |= ~normal_clear&slim_clear
            assignment[(assignment<0)&accessible]=ti
            covered|=accessible
            tool_rows.append({'cutter':tool.name,'reachable_area_mm2':float(areas[accessible].sum()),
                              'coverage_scope':'potential improvement over larger cutters, plus analytic bore fit',
                              'exact_fit_bore_faces':analytic_ids,
                              'refused_beyond_8D':bool(not tool.long_reach and grid.top-grid.bottom+setup_allowance>8*tool.diameter)})
        ec=[];relaxed_envelope=ndi.minimum_filter(envelope,size=3)
        for edge in model['concave_edges']:
            tangent=np.array(edge['tangent']);normals=np.array(edge['normals'])
            # The sharp rim of a flat tool can form an edge only when its bottom
            # matches one incident tangent plane and the other is perpendicular.
            # Non-line curved concave rims can be formed by axial flat milling too.
            compatible=any(np.dot(n,d)>1-1e-5 and np.dot(m,d)>-1e-5
                           for n,m in (normals,normals[::-1]))
            if not any(c.corner_radius==0 for c in cutters):compatible=False
            bisector=normals.sum(axis=0);bisector/=max(np.linalg.norm(bisector),1e-12)
            points=np.array(edge['samples_mm'])+bisector*(tolerance(.07))
            accessible=compatible and bool(np.all(grid.query(relaxed_envelope,points)>=-(tolerance(.04))))
            ec.append(accessible)
        row={'id':f'S{len(setups)+1}','direction':d.tolist(),'grid':grid,'envelope':envelope,
             'relaxed_envelope':relaxed_envelope,
             'stock_top_mm':grid.top+setup_allowance,
             'assignment':assignment,'covered':covered,'edge_cover':np.array(ec,bool),
             'cutter_coverage':tool_rows,'holding':holding,'selected_tool_indices':[i for i,_ in selected_tools],'seconds':time.perf_counter()-t}
        setups.append(row);cover.append(np.r_[covered,ec])
        grid.dilation_cache.clear()
        progress(f"{model['name']} {row['id']} {np.round(d,4).tolist()}: {row['seconds']:.2f} s",flush=True)
    selected=minimum_cover(cover)
    edge_ok=np.logical_or.reduce([s['edge_cover'] for s in setups]) if len(edge_points) else np.array([],bool)
    allcovered=np.logical_or.reduce([s['covered'] for s in setups])
    issues=[]
    for edge,ok in zip(model['concave_edges'],edge_ok):
        axial_line=edge['curve'] in ('Line','LineSegment') and any(abs(np.dot(edge['tangent'],d))>1-1e-6 for d in directions)
        if not ok and axial_line:
            issues.append({'kind':'sharp_concave_edge','point_mm':edge['point_mm'],
                           'edge':edge['edge'],'faces':edge['faces'],'length_mm':edge['length_mm'],
                           'radius_mm':0.,'axis':edge['tangent'],'evidence':'oriented B-rep dihedral + sampled approach clearance',
                           'explanation':'No candidate setup can form this exact concave rim with the supplied flat/bull end mills.'})
    # Keep intermediate numerical conclusions even if volume integration fails.
    intermediate={'name':model['name'],'surface_witnesses':len(ps),'surface_coverage_fraction':float(areas[allcovered].sum()/areas.sum()),
                  'minimum_sampled_setups':[setups[i]['id'] for i in selected],'sharp_issues':issues,
                  'geometry_sha256':model['input_sha256']}
    (output/'reach_intermediate.json').write_text(json.dumps(intermediate,indent=2),encoding='utf-8')
    axial_cache={}
    residual=remaining_material(model,triangles,setups,pitch,stock_allowance,axial_cache) if do_volume else None
    if residual:
        residual_points=residual.pop('_points')
        np.savez_compressed(output/'residual_points.npz',points_mm=residual_points)
        residual['picture_samples']=len(residual_points)
        for setup in setups:setup['residual_points']=residual_points
    (output/'residual_intermediate.json').write_text(json.dumps(residual,indent=2),encoding='utf-8')
    if residual:
        for region in residual['regions']:
            point=np.array([region['point_mm']])
            visible=[s['id'] for s in setups if s['grid'].query(s['grid'].height,point)[0]>=-tolerance(.075)]
            region['line_of_sight_setups']=visible
            region['diagnosis']='occluded ledge / undercut' if not visible else 'finite cutter, shank/holder or depth limit'
            # A residual component and its B-rep edges are one physical place.
            mn,mx=np.array(region['bbox_mm']);matches=[]
            for idx,issue in enumerate(issues):
                p=np.array(issue['point_mm'])
                if np.all(p>=mn-.3)&np.all(p<=mx+.3):matches.append(idx+1)
            region['sharp_issue_ids']=matches
            if not matches:issues.append(dict(region))
    # A sampled inaccessible surface cannot be silently certified when no volume
    # component survives the uncertainty skin. Group such faces as unresolved.
    inaccessible_faces=[]
    for f in model['faces']:
        mask=(fs==f['face'])&~allcovered
        lost=float(areas[mask].sum())
        if lost>.05:
            inaccessible_faces.append({'face':f['face'],'unreached_area_mm2':lost,
                                       'point_mm':ps[mask].mean(axis=0).tolist()})
    # Do not duplicate faces already represented by a physical residual or edge.
    if not issues and inaccessible_faces:
        for f in inaccessible_faces:
            issues.append({'kind':'unreached_surface','point_mm':f['point_mm'],'faces':[f['face']],
                           'area_mm2':f['unreached_area_mm2'],'evidence':'sampled surface; below-volume-threshold cases need review'})
    for i,issue in enumerate(issues):issue['id']=i+1
    thin=thin_sections(model,triangles,axial_cache=axial_cache) if do_thin and material.lower() in ('aluminium','aluminum','al','6061','6082','7075') else []
    axial_cache.clear()
    chosen=np.full(len(ps),-1,np.int16);owner=np.full(len(ps),-1,np.int16)
    for si in selected:
        a=setups[si]['assignment'];good=(a>=0)&((chosen<0)|(a<chosen))
        chosen[good]=a[good];owner[good]=si
    strategies=[];small=[];questions=[]
    stock_volume=float(np.prod(stock[1]-stock[0]))
    residual_volume=residual['volume_mm3'] if residual else None
    removed=max(0.,stock_volume-model['volume_mm3']-(residual_volume or 0))
    allocated_area=float(areas[chosen>=0].sum())
    for si in selected:
        setup=setups[si]
        for ti,c in enumerate(cutters):
            mask=(owner==si)&(chosen==ti)
            if not mask.any():continue
            area=float(areas[mask].sum());depth=float(max(0.,setup['stock_top_mm']-(ps[mask]@np.array(setup['direction'])).min()))
            ratio=depth/c.diameter
            # Budget only: volume apportioned by finish area, no claim of a path.
            volume=removed*area/max(allocated_area,1e-9)
            from ..planner.planning import mill_time
            rates=json.loads(Path(__file__).parents[1].joinpath('default_rates.json').read_text(encoding='utf-8'))
            if catalogue:rates['machine']=catalogue['machine']
            if 'steel' in material.lower():rates.update(rates['material_profiles']['steel'])
            rates['material']=material
            cutting=mill_time(volume,area,c.diameter,rates,asdict(c))
            minutes=cutting['rough_min']+cutting['finish_min']
            fids=sorted(set(int(f) for f in fs[mask]))
            region_bbox=[ps[mask].min(axis=0).tolist(),ps[mask].max(axis=0).tolist()]
            row={'setup':setup['id'],'side_up':setup['direction'],'cutter':c.name,
                 'faces':fids,'finished_area_mm2':area,'allocated_removed_volume_mm3':volume,
                 'region_bbox_mm':region_bbox,
                 'depth_mm':depth,'depth_to_diameter':ratio,
                 'warning':'depth/D > 4' if ratio>4 else None,'estimated_minutes':minutes,
                 'cutting_data':cutting}
            strategies.append(row)
            if c.diameter<=3:
                small.append({'cutter':c.name,'faces':fids,'setup':setup['id'],'area_mm2':area,
                              'bbox_mm':region_bbox,'point_mm':ps[mask].mean(axis=0).tolist()})
    radii=[]
    for f in model['faces']:
        if f.get('internal') and f['type']=='Cylinder':
            matches=[c for c in cutters if c.diameter<=2*f['radius_mm']+1e-6]
            radii.append({'face':f['face'],'point_mm':f['center_mm'],'axis':f['axis'],
                          'radius_mm':f['radius_mm'],'largest_diameter_fit':matches[0].name if matches else None,
                          'meaning':'Analytic internal cylinder radius; diameter fit alone is not approach clearance.'})
    if issues:verdict=f'not makeable: {len(issues)} places'
    elif small:verdict='needs small cutter: '+', '.join(sorted(set(s['cutter'] for s in small)))
    else:verdict='ready'
    for r in radii:
        if r['radius_mm']<2 and r['largest_diameter_fit']:
            questions.append(f"Can face {r['face']} radius R{r['radius_mm']:.3g} become R2 to admit D4? Rerun geometry before claiming any time saving.")
    if issues:questions.insert(0,f"Can the {len(issues)} numbered residual/sharp regions receive relief, a larger radius, another setup or a suitable special tool?")
    if len(selected)>2:questions.append('Can access features or allowed orientations be changed to reduce the setup count? A modified model must be checked separately.')
    result={'schema_version':1,'name':model['name'],'verdict':verdict,'validation':'calculated screening, not production release',
            'input_sha256':model['input_sha256'],'geometry_kernel':model['kernel'],
            'units':{'length':'mm','area':'mm2','volume':'mm3','time':'min'},
            'input':{'catalogue_only':catalogue is not None,'material':material,'stock_allowance_each_side_mm':stock_allowance,'cutters':[asdict(c) for c in cutters],
                     'stock_bbox_mm':stock.tolist(),'allow_turning':allow_turning,
                     'allowed_setups':allowed,'drills_mm':drills if drills is not None else [1.,1.6,2.,2.5,3.,3.3,4.,4.2,5.,6.],
                     'tap_catalog':taps if taps is not None else ['M2','M2.5','M3','M4','M5','M6']},
            'resolution':{'reach_grid_mm':pitch,'mesh_deflection_mm':model['deflection_mm'],
                          'surface_witness_spacing_mm':1.,'surface_witness_count':len(ps),
                          'surface_normal_offset_mm':tolerance(.06),'surface_axial_relaxation_mm':tolerance(.04),
                          'surface_lateral_relaxation_cells':1,'exact_sharp_edges_independent_of_grid':True},
            'setups':[{'id':s['id'],'direction':s['direction'],'selected':i in selected,
                       'grid_shape':list(s['grid'].height.shape),'grid_origin_mm':s['grid'].origin.tolist(),
                       'frame':s['grid'].frame.tolist(),'seconds':s['seconds'],'cutter_coverage':s['cutter_coverage']}
                      for i,s in enumerate(setups)],
            'setup_selection':{'ids':[setups[i]['id'] for i in selected],
                               'method':'exhaustive minimum set cover of reachable surface and edge witnesses',
                               'unreachable_witnesses':int((~np.logical_or.reduce(cover)).sum()),
                               'global_surface_optimum_proven':False},
            'surface_coverage_fraction':float(areas[allcovered].sum()/areas.sum()),
            'issues':issues,'unreached_faces':inaccessible_faces,'remaining_material':residual,
            'inner_radii':radii,'thin_sections':thin,'turning':turning_assessment(model),
            'strategy':strategies,'estimated_cutting_minutes':sum(r['estimated_minutes'] for r in strategies),
            'small_cutter_regions':small,'optimisation_questions':questions[:40],
            'timing_assumption':'Aluminium example data, no toolpath: removed volume allocated by finished area. No setup/toolchange/rapid time. Other materials require supplied cutting data.',
            'limitations':['No fixtures/clamping, chatter, forces, deflection, tolerances or thread milling.',
                           'No thread recognition: drill/tap catalog is advisory, never inferred from face names.',
                           'No actual roughing path, gouge-free linking motion, machine travel or spindle collision model.',
                           'Turning recommendation is not a verified lathe plan and is not credited to residual removal.',
                           'Thin sections are stable axial chords, not a complete minimum-normal-thickness field.',
                           'Analytic radius listing covers cylinders and sharp edges; freeform curvature radii are not reconstructed.',
                           'Volumes of tiny corner lobes have large relative grid error; exact R0 flags do not rely on the volume threshold.',
                           'Set cover is exact for sampled witnesses, not every mathematical surface point.',
                           'Residual integration uses all candidate setups; selected strategy may need extra access between witnesses.'],
            'elapsed_seconds_including_extraction':time.perf_counter()-start+model.get('extraction_seconds',0)}
    from .turning import apply_turning
    from .drilling import through_drill_options
    result['catalogue_only']=catalogue is not None
    result['catalogue_tools']=catalogue['tools'] if catalogue else []
    result['catalogue_snapshot']=catalogue
    if catalogue:
        from .drilling import catalogue_drill_options
        result['drill_options'],result['tool_notes']=catalogue_drill_options(model,setups,catalogue,material,exact_cylinder_fit)
    else:result['drill_options']=through_drill_options(model,setups,result['input']['drills_mm'],exact_cylinder_fit)
    result['thread_status']='Tap sizes are accepted as an inventory. Thread intent/tolerance must be supplied; no automatic tapping or thread-milling certification.'
    from .process_policy import apply_process_policy
    result['pruned_directions']=pruned
    apply_process_policy(result,model,triangles,face_ids,(ps,ns,fs,areas,chosen,owner),setups)
    if allow_turning:apply_turning(result,model,triangles)
    from .integration import stamp
    stamp(result)
    result['elapsed_seconds_including_extraction']=time.perf_counter()-start+model.get('extraction_seconds',0)
    return result,setups,(ps,ns,fs,areas,chosen,owner)


def write_result(result,setups,samples,folder):
    from .render import picture,strategy_markdown,turning_picture
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    (folder/'STRATEGY.md').write_text(strategy_markdown(result),encoding='utf-8')
    for s in setups:
        if s['id'] in result['setup_selection']['ids']:
            picture(result,s,samples,folder/f"setup_{s['id']}.png")
    if result['turning'].get('credited'):
        for sid in result['setup_selection']['ids']:turning_picture(result,sid,folder/f'setup_{sid}.png')
    from .integration import atomic_json
    atomic_json(folder/'check.json',result)
