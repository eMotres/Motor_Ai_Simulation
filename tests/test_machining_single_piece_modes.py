"""Round 4 physical cutter and process mode regressions."""
import json
from dataclasses import asdict
from pathlib import Path
import numpy as np
import pytest

from motor_ai_sim.machining.catalogue import seed, select_cutters
from motor_ai_sim.machining.planner.machine_routes import add_machine_routes, machine_totals, merge_operations
from motor_ai_sim.machining.planner.planning import mill_time


def rates():
    path=Path(__import__('motor_ai_sim.machining', fromlist=['x']).__file__).parent/'default_rates.json'
    return json.loads(path.read_text())


def test_one_catalogue_article_is_one_slot_all_diameters_and_modes():
    for diameter in (2.,12.):
        rows=[dict(machine='mill',setup='S1',tool='same',catalogue_id='article',diameter_mm=diameter,
                   type=kind,stage=stage,cutting_min=1.,removed_mm3=volume,finished_area_mm2=area,
                   milling_selection=True,regions=[])
              for kind,stage,volume,area in [('roughing','rough',10.,0.),('milling','finish',.1,2.)]]
        merged=merge_operations(rows)
        totals=machine_totals(merged,{'rapid_fraction':0.,'tool_change_min':.4})
        assert totals['physical_piece_slots']==['article']
        assert totals['tool_count']==totals['rough_tool_count']==totals['finish_tool_count']==1
        assert merged[1]['other_min']==pytest.approx(0.)


def test_finish_assumption_has_distinct_settings_and_no_feed_double_reduction():
    r=rates();r['material']='aluminium';r['machine']={'rpm_max':12000.,'spindle_power_kw':50.}
    tool={'vc_m_min':180.,'fz_mm':.04,'teeth':3,'cutting_source':'maker rough data'}
    rough=mill_time(0,0,12.,r,tool,mode='rough')
    finish=mill_time(0,0,12.,r,tool,mode='finish')
    assert finish['rpm']==rough['rpm'] and finish['feed_mm_min']<rough['feed_mm_min']
    assert finish['ap_mm']<rough['ap_mm'] and finish['ae_mm']<=rough['ae_mm']
    assert finish['feed_mm_min']==pytest.approx(rough['feed_mm_min']*r['milling']['finish_feed_fraction'])
    assert finish['cutting_data_assumed'] and 'assumed finish' in finish['cutting_source']
    assert finish['finish_rate_mm2_min']==pytest.approx(finish['feed_mm_min']*finish['ae_mm'])


def test_checked_side_rest_uses_rough_mode_and_conserves_stock(tmp_path):
    catalogue=seed();selected=select_cutters(catalogue,'aluminium')
    big=next(t for t in selected if t.diameter==12 and t.corner_radius==0)
    small=next(t for t in selected if t.diameter==2 and t.corner_radius==0)
    tools=[asdict(big),asdict(small)]
    setups=[{'id':'S1','direction':[0,0,1],'cutter_coverage':[{'cutter':t.name} for t in (big,small)]},
            {'id':'S2','direction':[1,0,0],'cutter_coverage':[{'cutter':small.name}]}]
    check={'catalogue_snapshot':catalogue,'input':{'cutters':tools},'setups':setups,
           'turning':{'axis':[0,0,1],'axis_origin_mm':[0,0,0]},'declared_threads':[],
           'strategy':[{'setup':'S2','faces':[2],'depth_mm':4.}]}
    witness={'faces':np.array([1,2]),'areas':np.array([1000.,.25]),
             'cutter':np.array([0,1]),'setup':np.array([0,1])}
    np.savez(tmp_path/'tool_reach.npz',**{'0_0':np.packbits([True,False]),
        '0_1':np.packbits([True,False]),'1_1':np.packbits([True,True])})
    data={'stock_variants':[{'id':'box_milling','stock':{'turned_faces':[]},'route':[],
           'estimate':{'milling_removed_volume_mm3':10000.}}],
          'process_tools':tools,'issues':[],
          'regions':[{'id':'R1','setup':'S2','cutter':small.name,'faces':[2]}]}
    r=rates();r['machine']=catalogue['machine']
    out=add_machine_routes(data,check,{'faces':[{'face':1,'type':'Plane','normal':[0,0,1]},
        {'face':2,'type':'Plane','normal':[0,1,0]}]},witness,tmp_path,r)
    route=next(x for x in out['machine_routes'] if x['id']=='mill')
    audit=route['milling_assignment_audit']
    assert audit['dropped_area_mm2']==audit['dropped_volume_mm3']==0.
    assert audit['assigned_removed_mm3']==pytest.approx(audit['stock_budget_mm3'])
    side=[o for o in route['operations'] if o['setup']=='S2' and o.get('milling_selection')]
    assert [o['stage'] for o in side]==['rough','finish']
    assert side[0]['removed_mm3']>0 and side[0]['finished_area_mm2']==0
    assert side[1]['removed_mm3']<side[0]['removed_mm3'] and side[1]['finished_area_mm2']==pytest.approx(.25)
    assert side[0]['tool_piece_slot']==side[1]['tool_piece_slot']==small.catalogue_id
    assert side[0]['remaining_stock_after_mm']==side[1]['remaining_stock_before_mm']
    assert side[1]['remaining_stock_after_mm']==0


