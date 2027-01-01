"""Axial boring/grooving-bar clearance in a sampled coaxial internal profile."""
import numpy as np
from scipy import ndimage as ndi
from .process_geometry import principal_axis

def assess_internal_turning(model,triangles,face_ids,pitch=.05,tool_override=None,catalogue=None,material="aluminium"):
    axis,origin,_=principal_axis(model['faces']);parts=[];faces=[]
    for f in model['faces']:
        if f['type'] not in ('Cylinder','Cone','Toroid') or abs(np.dot(f['axis'],axis))<.99999 or np.linalg.norm(np.cross(np.array(f['axis_origin_mm'])-origin,axis))>.001:continue
        tri=triangles[face_ids==f['face']]
        q=tri.mean(1)-origin;z=q@axis;rad=q-z[:,None]*axis
        n=np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0]);dot=np.einsum('ij,ij->i',rad,n)
        if dot.sum()>=0:continue
        if f['type']=='Cylinder' and f.get('u_span_rad',0)<2*np.pi-1e-5:continue
        parts.append(tri);faces.append(f['face'])
    result={'method':'0.05 mm coaxial internal radial profile + bar body/insert/entry/holder reach','verified':False,'required':False,'credited':False,'regions':[],'axis':axis.tolist(),'origin_mm':origin.tolist()}
    if not parts:return result
    tri=np.concatenate(parts)-origin;z=tri@axis;r=np.linalg.norm(tri-z[:,:,None]*axis,axis=2)
    zz=np.arange(z.min()+pitch/2,z.max(),pitch);profile=np.full(len(zz),np.inf)
    for zt,rt in zip(z,r):
        for i,j in [(0,1),(1,2),(2,0)]:
            if abs(zt[j]-zt[i])<1e-10:continue
            ix=np.flatnonzero((zz>=min(zt[i],zt[j]))&(zz<=max(zt[i],zt[j])))
            if len(ix):np.minimum.at(profile,ix,rt[i]+(rt[j]-rt[i])*(zz[ix]-zt[i])/(zt[j]-zt[i]))
    if not len(zz) or not np.isfinite(profile).all():
        result['limitation']='Incomplete coaxial internal profile; no bar credit.';return result
    clear_left=np.minimum.accumulate(profile);clear_right=np.minimum.accumulate(profile[::-1])[::-1]
    trapped=profile>np.maximum(clear_left,clear_right)+.10
    if not trapped.any():
        result.update({'verified':True,'required':False,'minimum_bore_radius_mm':float(profile.min()),'faces':faces,'profile_z_mm':zz.tolist(),'profile_radius_mm':profile.tolist()});return result
    if catalogue is not None:
        from ..tool_selection import process_tool
        from ..catalogue import label
        changes=np.diff(np.r_[False,trapped,False].astype(int))
        starts=np.flatnonzero(changes==1);ends=np.flatnonzero(changes==-1);regions=[]
        radial=np.array([1.,0,0]);radial-=axis*np.dot(radial,axis)
        if np.linalg.norm(radial)<.01:radial=np.array([0.,1.,0]);radial-=axis*np.dot(radial,axis)
        radial/=np.linalg.norm(radial)
        for a,b in zip(starts,ends):
            center=(a+b-1)//2;width=float(zz[b-1]-zz[a]+pitch)
            depth=float(min(zz[b-1]-zz[0],zz[-1]-zz[a])+pitch)
            row=process_tool(catalogue,material,'grooving',width=width,depth=depth,
                             bore=2*float(profile.min()),internal=True)
            regions.append({'point_mm':(origin+zz[center]*axis+profile[center]*radial).tolist(),
                            'z_range_mm':[float(zz[a]-pitch/2),float(zz[b-1]+pitch/2)],
                            'radius_mm':float(profile[a:b].max()),'axial_width_mm':width,
                            'maximum_depth_mm':depth,'bar_reaches':bool(row),'kind':'internal_lip_or_groove',
                            'tool':label(row) if row else 'tool to be chosen',
                            'catalogue_id':row['id'] if row else None})
        result.update(verified=True,required=True,credited=all(r['bar_reaches'] for r in regions),
                      regions=regions,minimum_bore_radius_mm=float(profile.min()),faces=faces,
                      profile_z_mm=zz.tolist(),profile_radius_mm=profile.tolist(),
                      method='Coaxial profile and catalogue width, minimum bore and reach match; no swept lathe geometry',
                      limitation='Tool inventory match only; confirm lathe setup and radial cutting depth')
        return result
    tool={'name':'BORING_BAR_D4_W0.6_EXT1.2_L30','bar_diameter_mm':4.,'insert_width_mm':.6,'radial_projection_mm':1.2,'corner_radius_mm':0.,'stickout_mm':30.,'holder_diameter_mm':12.,'source':'assumed named tooling; confirm availability and cutting forces'}
    if tool_override:tool.update(tool_override)
    bar_radius=tool['bar_diameter_mm']/2;reach=tool['stickout_mm'];extension=tool['radial_projection_mm'];halfwidth=tool['insert_width_mm']/2;half=int(np.ceil(halfwidth/pitch));ok=np.zeros(len(zz),bool);entry=np.full(len(zz),0)
    for index in np.flatnonzero(trapped):
        target=profile[index];body_outer=max(bar_radius,target-extension)
        band=profile[max(0,index-half):min(len(profile),index+half+1)]
        for sign,clear,depth in [(-1,clear_left[index],zz[index]-zz[0]+pitch),(1,clear_right[index],zz[-1]-zz[index]+pitch)]:
            # Insert can enter retracted; bar is then radially displaced. The
            # body must clear every upstream throat, the cutting head its band.
            if 2*clear>=2*bar_radius+extension+.1 and body_outer<=clear+.025 and band.min()>=target-.075 and depth+halfwidth<=reach:
                ok[index]=True;entry[index]=sign;break
    # Union of the finite-width insert sweeps, not just feasible centre poses.
    swept=ndi.maximum_filter1d(np.where(ok,profile,-1e9),2*half+1,mode='constant',cval=-1e9)
    covered=swept>=profile-.075
    changes=np.diff(np.r_[False,trapped,False].astype(int));starts=np.flatnonzero(changes==1);ends=np.flatnonzero(changes==-1)
    regions=[]
    radial=np.array([1.,0,0]);radial-=axis*np.dot(radial,axis)
    if np.linalg.norm(radial)<.01:radial=np.array([0.,1.,0]);radial-=axis*np.dot(radial,axis)
    radial/=np.linalg.norm(radial)
    for a,b in zip(starts,ends):
        center=(a+b-1)//2;interior=covered[a:b]
        # End samples at a mathematical step are formed by the flat insert rim;
        # remaining unresolved bands are retained, never silently credited.
        valid=bool(interior.mean()>.95 and (zz[b-1]-zz[a]+pitch)>=tool['insert_width_mm']-.075)
        regions.append({'point_mm':(origin+zz[center]*axis+profile[center]*radial).tolist(),'z_range_mm':[float(zz[a]-pitch/2),float(zz[b-1]+pitch/2)],'radius_mm':float(profile[a:b].max()),'axial_width_mm':float(zz[b-1]-zz[a]+pitch),'bar_reaches':valid,'entry_side':int(entry[center]),'maximum_depth_mm':float(min(zz[b-1]-zz[0],zz[-1]-zz[a])+pitch),'kind':'internal_lip_or_groove','tool':tool['name']})
    result.update({'verified':True,'required':True,'credited':all(r['bar_reaches'] for r in regions),'tool':tool,'faces':faces,'regions':regions,'minimum_bore_radius_mm':float(profile.min()),'profile_z_mm':zz.tolist(),'profile_radius_mm':profile.tolist(),'limitation':'Coaxial profile and named bar clearance only. Clamping, insert availability, chatter, forces and thread intent not certified.'})
    return result
