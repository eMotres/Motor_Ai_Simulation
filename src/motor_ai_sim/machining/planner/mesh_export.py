"""Portable GLB writer and witness-cell display meshes. No geometry solver."""
import base64,json,math,struct
import numpy as np

def tiles(tri,spacing=1.):
    """Cells in exactly the accepted kernel's surface_samples order."""
    cross=np.cross(tri[1]-tri[0],tri[2]-tri[0]);area=np.linalg.norm(cross)/2
    if area<1e-12:return []
    lengths=[np.linalg.norm(tri[(i+1)%3]-tri[i]) for i in range(3)]
    if max(lengths)<=spacing:return [tri]
    k=int(np.argmax(lengths));a,b,c=tri[k],tri[(k+1)%3],tri[(k+2)%3]
    length=lengths[k];ex=(b-a)/length;projection=float(np.dot(c-a,ex))
    ey=c-a-projection*ex;height=np.linalg.norm(ey);ey/=height
    ny=max(1,int(math.ceil(height/spacing)));out=[]
    for left,right,rising in ((0.,projection,True),(projection,length,False)):
        if right-left<1e-10:continue
        nx=max(1,int(math.ceil((right-left)/spacing)));dx=(right-left)/nx
        for i in range(nx):
            x0=left+i*dx;x1=x0+dx
            h0=height*(x0/projection if rising else (length-x0)/(length-projection))
            h1=height*(x1/projection if rising else (length-x1)/(length-projection))
            for j in range(ny):
                out.append(np.array([a+x0*ex+h0*j/ny*ey,a+x1*ex+h1*j/ny*ey,
                                     a+x1*ex+h1*(j+1)/ny*ey,a+x0*ex+h0*(j+1)/ny*ey]))
    return out

def region_triangles(triangles,witnesses,check,max_display_cells=50000):
    """Homogeneous triangles stay coarse; mixed triangles split at witness cells."""
    lookup={(int(r['setup'][1:])-1,next(i for i,c in enumerate(check.get('process_tools',check['input']['cutters'])) if c['name']==r['cutter'])):f"region_{j+1}"
            for j,r in enumerate(check['strategy'])}
    groups={v:[] for v in lookup.values()};groups['part']=[];names=list(groups)
    labels=np.full(len(witnesses['setup']),-1,np.int16)
    for (setup,cutter),name in lookup.items():labels[(witnesses['setup']==setup)&(witnesses['cutter']==cutter)]=names.index(name)
    lengths=np.stack([np.linalg.norm(triangles[:,(i+1)%3]-triangles[:,i],axis=1) for i in range(3)],axis=1)
    area=np.linalg.norm(np.cross(triangles[:,1]-triangles[:,0],triangles[:,2]-triangles[:,0]),axis=1)/2
    k=lengths.argmax(1);idx=np.arange(len(triangles));a,b,c=triangles[idx,k],triangles[idx,(k+1)%3],triangles[idx,(k+2)%3]
    length=lengths[idx,k];ex=(b-a)/np.maximum(length[:,None],1e-30);projection=np.sum((c-a)*ex,axis=1);height=np.linalg.norm(c-a-projection[:,None]*ex,axis=1)
    spans=np.stack([projection,length-projection],axis=1)
    counts=np.maximum(1,np.ceil(height)).astype(int)*np.where(spans>=1e-10,np.maximum(1,np.ceil(spans)),0).sum(1).astype(int)
    counts[length<=1]=1;counts[area<1e-12]=0
    # Preserve the kernel's scalar rounding at exact integer strip boundaries.
    sensitive=((np.abs(spans-np.round(spans))<1e-10).any(1)|(np.abs(height-np.round(height))<1e-10))&(length>1)&(area>=1e-12)
    for i in np.flatnonzero(sensitive):
        lens=[np.linalg.norm(triangles[i,(j+1)%3]-triangles[i,j]) for j in range(3)];j=int(np.argmax(lens));aa,bb,cc=triangles[i,j],triangles[i,(j+1)%3],triangles[i,(j+2)%3];ll=lens[j];ee=(bb-aa)/ll;pp=float(np.dot(cc-aa,ee));hh=np.linalg.norm(cc-aa-pp*ee)
        counts[i]=max(1,int(math.ceil(hh)))*sum(max(1,int(math.ceil(right-left))) for left,right in ((0.,pp),(pp,ll)) if right-left>=1e-10)
    ends=np.cumsum(counts);starts=ends-counts;assert ends[-1]==len(labels),(ends[-1],len(labels))
    changes=np.cumsum(np.r_[0,labels[1:]!=labels[:-1]])
    valid=counts>0;homogeneous=np.zeros(len(triangles),bool);homogeneous[valid]=changes[ends[valid]-1]==changes[starts[valid]]
    first=np.full(len(triangles),-1);first[valid]=labels[starts[valid]]
    for label,name in enumerate(names):groups[name].extend(triangles[homogeneous&(first==label)])
    groups['part'].extend(triangles[homogeneous&(first<0)])
    groups['part'].extend(triangles[~valid])
    mixed=np.flatnonzero(valid&~homogeneous)
    coarse=int(counts[mixed].sum())>max_display_cells
    if coarse:check['coarse_region_display']=True
    for i in mixed:
        if coarse:
            assigned=labels[starts[i]:ends[i]]
            # Keep the exact original surface. Only colour boundaries become
            # coarse; any unresolved witness keeps the whole triangle grey.
            name='part' if np.any(assigned<0) else names[int(np.bincount(assigned).argmax())]
            groups[name].append(triangles[i]);continue
        cells=tiles(triangles[i]);assert len(cells)==counts[i]
        for cell,label in zip(cells,labels[starts[i]:ends[i]]):
            if label>=0:
                groups[names[label]].append(cell[[0,1,2]])
                if len(cell)==4:groups[names[label]].append(cell[[0,2,3]])
            else:
                groups['part'].append(cell[[0,1,2]])
                if len(cell)==4:groups['part'].append(cell[[0,2,3]])
    return {name:np.asarray(v,dtype=np.float32).reshape(-1,3,3) for name,v in groups.items()}

