"""Small algebra checks for the candidate-only static source-work partition."""
import math

import numpy as np
import scipy.sparse as sp
import pytest

from motor_ai_sim.simulation.losses import proximity_loss_series
from motor_ai_sim.simulation.static_search_power import (
    copper_terminal_series, sine_current_push_history,
)
from motor_ai_sim.optimization.refine_proc import _candidate_source_projection
from motor_ai_sim import shaft_convention
from motor_ai_sim.simulation import eddy_solver_2d as eddy


class _Sine:
    def currents(self, theta_deg):
        return {"A": math.cos(math.radians(theta_deg)), "B": 0.0, "C": 0.0}


class _UnitP2:
    def Kpw(self, _field):
        return sp.eye(2, format="csc"), None

    def solve_ff(self, matrix, rhs, spd=True):
        return np.linalg.solve(matrix.toarray(), rhs)

    def pad2(self, pro, _free, x):
        return np.asarray(pro @ x).ravel()


def test_sine_push_uses_analytic_time_derivative_and_exact_images():
    p = sp.eye(2, format="csr")
    maps = [(np.array([0]), [(np.array([0]), np.array([1.0]))] * 5),
            (np.array([1]), [(np.array([0]), np.array([1.0]))] * 5)]
    angles = np.arange(8) * (360.0 / 48.0)
    history = sine_current_push_history(
        _UnitP2(), [np.zeros(2)] * 8, [p] * 8,
        [np.array([0, 1])] * 8, maps, -1.0, _Sine(), angles,
        1, 50.0, {"A": np.array([1.0, 0.0]),
                  "B": np.zeros(2), "C": np.zeros(2)})
    assert history.shape == (48, 2)
    np.testing.assert_allclose(history[:8, 0],
                               -2 * math.pi * 50 * np.sin(np.radians(angles)),
                               atol=1e-12)
    np.testing.assert_allclose(history[:8, 1], 0.0, atol=1e-12)
    np.testing.assert_allclose(history[8:16], -history[:8], atol=1e-12)


def test_push_refuses_bad_linear_solution():
    class BadP2(_UnitP2):
        def solve_ff(self, matrix, rhs, spd=True):
            return np.zeros_like(rhs)

    p = sp.eye(2, format="csr")
    maps = [(np.array([0]), [(np.array([0]), np.array([1.0]))] * 5),
            (np.array([1]), [(np.array([0]), np.array([1.0]))] * 5)]
    with pytest.raises(ValueError, match="linear residual"):
        sine_current_push_history(
            BadP2(), [np.zeros(2)] * 8, [p] * 8,
            [np.array([0, 1])] * 8, maps, 1.0, _Sine(),
            np.arange(8) * (360.0 / 48.0), 1, 50.0,
            {"A": np.array([1.0, 0.0]),
             "B": np.zeros(2), "C": np.zeros(2)})


def test_copper_polarization_agrees_with_native_quadratic():
    x = np.array([[0.3, -0.1], [0.2, 0.4]])
    y = np.array([[0.5, 0.2], [-0.2, 0.1]])
    index = np.array([0, 1])
    centroids = np.array([[0.01, 0.01], [0.0, 0.01]])
    areas = np.array([1e-6, 2e-6])
    params = (centroids, areas, index, 5e7, 0.001, 0.0005,
              0.02, 2.0, lambda v: v, proximity_loss_series)
    own = copper_terminal_series(x, y, x, y, *params)
    heat, _ = proximity_loss_series(x, y, index, centroids, areas,
                                    5e7, 0.001, 0.0005, 0.02, 2,
                                    lambda v: v, scale=2.0)
    np.testing.assert_allclose(own, heat, rtol=1e-12, atol=1e-12)
    opposite = copper_terminal_series(x, y, -x, -y, *params)
    np.testing.assert_allclose(opposite, -np.asarray(heat),
                               rtol=1e-12, atol=1e-12)


