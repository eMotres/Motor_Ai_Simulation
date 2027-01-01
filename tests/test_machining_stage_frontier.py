"""Behavioral checks for catalogue choice and distinct cutting pieces."""
from functools import reduce
import pytest

from motor_ai_sim.machining.planner.machine_routes import (
    _annotate_stages, add_machine_routes, cover_candidates, machine_totals, merge_operations,
)


def _rates():
    return {'roughing': {'rest_skin_mm': .15},
            'turning': {'finish_area_mm2_min': 100.,'radial_stock_left_mm':.3}}


def test_complete_cover_chooses_one_catalogue_type_within_time_budget():
    coverage = {'large': 0b011, 'corner': 0b100, 'universal': 0b111}
    time = {frozenset(('large', 'corner')): 10.,
            frozenset(('universal',)): 11.}
    candidates, proven = cover_candidates(coverage, lambda s: time.get(frozenset(s), 100.))
    assert proven
    fastest = candidates[0][1]
    admissible = [s for s, minutes in candidates if minutes <= fastest * 1.15]
    assert min(admissible, key=len) == ['universal']


def test_large_catalogue_still_offers_reduced_checked_covers():
    coverage = {f'small-{i}': 1 << i for i in range(10)}
    coverage['universal'] = (1 << 10) - 1
    candidates, proven = cover_candidates(coverage, lambda s: float(len(s)))
    assert not proven
    assert any(selection == ['universal'] for selection, _ in candidates)
    assert all(reduce(int.__or__,
               (coverage[key] for key in selection), 0) == (1 << 10) - 1
               for selection, _ in candidates)


def test_rough_and_finish_use_distinct_physical_pieces_and_no_rough_finish_area():
    base = dict(type='milling', machine='mill', setup='S1', tool='D4',
                catalogue_id='CAT-D4', cutting_min=5., removed_mm3=20.,
                finished_area_mm2=30., mrr_mm3_min=10.,
                finish_rate_mm2_min=10., regions=[], milling_selection=True)
    rows = merge_operations(_annotate_stages([base], _rates()))
    totals = machine_totals(rows, {'rapid_fraction': 0., 'tool_change_min': .4}, 2.)
    assert {row['stage'] for row in rows} == {'rough', 'finish'}
    assert next(row for row in rows if row['stage'] == 'rough')['finished_area_mm2'] == 0
    assert totals['milling_cutter_count'] == 1
    assert totals['tool_count'] == 1
    assert totals['tool_allowance_min'] == pytest.approx(2.)
    assert totals['rough_tool_count'] == totals['finish_tool_count'] == 1
    assert 'roughing.rest_skin_mm' in next(row for row in rows if row['stage'] == 'finish')['allowance_source']


def test_turning_split_preserves_cutting_time():
    base = dict(type='turning', machine='lathe', setup='T1', tool='TURN_OD',
                cutting_min=12., removed_mm3=100., finished_area_mm2=200.)
    rows = _annotate_stages([base], _rates())
    assert [row['stage'] for row in rows] == ['rough', 'finish']
    assert sum(row['cutting_min'] for row in rows) == pytest.approx(12.)
    assert rows[0]['finished_area_mm2'] == 0
    assert rows[1]['removed_mm3'] == 0
    # One insert turns rough and finish: separate pieces are for milling cutters.
    assert rows[0].get('tool_slots') == rows[1].get('tool_slots')


@pytest.mark.parametrize('volume,area,stage',[(10.,0.,'rough'),(0.,10.,'finish')])
def test_unspecified_single_purpose_turning_stage_is_inferred(volume,area,stage):
    row=dict(type='turning',machine='lathe',setup='T1',tool='TURN_OD',
             cutting_min=1.,removed_mm3=volume,finished_area_mm2=area)
    staged=_annotate_stages([row],_rates())
    assert len(staged)==1
    assert staged[0]['stage']==stage
    assert staged[0].get('tool_slots',['TURN_OD'])==['TURN_OD']


