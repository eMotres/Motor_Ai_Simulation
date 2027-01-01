"""Round 3 checked setup ownership, stock conservation, and operation order."""
import json
from dataclasses import asdict
from pathlib import Path
import numpy as np
import pytest
from motor_ai_sim.machining.catalogue import seed, select_cutters
from motor_ai_sim.machining.planner import machine_routes as planner
from motor_ai_sim.machining import model_tools as selector


def fixture(tmp_path,side=True):
    catalogue=seed()
    chosen=select_cutters(catalogue,'aluminium')
    big=next(t for t in chosen if t.diameter==12 and t.corner_radius==0)
    small=next(t for t in chosen if t.diameter==2 and t.corner_radius==0)
    tools=[asdict(big),asdict(small)]
    setups=[{'id':'S1','direction':[0,0,1],
             'cutter_coverage':[{'cutter':t.name} for t in (big,small)]},
            {'id':'S2','direction':[1,0,0],
             'cutter_coverage':[{'cutter':small.name}]}]
    check={'catalogue_snapshot':catalogue,'input':{'cutters':tools},'setups':setups,
           'turning':{'axis':[0,0,1],'axis_origin_mm':[0,0,0]},
           'declared_threads':[],
           'strategy':[{'setup':'S2','faces':[2],'depth_mm':4.}]}
    faces=[{'face':1,'type':'Plane','normal':[0,0,1]},
           {'face':2,'type':'Plane','normal':[0,1,0]}]
    witness={'faces':np.array([1,2]),'areas':np.array([1000.,.25]),
             'cutter':np.array([0,1]),'setup':np.array([0,1])}
    np.savez(tmp_path/'tool_reach.npz',**{
        '0_0':np.packbits([True,False]),
        '0_1':np.packbits([True,False]),
        '1_1':np.packbits([True,True])})
    data={'stock_variants':[{'id':'box_milling','stock':{'turned_faces':[]},'route':[],
             'estimate':{'milling_removed_volume_mm3':10000.}}],
          'process_tools':tools,'issues':[],
          'regions':[{'id':'R1','setup':'S2','cutter':small.name,'faces':[2]}]}
    rates=json.loads((Path(__import__('motor_ai_sim.machining', fromlist=['x']).__file__).parent/'default_rates.json').read_text())
    rates['machine']=catalogue['machine']
    return data,check,{'faces':faces},witness,rates,big,small


def test_duplicate_side_witness_and_real_wall_are_allocated_once(tmp_path,monkeypatch):
    from motor_ai_sim.machining import model_tools
    monkeypatch.setattr(model_tools,'select_model_routes',selector.select_model_routes)
    data,check,model,witness,rates,big,small=fixture(tmp_path)
    result=planner.add_machine_routes(data,check,model,witness,tmp_path,rates)
    route=next(r for r in result['machine_routes'] if r['id']=='mill')
    audit=route['milling_assignment_audit']
    assert audit['dropped_area_mm2']==audit['dropped_volume_mm3']==0
    assert audit['checked_finish_area_mm2']==pytest.approx(1000.25)
    assert audit['stock_budget_mm3']==pytest.approx(10000.)
    assert audit['assigned_removed_mm3']==pytest.approx(10000.)
    side=[o for o in route['operations'] if o['setup']=='S2' and o.get('milling_selection')]
    assert len(side)==1
    assert side[0]['tool']==small.name and side[0]['surface_faces']==[2]
    assert side[0]['stage']=='finish' and side[0]['combined_small_passes']
    assert [p['stage'] for p in side[0]['stage_passes']]==['rough','finish']
    assert side[0]['finished_area_mm2']==pytest.approx(.25)
    assert side[0]['removed_mm3']>0
    main=[o for o in route['operations'] if o['setup']=='S1' and o.get('milling_selection')]
    assert all(o['stage']=='rough' for o in main[:next(i for i,o in enumerate(main) if o['stage']=='finish')])
    assert sum(o['removed_mm3'] for o in side)<10.
    assert result['milling_assignment_audit']['dropped_area_mm2']==0