def residual_shell(points,max_cells=4500):
    """Display occupied cells from saved robust samples; never a volume estimator."""
    if len(points)==0:return np.empty((0,3,3),np.float32),0.05
    pitch=.1
    while True:
        indices=np.unique(np.floor(points/pitch).astype(np.int32),axis=0)
        if len(indices)<=max_cells:break
        pitch*=1.5
    occupied=set(map(tuple,indices));tris=[]
    for cell in occupied:
        for axis in range(3):
            for sign in (-1,1):
                other=list(cell);other[axis]+=sign
                if tuple(other) in occupied:continue
                origin=np.array(cell,dtype=float)*pitch
                if sign==1:origin[axis]+=pitch
                u=np.zeros(3);v=np.zeros(3);u[(axis+1)%3]=pitch;v[(axis+2)%3]=pitch
                a,b,c,d=origin,origin+u,origin+u+v,origin+v
                tris.extend([[a,b,c],[a,c,d]])
    return np.asarray(tris,np.float32).reshape(-1,3,3),pitch

def marker(point,radius=.22):
    p=np.asarray(point);v=np.array([[radius,0,0],[-radius,0,0],[0,radius,0],[0,-radius,0],[0,0,radius],[0,0,-radius]])+p
    return v[np.array([[0,2,4],[2,1,4],[1,3,4],[3,0,4],[2,0,5],[1,2,5],[3,1,5],[0,3,5]])]

def glb(groups):
    """groups: [(name, triangle array, RGB, extras)]. glTF positions use metres."""
    nonempty=[]
    for name,tris,color,extras in groups:
        tris=np.round(tris,3)
        if len(tris):
            keep=np.linalg.norm(np.cross(tris[:,1]-tris[:,0],tris[:,2]-tris[:,0]),axis=1)>1e-10
            tris=tris[keep]
        if len(tris):nonempty.append((name,tris,color,extras))
    flat=np.concatenate([g[1].reshape(-1,3) for g in nonempty])
    # 0.001 mm display coordinate rounding; checking geometry remains untouched.
    vertices,inverse=np.unique(np.round(flat,3),axis=0,return_inverse=True)
    positions=np.asarray(vertices*.001,dtype='<f4');payload=bytearray(positions.tobytes())
    doc={'asset':{'version':'2.0','generator':'AeroStator machining 4'},'scene':0,'scenes':[{'nodes':[]}],
         'nodes':[],'meshes':[],'materials':[],'accessors':[{'bufferView':0,'componentType':5126,'count':len(positions),'type':'VEC3','min':positions.min(0).tolist(),'max':positions.max(0).tolist()}],
         'bufferViews':[{'buffer':0,'byteOffset':0,'byteLength':len(payload),'target':34962}]}
    offset=0;mapping={}
    for name,tris,color,extras in nonempty:
        n=len(tris)*3;inds=inverse[offset:offset+n].astype('<u4');offset+=n
        bv=len(doc['bufferViews']);acc=len(doc['accessors']);idx=len(doc['nodes'])
        doc['bufferViews'].append({'buffer':0,'byteOffset':len(payload),'byteLength':inds.nbytes,'target':34963});payload.extend(inds.tobytes())
        doc['accessors'].append({'bufferView':bv,'componentType':5125,'count':n,'type':'SCALAR'})
        doc['materials'].append({'name':name,'doubleSided':True,'pbrMetallicRoughness':{'baseColorFactor':[*color,1],'metallicFactor':0,'roughnessFactor':.8}})
        doc['meshes'].append({'name':name,'primitives':[{'attributes':{'POSITION':0},'indices':acc,'material':idx,'mode':4}]})
        doc['nodes'].append({'name':name,'mesh':idx,'extras':extras});doc['scenes'][0]['nodes'].append(idx);mapping[name]=idx
    doc['buffers']=[{'byteLength':len(payload)}]
    js=json.dumps(doc,separators=(',',':')).encode();js+=b' '*((-len(js))%4);payload.extend(b'\0'*((-len(payload))%4))
    raw=struct.pack('<4sII',b'glTF',2,12+8+len(js)+8+len(payload))+struct.pack('<I4s',len(js),b'JSON')+js+struct.pack('<I4s',len(payload),b'BIN\0')+payload
    return raw,mapping

