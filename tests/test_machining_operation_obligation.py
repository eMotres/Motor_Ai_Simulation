"""Independent legacy sweep obligation on a small exact world lattice."""
from types import SimpleNamespace

import numpy as np

from motor_ai_sim.machining.checker.kernel import Cutter, Dexel, profile_layers
from motor_ai_sim.machining.process.fields import _swept_level, RETAINED


from motor_ai_sim.machining.planner import operation_obligation as obligation

def _prepared(*,rough=False):
    grid=Dexel(np.eye(3),np.array([.5,.5]),1.,
               np.zeros((5,5),np.float32),4.,0.)
    tool=Cutter('D2',2.,flute_length=6.,shank_diameter=2.,stickout=8.)
    tip=np.zeros((5,5),float)
    return SimpleNamespace(grid=grid,tool=tool,tip=tip,
                           source={'setup':'S1'},step_down=1.5 if rough else 0.)


def test_obligation_matches_legacy_nearest_map_for_each_stock_slice():
    prepared=_prepared()
    current=np.ones((4,4,4),bool)
    target=np.zeros_like(current);target[1,1,1]=True
    result=obligation.operation_obligation(
        prepared,current_stock_zyx=current,target_mask_zyx=target,
        stock_origin_xyz=np.zeros(3),stock_pitch_mm=1.)
    direct=np.zeros_like(current)
    order=np.zeros_like(prepared.tip,dtype=np.uint64)
    layers=profile_layers(prepared.tool,prepared.grid.pitch)
    for zi in range(4):
        axial=zi+.5
        swept=_swept_level(prepared.tip,prepared.grid,layers,0.,order,1,2,
                           axial,1,None)!=RETAINED
        direct[zi]=swept[:4,:4]
    assert result['legacy_target_overlap_cells']==int(np.count_nonzero(direct&target))
    np.testing.assert_array_equal(result['required_mask_zyx'],direct&~target)
    assert result['required_cells']==int(np.count_nonzero(direct&~target))
    assert result['axial_bins_evaluated']==4


def test_base_hold_excludes_only_nontarget_cells_at_base():
    prepared=_prepared()
    current=np.ones((4,4,4),bool)
    target=np.zeros_like(current);target[0,1,1]=True
    result=obligation.operation_obligation(
        prepared,current_stock_zyx=current,target_mask_zyx=target,
        stock_origin_xyz=np.zeros(3),stock_pitch_mm=1.,
        is_base_setup=True,base_top=1.5,base_frame=np.eye(3))
    assert not result['required_mask_zyx'][0].any()
    assert not result['required_mask_zyx'][1].any()
    assert result['legacy_target_overlap_cells']==1
    assert result['required_mask_zyx'][2].any()


def test_explicit_rough_levels_match_legacy_cut_heights():
    prepared=_prepared(rough=True)
    prepared.source['replay_rough_levels_mm']=[3.,1.]
    current=np.ones((4,4,4),bool)
    target=np.zeros_like(current)
    result=obligation.operation_obligation(
        prepared,current_stock_zyx=current,target_mask_zyx=target,
        stock_origin_xyz=np.zeros(3),stock_pitch_mm=1.)
    order=np.zeros_like(prepared.tip,dtype=np.uint64)
    layers=profile_layers(prepared.tool,prepared.grid.pitch)
    direct=np.zeros_like(current)
    for zi in range(4):
        direct[zi]=(_swept_level(
            prepared.tip,prepared.grid,layers,prepared.step_down,order,1,2,
            zi+.5,1,prepared.source['replay_rough_levels_mm'])!=RETAINED)[:4,:4]
    np.testing.assert_array_equal(result['required_mask_zyx'],direct)
    assert not result['required_mask_zyx'][0].any()
    assert result['required_mask_zyx'][-1].any()

