"""Conservative split questions from clipped display geometry; no model edits."""
import math
import numpy as np
try:
    from .planning import interval,mill_time
except ImportError:
    from planning import interval,mill_time

def clipped(triangles,axis,level,below):
    values=triangles[:,:,axis]-level
    inside=values<=1e-9 if below else values>=-1e-9
    complete=triangles[inside.all(1)];faces=[]
    for tri in triangles[inside.any(1)&~inside.all(1)]:
        poly=[]
        for i in range(3):
            a,b=tri[i],tri[(i+1)%3];da=a[axis]-level;db=b[axis]-level
            ina=da<=1e-9 if below else da>=-1e-9;inb=db<=1e-9 if below else db>=-1e-9
            if ina:poly.append(a)
            if ina!=inb:poly.append(a+(b-a)*da/(da-db))
        for i in range(1,len(poly)-1):faces.append([poly[0],poly[i],poly[i+1]])
    return np.concatenate([complete,np.asarray(faces).reshape(-1,3,3)])

def section_area(triangles,axis,level):
    # Oriented cross-section segments: shoelace sum includes holes with opposite sign.
    keep=[a for a in range(3) if a!=axis];total=0.
    values=triangles[:,:,axis]-level
    for tri in triangles[(values.min(1)<0)&(values.max(1)>0)]:
        pts=[]
        for i in range(3):
            a,b=tri[i],tri[(i+1)%3];da=a[axis]-level;db=b[axis]-level
            if da*db<0:pts.append(a+(b-a)*da/(da-db))
        if len(pts)!=2:continue
        normal=np.cross(tri[1]-tri[0],tri[2]-tri[0]);ax=np.eye(3)[axis];direction=np.cross(ax,normal)
        p,q=pts
        if np.dot(q-p,direction)<0:p,q=q,p
        p,q=p[keep],q[keep];total+=p[0]*q[1]-p[1]*q[0]
    return abs(total)/2

