"""Final-route regressions; run by the launching reviewer, no CAD required."""
import copy
import numpy as np
import pytest
from motor_ai_sim.machining.catalogue import seed,select_cutters,validate,digest
from motor_ai_sim.machining.planner.machine_routes import minimum_time_tools,machine_totals,merge_operations,add_machine_routes
from motor_ai_sim.machining.thread_tools import TAP_DRILLS,metric_thread,declared_threads,thread_owning_issue
from motor_ai_sim.machining.checker.kernel import minimum_cover


def test_steel_rows_with_unpublished_reach_do_not_compare_none():
    catalogue=seed()
    rows=[r for r in catalogue['tools'] if r['material_group']=='steel' and r['kind']=='ball_nose']
    assert rows
    for row in rows:row['reach_mm']=None
    tools=select_cutters(validate(catalogue),'steel')
    assert tools and all(t.reach is not None and t.reach<=t.stickout for t in tools)
    ids={r['id'] for r in rows}
    assert all(t.reach==t.flute_length for t in tools if t.catalogue_id in ids)


def test_route_selection_uses_time_plus_allowance_not_fewest_tools():
    coverage={'large':1,'small':3}
    # One small tool covers everything but takes much longer on bulk stock.
    objective=lambda chosen:(10 if 'large' in chosen else 100)+2*len(chosen)
    assert set(minimum_time_tools(coverage,objective))=={'large','small'}
    # The extra tool loses when its time saving is below its setting allowance.
    objective=lambda chosen:(10 if 'large' in chosen else 11)+2*len(chosen)
    assert minimum_time_tools(coverage,objective)==['small']
    assert minimum_cover([np.r_[np.array([True,False]),[]],np.r_[np.array([False,True]),[]]])==[0,1]


def test_same_tool_setup_merge_and_machine_only_totals():
    base={'machine':'mill','setup':'S1','tool':'real cutter','regions':[],'assumed':True}
    rows=[dict(base,id='a',type='roughing',cutting_min=2,basis={'clamp_min':100}),
          dict(base,id='b',type='milling',cutting_min=3),
          dict(base,id='c',type='drilling',tool='drill',cutting_min=1)]
    merged=merge_operations(rows)
    assert len(merged)==2 and merged[0]['operations']==['roughing','milling']
    totals=machine_totals(merged,{'rapid_fraction':.1,'tool_change_min':.4})
    assert totals['cutting_min']==6
    assert totals['other_min']==pytest.approx(5.4)
    assert totals['total_min']==pytest.approx(11.4)
    assert totals['tool_count']==2 and totals['setup_count']==1
    assert totals['complete']
    merged.append(dict(base,id='missing',type='threading',cutting_min=None))
    assert not machine_totals(merged,{})['complete']


def test_metric_threads_use_standard_drill_not_model_core():
    assert TAP_DRILLS=={2:1.6,2.5:2.05,3:2.5,4:3.3,5:4.2,6:5}
    assert metric_thread('M4x0.7')==(4,.7)
    model={'design_features':[{'id':1,'type':'thread','size':'M4x0.7','face':[1.666,0,2],'through':True}],
           'faces':[{'face':1,'type':'Cylinder','internal':True,'radius_mm':1.666,'axis':[0,0,1],
                     'axis_origin_mm':[0,0,0],'axial_range_mm':[0,5],'u_span_rad':np.pi},
                    {'face':2,'type':'Cylinder','internal':True,'radius_mm':1.666,'axis':[0,0,1],
                     'axis_origin_mm':[0,0,0],'axial_range_mm':[0,5],'u_span_rad':np.pi}]}
    threads=declared_threads(model)
    assert len(threads)==1 and threads[0]['drill_diameter_mm']==3.3
    assert threads[0]['model_core_diameter_mm']==3.332
    issue={'kind':'swept_residual','bbox_mm':[[-1,-1,1],[1,1,2]]}
    assert thread_owning_issue(issue,threads,.05)
    issue['bbox_mm']=[[4,4,1],[5,5,2]]
    assert thread_owning_issue(issue,threads,.05) is None


