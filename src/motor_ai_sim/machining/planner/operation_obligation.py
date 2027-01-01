"""Independent legacy-map material obligation for one milling operation.

This is the *reference* removal set, not a strategy path. It uses the exact
checker tip, profile layers, rough levels, stock lattice, and holding-base
rule that process.fields used before strategy planning. Candidate path sweeps
must cover its material cells without entering target cells.
"""
from __future__ import annotations

import math
import numpy as np

from motor_ai_sim.machining.checker.kernel import profile_layers
from motor_ai_sim.machining.planner.path_preselection import UncertifiedPath
from motor_ai_sim.machining.process.fields import _swept_level, RETAINED


def operation_obligation(prepared, *, current_stock_zyx, target_mask_zyx,
                         stock_origin_xyz, stock_pitch_mm, is_base_setup=False,
                         base_top=None, base_frame=None):
    """Return required stock mask and legacy target-overlap count.

    Axial quantization and nearest-cell lookup intentionally match replay.
    The route owner must separately pass checked owned witnesses to the
    generator for finish-wall contact even when this voxel set is empty.
    """
    current=np.asarray(current_stock_zyx)
    target=np.asarray(target_mask_zyx)
    origin=np.asarray(stock_origin_xyz,float)
    pitch=float(stock_pitch_mm)
    grid=prepared.grid
    tip=np.asarray(prepared.tip,float)
    if (current.dtype!=bool or target.dtype!=bool or current.ndim!=3 or
            target.shape!=current.shape or origin.shape!=(3,) or
            not np.isfinite(origin).all() or not math.isfinite(pitch) or pitch<=0 or
            tip.ndim!=2 or tip.shape!=grid.height.shape or not np.isfinite(tip).all()):
        raise UncertifiedPath('exact finite checker tip and matching world stock masks required')
    nz,ny,nx=current.shape
    x=origin[0]+(np.arange(nx)+.5)*pitch
    y=origin[1]+(np.arange(ny)+.5)*pitch
    z=origin[2]+(np.arange(nz)+.5)*pitch
    yy,xx=np.meshgrid(y,x,indexing='ij')
    frame=np.asarray(grid.frame,float)
    if frame.shape!=(3,3) or not np.isfinite(frame).all():
        raise UncertifiedPath('checker setup frame unavailable')
    base=None
    if is_base_setup and base_top is not None:
        base_frame=np.asarray(base_frame,float)
        if base_frame.shape!=(3,3) or not np.isfinite(base_frame).all() or not math.isfinite(float(base_top)):
            raise UncertifiedPath('held-base frame/top unavailable')
        base_xy=xx*base_frame[2,0]+yy*base_frame[2,1]
        base=np.empty_like(current)
        for zi,zv in enumerate(z):
            base[zi]=current[zi] & (base_xy+zv*base_frame[2,2]<=base_top+1e-8) & ~target[zi]
    layers=profile_layers(prepared.tool,grid.pitch)
    if not layers:
        raise UncertifiedPath('cutter profile layers unavailable')
    rows,cols=tip.shape
    order=np.zeros_like(tip,dtype=np.uint64)
    cardinal=bool(np.max(np.abs(frame[2]))>1-1e-7)
    swept_cache={}
    required=np.zeros_like(current)
    legacy_overlap=0
    rough_levels=prepared.source.get('replay_rough_levels_mm')
    for zi,zv in enumerate(z):
        local_x=xx*frame[0,0]+yy*frame[0,1]+zv*frame[0,2]
        local_y=xx*frame[1,0]+yy*frame[1,1]+zv*frame[1,2]
        axial=xx*frame[2,0]+yy*frame[2,1]+zv*frame[2,2]
        ijx=np.rint((local_x-grid.origin[0])/grid.pitch).astype(np.int32)
        ijy=np.rint((local_y-grid.origin[1])/grid.pitch).astype(np.int32)
        valid=(ijx>=0)&(ijx<cols)&(ijy>=0)&(ijy<rows)
        if not np.any(valid&current[zi]):
            continue
        ii=np.clip(ijx,0,cols-1)
        jj=np.clip(ijy,0,rows-1)
        bins=(np.rint(axial*1e8).astype(np.int64) if cardinal else
              np.floor((axial-1e-8)/grid.pitch).astype(np.int64))
        hit=np.zeros((ny,nx),bool)
        for level in np.unique(bins[valid&current[zi]]):
            if level not in swept_cache:
                axial_level=float(level)/1e8 if cardinal else float(level)*grid.pitch
                swept_cache[level]=_swept_level(
                    tip,grid,layers,prepared.step_down,order,1,2,
                    axial_level,1,rough_levels)!=RETAINED
            belonging=valid&(bins==level)&current[zi]
            hit[belonging]=swept_cache[level][jj[belonging],ii[belonging]]
        if base is not None:
            hit &= ~base[zi]
        legacy_overlap+=int(np.count_nonzero(hit&target[zi]))
        required[zi]=hit&~target[zi]
    return {'required_mask_zyx':required,
            'required_cells':int(np.count_nonzero(required)),
            'legacy_target_overlap_cells':legacy_overlap,
            'axial_bins_evaluated':len(swept_cache),
            'source':'original checker full-centre profile sweep, target-clipped for zero-target certificate',
            'owned_contact_separate':True}
