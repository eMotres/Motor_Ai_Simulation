"""Catalogue enrichment and bounded measured cutter-set selection."""
import copy
from motor_ai_sim.machining.planner.intermediate_cutters import with_intermediates, simplify_intermediates, cutter_set
from motor_ai_sim.machining.planner.path_routes import retime_frontiers, order_milling_stages
from motor_ai_sim.machining.planner.planning import mill_time


def fixture():
    rates={'material':'6061 aluminium','roughing':{'rest_skin_mm':.15},'milling':{
        'vc_m_min':250.,'rpm_cap':18000.,'teeth':3,'fz_mm':.035,'ap_D_fraction':.6,
        'ap_cap_mm':6.,'ae_D_fraction':.15,'finish_feed_fraction':.75,'finish_stepover_D_fraction':.15}}
    tools=[dict(name=f'D{d}',catalogue_id=f't{d}',kind='endmill',diameter=d,corner_radius=0,
                flute_length=d*2,reach=d*2,stickout=d*6,vc_m_min=120,fz_mm=.02,teeth=3,
                cutting_source='test catalogue',collet_size=d) for d in (6,4,3)]
    setups=[dict(id=s,direction=[0,0,1],cutter_coverage=[dict(cutter=t['name'],reachable_area_mm2=20,
            needed_stickout_mm=t['reach']+1,needs_slim_nut=True) for t in tools]) for s in ('S1','S2')]
    ops=[dict(id=f'{s}{d}{kind}',type=kind,setup=s,machine='mill',diameter_mm=d,catalogue_id=f't{d}',
              tool=f'D{d}',regions=['R1'],surface_faces=[1],automatic_path_key='stale')
         for s in ('S1','S2') for kind in ('roughing','milling') for d in (12,2)]
    candidate=dict(operations=ops,totals=dict(total_min=10,tool_count=2,complete=True),coverage_complete=True)
    part=dict(id='p',process_tools=tools,setups=setups,selected_machine_route='mill',
              machine_routes=[dict(id='mill',feasible=True,**copy.deepcopy(candidate),candidate_frontier=[candidate])])
    return part,candidate,rates


def test_checked_intermediates_use_planner_rates_and_holding_for_both_stages():
    part,base,rates=fixture();saved=copy.deepcopy(base)
    enriched=with_intermediates(part,base,rates);order_milling_stages(enriched['operations'])
    assert base==saved
    assert len(enriched['intermediate_cutters'])==6
    assert [o['setup'] for o in enriched['operations']]==['S1']*10+['S2']*10
    for s in ('S1','S2'):
        for kind in ('roughing','milling'):
            assert [o['diameter_mm'] for o in enriched['operations'] if o['setup']==s and o['type']==kind]==[12,6,4,3,2]
    for op in enriched['operations']:
        assert 'automatic_path_key' not in op
        if not op.get('intermediate_cutter'): continue
        tool=next(t for t in part['process_tools'] if t['catalogue_id']==op['catalogue_id'])
        expected=mill_time(0,0,tool['diameter'],rates,tool,mode=op['stage'])
        assert all(op[k]==expected[k] for k in ('rpm','feed_mm_min','ap_mm','ae_mm','cutting_source'))
        assert op['needed_stickout_mm']==tool['reach']+1 and op['needs_slim_nut']


def test_no_unchecked_unstocked_or_unsupported_tool_is_inserted():
    part,base,rates=fixture()
    part['process_tools'][0]['stickout']=1
    part['process_tools'][1]['catalogue_id']=None
    for setup in part['setups']: setup['cutter_coverage'][2]['refused_beyond_8D']=True
    assert not with_intermediates(part,base,rates)['intermediate_cutters']
    part,base,rates=fixture()
    for op in base['operations']:
        if op['diameter_mm']==2: op['diameter_mm']=6
    assert not with_intermediates(part,base,rates)['intermediate_cutters']  # exactly half: no gap


def measured_candidate(large_cells=10):
    return dict(totals=dict(total_min=100),operations=[
        dict(type='roughing',setup='S1',catalogue_id='inserted',intermediate_cutter=True,
             diameter_mm=4,removed_cells=large_cells,cutting_min=10,total_min=12),
        dict(type='roughing',setup='S1',catalogue_id='original',diameter_mm=2,
             removed_cells=100,cutting_min=100,total_min=102)])


def test_sequential_cell_estimates_keep_materially_helpful_tools_and_originals():
    candidate=measured_candidate();before=copy.deepcopy(candidate)
    simpler=simplify_intermediates(candidate)
    assert candidate==before
    assert [o['catalogue_id'] for o in simpler['operations']]==['original']
    assert simpler['intermediate_pruning_estimates'][0]['estimated_increase_min']==-2
    assert simplify_intermediates(measured_candidate(50)) is None


def test_each_machine_class_reserved_four_set_limit_and_actual_pruning_cap():
    part,base,rates=fixture()
    lathe=copy.deepcopy(part['machine_routes'][0]);lathe['id']='lathe_mill'
    part['machine_routes'].append(lathe)
    observed=[]
    def evaluate(trial):
        route=next(r for r in trial['machine_routes'] if r['id']==trial['selected_machine_route'])
        observed.append((route['id'],cutter_set(route)))
        inserted=any(o.get('intermediate_cutter') for o in route['operations'])
        for op in route['operations']:
            op.update(path_time_source='test measured',removed_cells=1,cutting_min=.1,total_min=.2)
        route['totals'].update(total_min=100 if inserted else 200,
                               tool_count=len({o['catalogue_id'] for o in route['operations']}))
    retime_frontiers(part,evaluate,rates)
    assert [r for r,_ in observed]==['mill','mill','lathe_mill','lathe_mill']
    assert [row['phase'] for row in part['path_route_timing']['evaluations']]==['enriched','pruned intermediates']*2
    assert len(observed)==4 and len(set(observed))==4
    assert all(r['totals']['total_min']==100 for r in part['machine_routes'])
    assert part['cutter_selection']['selected_machine_min']==100


def test_small_final_cutter_variants_share_a_search_slot():
    a=dict(operations=[dict(type='roughing',setup='S1',diameter_mm=1)])
    b=copy.deepcopy(a);b['operations'][0]['diameter_mm']=1.5
    assert cutter_set(a)==cutter_set(b)


def test_pruning_restores_previously_empty_operations_before_retiming():
    measured=measured_candidate()
    omitted=dict(type='milling',setup='S1',catalogue_id='original',diameter_mm=2,
                 automatic_path_key='stale-empty-path')
    inputs=copy.deepcopy(measured['operations'])+[omitted]
    simpler=simplify_intermediates(measured,input_operations=inputs)
    assert [(o['catalogue_id'],o['type']) for o in simpler['operations']]==[
        ('original','roughing'),('original','milling')]
    assert all('automatic_path_key' not in o for o in simpler['operations'])
    # A previously empty original operation still owns its physical article.
    inputs.append(dict(type='milling',setup='S2',catalogue_id='inserted',diameter_mm=4))
    assert simplify_intermediates(measured,input_operations=inputs) is None