def test_machine_profile_assumptions_are_validated():
    data=seed();data['machine']['rapid_fraction']=.2;data['machine']['tool_change_min']=.3
    assert validate(data)['machine']['rapid_fraction']==.2
    data['machine']['rapid_fraction']=-.1
    with pytest.raises(ValueError):validate(data)


def test_legacy_company_revision_survives_optional_machine_fields():
    data=seed()
    for key in ('rapid_fraction','tool_change_min','tap_rpm'):data['machine'].pop(key,None)
    assert digest(validate(data))==digest(data)


def test_source_thread_mouth_uses_measured_chamfer_extent():
    core={'face':1,'type':'Cylinder','internal':True,'radius_mm':1.666,'axis':[0,0,1],
          'axis_origin_mm':[0,0,0],'axial_range_mm':[0,5],'u_span_rad':2*np.pi}
    cone={'face':2,'type':'Cone','axis':[0,0,1],'axis_origin_mm':[0,0,5]}
    model={'design_features':[{'id':1,'type':'thread','size':'M4x0.7','face':[1.666,0,2],'through':True}], 'faces':[core,cone]}
    triangles=np.array([[[1.666,0,5],[1.866,0,5.2],[0,1.866,5.2]]])
    threads=declared_threads(model,triangles=triangles,face_ids=np.array([2]))
    assert threads[0]['depth_mm']==5
    assert threads[0]['process_axial_range_mm']==[0,5.2]
    issue={'kind':'swept_residual','bbox_mm':[[-1,-1,4.9],[1,1,5.19]],'point_mm':[1,0,5.1]}
    assert thread_owning_issue(issue,threads,.05)
    issue['point_mm']=[3,0,5.1]
    assert thread_owning_issue(issue,threads,.05) is None


def test_duplicate_side_setup_does_not_change_residual_volume(monkeypatch):
    from motor_ai_sim.machining.checker import volume
    monkeypatch.setattr(volume,'ray_crossings',lambda triangles,grid,pitch,diagnostics=None:np.empty((0,grid[1][1],grid[1][0]),np.float32))
    class Grid:
        frame=np.array([[0,1,0],[0,0,1],[1,0,0.]])
        def query(self,field,points):return np.full(len(points),-1.)
    setup={'grid':Grid(),'envelope':np.empty(0),'relaxed_envelope':np.empty(0)}
    model={'bbox_mm':[[-1,-1,-1],[1,1,1]]}
    sequential=volume.remaining_material(model,np.empty((0,3,3)),[setup]*2,pitch=.1,allowance=0)
    repeated=volume.remaining_material(model,np.empty((0,3,3)),[setup]*3,pitch=.1,allowance=0)
    assert repeated['volume_mm3']==pytest.approx(sequential['volume_mm3'])
    assert repeated['samples']==sequential['samples']
    assert np.array_equal(repeated['_points'],sequential['_points'])


def test_large_display_keeps_original_surface_and_unresolved_triangles_grey():
    from motor_ai_sim.machining.checker.kernel import surface_samples
    from motor_ai_sim.machining.planner.mesh_export import region_triangles
    tri=np.array([[[0.,0,0],[4.,0,0],[0,4.,0]]])
    points,normal,faces,areas=surface_samples(tri,np.array([1]))
    check={'input':{'cutters':[{'name':'one'},{'name':'two'}]},
           'strategy':[{'setup':'S1','cutter':'one'},{'setup':'S1','cutter':'two'}]}
    cutter=np.zeros(len(points),int);cutter[-1]=1
    witness={'setup':np.zeros(len(points),int),'cutter':cutter}
    result=region_triangles(tri,witness,check,max_display_cells=1)
    assert check['coarse_region_display']
    assert sum(len(v) for v in result.values())==1
    assert np.array_equal(result['region_1'],tri)
    cutter[-1]=-1
    result=region_triangles(tri,witness,check,max_display_cells=1)
    assert np.array_equal(result['part'],tri)


