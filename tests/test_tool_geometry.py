"""Synthetic geometry contracts for catalogue integration."""
import numpy as np
import pytest
from motor_ai_sim.machining.catalogue import seed, select_cutters
from motor_ai_sim.machining.checker.kernel import basis, fitting_pitch

def test_500_mm_grid_fits_all_setup_budgets():
    points = np.array([[x,y,z] for x in (0.,500.) for y in (0.,500.) for z in (0.,20.)])
    frames = [basis((0,0,1)), basis((1,0,0)), basis((0,1,0))]
    pitch = fitting_pitch(points, frames, margin=41.)
    assert .05 < pitch <= .3
    for frame in frames:
        span=np.ptp(points @ frame.T, axis=0)[:2]
        assert np.prod(np.ceil((span+82)/pitch)+3) <= 8_000_000

def test_small_part_keeps_finest_pitch():
    points=np.array([[0.,0.,0.],[20.,20.,20.]])
    assert fitting_pitch(points, [np.eye(3)], margin=10) == .05

def test_slim_nut_requires_matching_chuck_thread():
    catalogue=seed()
    slim=next(t for t in catalogue['tools'] if t['article']=='3220.50000')
    slim['enabled']=True
    catalogue['machine']['nut_id']=slim['id']
    with pytest.raises(ValueError,match='thread'): select_cutters(catalogue,'aluminium')

def test_no_enabled_matching_collet_means_no_milling_credit():
    catalogue=seed()
    for row in catalogue['tools']:
        if row['kind']=='collet': row['enabled']=False
    with pytest.raises(ValueError,match='matching collet'): select_cutters(catalogue,'aluminium')


def test_selection_is_bounded_and_largest_diameter_retained():
    from motor_ai_sim.machining.checker.kernel import Dexel
    from motor_ai_sim.machining.tool_selection import preselect
    cutters=select_cutters(seed(),'aluminium')
    grid=Dexel(np.eye(3),np.array([-20.,-20.]),1.,np.zeros((41,41),np.float32),0.,-5.)
    selected=preselect(cutters,{'faces':[{'type':'Toroid','minor_radius_mm':1}]},grid,
                       np.array([[0.,0.,0.]]),np.array([[0.,0.,1.]]),1.)
    assert len(selected)<=8
    assert max(c.diameter for _,c in selected)==max(c.diameter for c in cutters if not c.corner_radius)
    assert any(c.diameter==4 and c.corner_radius==1 for _,c in selected)


def test_long_tool_selected_only_after_short_depth_fails():
    from motor_ai_sim.machining.checker.kernel import Cutter,Dexel
    from motor_ai_sim.machining.tool_selection import preselect
    short=Cutter('short',2,flute_length=3,stickout=10)
    long=Cutter('long',2,flute_length=8,stickout=12)
    # A real wall beside the narrow pocket blocks the short tool's shank.
    # Uniform air cannot justify a longer tool merely from raw stock depth.
    h=np.full((21,21),-10.,np.float32);h[10,11]=0.
    grid=Dexel(np.eye(3),np.array([-10.,-10.]),1.,h,0.,-10.)
    for depth,expected in [(2,'short'),(5,'long')]:
        selected=preselect([short,long],{'faces':[]},grid,np.array([[0.,0.,-depth]]),np.array([[0.,0.,1.]]),0.)
        assert selected[0][1].name==expected


def test_needed_extension_accounts_for_nut_and_body_steps():
    from motor_ai_sim.machining.checker.kernel import Cutter,Dexel
    from motor_ai_sim.machining.tool_selection import needed_stickout
    h=np.full((81,81),-20.,np.float32);h[40,56]=10.
    grid=Dexel(np.eye(3),np.array([-40.,-40.]),1.,h,10.,-20.)
    tool=Cutter('real',2,flute_length=3,stickout=20,holder_steps=[(34,0),(80,19)])
    point=np.array([[0.,0.,0.]])
    assert needed_stickout(grid,point,tool)==11.
    assert needed_stickout(grid,point,tool,[(28,0),(80,19)])==3.


def test_fallback_feeds_remain_positive_and_power_limited():
    import json
    from pathlib import Path
    from motor_ai_sim.machining.planner.planning import mill_time
    import motor_ai_sim.machining.catalogue as catalogue
    rates=json.loads(Path(catalogue.__file__).with_name('default_rates.json').read_text())
    rates.update(catalogue_only=True,machine=seed()['machine'])
    for material in ('aluminium','steel'):
        rates['material']=material;rates['machine']['spindle_power_kw']=.001
        result=mill_time(1000,100,4,rates,{'teeth':3,'flute_length':10})
        assert result['rough_min']>0 and result['finish_min']>0
        assert result['cutting_data_assumed']
        assert result['rpm']<=rates['machine']['rpm_max']
        assert result['power_kw']<=.001000001
        assert result['power_ae_factor']<1 and result['power_feed_factor']<1


def test_published_feeds_override_fallback():
    import json
    from pathlib import Path
    import motor_ai_sim.machining.catalogue as catalogue
    from motor_ai_sim.machining.planner.planning import mill_time
    rates=json.loads(Path(catalogue.__file__).with_name('default_rates.json').read_text())
    rates['machine']=seed()['machine']
    result=mill_time(10,10,4,rates,{'vc_m_min':100,'fz_mm':.01,'teeth':2,'cutting_source':'maker'})
    assert not result['cutting_data_assumed'] and result['cutting_source']=='maker'
    assert result['feed_mm_min']==pytest.approx(result['rpm']*.02)


