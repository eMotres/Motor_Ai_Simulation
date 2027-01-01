import numpy as np
import pytest

from motor_ai_sim.machining.process.primitives import (
    drill_contact_fraction,
    drill_swept_mask,
    turning_remaining_mask,
)


def test_drill_sweep_uses_cone_cylinder_and_flute_range():
    points = np.asarray([
        [0.5, 0., 0.5],   # 90-degree point: radius equals axial cone height
        [0.6, 0., 9.8],   # insufficient remaining travel to reach cone radius
        [1.01, 0., 5.],   # outside the flute diameter
        [0., 0., -4.],    # beyond the flute behind the start point
        [0., 0., 5.],     # on-axis swept point
    ])
    hit = drill_swept_mask(points, [0, 0, 1], [0, 0, 0], [0, 0, 10],
                           diameter_mm=2, flute_length_mm=3, tip_angle_deg=90)
    assert hit.tolist() == [True, False, False, False, True]
    fractions = drill_contact_fraction(points[[0, 4]], [0, 0, 1], [0, 0, 0], [0, 0, 10],
                                       diameter_mm=2, flute_length_mm=3, tip_angle_deg=90)
    assert np.allclose(fractions, [.1, .5])


def test_drill_requires_catalogue_geometry_and_parallel_motion():
    with pytest.raises(ValueError, match="tip angle"):
        drill_swept_mask([[0, 0, 1]], [0, 0, 1], [0, 0, 0], [0, 0, 2], 2, 4, None)
    with pytest.raises(ValueError, match="parallel"):
        drill_swept_mask([[0, 0, 1]], [0, 0, 1], [0, 0, 0], [1, 0, 2], 2, 4, 140)


def test_turning_keep_mask_uses_profile_radius_and_allowance():
    points = np.asarray([
        [1.6, 0., .5],
        [1.8, 0., .5],
        [0., 1.1, 0.],
        [0., 2.3, 1.],
    ])
    keep = turning_remaining_mask(points, [0, 0, 1], [0, 0, 0],
                                  [0, 1], [1, 2], allowance_mm=.2)
    assert keep.tolist() == [True, False, True, False]


def test_turning_profile_rejects_missing_or_invalid_physics_inputs():
    with pytest.raises(ValueError, match="profile"):
        turning_remaining_mask([[1, 0, 0]], [0, 0, 1], [0, 0, 0], [0], [1])
    with pytest.raises(ValueError, match="allowance"):
        turning_remaining_mask([[1, 0, 0]], [0, 0, 1], [0, 0, 0],
                               [0, 1], [1, 1], allowance_mm=-.1)


def test_turning_profile_does_not_extrapolate_past_declared_axial_ends():
    points = np.asarray([[0.5, 0., -.01], [0.5, 0., 0.], [0.5, 0., 1.],
                         [0.5, 0., 1.01]])
    keep = turning_remaining_mask(points, [0, 0, 1], [0, 0, 0],
                                  [0, 1], [1, 1])
    assert keep.tolist() == [True, True, True, True]