def test_routes_reuse_saved_witnesses_without_recomputing_maps(tmp_path):
    catalogue=seed();tool=select_cutters(catalogue,'aluminium')[0]
    from dataclasses import asdict
    record=asdict(tool)
    face={'face':1,'type':'Cylinder','internal':False,'radius_mm':10,'axis':[0,0,1],'axis_origin_mm':[0,0,0],'u_span_rad':2*np.pi}
    setup={'id':'S1','direction':[0,0,1],'cutter_coverage':[{'cutter':tool.name,'needed_stickout_mm':tool.flute_length}]}
    check={'catalogue_snapshot':catalogue,'input':{'cutters':[record]},'setups':[setup],
           'turning':{'axis':[0,0,1],'axis_origin_mm':[0,0,0]},'declared_threads':[]}
    operation={'id':'T1','type':'turning','title':'Turn','included':True,'setup':'T1','tool':tool.name,'regions':[],
               'basis':{'cutting_min':1,'clamp_min':100}}
    variants=[{'id':vid,'stock':{'turned_faces':turned},'route':ops,'estimate':{'milling_removed_volume_mm3':100}}
              for vid,turned,ops in [('box_milling',[],[]),('round_turn_mill',[1],[operation])]]
    data={'stock_variants':variants,'process_tools':[record],'issues':[],'regions':[]}
    witnesses={'faces':np.array([1]),'areas':np.array([10.]),'cutter':np.array([0]),'setup':np.array([0])}
    import json
    from pathlib import Path
    rates=json.loads((Path(__import__('motor_ai_sim.machining', fromlist=['x']).__file__).parent/'default_rates.json').read_text())
    rates.update(rates['material_profiles']['aluminium']);rates['material']='aluminium';rates['machine']=catalogue['machine']
    result=add_machine_routes(data,check,{'faces':[face]},witnesses,tmp_path,rates)
    assert {r['id'] for r in result['machine_routes']}=={'lathe','mill','lathe_mill'}
    lathe=next(r for r in result['machine_routes'] if r['id']=='lathe')
    assert lathe['feasible'] and lathe['totals']['total_min']==pytest.approx(3.55)
    assert all(op['machine']=='lathe' for op in lathe['operations'])


def test_nominal_thread_wall_and_explicit_circular_pattern():
    from motor_ai_sim.machining.extract import design_features
    from motor_ai_sim.machining.thread_tools import declared_threads
    document={'components':[{'id':7,'name':'part'}], 'features':[
        {'id':10,'type':'thread','component':7,'designation':'M4x0.7','face':[0,8,2]},
        {'id':11,'type':'pattern','component':7,'features':[10],
         'pattern':{'type':'circular','origin':[0,0,0],'axis':[0,0,1],'count':'4','angle':'360.0 deg'}}]}
    features=design_features(document,'part')
    assert len(features)==1 and len(features[0]['additional_faces'])==3
    faces=[{'face':i,'type':'Cylinder','internal':True,'radius_mm':1.666,'axis':[0,0,1],
            'axis_origin_mm':o,'axial_range_mm':[0,9.8],'u_span_rad':2*np.pi}
           for i,o in enumerate(([0,10,0],[-10,0,0],[0,-10,0],[10,0,0],[20,20,0]),1)]
    threads=declared_threads({'faces':faces,'design_features':features})
    assert len(threads)==4
    assert {t['drill_diameter_mm'] for t in threads}=={3.3}
    assert all(5 not in t['faces'] for t in threads)


