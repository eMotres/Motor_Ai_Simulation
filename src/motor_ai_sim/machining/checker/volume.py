"""Residual material integration. All lengths mm; volumes mm3.

Fine XY dexels retain all Z intersections, including cavities and overhangs.
Only stock-minus-solid intervals left by the two Z sweeps need further sampling.
Side setup sweeps are tested at axial midpoints <= pitch apart. Component labels
use 0.5 mm bins; volumes and bounding boxes retain fine-sample coordinates.
"""
import numpy as np
from scipy import ndimage as ndi
from .kernel import ray_crossings


def remaining_material(model,triangles,setups,pitch=.05,allowance=1.,axial_cache=None):
    bb=np.array(model['bbox_mm']);stock=np.array(model.get('stock_bbox_mm',[bb[0]-allowance,bb[1]+allowance]))
    lo,hi=stock
    origin=np.floor(lo[:2]/pitch)*pitch+pitch/2
    shape=np.ceil((hi[:2]-origin)/pitch).astype(int)
    ray_diagnostics={}
    hits=ray_crossings(triangles,(origin,shape),pitch,diagnostics=ray_diagnostics)
    if axial_cache is not None:axial_cache.update(hits=hits,origin=origin,pitch=pitch)
    y,x=np.mgrid[:shape[1],:shape[0]]
    xy=np.column_stack([origin[0]+x.ravel()*pitch,origin[1]+y.ravel()*pitch])
    points=np.column_stack([xy,np.zeros(len(xy))])
    lower=np.full(len(xy),lo[2]); upper=np.full(len(xy),hi[2])
    side=[]
    for setup in setups:
        d=setup['grid'].frame[2]
        if np.dot(d,[0,0,1])>1-1e-8:
            upper=np.minimum(upper,-setup['grid'].query(setup['envelope'],points))
        elif np.dot(d,[0,0,-1])>1-1e-8:
            lower=np.maximum(lower,setup['grid'].query(setup['envelope'],points))
        else:side.append(setup)
    upper=upper.reshape(shape[1],shape[0]);lower=lower.reshape(shape[1],shape[0])
    # First/last infinity is the space outside the finite solid, clipped to stock.
    planes=[np.full_like(lower,lo[2])]+[a for a in hits]+[np.full_like(lower,np.inf)]
    bin_pitch=max(.5,float(np.max(hi-lo))/240) if pitch>.050001 else .5;bin_shape=np.ceil((hi-lo)/bin_pitch).astype(int)+1
    bins=np.zeros(tuple(bin_shape),float)
    minimum=np.full((bins.size,3),np.inf,np.float32)
    maximum=np.full((bins.size,3),-np.inf,np.float32)
    representative=np.zeros((bins.size,3),np.float32)
    sample_count=0; raw_volume=0.;cloud=[];cloud_count=0
    # Quantisation skin is separately reported, not called a manufacturing defect.
    skin=(.075 if pitch<=.050001 else max(.075,1.5*pitch))
    skin_volume=0.
    def classify(p):
        keep=np.ones(len(p),bool)
        for setup in side:
            active=np.flatnonzero(keep)
            if not len(active):break
            keep[active]&=setup['grid'].query(setup['envelope'],p[active])<0
        # A point is robustly residual only if it remains after every sweep
        # is relaxed by the declared sampling tolerance in spindle direction.
        robust=keep.copy()
        for setup in setups:
            active=np.flatnonzero(robust)
            if not len(active):break
            robust[active]&=setup['grid'].query(setup.get('relaxed_envelope',setup['envelope']),p[active]) < -skin
        return keep,robust
    for a,b in zip(planes[0::2],planes[1::2]):
        start=np.maximum(a,lower);end=np.minimum(np.minimum(b,upper),hi[2])
        mask=np.isfinite(start)&(end>start+1e-6)
        iy,ix=np.where(mask)
        if not len(ix):continue
        starts=start[iy,ix];ends=end[iy,ix]
        xx=origin[0]+ix*pitch; yy=origin[1]+iy*pitch
        # Column batches bound temporary allocations on tall or trapped cavities.
        batch=max(1,min(4096,200000//max(1,int(np.ceil(float((ends-starts).max())/pitch)))))
        for offset in range(0,len(ix),batch):
            sl=slice(offset,offset+batch)
            s=starts[sl];e=ends[sl];n=np.ceil((e-s)/pitch).astype(int)
            repeats=np.repeat(np.arange(len(s)),n)
            if not len(repeats):continue
            local=np.arange(len(repeats))-np.repeat(np.cumsum(n)-n,n)
            dz=np.minimum(pitch,(e-s)[repeats]-local*pitch)
            z=s[repeats]+local*pitch+dz/2
            p=np.column_stack([xx[sl][repeats],yy[sl][repeats],z])
            keep,robust=classify(p)
            raw_volume+=float(dz[keep].sum()*pitch*pitch)
            skin_volume+=float(dz[keep & ~robust].sum()*pitch*pitch)
            p=p[robust];weights=dz[robust]*pitch*pitch
            sample_count+=len(p)
            if not len(p):continue
            if cloud_count<250000:
                retained=p[:250000-cloud_count].astype(np.float32)
                cloud.append(retained);cloud_count+=len(retained)
            bi=np.floor((p-lo)/bin_pitch).astype(int)
            keys=np.ravel_multi_index(bi.T,tuple(bin_shape))
            np.add.at(bins.ravel(),keys,weights)
            order=np.argsort(keys);unique,first=np.unique(keys[order],return_index=True)
            sorted_points=p[order]
            mn=np.minimum.reduceat(sorted_points,first,axis=0)-pitch/2
            mx=np.maximum.reduceat(sorted_points,first,axis=0)+pitch/2
            minimum[unique]=np.minimum(minimum[unique],mn)
            maximum[unique]=np.maximum(maximum[unique],mx)
            representative[unique]=sorted_points[first]
    labels,count=ndi.label(bins>0,structure=np.ones((3,3,3),bool))
    regions=[]
    for label in range(1,count+1):
        keys=np.flatnonzero(labels.ravel()==label)
        volume=float(bins.ravel()[keys].sum())
        mn=minimum[keys].min(axis=0)
        mx=maximum[keys].max(axis=0)
        regions.append({'kind':'swept_residual','volume_mm3':volume,
                        'bbox_mm':[mn.tolist(),mx.tolist()],
                        'point_mm':representative[keys[np.argmax(bins.ravel()[keys])]].tolist(),
                        'bbox_center_mm':((mn+mx)/2).tolist(),'size_mm':(mx-mn).tolist(),
                        'evidence':f'{pitch:g} mm XY dexels and <= pitch axial quadrature',
                        'merge_distance_mm':bin_pitch})
    return {'volume_mm3':float(bins.sum()),'raw_discrete_volume_mm3':raw_volume,
            'uncertain_skin_volume_mm3':skin_volume,'regions':regions,
            'pitch_mm':pitch,'axial_relaxation_mm':skin,'lateral_relaxation_cells':1,'samples':sample_count,
            'ray_diagnostics':ray_diagnostics,
            '_points':np.concatenate(cloud) if cloud else np.empty((0,3),np.float32),
            'meaning':'Residual outside target solid, after union of available cutter sweeps; sampling skin excluded from robust volume'}


def thin_sections(model,triangles,pitch=.2,threshold=.8,axial_cache=None):
    from .kernel import basis
    results=[]
    for axis in ([1,0,0],[0,1,0],[0,0,1]):
        frame=basis(axis);tri=triangles@frame.T
        lo=tri.reshape(-1,3).min(axis=0);hi=tri.reshape(-1,3).max(axis=0)
        origin=np.floor(lo[:2]/pitch)*pitch+pitch/2+pitch*.0173
        shape=np.ceil((hi[:2]-origin)/pitch).astype(int)
        if axis==[0,0,1] and axial_cache and abs(round(pitch/axial_cache['pitch'])*axial_cache['pitch']-pitch)<1e-10:
            stride=max(1,int(round(pitch/axial_cache['pitch'])));hits=axial_cache['hits'][:,::stride,::stride];origin=axial_cache['origin'];effective_pitch=stride*axial_cache['pitch']
        else:hits=ray_crossings(tri,(origin,shape),pitch)
        for a,b in zip(hits[::2],hits[1::2]):
            valid=np.isfinite(a)&np.isfinite(b)
            thick=np.full_like(a,1e6);np.subtract(b,a,out=thick,where=valid)
            # Edge tangency slivers are not walls: require a stable interior patch.
            localmax=ndi.maximum_filter(thick,size=3)
            localmin=ndi.minimum_filter(thick,size=3)
            mask=valid&(thick>1e-4)&(localmax<threshold)&(localmax-localmin<.1)
            labels,n=ndi.label(mask)
            for label in range(1,n+1):
                yy,xx=np.where(labels==label)
                if len(xx)*pitch*pitch<.25:continue
                k=np.argmin(thick[yy,xx]);i,j=yy[k],xx[k]
                p=np.array([origin[0]+j*pitch,origin[1]+i*pitch,(a[i,j]+b[i,j])/2])@frame
                results.append({'point_mm':p.tolist(),'axis':axis,'thickness_mm':float(thick[i,j]),
                                'projected_area_mm2':len(xx)*pitch*pitch,'method':'stable axial chord, sampled; not global normal thickness'})
    return results
