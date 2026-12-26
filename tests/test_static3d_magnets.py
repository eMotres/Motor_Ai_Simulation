# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""Currents in blocks of finite length against the exact solution of a rectangular plate, and what a magnet loses for good."""
import math

import numpy as np
import pytest

from motor_ai_sim.simulation.static3d.magnets import BlockCurrents
from motor_ai_sim.simulation.static3d.prism import TRI_L, TRI_W

SIGMA = 7.7e5


def _rect(x0, x1, y0, y1, nx, ny):
    x, y = np.linspace(x0, x1, nx + 1), np.linspace(y0, y1, ny + 1)
    X, Y = np.meshgrid(x, y, indexing="ij")
    n = np.arange(X.size).reshape(X.shape)
    a, b, c, d = n[:-1, :-1].ravel(), n[1:, :-1].ravel(), n[1:, 1:].ravel(), n[:-1, 1:].ravel()
    return np.stack([X.ravel(), Y.ravel()]), np.concatenate([np.stack([a, b, c]), np.stack([a, c, d])], 1)


def _torsion(a, b):
    """Torsion constant of a rectangle: with a field through the plate its eddy loss is ``sigma dB^2 K / 4`` per unit of thickness."""
    a, b = min(a, b), max(a, b)
    s = sum(math.tanh(n * math.pi * b / (2.0 * a)) / n ** 5 for n in range(1, 60, 2))
    return a ** 3 * b / 3.0 * (1.0 - 192.0 * a / (math.pi ** 5 * b) * s)


def _field(b, comp, value):
    out = np.zeros((3, b.z.size, 6, b._w.shape[3]))
    out[comp] = value
    return out


@pytest.mark.parametrize("length", [2e-3, 10e-3, 60e-3])
def test_a_block_in_a_uniform_field_is_a_plate(length):
    """Field across the block: the same current in every layer, a plate of width times length.  Field along it: a plate of width times thickness."""
    w, d = 6e-3, 4e-3
    want = [SIGMA * 500.0 ** 2 * v / 4.0 for v in (w * _torsion(d, length), d * _torsion(w, length), length * _torsion(w, d))]
    miss = []
    for fine in (1, 2):
        p, t = _rect(0.0, w, 0.0, d, 4 * fine, 3 * fine)
        x = np.linspace(-1.0, 1.0, (6 if length < 20e-3 else 14) * fine + 1)
        lev = 0.5 * length * np.sign(x) * (1.0 - (1.0 - np.abs(x)) ** 1.5)
        b = BlockCurrents(p, t, lev, SIGMA)
        got = [b.loss(_field(b, c, 500.0)) for c in range(3)]
        assert all(g <= v * (1.0 + 1e-9) for g, v in zip(got, want))                                   # an energy: never too large
        miss.append([1.0 - g / v for g, v in zip(got, want)])
    assert max(miss[0]) < 0.01 and max(miss[1]) < 1e-3
    assert all(a > 5.0 * b for a, b in zip(*miss))                                                     # better than second order


def test_the_middle_of_a_long_block_is_the_plane_problem():
    w, d = 6e-3, 4e-3
    p, t = _rect(0.0, w, 0.0, d, 4, 3)
    P = [BlockCurrents(p, t, np.linspace(0.0, L, int(L / 2e-3) + 1), SIGMA) for L in (40e-3, 60e-3)]
    grown = P[1].loss(_field(P[1], 1, 300.0)) - P[0].loss(_field(P[0], 1, 300.0))
    assert grown == pytest.approx(SIGMA * 300.0 ** 2 * w ** 2 / 12.0 * w * d * 20e-3, rel=1e-6)


def test_the_currents_of_a_block_make_its_loss_and_leave_through_no_face():
    """The density that is drawn, in a field that changes across the block and along it: its heat is the loss of the solve."""
    w, d, L = 6e-3, 4e-3, 5e-3
    p, t = _rect(0.0, w, 0.0, d, 6, 4)
    b = BlockCurrents(p, t, np.linspace(-0.5 * L, 0.5 * L, 7), SIGMA)
    x, y = np.einsum("dcT,qc->dqT", p[:, t], TRI_L)
    along = 1.0 + 2.0 * b.z[:, None, None] / L
    P, plane, shaft = b.solve(np.stack([300.0 * (1.0 + y / d) * along, -200.0 * along * np.ones_like(x), 500.0 * (1.0 - x / w) * along]))
    J = b.currents(plane, shaft, b.z)
    assert np.einsum("dzqT,dzqT,z,q,T->", J, J, b._wz, TRI_W, b._area) / SIGMA == pytest.approx(P, rel=1e-9)
    ends = b.currents(plane, shaft, np.array([-0.5 * L, 0.5 * L]))
    assert np.abs(ends[2]).max() < 1e-9 * np.abs(J[2]).max() and np.abs(ends[:2]).max() > 0.1 * np.abs(J[:2]).max()


def test_a_block_cut_by_the_sector_is_one_block():
    """A magnet that lies across the cut of a half machine: its two pieces are tied, the second one turned by 180 degrees with the sign of the poles."""
    p, t = _rect(5e-3, 9e-3, -3e-3, 3e-3, 3, 4)
    lev = np.linspace(0.0, 8e-3, 5)
    whole = BlockCurrents(p, t, lev, SIGMA)
    up = p[1, t].mean(0) > 0.0
    a, ta = _rect(5e-3, 9e-3, 0.0, 3e-3, 3, 2)
    b, tb = _rect(5e-3, 9e-3, -3e-3, 0.0, 3, 2)
    half = BlockCurrents(np.concatenate([a, -b], 1), np.concatenate([ta, tb + a.shape[1]], 1), lev, SIGMA,
                         (a.shape[1] + np.flatnonzero(np.abs(b[1]) < 1e-12), np.flatnonzero(np.abs(a[1]) < 1e-12), -1.0))
    assert up.sum() * 2 == t.shape[1]
    xq = np.einsum("qk,dkT->dqT", __import__("motor_ai_sim.simulation.static3d.prism", fromlist=["TRI_L"]).TRI_L, p[:, t])

    def field(x, sign):
        return np.stack([200.0 + 3e4 * x[1], 300.0 + 4e4 * x[0], sign * (100.0 + 5e4 * x[1])])

    F = np.broadcast_to(field(xq, 1.0)[:, None], (3, whole.z.size, 6, t.shape[1]))
    ph = np.concatenate([a, b], 1)                                                                    # where the pieces really are
    th = np.concatenate([ta, tb + a.shape[1]], 1)
    xh = np.einsum("qk,dkT->dqT", __import__("motor_ai_sim.simulation.static3d.prism", fromlist=["TRI_L"]).TRI_L, ph[:, th])
    G = np.array(np.broadcast_to(field(xh, 1.0)[:, None], (3, half.z.size, 6, th.shape[1])))
    G[2][:, :, ta.shape[1]:] *= -1.0                                                                   # turned by 180 degrees and reversed: in the plane as it was
    assert half.loss(G) == pytest.approx(whole.loss(F), rel=1e-9)
    pieces = BlockCurrents(np.concatenate([a, -b], 1), np.concatenate([ta, tb + a.shape[1]], 1), lev, SIGMA)
    assert pieces.loss(G) < 0.95 * whole.loss(F)