def propose(data,check,model,triangles,rates):
    if data['estimate'].get('route_complete') is False:
        return {'evaluated':False,'accepted':False,'source':'assumed',
                'reason':'The one-part route is incomplete; no complete split comparison is available.'}
    s=rates['split'];fraction=data['material']['removed_fraction']
    if fraction<s['minimum_removed_fraction']:
        return {'evaluated':False,'reason':'Removed fraction below configured 65% threshold.','accepted':False,'source':'assumed'}
    bbox=np.array(model['bbox_mm']);best=None
    # Geometry-only search, no CAD edits or repeated reach checks.
    for axis in range(3):
        levels=list(np.linspace(bbox[0,axis],bbox[1,axis],7)[1:-1])
        levels += [f['center_mm'][axis] for f in model['faces'] if f['type']=='Plane' and abs(f['normal'][axis])>.99 and f['area_mm2']>100]
        for level in sorted(set(round(float(x),4) for x in levels)):
            if min(level-bbox[0,axis],bbox[1,axis]-level)<1.:continue
            halves=[clipped(triangles,axis,level,below) for below in (True,False)]
            if any(not len(h) for h in halves):continue
            boxes=[np.array([h.min((0,1)),h.max((0,1))]) for h in halves]
            stock_boxes=[b+np.array([[-1]*3,[1]*3])*s['half_stock_allowance_mm'] for b in boxes]
            score=sum(np.prod(b[1]-b[0]) for b in stock_boxes)
            if best is None or score<best[0]:best=(score,axis,level,halves,stock_boxes)
    if best is None:return {'evaluated':False,'accepted':False,'reason':'No internal split plane with two nonempty halves.'}
    stockvolume,axis,level,halves,boxes=best
    section=section_area(triangles,axis,level+1e-5);added_volume=2*section*s['joint_finish_allowance_mm']
    # Attachment allowance consumes material at both cut faces, and adds finishing work.
    halfvol=[]
    origin=np.zeros(3);origin[axis]=level
    for h in halves:
        q=h-origin;halfvol.append(abs(float(np.einsum('ij,ij->i',q[:,0],np.cross(q[:,1],q[:,2])).sum()/6)))
    mesh_error=abs(sum(halfvol)-model['volume_mm3'])/model['volume_mm3']
    total_area=sum(r['finished_area_mm2'] for r in data['regions']);items=[];parts=[]
    for n,(h,box,hvol) in enumerate(zip(halves,boxes,halfvol)):
        part_id='A' if n==0 else 'B';stockv=float(np.prod(box[1]-box[0]));share=hvol/max(sum(halfvol),1e-12)
        removed=max(0,stockv-hvol-section*s['joint_finish_allowance_mm']);toolset=set();setups=set();rows=[]
        def append(kind,minutes,rate='bench',**extra):
            row={'part':part_id,'type':kind,'minutes':interval(minutes,rates),'rate_class':rate,'source':'assumed',**extra};items.append(row);rows.append(row)
        append('stock',rates['stock_saw_min']);append('preparation',rates['preparation_min'])
        rough=rates['roughing'];rpm=min(rough['rpm_cap'],1000*rough['vc_m_min']/(math.pi*10));mrr=rpm*rough['teeth']*rough['fz_mm']*rough['ap_mm']*rough['ae_mm']
        rest=min(removed,total_area*share*rough['rest_skin_mm']);bulk=removed-rest
        append('roughing',bulk/mrr*(1+rates['rapid_fraction_of_cutting'])+rates['tool_change_min'],'machine',tool='D10',allocated_volume_mm3=bulk)
        toolset.add('D10')
        # Retain every original cutter/setup for each child: no unverified access saving.
        for region in data['regions']:
            tool=region['cutter'];cutter=next(c for c in check.get('process_tools',check['input']['cutters']) if c['name']==tool);d=cutter['diameter']
            if cutter.get('kind')=='tap_pending':continue
            area=region['finished_area_mm2']*share;vol=rest*region['finished_area_mm2']/max(total_area,1e-9)
            b=mill_time(vol,area,d,rates);cut=b['rough_min']+b['finish_min']
            if cutter.get('kind')=='drill':
                holes=[x for x in check.get('selected_drilling',[]) if x['face'] in region['faces']];feed=min(rates['drilling']['rpm_cap'],1000*rates['drilling']['vc_m_min']/(math.pi*d))*rates['drilling']['feed_mm_rev'];cut=sum(x['total_tip_depth_mm'] for x in holes)/feed*rates['drilling']['peck_factor']+len(holes)*rates['drilling']['position_min_per_hole']
            elif cutter.get('kind')=='countersink':cut=len(region['faces'])*rates['drilling']['countersink_min_per_face']
            clamp=rates['clamp_min_per_setup'] if region['setup'] not in setups else 0
            setups.add(region['setup']);toolset.add(tool)
            append('milling',(1+rates['rapid_fraction_of_cutting'])*cut+clamp+rates['tool_change_min'],'machine',setup=region['setup'],tool=tool,allocated_volume_mm3=vol,area_mm2=area)
        joint=mill_time(0,section,4,rates)['finish_min']*(1+rates['rapid_fraction_of_cutting'])+rates['clamp_min_per_setup']+rates['tool_change_min']
        append('joint_face',joint,'machine',tool='D4',setup='JOINT')
        append('joint_drill_tap',s['screws']*s['joint_drill_tap_min_per_screw']/2+rates['tool_change_min'],'machine',tool='JOINT_DRILL_TAP',setup='JOINT')
        append('deburring',rates['deburr']['fixed_min']+model['area_mm2']*share/1000*rates['deburr']['min_per_1000_mm2'])
        append('inspection',rates['inspection']['base_min']+rates['inspection']['min_per_point']*2,'inspection')
        parts.append({'id':part_id,'stock_bbox_mm':box.tolist(),'stock_volume_mm3':stockv,'finished_mesh_volume_mm3':hvol,'minutes':interval(sum(x['minutes']['nominal'] for x in rows),rates),'operation_count':len(rows),'setup_count':len(setups)+1,'tools':sorted(toolset|{'D4','JOINT_DRILL_TAP'})})
    for kind,minutes,rate in [('joint_fit',s['fit_min'],'bench'),('assembly',s['assembly_min'],'bench'),('joint_inspection',s['extra_inspection_min'],'inspection')]:
        items.append({'part':'joint','type':kind,'minutes':interval(minutes,rates),'rate_class':rate,'source':'assumed'})
    nominal=sum(x['minutes']['nominal'] for x in items);joint_cost=s['screws']*s['screw_EUR_each']
    cost=stockvolume*rates['density_kg_mm3']*rates['material_EUR_kg']+joint_cost+sum(x['minutes']['nominal']/60*rates['hourly_EUR'][x['rate_class']] for x in items)
    one=data['estimate']['minutes'];onecost=data['estimate']['owner_cost']['total'];two=interval(nominal,rates);twocost=interval(cost,rates)
    nominal_less=bool(nominal<one['nominal'] and cost<onecost['nominal'])
    robust_less=bool(two['high']<one['low'] and twocost['high']<onecost['low'])
    return {'evaluated':True,'source':'assumed','accepted':False,'nominal_total_less':nominal_less,'range_total_less':robust_less,
            'question':f"Would a {'XYZ'[axis]} = {level:.2f} mm split and a {s['screws']}-screw fitted joint be acceptable? " + ('Nominal total is lower; ranges overlap or joint/access remains unverified.' if nominal_less else 'The estimated total including both parts and the joint is not lower.'),
            'plane':{'axis':axis,'normal':np.eye(3)[axis].tolist(),'offset_mm':level},'parts':parts,'operations':items,
            'one_part_minutes':one,'two_parts_and_joint_minutes':two,'one_part_operation_count':data['estimate']['operation_count'],'two_parts_operation_count':len(items),'two_parts_setup_count':sum(p['setup_count'] for p in parts),
            'owner_cost':{'visibility':'project_owner_only','currency':rates['currency'],'source':'assumed','one':onecost,'two_and_joint':twocost},
            'joint':{'screws':s['screws'],'nominal':'4 × M3 assumed; drawing and engagement required','section_area_mm2':section,'added_mass_kg':added_volume*rates['density_kg_mm3']+s['screws']*s['screw_mass_kg_each'],
                     'tolerance_chain':'datum A → joint face / fit → datum B; worst-case sum, no cancellation','assumed_interface_tolerance_mm':s['joint_tolerance_assumed_mm'],'worst_case_added_stack_mm':3*s['joint_tolerance_assumed_mm'],'source':'assumed'},
            'mesh_volume_relative_error':mesh_error,'verified_access':False,'strength_checked':False,'model_changed':False,
            'limitations':['Half stock boxes calculated by clipping STEP display triangles; volume approximated by oriented mesh, no CAD edit.',
                           'Search minimizes stock only. Each child retains all original cutters and milling setups; no access/small-cutter saving claimed.',
                           'Screw land, engagement, added joint material, strength, balance and tolerance budget unverified. Joint allowance is conceptual, not a designed solid.',
                           'Base route excludes unspecified coating/threads in both alternatives; a drawing can change ranking.'],
            'acceptance_rule':'Never count a split as better unless total for both complete routes plus joint is less, ranges support it and joint/access are verified. This rough question is not an accepted split.'}

