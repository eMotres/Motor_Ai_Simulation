"""Facing removes the free-end allowance before longitudinal turning."""
import importlib.util
from pathlib import Path
import numpy as np
from motor_ai_sim.machining.process.ancillary import turning_path
from motor_ai_sim.machining.process.turning_face import facing_contact

fixture_path=Path(__file__).with_name('test_machining_process_round6.py')
if not fixture_path.exists():
    fixture_path=Path(__file__).resolve().parents[3]/'app/tests/test_machining_process_round6.py'
spec=importlib.util.spec_from_file_location('round6_fixture',fixture_path)
fixture=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixture)


def test_facing_precedes_longitudinal_passes_at_both_free_ends():
    for setup,free in [('T1',13.),('T2',-1.)]:
        part={'stock':{'form':'round bar','axis':[0,0,1],'origin_mm':[0,0,0],
                       'diameter_mm':8,'length_mm':14,'grip_length_mm':3,'center_mm':[0,0,6]}}
        result={'turning':{'axis':[0,0,1],'axis_origin_mm':[0,0,0]},
                'triangles':fixture._triangles(),'resolution':{'reach_grid_mm':.25}}
        source={'type':'turning_rough','setup':setup,'ap_mm':.5}
        value=turning_path(part,result,source,dict(setup=setup,stage='rough',ap_mm=.5))
        assert value['face_pass_count']==2
        cuts=[p for p in value['path'] if p['kind']=='cut']
        assert all(p['pass_kind']=='face' for p in cuts[:4])
        assert cuts[0]['target_radius_mm']==4 and cuts[1]['target_radius_mm']==0
        assert cuts[4]['pass_kind']=='rough'
        assert free in value['face_allowance_interval_mm']
        # At completion of the facing passes, all radial centres of the
        # allowance disc are gone, while a centre inside CAD is untouched.
        points=np.array([[r,0,z] for z in ([12.25,12.75] if setup=='T1' else [-.75,-.25]) for r in [0.,1.,3.9]]+[[0,0,6.]])
        removed=np.zeros(len(points),bool)
        for index in range(2):
            face=[dict(p,tick=i+10) for i,p in enumerate(cuts) if p['pass_index']==index]
            hit,event=facing_contact(points,np.array(value['axis']),np.zeros(3),face)
            removed|=hit
            assert np.all(event[hit]>=face[0]['tick'])
            assert np.all(event[hit]<=face[-1]['tick'])
        assert removed[:-1].all() and not removed[-1]


def test_no_allowance_keeps_existing_turning_sequence():
    value=fixture._path('T1')
    assert value['face_pass_count']==0
    assert value['path'][0]['pass_kind']=='rough'


def test_replay_removes_each_end_disc_before_rough_profile(monkeypatch):
    import base64,zlib
    from motor_ai_sim.machining.process import fields
    def target_mask(_triangles,grid_origin,shape,pitch):
        z,y,x=np.indices(tuple(reversed(shape)))
        xx=grid_origin[0]+(x+.5)*pitch;yy=grid_origin[1]+(y+.5)*pitch;zz=grid_origin[2]+(z+.5)*pitch
        radius=np.where(zz<4,2.,3.)
        return (zz>=0)&(zz<=12)&(xx*xx+yy*yy<=radius*radius)
    monkeypatch.setattr(fields,'_target_mask',target_mask)
    sources=[dict(id=f'{setup}{stage}',type='turning_'+stage,setup=setup,stage=stage,ap_mm=.5,cutting_min=1.)
             for setup in ('T1','T2') for stage in ('rough','finish')]
    part={'selected_machine_route':'lathe','machine_routes':[{'id':'lathe','stock_variant':'round','operations':sources}],
          'stock_variants':[{'id':'round','stock':{'form':'round bar','axis':[0,0,1],'origin_mm':[0,0,0],
              'diameter_mm':8,'length_mm':14,'grip_length_mm':3}}],
          'stock':{'grip_length_mm':3},'geometry':{'volume_mm3':250.,'bbox_mm':[[-3,-3,0],[3,3,12]]}}
    payload={'operations':[dict(id=s['id'],setup=s['setup'],stage=s['stage'],cutting_minutes=1.,path=[],tool={}) for s in sources],
             'calculation':{'volume_check':{}},'limits':[],'verdict':{}}
    result={'turning':{'axis':[0,0,1],'axis_origin_mm':[0,0,0]},'input':{'stock_bbox_mm':[[-4,-4,-1],[4,4,13]]},
            'resolution':{'reach_grid_mm':.25}}
    fields.populate_replay(payload,part,result,[{'id':'T1'},{'id':'T2'}],{'volume_mm3':250.},{},
                           {'turning':{'radial_stock_left_mm':.2}},triangles=fixture._triangles(),pitch_mm=.5)
    stock=payload['stock'];shape=tuple(reversed(stock['shape']));origin=np.array(stock['origin_mm']);pitch=stock['pitch_mm']
    removed=np.frombuffer(zlib.decompress(base64.b64decode(stock['removed_at_base64'])),dtype='<u2').reshape(shape)
    z,y,x=np.indices(shape);xx=origin[0]+(x+.5)*pitch;yy=origin[1]+(y+.5)*pitch;zz=origin[2]+(z+.5)*pitch
    for op in (payload['operations'][0],payload['operations'][2]):
        disc=(xx*xx+yy*yy<16)&((zz>12) if op['setup']=='T1' else (zz<0))
        first_profile=next(p['tick'] for p in op['path'] if p.get('pass_kind')=='rough' and p['kind']=='cut')
        assert disc.any()
        assert np.all((removed[disc]>=op['time_start_tick'])&(removed[disc]<first_profile))
    target=target_mask(None,origin,stock['shape'],pitch)
    assert np.all(removed[target]==65535)
