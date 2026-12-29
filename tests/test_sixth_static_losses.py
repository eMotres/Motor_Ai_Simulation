"""Native P2 strip sampling and the shared one-slab reaction law."""
from __future__ import annotations

import numpy as np
import pytest
import scipy.sparse as sp
from skfem import Basis, ElementTriP2, MeshTri, asm
from skfem.models.poisson import laplace

from motor_ai_sim.simulation.sixth_static_losses import strip_loss
from motor_ai_sim.simulation.losses import proximity_loss_series, window_derivative


def test_one_strip_p2_history_produces_positive_reaction_loss():
    mesh = MeshTri.init_sqsymmetric().refined(1)
    basis = Basis(mesh, ElementTriP2())
    fixed = basis.get_dofs().all()
    free = np.setdiff1d(np.arange(basis.N), fixed)
    projection = sp.identity(basis.N, format="csr")
    stiffness = asm(laplace, basis).tocsr()
    conductor = np.arange(mesh.t.shape[1], dtype=int)
    phase = np.arange(48) * 2.0 * np.pi / 48
    shape = basis.doflocs[0] * basis.doflocs[1]
    history = [shape * np.cos(q) for q in phase]
    result = strip_loss(basis, {100: conductor}, [100], stiffness,
                        projection, free, history, 5e7, 100.0, 0.02, 1)
    assert result["strips"] == 1
    assert result["mesh_points"] > basis.N
    assert result["loss_W"] > 0
    assert np.isfinite(result["loss_W"])
    assert result["by_frequency_Hz_W"][0][0] == 100.0


def test_native_proximity_history_reassembly_and_periodic_shift():
    """The native B-history evaluator is invariant to eight-frame chunking."""
    n = 48
    t = np.arange(n) * (1.0 / (350.0 * n))
    phase = 2.0 * np.pi * 350.0 * t
    bx = [np.array([np.sin(q) + .2 * np.sin(3 * q),
                    .7 * np.cos(q)]) for q in phase]
    by = [np.array([.4 * np.cos(q), np.sin(2 * q)]) for q in phase]
    idx = np.array([0, 1])
    centroids = np.array([[.003, .004], [.004, -.003]])
    areas = np.ones(2)
    ddt = window_derivative(float(t[1] - t[0]), closed=True)
    args = (idx, centroids, areas, 5.8e7, .001, .002, .02, n, ddt)
    series, mean = proximity_loss_series(bx, by, *args)
    assert np.asarray(bx).shape == (n, 2)
    assert np.asarray(by).shape == (n, 2)
    assert mean > 0
    bx_joined = [frame.copy() for chunk in
                 (bx[i:i + 8] for i in range(0, n, 8)) for frame in chunk]
    by_joined = [frame.copy() for chunk in
                 (by[i:i + 8] for i in range(0, n, 8)) for frame in chunk]
    rebuilt, rebuilt_mean = proximity_loss_series(bx_joined, by_joined, *args)
    shifted, shifted_mean = proximity_loss_series(
        list(np.roll(np.asarray(bx), 8, axis=0)),
        list(np.roll(np.asarray(by), 8, axis=0)), *args)
    np.testing.assert_allclose(rebuilt, series)
    assert rebuilt_mean == pytest.approx(mean)
    assert shifted_mean == pytest.approx(mean)
    np.testing.assert_allclose(shifted, np.roll(series, 8))
    assert not np.shares_memory(bx[0], bx_joined[0])
