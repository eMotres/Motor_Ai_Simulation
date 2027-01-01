"""Grid material and owned finishing contact certificate checks."""

import math
from motor_ai_sim.machining.process import material_certificate as certificate

import numpy as np
import pytest
from motor_ai_sim.machining.process.helix_contact import helix_contact


def fixture():
    required = np.zeros((5, 5, 5), bool)
    required[2, 2, 2] = True
    current = np.ones_like(required)
    target = np.zeros_like(required)
    target[4, 4, 4] = True
    path = [{"kind": "line", "motion": "cut", "level": 0,
             "start_mm": [1., 2., 2.], "end_mm": [3., 2., 2.]}]
    args = dict(primitives=path, profile_layers=[(.5, 0.)],
                flute_length_mm=1., pitch_mm=1., feed_mm_min=120.,
                plunge_feed_mm_min=30., rapid_mm_min=3000.,
                finishing=True, grid_frame=np.eye(3),
                owned_geometry={"points_mm": np.array([[2., 2.4, 2.5]]),
                                "mask": np.array([True])})
    return required, current, target, args


def test_full_required_sweep_and_owned_wall_contact_pass():
    required, current, target, args = fixture()
    result = certificate.certify_material(required, current, target, required.copy(), **args)
    assert result["accepted"]
    assert result["missing_cells_exact"] == result["extra_cells_exact"] == 0
    assert result["owned_surface_missed"] == 0
    assert result["path_time"]["total_minutes"] == pytest.approx(1 / 60)


def test_round_wall_and_floor_untouched_zero_time_finish_rejected():
    required, current, target, args = fixture()
    required[:] = False
    args["primitives"] = [{"kind": "line", "motion": "cut", "level": 0,
                           "start_mm": [2., 0., 1.], "end_mm": [2., 0., 1.]}]
    args["owned_geometry"] = {
        "points_mm": np.array([[2., 0., 1.5], [0., 0., 1.5]]),
        "mask": np.array([True, True]),
    }
    result = certificate.certify_material(required, current, target, required.copy(), **args)
    assert not result["accepted"]
    assert result["owned_surface_missed"] >= 1
    assert result["path_time"]["total_minutes"] == 0


def test_finite_flute_rejects_unreached_owned_surface():
    required, current, target, args = fixture()
    args["owned_geometry"] = {
        "points_mm": np.array([[2., 2.4, 4.1]]), "mask": np.array([True])}
    result = certificate.certify_material(required, current, target, required.copy(), **args)
    assert not result["accepted"]
    assert result["owned_surface_missed"] == 1
    assert result["first_surface_world_xyz_mm"] == [2., 2.4, 4.1]


def test_zero_new_voxel_finish_can_pass_only_with_real_circle_contact():
    required, current, target, args = fixture()
    required[:] = False
    args["primitives"] = [{"kind": "arc", "motion": "cut", "level": 0,
                           "start_mm": [2., 0., 1.], "end_mm": [2., 0., 1.],
                           "center_xy_mm": [0., 0.], "sweep_rad": 2 * math.pi}]
    args["owned_geometry"] = {
        "points_mm": np.array([[2.4, 0., 1.5], [0., 2.4, 1.5]]),
        "mask": np.array([True, True]),
    }
    result = certificate.certify_material(required, current, target, required.copy(), **args)
    assert result["accepted"]
    assert result["removed_cells"] == 0
    assert result["path_time"]["cutting_minutes"] > 0


def test_exact_target_protection_and_26_neighbour_boundary_counts():
    required, current, target, args = fixture()
    removed = required.copy()
    removed[2, 2, 2] = False
    removed[2, 2, 3] = True  # one-cell shift: exact mismatch, within stated allowance
    result = certificate.certify_material(required, current, target, removed, **args)
    assert result["accepted"]
    assert result["missing_cells_exact"] == result["extra_cells_exact"] == 1
    assert result["missing_cells_beyond_boundary"] == result["extra_cells_beyond_boundary"] == 0
    removed[4, 4, 4] = True
    result = certificate.certify_material(required, current, target, removed, **args)
    assert not result["accepted"]
    assert result["target_cells_removed"] == 1
    assert result["extra_cells_beyond_boundary"] == 1


def test_rotated_frame_transforms_owned_world_points():
    required, current, target, args = fixture()
    frame = np.array([[0., -1., 0.], [1., 0., 0.], [0., 0., 1.]])
    args["grid_frame"] = frame
    args["owned_geometry"] = {
        "points_mm": np.array([[2.4, -2., 2.5]]), "mask": np.array([True])}
    result = certificate.certify_material(required, current, target, required.copy(), **args)
    assert result["accepted"]


def test_helix_query_matches_existing_exact_contact_solver_at_arbitrary_z():
    primitive = {"kind": "helix", "motion": "cut", "level": 0,
                 "start_mm": [2., 0., 2.], "end_mm": [2., 0., 0.],
                 "center_xy_mm": [0., 0.], "sweep_rad": -4 * math.pi}
    points = np.array([[2., 0., .5], [0., -2., 1.], [2.4, 0., 1.5],
                       [0., 0., 1.], [3., 0., 1.], [-2., 0., -.5]])
    actual = certificate._helix_hit(primitive, points, .5, 0., 1., 0.)
    expected = np.array([
        bool(helix_contact(primitive, np.array([point[0]]), np.array([point[1]]),
                           point[2], .5, 0., 1.)[0][0]) for point in points])
    assert np.array_equal(actual, expected)


def test_unowned_or_target_material_removal_never_gets_boundary_waiver():
    required, current, target, args = fixture()
    removed = required.copy()
    current[2, 2, 2] = False
    result = certificate.certify_material(required, current, target, removed, **args)
    assert not result["accepted"]
    assert result["outside_current_cells_removed"] == 1
    assert result["invalid_required_cells"] == 1


def test_isolated_deep_required_hole_is_not_a_boundary_deviation():
    required, current, target, args = fixture()
    required = np.zeros((7, 7, 7), bool)
    required[1:6, 1:6, 1:6] = True
    current = np.ones_like(required)
    target = np.zeros_like(required)
    removed = required.copy()
    removed[3, 3, 3] = False
    result = certificate.certify_material(required, current, target, removed, **args)
    assert not result["accepted"]
    assert result["missing_cells_exact"] == 1
    assert result["missing_cells_beyond_boundary"] == 1


def test_checkerboard_required_cannot_disappear_as_all_boundary():
    required, current, target, args = fixture()
    required = np.indices((5, 5, 5)).sum(axis=0) % 2 == 0
    result = certificate.certify_material(
        required, current, np.zeros_like(required), np.zeros_like(required), **args)
    assert not result["accepted"]
    assert result["missing_cells_exact"] == int(required.sum())
    assert result["missing_cells_beyond_boundary"] == int(required.sum())


def test_plunge_only_surface_contact_cannot_satisfy_finish():
    required, current, target, args = fixture()
    args["primitives"] = [
        {"kind": "line", "motion": "cut", "level": 0,
         "start_mm": [1., 2., 2.], "end_mm": [3., 2., 2.]},
        {"kind": "line", "motion": "plunge", "level": 0,
         "start_mm": [3., 2., 2.], "end_mm": [3., 2., 1.]},
    ]
    args["owned_geometry"] = {
        "points_mm": np.array([[3., 2., 1.]]), "mask": np.array([True])}
    result = certificate.certify_material(required, current, target, required.copy(), **args)
    assert not result["accepted"]
    assert result["owned_surface_missed"] == 1
    assert result["path_time"]["cutting_minutes"] > 0

