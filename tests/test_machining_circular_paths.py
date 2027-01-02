"""Round order, contour repair, safe motion and bounded strategy choice."""
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np
from scipy.spatial import cKDTree
from motor_ai_sim.machining.process import fixed_strategy as fs


def fixture():
    grid=SimpleNamespace(origin=np.array([-20.,-20.]),pitch=.5,frame=np.eye(3),top=3.)
    yy,xx=np.indices((81,81));r=np.hypot(xx*.5-20,yy*.5-20)
    mask=((r>=4)&(r<=8))|((r>=12)&(r<=18))
    mask[38:43,55:]=False  # interrupted outer arcs
    source=dict(type='milling',stage='finish',diameter_mm=4.,feed_mm_min=600.,ae_mm=1.)
    feature=dict(kind='ring',center_xy_mm=[0.,0.],radius_mm=10.,round_centres=[
        dict(center_xy_mm=[0.,0.],walls=[dict(radius_mm=6.,internal=True),dict(radius_mm=10.,internal=True),
                                      dict(radius_mm=10.,internal=False),dict(radius_mm=16.,internal=False)])])
    return grid,np.zeros(mask.shape),mask,source,feature


def test_all_walls_floors_and_notches_have_round_or_boundary_coverage():
    grid,tip,mask,source,feature=fixture()
    with patch.object(fs,'_linear',side_effect=AssertionError('Raster in round finishing')):
        path=fs.build_path(tip,grid,source,feature,[(None,mask)])
    assert path['strategy_id']=='circular' and path['straight_rows_share']==0
    points=np.array([p['end_mm'][:2] for p in path['primitives'] if p['motion']=='cut'])
    yy,xx=np.nonzero(mask)
    assert cKDTree(points).query(grid.origin+np.column_stack((xx,yy))*grid.pitch)[0].max()<=1.+1e-8
    radii=np.linalg.norm(points,axis=1)
    for wall in (4,8,12,18):assert np.min(abs(radii-wall))<grid.pitch


def test_offset_hole_uses_its_own_centre():
    grid,tip,mask,source,feature=fixture()
    feature['round_centres'].append(dict(center_xy_mm=[10.,0.],walls=[dict(radius_mm=5.,internal=True)]))
    yy,xx=np.indices(mask.shape);local=np.hypot(xx*.5-30,yy*.5-20)
    mask=(local>=1)&(local<=3)
    path=fs.build_path(tip,grid,source,feature,[(None,mask)])
    circular=[p for p in path['primitives'] if p.get('pattern')=='circular' and p['motion']=='cut']
    assert len(circular)>24
    assert all(np.linalg.norm(np.array(p['end_mm'][:2])-[10.,0.])<3.6 for p in circular)
    assert all(r['feed_mm_min']<source['feed_mm_min'] for p,r in zip(path['primitives'],path['timing']['records']) if p in circular)


def test_contour_cleanup_never_rasters_and_keeps_safe_heights():
    grid,tip,mask,source,feature=fixture()
    mask[:]=True;tip[:,40:]=4.
    with patch.object(fs,'_linear',side_effect=AssertionError('Raster in contour')):
        path=fs.build_candidate(tip,grid,source,feature,[(None,mask)],'contour')
    for p in path['primitives']:
        if p['motion']=='rapid':continue
        points=np.linspace(p['start_mm'],p['end_mm'],21)
        ij=np.rint((points[:,:2]-grid.origin)/grid.pitch).astype(int)
        assert np.all(points[:,2]+1e-8>=tip[ij[:,1],ij[:,0]])
    assert path['straight_rows_share']==0


def test_setup_axis_uses_all_faces_when_operation_names_only_floor():
    grid,_,_,_,_=fixture()
    model=dict(bbox_mm=[[-20,-20,0],[20,20,3]],faces=[dict(face=1,type='Plane'),
        dict(face=2,type='Cylinder',axis=[0,0,1],axis_origin_mm=[3,4,0],radius_mm=12,area_mm2=100,internal=False),
        dict(face=3,type='Cylinder',axis=[0,0,1],axis_origin_mm=[3,4,1],radius_mm=6,area_mm2=50,internal=True)])
    feature=fs.feature_for(dict(faces=[1]),model,grid)
    assert feature['center_xy_mm']==[3,4]
    assert len(feature['round_centres'][0]['walls'])==2


def test_round_preferred_within_ten_percent_but_not_beyond():
    grid,tip,mask,source,feature=fixture();source=dict(source,type='roughing',stage='rough')
    for round_time,expected in [(10.9,'circular'),(11.1,'linear_x')]:
        def candidate(*args,**kwargs):
            strategy=args[5]
            if strategy=='linear_x':assert kwargs['deadline'] is None
            minutes={'circular':round_time,'linear_x':10.,'linear_y':10.2,'contour':12.,'spiral':13.}[strategy]
            return dict(strategy_id=strategy,timing=dict(total_minutes=minutes),primitives=[])
        with patch.object(fs,'build_candidate',side_effect=candidate):
            path=fs.build_path(tip,grid,source,feature,[(0.,mask)])
        assert path['strategy_id']==expected
        assert set(path['candidate_minutes'])==set(('circular','linear_x','linear_y','contour','spiral'))


def test_linear_reports_actual_straight_row_length():
    grid,tip,mask,source,feature=fixture();mask[:]=True
    path=fs.build_candidate(tip,grid,source,feature,[(None,mask)],'linear_x')
    assert path['straight_rows_share']>.8
    assert abs(sum(path['cut_pattern_length_mm'].values())-path['cut_length_mm'])<1e-7


def test_original_offset_bore_feed_centre_is_preserved_for_linear_candidate():
    grid,_,_,_,_=fixture()
    model=dict(bbox_mm=[[-20,-20,0],[20,20,3]],faces=[
        dict(face=1,type='Cylinder',axis=[0,0,1],axis_origin_mm=[0,0,0],radius_mm=18,area_mm2=200,internal=False),
        dict(face=2,type='Cylinder',axis=[0,0,1],axis_origin_mm=[10,0,0],radius_mm=3,area_mm2=20,internal=True)])
    feature=fs.feature_for(dict(faces=[2]),model,grid)
    assert feature['kind']=='bore' and feature['center_xy_mm']==[10,0]
    assert feature['round_centres'][0]['center_xy_mm']==[0,0]
