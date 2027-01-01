"""Portable numerical kernel: no CAD imports, display, network, or subprocesses.

A setup direction points from the workpiece towards the spindle. H is the highest
intersection of a vertical ray with the finished solid. For a flat end mill,
T = max(dilate(H,R), dilate(H,Rs)-Lf, dilate(H,Rh)-Lstickout).
The swept, collision-free lower envelope is erode(T,R). This includes vertical
entry from air and all XY cutter centres, not just a selected tool path.
"""
from dataclasses import dataclass,field
from itertools import combinations
import math
from pathlib import Path
import numpy as np
from scipy import ndimage as ndi


@dataclass
class Cutter:
    name: str
    diameter: float
    corner_radius: float = 0.
    flute_length: float = 0.
    shank_diameter: float = 0.
    stickout: float = 0.
    holder_diameter: float = 16.
    long_reach: bool = False
    kind: str = 'endmill'
    neck_diameter: float = 0.
    reach: float = 0.
    holder_steps: list = field(default_factory=list)
    catalogue_id: str | None = None
    collet_size: str | None = None
    vc_m_min: float | None = None
    fz_mm: float | None = None
    teeth: int | None = None
    cutting_source: str | None = None
    overall_length: float | None = None
    slim_holder_steps: list = field(default_factory=list)

    def __post_init__(self):
        if not math.isfinite(self.diameter) or self.diameter <= 0 or not 0 <= self.corner_radius <= self.diameter/2:
            raise ValueError('Invalid cutter diameter/corner radius')
        if not self.flute_length: self.flute_length = 8*self.diameter
        if not self.shank_diameter: self.shank_diameter = max(3.,self.diameter)
        if not self.stickout: self.stickout = self.flute_length+5
        if any(not math.isfinite(x) or x<=0 for x in (self.flute_length,self.shank_diameter,self.stickout,self.holder_diameter)) or self.stickout < self.flute_length:
            raise ValueError('Invalid flute/stickout/holder dimensions')
        if not self.reach: self.reach = self.flute_length
        if not self.neck_diameter: self.neck_diameter = self.shank_diameter
        if not self.holder_steps: self.holder_steps = [(self.holder_diameter, 0.)]
        if self.reach < self.flute_length or self.reach > self.stickout:
            raise ValueError('Invalid neck reach')
        if any(not math.isfinite(d) or d <= 0 or not math.isfinite(z) or z < 0 for d,z in self.holder_steps):
            raise ValueError('Invalid holder contour')
        if self.kind != 'endmill':
            raise ValueError('Only end mills are admitted to the swept-envelope solver')


def default_cutters():
    from ..catalogue import seed, select_cutters
    return select_cutters(seed(), 'aluminium')


def fitting_pitch(triangles, frames, requested=.05, margin=0., budget=8_000_000):
    # Finest 0.001 mm increment fitting every setup, capped at .3.
    if not 0 < requested <= .3: raise ValueError('Invalid reach grid pitch')
    points = np.asarray(triangles).reshape(-1,3)
    bounds = [np.ptp(points @ f.T, axis=0)[:2] for f in frames]
    for pitch in [requested] + [n/1000 for n in range(math.floor(requested*1000)+1,301)]:
        if all(int(np.prod(np.ceil((span+2*margin)/pitch).astype(np.int64)+3)) <= budget for span in bounds):
            return pitch
    raise ValueError('Setup cannot fit the cell budget at 0.3 mm')


def basis(direction):
    z=np.asarray(direction,dtype=float); z/=np.linalg.norm(z)
    ref=np.array([0.,1.,0.]) if abs(z[1])<.9 else np.array([0.,0.,1.])
    x=np.cross(ref,z); x/=np.linalg.norm(x)
    return np.array([x,np.cross(z,x),z])


