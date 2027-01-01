"""Implicit raster levels extend through allowance below nominal grid depth."""
from types import SimpleNamespace
import numpy as np
from motor_ai_sim.machining.process.strategy_replay import build_operation_path


def test_rough_path_covers_owned_allowance_below_nominal_levels():
    grid = SimpleNamespace(origin=np.array([.1, .1]), pitch=.2,
                           frame=np.eye(3), top=1., bottom=0.)
    tip = np.full((5, 5), -4., np.float32)
    removed = np.full((1, 5, 5), 10, np.uint16)
    op = dict(id='M1', stage='rough', time_start_tick=1, time_end_tick=1000)
    source = dict(type='roughing', ap_mm=1., ae_mm=.2, feed_mm_min=600.)
    path, locations, ticks, audit = build_operation_path(
        op, source, grid, tip, SimpleNamespace(diameter=.4), [(.2, 0.)],
        {'bbox_mm': [[0., 0., -4.], [1., 1., 1.]]},
        removed, np.array([0., 0., -3.4]), .2)
    assert len(locations) == 25 and audit['removed_cells'] == 25
    assert np.all((ticks > 1) & (ticks < 1000))
    assert min(p['end_mm'][2] for p in path['primitives']) == -4.


def test_finish_visits_each_floor_once_in_rated_depth_bands():
    grid=SimpleNamespace(origin=np.array([.1,.1]),pitch=.2,frame=np.eye(3),top=2.,bottom=0.)
    tip=np.zeros((9,9),np.float32);tip[:,5:]=1.
    removed=np.full((1,9,9),10,np.uint16)
    path,_,_,_=build_operation_path(
        dict(id='M1',stage='finish',time_start_tick=1,time_end_tick=1000),
        dict(type='milling',ap_mm=.5,ae_mm=.2,feed_mm_min=600.),grid,tip,
        SimpleNamespace(diameter=.4,flute_length=2.),[(.2,0.)],
        {'bbox_mm':[[0,0,0],[2,2,2]]},removed,np.array([0.,0.,1.4]),.2)
    assert len(path['level_ranges'])<=3  # floors plus their wall strips, not ten voxel slices
    assert path['work_centres']==81
    for primitive in path['primitives']:
        if primitive['motion']=='cut':
            assert primitive['end_mm'][2] in (0.,1.)


def test_empty_dexel_sentinel_is_not_a_finishing_plunge_depth():
    grid=SimpleNamespace(origin=np.array([.1,.1]),pitch=.2,frame=np.eye(3),top=1.,bottom=0.)
    path,_,ticks,_=build_operation_path(
        dict(id='M1',stage='finish',time_start_tick=1,time_end_tick=1000),
        dict(type='milling',ap_mm=.5,ae_mm=.2,feed_mm_min=600.),grid,np.full((5,5),-1000.,np.float32),
        SimpleNamespace(diameter=.4,flute_length=2.),[(.2,0.)],{'bbox_mm':[[0,0,0],[1,1,1]]},
        np.full((1,5,5),10,np.uint16),np.zeros(3),.2)
    assert min(p['end_mm'][2] for p in path['primitives'])>=0
    assert path['timing']['total_minutes']<1
    assert np.all(ticks<1000)
