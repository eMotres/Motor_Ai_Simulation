import unittest
from types import SimpleNamespace
import numpy as np
from motor_ai_sim.machining.process.fixed_strategy import build_path, build_candidate
from motor_ai_sim.machining.process.point_codec import decode_points, encode_points


class FixedStrategyTests(unittest.TestCase):
    def setUp(self):
        self.tip = np.zeros((31, 41))
        self.grid = SimpleNamespace(origin=np.array([-10., -7.5]), pitch=.5,
                                    frame=np.eye(3), top=3., bottom=0.)
        self.source = dict(type='roughing', stage='rough', diameter_mm=4.,
                           feed_mm_min=600., ae_mm=1., setup='S1')
        self.feature = dict(kind='other', center_xy_mm=[0., 0.], radius_mm=None)

    def build(self, feature=None, source=None, strategy=None, mask=None):
        args=(self.tip, self.grid, source or self.source, feature or self.feature,
              [(0., mask if mask is not None else np.ones_like(self.tip, bool))])
        return build_candidate(*args, strategy) if strategy else build_path(*args)

    def test_linear_long_side_and_real_time(self):
        path = self.build(strategy='linear_x')
        self.assertEqual(path['strategy_id'], 'linear_x')
        cut = sum(r['minutes'] for r in path['timing']['records'] if r['motion']=='cut')
        self.assertAlmostEqual(cut, path['cut_length_mm']/600.)
        encoded=encode_points(path['primitives'],path['timing'],self.grid.frame.tolist())
        self.assertLess(abs(decode_points(encoded)[-1]['minute']-path['timing']['total_minutes']), 1/60000)

    def test_round_uses_spiral(self):
        feature = dict(self.feature, kind='boss')
        path = self.build(feature, strategy='spiral')
        self.assertEqual(path['strategy_id'], 'spiral')
        self.assertGreater(path['cut_length_mm'], 0.)

    def test_round_finishing_circular_only(self):
        source = dict(self.source, type='milling', stage='finish')
        feature = dict(self.feature, kind='bore')
        path = self.build(feature, source)
        self.assertEqual(path['strategy_id'], 'circular')
        self.assertEqual(list(path['candidate_minutes']), ['circular'])

    def test_bore_has_helical_entry_and_inner_radius_feed(self):
        yy,xx=np.indices(self.tip.shape)
        radius=np.hypot(self.grid.origin[0]+xx*self.grid.pitch,self.grid.origin[1]+yy*self.grid.pitch)
        path=self.build(feature=dict(self.feature,kind='bore'),strategy='circular',mask=(radius>=3)&(radius<=6))
        descending=[(p,t) for p,t in zip(path['primitives'],path['timing']['records'])
                    if p['motion']=='cut' and p['end_mm'][2]<p['start_mm'][2]-1e-8]
        self.assertGreater(len(descending),16)
        for p,t in descending:
            self.assertLess(t['feed_mm_min'],self.source['feed_mm_min'])
            self.assertAlmostEqual(t['minutes'],t['length_mm']/t['feed_mm_min'])

    def test_contour(self):
        path = self.build(source=dict(self.source, type='milling', stage='finish'),strategy='contour')
        self.assertEqual(path['strategy_id'], 'contour')

    def test_slot(self):
        path = self.build(feature=dict(self.feature, kind='slot'),strategy='slot')
        self.assertEqual(path['strategy_id'], 'slot')

    def test_fastest_actual_path_is_selected(self):
        path = self.build()
        self.assertEqual(path['timing']['total_minutes'], min(path['candidate_minutes'].values()))
        self.assertEqual(set(path['candidate_minutes']), {'linear_x','linear_y','contour'})

    def test_no_work_zero_path(self):
        path = self.build(mask=np.zeros_like(self.tip, bool))
        self.assertEqual(path['timing']['total_minutes'], 0.)
        self.assertIsNone(path['encoded'])

    def test_entry_rapids_only_to_current_material_height(self):
        source=dict(self.source,_entry_height_maps=[np.full_like(self.tip,.75)])
        path=self.build(source=source,strategy='linear_x')
        plunges=[p for p in path['primitives'] if p['motion']=='plunge']
        self.assertAlmostEqual(plunges[0]['start_mm'][2],.75)
        self.assertAlmostEqual(plunges[0]['end_mm'][2],0.)
        for p in path['primitives']:
            if p['motion']=='rapid' and p['end_mm'][2]<p['start_mm'][2]:
                self.assertGreaterEqual(min(p['start_mm'][2],p['end_mm'][2]),.75)

    def test_linear_finishes_an_island_before_crossing_to_the_next(self):
        from motor_ai_sim.machining.process.fixed_strategy import _linear
        mask=np.ones((9,15),bool);mask[:,6:9]=False
        runs=list(_linear(mask,2))
        sides=[bool(run[0,0]>=9) for run in runs]
        self.assertEqual(sides,sorted(sides))
        self.assertEqual(set(np.concatenate(runs)[:,0]),set(range(6))|set(range(9,15)))

    def test_diagonal_link_includes_raised_corner_cell(self):
        from motor_ai_sim.machining.process.fixed_strategy import _link_cells
        cells=_link_cells(np.array([-5.7,-10.1,1.46]),np.array([-6.3,-9.7,1.46]),np.array([-23.9,-21.9]),.2)
        self.assertIn((90,59),set(map(tuple,cells)))

    def test_adjacent_floor_runs_raise_locally_instead_of_full_retract(self):
        self.tip[:]=np.arange(self.tip.shape[0])[:,None]*.02
        path=self.build(source=dict(self.source,type='milling',stage='finish'),strategy='linear_x')
        high_rapids=[p for p in path['primitives'] if p['motion']=='rapid' and p['end_mm'][2]>=6.]
        self.assertLessEqual(len(high_rapids),1)
        for p in path['primitives']:
            if p['motion']!='rapid':
                xyz=np.linspace(p['start_mm'],p['end_mm'],21)
                ij=np.rint((xyz[:,:2]-self.grid.origin)/self.grid.pitch).astype(int)
                self.assertTrue(np.all(xyz[:,2]+1e-8>=self.tip[ij[:,1],ij[:,0]]))

    def test_cut_avoids_forbidden_strip(self):
        mask = np.ones_like(self.tip, bool)
        mask[:, 18:23] = False
        self.tip[:, 18:23] = 20.
        path = self.build(mask=mask)
        for p in path['primitives']:
            if p['motion'] != 'cut':
                continue
            xyz = np.linspace(p['start_mm'], p['end_mm'], 9)
            ij = np.rint((xyz[:, :2]-self.grid.origin)/self.grid.pitch).astype(int)
            self.assertTrue(np.all(xyz[:, 2]+1e-8 >= self.tip[ij[:,1], ij[:,0]]))

    def test_finishing_raises_before_crossing_a_safe_tip_step(self):
        self.tip[:, 20:] = 4.
        source = dict(self.source, type='milling', stage='finish')
        path = build_candidate(self.tip, self.grid, source, self.feature,
                          [(None, np.ones_like(self.tip, bool))], 'linear_x')
        for p in path['primitives']:
            if p['motion']=='rapid':
                continue
            xyz=np.linspace(p['start_mm'],p['end_mm'],21)
            ij=np.rint((xyz[:,:2]-self.grid.origin)/self.grid.pitch).astype(int)
            self.assertTrue(np.all(xyz[:,2]+1e-8>=self.tip[ij[:,1],ij[:,0]]))


if __name__ == '__main__':
    unittest.main()
