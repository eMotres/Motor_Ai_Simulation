"""Round-five geometry equivalence and publish-before-replay contracts."""
import numpy as np
from motor_ai_sim.machining.process.turning import slab_profile
from motor_ai_sim.machining.storage import atomic_json, read_json
from motor_ai_sim.machining import worker
import importlib.util
from pathlib import Path
_spec=importlib.util.spec_from_file_location('queue_fixture',Path(__file__).with_name('test_machining_worker_queue.py'))
_queue=importlib.util.module_from_spec(_spec);_spec.loader.exec_module(_queue)
_fixture,_extract=_queue._fixture,_queue._extract


def reference(triangles, axis, pitch):
    levels=triangles@axis
    centres=[];radii=[]
    for i in range(int(np.floor(levels.min()/pitch)),int(np.floor(levels.max()/pitch))+1):
        low,high=i*pitch,(i+1)*pitch;points=[]
        for tri,z in zip(triangles,levels):
            points.extend(tri[(z>=low-1e-10)&(z<=high+1e-10)])
            for a,b in ((0,1),(1,2),(2,0)):
                if abs(z[b]-z[a])<=1e-12:continue
                for boundary in (low,high):
                    if min(z[a],z[b])-1e-10<=boundary<=max(z[a],z[b])+1e-10:
                        f=np.clip((boundary-z[a])/(z[b]-z[a]),0,1)
                        points.append(tri[a]+f*(tri[b]-tri[a]))
        if points:
            p=np.asarray(points);centres.append((i+.5)*pitch)
            radii.append(np.linalg.norm(p-(p@axis)[:,None]*axis,axis=1).max())
    return centres,radii


def test_vectorized_profile_matches_closed_slab_clipping_at_both_axis_signs():
    rng=np.random.default_rng(16);triangles=rng.uniform(-2,2,(45,3,3))
    for axis in (np.array([0.,0.,1.]),np.array([0.,0.,-1.]),np.array([1.,2.,3.])/np.sqrt(14)):
        got=slab_profile(triangles,triangles@axis,axis,.2)
        wanted=reference(triangles,axis,.2)
        np.testing.assert_array_equal(got[0],wanted[0]);np.testing.assert_allclose(got[1],wanted[1],rtol=0,atol=1e-12)


def test_worker_exposes_checked_generation_before_each_replay(tmp_path,monkeypatch):
    model,files,out=_fixture(tmp_path);seen=[]
    def engine(step,destination,rates,**kwargs):
        destination.mkdir();(destination/'scene.glb').write_bytes(b'glTF')
        value={'verdict':'Can be made','issues':[]};atomic_json(destination/'part.json',value);return value
    def replay(source,folder,payload,catalogue):
        assert source is not None
        result=read_json(out/model.name/'v0002/result.json')
        assert result and result['state']=='ready' and result['replay_pending']
        assert result['result_sha256']==worker.canonical_hash({k:v for k,v in result.items() if k!='result_sha256'})
        stored=read_json(folder/'part.json')
        assert stored['verdict']=='Can be made' and stored['process']['pending']
        seen.append(payload['id']);payload['process']={'available':False,'reason':'synthetic replay unavailable'}
    monkeypatch.setattr(worker,'_publish_final_route_replay',replay)
    result=worker.once(model.parent,files,out,engine,_extract)[0]
    assert len(seen)==2 and len(set(seen))==2
    assert result['state']=='ready' and result['replay_pending'] is False
    assert result['result_sha256']==worker.canonical_hash({k:v for k,v in result.items() if k!='result_sha256'})
    assert all(not p['process_ready'] for p in result['parts'])


def test_internal_profile_removes_only_declared_bore_interval():
    from motor_ai_sim.machining.process.primitives import turning_remaining_mask
    points=np.array([[0,0,-1],[0,0,1],[3,0,1],[5,0,1],[0,0,3]],float)
    kept=turning_remaining_mask(points,[0,0,1],[0,0,0],[0,2],[4,4],.5,internal=True)
    np.testing.assert_array_equal(kept,[True,False,False,True,True])


def test_turning_clock_finishes_after_eighty_percent_and_is_monotone():
    from motor_ai_sim.machining.process.fields import _motion_clock,_clock_ticks
    raw=np.arange(102,141,dtype=np.uint16)
    knots=_motion_clock(raw,100,200);timed=_clock_ticks(raw,100,200,knots)
    assert np.all(np.diff(timed.astype(int))>=0)
    assert 180<=timed.max()<200
    for a,b in zip(raw,timed):
        reconstructed=np.interp((int(b)+1-100)/100,[p[1] for p in knots],[p[0] for p in knots])
        assert 100+100*reconstructed>=int(a)-1e-8