def candidate_directions(faces, allowed=None):
    if allowed is not None:
        raw=allowed
    else:
        from .process_geometry import setup_candidates
        raw,_=setup_candidates(faces)
    result=[]
    for d in raw:
        d=np.asarray(d,float)
        if d.shape!=(3,) or not np.isfinite(d).all() or np.linalg.norm(d)<1e-8:
            raise ValueError('Setup direction must be a nonzero finite 3-vector')
        d=d/np.linalg.norm(d)
        if not any(np.dot(d,e)>1-1e-7 for e in result): result.append(d)
    if not result: raise ValueError('At least one setup is required')
    # Screening may discard already-covered feature directions before rasterizing.
    # Keep raw input bounded, but enforce the 16 tested-setup budget after pruning.
    if len(result)>128: raise ValueError('More than 128 raw candidate directions exceeds this prototype budget')
    return result


def disk_max(a,r):
    """Exact grey dilation for the discrete Euclidean disk, O(radius * pixels).

    Row decomposition avoids a dense quadratic footprint. Missing pixels are
    -infinity. Callers must pad the part by at least the largest tool radius.
    """
    out=np.full_like(a,-np.inf)
    groups={}
    for y in range(int(math.floor(r))+1):
        x=int(math.floor(math.sqrt(max(0.,r*r-y*y))))
        groups.setdefault(x,[]).append(y)
    for x,ys in groups.items():
        b=ndi.maximum_filter1d(a,2*x+1,axis=1,mode='constant',cval=-np.inf)
        for y in ys:
            if y==0: np.maximum(out,b,out=out)
            else:
                np.maximum(out[y:],b[:-y],out=out[y:])
                np.maximum(out[:-y],b[y:],out=out[:-y])
    return out


def profile_layers(tool,pitch):
    """Conservative staircase of a flat/bull/ball end (axial step <= pitch)."""
    r=tool.diameter/2; cr=tool.corner_radius
    if cr==0: return [(r,0.)]
    steps=max(1,int(math.ceil(cr/pitch)))
    levels=np.linspace(0,cr,steps+1)
    # Each annular band uses its lower axial height, enclosing the true tool.
    return [(r-cr+math.sqrt(max(0.,cr*cr-(cr-hi)**2)),float(lo))
            for lo,hi in zip(levels[:-1],levels[1:])]


@dataclass
class Dexel:
    frame: np.ndarray
    origin: np.ndarray
    pitch: float
    height: np.ndarray
    top: float
    bottom: float
    dilation_cache: dict = field(default_factory=dict,repr=False)
    parent: object = field(default=None,repr=False)
    window: object = field(default=None,repr=False)

    def __getattribute__(self,name):
        value=object.__getattribute__(self,name)
        # Reload a read-only mapping on demand. No setup retains resident maps
        # after its sweep; callers hold only the arrays they currently use.
        if name=='height' and isinstance(value,Path):
            cache=object.__getattribute__(self,'__dict__')
            if '_height_mapping' not in cache:cache['_height_mapping']=np.load(value,mmap_mode='r',allow_pickle=False)
            return cache['_height_mapping']
        return value

    def spill(self,folder):
        folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
        path=folder/'height.npy';np.save(path,self.height,allow_pickle=False)
        self.dilation_cache.clear();self.height=path

    def height_dilation(self,radius):
        if self.parent is not None:
            ya,yb,xa,xb=self.window
            return self.parent.height_dilation(radius)[ya:yb,xa:xb]
        key=float(radius/self.pitch)
        if key not in self.dilation_cache:
            # Bound memory even for a bull/ball tool with many radial layers.
            if len(self.dilation_cache)>=8:
                # Preserve the three expensive wide holder/nut disks while
                # a bull-nose profile streams through many small radii. The
                # eight-map memory bound and exact disk calculation are unchanged.
                pinned=set(sorted(self.dilation_cache)[-3:])
                victim=next(k for k in self.dilation_cache if k not in pinned)
                self.dilation_cache.pop(victim)
            self.dilation_cache[key]=disk_max(self.height,key)
        return self.dilation_cache[key]

    def query(self,field,points):
        q=np.asarray(points)@self.frame.T
        ij=np.rint((q[:,:2]-self.origin)/self.pitch).astype(np.int32)
        good=(ij[:,0]>=0)&(ij[:,1]>=0)&(ij[:,0]<field.shape[1])&(ij[:,1]<field.shape[0])
        h=np.full(len(q),self.bottom-1000.,float)
        h[good]=field[ij[good,1],ij[good,0]]
        return q[:,2]-h


