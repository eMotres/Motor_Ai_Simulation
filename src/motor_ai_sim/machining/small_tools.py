"""Small-cutter labels are tied to real places, not every small-tool witness."""
import math


def annotate_small_regions(check, model, turned=()):
    faces={f['face']:f for f in model['faces']}
    # A source-linked thread owns its core wall, even when the end-mill sweep
    # happens to reach that wall. Its drill/tap requirement stays in the route.
    process_faces={f for row in check.get('declared_threads',[]) for f in row.get('process_faces',row['faces'])}
    process_faces |= {f for row in check.get('engravings',[]) for f in row['faces']}
    tools=check.get('process_tools',check['input']['cutters'])
    diameters=[t['diameter'] for t in tools if t.get('kind','endmill')=='endmill']
    for row in check['strategy']:
        tool=next(t for t in tools if t['name']==row['cutter'])
        corners=[r for r in check.get('inner_radii',[]) if r['face'] in row['faces']
                 and r['face'] not in process_faces and r['face'] not in turned
                 and r.get('radius_mm',99)<2 and tool['diameter']<=2*r['radius_mm']+1e-6
                 and not any(tool['diameter']<d<=2*r['radius_mm']+1e-6 for d in diameters)]
        row['small_cutter']=bool(tool['diameter']<4 and tool.get('kind','endmill')=='endmill' and corners)
        for key in ('small_cutter_feature','small_cutter_point_mm','small_cutter_locations'):row.pop(key,None)
        if not row['small_cutter']:continue
        locations=[]
        for corner in corners:
            face=faces.get(corner['face'],{});span=face.get('u_span_rad',0)
            kind='bore' if span>=2*math.pi-1e-5 else 'half_round_notch' if abs(span-math.pi)<1e-5 else 'inner_corner'
            locations.append({'face':corner['face'],'radius_mm':corner['radius_mm'],
                              'point_mm':corner['point_mm'],'kind':kind})
        row['small_cutter_feature']=locations[0]['kind']
        row['small_cutter_point_mm']=locations[0]['point_mm']
        row['small_cutter_locations']=locations


def small_cutter_explanations(part):
    tools={t['name']:t for t in part.get('process_tools',[])};groups={};seen=set()
    def add(diameter,location,tool=None):
        point=location.get('point_mm')
        if not isinstance(point,(list,tuple)) or len(point)!=3:return
        key=(diameter,location.get('kind','recess'),location.get('radius_mm'),round(float(point[2]),3))
        identity=(diameter,location.get('face'),tuple(round(float(x),3) for x in point))
        if identity in seen:return
        seen.add(identity)
        row=groups.setdefault(key,{'diameter_mm':diameter,'kind':key[1],'radius_mm':key[2],
                                   'z_mm':key[3],'count':0,'locations':[],'tools':[]})
        row['count']+=1;row['locations'].append(location)
        if tool and tool not in row['tools']:row['tools'].append(tool)
    for region in part.get('regions',[]):
        if not region.get('small_cutter'):continue
        tool=tools.get(region.get('cutter'),{});diameter=tool.get('diameter')
        if not diameter:continue
        for location in region.get('small_cutter_locations',[]):add(diameter,location,tool['name'])
    for req in part.get('tool_requirements',[]):
        for location in req.get('locations',[]):add(req['diameter_mm'],location)
    return list(groups.values())
