"""Turning setup and pass invariants for the selected replay route."""
import base64
import zlib

import numpy as np

from motor_ai_sim.machining.process.ancillary import turning_path
from motor_ai_sim.machining.process.fields import populate_replay


def _triangles(axis=(0, 0, 1)):
    # A two-diameter shaft, triangulated with a planar shoulder.
    axis = np.asarray(axis, float)
    axis /= np.linalg.norm(axis)
    radial = np.cross(axis, [0, 1, 0])
    radial /= np.linalg.norm(radial)
    tangent = np.cross(axis, radial)
    rings = []
    for z, radius in ((0, 2), (4, 2), (4, 3), (12, 3)):
        rings.append([axis*z + radius*(np.cos(t)*radial+np.sin(t)*tangent)
                      for t in np.linspace(0, 2*np.pi, 17)[:-1]])
    triangles = []
    for lower, upper in ((0, 1), (2, 3)):
        for i in range(16):
            j = (i+1) % 16
            triangles.extend(([rings[lower][i], rings[upper][i], rings[upper][j]],
                              [rings[lower][i], rings[upper][j], rings[lower][j]]))
    return np.asarray(triangles)


def _path(setup, stage='rough', axis=(0, 0, 1)):
    part = {'stock': {'form': 'round bar', 'axis': list(axis), 'origin_mm': [0, 0, 0],
                      'diameter_mm': 8, 'length_mm': 12, 'grip_length_mm': 3}}
    result = {'turning': {'axis': list(axis), 'axis_origin_mm': [0, 0, 0]},
              'triangles': _triangles(axis), 'resolution': {'reach_grid_mm': .25}}
    source = {'type': 'turning_'+stage, 'setup': setup, 'ap_mm': .5}
    op = {'setup': setup, 'stage': stage, 'ap_mm': .5}
    return turning_path(part, result, source, op)


def test_two_setups_feed_from_free_end_and_keep_grips_out_of_cut():
    t1, t2 = _path('T1'), _path('T2')
    assert t1['cut_axial_interval_mm'][0] == 3.+t1['jaw_clearance_axial_mm']
    assert t1['cut_axial_interval_mm'][1] == 12.
    assert t2['cut_axial_interval_mm'] == [0., t1['cut_axial_interval_mm'][0]]
    for path, descending in ((t1, True), (t2, False)):
        assert path['path']
        lo, hi = path['grip_axial_interval_mm']
        assert all(not lo < p['axial_mm'] < hi for p in path['path'] if p['kind'] == 'cut')
        first = [p for p in path['path'] if p['kind'] == 'cut' and p['pass_index'] == 0]
        assert (first[0]['axial_mm'] > first[-1]['axial_mm']) == descending
        assert any(p['kind'] == 'retract' for p in path['path'])
        assert any(p['kind'] == 'rapid' for p in path['path'])
    assert t2['held_radius_mm'] > 0
    assert t2['grip_axial_interval_mm'][0] >= t1['cut_axial_interval_mm'][0]


def test_rough_passes_advance_by_selected_ap_and_finish_is_profile_pass():
    rough = _path('T1')
    assert rough['pass_count'] >= 2
    start_radii = [next(p['target_radius_mm'] for p in rough['path']
                        if p['kind'] == 'cut' and p['pass_index'] == i)
                   for i in range(rough['pass_count'])]
    assert all(0 <= a-b <= .5+1e-9 for a, b in zip(start_radii, start_radii[1:]))
    assert any(a > b for a, b in zip(start_radii, start_radii[1:]))
    finish = _path('T1', 'finish')
    assert finish['pass_count'] == 1
    assert all(p['target_radius_mm'] == p['finished_radius_mm']
               for p in finish['path'] if p['kind'] == 'cut')


def test_oblique_negative_axis_preserves_axial_feed_order():
    path = _path('T1', axis=(-1, 0, -1))
    cuts = [p for p in path['path'] if p['kind'] == 'cut' and p['pass_index'] == 0]
    assert cuts[0]['axial_mm'] > cuts[-1]['axial_mm']
    assert np.dot(np.asarray([cuts[0][k] for k in ('x', 'y', 'z')]),
                  np.asarray(path['axis'])) > np.dot(np.asarray([cuts[-1][k] for k in ('x', 'y', 'z')]),
                                                    np.asarray(path['axis']))


def test_internal_boring_enters_from_free_end_and_uses_prebore():
    part = {'stock': {'form': 'round bar', 'axis': [0, 0, 1], 'origin_mm': [0, 0, 0],
                      'diameter_mm': 8, 'length_mm': 12, 'grip_length_mm': 3}}
    result = {'turning': {'axis': [0, 0, 1], 'axis_origin_mm': [0, 0, 0]},
              'triangles': _triangles(), 'resolution': {'reach_grid_mm': .25}}
    source = {'type': 'turning_rough', 'setup': 'T1', 'internal': True,
              'prebore_radius_mm': 1., 'ap_mm': .5,
              'internal_profile': [{'axial_mm': 0., 'radius_mm': 2.},
                                   {'axial_mm': 12., 'radius_mm': 2.}]}
    path = turning_path(part, result, source, {'setup': 'T1', 'stage': 'rough', 'ap_mm': .5})
    assert path['pass_count'] == 2
    cuts = [p for p in path['path'] if p['kind'] == 'cut']
    assert cuts[0]['axial_mm'] > cuts[1]['axial_mm']
    assert [next(p['target_radius_mm'] for p in cuts if p['pass_index'] == i)
            for i in range(2)] == [1.5, 2.]
    assert turning_path(part, result, {k: v for k, v in source.items()
                                      if k != 'prebore_radius_mm'},
                        {'setup': 'T1', 'stage': 'rough', 'ap_mm': .5})['path'] == []
    blind = {**source, 'internal_profile': [{'axial_mm': 6., 'radius_mm': 2.},
                                           {'axial_mm': 12., 'radius_mm': 2.}]}
    t1 = turning_path(part, result, blind, {'setup': 'T1', 'stage': 'rough', 'ap_mm': .5})
    assert t1['cut_axial_interval_mm'] == [6., 12.]
    assert min(p['axial_mm'] for p in t1['path'] if p['kind'] == 'cut') == 6.
    t2 = turning_path(part, result, {**blind, 'setup': 'T2'},
                      {'setup': 'T2', 'stage': 'rough', 'ap_mm': .5})
    assert t2['path'] == []
    assert 'does not intersect' in t2['missing_reason']