def picture(data,triangles,path):
    from PIL import Image,ImageDraw,ImageFont
    s=data['split_comparison'];im=Image.new('RGB',(1000,620),'#f4f6f7');d=ImageDraw.Draw(im)
    try:font=ImageFont.truetype('arial.ttf',18)
    except OSError:font=ImageFont.load_default(size=18)
    axis=s['plane']['axis'];level=s['plane']['offset_mm'];bbox=np.array(data['geometry']['bbox_mm']);center=bbox.mean(0)
    rotation=np.array([[.83,-.55,0],[.32,.48,-.82],[.45,.68,.58]])
    scale=340/max(np.ptp(triangles.reshape(-1,3)@rotation.T,axis=0)[:2]);q=(triangles-center)@rotation.T
    for i in np.argsort(q[:,:,2].mean(1)):
        xy=q[i,:,:2]*scale+[500,305];d.polygon([tuple(x) for x in xy],fill='#aeb8bf',outline='#9ba6ac')
    axes=[a for a in range(3) if a!=axis];corners=[]
    for lo,hi in [(0,0),(1,0),(1,1),(0,1)]:
        p=center.copy();p[axis]=level;p[axes[0]]=bbox[lo,axes[0]];p[axes[1]]=bbox[hi,axes[1]];corners.append(tuple(((p-center)@rotation.T)[:2]*scale+[500,305]))
    d.line(corners+[corners[0]],fill='#007e8a',width=4)
    d.text((24,20),data['name']+' / split question',font=font,fill='#182c36')
    d.text((24,52),f"Candidate plane: {'XYZ'[axis]} = {level:.2f} mm; 4-screw fitted joint assumed",font=font,fill='#007e8a')
    one=s['one_part_minutes']['nominal'];two=s['two_parts_and_joint_minutes']['nominal']
    d.text((24,525),f'ONE part: {one:.0f} min | TWO parts + joint: {two:.0f} min (assumed)',font=font,fill='#182c36')
    d.text((24,555),'Question only. No model changed. Joint, access and strength are unverified.',font=font,fill='#182c36')
    d.text((24,585),'Both child routes keep all original milling cutters and setups.',font=font,fill='#182c36')
    im.save(path)
