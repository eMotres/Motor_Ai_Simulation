"""Numerical replay checks with a small retained checker height field."""
import base64
import zlib
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from motor_ai_sim.machining.checker.kernel import Dexel
from motor_ai_sim.machining.process.simulation import populate_replay


def test_retained_height_field_produces_ordered_sweep_and_volume_warning():
    height = np.zeros((7, 7), np.float32)
    grid = Dexel(np.eye(3), np.array([.5, .5]), 1., height, 3., 0.)
    source = {'id': 'M01', 'type': 'roughing', 'setup': 'S1', 'ap_mm': 1., 'ae_mm': 1.,
              'diameter_mm': 2., 'cutting_min': 4.}
    part = {'selected_machine_route': 'mill', 'machine_routes': [{'id': 'mill', 'operations': [source]}],
            'geometry': {'volume_mm3': 120.}}
    payload = {'operations': [{'id': 'M01', 'kind': 'roughing', 'stage': 'rough', 'setup_index': 0,
                               'setup_id': 'S1', 'path': [], 'tool': {'dimensions_mm': {
                                   'cutting_diameter': 2., 'cutting_length': 4.}}}],
               'calculation': {'volume_check': {}}, 'limits': [], 'verdict': {}}
    result = {'input': {'stock_bbox_mm': [[0., 0., 0.], [7., 7., 3.]]},
              'remaining_material': {'raw_discrete_volume_mm3': 0.}}
    populate_replay(payload, part, result, [{'id': 'S1', 'grid': grid}], {}, {},
                    {'roughing': {'rest_skin_mm': .15}}, pitch_mm=1.)
    op = payload['operations'][0]
    assert op['unsupported_reason'] is None
    assert op['path_sample_start'] == 0
    assert len(op['path']) > 20
    stock = payload['stock']
    events = np.frombuffer(zlib.decompress(base64.b64decode(stock['removed_at_base64'])), dtype='<u4')
    assert len(events) == int(np.prod(stock['shape']))
    assert (events != 0xffffffff).any()
    assert events[events != 0xffffffff].max() < len(op['path'])
    assert payload['calculation']['volume_check']['within_2_percent'] is False
    assert any('2%' in line for line in payload['limits'])


def test_no_height_field_never_claims_material_removal():
    payload = {'operations': [{'id': 'op-1', 'kind': 'milling', 'stage': 'finish', 'setup_index': 0,
                               'path': [], 'tool': {'dimensions_mm': {'cutting_diameter': 2.}}}],
               'calculation': {'volume_check': {}}, 'limits': [], 'verdict': {}}
    result = {'input': {'stock_bbox_mm': [[0., 0., 0.], [3., 3., 3.]]}}
    populate_replay(payload, {'route': [{'type': 'milling'}]}, result, [{}], {}, {}, {}, pitch_mm=1.)
    assert payload['stock']['valid'] is False
    assert not payload['operations'][0]['path']


def test_missing_cutting_steps_do_not_create_invented_mill_path():
    grid = Dexel(np.eye(3), np.array([.5, .5]), 1., np.zeros((3, 3), np.float32), 2., 0.)
    source = {'id': 'M01', 'type': 'milling', 'setup': 'S1', 'diameter_mm': 2.}
    payload = {'operations': [{'id': 'M01', 'kind': 'milling', 'stage': 'finish', 'setup_index': 0,
                               'setup_id': 'S1', 'tool': {'dimensions_mm': {'cutting_diameter': 2.}}}],
               'setups': [{'id': 'S1'}], 'calculation': {'volume_check': {}}, 'limits': [], 'verdict': {}}
    part = {'route': [source]}
    result = {'input': {'stock_bbox_mm': [[0., 0., 0.], [3., 3., 2.]]}}
    populate_replay(payload, part, result, [{'id': 'S1', 'grid': grid}], {}, {}, {}, pitch_mm=1.)
    assert payload['operations'][0]['path'] == []
    assert 'step-down' in payload['operations'][0]['unsupported_reason']


def test_missing_cutting_length_keeps_path_but_claims_no_removal():
    grid = Dexel(np.eye(3), np.array([.5, .5]), 1., np.zeros((3, 3), np.float32), 2., 0.)
    source = {'id': 'M01', 'type': 'milling', 'setup': 'S1', 'diameter_mm': 2.,
              'ap_mm': 1., 'ae_mm': 1.}
    payload = {'operations': [{'id': 'M01', 'kind': 'milling', 'stage': 'finish', 'setup_index': 0,
                               'setup_id': 'S1', 'tool': {'dimensions_mm': {'cutting_diameter': 2.}}}],
               'setups': [{'id': 'S1'}], 'calculation': {'volume_check': {}}, 'limits': [], 'verdict': {}}
    result = {'input': {'stock_bbox_mm': [[0., 0., 0.], [3., 3., 2.]]}}
    populate_replay(payload, {'route': [source]}, result, [{'id': 'S1', 'grid': grid}],
                    {}, {}, {}, pitch_mm=1.)
    assert payload['operations'][0]['path']
    assert payload['operations'][0]['unsupported_reason'] == 'Cutting length is missing; path is display only.'
    assert payload['stock']['valid'] is False
    events = np.frombuffer(zlib.decompress(base64.b64decode(payload['stock']['removed_at_base64'])), dtype='<u4')
    assert np.all(events == 0xffffffff)
