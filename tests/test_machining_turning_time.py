"""Turning uses declared chip load, existing power limits and one motion clock."""
import copy
import json
from pathlib import Path
import pytest
from motor_ai_sim.machining.planner.turning_feed import turning_feed
from motor_ai_sim.machining.process.turning_time import apply_turning_time
from motor_ai_sim.machining.process.strategy_replay import finalize_path_times


def rates():
    from motor_ai_sim.machining import planner
    return json.loads((Path(planner.__file__).parent.parent/'default_rates.json').read_text())


@pytest.mark.parametrize('material,internal,expected', [('6061 aluminium',False,.15),('6061 aluminium',True,.10),('steel',False,.10),('POM',False,.10)])
def test_old_rates_get_explicit_rough_feed_defaults(material,internal,expected):
    r=rates();r['material']=material
    r['turning'].pop('rough_feed_mm_rev');r['turning'].pop('bore_feed_mm_rev')
    feed=turning_feed(r,{'spindle_power_kw':100},80,internal=internal)
    assert feed['feed_mm_rev']==expected
    assert feed['feed_mm_min']==pytest.approx(feed['rpm']*expected)
    assert feed['ap_mm']==1.5 and feed['effective_vc_m_min']==pytest.approx(150)


def test_declared_feed_and_rpm_cap_are_preserved_unless_power_requires_reduction():
    r=rates();r['turning']['rough_feed_mm_rev']=.23
    free=turning_feed(r,{'spindle_power_kw':100,'rpm_max':300},80)
    assert free['feed_mm_rev']==.23 and free['rpm']==300
    capped=turning_feed(r,{'spindle_power_kw':.02,'rpm_max':300},80)
    assert capped['power_kw']==pytest.approx(.02)
    assert capped['feed_mm_rev']<free['feed_mm_rev']
    assert capped['rpm']==free['rpm'] and capped['ap_mm']==free['ap_mm']
    finish=turning_feed(r,{'spindle_power_kw':100},80,finish=True)
    assert finish['feed_mm_rev']==r['turning']['finish_feed_mm_rev']
    assert finish['ap_mm']==r['turning']['radial_stock_left_mm']


def test_stored_path_counts_cut_entries_rapids_and_fixed_allowances_once():
    # 5 mm profile, 1 mm retract, 10 mm rapid, 1 mm feed entry, 5 mm profile.
    path=[dict(x=x,y=0,z=z,kind=kind) for x,z,kind in
          [(0,0,'cut'),(0,5,'cut'),(1,5,'retract'),(1,-5,'rapid'),(0,-5,'cut'),(0,0,'cut')]]
    source=dict(id='old',type='turning_rough',setup='T1',machine='lathe',stage='rough',tool='insert',cutting_min=99,feed_mm_min=60)
    op=dict(id='old',kind='turning_rough',path=path,feed_mm_min=60,turning_time_mismatch={})
    geometry=copy.deepcopy(path)
    assert apply_turning_time(source,op)
    assert op['path']==geometry and 'turning_time_mismatch' not in op
    assert source['cutting_min']==pytest.approx(11/60)
    assert source['rapid_min']==pytest.approx(.3/60)
    part=dict(selected_machine_route='lathe',machine_routes=[dict(id='lathe',operations=[source])])
    payload=dict(operations=[op])
    for _ in range(2):
        finalize_path_times(part,payload,dict(machine={'tool_change_min':.4}))
        assert op['overhead_minutes']==pytest.approx(2.4)
        assert op['total_minutes']==pytest.approx(11.3/60+2.4)
        assert part['machine_routes'][0]['totals']['total_min']==op['total_minutes']
        assert source['total_min']==op['total_minutes']


def test_missing_path_does_not_claim_measured_time():
    source=dict(cutting_min=2)
    assert not apply_turning_time(source,dict(path=[],feed_mm_min=10))
    assert source==dict(cutting_min=2)


def test_lathe_only_route_is_timed_before_route_choice():
    from motor_ai_sim.machining.planner.path_routes import retime_frontiers
    source=dict(type='turning_rough',setup='T1',machine='lathe',tool='insert',cutting_min=1)
    part=dict(id='p',machine_routes=[dict(id='lathe',feasible=True,operations=[source],totals=dict(total_min=1,tool_count=1))])
    called=[]
    def evaluate(trial):
        called.append(trial['selected_machine_route'])
        route=trial['machine_routes'][0]
        route['totals']['total_min']=12.
        route['operations'][0]['path_time_source']='stored turning polyline'
    retime_frontiers(part,evaluate,rates())
    assert called==['lathe']
    assert part['machine_routes'][0]['totals']['total_min']==12.
