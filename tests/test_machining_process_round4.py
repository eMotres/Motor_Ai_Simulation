"""Round-four operation-clock and explicit facing-level regressions."""

import json
import numpy as np

from motor_ai_sim.machining.checker.kernel import Dexel
from motor_ai_sim.machining.process.contacts import _full_center_poses
from motor_ai_sim.machining.process.fields import _clock_ticks, _motion_clock, _swept_level, _stock_grid_origin
from motor_ai_sim.machining.process.paths import milling_path
from motor_ai_sim.machining.process.build import route_signature
from motor_ai_sim.machining.worker import _load_replay_setups, _publish_final_route_replay


def test_large_raster_rank_uses_wide_integer_before_timing():
    grid = Dexel(np.eye(3), np.array([0., 0.]), 1.,
                 np.zeros((1, 2), np.float32), 1., 0.)
    order = np.array([[999_999, 1_000_000]], np.int32)
    events = _swept_level(np.full((1, 2), -1.), grid, [(0., 0.)], 0.,
                          order, 10, 10_000, 1., 1_000_002)
    expected = 10 + np.minimum(9_999,
        (order.astype(np.uint64)*10_000+1_000_001)//1_000_002)
    np.testing.assert_array_equal(events, expected.astype(np.uint16))


def test_clock_knots_are_invertible_and_events_never_move_early():
    raw = np.array([101, 101, 200, 300, 450], np.uint16)
    knots = _motion_clock(raw, 100, 1100)
    assert knots[0] == [0., 0.] and knots[-1] == [1., 1.]
    assert all(a[0] < b[0] and a[1] < b[1] for a, b in zip(knots, knots[1:]))
    timed = _clock_ticks(raw, 100, 1100, knots)
    assert np.all(np.diff(timed) >= 0)
    assert timed.max() >= 900
    assert np.all(timed >= raw)


def test_explicit_facing_levels_match_dense_center_motion_and_sweep():
    grid = Dexel(np.eye(3), np.array([0., 0.]), 1.,
                 np.zeros((1, 2), np.float32), 5., 0.)
    tip = np.zeros((1, 2), np.float32)
    source = {'type': 'roughing', 'ae_mm': 1., 'ap_mm': 2.,
              'replay_rough_levels_mm': [5., 3., 1., 0.]}
    path = milling_path(tip, grid, source, start_tick=10, end_tick=1010)
    assert path['path_spec']['rough_level_heights_mm'] == [5., 3., 1., 0.]
    motion = {'grid': grid, 'tip': tip, 'source': source, 'order': path['order'],
              'order_span': path['order_span'], 'step_down': 2.,
              'start_tick': 10, 'tick_span': 1000}
    poses = list(_full_center_poses(motion))
    assert set(float(point[2]) for point, _ in poses) == {5., 3., 1., 0.}
    sweep = _swept_level(tip, grid, [(0., 0.)], 2., path['order'],
                         10, 1000, 4., path['order_span'], source['replay_rough_levels_mm'])
    assert np.all(sweep >= 10)
    assert np.all(sweep <= max(tick for point, tick in poses if point[2] == 3.))


def test_end_of_tick_cutter_has_visited_each_removed_voxel():
    grid = Dexel(np.eye(3), np.array([0., 0.]), 1.,
                 np.zeros((1, 100), np.float32), 1., 0.)
    ranks = np.arange(100, dtype=np.int32)[None, :]
    raw = _swept_level(np.full((1, 100), -1.), grid, [(0., 0.)],
                       0., ranks, 100, 10, 1., 100).ravel()
    clock = _motion_clock(raw, 100, 110)
    timed = _clock_ticks(raw, 100, 110, clock)
    raw_at_end_of_tick = np.interp((timed.astype(float)+1.-100.)/10.,
                                   [row[1] for row in clock],
                                   [row[0] for row in clock])
    last_visited_rank = np.floor(raw_at_end_of_tick*100).astype(int)
    assert np.all(last_visited_rank >= np.arange(100))


def test_timed_voxel_removal_has_a_real_cutter_disk_witness():
    grid = Dexel(np.eye(3), np.array([0., 0.]), 1.,
                 np.zeros((1, 5), np.float32), 1., 0.)
    tip = np.array([[np.inf, 0., np.inf, 0., np.inf]])
    order = np.array([[0, 1, 2, 3, 4]], np.int32)
    raw = _swept_level(tip, grid, [(1., 0.)], 0., order,
                       100, 20, 0., 5)
    assert np.count_nonzero(raw != 65535) >= 3
    clock = _motion_clock(raw[raw != 65535], 100, 120)
    timed = np.full(raw.shape, 65535, np.uint16)
    present = raw != 65535
    timed[present] = _clock_ticks(raw[present], 100, 120, clock)
    poses = list(_full_center_poses({'grid': grid, 'tip': tip, 'order': order,
                                    'order_span': 5, 'step_down': None,
                                    'start_tick': 100, 'tick_span': 20,
                                    'motion_clock': clock}))
    for row, col in np.argwhere(present):
        voxel = np.array([float(col), float(row), 0.])
        first_tick = int(timed[row, col])
        assert any(tick <= first_tick and abs(point[2]-voxel[2]) < 1e-8
                   and np.linalg.norm(point[:2]-voxel[:2]) <= 1.+1e-8
                   for point, tick in poses)


def test_route_signature_changes_when_model_selects_another_tool_in_same_route():
    part = {'selected_machine_route': 'mill',
            'machine_routes': [{'id': 'mill', 'operations': [
                {'id': 'M1', 'catalogue_id': 'D4', 'cutting_min': 1.}]}]}
    before = route_signature(part)
    part['machine_routes'][0]['operations'][0]['catalogue_id'] = 'D12'
    assert route_signature(part) != before


def test_worker_reloads_checker_height_before_final_route_replay(tmp_path):
    height = np.arange(6, dtype=np.float32).reshape(2, 3)
    np.save(tmp_path / 'replay_setup_0.npy', height, allow_pickle=False)
    (tmp_path / 'replay_setups.json').write_text(json.dumps([{
        'id': 'S1', 'frame': np.eye(3).tolist(), 'direction': [0, 0, 1],
        'origin_mm': [0, 0], 'pitch_mm': .2, 'top_mm': 1.,
        'bottom_mm': 0., 'height_file': 'replay_setup_0.npy'}]))
    setup = _load_replay_setups(tmp_path)[0]
    assert setup['id'] == 'S1'
    assert setup['grid'].height.shape == (2, 3)
    np.testing.assert_array_equal(setup['grid'].height, height)


def test_worker_publishes_final_tool_route_with_retained_setup_once(tmp_path, monkeypatch):
    from motor_ai_sim.machining.process import build as process_build
    from motor_ai_sim.machining.checker import freecad_adapter

    source = tmp_path / 'source'
    target = tmp_path / 'published'
    source.mkdir()
    target.mkdir()
    np.save(source / 'replay_setup_0.npy', np.zeros((2, 2), np.float32), allow_pickle=False)
    (source / 'replay_setups.json').write_text(json.dumps([{
        'id': 'S1', 'frame': np.eye(3).tolist(), 'direction': [0, 0, 1],
        'origin_mm': [0, 0], 'pitch_mm': .2, 'top_mm': 1.,
        'bottom_mm': 0., 'height_file': 'replay_setup_0.npy'}]))
    (source / 'check.json').write_text('{}')
    (source / 'rates.snapshot.json').write_text('{}')
    payload = {'selected_machine_route': 'mill', 'machine_routes': [
        {'id': 'mill', 'operations': [{'id': 'M1', 'type': 'milling',
                                     'catalogue_id': 'D12', 'cutting_min': 1.}]}]}
    calls = []

    def build(part, check, setups, model, catalogue, rates, *, triangles):
        assert setups[0]['grid'].height.shape == (2, 2)
        assert part['machine_routes'][0]['operations'][0]['catalogue_id'] == 'D12'
        calls.append(True)
        return {'schema_version': 1, 'is_nc_program': False,
                'source_route_sha256': route_signature(part), 'route_id': 'mill',
                'operations': [{'id': 'M1', 'supported': True, 'type': 'milling'}]}

    monkeypatch.setattr(freecad_adapter, 'load_geometry',
                        lambda folder: ({}, np.zeros((1, 3, 3)), np.zeros(1)))
    monkeypatch.setattr(process_build, 'build_process', build)
    _publish_final_route_replay(source, target, payload, {})
    assert len(calls) == 1
    assert payload['process']['available'], payload['process']
    stored = json.loads((target / 'process.json').read_text())
    assert stored['source_route_sha256'] == route_signature(payload)
    assert stored['operations'][0]['supported']


def test_thin_support_voxel_face_alignment_covers_stock_for_both_axis_signs():
    pitch = .2
    original = np.array([[10.03, 20.07, 30.03], [30.03, 40.07, 33.03]])
    for sign, box, face in [
        (1., np.array([[10.03, 20.07, 25.03], [30.03, 40.07, 33.03]]), 30.03),
        (-1., np.array([[10.03, 20.07, 30.03], [30.03, 40.07, 38.03]]), 33.03),
    ]:
        triangles = np.array([[[11., 21., 30.03], [12., 21., 33.03],
                               [11., 22., 31.03]]])
        origin, policy = _stock_grid_origin(box, original, triangles, pitch, 50., (2, sign, 5.))
        assert 'aligned' in policy
        assert origin[2] <= box[0, 2]+1e-9
        assert abs((face-origin[2])/pitch-round((face-origin[2])/pitch)) < 1e-8
        assert origin[0] != 0 and origin[1] != 0
        assert origin[2] + np.ceil((box[1, 2]-origin[2])/pitch)*pitch >= box[1, 2]-1e-9
    fallback, policy = _stock_grid_origin(box, original, triangles, pitch, 200., (2, -1., 5.))
    assert policy == 'world-zero floor lattice'
    np.testing.assert_allclose(fallback, np.floor(box[0]/pitch)*pitch)
