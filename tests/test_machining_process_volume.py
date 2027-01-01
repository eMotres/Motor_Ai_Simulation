"""Boundary oracle checks using exact closed triangle boxes."""
import numpy as np

from motor_ai_sim.machining.process.volume import (
    integrate_boundary, removed_target_cell_depth, _surface_shallow, _ray_work_estimate,
)


def _cube(lo, hi):
    x0, y0, z0 = lo
    x1, y1, z1 = hi
    vertices = np.array([(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
                         (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)])
    faces = np.array([(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7),
                      (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5),
                      (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)])
    return vertices[faces]


def test_fine_oracle_finds_target_gouge_missed_by_coarse_centers():
    # The target reaches into voxel x=0, whose coarse center lies outside it.
    triangles = _cube((.15, .25, .25), (.45, .55, .55))
    initial = np.ones((4, 4, 4), bool)
    replay = initial.copy()
    replay[1, 1, 0] = False
    result = integrate_boundary(initial, replay, initial, triangles, np.zeros(3),
                                .2, .3**3, max_seconds=10.)
    assert result['coarse']['target_gouge_mm3'] == 0
    assert result['status'] in {'converged_diagnostic', 'unconverged'}
    assert result['fine'][1]['target_gouge_mm3'] > 0
    assert result['fine'][1]['replay_cad_corrected_mm3'] < result['fine'][1]['expected_cad_plus_residual_mm3']


def test_query_callback_changes_subcell_sweep_without_mutating_coarse_fields():
    triangles = _cube((.15, .25, .25), (.45, .55, .55))
    initial = np.ones((4, 4, 4), bool)
    replay = initial.copy()
    def query(points):
        present = np.ones(len(points), bool)
        replay_keep = ~(np.all((points >= np.array([.15, .25, .25])) &
                                (points <= np.array([.25, .45, .45])), axis=1))
        return present, replay_keep, present
    result = integrate_boundary(initial, replay, initial, triangles, np.zeros(3),
                                .2, .3**3, max_seconds=10., query_fields=query)
    assert result['coarse']['replay_raw_mm3'] == result['coarse']['expected_raw_mm3']
    assert result['fine'][1]['target_gouge_mm3'] > 0
    assert np.array_equal(replay, initial)


def test_boundary_cell_limit_is_explicitly_indeterminate():
    triangles = _cube((.15, .25, .25), (.45, .55, .55))
    initial = np.ones((4, 4, 4), bool)
    result = integrate_boundary(initial, initial, initial, triangles, np.zeros(3),
                                .2, .3**3, max_boundary_cells=1)
    assert result['status'] == 'indeterminate'
    assert result['reason'] == 'boundary cell budget exceeded'
    assert result['fine'] == []


def test_unconverged_second_pass_triggers_bounded_third_refinement():
    triangles = _cube((.15, .25, .25), (.45, .55, .55))
    initial = np.ones((4, 4, 4), bool)
    replay = initial.copy()
    replay[1, 1, 0] = False
    result = integrate_boundary(initial, replay, initial, triangles, np.zeros(3),
                                .2, .3**3, max_seconds=10., convergence_tol_pct=.00001)
    assert [row['pitch_mm'] for row in result['fine']] == [.1, .05, .025]
    assert result['fine'][0]['target_gouge_mm3'] != result['fine'][1]['target_gouge_mm3']
    assert result['fine'][1]['target_gouge_mm3'] == result['fine'][2]['target_gouge_mm3']
    assert result['status'] == 'converged_diagnostic'


def test_exact_triangle_depth_distinguishes_shallow_and_deep_target_cuts():
    triangles = _cube((0., 0., 0.), (1., 1., 1.))
    shallow = _surface_shallow(np.array([[.1, .5, .5], [.5, .5, .5]]), triangles, .2)
    assert shallow.tolist() == [True, False]


def test_depth_point_cap_reports_unknown_instead_of_zero():
    triangles = _cube((.15, .25, .25), (.45, .55, .55))
    initial = np.ones((4, 4, 4), bool)
    replay = initial.copy()
    replay[1, 1, 0] = False
    result = integrate_boundary(initial, replay, initial, triangles, np.zeros(3),
                                .2, .3**3, max_seconds=10., max_depth_points=1)
    assert result['fine'][-1]['deep_target_gouge_mm3'] is None
    assert result['fine'][-1]['deep_gouge_classification_complete'] is False


def test_removed_target_cell_depth_uses_original_checker_pitch_threshold():
    triangles = _cube((0., 0., 0.), (1., 1., 1.))
    initial = np.ones((5, 5, 5), bool)
    remaining = initial.copy()
    remaining[2, 2, 2] = False  # 0.5 mm from each cube face
    remaining[2, 2, 0] = False  # 0.1 mm from the nearest face
    result = removed_target_cell_depth(initial, remaining, initial, triangles,
                                       np.zeros(3), .2, .2)
    assert result['status'] == 'complete'
    assert result['removed_target_cells'] == 2
    assert result['deep_target_cells'] == 1
    unknown = removed_target_cell_depth(initial, remaining, initial, triangles,
                                        np.zeros(3), .2, .2, max_points=1)
    assert unknown['status'] == 'indeterminate'
    assert unknown['deep_target_cells'] is None


def test_short_budget_ray_preflight_reports_indeterminate_before_kernel_call(monkeypatch):
    triangles = np.repeat(_cube((0., 0., 0.), (20., 20., .2)), 30, axis=0)
    assert _ray_work_estimate(triangles, np.zeros(3), np.array([200, 200]), .1) > 40_000
    initial = np.zeros((1, 100, 100), bool)
    def forbidden(*args, **kwargs):
        raise AssertionError('expensive ray pass should have been skipped')
    monkeypatch.setattr('motor_ai_sim.machining.process.volume.ray_crossings', forbidden)
    result = integrate_boundary(initial, initial, initial, triangles, np.zeros(3),
                                .2, 80., target_mask=initial, max_seconds=1.)
    assert result['status'] == 'indeterminate'
    assert result['reason'] == 'predicted ray pass exceeds time budget'
    assert result['fine'] == []