def test_pattern_points_follow_same_occurrence_and_local_transform():
    from motor_ai_sim.machining.worker import _local_features
    component={'rotation_matrix':[[1,0,0],[0,1,0],[0,0,1]],'translation_mm':[1,2,3]}
    result=_local_features([{'face':[2,4,6],'point_mm':[2,4,6],'additional_faces':[[3,5,7]]}],component)
    assert result[0]['face']==[1,2,3]
    assert result[0]['point_mm']==[1,2,3]
    assert result[0]['additional_faces']==[[2,3,4]]
    result=_local_features([{'face':[2,4,6],'additional_faces':[[3,5,7]]}],dict(component,occurrence_count=2))
    assert 'additional_faces' not in result[0] and 'face' not in result[0]


def test_source_hole_with_thread_callout_is_not_an_arbitrary_drill_size():
    model={'design_features':[{'id':2,'type':'hole','thread':'M2.5x0.45','position':[10,0,8], 'depth_mm':7}],
           'faces':[{'face':1,'type':'Cylinder','internal':True,'radius_mm':1.038,'axis':[0,0,1],
                     'axis_origin_mm':[10,0,1],'axial_range_mm':[0,7],'u_span_rad':2*np.pi}]}
    threads=declared_threads(model)
    assert len(threads)==1 and threads[0]['drill_diameter_mm']==2.05
    assert threads[0]['depth_mm']==7


def test_setting_allowance_is_once_per_unique_tool_across_setups():
    rows=[dict(setup='S1',tool='A',cutting_min=1),dict(setup='S2',tool='A',cutting_min=1)]
    total=machine_totals(rows,{'rapid_fraction':0,'tool_change_min':0},2.)
    assert total['total_min']==4 and total['tool_allowance_min']==2


def test_minimum_grip_follows_shank_not_fixed_er20_length():
    from motor_ai_sim.machining.tool_selection import minimum_grip
    assert minimum_grip(3)==12 and minimum_grip(6)==15
    tools=select_cutters(seed(),'aluminium')
    assert all(t.stickout==pytest.approx(t.overall_length-minimum_grip(t.shank_diameter)) for t in tools)


def test_full_width_slot_at_continuous_center_and_no_oversize_credit():
    from motor_ai_sim.machining.checker.kernel import Dexel,Cutter
    from motor_ai_sim.machining.checker.access import edge_contact
    coordinates=np.arange(-2.975,3.,.05)
    height=np.where(np.abs(coordinates)[None,:]>=1.,4.,0.)*np.ones((len(coordinates),1))
    grid=Dexel(np.eye(3),np.array([-2.975,-2.975]),.05,height,4.,0.)
    edge={'normals':[[0,0,1],[-1,0,0]],'samples_mm':[[1,-.5,0],[1,0,0],[1,.5,0]],
          'slot_widths':[{'axis':[0,0,1],'width_mm':2.}]}
    tool=Cutter('requirement',2,flute_length=4,shank_diameter=4,stickout=12,reach=4)
    assert edge_contact(edge,grid,tool)
    from dataclasses import replace
    assert not edge_contact(edge,grid,replace(tool,diameter=2.001))


def test_catalogue_reach_is_local_wall_height_after_roughing():
    from motor_ai_sim.machining.checker.kernel import Dexel,Cutter,cutter_envelope
    height=np.zeros((21,21));height[:,0]=20
    grid=Dexel(np.eye(3),np.array([0.,0.]),1.,height,20.,0.)
    tool=Cutter('real',2,flute_length=4,shank_diameter=2,reach=4,stickout=25,
                catalogue_id='real',holder_steps=[(4,0)])
    envelope=cutter_envelope(grid,tool,1.)
    assert envelope[10,10]<.01  # A distant 20 mm boss is not a 21 mm flute demand.


def test_sub_005_edge_fragments_never_become_physical_places():
    from motor_ai_sim.machining.engine import _plain_verdict
    part={'issues':[{'id':1,'kind':'sharp_concave_edge','length_mm':.01,'severity':'refuse'}]}
    _plain_verdict(part)
    assert part['verdict']=='Can be made'


