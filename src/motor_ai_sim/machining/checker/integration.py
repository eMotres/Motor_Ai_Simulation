"""Small application-facing result/cache contract. No database or network writes."""
import hashlib,json
from pathlib import Path


def canonical_hash(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def source_hash():
    digest=hashlib.sha256()
    for path in sorted(Path(__file__).parent.glob('*.py')):
        digest.update(path.name.encode());digest.update(path.read_bytes())
    return digest.hexdigest()


def stamp(result):
    result['engine_source_sha256']=source_hash()
    result['config_sha256']=canonical_hash({'input':result['input'],'resolution':result['resolution']['reach_grid_mm']})
    result['analysis_complete']=True
    result['pre_save_decision']=pre_save_decision(result,result['input_sha256'],result['config_sha256'])


def pre_save_decision(result,current_step_sha256,current_config_sha256,required_engine_sha256=None):
    if not result or not result.get('analysis_complete'):
        return {'action':'refuse','reason':'Manufacturing check is missing, incomplete or failed.'}
    if result.get('input_sha256')!=current_step_sha256 or result.get('config_sha256')!=current_config_sha256:
        return {'action':'refuse','reason':'Manufacturing result is stale for this geometry or tooling configuration.'}
    if required_engine_sha256 and result.get('engine_source_sha256')!=required_engine_sha256:
        return {'action':'refuse','reason':'Manufacturing result uses a different checker revision.'}
    verdict=result.get('verdict','')
    if verdict.startswith('not makeable:'):
        return {'action':'refuse','reason':verdict,'issue_ids':[i['id'] for i in result['issues']]}
    warnings=[]
    if verdict=='only by internal turning':return {'action':'refuse','reason':'Owner excludes internal lips/grooves even where a named boring bar reaches.','issue_ids':[i['id'] for i in result['issues']]}
    if verdict.startswith(('needs small cutter:','check:')):warnings.append(verdict)
    elif verdict!='ready':return {'action':'refuse','reason':'Unknown verdict.'}
    if result.get('thin_sections'):warnings.append('Aluminium sections below 0.8 mm; review support and cutting forces.')
    if any(s.get('warning') for s in result.get('strategy',[])):warnings.append('At least one cut depth exceeds 4D.')
    if result.get('turning',{}).get('credited'):warnings.append('Confirm the assumed turning blade and both chuckings.')
    return {'action':'warn' if warnings else 'allow_geometry_screen','warnings':warnings,
            'scope':'Geometry screen only. This never approves clamping, chatter, tolerances or machine safety.'}


def atomic_json(path,value):
    path=Path(path);temporary=path.with_suffix(path.suffix+'.tmp')
    temporary.write_text(json.dumps(value,indent=2,allow_nan=False),encoding='utf-8')
    temporary.replace(path)