def test_candidate_projection_embeds_rotor_heat_once_and_default_stays_native():
    rpm = 60.0 * 1000.0 / (2.0 * math.pi)
    base = {"T_avg_Nm": 0.02, "torque_method": "maxwell_stress"}
    drag = shaft_convention.drag(
        torque_method="maxwell_stress", eddy_coupled=False,
        rotor_eddy_coupled=False, p_fe=1.0, p_mag=1.0,
        p_shaft=0.5, p_sleeve=0.0)
    unchanged_t, unchanged_drag = _candidate_source_projection(
        base, drag, rpm, 1.5)
    assert unchanged_t == 0.02 and unchanged_drag is drag
    corrected = {**base, "static_search_power_balance": {
        "physical_field_torque_avg_Nm": 0.018}}
    t, projected_drag = _candidate_source_projection(corrected, drag, rpm, 1.5)
    balance = shaft_convention.balance_of(
        projected_drag, t_field_nm=t, rpm=rpm, k=None, p_loss_w=3.0)
    assert balance["P_mech_W"] == pytest.approx(17.0)
    assert projected_drag["rotor_embedded_W"] == 1.5
    assert drag["rotor_embedded_W"] == 0.0


def test_candidate_projection_refuses_nonunit_3d_factor():
    drag = shaft_convention.drag(
        torque_method="maxwell_stress", eddy_coupled=False,
        rotor_eddy_coupled=False, p_fe=0.0, p_mag=0.0,
        p_shaft=0.0, p_sleeve=0.0)
    with pytest.raises(ValueError, match="k_3d=1"):
        _candidate_source_projection(
            {"T_avg_Nm": 0.02, "torque_method": "maxwell_stress",
             "k_3d": 0.95, "static_search_power_balance": {
                 "physical_field_torque_avg_Nm": 0.019}},
            drag, 1000.0, 0.0)


def test_rotor_observer_partitions_signed_source_work_without_changing_heat(monkeypatch):
    # One conducting sector triangle, with the linear solve returning its
    # imposed harmonic field. This is the consistent current-only limit:
    # native Joule heat must equal the independent static-source pairing.
    class FrozenSolve:
        def __init__(self, *args, **kwargs):
            pass

        def solve(self, _currents, _omega, boundary, f_src=None):
            assert f_src is None
            return np.asarray(boundary, complex), np.empty(0, complex)

    monkeypatch.setattr(eddy, "_PreparedHarmonicEddy", FrozenSolve)
    monkeypatch.setattr(
        eddy, "sector_projection",
        lambda *args: (None, np.empty(0, int), np.empty(0, int),
                       np.empty(0, int)))
    p = np.array([[1.0, 0.0, -1.0], [0.0, 1.0, 0.0]])
    tri = np.array([[0], [1], [2]])
    times = np.arange(8) / 8.0
    shape = np.array([1.0, 2.0, 3.0])
    history = np.sin(2.0 * math.pi * times)[:, None] * shape
    current_rate = (2.0 * math.pi * np.cos(2.0 * math.pi * times)[:, None]
                    * shape)

    def run(push=None):
        return eddy.rotor_eddy_solver_bc(
            p, tri, np.array([7]), np.array([1.0]),
            lambda tag: 2.0 if tag == 7 else 0.0,
            [], 7, history, 1.0, 1.0, 1.0, 2, 1,
            current_push_history=push)

    _, heat_default, _, default_info = run()
    _, heat_current, _, current_info = run(current_rate)
    assert heat_default > 0.0
    assert heat_current == pytest.approx(heat_default)
    assert "terminal_work_2d_W" not in default_info
    assert current_info["static_source_work_2d_W"]["shaft"] == pytest.approx(
        heat_default)
    assert current_info["terminal_work_2d_W"]["shaft"] == pytest.approx(
        heat_default)
    assert (current_info["static_source_work_2d_W"]["shaft"]
            - current_info["terminal_work_2d_W"]["shaft"]) == pytest.approx(0.0)

    _, heat_motion, _, motion_info = run(np.zeros_like(history))
    assert heat_motion == pytest.approx(heat_default)
    assert motion_info["terminal_work_2d_W"]["shaft"] == pytest.approx(0.0)
    assert motion_info["static_source_work_2d_W"]["shaft"] == pytest.approx(
        heat_default)
    _, _, _, opposite_info = run(-current_rate)
    assert opposite_info["terminal_work_2d_W"]["shaft"] == pytest.approx(
        -heat_default)
