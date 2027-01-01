"""Small independent checks of the round-two cutter-centre sweep."""
import base64
from dataclasses import asdict
import zlib

import numpy as np

from motor_ai_sim.machining.checker.kernel import Cutter, Dexel
from motor_ai_sim.machining.process.fields import populate_replay


def test_selected_route_sweeps_checker_flat_field_without_target_mask():
    grid = Dexel(np.eye(3), np.array([.1, .1]), .2,
                 np.zeros((16, 16), np.float32), 0., 0.)
    cutter = asdict(Cutter('D1', 1., flute_length=2., shank_diameter=1.,
                           stickout=3., reach=2., holder_steps=[(2., 0.)],
                           catalogue_id='C1'))
    source = {'id': 'M1', 'type': 'milling', 'setup': 'S1',
              'tool': 'D1', 'catalogue_id': 'C1', 'cutting_min': 1.}
    part = {'selected_machine_route': 'mill',
            'machine_routes': [{'id': 'mill', 'stock_variant': 'box_milling',
                                'operations': [source]}],
            'stock_variants': [{'id': 'box_milling', 'stock': {'bbox_mm': [[0, 0, 0], [3, 3, 1]]}}],
            'process_tools': [cutter], 'geometry': {'volume_mm3': 1.}}
    payload = {'operations': [{'id': 'M1', 'cutting_minutes': 1., 'path': [],
                               'tool': {'catalogue_id': 'C1'}}],
               'calculation': {'volume_check': {}}, 'limits': [], 'verdict': {}}
    result = {'input': {'stock_bbox_mm': [[0, 0, 0], [3, 3, 1]]}}
    populate_replay(payload, part, result, [{'id': 'S1', 'grid': grid}],
                    {'volume_mm3': 1.}, {}, {}, pitch_mm=.2)
    field = np.frombuffer(zlib.decompress(base64.b64decode(payload['stock']['removed_at_base64'])),
                          dtype='<u2').reshape((5, 15, 15))
    assert payload['stock']['encoding'] == 'zlib+uint16le'
    assert np.any(field != 65535)
    assert payload['calculation']['volume_check']['relative_difference_pct'] is None
    assert payload['calculation']['volume_check']['replay_vs_checker_grid_pct'] < 2
    assert payload['operations'][0]['full_path_centres'] == 256


def test_side_setup_uses_each_cells_own_axial_layer():
    frame = np.array([[0., 1., 0.], [0., 0., 1.], [1., 0., 0.]])
    grid = Dexel(frame, np.array([.1, .1]), .2,
                 np.zeros((6, 16), np.float32), 0., 0.)
    cutter = asdict(Cutter('D1', 1., flute_length=2., shank_diameter=1.,
                           stickout=3., reach=2., holder_steps=[(2., 0.)],
                           catalogue_id='C1'))
    source = {'id': 'M1', 'type': 'milling', 'setup': 'S1',
              'tool': 'D1', 'catalogue_id': 'C1', 'cutting_min': 1.}
    part = {'selected_machine_route': 'mill',
            'machine_routes': [{'id': 'mill', 'stock_variant': 'box_milling',
                                'operations': [source]}],
            'stock_variants': [{'id': 'box_milling', 'stock': {'bbox_mm': [[0, 0, 0], [1, 3, 1]]}}],
            'process_tools': [cutter], 'geometry': {'volume_mm3': 1.}}
    payload = {'operations': [{'id': 'M1', 'cutting_minutes': 1., 'path': [],
                               'tool': {'catalogue_id': 'C1'}}],
               'calculation': {'volume_check': {}}, 'limits': [], 'verdict': {}}
    populate_replay(payload, part, {'input': {'stock_bbox_mm': [[0, 0, 0], [1, 3, 1]]}},
                    [{'id': 'S1', 'grid': grid}], {'volume_mm3': 1.}, {}, {}, pitch_mm=.2)
    field = np.frombuffer(zlib.decompress(base64.b64decode(payload['stock']['removed_at_base64'])),
                          dtype='<u2').reshape((5, 15, 5))
    assert np.any(field != 65535)
    assert payload['calculation']['volume_check']['relative_difference_pct'] is None
    assert payload['calculation']['volume_check']['replay_vs_checker_grid_pct'] < 2
