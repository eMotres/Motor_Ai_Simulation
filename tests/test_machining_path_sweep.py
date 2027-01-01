"""Synthetic exact primitive-vs-grid contact checks for scratch kernel."""
import unittest

import numpy as np

from motor_ai_sim.machining.planner.path_time import time_path
from motor_ai_sim.machining.process import path_sweep as SWEEP


def line(a,b,motion='cut'):
    return {'kind':'line','motion':motion,'level':0,'start_mm':list(a),'end_mm':list(b)}


def events(primitives, layers=((1.,0.),), axial=0.):
    timed=time_path(primitives,feed_mm_min=100.,plunge_feed_mm_min=25.,rapid_mm_min=1000.)
    return SWEEP.swept_level(primitives,timed['records'],grid_origin_xy=[0.,0.],pitch_mm=1.,
                             shape_yx=(21,21),axial_level_mm=axial,
                             profile_layers=layers,flute_length_mm=5.,
                             start_tick=100,end_tick=1100)


class SweptPrimitiveTests(unittest.TestCase):
    def test_horizontal_line_exact_disk_caps(self):
        field=events([line((5.,10.,0.),(15.,10.,0.))])
        yy,xx=np.indices(field.shape)
        nearest=np.clip(xx,5,15)
        expected=(xx-nearest)**2+(yy-10)**2<=1.
        np.testing.assert_array_equal(field!=SWEEP.RETAINED,expected)
        self.assertLess(int(field[10,5]),int(field[10,15]))
        self.assertEqual(int(field[10,10]),500)  # centre enters at x=9, not x=10

    def test_full_circle_ring_and_time(self):
        p={'kind':'arc','motion':'cut','level':0,'start_mm':[15.,10.,0.],
           'end_mm':[15.,10.,0.],'center_xy_mm':[10.,10.],'sweep_rad':2*np.pi,
           'contact_radius_mm':6.}
        field=events([p])
        yy,xx=np.indices(field.shape)
        expected=np.abs(np.hypot(xx-10,yy-10)-5.)<=1.+1e-10
        np.testing.assert_array_equal(field!=SWEEP.RETAINED,expected)
        self.assertEqual(int(field[10,15]),101)
        expected_first=100+1000*(np.pi/2-np.arccos(.98))/(2*np.pi)
        self.assertLess(abs(int(field[15,10])-expected_first),2.)

    def test_partial_arc_endpoint_caps(self):
        p={'kind':'arc','motion':'cut','level':0,'start_mm':[15.,10.,0.],
           'end_mm':[10.,15.,0.],'center_xy_mm':[10.,10.],'sweep_rad':np.pi/2}
        field=events([p])
        self.assertNotEqual(int(field[10,15]),int(SWEEP.RETAINED))
        self.assertNotEqual(int(field[15,10]),int(SWEEP.RETAINED))
        self.assertEqual(int(field[10,5]),int(SWEEP.RETAINED))
        self.assertEqual(int(field[5,10]),int(SWEEP.RETAINED))

    def test_plunge_first_contact_depends_on_axial_level(self):
        p=line((10.,10.,2.),(10.,10.,0.),'plunge')
        top=events([p],axial=1.)
        bottom=events([p],axial=0.)
        self.assertTrue(590<=int(top[10,10])<=610)
        self.assertEqual(int(bottom[10,10]),1100)
        self.assertEqual(int(top[10,12]),int(SWEEP.RETAINED))

    def test_rapid_never_removes(self):
        field=events([line((5.,10.,0.),(15.,10.,0.),'rapid')])
        self.assertFalse(np.any(field!=SWEEP.RETAINED))

    def test_tip_proof_catches_middle_hazard_and_low_rapid(self):
        tip=np.full((21,21),-1.,float)
        tip[10,10]=1.
        proof=SWEEP.certify_tip_path([line((5.,10.,0.),(15.,10.,0.))],
                                     tip_map=tip,grid_origin_xy=[0.,0.],pitch_mm=1.,stock_top_mm=2.)
        self.assertFalse(proof['certified'])
        self.assertIn('below',proof['reason'])
        clear=SWEEP.certify_tip_path([line((5.,10.,5.),(15.,10.,5.),'rapid')],
                                     tip_map=tip,grid_origin_xy=[0.,0.],pitch_mm=1.,stock_top_mm=2.,
                                     rapid_clearance_mm=1.)
        self.assertTrue(clear['certified'])
        low=SWEEP.certify_tip_path([line((5.,10.,0.),(15.,10.,0.),'rapid')],
                                   tip_map=tip,grid_origin_xy=[0.,0.],pitch_mm=1.,stock_top_mm=2.)
        self.assertFalse(low['certified'])
        tip[10,10]=np.nan
        nan=SWEEP.certify_tip_path([line((5.,10.,2.),(15.,10.,2.))],
                                   tip_map=tip,grid_origin_xy=[0.,0.],pitch_mm=1.,stock_top_mm=2.)
        self.assertEqual(nan['reason'],'NaN safe-tip cell')

    def test_exact_lattice_centre_ignores_binary_roundoff_neighbour(self):
        tip=np.full((21,21),-1.,float)
        tip[10,9]=2.
        x=0.1+10*0.2
        p=line((x,2.1,3.),(x,2.1,0.),'plunge')
        proof=SWEEP.certify_tip_path([p],tip_map=tip,
            grid_origin_xy=[0.1,0.1],pitch_mm=0.2,stock_top_mm=3.)
        self.assertTrue(proof['certified'])

    def test_checker_nearest_keeps_half_cell_ties_and_negative_border(self):
        tip=np.full((4,4),-1.,float)
        tip[1,2]=2.
        p=line((1.5,1.,1.),(1.5,1.,0.),'plunge')
        proof=SWEEP.certify_tip_path([p],tip_map=tip,grid_origin_xy=[0.,0.],
            pitch_mm=1.,stock_top_mm=1.,map_semantics='checker_nearest')
        self.assertFalse(proof['certified'])
        self.assertIn('below',proof['reason'])
        border=line((-.5,1.,1.),(-.5,1.,0.),'plunge')
        outside=SWEEP.certify_tip_path([border],tip_map=tip,grid_origin_xy=[0.,0.],
            pitch_mm=1.,stock_top_mm=1.,map_semantics='checker_nearest')
        self.assertFalse(outside['certified'])
        self.assertIn('exits retained tip map',outside['reason'])

    def test_checker_nearest_arc_closure_near_high_cell(self):
        radius=100.
        sweep=.001
        start=[radius*np.sin(sweep),radius*np.cos(sweep),0.]
        end=[0.,radius-.00005,0.]
        p={'kind':'arc','motion':'cut','level':0,'start_mm':start,'end_mm':end,
           'center_xy_mm':[0.,0.],'sweep_rad':sweep}
        # Rotate from just before +Y to the top with a tolerated endpoint
        # closure. A high cell at the last nearest-cell boundary is unsafe.
        p['start_mm']=[radius*np.sin(sweep),radius*np.cos(sweep),0.]
        p['sweep_rad']=sweep
        origin=[-.5,99.995]
        tip=np.full((5,200),-1.,float)
        tip[1,50]=2.
        proof=SWEEP.certify_tip_path([p],tip_map=tip,grid_origin_xy=origin,
            pitch_mm=.01,stock_top_mm=2.,map_semantics='checker_nearest')
        self.assertFalse(proof['certified'])

    def test_tip_proof_descending_helix_uses_segment_low_z(self):
        p={'kind':'helix','motion':'cut','level':0,'start_mm':[15.,10.,3.],
           'end_mm':[15.,10.,0.],'center_xy_mm':[10.,10.],'sweep_rad':2*np.pi}
        tip=np.full((21,21),-1.,float)
        tip[15,10]=2.5
        proof=SWEEP.certify_tip_path([p],tip_map=tip,grid_origin_xy=[0.,0.],
                                     pitch_mm=1.,stock_top_mm=3.)
        self.assertFalse(proof['certified'])

    def test_one_round_operation_same_primitives_for_time_and_sweep(self):
        plunge=line((15.,10.,5.),(15.,10.,0.),'plunge')
        circle={'kind':'arc','motion':'cut','level':0,'start_mm':[15.,10.,0.],
                'end_mm':[15.,10.,0.],'center_xy_mm':[10.,10.],
                'sweep_rad':2*np.pi,'contact_radius_mm':6.}
        path=[plunge,circle]
        tip=np.full((21,21),-1.,float)
        proof=SWEEP.certify_tip_path(path,tip_map=tip,grid_origin_xy=[0.,0.],
                                     pitch_mm=1.,stock_top_mm=4.)
        self.assertTrue(proof['certified'])
        timing=time_path(path,feed_mm_min=100.,plunge_feed_mm_min=25.,rapid_mm_min=1000.)
        field=SWEEP.swept_level(path,timing['records'],grid_origin_xy=[0.,0.],pitch_mm=1.,
                                shape_yx=(21,21),axial_level_mm=0.,
                                profile_layers=[(1.,0.)],flute_length_mm=5.,
                                start_tick=100,end_tick=1100)
        yy,xx=np.indices(field.shape)
        expected=np.abs(np.hypot(xx-10,yy-10)-5.)<=1.+1e-10
        np.testing.assert_array_equal(field!=SWEEP.RETAINED,expected)
        self.assertAlmostEqual(timing['plunge_minutes'],5./25.)
        self.assertAlmostEqual(timing['cutting_minutes'],2*np.pi*6/100.)

    def test_helix_sweep_respects_finite_flute_and_first_turn(self):
        p={'kind':'helix','motion':'cut','level':0,'start_mm':[15.,10.,2.],
           'end_mm':[15.,10.,-2.],'center_xy_mm':[10.,10.],
           'sweep_rad':2*np.pi,'contact_radius_mm':6.}
        timed=time_path([p],feed_mm_min=100.,plunge_feed_mm_min=25.,rapid_mm_min=1000.)
        field=SWEEP.swept_level([p],timed['records'],grid_origin_xy=[0.,0.],pitch_mm=1.,
                                shape_yx=(21,21),axial_level_mm=0.,
                                profile_layers=[(1.,0.)],flute_length_mm=1.,
                                start_tick=100,end_tick=1100)
        self.assertNotEqual(int(field[10,5]),int(SWEEP.RETAINED))
        self.assertNotEqual(int(field[5,10]),int(SWEEP.RETAINED))
        self.assertEqual(int(field[10,15]),int(SWEEP.RETAINED))
        self.assertTrue(599<=int(field[10,5])<=601)

    def test_finite_flute_stops_line_above_cutting_length(self):
        p=line((5.,10.,0.),(15.,10.,0.))
        self.assertFalse(np.any(events([p],axial=6.)!=SWEEP.RETAINED))
        self.assertTrue(np.any(events([p],axial=5.)!=SWEEP.RETAINED))

    def test_partial_arc_box_tracks_only_visited_quadrant(self):
        p={'kind':'arc','motion':'cut','level':0,'start_mm':[15.,10.,0.],
           'end_mm':[10.,15.,0.],'center_xy_mm':[10.,10.],'sweep_rad':np.pi/2}
        bounds=SWEEP._circular_bounds(p)
        self.assertEqual(bounds[:,0].min(),10.)
        self.assertEqual(bounds[:,1].min(),10.)
        self.assertEqual(bounds[:,0].max(),15.)
        self.assertEqual(bounds[:,1].max(),15.)

    def test_nan_timing_and_axial_slice_fail_closed(self):
        p=line((5.,10.,0.),(15.,10.,0.))
        t=time_path([p],feed_mm_min=100.,plunge_feed_mm_min=25.,rapid_mm_min=1000.)
        bad=[dict(t['records'][0],start_min=np.nan)]
        with self.assertRaisesRegex(ValueError,'monotone'):
            SWEEP.swept_level([p],bad,grid_origin_xy=[0.,0.],pitch_mm=1.,
                              shape_yx=(21,21),axial_level_mm=0.,
                              profile_layers=[(1.,0.)],flute_length_mm=5.,
                              start_tick=100,end_tick=1100)
        with self.assertRaisesRegex(ValueError,'axial'):
            SWEEP.swept_level([p],t['records'],grid_origin_xy=[0.,0.],pitch_mm=1.,
                              shape_yx=(21,21),axial_level_mm=np.nan,
                              profile_layers=[(1.,0.)],flute_length_mm=5.,
                              start_tick=100,end_tick=1100)


if __name__=='__main__':
    unittest.main()