def test_rough_order_descending_and_multitool_not_combined():
    base=dict(machine='mill',setup='S1',milling_selection=True,cutting_min=1.,
              removed_mm3=1.,finished_area_mm2=0.,regions=[])
    rows=[dict(base,type='roughing',stage='rough',tool='small',catalogue_id='small',diameter_mm=2.,small_place_checked=True),
          dict(base,type='roughing',stage='rough',tool='large',catalogue_id='large',diameter_mm=12.),
          dict(base,type='milling',stage='finish',tool='small',catalogue_id='small',diameter_mm=2.,
               small_place_checked=True,finished_area_mm2=1.,removed_mm3=0.)]
    assert len(planner.combine_small_shared_passes(rows))==3
    ordered=planner.merge_operations(rows)
    assert [(r['stage'],r['tool']) for r in ordered]==[('rough','large'),('rough','small'),('finish','small')]


def test_single_small_setup_combines_passes_without_losing_amounts():
    base=dict(machine='mill',setup='S3',milling_selection=True,tool='small',catalogue_id='small',
              diameter_mm=2.,small_place_checked=True,regions=[],surface_faces=[9],
              surface_witness_area_mm2=.1)
    rows=[dict(base,type='roughing',stage='rough',cutting_min=.3,removed_mm3=1.,finished_area_mm2=0.),
          dict(base,type='milling',stage='finish',cutting_min=.2,removed_mm3=.1,finished_area_mm2=.1)]
    combined=planner.combine_small_shared_passes(rows)
    assert len(combined)==1
    assert combined[0]['removed_mm3']==pytest.approx(1.1)
    assert combined[0]['cutting_min']==pytest.approx(.5)
    assert combined[0]['finished_area_mm2']==pytest.approx(.1)
    totals=planner.machine_totals(combined,{'rapid_fraction':0,'tool_change_min':.4})
    assert totals['tool_count']==1 and totals['rough_tool_count']==1
    assert combined[0]['tool_piece_slot']=='small:shared_small'

def test_duplicate_only_side_creates_no_setup(tmp_path,monkeypatch):
    from motor_ai_sim.machining import model_tools
    monkeypatch.setattr(model_tools,'select_model_routes',selector.select_model_routes)
    data,check,model,witness,rates,big,small=fixture(tmp_path)
    witness={key:value[:1] for key,value in witness.items()}
    model={'faces':model['faces'][:1]}
    data['regions']=[]
    np.savez(tmp_path/'tool_reach.npz',**{
        '0_0':np.packbits([True]),'1_1':np.packbits([True])})
    result=planner.add_machine_routes(data,check,model,witness,tmp_path,rates)
    route=next(r for r in result['machine_routes'] if r['id']=='mill')
    assert all(o['setup']!='S2' for o in route['operations'])
    assert route['totals']['setup_count']==1
    assert route['milling_assignment_audit']['dropped_area_mm2']==0


def test_unique_backside_large_reach_keeps_both_rough_setups(tmp_path,monkeypatch):
    from motor_ai_sim.machining import model_tools
    monkeypatch.setattr(model_tools,'select_model_routes',selector.select_model_routes)
    data,check,model,witness,rates,big,small=fixture(tmp_path)
    check['setups'][1]['cutter_coverage'].append({'cutter':big.name})
    witness['cutter'][1]=0
    np.savez(tmp_path/'tool_reach.npz',**{
        '0_0':np.packbits([True,False]),'1_0':np.packbits([False,True])})
    result=planner.add_machine_routes(data,check,model,witness,tmp_path,rates)
    route=next(r for r in result['machine_routes'] if r['id']=='mill')
    rough={o['setup'] for o in route['operations'] if o.get('milling_selection') and o['stage']=='rough'}
    assert rough=={'S1','S2'}
    assert route['milling_assignment_audit']['assigned_removed_mm3']==pytest.approx(10000.)
    assert route['milling_assignment_audit']['dropped_volume_mm3']==0


