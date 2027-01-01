"""Selected-route context must preserve replay's stock and holding inputs."""
import numpy as np

from motor_ai_sim.machining.process.route_context import (
    prepare_stock_context, prepare_setup_lookup, selected_route_row)
from motor_ai_sim.machining.checker.kernel import Dexel


def _part():
    return {
        'stock_variants': [
            {'id': 'wrong', 'stock': {'bbox_mm': [[0, 0, 0], [9, 9, 9]]}},
            {'id': 'chosen', 'stock': {'bbox_mm': [[0, 0, 0], [3, 4, 5]]}},
        ],
        'machine_routes': [
            {'id': 'r1', 'stock_variant': 'wrong', 'operations': []},
            {'id': 'r2', 'stock_variant': 'chosen', 'selected': True,
             'operations': [{'type': 'milling', 'setup': 'S1'}]},
        ],
    }


def test_dict_selected_route_keeps_its_stock_and_operations():
    part = _part()
    part['selected_machine_route'] = part['machine_routes'][1]
    row = selected_route_row(part)
    context = prepare_stock_context(part, {}, {}, row)
    assert row['id'] == 'r2'
    assert context.stock['variant_id'] == 'chosen'
    assert context.route[0]['setup'] == 'S1'
    np.testing.assert_array_equal(context.box, [[0, 0, 0], [3, 4, 5]])


def test_selected_flag_fallback_and_nested_route_options():
    part = _part()
    part['selected_machine_route'] = 'missing'
    part['machine_routes'] = {'options': part['machine_routes']}
    row = selected_route_row(part)
    context = prepare_stock_context(part, {}, {}, row)
    assert row['id'] == 'r2'
    assert context.stock['variant_id'] == 'chosen'


def test_missing_setup_map_is_cached_by_exact_frame_pitch_and_triangle_identity(monkeypatch):
    part = _part()
    part['setups'] = [{'id': 'S1', 'frame': np.eye(3).tolist(), 'direction': [0, 0, 1]}]
    part['process_tools'] = [{'diameter': 2.}]
    route = part['machine_routes'][1]
    triangles = np.zeros((1, 3, 3), float)
    context = prepare_stock_context(part, {}, {}, route, triangles=triangles)
    calls = []

    def raster(tris, frame, pitch, margin):
        calls.append((pitch, margin))
        return Dexel(frame, np.zeros(2), pitch, np.zeros((2, 2), np.float32), 0., -1.)

    monkeypatch.setattr('motor_ai_sim.machining.process.route_context.raster_triangles', raster)
    cache = {}
    first, provenance = prepare_setup_lookup(part, {}, [], route['operations'], context,
                                              triangles, grid_cache=cache)
    second, _ = prepare_setup_lookup(part, {}, [], route['operations'], context,
                                     triangles, grid_cache=cache)
    assert len(calls) == 1
    assert first['S1'][1]['grid'] is second['S1'][1]['grid']
    assert provenance[0]['height_sha256']


def test_missing_setup_map_rejects_route_axis_mismatch():
    part = _part()
    part['setups'] = [{'id': 'S1', 'frame': np.eye(3).tolist(), 'direction': [0, 0, 1]}]
    route = part['machine_routes'][1]
    route['operations'][0]['side_up'] = [1, 0, 0]
    triangles = np.zeros((1, 3, 3), float)
    context = prepare_stock_context(part, {}, {}, route, triangles=triangles)
    import pytest
    with pytest.raises(ValueError, match='disagrees'):
        prepare_setup_lookup(part, {}, [], route['operations'], context, triangles)
