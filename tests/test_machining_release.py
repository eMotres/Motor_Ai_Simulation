"""Release regressions: process-owned markings/threads and exact small-tool places."""
import copy
import math
import numpy as np
import pytest
from motor_ai_sim.machining.small_tools import annotate_small_regions, small_cutter_explanations
from motor_ai_sim.machining.checker.engraving import engraving_issue, engraving_operations, marking_points


def small_fixture(span=math.pi):
    tool={'name':'Test D2','diameter':2.,'kind':'endmill'}
    model={'faces':[{'face':7,'type':'Cylinder','internal':True,'radius_mm':1.,'u_span_rad':span}]}
    check={'input':{'cutters':[tool]},'strategy':[{'setup':'S1','cutter':tool['name'],'faces':[7]}],
           'inner_radii':[{'face':7,'radius_mm':1.,'point_mm':[12.,0.,0.]}]}
    return model,check


def test_source_thread_core_is_not_a_small_milling_corner():
    model,check=small_fixture(2*math.pi)
    check['declared_threads']=[{'thread':'M2.5x0.45','faces':[7],'process_faces':[7]}]
    annotate_small_regions(check,model)
    assert check['strategy'][0]['small_cutter'] is False
    assert check['declared_threads'][0]['thread']=='M2.5x0.45'


def test_real_half_round_notch_keeps_d2_and_a_unique_location():
    model,check=small_fixture()
    check['strategy'].append(dict(check['strategy'][0],setup='S2'))
    annotate_small_regions(check,model)
    result=small_cutter_explanations({'regions':check['strategy'],'process_tools':check['input']['cutters']})
    assert len(result)==1
    assert (result[0]['diameter_mm'],result[0]['kind'],result[0]['count'],result[0]['radius_mm'],result[0]['z_mm'])==(2.,'half_round_notch',1,1.,0.)
    assert result[0]['locations'][0]['point_mm']==[12.,0.,0.]


def test_catalogue_requirement_retains_its_local_place():
    result=small_cutter_explanations({'tool_requirements':[{'diameter_mm':1.,'locations':[
        {'kind':'recess','point_mm':[4.,5.,-3.]}]}]})
    assert result[0]['z_mm']==-3.
    assert result[0]['diameter_mm']==1.


def marking_fixture():
    triangles=np.array([[[0.,0.,0.],[1.,0.,0.],[1.,4.,0.]],[[0.,0.,0.],[1.,4.,0.],[0.,4.,0.]]])
    mark={'id':'engraving-1','cap_face':1,'faces':[1,2,3,4,5],'edges':[10,11],
          'support_face':6,'depth_mm':.4,'raised':False,'stroke_width_mm':1.,
          'direction':[0.,0.,1.],'point_mm':[.5,2.,0.],
          'outline_length_mm':10.,'cap_area_mm2':4.}
    return mark,triangles,np.array([1,1])


def test_marking_edge_is_process_owned_but_neighbour_corner_is_not():
    mark,tri,ids=marking_fixture()
    assert engraving_issue({'kind':'sharp_concave_edge','edge':10},[mark],np.empty((0,3)),tri,ids,True)
    assert not engraving_issue({'kind':'sharp_concave_edge','edge':99,'faces':[6,7]},[mark],np.empty((0,3)),tri,ids,True)
    assert not engraving_issue({'kind':'unreached_surface','faces':[6]},[mark],np.empty((0,3)),tri,ids,True)


def test_marking_residual_requires_complete_extrusion_ownership():
    mark,tri,ids=marking_fixture()
    issue={'kind':'swept_residual','bbox_mm':[[0.,0.,0.],[2.,4.,.4]]}
    good=np.array([[.4,1.,.2],[.6,2.,.3]])
    assert engraving_issue(issue,[mark],good,tri,ids,True)
    assert not engraving_issue(issue,[mark],good,tri,ids,False)
    assert not engraving_issue(issue,[mark],np.vstack([good,[1.5,2.,.2]]),tri,ids,True)
    assert not marking_points(np.array([[.5,2.,.8]]),[mark],tri,ids)[0]
    mark['raised']=True
    assert marking_points(np.array([[.5,2.,-.2]]),[mark],tri,ids)[0]
    assert not marking_points(np.array([[.5,2.,.2]]),[mark],tri,ids)[0]