def test_model_common_list_reports_both_combined_small_passes():
    catalogue=seed()
    tool=next(t for t in select_cutters(catalogue,'aluminium') if t.diameter==2 and t.corner_radius==0)
    ident=tool.catalogue_id
    part={'id':'p','name':'p','selected_machine_route':'mill','machine_routes':[{'id':'mill',
        'operations':[{'catalogue_id':ident,'tool':tool.name,'stage':'finish',
            'stage_passes':[{'stage':'rough'},{'stage':'finish'}],
            'tool_slots':[f'{ident}:shared_small']}]}]}
    common=selector.build_common_list([part],catalogue)
    row=next(row for row in common if row['catalogue_id']==ident)
    assert row['pieces']==1 and row['stages']==['rough','finish']

def test_multiple_small_precuts_preserve_every_pass():
    base=dict(machine='mill',setup='S3',milling_selection=True,tool='small',catalogue_id='small',
              diameter_mm=2.,small_place_checked=True,regions=[],surface_faces=[9],
              surface_witness_area_mm2=.1)
    rows=[dict(base,type='roughing',stage='rough',cutting_min=.3,removed_mm3=1.,finished_area_mm2=0.),
          dict(base,type='roughing',stage='rough',cutting_min=.4,removed_mm3=2.,finished_area_mm2=0.),
          dict(base,type='milling',stage='finish',cutting_min=.2,removed_mm3=.1,finished_area_mm2=.1)]
    combined=planner.combine_small_shared_passes(rows)
    assert len(combined)==1
    assert [step['stage'] for step in combined[0]['stage_passes']]==['rough','rough','finish']
    assert sum(step['removed_mm3'] for step in combined[0]['stage_passes'])==pytest.approx(3.1)
    assert sum(step['cutting_min'] for step in combined[0]['stage_passes'])==pytest.approx(.9)
    assert combined[0]['removed_mm3']==pytest.approx(3.1)

def test_combined_small_pass_shares_piece_with_open_finish_elsewhere():
    common=dict(machine='mill',milling_selection=True,tool='small',catalogue_id='small',
                diameter_mm=2.,cutting_min=1.,regions=[])
    rows=[dict(common,setup='S1',stage='finish',type='milling',small_place_checked=False),
          dict(common,setup='S3',stage='finish',type='milling',small_place_checked=True,
               combined_small_passes=True,stage_passes=[{'stage':'rough'},{'stage':'finish'}])]
    totals=planner.machine_totals(rows,{'rapid_fraction':0,'tool_change_min':.4})
    assert totals['tool_count']==1
    assert {row['tool_piece_slot'] for row in rows}=={'small:shared_small'}

def test_depth_sensitive_setup_keeps_faster_checked_ownership(tmp_path,monkeypatch):
    from motor_ai_sim.machining import model_tools
    monkeypatch.setattr(model_tools,'select_model_routes',selector.select_model_routes)
    data,check,model,witness,rates,big,small=fixture(tmp_path)
    model['faces'].append({'face':3,'type':'Plane','normal':[0,1,0]})
    witness={'faces':np.array([1,2,3]),'areas':np.array([1000.,100.,.1]),
             'cutter':np.array([0,1,1]),'setup':np.array([0,1,1])}
    check['strategy']=[{'setup':'S1','faces':[2],'depth_mm':5.},
                       {'setup':'S2','faces':[2,3],'depth_mm':1.}]
    np.savez(tmp_path/'tool_reach.npz',**{
        '0_0':np.packbits([True,False,False]),
        '0_1':np.packbits([False,True,False]),
        '1_1':np.packbits([False,True,True])})
    data['stock_variants'][0]['estimate']['milling_removed_volume_mm3']=10000.
    result=planner.add_machine_routes(data,check,model,witness,tmp_path,rates)
    route=next(r for r in result['machine_routes'] if r['id']=='mill')
    assert route['allocation_mode']=='tool_first'
    assert result['milling_assignment_audit']['allocation_mode']=='tool_first'
    assert route['milling_assignment_audit']['allocation_mode']==route['allocation_mode']
    assert route['totals']['total_min']<=1.15*route['fastest_checked_machine_min']+1e-8
    assert route['milling_assignment_audit']['dropped_area_mm2']==0
    assert route['milling_assignment_audit']['dropped_volume_mm3']==0