def raster_triangles(triangles,frame,pitch,margin):
    """Ray/triangle rasterisation at cell centres. Stores the highest hit only.

    Lower/occluded surfaces are retained separately as world-space witnesses;
    they are not silently replaced by the top envelope.
    """
    tri=np.asarray(triangles)@frame.T
    lo=tri.reshape(-1,3).min(axis=0); hi=tri.reshape(-1,3).max(axis=0)
    origin=np.floor((lo[:2]-margin)/pitch)*pitch+pitch/2
    shape=np.ceil((hi[:2]+margin-origin)/pitch).astype(int)+1
    if int(shape[0])*int(shape[1])>8_000_000:
        raise ValueError('Setup grid exceeds 8 million cells; unsupported within the memory budget')
    h=np.full((shape[1],shape[0]),lo[2]-1000,np.float32)
    u_all=tri[:,1]-tri[:,0];w_all=tri[:,2]-tri[:,0];det_all=u_all[:,0]*w_all[:,1]-u_all[:,1]*w_all[:,0]
    low=np.maximum(0,np.ceil((tri[:,:,:2].min(axis=1)-origin)/pitch-1e-7).astype(int));high=np.minimum(shape-1,np.floor((tri[:,:,:2].max(axis=1)-origin)/pitch+1e-7).astype(int))
    active=np.flatnonzero((np.abs(det_all)>=1e-12)&(high>=low).all(1))
    for k in active:
        v,u,w,det,ij0,ij1=tri[k],u_all[k],w_all[k],det_all[k],low[k],high[k]
        x=origin[0]+np.arange(ij0[0],ij1[0]+1)*pitch-v[0,0]
        stripe=max(1,65536//max(1,len(x)))
        for row0 in range(ij0[1],ij1[1]+1,stripe):
            row1=min(ij1[1]+1,row0+stripe)
            y=origin[1]+np.arange(row0,row1)*pitch-v[0,1]
            a=(x[None,:]*w[1]-y[:,None]*w[0])/det
            b=(y[:,None]*u[0]-x[None,:]*u[1])/det
            mask=(a>=-1e-7)&(b>=-1e-7)&(a+b<=1+1e-7)
            z=v[0,2]+a*u[2]+b*w[2]
            patch=h[row0:row1,ij0[0]:ij1[0]+1]
            np.maximum(patch,np.where(mask,z,lo[2]-1000),out=patch)
    return Dexel(frame,origin,pitch,h,float(hi[2]),float(lo[2]))


def cutter_envelope(grid,tool,stock_allowance=1.):
    h=grid.height; pitch=grid.pitch
    layers=profile_layers(tool,pitch)
    tip=np.full_like(h,-np.inf)
    for r,z in layers:
        np.maximum(tip,grid.height_dilation(r)-z,out=tip)
    span=grid.top-grid.bottom+2*stock_allowance
    depth_limit=tool.reach if tool.long_reach else min(tool.reach,8*tool.diameter)
    floor=grid.bottom-1000 if tool.catalogue_id else grid.top+stock_allowance-depth_limit
    # A height dilation cannot exceed grid.top. Do not construct a map whose
    # entire envelope is already dominated by the explicit depth floor.
    if tool.flute_length<span and grid.top-tool.flute_length>floor:
        np.maximum(tip,grid.height_dilation(tool.neck_diameter/2)-tool.flute_length,out=tip)
    if tool.reach<span and grid.top-tool.reach>floor:
        np.maximum(tip,grid.height_dilation(tool.shank_diameter/2)-tool.reach,out=tip)
    for diameter, offset in tool.holder_steps:
        if tool.stickout+offset<span and grid.top-tool.stickout-offset+(1. if tool.catalogue_id else 0.)>floor:
            np.maximum(tip,grid.height_dilation(diameter/2)-tool.stickout-offset+(1. if tool.catalogue_id else 0.),out=tip)
    depth_limit=tool.reach if tool.long_reach else min(tool.reach,8*tool.diameter)
    if not tool.catalogue_id:np.maximum(tip,grid.top+stock_allowance-depth_limit,out=tip)
    swept=np.full_like(h,np.inf)
    for r,z in layers:
        np.minimum(swept,-disk_max(-tip,r/pitch)+z,out=swept)
    return swept


def incremental_envelope(grid,tool,incumbent,stock_allowance=1.):
    """Compute only where this cutter can improve an already available sweep.

    Every pose is bounded below by the flute/8D floor. Where the incumbent is
    already below that floor, this smaller cutter cannot remove any new voxel.
    Padding includes both the cutter-centre offset and the largest collision
    radius, so no collision obstacle influencing the retained crop is omitted.
    """
    limit=tool.reach if tool.long_reach else min(tool.reach,8*tool.diameter)
    floor=grid.top+stock_allowance-limit
    possible=incumbent>floor
    ys=np.flatnonzero(possible.any(axis=1));xs=np.flatnonzero(possible.any(axis=0))
    if not len(xs) or not len(ys):return np.full_like(incumbent,np.inf)
    x0,x1=int(xs[0]),int(xs[-1])+1;y0,y1=int(ys[0]),int(ys[-1])+1
    pad=int(math.ceil((tool.diameter/2+max(tool.diameter,tool.shank_diameter,tool.holder_diameter)/2)/grid.pitch))+2
    xa=max(0,x0-pad);xb=min(grid.height.shape[1],x1+pad)
    ya=max(0,y0-pad);yb=min(grid.height.shape[0],y1+pad)
    if xa==0 and ya==0 and xb==grid.height.shape[1] and yb==grid.height.shape[0]:
        return cutter_envelope(grid,tool,stock_allowance)
    crop=Dexel(grid.frame,grid.origin+np.array([xa,ya])*grid.pitch,grid.pitch,
               grid.height[ya:yb,xa:xb],grid.top,grid.bottom,parent=grid,window=(ya,yb,xa,xb))
    field=cutter_envelope(crop,tool,stock_allowance)
    out=np.full_like(incumbent,np.inf)
    out[y0:y1,x0:x1]=field[y0-ya:y1-ya,x0-xa:x1-xa]
    return out


def minimum_cover(covers):
    """Exact minimum-cardinality cover of the reachable witness universe."""
    if not covers: return []
    # Python bitsets keep this exact search cheap even at 16 orientations.
    # Array OR per subset used gigabytes of transient work for the same bits.
    masks=[int.from_bytes(np.packbits(np.asarray(c,dtype=bool)).tobytes(),'little') for c in covers]
    universe=0
    for mask in masks:universe|=mask
    for n in range(1,len(covers)+1):
        for ids in combinations(range(len(covers)),n):
            covered=0
            for i in ids:covered|=masks[i]
            if covered==universe:return list(ids)
    return []


def surface_samples(triangles,face_ids,spacing=1.):
    points=[]; normals=[]; ids=[]; weights=[]
    vv=triangles[:,1]-triangles[:,0];ww=triangles[:,2]-triangles[:,0];crosses=np.cross(vv,ww);aa=np.linalg.norm(crosses,axis=1)/2
    lens=np.stack([np.linalg.norm(vv,axis=1),np.linalg.norm(triangles[:,2]-triangles[:,1],axis=1),np.linalg.norm(ww,axis=1)],axis=1)
    for tri,fid,cross,area,lengths in zip(triangles,face_ids,crosses,aa,lens):
        if area<1e-12:continue
        if max(lengths)<=spacing:
            points.append(tri.mean(axis=0)[None,:]);normals.append((cross/(2*area))[None,:])
            ids.append(np.array([fid],np.int32));weights.append(np.array([area]));continue
        # Anisotropic strips along the longest edge avoid quadratic oversampling
        # of long, very skinny CAD triangles. Split at the apex projection so
        # the midpoint rule integrates each linear strip height exactly.
        lengths=[np.linalg.norm(tri[(i+1)%3]-tri[i]) for i in range(3)]
        k=int(np.argmax(lengths));a=tri[k];b=tri[(k+1)%3];c=tri[(k+2)%3]
        length=lengths[k];ex=(b-a)/length;projection=float(np.dot(c-a,ex))
        ey=c-a-projection*ex;height=np.linalg.norm(ey);ey/=height
        ny=max(1,int(math.ceil(height/spacing)))
        pieces=[];ww=[]
        for left,right,rising in ((0.,projection,True),(projection,length,False)):
            if right-left<1e-10:continue
            nx=max(1,int(math.ceil((right-left)/spacing)));dx=(right-left)/nx
            xs=left+(np.arange(nx)+.5)*dx
            hs=height*(xs/projection if rising else (length-xs)/(length-projection))
            ys=hs[:,None]*(np.arange(ny)+.5)/ny
            q=a+xs[:,None,None]*ex+ys[:,:,None]*ey
            pieces.append(q.reshape(-1,3));ww.append(np.repeat(hs*dx/ny,ny))
        p=np.concatenate(pieces);weight=np.concatenate(ww)
        points.append(p);normals.append(np.tile(cross/(2*area),(len(p),1)))
        ids.append(np.full(len(p),fid,np.int32));weights.append(weight)
    return tuple(np.concatenate(a) for a in (points,normals,ids,weights))


def ray_crossings(triangles,xy,pitch,chunk=256,diagnostics=None):
    """Sorted Z intersections for arbitrary XY rays; mesh-only even/odd occupancy.

    Each triangle is evaluated only in its projected bounding rectangle. Duplicate
    hits at triangle seams are coalesced. At most 64 intersections are supported.
    """
    origin=xy[0]; shape=xy[1]
    if int(shape[0])*int(shape[1])>8_000_000:
        raise ValueError('Integration grid exceeds 8 million cells; unsupported within the memory budget')
    # Allocate only intersections actually encountered, not 64 full planes.
    # The 64-hit complexity ceiling remains unchanged.
    layers=np.full((4,shape[1],shape[0]),np.inf,np.float32)
    signs=np.zeros(layers.shape,np.int8)
    counts=np.zeros((shape[1],shape[0]),np.uint8)
    u_all=triangles[:,1]-triangles[:,0];w_all=triangles[:,2]-triangles[:,0];det_all=u_all[:,0]*w_all[:,1]-u_all[:,1]*w_all[:,0]
    low=np.maximum(0,np.ceil((triangles[:,:,:2].min(axis=1)-origin)/pitch-1e-7).astype(int));high=np.minimum(shape-1,np.floor((triangles[:,:,:2].max(axis=1)-origin)/pitch+1e-7).astype(int))
    active=np.flatnonzero((np.abs(det_all)>=1e-12)&(high>=low).all(1))
    for k in active:
        v,u,w,det,ij0,ij1=triangles[k],u_all[k],w_all[k],det_all[k],low[k],high[k]
        x=origin[0]+np.arange(ij0[0],ij1[0]+1)*pitch-v[0,0]
        stripe=max(1,65536//max(1,len(x)))
        for row0 in range(ij0[1],ij1[1]+1,stripe):
            row1=min(ij1[1]+1,row0+stripe)
            y=origin[1]+np.arange(row0,row1)*pitch-v[0,1]
            a=(x[None,:]*w[1]-y[:,None]*w[0])/det;b=(y[:,None]*u[0]-x[None,:]*u[1])/det
            yy,xx=np.where((a>=-1e-7)&(b>=-1e-7)&(a+b<=1+1e-7))
            z=(v[0,2]+a[yy,xx]*u[2]+b[yy,xx]*w[2]).astype(np.float32)
            yy+=row0;xx+=ij0[0]
            c=counts[yy,xx]
            duplicate=np.zeros(len(z),bool)
            for k in range(int(c.max(initial=0))):
                duplicate |= (np.abs(layers[k,yy,xx]-z)<1e-5)&(signs[k,yy,xx]==(1 if det>0 else -1))
            yy=yy[~duplicate];xx=xx[~duplicate];z=z[~duplicate];c=c[~duplicate]
            if np.any(c>=64):raise ValueError('More than 64 dexel intersections: unsupported complexity')
            required=int(c.max(initial=0))+1
            if required>len(layers):
                grow=min(64,max(required,2*len(layers)))-len(layers)
                layers=np.concatenate((layers,np.full((grow,*layers.shape[1:]),np.inf,np.float32)))
                signs=np.concatenate((signs,np.zeros((grow,*signs.shape[1:]),np.int8)))
            layers[c,yy,xx]=z;signs[c,yy,xx]=1 if det>0 else -1;counts[yy,xx]+=1
    bad_y,bad_x=np.where(counts%2)
    if diagnostics is not None:
        diagnostics['tangent_ray_retries']=len(bad_x)
        diagnostics['maximum_xy_perturbation_mm']=pitch*.113 if len(bad_x) else 0.
    if len(bad_x)>1000:raise ValueError(f'{len(bad_x)} unmatched rays: mesh extraction is incomplete')
    if len(bad_x):
        # A ray exactly on a silhouette/STEP seam has ambiguous parity. Retry
        # that single dexel at tiny deterministic offsets; a genuinely open
        # mesh remains odd and is rejected, never silently filled.
        v=triangles[:,0];u=triangles[:,1]-v;w=triangles[:,2]-v
        det=u[:,0]*w[:,1]-u[:,1]*w[:,0];nonvertical=np.abs(det)>1e-12
        safe=np.where(nonvertical,det,1.)
        for iy,ix in zip(bad_y,bad_x):
            fixed=None
            for dx,dy in ((.0173,.0311),(-.073,.113),(.113,-.073)):
                x=origin[0]+(ix+dx)*pitch-v[:,0];y=origin[1]+(iy+dy)*pitch-v[:,1]
                a=(x*w[:,1]-y*w[:,0])/safe;b=(y*u[:,0]-x*u[:,1])/safe
                mask=nonvertical&(a>=-1e-9)&(b>=-1e-9)&(a+b<=1+1e-9)
                zz=v[mask,2]+a[mask]*u[mask,2]+b[mask]*w[mask,2]
                ss=np.sign(det[mask]);order=np.argsort(zz);values=[];orient=[]
                for index in order:
                    if any(abs(zz[index]-z)<1e-5 and ss[index]==s for z,s in zip(values,orient)):continue
                    values.append(float(zz[index]));orient.append(ss[index])
                if len(values)%2==0 and len(values)<=64:fixed=values;break
            if fixed is None:raise ValueError('Unmatched ray persists after tangent retry; mesh is not watertight')
            if len(fixed)>len(layers):
                grow=len(fixed)-len(layers)
                layers=np.concatenate((layers,np.full((grow,*layers.shape[1:]),np.inf,np.float32)))
            layers[:,iy,ix]=np.inf;layers[:len(fixed),iy,ix]=fixed;counts[iy,ix]=len(fixed)
    used=int(counts.max(initial=0))
    del signs
    layers=layers[:used];layers.sort(axis=0)
    if np.any(counts%2):
        raise ValueError(f'Odd ray intersections in {int((counts%2).sum())} rays: mesh is not watertight at integration grid')
    return layers


class StoredSetup(dict):
    """Small setup metadata plus transient mappings of completed float32 maps."""
    def __getitem__(self,key):
        value=super().__getitem__(key)
        if key in ('envelope','relaxed_envelope') and isinstance(value,Path):
            # Keep the read-only mapping handle, not a copied raster. Windows
            # reopening and faulting it for each residual batch is expensive.
            # File-backed pages remain reclaimable; raster scratch was freed.
            cache=self.__dict__.setdefault('_mappings',{})
            if key not in cache:cache[key]=np.load(value,mmap_mode='r',allow_pickle=False)
            return cache[key]
        return value

    def get(self,key,default=None):
        return self[key] if key in self else default

    def spill(self,folder):
        folder=Path(folder);self['grid'].spill(folder)
        for key in ('envelope','relaxed_envelope'):
            path=folder/(key+'.npy');np.save(path,self[key],allow_pickle=False)
            self[key]=path
