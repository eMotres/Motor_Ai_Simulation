"""Restricted external turning check for exact, solid bodies of revolution.

A rectangular W1, R0 grooving blade sweeps radially. Its 8 mm radial extension
and 12 mm wide holder are explicit assumptions. Internal bores, toroids and
non-revolution bodies are deliberately not credited by this small model.
"""
import numpy as np
from scipy import ndimage as ndi


def external_turning(model,triangles,assessment,pitch=.05):
    result=dict(assessment)
    result['credited']=False
    result['tool']={'name':'TURN_W1_R0','width_mm':1.,'corner_radius_mm':0.,
                    'radial_extension_mm':8.,'holder_width_mm':12.,
                    'source':'declared default assumption; replace with shop tooling before release'}
    if not result['body_of_revolution']:return result
    if any(f['type'] not in ('Plane','Cylinder') or f.get('internal') for f in model['faces']):
        result['limitation']='External stepped solid bars only; internal/tapered/toroidal turning requires another checker.'
        return result
    axis=np.array(result['axis']);center=np.array(result['axis_origin_mm'])
    p=triangles-center;z=p@axis;r=np.linalg.norm(p-z[:,:,None]*axis,axis=2)
    zmin=float(z.min());zmax=float(z.max());margin=7.
    zgrid=np.arange(zmin-margin+pitch/2,zmax+margin,pitch)
    profile=np.full(len(zgrid),-1000.,np.float32)
    for zz,rr in zip(z,r):
        for i,j in ((0,1),(1,2),(2,0)):
            if abs(zz[j]-zz[i])<1e-10:continue
            ids=np.flatnonzero((zgrid>=min(zz[i],zz[j])-1e-8)&(zgrid<=max(zz[i],zz[j])+1e-8))
            fraction=(zgrid[ids]-zz[i])/(zz[j]-zz[i])
            np.maximum.at(profile,ids,rr[i]+fraction*(rr[j]-rr[i]))
    blade_size=2*int(np.floor(.5/pitch))+1
    holder_size=2*int(np.floor(6./pitch))+1
    tip=np.maximum(ndi.maximum_filter1d(profile,blade_size,mode='constant',cval=-1000.),
                   ndi.maximum_filter1d(profile,holder_size,mode='constant',cval=-1000.)-8.)
    swept=ndi.minimum_filter1d(tip,blade_size,mode='constant',cval=1000.)
    active=profile>=0
    error=np.maximum(0.,swept[active]-profile[active])
    result.update({'profile_z_mm':zgrid[active].tolist(),'profile_radius_mm':profile[active].tolist(),
                   'swept_radius_mm':swept[active].tolist(),'pitch_mm':pitch,
                   'maximum_radial_residual_mm':float(error.max(initial=0)),
                   'verified':True,'credited':bool(np.all(error<.025)),
                   'limitation':'External stepped solid bar only. Two chuckings assumed; clamping, centre support and tool forces are not checked.',
                   'suggestion':'Turn OD and shoulders, plunge external groove with TURN_W1_R0, face first end; reverse and face second end.'})
    return result


def apply_turning(result,model,triangles):
    result['turning']=external_turning(model,triangles,result['turning'])
    if not result['turning']['credited']:return
    result['milling_only']={'verdict':result['verdict'],'issues':result['issues'],
                            'remaining_material':result['remaining_material'],
                            'setup_selection':result['setup_selection']}
    result['verdict']='ready';result['issues']=[];result['small_cutter_regions']=[]
    result['remaining_material']={'volume_mm3':0.,'raw_discrete_volume_mm3':0.,'uncertain_skin_volume_mm3':0.,
                                  'regions':[],'meaning':'External turning sweep covers the radial profile within 0.025 mm; milling-only residual retained separately.'}
    result['setup_selection']={'ids':['T1','T2'],'method':'two-sided external turning; two chuckings assumed',
                               'global_surface_optimum_proven':False,'unreachable_witnesses':0}
    for s in result['setups']:s['selected']=False
    axis=result['turning']['axis'];areas=model['area_mm2'];bb=np.array(model['bbox_mm'])
    stock=np.array(result['input']['stock_bbox_mm'])
    volume=float(np.prod(stock[1]-stock[0])-model['volume_mm3'])
    d=2*max(result['turning']['profile_radius_mm']);rpm=min(5000,180000/(np.pi*d));feed=rpm*.03
    mrr=np.pi*d*.5*feed
    minutes=volume/mrr+areas/(feed*.5)
    result['strategy']=[]
    for i,sign in enumerate((1,-1)):
        result['strategy'].append({'setup':f'T{i+1}','side_up':[sign*x for x in axis],'cutter':'TURN_W1_R0',
                                   'faces':[f['face'] for f in model['faces']],
                                   'finished_area_mm2':areas/2,'allocated_removed_volume_mm3':volume/2,
                                   'depth_mm':max(result['turning']['profile_radius_mm'])-min(result['turning']['profile_radius_mm']),
                                   'depth_to_diameter':None,'warning':None,'estimated_minutes':minutes/2,
                                   'cutting_data':{'vc_m_min':180,'rpm':rpm,'f_mm_rev':.03,'radial_ap_mm':.5,'feed_mm_min':feed}})
    result['estimated_cutting_minutes']=minutes
    result['optimisation_questions']=['Is the assumed W1, R0 external grooving blade available, and are both chuckings accessible?']
    result['limitations']=[s for s in result['limitations'] if not s.startswith('Turning recommendation')]
    result['limitations'].append(result['turning']['limitation'])
