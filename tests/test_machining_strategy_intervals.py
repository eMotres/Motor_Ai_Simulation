"""Tiny estimated times must not transfer removed cells to another operation."""
import base64,copy,zlib
from dataclasses import asdict
import numpy as np
from motor_ai_sim.machining.checker.kernel import Cutter,Dexel
from motor_ai_sim.machining.process.fields import populate_replay
from motor_ai_sim.machining.process.build import route_signature


def test_tiny_operation_has_its_own_stock_and_selected_plan_rebuilds_stably():
    grid=Dexel(np.eye(3),np.array([.1,.1]),.2,np.zeros((16,16),np.float32),0.,0.)
    cutter=asdict(Cutter('D1',1.,flute_length=2.,shank_diameter=1.,stickout=3.,reach=2.,holder_steps=[(2.,0.)],catalogue_id='C1'))
    sources=[dict(id=f'M{i}',type='milling',stage='finish',setup='S1',tool='D1',catalogue_id='C1',
                  cutting_min=minutes,feed_mm_min=600.,diameter_mm=1.,ae_mm=.4) for i,minutes in enumerate([1e-12,100.],1)]
    part={'fixed_strategies':True,'selected_machine_route':'mill','machine_routes':[{'id':'mill','stock_variant':'box','operations':sources}],
          '_strategy_reference_cache':{},
          'stock_variants':[{'id':'box','stock':{'bbox_mm':[[0,0,0],[3,3,1]]}}],'process_tools':[cutter],'geometry':{'volume_mm3':1.}}
    def replay():
        current=part['machine_routes'][0]['operations']
        payload={'operations':[dict(id=o['id'],stage='finish',cutting_minutes=o['cutting_min'],path=[],tool={'catalogue_id':'C1'}) for o in current],
                 'calculation':{'volume_check':{}},'limits':[],'verdict':{}}
        populate_replay(payload,part,{'input':{'stock_bbox_mm':[[0,0,0],[3,3,1]]}},[{'id':'S1','grid':grid}],
                        {'volume_mm3':1.,'bbox_mm':[[0,0,0],[3,3,1]]},{},{},pitch_mm=.2)
        return payload
    first=replay();signature=route_signature(part)
    a,b=first['operations']
    assert a['time_end_tick']-a['time_start_tick']>=2
    assert a['removed_cells']>0 and b['removed_cells']==0
    raw=np.frombuffer(zlib.decompress(base64.b64decode(first['stock']['removed_at_base64'])),dtype='<u2')
    gone=raw[raw!=65535]
    assert np.all((gone>=a['time_start_tick'])&(gone<a['time_end_tick']))
    second=replay()
    assert route_signature(part)==signature
    assert second['stock']['removed_at_base64']==first['stock']['removed_at_base64']
    assert second['operations'][0]['total_minutes']==a['total_minutes']
    part['_prune_empty_strategy_operations']=True
    third=replay()
    current=part['machine_routes'][0]['operations']
    assert len(current)==len(third['operations'])==1
    assert third['operations'][0]['id']==current[0]['id']
    assert third['operations'][0]['total_minutes']==current[0]['total_min']
    signature=route_signature(part)
    fourth=replay()
    assert route_signature(part)==signature
    assert len(fourth['operations'])==1