def test_process_matching_requires_size_type_reach_and_inventory():
    from motor_ai_sim.machining.tool_selection import process_tool
    cat=seed()
    assert process_tool(cat,'aluminium','drill',diameter=2.05,depth=5)
    assert process_tool(cat,'aluminium','drill',diameter=2.05,depth=100) is None
    assert process_tool(cat,'aluminium','drill',diameter=2.06,depth=5) is None
    assert process_tool(cat,'aluminium','thread_mill',thread='M66x0.75',depth=10)
    assert process_tool(cat,'aluminium','thread_mill',thread='M66x0.8',depth=10) is None
    assert process_tool(cat,'steel','boring_bar',bore=8,depth=20)
    assert process_tool(cat,'steel','boring_bar',bore=6,depth=20) is None
    assert process_tool(cat,'steel','grooving',width=.4,depth=1,internal=True,bore=8) is None


def test_real_drill_tip_and_depth_rejection():
    from motor_ai_sim.machining.checker.kernel import Dexel
    from motor_ai_sim.machining.checker.drilling import catalogue_drill_options
    face={'face':1,'type':'Cylinder','internal':True,'u_span_rad':2*np.pi,'radius_mm':1.,
          'axis':[0,0,1],'axis_origin_mm':[0,0,0],'axial_range_mm':[-5,0]}
    grid=Dexel(np.eye(3),np.array([-30.,-30.]),1.,np.full((61,61),-100.,np.float32),0.,-5.)
    setup={'id':'S1','grid':grid,'stock_top_mm':0.}
    fit=lambda *args:(np.zeros(0,bool),[1])
    rows,notes=catalogue_drill_options({'faces':[face]},[setup],seed(),'aluminium',fit)
    assert rows and rows[0]['point_angle_deg']==140
    assert rows[0]['needed_stickout_mm']<=rows[0]['maximum_stickout_mm']
    face['axial_range_mm']=[-100,0]
    rows,notes=catalogue_drill_options({'faces':[face]},[setup],seed(),'aluminium',fit)
    assert not rows and notes[0]['severity']=='note'


def test_taps_match_blind_or_through_and_disabled_tools_are_excluded():
    from motor_ai_sim.machining.tool_selection import process_tool
    cat=seed()
    for kind in ('blind','through'):
        tool=process_tool(cat,'steel','tap',thread='M3',depth=3,hole_type=kind)
        assert tool and tool['hole_type']==kind
        tool['enabled']=False
        assert process_tool(cat,'steel','tap',thread='M3',depth=3,hole_type=kind) is None


def test_reamer_match_and_missing_geometry_stays_unmatched():
    from motor_ai_sim.machining.tool_selection import process_tool
    cat=seed()
    assert process_tool(cat,'steel','reamer',diameter=2,depth=5)
    assert process_tool(cat,'steel','reamer',diameter=3,depth=5) is None


def test_dominated_holder_steps_do_not_build_wide_maps():
    from motor_ai_sim.machining.checker.kernel import Cutter,Dexel,cutter_envelope
    # A shallow finished part puts both holder steps above every obstacle.
    grid=Dexel(np.eye(3),np.array([0.,0.]),1.,np.zeros((20,20),np.float32),0.,-4.)
    tool=Cutter('real',2,flute_length=6,stickout=8.5,holder_steps=[(34,0),(80,19)],catalogue_id='real')
    field=cutter_envelope(grid,tool,1.)
    assert 17. not in grid.dilation_cache and 40. not in grid.dilation_cache
    assert np.isfinite(field).all()


def test_catalogue_holder_is_not_hidden_by_an_invented_depth_floor():
    from motor_ai_sim.machining.checker.kernel import Cutter,Dexel,cutter_envelope
    h=np.full((51,51),-20.,np.float32);h[25,35]=0.
    grid=Dexel(np.eye(3),np.array([-25.,-25.]),1.,h,0.,-20.)
    tool=Cutter('real',2,flute_length=6,stickout=8.5,holder_steps=[(34,0),(80,19)],catalogue_id='real')
    field=cutter_envelope(grid,tool,1.)
    assert 17. in grid.dilation_cache
    assert 40. not in grid.dilation_cache  # Body starts above every obstacle.
    assert field[25,25] == pytest.approx(-7.5)  # Nut wall + 1 mm clearance.


def test_open_space_does_not_force_a_longer_flute_from_stock_depth():
    from motor_ai_sim.machining.checker.kernel import Cutter,Dexel
    from motor_ai_sim.machining.tool_selection import preselect
    short=Cutter('short',2,flute_length=3,stickout=10)
    long=Cutter('long',2,flute_length=8,stickout=12)
    grid=Dexel(np.eye(3),np.array([-10.,-10.]),1.,np.full((21,21),-10.,np.float32),0.,-10.)
    selected=preselect([short,long],{'faces':[]},grid,np.array([[0.,0.,-5.]]),np.array([[0.,0.,1.]]),0.)
    assert selected[0][1].name=='short'


def test_coarse_subpixel_features_are_neutral_without_changing_fine_checks():
    from motor_ai_sim.machining.checker.process_policy import below_resolution
    for issue in ({'size_mm':[10,.2,3]},{'length_mm':.2},{'area_mm2':.01}):
        assert below_resolution(issue,.15)
        assert not below_resolution(issue,.05)
    assert not below_resolution({'size_mm':[1,1,1]},.3)
