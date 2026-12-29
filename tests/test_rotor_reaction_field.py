"""Small physical checks for the optional rotor total-field reaction observer."""
import numpy as np
from types import SimpleNamespace

from motor_ai_sim.simulation.eddy_solver_2d import (
    _reaction_work_residual, rotor_eddy_solver_bc)
from motor_ai_sim.simulation.rotor_reaction import (
    assemble_rotor_tensor_stiffness, commensurate_tensor_mean,
    mean_rotor_differential_stiffness)
from motor_ai_sim.simulation.rotor_window import pole_pair_image_maps


def _toy_history(interior_only):
    p = np.array([[-1., 1., 1., -1., 0.],
                  [-1., -1., 1., 1., 0.]])
    t = np.array([[0, 1, 2, 3], [1, 2, 3, 0], [4, 4, 4, 4]])
    h = np.zeros((8, 5))
    h[:, 4] = np.cos(2 * np.pi * np.arange(8) / 8)
    if not interior_only:
        h[:] = h[:, 4, None]
    return p, t, h


def _solve(p, t, h):
    D = np.repeat(np.eye(2)[None, :, :], t.shape[1], axis=0)
    K = assemble_rotor_tensor_stiffness(p, t, D)
    return rotor_eddy_solver_bc(
        p, t, np.full(t.shape[1], 7), np.ones(t.shape[1]),
        lambda tag: 1.0 if tag == 7 else 0.0, [], 7,
        h, 1.0, 1.0, 1.0, 1, 1, reaction_stiffness=K)


def test_interior_static_drive_and_passive_total_work():
    p, t, h = _toy_history(True)
    mag, shaft, frequencies, info = _solve(p, t, h)
    assert mag == 0.0
    assert shaft > 0.0 and frequencies
    assert info["bodies_constrained"] == 1
    assert info["resistance_limit_by_body_W"]["shaft"] >= shaft
    assert info["source_heat_residual_rel"] <= 1e-7


def test_constant_gauge_has_no_heat():
    p, t, h = _toy_history(False)
    _, shaft, _, info = _solve(p, t, h)
    assert shaft < 1e-20
    assert info["source_heat_residual_rel"] <= 1e-7
    assert info["source_heat_raw_drive_norm_W"] > 0.0
    assert info["source_heat_roundoff_allowance_W"] > 0.0
    assert info["source_heat_identity_floor_W"] == (
        info["source_heat_roundoff_allowance_W"] / 1e-7)


def test_reaction_work_identity_roundoff_and_resolved_defects():
    # A pure gauge has raw drive but no physical heat. The allowed absolute
    # defect is exactly 64 eps times that drive, at any power scale.
    eps = np.finfo(float).eps
    for raw in (1e-18, 1e8):
        allowance = 64 * eps * raw
        assert _reaction_work_residual(0.0, 0.99 * allowance, raw) < 1e-7
        assert _reaction_work_residual(0.0, 1.01 * allowance, raw) > 1e-7
    assert _reaction_work_residual(0.0, 0.0, 0.0) == 0.0
    assert _reaction_work_residual(1.0, 1.0 + 0.9e-7, 1.0) < 1e-7
    assert _reaction_work_residual(1.0, 1.0 + 1.1e-7, 1.0) > 1e-7
    for invalid in (float("nan"), float("inf")):
        with np.testing.assert_raises_regex(ValueError, "nonfinite"):
            _reaction_work_residual(1.0, invalid, 1.0)


def test_tensor_image_rotates_anisotropy_with_native_map():
    # Six angular images of one anisotropic tensor.  A reversed rotation
    # isotropizes this mean, so this catches the map-direction error.
    theta = np.arange(6) * np.pi / 3
    centers = np.vstack((np.cos(theta), np.sin(theta)))
    ids = np.arange(6)
    maps, detail = pole_pair_image_maps(centers, ids, np.ones(6),
                                        1, 1, np.pi / 3, 6)
    assert maps is not None, detail
    base = np.array([[2., 0.4], [0.4, 1.]])
    D = np.empty((6, 2, 2))
    for k, a in enumerate(theta):
        R = np.array([[np.cos(a), -np.sin(a)],
                      [np.sin(a), np.cos(a)]])
        D[k] = R @ base @ R.T
    averaged = commensurate_tensor_mean(D, ids, maps)
    assert np.allclose(averaged, D)


def test_native_tangent_adapter_uses_full_field_offset_and_quadrature():
    p, t, _ = _toy_history(True)
    field = np.arange(11, dtype=float)
    grad = np.array([[[1., 2.]], [[2., -1.]]])
    nuq = np.array([[4., 5.]])
    magnitude = np.sqrt(np.sum(grad * grad, axis=0))
    weights = np.array([[1., 3.]])

    class NativeStub:
        sat_sub = [(SimpleNamespace(dx=weights),),
                   (SimpleNamespace(dx=weights),)]

        def Kpw(self, supplied):
            np.testing.assert_array_equal(supplied, field)
            return None, [(0, np.array([0]), None, grad, magnitude, nuq),
                          (1, np.array([2]), None, grad, magnitude, nuq)]

        def _nup(self, curve, B, nu):
            return np.array([[-0.1, 0.2]])

    result = mean_rotor_differential_stiffness(
        NativeStub(), field, p, t, np.ones(4), 2, return_tensors=True)
    expected = np.zeros((2, 2))
    for q, weight in enumerate((0.25, 0.75)):
        g = grad[:, 0, q]
        expected += weight * (nuq[0, q] * np.eye(2) +
                              2 * (-0.1, 0.2)[q] * np.outer(g, g))
    np.testing.assert_allclose(result[0], expected)
    np.testing.assert_array_equal(result[1:], np.repeat(np.eye(2)[None], 3, axis=0))


def test_antiperiodic_cut_pins_centre_and_periodic_ring_is_constrained():
    p = np.array([[0., 1., 0., -1.], [0., 0., 1., 0.]])
    t = np.array([[0, 0], [1, 2], [2, 3]])
    D = np.repeat(np.eye(2)[None, :, :], 2, axis=0)
    K = assemble_rotor_tensor_stiffness(p, t, D)
    h = np.zeros((8, 4))
    h[:, 1] = np.cos(2 * np.pi * np.arange(8) / 8)
    h[:, 3] = -h[:, 1]
    kwargs = dict(reaction_stiffness=K)
    args = (p, t, np.full(2, 7), np.ones(2),
            lambda tag: 1.0 if tag == 7 else 0.0, [], 7,
            h, 1.0, 1.0, 1.0, 2)
    _, anti_heat, _, anti = rotor_eddy_solver_bc(*args, -1, **kwargs)
    assert anti_heat >= 0.0
    assert anti["shaft_u0"] and anti["bodies_constrained"] == 0
    assert anti["source_heat_residual_rel"] <= 1e-7
    h[:, 3] = h[:, 1]
    _, periodic_heat, _, periodic = rotor_eddy_solver_bc(*args, 1, **kwargs)
    assert periodic_heat >= 0.0
    assert not periodic["shaft_u0"] and periodic["bodies_constrained"] == 1
    assert periodic["source_heat_residual_rel"] <= 1e-7