def test_planned_milling_finisher_removes_only_active_skin(tmp_path):
    import json
    from dataclasses import asdict
    from pathlib import Path
    import numpy as np
    from motor_ai_sim.machining.catalogue import seed, select_cutters

    catalogue=seed(); cutters=select_cutters(catalogue,'aluminium')
    large=next(tool for tool in cutters if tool.diameter==12 and tool.corner_radius==0)
    small=next(tool for tool in cutters if tool.diameter==2 and tool.corner_radius==0)
    records=[asdict(large),asdict(small)]
    setup={'id':'S1','direction':[0,0,1],
           'cutter_coverage':[{'cutter':tool.name} for tool in (large,small)]}
    check={'catalogue_snapshot':catalogue,'input':{'cutters':records},
           'setups':[setup],'strategy':[],
           'turning':{'axis':[0,0,1],'axis_origin_mm':[0,0,0]},
           'declared_threads':[]}
    witness={'faces':np.array([1,2]),'areas':np.array([1000.,1.]),
             'cutter':np.array([0,1]),'setup':np.array([0,0])}
    np.savez(tmp_path/'tool_reach.npz',**{
        '0_0':np.packbits([True,False]),'0_1':np.packbits([True,True])})
    data={'stock_variants':[{'id':'box_milling','stock':{'turned_faces':[]},
                             'route':[],'estimate':{'milling_removed_volume_mm3':100000.}}],
          'process_tools':records,'issues':[],'regions':[]}
    model={'faces':[{'face':1,'type':'Plane','normal':[0,0,1]},
                    {'face':2,'type':'Cylinder','internal':True,'radius_mm':1.,
                     'axis':[0,0,1],'axis_origin_mm':[0,0,0],
                     'u_span_rad':np.pi/2}]}
    rates=json.loads((Path(__import__('motor_ai_sim.machining', fromlist=['x']).__file__).parent/'default_rates.json').read_text())
    rates['machine']=catalogue['machine'];rates['roughing']['rest_skin_mm']=.2
    result=add_machine_routes(data,check,model,witness,tmp_path,rates)
    route=next(row for row in result['machine_routes'] if row['id']=='mill')
    assert sum(op.get('removed_mm3') or 0 for op in route['operations'])==pytest.approx(100000.)
    for op in route['operations']:
        if op['stage']=='rough':assert not op.get('finished_area_mm2')
        if op['stage']=='finish':
            assert (op.get('removed_mm3') or 0)<=.2*(op.get('finished_area_mm2') or 0)+1e-8
            assert op['allowance_mm']==.2
    assert route['candidate_frontier']
    assert result['part_cutter_optimization']['different_cutters']<=2


@pytest.mark.parametrize('stage,volume,area', [('rough',20.,0.),('finish',0.,10.)])
def test_stock_turning_stage_survives_machine_conversion(tmp_path,stage,volume,area):
    import json
    from pathlib import Path
    import numpy as np
    from motor_ai_sim.machining.catalogue import seed

    catalogue=seed()
    op={'id':'O1','type':'turning','stage':stage,'tool_piece':stage,
        'included':True,'setup':'T1','side_up':None,'tool':'TURN_OD','regions':[],
        'basis':{'cutting_min':1.,'outside_volume_mm3':volume,
                 'bore_volume_mm3':0.,'finish_area_mm2':area},
        'allowance_mm':.3 if stage=='finish' else None,
        'allowance_source':'active material rates (turning.radial_stock_left_mm); default_rates.json assumption' if stage=='finish' else None}
    data={'stock_variants':[{'id':'round_turn_mill','stock':{'turned_faces':[]},
                             'route':[op],'estimate':{'milling_removed_volume_mm3':0.}}],
          'process_tools':[],'issues':[],'regions':[]}
    check={'catalogue_snapshot':catalogue,'input':{'cutters':[]},
           'setups':[],'turning':{'axis':[0,0,1],'axis_origin_mm':[0,0,0]},
           'declared_threads':[]}
    witness={'faces':np.array([],dtype=int),'areas':np.array([]),
             'cutter':np.array([],dtype=int),'setup':np.array([],dtype=int)}
    rates=json.loads((Path(__import__('motor_ai_sim.machining', fromlist=['x']).__file__).parent/'default_rates.json').read_text())
    rates['machine']=catalogue['machine']
    result=add_machine_routes(data,check,{'faces':[]},witness,tmp_path,rates)
    route=next(row for row in result['machine_routes'] if row['id']=='lathe')
    turning=[row for row in route['operations'] if row['type']=='turning']
    assert len(turning)==1
    assert turning[0]['stage']==stage
    assert turning[0]['tool_piece']==stage
    assert turning[0]['cutting_min']==pytest.approx(1.)
    assert turning[0]['finished_area_mm2']==area
    assert turning[0]['removed_mm3']==volume
    assert not turning[0]['tool_slots'][0].endswith(':'+stage)
def test_legacy_mixed_pass_without_rates_stays_unverified_without_double_counting():
    from motor_ai_sim.machining.planner.machine_routes import _annotate_stages, machine_totals
    operations = [{"id": "legacy", "type": "milling", "setup": "S1", "tool": "cutter",
                   "removed_mm3": 3., "finished_area_mm2": 5., "cutting_min": 2.}]
    staged = _annotate_stages(operations, {})
    assert len(staged) == 1
    assert staged[0]["stage"] == "other"
    assert staged[0]["stage_review_required"]
    totals = machine_totals(staged, {})
    assert totals["cutting_min"] == 2.
    assert not totals["complete"]
