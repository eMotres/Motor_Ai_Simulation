"""Route selection consumes measured path totals, never stale frontier times."""
import copy
import runpy
from pathlib import Path
fixtures=runpy.run_path(str(Path(__file__).with_name('test_machining_model_tool_sets.py')))
part,candidate=fixtures['part'],fixtures['candidate']
from motor_ai_sim.machining.planner.path_routes import retime_frontiers,refresh_path_cost


def test_actual_times_replace_estimates_before_fifteen_percent_selection():
    item=part('p',candidate('slow',1.),candidate('fast',10.))
    measured=[]
    def evaluate(trial):
        assert trial['_strategy_timing_only']
        route=trial['machine_routes'][0]
        tool=route['operations'][0]['catalogue_id']
        route['totals']['total_min']={'slow':40.,'fast':5.}[tool]
        for operation in route['operations']:
            operation['path_time_source']='timed test path'
        measured.append(tool)
    retime_frontiers(item,evaluate,{})
    route=item['machine_routes'][0]
    assert measured==['slow','fast']
    assert route['operations'][0]['catalogue_id']=='fast'
    assert route['totals']['total_min']==5.
    assert item['cutter_selection']['fastest_machine_min']==5.
    assert item['cutter_selection']['selected_machine_min']==5.
    assert all(c['time_source'].startswith('timed') for c in route['candidate_frontier'])


def test_failed_scoring_never_partially_mutates_the_owned_part():
    item=part('p',candidate('a',1.),candidate('b',2.));before=copy.deepcopy(item)
    def fail(_): raise ValueError('path unavailable')
    try:retime_frontiers(item,fail,{})
    except ValueError:pass
    else:raise AssertionError('missing failure')
    assert item==before


def test_selected_cost_uses_the_same_machine_minutes():
    item={'stock_variants':[{'id':'s','estimate':{}}]}
    route={'stock_variant':'s','totals':{'total_min':30.},'path_cost_basis':{
        'material':2.,'retained_cost':3.,'machine_hourly':60.,'retained_minutes':5.,
        'range_factors':{'low':.7,'high':1.7},'currency':'EUR'}}
    refresh_path_cost(item,route)
    assert route['owner_cost']['process']['nominal']==33.
    assert item['estimate']['minutes']['nominal']==35.


def test_unbuildable_candidate_is_excluded_without_estimated_time_fallback():
    from motor_ai_sim.machining.process.fixed_strategy import PathBudgetExceeded
    item=part('p',candidate('oversize',1.),candidate('available',10.))
    def evaluate(trial):
        route=trial['machine_routes'][0]
        if route['operations'][0]['catalogue_id']=='oversize':
            raise PathBudgetExceeded()
        route['totals']['total_min']=12.
        for operation in route['operations']:
            operation['path_time_source']='timed test path'
    retime_frontiers(item,evaluate,{})
    assert len(item['machine_routes'][0]['candidate_frontier'])==1
    assert item['machine_routes'][0]['path_budget_skipped_candidates']==[0]
    assert item['cutter_selection']['fastest_machine_min']==12.


def test_scoring_is_capped_and_shares_reference_and_orders_each_stage():
    from motor_ai_sim.machining.planner.path_routes import order_milling_stages
    operations=[dict(setup='S1',type=t,diameter_mm=d) for t,d in
                [('milling',2),('roughing',3),('milling',12),('roughing',12)]]
    order_milling_stages(operations)
    assert [(o['type'],o['diameter_mm']) for o in operations]==[
        ('roughing',12),('roughing',3),('milling',12),('milling',2)]
    item=part('p',*[candidate(str(i),float(i+1)) for i in range(5)])
    references=[]
    def evaluate(trial):
        references.append(trial['_strategy_reference_cache'])
        for operation in trial['machine_routes'][0]['operations']:
            operation['path_time_source']='timed test path'
    retime_frontiers(item,evaluate,{})
    assert len(references)<=4
    assert all(r is references[0] for r in references)
