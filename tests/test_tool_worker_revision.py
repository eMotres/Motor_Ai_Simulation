"""Written worker queue and snapshot regression tests; reviewer executes."""
from motor_ai_sim.machining.catalogue import seed,digest
from motor_ai_sim.machining.storage import atomic_json
from motor_ai_sim.machining.worker import version_dirs

def test_stale_stored_versions_follow_newest_serially(tmp_path):
    model=tmp_path/'models'/'item';model.mkdir(parents=True)
    out=tmp_path/'out';catalogue=seed()
    atomic_json(out/'tools.json',{'revision':digest(catalogue),'catalogue':catalogue})
    for v in ('v0001','v0002','v0003'):(model/(v+'.sc')).write_text('{}')
    atomic_json(out/'item'/'v0001'/'result.json',{'catalogue_revision':'old'})
    atomic_json(out/'item'/'v0002'/'result.json',{'catalogue_revision':'old'})
    assert version_dirs(model,tmp_path/'files',out)==[('v0003',False),('v0002',False),('v0001',False)]
    atomic_json(out/'item'/'v0002'/'result.json',{'catalogue_revision':digest(catalogue)})
    assert version_dirs(model,tmp_path/'files',out)==[('v0003',False),('v0001',False)]