def export_mesh(model,triangles,check,witnesses,residual):
    regions=region_triangles(triangles,witnesses,check)
    hard=np.zeros(len(residual),bool);review=np.zeros(len(residual),bool)
    for issue in check['issues']:
        if issue.get('kind')!='swept_residual' or not issue.get('bbox_mm'):continue
        bbox=np.asarray(issue['bbox_mm'],float)
        inside=np.all((residual>=bbox[0]-.001)&(residual<=bbox[1]+.001),axis=1)
        if issue.get('severity') in ('refuse','blocked','owner_restriction'):hard|=inside
        else:review|=inside
    review &= ~hard
    shell,pitch=residual_shell(residual[hard])
    review_shell,_=residual_shell(residual[review])
    # Keep one unpartitioned source mesh for geometric outlines.  The visible
    # colour patches can have T-junctions at witness-cell boundaries.
    groups=[('edge_source',triangles,[.63,.67,.7],{'role':'edge_source'}),
            ('part',regions['part'],[.63,.67,.7],{'role':'part'}),
            ('remaining',shell,[.88,.12,.15],{'role':'remaining','display_cell_mm':pitch}),
            ('remaining_review',review_shell,[.9,.55,.08],{'role':'remaining_review','display_cell_mm':pitch})]
    for j,row in enumerate(check['strategy']):
        name=f'region_{j+1}';tool=next(c for c in check.get('process_tools',check['input']['cutters']) if c['name']==row['cutter']);small=row.get('small_cutter',tool['diameter']<4 and tool.get('kind','endmill')=='endmill')
        groups.append((name,regions[name],[1,.49,.08] if small else [.12,.55,.69],{'role':'region','region_id':f'R{j+1}','setup':row['setup'],'cutter':row['cutter'],'small_cutter':small}))
    for issue in check['issues']:
        color=([.88,.12,.15] if issue.get('severity') in ('refuse','blocked','owner_restriction') else
               [.9,.55,.08] if issue.get('severity') not in ('info','note') else [.55,.59,.63])
        groups.append((f"issue_{issue['id']}",marker(issue['point_mm']),color,{'role':'issue_marker','issue':issue['id'],'severity':issue.get('severity'),'not_material':True}))
    raw,nodes=glb(groups)
    assert len(raw)<=3_000_000,f'GLB too large: {len(raw)} bytes'
    return raw,nodes,pitch

def read_glb(raw):
    magic,version,total=struct.unpack_from('<4sII',raw)
    assert magic==b'glTF' and version==2 and total==len(raw)
    n,kind=struct.unpack_from('<I4s',raw,12);assert kind==b'JSON'
    doc=json.loads(raw[20:20+n]);size,kind=struct.unpack_from('<I4s',raw,20+n);assert kind==b'BIN\0'
    binary=raw[28+n:];assert len(binary)==size
    for accessor in doc['accessors']:
        view=doc['bufferViews'][accessor['bufferView']]
        assert view['byteOffset']+view['byteLength']<=len(binary)
        data=np.frombuffer(binary,dtype='<f4' if accessor['componentType']==5126 else '<u4',offset=view['byteOffset'],count=accessor['count']*(3 if accessor['type']=='VEC3' else 1))
        assert np.isfinite(data).all()
        if accessor['type']=='SCALAR':assert data.max(initial=0)<doc['accessors'][0]['count']
    return doc
