"""Focused parity checks for the scratch shared operation-map extraction."""
import unittest

import numpy as np

from motor_ai_sim.machining.checker.kernel import Cutter, Dexel, cutter_envelope
from motor_ai_sim.machining.process.fields import _tip_map
from motor_ai_sim.machining.process import operation_map as MODULE


class OperationMapParity(unittest.TestCase):
    def setUp(self):
        h = np.full((32, 32), -1., np.float32)
        h[12:20, 12:20] = 3.
        self.grid = Dexel(np.eye(3), np.array([-8., -8., -5.]), .5, h, 5., -5.)
        self.tool = Cutter('D4', 4., flute_length=10., shank_diameter=4., stickout=15.)
        self.box = np.array([[-8., -8., -5.], [8., 8., 6.]])
        self.rates = {'roughing': {'rest_skin_mm': .15}}

    def test_rough_tip_and_expected_match_old_formula(self):
        source = {'ap_mm': 1.5, 'setup': 'S1'}
        result = MODULE.prepare_operation_map(self.grid, self.tool, self.box, source, self.rates,
                                              rough=True, tip_builder=_tip_map, base_top=-.5,
                                              is_base_setup=True)
        allowance = 1.
        np.testing.assert_array_equal(result.tip,
                                      np.maximum(_tip_map(self.grid, self.tool, allowance)+.15, -.5))
        np.testing.assert_array_equal(result.expected,
                                      cutter_envelope(self.grid, self.tool, allowance)+.15)
        self.assertEqual(result.step_down, 1.5)
        self.assertEqual(result.source, source)

    def test_facing_uses_original_top_and_preserves_input(self):
        source = {'ap_mm': 1.5, 'setup': 'S2'}
        result = MODULE.prepare_operation_map(self.grid, self.tool, self.box, source, self.rates,
                                              rough=True, tip_builder=_tip_map, base_top=-.5,
                                              first_release=True)
        self.assertEqual(result.grid.top, 6.)
        self.assertGreater(len(result.facing_levels), 0)
        self.assertEqual(result.source['replay_rough_levels_mm'][0], 6.)
        self.assertNotIn('replay_rough_levels_mm', source)

    def test_rejects_bad_stepdown(self):
        with self.assertRaisesRegex(ValueError, 'step-down'):
            MODULE.prepare_operation_map(self.grid, self.tool, self.box, {}, self.rates,
                                         rough=True, tip_builder=_tip_map)


if __name__ == '__main__':
    unittest.main()