def test_descending_rough_order_and_true_exchange_accounting():
    base=dict(machine='mill',setup='S1',milling_selection=True,cutting_min=1.,
              removed_mm3=1.,finished_area_mm2=0.,regions=[])
    rows=[dict(base,type='milling',stage='finish',tool='big',catalogue_id='big',diameter_mm=12.),
          dict(base,type='roughing',stage='rough',tool='small',catalogue_id='small',diameter_mm=2.),
          dict(base,type='roughing',stage='rough',tool='big',catalogue_id='big',diameter_mm=12.),
          dict(base,type='milling',stage='finish',tool='small',catalogue_id='small',diameter_mm=2.)]
    ordered=merge_operations(rows)
    assert [(o['stage'],o['tool']) for o in ordered]==[
        ('rough','big'),('rough','small'),('finish','big'),('finish','small')]
    totals=machine_totals(ordered,{'rapid_fraction':0.,'tool_change_min':.4})
    assert totals['tool_count']==2
    assert [o['tool_change_min'] for o in ordered]==pytest.approx([.4,.4,.4,.4])


def test_legacy_and_turning_modes_reuse_one_article():
    rows=[dict(machine='lathe',setup='T1',tool='TURN_OD',type='turning_rough',stage='rough',
               cutting_min=2.,removed_mm3=10.,finished_area_mm2=0.),
          dict(machine='lathe',setup='T1',tool='TURN_OD',type='turning_finish',stage='finish',
               cutting_min=1.,removed_mm3=.1,finished_area_mm2=2.)]
    totals=machine_totals(rows,{'rapid_fraction':0.,'tool_change_min':.4})
    assert totals['tool_count']==1
    assert rows[0]['tool_piece_slot']==rows[1]['tool_piece_slot']=='TURN_OD'
    assert rows[1]['tool_change_min']==0.

    # An unselected turning route that actually needs OD and boring tools
    # remains two physical inserts, even though each insert serves both modes.
    unknown=[dict(machine='lathe',setup='T1',type='turning',stage=stage,tool=None,
                  cutting_min=1.,tool_slots=['unselected:external turning','unselected:boring'])
             for stage in ('rough','finish')]
    missing=machine_totals(unknown,{'rapid_fraction':0.,'tool_change_min':.4})
    assert missing['tool_count']==2


def test_same_cutter_stays_loaded_across_setups_but_lathe_has_own_spindle():
    rows=[dict(machine='mill',setup='S1',tool='A',catalogue_id='A',stage='rough',cutting_min=1.),
          dict(machine='mill',setup='S2',tool='A',catalogue_id='A',stage='finish',cutting_min=1.),
          dict(machine='lathe',setup='T1',tool='A',catalogue_id='A',stage='rough',cutting_min=1.),
          dict(machine='mill',setup='S3',tool='A',catalogue_id='A',stage='finish',cutting_min=1.)]
    machine_totals(rows,{'rapid_fraction':0.,'tool_change_min':.4})
    assert [r['tool_change_min'] for r in rows]==pytest.approx([.4,0.,.4,0.])


def test_generic_engraving_tool_is_unknown_without_changing_operation_or_time():
    base=dict(machine='mill',setup='S1',type='engraving',stage='other',
              tool='Engraving cutter / laser',cutting_min=1.25)
    generic=[dict(base)]
    selected=[dict(base,catalogue_id='catalogue-engraver')]
    machine={'rapid_fraction':0.,'tool_change_min':.4}
    unknown=machine_totals(generic,machine)
    known=machine_totals(selected,machine)
    assert unknown['tool_count']==known['tool_count']==1
    assert unknown['missing_tool_count']==1 and known['missing_tool_count']==0
    assert unknown['total_min']==known['total_min']
    assert generic[0]['tool_slots']==['Engraving cutter / laser']
    assert selected[0]['tool_slots']==['catalogue-engraver']
    assert generic[0]['cutting_min']==selected[0]['cutting_min']==1.25