def test_drilled_part_still_populates_replay_without_axial_path_keys():
    source = {'id': 'D1', 'type': 'drilling', 'setup': 'S1', 'side_up': [0, 0, 1],
              'cutting_min': 1., 'regions': ['R1']}
    part = {'selected_machine_route': 'drill', 'machine_routes': [{'id': 'drill',
             'stock_variant': 'box', 'operations': [source]}],
            'stock_variants': [{'id': 'box', 'stock': {'bbox_mm': [[0, 0, 0], [4, 4, 4]]}}],
            'regions': [{'id': 'R1', 'faces': [1]}],
            'thread_tools': [{'source_feature_id': 1, 'faces': [1], 'axis': [0, 0, 1],
                              'origin_mm': [2, 2, 0], 'process_axial_range_mm': [0, 4],
                              'tools': {'drill': {'setup': 'S1'}}}]}
    payload = {'operations': [{'id': 'D1', 'cutting_minutes': 1., 'path': [],
                               'tool': {}}], 'calculation': {'volume_check': {}},
               'limits': [], 'verdict': {}}
    populate_replay(payload, part, {'input': {'stock_bbox_mm': [[0, 0, 0], [4, 4, 4]]}},
                    [{'id': 'S1'}], {'volume_mm3': 64.}, {}, {}, pitch_mm=.5)
    assert payload['operations'][0]['path']
    assert all('axial_mm' not in p for p in payload['operations'][0]['path'])
    assert base64.b64decode(payload['stock']['removed_at_base64'])


def test_two_setup_replay_removes_stock_without_touching_target_or_grips(monkeypatch):
    import motor_ai_sim.machining.process.fields as fields

    def target_mask(_triangles, grid_origin, shape, pitch):
        z, y, x = np.indices(tuple(reversed(shape)))
        xx = grid_origin[0] + (x+.5)*pitch
        yy = grid_origin[1] + (y+.5)*pitch
        zz = grid_origin[2] + (z+.5)*pitch
        radius = np.where(zz < 4, 2., 3.)
        return (zz >= 0) & (zz <= 12) & (xx*xx+yy*yy <= radius*radius)

    monkeypatch.setattr(fields, '_target_mask', target_mask)
    sources = [{'id': f'{setup}{stage}', 'type': f'turning_{stage}',
                'setup': setup, 'stage': stage, 'ap_mm': .5, 'cutting_min': 1.}
               for setup in ('T1', 'T2') for stage in ('rough', 'finish')]
    part = {'selected_machine_route': 'lathe',
            'machine_routes': [{'id': 'lathe', 'stock_variant': 'round', 'operations': sources}],
            'stock_variants': [{'id': 'round', 'stock': {
                'form': 'round bar', 'axis': [0, 0, 1], 'origin_mm': [0, 0, 0],
                'diameter_mm': 8, 'length_mm': 12, 'grip_length_mm': 3}}],
            'stock': {'grip_length_mm': 3}, 'geometry': {'volume_mm3': 250.}}
    payload = {'operations': [{'id': s['id'], 'setup': s['setup'], 'stage': s['stage'],
                               'cutting_minutes': 1., 'path': [], 'tool': {}} for s in sources],
               'calculation': {'volume_check': {}}, 'limits': [], 'verdict': {}}
    result = {'turning': {'axis': [0, 0, 1], 'axis_origin_mm': [0, 0, 0]},
              'input': {'stock_bbox_mm': [[-4, -4, 0], [4, 4, 12]]},
              'resolution': {'reach_grid_mm': .25}}
    triangles = _triangles()
    populate_replay(payload, part, result, [{'id': 'T1'}, {'id': 'T2'}],
                    {'volume_mm3': 250.}, {}, {'turning': {'radial_stock_left_mm': .2}},
                    triangles=triangles, pitch_mm=.5)
    assert all(op['removed_cells'] > 0 for op in payload['operations'] if op['stage'] == 'rough')
    assert all(op['target_cells_removed'] == 0 for op in payload['operations'])
    raw = zlib.decompress(base64.b64decode(payload['stock']['removed_at_base64']))
    removed = np.frombuffer(raw, dtype='<u2').reshape(tuple(reversed(payload['stock']['shape'])))
    origin = np.asarray(payload['stock']['origin_mm'])
    pitch = payload['stock']['pitch_mm']
    zs = origin[2]+(np.arange(removed.shape[0])+.5)*pitch
    t1 = payload['operations'][0]
    assert not np.any((removed[zs < 3] >= t1['time_start_tick']) &
                      (removed[zs < 3] < t1['time_end_tick']))
    grip_end = t1['turning_profile']['grip_axial_interval_mm'][1]
    assert not np.any((removed[zs <= grip_end+pitch*.5] >= t1['time_start_tick']) &
                      (removed[zs <= grip_end+pitch*.5] < t1['time_end_tick']))
