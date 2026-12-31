"""True D4/R1 contact-pose clearance on known R1 toroidal blends."""
import math
import numpy as np

def bullnose_contacts(model,setups,samples,tool):
    ps,ns,fs,areas,chosen,owner=samples
    face_ids=[f['face'] for f in model['faces'] if f['type']=='Toroid' and abs(f.get('minor_radius_mm',0)-1)<1e-5]
    accepted=np.zeros(len(ps),bool);newowner=owner.copy();evidence=[]
    if not face_ids:return accepted,newowner,evidence
    for si,s in enumerate(setups):
        if s.get('selected_tool_indices') is not None and not any(r['cutter']==tool.name for r in s['cutter_coverage']):continue
        grid=s['grid'];d=grid.frame[2];q=ps@grid.frame.T;n=ns@grid.frame.T
        indices=np.flatnonzero(np.isin(fs,face_ids)&(n[:,2]>=-.001)&(True if tool.catalogue_id else s['stock_top_mm']-q[:,2]<=tool.reach))
        for i in indices:
            radial=np.linalg.norm(n[i,:2]);unit=n[i,:2]/max(radial,1e-12)
            center=q[i,:2]+(1+radial)*unit;tip=q[i,2]-(1-n[i,2])
            ij=np.rint((center-grid.origin)/grid.pitch).astype(int);rad=int(math.ceil(2/grid.pitch))+1
            x0=max(0,ij[0]-rad);x1=min(grid.height.shape[1],ij[0]+rad+1);y0=max(0,ij[1]-rad);y1=min(grid.height.shape[0],ij[1]+rad+1)
            x=grid.origin[0]+np.arange(x0,x1)*grid.pitch-center[0];y=grid.origin[1]+np.arange(y0,y1)*grid.pitch-center[1]
            rho=np.hypot(x[None,:],y[:,None]);inside=rho<=2.;h=1-np.sqrt(np.maximum(0,1-np.maximum(0,rho-1)**2))
            required=(grid.height[y0:y1,x0:x1]-h)[inside].max(initial=-np.inf)
            if required>tip+(.075 if grid.pitch<=.050001 else max(.075,1.5*grid.pitch)):continue
            clear=True
            contour=[(tool.neck_diameter/2,tool.flute_length),(tool.shank_diameter/2,tool.reach)]
            contour += [(diameter/2,tool.stickout+offset) for diameter,offset in tool.holder_steps]
            for radius,axial in contour:
                if tip+axial>=grid.top:continue
                rad=int(math.ceil(radius/grid.pitch))+1;x0=max(0,ij[0]-rad);x1=min(grid.height.shape[1],ij[0]+rad+1);y0=max(0,ij[1]-rad);y1=min(grid.height.shape[0],ij[1]+rad+1)
                xx=grid.origin[0]+np.arange(x0,x1)*grid.pitch-center[0];yy=grid.origin[1]+np.arange(y0,y1)*grid.pitch-center[1];mask=xx[None,:]**2+yy[:,None]**2<=radius**2
                if grid.height[y0:y1,x0:x1][mask].max(initial=-np.inf)>tip+axial+(.075 if grid.pitch<=.050001 else max(.075,1.5*grid.pitch)):clear=False;break
            if clear and tool.catalogue_id:
                from ..tool_selection import needed_stickout,contact_tips
                clear=needed_stickout(grid,contact_tips(grid,ps[i:i+1],ns[i:i+1],tool),tool)<=tool.stickout+1e-7
            if clear:accepted[i]=True;newowner[i]=si
        evidence.append({'setup':s['id'],'candidate_witnesses':len(indices),'verified_witnesses':int((accepted&(newowner==si)).sum()),'method':'Analytic D4 R1 contact normal pose; sampled true bull profile + shank/holder entry clearance','sampling_relaxation_mm':.075})
    return accepted,newowner,evidence