def test_flat_bottom_blind_drill_point_is_a_neutral_note():
    from motor_ai_sim.machining.checker.kernel import Dexel
    from motor_ai_sim.machining.checker.check import exact_cylinder_fit
    from motor_ai_sim.machining.checker.drilling import catalogue_drill_options
    coordinates=np.arange(-4.975,5.,.05)
    rho=np.hypot(coordinates[:,None],coordinates[None,:])
    grid=Dexel(np.eye(3),np.array([-4.975,-4.975]),.05,np.where(rho<1.,-5.,0.),0.,-5.)
    face={'face':1,'type':'Cylinder','internal':True,'radius_mm':1.,'axis':[0,0,1],
          'axis_origin_mm':[0,0,0],'axial_range_mm':[-5,0],'u_span_rad':2*np.pi,'area_mm2':10*np.pi}
    options,notes=catalogue_drill_options({'faces':[face]},[{'id':'S1','grid':grid,'stock_top_mm':10}],seed(),'aluminium',exact_cylinder_fit)
    assert options and any(n['code']=='flat_bottom' for n in notes)
    assert options[0]['total_tip_depth_mm']==pytest.approx(5+np.tan(np.deg2rad(20)))
    assert not any(n.get('code')=='drill_access' for n in notes)


@pytest.mark.parametrize('angle',[np.pi/2,np.pi-.01])
def test_small_corner_tool_receives_rest_not_bulk(tmp_path,angle):
    import json
    from pathlib import Path
    from dataclasses import asdict
    catalogue=seed();tools=select_cutters(catalogue,'aluminium')
    large=next(t for t in tools if t.diameter==12 and t.corner_radius==0)
    small=next(t for t in tools if t.diameter==2 and t.corner_radius==0)
    records=[asdict(large),asdict(small)]
    setup={'id':'S1','direction':[0,0,1],'cutter_coverage':[{'cutter':t.name} for t in (large,small)]}
    check={'catalogue_snapshot':catalogue,'input':{'cutters':records},'setups':[setup],
           'turning':{'axis':[0,0,1],'axis_origin_mm':[0,0,0]},'declared_threads':[]}
    face1={'face':1,'type':'Plane','normal':[0,0,1]}
    face2={'face':2,'type':'Cylinder','internal':True,'radius_mm':1.,'axis':[0,0,1],
           'axis_origin_mm':[0,0,0],'u_span_rad':angle}
    witness={'faces':np.array([1,2]),'areas':np.array([1000.,1.]),'cutter':np.array([0,1]),'setup':np.array([0,0])}
    np.savez(tmp_path/'tool_reach.npz',**{'0_0':np.packbits([True,False]),'0_1':np.packbits([True,True])})
    data={'stock_variants':[{'id':'box_milling','stock':{'turned_faces':[]},'route':[],
                            'estimate':{'milling_removed_volume_mm3':100000.}}],
          'process_tools':records,'issues':[],'regions':[]}
    rates=json.loads((Path(__import__('motor_ai_sim.machining', fromlist=['x']).__file__).parent/'default_rates.json').read_text())
    rates['machine']=catalogue['machine']
    p=add_machine_routes(data,check,{'faces':[face1,face2]},witness,tmp_path,rates)
    route=next(r for r in p['machine_routes'] if r['id']=='mill')
    ops=route['operations'];fine=[o for o in ops if o['tool']==small.name]
    assert sum(o['removed_mm3'] for o in ops)==pytest.approx(100000.)
    assert sum(o['removed_mm3'] for o in fine)<100.
    assert sum(o['finished_area_mm2'] for o in fine)<=1.
    # Three pieces: 12 mm rough, 12 mm finish, one 2 mm cutter for both passes.
    assert route['totals']['tool_allowance_min']==4.
    assert 'faster_with_more_tools' not in route


