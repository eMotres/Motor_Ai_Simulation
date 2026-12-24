"""The eddy loss of a magnet piece of finite length, mode by mode (simulation/magnet_ends.py).

The closed form is checked against an independent finite-difference solution of the three-dimensional current in a
prism, against Russell and Norsworthy's factor for the one field it is made for, and for the harmonic it is not."""
from __future__ import annotations

import math

import numpy as np
import pytest

from motor_ai_sim.simulation import magnet_ends as E
from motor_ai_sim.simulation.losses import russell_norsworthy_factor as RN


def _rect(w, h, nx, ny):
    """Linear triangles of a w x h rectangle, (points (2, N), triangles (3, Ne))."""
    X, Y = np.meshgrid(np.linspace(0.0, w, nx + 1), np.linspace(0.0, h, ny + 1), indexing="ij")
    n = np.arange((nx + 1) * (ny + 1)).reshape(nx + 1, ny + 1)
    a, b, c, d = n[:-1, :-1].ravel(), n[1:, :-1].ravel(), n[1:, 1:].ravel(), n[:-1, 1:].ravel()
    return np.vstack([X.ravel(), Y.ravel()]), np.hstack([np.vstack([a, b, c]), np.vstack([a, c, d])])


def _share(field, piece, w=16.9e-3, h=6e-3, nx=120, ny=6):
    p, t = _rect(w, h, nx, ny)
    m = E.MagnetPieces(piece)
    nodes, K, M = E.p1_matrices(p, t)
    m.add_body(nodes, K, M)
    a2, a3 = m.frame(field(p[0], p[1]))
    return a3 / a2, a2


def test_a_uniform_field_keeps_what_russell_and_norsworthy_say():
    w = 16.9e-3
    for piece in (2e-3, 5e-3, 12e-3, 50e-3):
        got, _ = _share(lambda x, y: x - 0.5 * w, piece)              # uniform dB/dt: dA/dt is linear
        exact = (sum(float(E.end_factor(n * math.pi * piece / w)) / n ** 4 for n in range(1, 60, 2))
                 / sum(1.0 / n ** 4 for n in range(1, 60, 2)))
        assert got == pytest.approx(exact, rel=2e-3)
        # one mode for a linear field: 18 % low for a thin slice (pi^2/12 of the exact l^2/w^2), right for a long one
        assert RN(piece, w) <= got * 1.0005 and RN(piece, w) >= 0.81 * got


def test_a_slot_harmonic_keeps_much_more_of_its_loss_than_the_width_of_the_magnet_says():
    w, piece = 16.9e-3, 5e-3
    got, _ = _share(lambda x, y: np.cos(3.0 * math.pi * x / w), piece)
    assert got == pytest.approx(RN(piece, w / 3.0), rel=3e-3)         # its own half wave, not the magnet's width
    assert got > 4.0 * RN(piece, w)
    # …and a field that dies out within 4 mm of the air gap, the usual case
    tip, _ = _share(lambda x, y: np.exp(-x / 4e-3), piece)
    assert tip > 1.5 * RN(piece, w)


def test_the_ends_of_a_long_piece_count_as_one_over_the_length():
    w = 16.9e-3
    got, _ = _share(lambda x, y: np.cos(math.pi * x / w), 40.0 * w)
    assert got == pytest.approx(1.0 - 2.0 / (math.pi * 40.0), rel=1e-3)


def test_a_field_without_a_gradient_has_no_loss_and_an_offset_changes_nothing():
    _, none = _share(lambda x, y: np.full_like(x, 3.0), 5e-3)
    f = lambda x, y: np.cos(2.0 * math.pi * x / 16.9e-3) + 40.0 * y
    a, pa = _share(f, 5e-3)
    b, pb = _share(lambda x, y: f(x, y) + 7.0, 5e-3)
    assert none < 1e-18 * 9.0 and a == pytest.approx(b, rel=1e-9) and pa == pytest.approx(pb, rel=1e-9)


def test_the_closed_form_is_the_loss_of_the_three_dimensional_current():
    """dA/dt = a(x) only: the potential of the ends obeys lap(phi) = 0 in (x, z) with d phi/dz = -a at both ends and
    no current through the sides.  Solved here with finite volumes and nothing of the modes."""
    import scipy.sparse as sp
    from scipy.sparse.linalg import spsolve
    w, piece, nx, nz = 16.9e-3, 5e-3, 160, 60
    dx, dz = w / nx, piece / nz
    xc = (np.arange(nx) + 0.5) * dx
    a = np.exp(-xc / 4e-3) + 0.3 * np.cos(3.0 * math.pi * xc / w)
    idx = np.arange(nx * nz).reshape(nx, nz)
    rows, cols, vals, rhs = [], [], [], np.zeros(nx * nz)

    def link(i, j, g):
        rows.extend([i, i, j, j]); cols.extend([i, j, j, i]); vals.extend([g, -g, g, -g])
    for i in range(nx - 1):
        for k in range(nz):
            link(idx[i, k], idx[i + 1, k], dz / dx)
    for i in range(nx):
        for k in range(nz - 1):
            link(idx[i, k], idx[i, k + 1], dx / dz)
        rhs[idx[i, 0]] += a[i] * dx                                   # the current that cannot leave at z = 0 …
        rhs[idx[i, nz - 1]] -= a[i] * dx                              # … and at z = l
    A = sp.csr_matrix((vals, (rows, cols)), shape=(nx * nz, nx * nz)).tolil()
    A[0, :] = 0.0; A[0, 0] = 1.0; rhs[0] = 0.0
    phi = spsolve(A.tocsc(), rhs).reshape(nx, nz)
    ez = -a[:, None] - np.diff(phi, axis=1) / dz                      # on the inner faces
    ex = -np.diff(phi, axis=0) / dx
    p3 = float((ez ** 2).sum() * dx * dz + (ex ** 2).sum() * dx * dz)
    p2 = float(((a - a.mean()) ** 2).sum() * dx * piece)
    g = lambda x, y: np.exp(-x / 4e-3) + 0.3 * np.cos(3.0 * math.pi * x / w)
    assert _share(g, piece)[0] == pytest.approx(p3 / p2, rel=0.02)


def test_the_share_of_a_window_is_weighted_with_the_loss():
    assert E.loss_share([1.0, 3.0], [0.5, 0.3]) == pytest.approx(0.2)
    assert E.loss_share([], []) is None and E.loss_share([0.0], [0.0]) is None


def test_the_report_carries_the_loss_factor_and_the_watts_take_the_conductivity_back():
    rep = {"slice_mm": 5.0, "stack_mm": 50.0, "width_mm": 16.86, "factor": 0.0847}
    k, out = E.apply_to_report(rep, share=0.28, sigma_ratio=1.0 / 0.0847, piece_mm=5.0, n_magnets=5)
    assert k == pytest.approx(0.28 / 0.0847) and out["factor"] == 0.28 and out["end_effect"] == "per mode"
    assert out["uniform_field_factor"] == pytest.approx(RN(5.0, 16.86), rel=1e-5) and out["slice_mm"] == 5.0
    k, out = E.apply_to_report(rep, share=None, sigma_ratio=1.0, piece_mm=5.0, n_magnets=0, why_not="no whole magnet")
    assert k == 1.0 and out["factor"] == 0.0847 and "no whole magnet" in out["end_effect"]


def test_a_piece_has_a_length():
    for bad in (0.0, -1.0, float("nan")):
        with pytest.raises(ValueError):
            E.MagnetPieces(bad)