def test_engraving_has_its_own_positive_explicitly_assumed_time():
    mark,_,_=marking_fixture();original=copy.deepcopy(mark)
    rows=engraving_operations([mark],{'engraving':{'feed_mm_min':200.,'depth_per_pass_mm':.1}})
    assert len(rows)==1 and rows[0]['type']=='engraving'
    assert rows[0]['cutting_min']==pytest.approx(.1)  # 5 mm x 4 passes / 200.
    assert rows[0]['assumed'] and rows[0]['rpm'] is None
    assert mark==original
    assert engraving_operations([], {})==[]
    with pytest.raises(ValueError):engraving_operations([mark],{'engraving':{'feed_mm_min':0}})


@pytest.mark.parametrize('raised',[False,True])
def test_closed_shallow_text_topology_and_deep_pocket_controls(tmp_path,raised):
    App=pytest.importorskip('FreeCAD')
    import Part
    from motor_ai_sim.machining.checker.freecad_adapter import load_step
    # Two narrow closed glyphs, including an inner counter (0); no font file.
    zero=Part.makeBox(4,6,.4,App.Vector(2,2,0)).cut(Part.makeBox(2,4,1,App.Vector(3,3,-.2)))
    seven=Part.makeBox(4,1,.4,App.Vector(8,7,0)).fuse(Part.makeBox(1,5,.4,App.Vector(11,2,0))).removeSplitter()
    plate=Part.makeBox(20,12,3,App.Vector(0,0,-3))
    if raised:shape=plate.fuse(zero).fuse(seven).removeSplitter()
    else:
        zero.translate(App.Vector(0,0,-.4));seven.translate(App.Vector(0,0,-.4))
        shape=plate.cut(zero).cut(seven).removeSplitter()
    # A deep narrow slot and a broad shallow pocket must retain ordinary machining.
    shape=shape.cut(Part.makeBox(1,4,1,App.Vector(16,2,-1))).cut(Part.makeBox(3,3,.4,App.Vector(2,9,-.4))).removeSplitter()
    path=tmp_path/'marking.step';shape.exportStep(str(path))
    model,_,_=load_step(path)
    marks=model['engravings']
    assert len(marks)==2
    assert all(m['raised']==raised and m['depth_mm']==pytest.approx(.4) and m['stroke_width_mm']<=1.51 for m in marks)
    assert all(m['bbox_mm'][1][0]<13 for m in marks)


def test_thread_radius_exclusion_does_not_remove_unrelated_corner():
    model,check=small_fixture()
    check['declared_threads']=[{'faces':[99],'process_faces':[99]}]
    annotate_small_regions(check,model)
    assert check['strategy'][0]['small_cutter']


def test_engraving_ownership_precedes_the_check_verdict(monkeypatch):
    from motor_ai_sim.machining.checker import process_policy
    mark,tri,ids=marking_fixture()
    model={'faces':[{'face':1,'type':'Plane','normal':[0.,0.,1.],
                     'center_mm':[.5,2.,0.],'area_mm2':4.}],
           'bbox_mm':[[0.,0.,-3.],[20.,12.,.4]],'volume_mm3':700.,
           'concave_edges':[],'engravings':[mark]}
    result={'input':{'cutters':[{'name':'Test D2','diameter':2.}],
                     'stock_bbox_mm':[[-1.,-1.,-4.],[21.,13.,1.]],'material':'steel'},
            'input_sha256':'test','verdict':'not makeable: 1 places','small_cutter_regions':[],
            'issues':[{'id':1,'kind':'sharp_concave_edge','edge':10,'point_mm':[0.,0.,0.],'length_mm':1.}],
            'setups':[{'id':'S1','direction':[0.,0.,1.]}],'drill_options':[],
            'remaining_material':{'samples':0},'resolution':{'reach_grid_mm':.05},
            'setup_selection':{},'optimisation_questions':[]}
    samples=(np.array([[.5,2.,0.]]),np.array([[0.,0.,1.]]),np.array([1]),np.array([4.]),np.array([0]),np.array([0]))
    monkeypatch.setattr(process_policy,'assess_internal_turning',lambda *a,**k:{'required':False,'credited':False})
    process_policy.apply_process_policy(result,model,tri,ids,samples)
    assert result['verdict']=='ready'
    assert result['issues']==[] and result['strategy']==[]
    assert result['engraving_evidence'][0]['edge']==10
    assert result['milling_evidence']['issues'][0]['edge']==10
    assert result['engravings']==[mark]