def test_wide_holder_maps_stay_cached_without_exceeding_eight(monkeypatch):
    from motor_ai_sim.machining.checker import kernel
    calls=[]
    def disk(height,radius):
        calls.append(radius);return height+radius
    monkeypatch.setattr(kernel,'disk_max',disk)
    grid=kernel.Dexel(np.eye(3),np.zeros(2),1.,np.zeros((2,2)),0.,0.)
    for radius in [40,17,14,*range(1,13),40,17,14]:grid.height_dilation(radius)
    assert len(grid.dilation_cache)<=8
    assert all(calls.count(radius)==1 for radius in (40,17,14))


def test_unnamed_turning_and_boring_still_pay_the_tool_allowance():
    rows=[dict(setup='T1',tool=None,type='turning',cutting_min=1,
               tool_slots=['unselected:external turning','unselected:boring']),
          dict(setup='T2',tool=None,type='turning',cutting_min=1,
               tool_slots=['unselected:external turning','unselected:boring'])]
    result=machine_totals(rows,{'rapid_fraction':0,'tool_change_min':0},2.)
    assert result['tool_count']==2 and result['missing_tool_count']==2
    assert result['tool_allowance_min']==4 and result['total_min']==6
    assert result['tools']==[]  # No fabricated maker article enters the legend.


def test_maximum_stickout_matches_full_raster_requirement():
    from motor_ai_sim.machining.checker.kernel import Dexel,Cutter
    from motor_ai_sim.machining.tool_selection import needed_stickout,stickout_requirements
    rng=np.random.default_rng(42);height=rng.uniform(-2,8,(43,47)).astype(np.float32)
    grid=Dexel(np.eye(3),np.array([.025,.025]),.05,height,float(height.max()),float(height.min()))
    tool=Cutter('real',1,flute_length=2,reach=2,stickout=20,holder_steps=[(.4,0),(.9,3)])
    points=rng.uniform([0,0,-1],[2,2,7],(90,3))
    assert needed_stickout(grid,points,tool)==pytest.approx(float(stickout_requirements(grid,points,tool).max()),abs=1e-10)


def test_untested_axis_behind_a_wall_is_not_credited_as_access():
    from motor_ai_sim.machining.checker.access import clear_approach
    wall=np.array([[[1.,-2,-2],[1,2,-2],[1,2,2]],[[1.,-2,-2],[1,2,2],[1,-2,2]]])
    points=np.array([[0.,0,0],[0,.5,.5]])
    assert not clear_approach(points,[1,0,0],wall)
    assert clear_approach(points,[-1,0,0],wall)


def test_accessible_rim_does_not_merge_separate_blocked_recesses():
    from motor_ai_sim.machining.planner.geometry_scope import annotate_planar_recesses
    issues=[]
    for base in (0,10,20):
        issues.extend(dict(kind='sharp_concave_edge',severity='refuse',faces=[base,base+j],length_mm=length)
                      for j,length in [(1,1.5),(2,2.1)])
    issues.extend(dict(kind='sharp_concave_edge',severity='note',faces=[base+2,base+10],length_mm=.55)
                  for base in (0,10))
    model={'faces':[dict(face=i,type='Plane') for i in range(23)]}
    annotate_planar_recesses(issues,model)
    assert len({i['place_id'] for i in issues if i['severity']=='refuse'})==3
    assert all('place_id' not in i for i in issues if i['severity']=='note')


def test_steel_grades_are_known_and_boards_are_not():
    from motor_ai_sim.machining.parts import METALS
    assert all(METALS.search(x) for x in ('40Cr / 42CrMo4 steel', '40Cr', 'C45', '45#', '1.2379', '7075-T6', 'SKD11', 'POM', 'PEEK'))
    assert not any(METALS.search(x) for x in ('FR-4', 'Cu 0.50 x 3.00', 'copper', 'Silicone'))
