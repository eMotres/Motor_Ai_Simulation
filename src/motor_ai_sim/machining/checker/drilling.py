"""Fixed-axis through-drill alternatives, kept separate from milling time budgets."""
import math
import numpy as np
from .kernel import Cutter


def through_drill_options(model,setups,diameters,fit_function):
    options=[]
    for diameter in diameters:
        diameter=float(diameter)
        if not math.isfinite(diameter) or diameter<=0:raise ValueError('Drill diameters must be positive finite mm')
        tip_length=diameter/2/math.tan(math.radians(59))
        # Virtual flat reference at the cylinder end, shifted from the drill tip.
        virtual=Cutter(f'DRILL{diameter:g}',diameter,flute_length=8*diameter-tip_length,
                       stickout=8*diameter+5-tip_length)
        for setup in setups:
            grid=setup['grid'];direction=grid.frame[2]
            _,face_ids=fit_function(model,grid,virtual,np.empty((0,3)),np.empty(0,int),setup['stock_top_mm']-grid.top)
            for f in model['faces']:
                if f['face'] not in face_ids:continue
                axis=np.array(f['axis']);origin=np.array(f['axis_origin_mm'])
                ends=np.array([origin+x*axis for x in f['axial_range_mm']])
                bottom=float((ends@direction).min());xy=(origin@grid.frame.T)[:2]
                radius=diameter/2
                ij0=np.maximum(0,np.floor((xy-radius-grid.origin)/grid.pitch).astype(int))
                ij1=np.minimum(np.array(grid.height.shape[::-1])-1,np.ceil((xy+radius-grid.origin)/grid.pitch).astype(int))
                xx=grid.origin[0]+np.arange(ij0[0],ij1[0]+1)*grid.pitch-xy[0]
                yy=grid.origin[1]+np.arange(ij0[1],ij1[1]+1)*grid.pitch-xy[1]
                rho=np.hypot(xx[None,:],yy[:,None]);inside=rho<max(.01,radius-.075)
                cone=bottom-tip_length+rho/math.tan(math.radians(59))
                h=grid.height[ij0[1]:ij1[1]+1,ij0[0]:ij1[0]+1]
                if np.any(h[inside]>cone[inside]+.025):continue
                options.append({'face':f['face'],'setup':setup['id'],'tool':f'DRILL{diameter:g}',
                    'diameter_mm':diameter,'point_angle_deg':118.,'tip_extension_mm':tip_length,
                    'total_tip_depth_mm':setup['stock_top_mm']-bottom+tip_length,
                    'shank_diameter_mm':virtual.shank_diameter,'flute_length_from_tip_mm':8*diameter,
                    'stickout_from_tip_mm':8*diameter+5,'holder_diameter_mm':virtual.holder_diameter,
                    'evidence':'Full analytic cylinder, sampled conical-tip/entry/shank/holder clearance',
                    'use':'Alternative through-drilling operation; not added to the milling time total. Confirm breakthrough support.'})
    return options
