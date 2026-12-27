# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""The real strip coil in the 3-D field: elements, iron law, source on the mesh, free-space references, and one whole machine.

What is exact is tested to round-off (current through every face, closure, copper volume, the law of the sheets, a series circuit); what is an
approximation is tested against a closed form and must improve with the mesh."""
from __future__ import annotations

import math

import numpy as np
import pytest
import scipy.sparse as sp

from motor_ai_sim.simulation.static3d import coil_source as cs
from motor_ai_sim.simulation.static3d import filaments as fil
from motor_ai_sim.simulation.static3d.omega import MU0, EdgeField, Linear, OmegaModel, SheetIron
from motor_ai_sim.simulation.static3d.prism import GZ, TRI_L, Direct, Multilevel, NotPositive, Patch, PlaneSpace, PrismSpace, pcg
from motor_ai_sim.simulation.static3d.strip_coil import CoilIntersection, StripCoil


def grid(x, y):
    """Rectangle of triangles, diagonals alternating."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    nx, ny = len(x), len(y)
    p = np.stack([np.repeat(x, ny), np.tile(y, nx)])
    i, j = np.meshgrid(np.arange(nx - 1), np.arange(ny - 1), indexing="ij")
    a = (i * ny + j).ravel()
    b, c, d = a + ny, a + ny + 1, a + 1
    odd = ((i + j).ravel() % 2).astype(bool)
    return p, np.hstack([np.where(odd, np.stack([a, b, d]), np.stack([a, b, c])), np.where(odd, np.stack([b, c, d]), np.stack([a, c, d]))])


def graded(inner, outer, n, ratio):
    h, a = inner / n, list(np.linspace(0.0, inner, n + 1))
    while a[-1] < outer:
        h *= ratio
        a.append(a[-1] + h)
    a = np.array(a)
    a[-1] = outer
    return np.r_[-a[:0:-1], a]


# ── elements ─────────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def box():
    p, t = grid(np.linspace(0.0, 1.0, 5), np.linspace(0.0, 1.3, 4))
    return PrismSpace(p, t, [0.0, 0.1, 0.15, 0.5, 1.0], zero_bottom=True, zero_top=False)


def test_gradient_of_a_quadratic_is_exact(box):
    s = box
    xy = np.hstack([s.p, 0.5 * (s.p[:, s.edges[0]] + s.p[:, s.edges[1]])])
    z = np.empty(2 * s.n_slab + 1)
    z[0::2], z[1::2] = s.z, 0.5 * (s.z[1:] + s.z[:-1])
    u = xy[0] * xy[1] + 0.7 * xy[0] ** 2 - 2.0 * xy[1] ** 2 + (1.0 + z + 2.0 * z * z)[:, None] * (xy[0] + 0.2 * xy[1] ** 2)
    x, y = np.einsum("qi,diT->dqT", TRI_L, s.p[:, s.t])[:, None, None]
    q = (s.z[:-1, None] + s.h[:, None] * GZ)[:, :, None, None]
    f = 1.0 + q + 2.0 * q * q
    want = np.stack(np.broadcast_arrays(y + 1.4 * x + f, x - 4.0 * y + 0.4 * f * y, (1.0 + 4.0 * q) * (x + 0.2 * y * y)))
    assert np.abs(s.gradient(u, np.arange(s.n_slab), np.arange(s.T)) - want).max() < 1e-12


def test_both_ways_to_assemble_agree_and_the_coarse_operator_is_the_projected_one(box):
    s, rng = box, np.random.default_rng(1)
    mu = np.exp(rng.standard_normal((s.n_slab, s.T)))
    a, b, tri = s.new(), s.new(), np.arange(s.T)
    G = s.blocks(tri)
    for k in range(s.n_slab):
        s.add_linear(a, k, mu[k], 0.3 * mu[k])
        D = np.zeros((3, 3, 3, 6, s.T))
        D[0, 0] = D[1, 1] = mu[k]
        D[2, 2] = 0.3 * mu[k]
        s.add_blocks(b, k, tri, G, D)
    for i in (0, 1, 2):
        assert np.abs(a[i] - b[i]).max() < 1e-13 * np.abs(a[i]).max()
    A, P = s.fine.matrix(a[0]), s.prolongation()
    assert np.abs((P.T @ A @ P).toarray() - s.coarse.matrix(a[1]).toarray()).max() < 1e-13 * np.abs(a[1]).max()
    Q, k = s.in_plane().toarray(), s.n1
    planes = s.coarse.planes(a[2]).toarray()
    for l in range(s.fine.nl):                                            # linear in the plane, quadratic along z: the blocks within the levels
        block = A[l * s.n2:(l + 1) * s.n2, l * s.n2:(l + 1) * s.n2].toarray()
        assert np.abs(Q.T @ block @ Q - planes[l * k:(l + 1) * k, l * k:(l + 1) * k]).max() < 1e-13 * np.abs(a[2]).max()
    assert np.count_nonzero(planes) <= a[2].size
    x = rng.standard_normal(s.n)
    F = s.gradient(s.full(x), np.arange(s.n_slab), tri) * np.stack([mu, mu, 0.3 * mu])[:, :, None, None, :]
    assert np.abs(s.reduce(s.load(F, np.arange(s.n_slab), tri)) - A @ x).max() < 1e-12 * np.abs(A @ x).max()


def _soft(rng, *shape):
    """Tensors of a material that is soft across one direction in the plane and 1000 times harder along it, another direction at every place."""
    a = rng.uniform(0.0, math.pi, shape)
    e = np.stack([np.cos(a), np.sin(a), 0.0 * a])
    return 1000.0 * np.eye(3).reshape((3, 3) + (1,) * len(shape)) - 999.0 * e[:, None] * e[None]


def test_a_patch_of_iron_is_added_where_it_belongs_and_nothing_else_moves(box):
    """Some prisms of some slabs, added as one patch, against the same prisms one slab after the other; only the entries it names change, and the solver that
    takes over nothing but those is the one that is made anew."""
    s, rng = box, np.random.default_rng(3)
    base, slabs, tri = s.new(), [1, 2, 3], np.array([0, 3, 4, 7, 11, 20])
    for k in range(s.n_slab):
        s.add_linear(base, k, np.ones(s.T), np.full(s.T, 0.4))
    patch, reach = Patch(s, slabs, tri), None
    M = Multilevel(s)
    for turn in range(3):
        D, data, want = _soft(rng, len(slabs), 3, 6, tri.size), *(tuple(d.copy() for d in base) for _ in range(2))
        patch.add(data, D)
        for i, k in enumerate(slabs):
            s.add_blocks(want, k, tri, s.blocks(tri), D[:, :, i])
        for i in range(3):
            assert np.abs(data[i] - want[i]).max() < 1e-13 * np.abs(want[i]).max()
            assert np.unique(patch.reach[i]).size == patch.reach[i].size
            still = np.ones(data[i].size, bool)
            still[patch.reach[i]] = False
            assert np.array_equal(data[i].ravel()[still], base[i].ravel()[still]) and still.any()
        reach = reach or [patch.reach[0]]
        M.update(s.fine.matrix(data[0]), data, reach)
        fresh, r = Multilevel(s), rng.standard_normal(s.n)
        fresh.update(s.fine.matrix(data[0]), data)
        for (A, _), (B, _) in zip(M.lines.before + M.lines.after, fresh.lines.before + fresh.lines.after):
            assert np.array_equal(A.data, B.data)
        assert np.abs(M(r) - fresh(r)).max() < 1e-5 * np.abs(fresh(r)).max()
        fresh.release()
    M.release()


def test_the_plane_alone_is_one_slab_whose_field_is_the_same_at_every_height():
    """Unknowns, loads and matrix of the plane against those of a slab with free faces, held to functions that do not change along ``z``."""
    p, t = grid(np.linspace(0.0, 1.0, 5), np.linspace(0.0, 1.3, 4))
    left, right = np.flatnonzero(p[0] < 1e-9), np.flatnonzero(p[0] > 1.0 - 1e-9)
    how = dict(ties=(right, left, np.full(left.size, -1)), zero=p[1] < 1e-9)
    slab, plane, rng = PrismSpace(p, t, [0.0, 0.3], zero_top=False, **how), PlaneSpace(p, t, 0.3, **how), np.random.default_rng(4)
    tri, mu = np.arange(slab.T), np.exp(rng.standard_normal(slab.T))
    D = _soft(rng, 6, slab.T)[:, :, None].repeat(3, 2)                                        # the same in the three heights
    a, b = slab.new(), plane.new()
    for s, data in ((slab, a), (plane, b)):
        s.add_linear(data, 0, mu, mu)
        s.add_blocks(data, 0, tri, s.blocks(tri), D)
    Z = np.kron(np.ones((3, 1)), np.eye(plane.n))                                             # values of the plane -> the same on the three levels
    A, B = slab.fine.matrix(a[0]).toarray(), plane.fine.matrix(b[0]).toarray()
    assert np.abs(Z.T @ A @ Z - B).max() < 1e-13 * np.abs(B).max()
    x = rng.standard_normal(plane.n)
    assert np.array_equal(plane.full(x), slab.full(Z @ x))
    H = slab.gradient(slab.full(Z @ x), [0], tri)
    assert np.abs(plane.gradient(plane.full(x), [0], tri) - H).max() < 1e-12 * np.abs(H).max()
    F = rng.standard_normal((3, 1, 3, 6, slab.T))
    want = Z.T @ slab.reduce(slab.load(F, [0], tri))
    assert np.abs(plane.reduce(plane.load(F, [0], tri)) - want).max() < 1e-12 * np.abs(want).max()
    M, r = Direct(plane), rng.standard_normal(plane.n)
    M.update(plane.fine.matrix(b[0]))
    assert np.abs(M(r) - np.linalg.solve(B, r)).max() < 1e-10 * np.abs(M(r)).max()
    M.release()


def test_the_cycle_of_the_solver_step_by_step(box):
    """Iron that is soft along one direction, another one in every prism: what saturation makes of it.  The cycle against the same steps written out with full
    matrices; it is symmetric and positive, and a solve with it ends at the right place."""
    s, rng = box, np.random.default_rng(2)
    data, tri = s.new(), np.arange(s.T)
    Patch(s, np.arange(s.n_slab), tri).add(data, np.broadcast_to(_soft(rng, s.n_slab, 1, 1, s.T), (3, 3, s.n_slab, 3, 6, s.T)))
    A = s.fine.matrix(data[0])
    M = Multilevel(s)
    M.update(A, data)
    full, one = A.toarray(), np.eye(s.n)
    lines, wrong = M.lines, one.copy()                                                        # what a cycle makes of an error
    assert np.array_equal(np.sort(lines.order), np.arange(s.n)) and np.array_equal(lines.order[lines.back], np.arange(s.n))

    def solve_lines(k, e):
        """The lines of colour ``k`` solved: no two of them see each other."""
        out, own = e.copy(), lines.order[lines.span[k]]
        node = own % s.n2
        assert np.all(full[np.ix_(own, own)][node[:, None] != node] == 0.0)
        out[own] -= np.linalg.solve(full[np.ix_(own, own)], full[own] @ e)
        return out
    for k in range(lines.colours):
        wrong = solve_lines(k, wrong)
    P, L = sp.kron(sp.identity(s.fine.nl), s.in_plane()).toarray(), sp.kron(s.along(), sp.identity(s.n1)).toarray()
    rest = P.T @ full @ wrong
    planes, linear = s.coarse.planes(data[2]).toarray(), s.coarse.matrix(data[1]).toarray()
    wrong = wrong - P @ (np.linalg.solve(planes, rest) / M.PLANES + L @ np.linalg.solve(linear, L.T @ rest))
    for k in reversed(range(lines.colours)):
        wrong = solve_lines(k, wrong)
    want = np.linalg.solve(full, (one - wrong).T).T                                           # M = (1 - error matrix) A^-1
    got = np.stack([M(e) for e in one], 1)
    assert np.abs(got - want).max() < 2e-5 * np.abs(want).max()
    assert np.abs(want - want.T).max() < 1e-10 * np.abs(want).max() and np.linalg.eigvalsh(0.5 * (want + want.T)).min() > 0.0
    x = rng.standard_normal(s.n)
    y, info = pcg(A, A @ x, M, tol=1e-9)
    assert (y - x) @ (A @ (y - x)) < 1e-12 * (x @ (A @ x)) and info["iterations"] < 60
    with pytest.raises(NotPositive):
        pcg(A, A @ x, lambda r: -M(r))
    M.release()


def test_an_antiperiodic_half_gives_half_the_energy_of_the_whole():
    """A magnet and its negative one period further on: the half with the sign change against the whole ring."""
    y, z = np.linspace(0.0, 1.0, 5), [0.0, 0.3, 1.0]

    def energy(n):
        p, t = grid(np.linspace(0.0, n, 8 * n + 1), y)
        left, right = np.flatnonzero(p[0] < 1e-9), np.flatnonzero(p[0] > n - 1e-9)
        s = PrismSpace(p, t, z, ties=(right, left, np.full(left.size, -1 if n == 1 else 1)), zero=(p[1] < 1e-9), zero_top=False)
        c = p[:, t].mean(1)
        here = (np.abs(c[1] - 0.6) < 0.2) & (np.abs(np.mod(c[0], 1.0) - 0.3) < 0.2)
        mat = np.where(here, 1 + (c[0] > 1.0), 0)[None] * np.ones((2, 1), int)
        m = OmegaModel(s, [Linear(), Linear(1.05, (0.4, 1.0, 0.2)), Linear(1.05, (-0.4, -1.0, -0.2))], mat)
        w = m.solve({}).co_energy
        m.release()
        return w

    # the two-period mesh repeats the diagonals of the first period only when a period holds an even number of columns: 8 do
    assert energy(2) == pytest.approx(2.0 * energy(1), rel=1e-9)


# ── sheet iron ───────────────────────────────────────────────────────────────────────────────────────────────────────

H_ = [0, 30, 60, 100, 200, 400, 800, 1600, 3000, 6000, 12000, 25000, 60000]
B_ = [0, .12, .45, .85, 1.18, 1.33, 1.42, 1.50, 1.58, 1.68, 1.80, 1.95, 2.05]


def stacked(kf):
    return [(h, kf * b + (1.0 - kf) * MU0 * h) for h, b in zip(H_, B_)]


@pytest.mark.parametrize("kf", [1.0, 0.95])
def test_sheet_iron_law(kf):
    from motor_ai_sim.simulation.static3d.solver import axial_mu
    law, rng = SheetIron(stacked(kf), kf), np.random.default_rng(0)
    h = 10.0 ** rng.uniform(0.0, 6.0, 2000)
    v = rng.standard_normal((3, 2000)) * np.array([1.0, 1.0, 1.0])[:, None]
    v[2] *= 10.0 ** rng.uniform(-3.0, 1.0, 2000)
    H = v / np.linalg.norm(v, axis=0) * h
    B, D, W = law.evaluate(H)
    flat = law.evaluate(np.stack([h, 0 * h, 0 * h]))[0][0]
    inside = h < H_[-1]
    assert np.abs(flat - np.interp(h, H_, [q[1] for q in stacked(kf)]))[inside].max() < 1e-12      # in the plane: the 2-D solver's own curve
    assert np.abs(law.invert(B) / H - 1.0).max() < 1e-9
    assert np.abs(D - D.transpose(1, 0, 2)).max() < 1e-12 * np.abs(D).max()
    assert np.linalg.eigvalsh(D.transpose(2, 0, 1)).min() > 0.999 * MU0
    for j in range(3):
        d = np.zeros_like(H)
        d[j] = 1e-6 * h
        fd = (law.evaluate(H + d)[2] - law.evaluate(H - d)[2]) / (2e-6 * h)
        assert np.quantile(np.abs(fd - B[j]) / np.linalg.norm(B, axis=0), 0.98) < 1e-6              # B is the slope of the co-energy
        fd = (law.evaluate(H + d)[0] - law.evaluate(H - d)[0]) / (2e-6 * h)
        assert np.quantile(np.abs(fd - D[:, j]).max(0) / np.abs(D).max((0, 1)), 0.95) < 1e-6        # D is the slope of B (kinks aside)
    if kf < 1.0:                                                                                    # across the sheets, weak field: the series mean
        b = law.evaluate(np.array([[0.0], [0.0], [1.0]]))[0][2, 0]
        assert b == pytest.approx(axial_mu(np.array([B_[1] / H_[1] * kf + MU0 * (1.0 - kf)]), kf)[0], rel=1e-3)


@pytest.mark.parametrize("corner", [0.0, 0.5])
def test_the_field_across_the_sheets_is_split_right_in_every_point(corner):
    """Newton's method alone went to and fro over the steep part of the curve in a few points of a million, and one such point is worth 1e-5 of the co-energy."""
    law = SheetIron([(0.0, 0.0), (30.0, 0.05), (60.0, 0.9), (200.0, 1.3), (5e3, 1.7), (1e5, 2.1)], 0.92, corner)
    rng = np.random.default_rng(0)
    a, z = 10.0 ** rng.uniform(0.5, 2.0, 200000), 10.0 ** rng.uniform(4.0, 5.0, 200000)
    s = law._split(a * a, z)
    m = np.hypot(a, s)
    assert np.abs((law.kf + (1.0 - law.kf) / MU0 * law.steel(m)[0] / m) * s / z - 1.0).max() < 1e-9
    assert np.array_equal(law._split(a[:9] ** 2, -z[:9]), -s[:9]) and law._split(np.array([4.0]), np.zeros(1))[0] == 0.0


@pytest.mark.parametrize("kf", [1.0, 0.95])
def test_the_steel_inside_the_stack(kf):
    """The pair of vectors in the steel: back and forth on the curve, energy misfit zero on it, positive off it and an upper bound for the law."""
    law, rng = SheetIron(stacked(kf), kf, corner=0.5), np.random.default_rng(2)
    h = rng.standard_normal((3, 3000)) * 10.0 ** rng.uniform(0.0, 5.5, 3000)
    H, B, D = law.linearise(h)
    assert np.abs(law.evaluate(H)[0] / B - 1.0).max() < 1e-7
    assert np.abs(law.evaluate(H)[1] - D).max() < 1e-7 * np.abs(D).max()
    a, b = law.steel_pair(H, B)
    assert np.abs(a / h - 1.0).max() < 1e-7
    assert np.abs(law.settle(a, b) / h - 1.0).max() < 1e-7 and np.abs(law.settle(a, b, 10.0) / h - 1.0).max() < 1e-7
    _H, B1, S = law.linearise(h, secant=True)
    assert np.abs(np.einsum("ij...,j...->i...", S, H) / B1 - 1.0).max() < 1e-9
    w = law.evaluate(H)[2]
    assert np.abs(law.mismatch(a, b)).max() < 1e-9 * w.max()
    # a pair off the curve: misfit = at least what the law of the whole stack says, w(B) + w'(H) - H.B
    H2, B2 = H * np.exp(0.5 * rng.standard_normal(3000)), B
    Hb = law.invert(B2)
    whole = (Hb * B2).sum(0) - law.evaluate(Hb)[2] + law.evaluate(H2)[2] - (H2 * B2).sum(0)
    parts = law.mismatch(*law.steel_pair(H2, B2))
    assert whole.min() > -1e-9 * w.max() and (parts - whole).min() > -1e-7 * w.max()


def test_rounded_corners_stay_close_to_the_table():
    a = 10.0 ** np.linspace(-1.0, 6.0, 40000)
    bare = SheetIron(stacked(1.0), 1.0)
    for corner in (0.2, 0.5):
        law = SheetIron(stacked(1.0), 1.0, corner=corner)
        b, d, w = law.steel(a)
        assert d.min() > 0.0 and np.abs(np.diff(np.log(d))).max() < 0.05                                                # the slope has no jumps
        slope, gap = np.diff(B_) / np.diff(H_), np.diff(H_)
        off = np.abs(np.diff(slope)) * corner * np.minimum(gap[1:], gap[:-1]) / 4.0                                      # a parabola between two slopes
        assert np.abs(np.interp(a, H_, B_) - b)[a < 0.6 * H_[-1]].max() == pytest.approx(off.max(), rel=0.02)
        assert np.abs(law.steel_H(b) / a - 1.0).max() < 1e-9
        assert np.abs(np.diff(w) / np.diff(a) / (0.5 * (b[1:] + b[:-1])) - 1.0).max() < 1e-4
        mid = [0.5 * (x + y) for x, y in zip(H_[1:-1], H_[2:])]
        assert np.abs(law.steel(np.array(mid))[0] - bare.steel(np.array(mid))[0]).max() < 0.006                         # near the middle of the pieces: the table


@pytest.mark.parametrize("axial", [True, False])
@pytest.mark.parametrize("kf", [1.0, 0.95])
def test_magnet_iron_and_gap_in_series(axial, kf):
    """A field that is the same everywhere across: the solver must find the working point of the circuit exactly, saturated iron included."""
    from scipy.optimize import brentq
    law, Br, mur, lm, li, la = SheetIron(stacked(kf), kf), 1.3, 1.05, 3e-3, 20e-3, 0.4e-3

    def loop(b):
        q = np.zeros((3, 1))
        q[2 if axial else 0] = b
        return (b - Br) / (MU0 * mur) * lm + law.invert(q)[2 if axial else 0, 0] * li + b / MU0 * la

    want = brentq(loop, 1e-9, Br - 1e-9, xtol=1e-14)
    lv, w = np.r_[np.linspace(0, lm, 3), np.linspace(lm, lm + li, 5)[1:], np.linspace(lm + li, lm + li + la, 3)[1:]], np.linspace(0.0, 1e-2, 3)
    kind = np.r_[[0] * 2, [1] * 4, [2] * 2]
    if axial:
        p, t = grid(w, w)
        s = PrismSpace(p, t, lv, zero_bottom=True, zero_top=True)
        mat = np.repeat(kind[:, None], s.T, 1)
    else:
        p, t = grid(lv, w)
        s = PrismSpace(p, t, w, zero=(p[0] < 1e-12) | (p[0] > lv[-1] - 1e-12), zero_top=False)
        mat = np.repeat(kind[np.searchsorted(lv, p[0, t].mean(0)) - 1][None], s.n_slab, 0)
    m = OmegaModel(s, [Linear(mur, (0.0, 0.0, Br) if axial else (Br, 0.0, 0.0)), law, Linear()], mat)
    sol = m.solve({}, tol=1e-9)
    at = [(3e-3, 4e-3, z) for z in (1e-3, 1e-2, 2.32e-2)] if axial else [(x, 4e-3, 3e-3) for x in (1e-3, 1e-2, 2.32e-2)]
    B, _H, number = m.fields_at(sol, *np.array(at).T)
    assert number.tolist() == [0, 1, 2]
    assert np.abs(B[2 if axial else 0] / want - 1.0).max() < 1e-7
    assert sol.info["newton"] <= 12
    m.release()


# ── the coil on the mesh ─────────────────────────────────────────────────────────────────────────────────────────────

COIL = StripCoil(x_in=1.8, strip_w=2.4, strip_h=0.55, layer_top=tuple(18.0 - 0.65 * k for k in range(7)), z_leg=2.5, r_bend=1.7, stack_half=2.0, lead=9.0)
TWO = StripCoil(x_in=3.0, strip_w=1.2, strip_h=0.8, layer_top=tuple(20.0 - 0.95 * k for k in range(4)), z_leg=3.0, r_bend=1.5, stack_half=2.5, columns=2,
                column_pitch=1.3, omit=frozenset({(3, 0)}))
ONE = {"num_slots": 2}                                    # one coil, on +Y


def coil_space(c, n=20):
    far, (y0, y1) = c.x_in + c.columns_width + 1.7, c.y_range
    top = c.stack_half + c.end_height + 1.0
    p, t = grid(np.linspace(-far, far, n + 1), np.linspace(y0 - 1.0, y1 + 1.0, n - 3))
    return PrismSpace(p * 1e-3, t, np.linspace(-top, top, n) * 1e-3, zero_top=False)


@pytest.mark.parametrize("coil", [COIL, TWO], ids=["one strip", "two strips, one place empty"])
@pytest.mark.parametrize("mirror", [True, False])
def test_current_through_every_face_is_the_current_of_the_copper_in_it(coil, mirror):
    from shapely.geometry import Polygon, box as rect
    s = coil_space(coil)
    f = EdgeField(["c"], cs.edge_integrals(s, coil, 0.0, mirror=mirror)[None])
    up, wall = f.flux_through_triangles(s)[0], f.flux_through_walls(s)[0]
    assert np.abs(up[1:] - up[:-1] + np.einsum("eT,keT->kT", s.edge_sign, wall[:, s.tri_edges])).max() < 1e-14        # closed, prism by prism
    l = int(np.argmin(np.abs(s.z)))
    want = np.zeros(s.T)
    for k, c in coil.positions:
        a, y = coil.x_in + c * coil.column_pitch, coil.layer_top[k]
        for sign, r in ((-1.0, rect(a, y - coil.strip_h, a + coil.strip_w, y)), (1.0, rect(-a - coil.strip_w, y - coil.strip_h, -a, y))):
            want += [sign * Polygon(s.p[:, q].T * 1e3).intersection(r).area for q in s.t.T]
    assert np.abs(up[l] - want / (coil.strip_w * coil.strip_h)).max() < 1e-12
    assert up[l][up[l] > 0.0].sum() == pytest.approx(coil.turns, abs=1e-11)                                            # turns times one ampere


@pytest.mark.parametrize("coil", [COIL, TWO], ids=["one strip", "two strips, one place empty"])
@pytest.mark.parametrize("mirror", [True, False])
def test_copper_volume_and_moment_on_the_mesh(coil, mirror):
    s = coil_space(coil)
    vol = cs.copper_in_elements(s, ONE, coil, mirror=mirror).sum() * 1e9
    exact = sum(coil.turn_length(c, end=1 if mirror else 0) for _k, c in coil.positions) * coil.strip_w * coil.strip_h
    assert vol == pytest.approx(exact, rel=1e-4)
    T = cs.edge_integrals(s, coil, 0.0, mirror=mirror)[:, s.tri_edges] * s.edge_sign
    mid = 0.5 * (T[1:] + T[:-1]) * s.h[:, None, None]
    m = sum(np.einsum("kT,dT,T->d", mid[:, e], s.dlam[b] - s.dlam[a], s.area) / 3.0 for e, (a, b) in enumerate(((0, 1), (1, 2), (2, 0))))
    assert abs(m[0]) < 1e-12 * abs(m[1])
    assert m[1] == pytest.approx(cs.ring_moment(coil, mirror=mirror), rel=4e-3)


@pytest.mark.parametrize("slots", [12, 24, 36, 48])
def test_every_real_coil_gets_one_phase_and_opposite_sides(monkeypatch, slots):
    """The 2-D winding, slot by slot as that solver assigns it, put onto the coils.  Three strips in a row are three turns in series: each carries the whole
    ampere of the coil, and a winding that gives them only a share of it is refused."""
    from shapely.affinity import rotate
    from shapely.geometry import box as rect
    from types import SimpleNamespace
    from motor_ai_sim.simulation.field_ops import coil_slot_index
    from motor_ai_sim.simulation.geometry_2d import build_winding_layout
    from motor_ai_sim.simulation.static3d import winding3d
    poles, c = slots // 6 * 7, StripCoil(x_in=0.4, strip_w=0.2, strip_h=0.2, layer_top=(20.0, 19.7), z_leg=3.0, r_bend=0.3, stack_half=2.5, columns=3, column_pitch=0.25)
    lay = build_winding_layout(slots, poles // 2)
    strips = [(side, k, q) for side in (1, -1) for k in range(2) for q in range(3)]
    at = lambda side, q: sorted((side * (0.4 + 0.25 * q), side * (0.6 + 0.25 * q)))
    polys = [rotate(rect(at(side, q)[0], c.layer_top[k] - 0.2, at(side, q)[1], c.layer_top[k]), a, origin=(0, 0))
             for a in np.arange(slots // 2) * 720.0 / slots for side, k, q in strips]

    def slot_currents(turns):
        def of(_section, amps):
            d = np.array([amps[ph] * sg for ph, sg in (lay[coil_slot_index(p, slots)] for p in polys)])
            return polys, d * turns / 6.0 / 0.04e-6, {"n_wires_per_slot": turns}
        return of

    monkeypatch.setattr(winding3d, "slot_current_densities", slot_currents(2))
    with pytest.raises(ValueError, match="one ampere in the coil gives 0.333333 ... 0.333333 A"):
        cs.strip_currents(SimpleNamespace(geo={"num_slots": slots}), c)
    monkeypatch.setattr(winding3d, "slot_current_densities", slot_currents(6))
    drive, shift = cs.strip_currents(SimpleNamespace(geo={"num_slots": slots}), c)
    assert shift == 0, "the 2-D winding stands on the teeth that carry the coils"
    v = np.stack([drive[p] for p in "ABC"])
    assert np.count_nonzero(v) == slots // 2 and np.abs(np.abs(v[v != 0.0]) - 1.0).max() < 1e-9
    # the star of the coils: three phases 120 degrees apart, equally strong
    e = np.exp(1j * np.radians(np.arange(slots // 2) * 720.0 / slots * (poles // 2)))
    star = v @ e
    assert np.abs(np.abs(star) / np.abs(star[0]) - 1.0).max() < 1e-9
    assert abs(star.sum()) < 1e-9 * abs(star[0])


def test_metal_in_the_strip_stops_the_builder():
    s = coil_space(COIL)
    f = EdgeField(["c"], cs.edge_integrals(s, COIL, 0.0)[None])
    c = s.p[:, s.t].mean(1) * 1e3
    air = np.zeros((s.n_slab, s.T), int)
    clean = cs.mesh_report(s, f, ONE, COIL, air, [1], mirror=False)
    cs.require_clean_mesh(clean)
    assert clean["copper_in_solid_mm3"] == 0.0
    bad = air.copy()
    bad[s.n_slab // 2, np.argmin(np.hypot(c[0] - 3.0, c[1] - 15.0))] = 1                                                # one element of iron in the slot copper
    with pytest.raises(CoilIntersection, match="iron or magnet in the mesh"):
        cs.require_clean_mesh(cs.mesh_report(s, f, ONE, COIL, bad, [1], mirror=False))


# ── the coil in free space ───────────────────────────────────────────────────────────────────────────────────────────

def ring_inductance(r1, r2, length):
    """One turn of rectangular section, closed form in Bessel functions (Dodd and Deeds), metres."""
    from scipy.special import j1
    x = np.concatenate([np.linspace(1e-6, 60.0 / r1, 4000), np.linspace(60.0 / r1, 1200.0 / r1, 40000)[1:]])
    g, w = np.polynomial.legendre.leggauss(12)
    e, val = np.linspace(r1, r2, 31), np.zeros_like(x)
    for a, b in zip(e[:-1], e[1:]):
        for q, wq in zip(0.5 * (a + b) + 0.5 * (b - a) * g, 0.5 * (b - a) * w):
            val += wq * q * j1(x * q)
    return MU0 * math.pi / (length * (r2 - r1)) ** 2 * float(np.trapezoid(val ** 2 * 2.0 / x * (length + np.expm1(-x * length) / x), x))


def loop_field(R, rho, y):
    """Axial flux density of a loop of 1 A, elliptic integrals."""
    from scipy.special import ellipe, ellipk
    Q = (R + rho) ** 2 + y ** 2
    m = 4.0 * R * rho / Q
    return MU0 / (2.0 * math.pi) / np.sqrt(Q) * (ellipk(m) + (R * R - rho * rho - y * y) / ((R - rho) ** 2 + y * y) * ellipe(m))


ROUND = StripCoil(x_in=5.0, strip_w=2.0, strip_h=1.0, layer_top=(0.5,), z_leg=0.0, r_bend=5.0, stack_half=0.0)


def in_air(coil, n, far, core=8.0, outer="open"):
    r, q = 1.45 ** (1.0 / n), 1.4 ** (1.0 / n)
    y0, y1 = coil.y_range
    x, y, z = graded(core, far, 4 * n, r), graded(0.5 * (y1 - y0) + 0.5, far, 2 * n, r) + 0.5 * (y0 + y1), graded(core, far, 4 * n, q)
    p, t = grid(x * 1e-3, y * 1e-3)
    edge = (np.abs(p[0]) > (far - 1e-6) * 1e-3) | (np.abs(p[1] - 0.5e-3 * (y0 + y1)) > (far - 1e-6) * 1e-3)
    if outer == "closed":
        edge = np.arange(p.shape[1]) == 0
    s = PrismSpace(p, t, z[z >= -1e-12] * 1e-3, zero=edge, zero_top=outer == "open")
    f = EdgeField(["c"], cs.edge_integrals(s, coil, 0.0, mirror=True)[None])
    m = OmegaModel(s, [Linear()], np.zeros((s.n_slab, s.T), int), f, copies=2.0)
    return m, m.solve({"c": 1.0})


def test_round_strip_coil_against_the_closed_form():
    want = ring_inductance(5e-3, 7e-3, 1e-3)
    err = []
    for n in (1, 2):
        m, q = in_air(ROUND, n, 40.0)
        assert 2.0 * q.co_energy == pytest.approx(q.linkage["c"], rel=1e-9)                                            # energy and linkage: the same L
        err.append(q.linkage["c"] / want - 1.0)
        if n == 2:
            g, w = np.polynomial.legendre.leggauss(8)
            rho, y = np.array([0.0, 2.0, 3.0, 0.0]), np.array([0.0, 0.0, 1.0, 4.0])
            By = sum(0.25 * a * b * loop_field((6.0 + g[i]) * 1e-3, rho * 1e-3, (y - 0.5 * g[j]) * 1e-3) for i, a in enumerate(w) for j, b in enumerate(w))
            got = m.fields_at(q, rho * 1e-3 * math.cos(0.4), y * 1e-3, rho * 1e-3 * math.sin(0.4))[0][1]
            assert np.abs(got / By - 1.0).max() < 0.02
        m.release()
    assert abs(err[1]) < 0.05 and abs(err[1]) < 0.45 * abs(err[0])


def test_filaments_against_the_closed_form():
    bars, g = fil.ring_bars(ROUND, 8, 3.0)
    L, _m = fil.self_inductance(bars, g)
    assert L == pytest.approx(ring_inductance(5e-3, 7e-3, 1e-3), rel=5e-4)
    g8, w8 = np.polynomial.legendre.leggauss(8)
    want = sum(0.25 * a * b * loop_field((6.0 + g8[i]) * 1e-3, 2e-3, (1.0 - 0.5 * g8[j]) * 1e-3) for i, a in enumerate(w8) for j, b in enumerate(w8))
    got = np.mean([fil.flux_density(np.array([[0.0, 1.0, 2.0]]), q)[0, 1] for q in bars[0]])
    assert abs(got) == pytest.approx(abs(want), rel=1e-3)


def test_wound_coil_against_its_rings():
    """What the field model leaves out: the crossings take a little inductance away, the loop of the leads gives a little more."""
    q = fil.wound_against_rings(COIL, 4, 12.0)
    assert 0.0 < 1.0 - q["helix"] / q["rings"] < 0.06
    assert 0.0 < q["helix_with_leads"] / q["helix"] - 1.0 < 0.10


def test_strip_coil_in_air_against_its_own_filaments():
    """Seven layers with bends, the lines of the mesh on the sides of the coil: the filaments are the reference, the error falls with the square of the mesh."""
    bars, g = fil.ring_bars(COIL, 5, 6.0, mirror=True)
    want, _m = fil.self_inductance(bars, g)
    x0, x1, (y0, y1), err = COIL.x_in, COIL.x_in + COIL.strip_w, COIL.y_range, []
    for n in (1, 2):
        r = 1.9 ** (1.0 / n)
        out = [x1]
        while out[-1] < 45.0:
            out.append(out[-1] + (1.2 / n if len(out) == 1 else (out[-1] - out[-2]) * r))
        x = np.r_[np.linspace(0.0, x0, n + 1), np.linspace(x0, x1, 2 * n + 1)[1:], out[1:]]
        x = np.r_[-x[:0:-1], x]
        mid, half = 0.5 * (y0 + y1), 0.5 * (y1 - y0)
        y = np.r_[np.linspace(0.0, half, 2 * n + 1), half + np.array(out[1:]) - x1]
        y = mid + np.r_[-y[:0:-1], y]
        z = np.r_[np.linspace(0.0, COIL.z_leg, 2 * n + 1), COIL.z_leg + np.linspace(0.0, COIL.end_height - (COIL.z_leg - COIL.stack_half), 4 * n + 1)[1:]]
        z = np.r_[z, z[-1] + np.array(out[1:]) - x1]
        p, t = grid(x * 1e-3, y * 1e-3)
        far = (np.abs(p[0]) > x[-1] * 1e-3 * (1 - 1e-9)) | (p[1] < y[0] * 1e-3 + 1e-9) | (p[1] > y[-1] * 1e-3 - 1e-9)
        L = {}
        for outer in ("open", "closed"):
            edge = far if outer == "open" else np.arange(p.shape[1]) == 0
            sp = PrismSpace(p, t, z * 1e-3, zero=edge, zero_top=outer == "open")
            m = OmegaModel(sp, [Linear()], np.zeros((sp.n_slab, sp.T), int), EdgeField(["c"], cs.edge_integrals(sp, COIL, 0.0, mirror=True)[None]), copies=2.0)
            L[outer] = m.solve({"c": 1.0}).linkage["c"]
            m.release()
        err.append((2.0 * L["open"] + L["closed"]) / 3.0 / want - 1.0)                                                 # the box: a dipole sees it with +2 and -1 parts
    assert abs(err[1]) < 0.02 and abs(err[1]) < 0.45 * abs(err[0])


def test_currents_in_the_plane_of_the_sheets():
    """A long flat stack in the axial alternating field of a long coil: ``H(y) = H0 cosh(k y) / cosh(k w / 2)``, ``k^2 = i omega mu_z kf sigma``."""
    from motor_ai_sim.simulation.static3d.sheet_eddies import SheetEddies
    w, h, kf, sigma, mur = 8e-3, 1e-3, 0.95, 1.8e6, 1000.0
    p, t = grid(np.linspace(0.0, 2e-3, 3), np.r_[-6e-3, -5e-3, np.linspace(-0.5 * w, 0.5 * w, 17), 5e-3, 6e-3])
    s = PrismSpace(p, t, [0.0, h], zero_bottom=True, zero_top=True)
    law = SheetIron([(q, MU0 * (kf * mur + 1.0 - kf) * q) for q in (0.0, 1e3, 2e3)], kf)
    iron = np.abs(p[1, t].mean(0)) < 0.5 * w
    coil = EdgeField(["c"], np.zeros((1, 2, s.E)), (np.abs(p[1]) < 5.5e-3).astype(float)[None, None])
    m = OmegaModel(s, [Linear(), law], iron.astype(int)[None], coil)
    q = m.solve({"c": 0.05}, tol=1e-9)
    e, still = SheetEddies(q, {1: sigma}), m.incremental(q, tol=1e-10)[0, 0]
    muz = MU0 / (kf / mur + 1.0 - kf)
    whole = muz * w * 2e-3 / h                                                                                              # flux of the iron without currents in it, 1 A
    for f in (0.0, 300.0, 3000.0):
        omega = 2.0 * math.pi * f
        r = e.at(f, tol=1e-10)
        k = np.sqrt(1j * omega * muz * kf * sigma) * 0.5 * w
        lost = whole * (np.tanh(k) / k - 1.0) if f else 0.0
        assert r["L"][0, 0] - still == pytest.approx(np.real(lost), abs=2e-4 * whole)
        assert r["R"][0, 0] == pytest.approx(-omega * np.imag(lost), abs=2e-4 * omega * whole)
        assert r["loss"].sum() == pytest.approx(0.5 * r["R"][0, 0], rel=1e-6)
    m.release()


# ── a whole machine, the public example card, on a coarse mesh ──────────────────────────────────────────

@pytest.fixture(scope="module")
def card():
    import pathlib
    import yaml
    from motor_ai_sim.material_context import set_request_materials
    from motor_ai_sim.passport_v1.snapshot import resolve_geometry
    d = pathlib.Path(__file__).resolve().parents[1] / "config" / "dies" / "CIANO14 30_10"
    die, cfg = (yaml.safe_load((d / n).read_text(encoding="utf-8")) for n in ("die.yaml", "L10.yaml"))
    # named here: the card has no list of its own, and the defaults of the process are not the same after other tests
    set_request_materials({"assignment": {"stator_core": "B15AHV950M", "rotor_core": "B15AHV950M", "magnet": "F52SH_120C", "shaft": "Aluminium_6061"}, "materials": {}})
    yield resolve_geometry(die, cfg)
    set_request_materials(None)


def test_a_typed_winding_is_the_one_that_is_wound(card, monkeypatch):
    """The text in the winding block of the configuration wins over the automatic layout, as in the 2-D solver; a text for another number of slots does not."""
    from motor_ai_sim import config
    from motor_ai_sim.simulation.static3d.motor_geometry import load_motor_section
    from motor_ai_sim.simulation.static3d.strip_coil import strip_coil_from_geo
    from motor_ai_sim.simulation.static3d.winding3d import winding_layout
    sec, now = load_motor_section(card), config.get_config()
    coil, lay = strip_coil_from_geo(sec.geo, None, stack_mm=sec.stack_mm), winding_layout(sec)
    auto, other = cs.strip_currents(sec, coil)[0], {"A": "A", "B": "C", "C": "B"}
    text = "|".join(other[p] if d > 0 else other[p].lower() for p, d in lay)
    for typed, swapped in ((text, True), (text + "|A|a", False)):
        monkeypatch.setattr(config, "get_config", lambda *_a, _t=typed, **_k: {**now, "winding": {**(now.get("winding") or {}), "layers": 1, "layout": _t}})
        got = cs.strip_currents(sec, coil)[0]
        assert all(np.array_equal(got[p], auto[other[p] if swapped else p]) for p in "ABC")
    assert not np.array_equal(auto["B"], auto["C"])


@pytest.fixture(scope="module")
def motor(card):
    from motor_ai_sim.simulation.static3d.wound_machine import WoundMachine
    m = WoundMachine.build(card, scale=2.0, box=3.0)
    yield m
    m.release()


def three(sol):
    return np.array([sol.linkage[p] for p in "ABC"])


def test_machine_mesh_holds_the_copper_and_nothing_twice(motor):
    r = motor.report
    assert r["copper_in_solid_mm3"] == 0.0 and abs(r["copper_mm3"] / r["copper_exact_mm3"] - 1.0) < 1e-3
    assert min(c["gap_mm"] for c in motor.clearances) > 0.0


def test_machine_flux_linkage_is_the_slope_of_the_co_energy(motor):
    """With saturated iron, magnets and current: the identity the torque will be computed from."""
    I = {"A": 40.0, "B": -20.0, "C": -20.0}
    at = motor.solve(I, tol=5e-4, max_newton=80)
    d = 1.0
    up, down = (motor.solve(dict(I, A=I["A"] + q), start=at, tol=5e-4, max_newton=80) for q in (d, -d))
    assert (up.co_energy - down.co_energy) / (2.0 * d) == pytest.approx(at.linkage["A"], rel=2e-4)
    M = motor.inductances(at=at)[1]
    assert np.abs(M - M.T).max() < 1e-12 * M.max()
    assert np.abs((three(up) - three(down)) / (2.0 * d) - M[:, 0]).max() < 0.02 * M[0, 0]
    # a linear solve is its own slope
    one = motor.solve({"A": 1.0}, magnets=False, linear_iron=True, tol=1e-6)
    assert motor.model.incremental(one)[0, 0] == pytest.approx(one.linkage["A"], rel=1e-5)


def test_machine_without_ends_is_the_same_section_and_the_ends_take_flux_away(motor):
    s, flat = motor.solve({}, tol=1e-3), motor.plane()
    q = flat.solve({}, tol=1e-4)
    flat.release()
    size = lambda v: math.sqrt(2.0 / 3.0 * float(((v - v.mean()) ** 2).sum()))
    keep = size(three(s)) / size(three(q))
    assert abs(three(s).sum()) < 0.02 * np.abs(three(s)).max()
    assert 0.85 < keep < 1.0


def test_cells_corners_and_points_show_one_field(motor):
    """What goes into a picture.  In saturated iron all three read the state of the solver, which lies on the curve; elsewhere the gradient."""
    flat, seen = motor.plane(), []
    flat.watch = lambda step, misfit: seen.append(misfit)
    s = flat.solve({"A": 40.0, "B": -20.0, "C": -20.0}, tol=1e-3)
    assert len(seen) == s.info["newton"] and seen[-1] <= 1e-3
    c, sp = flat.cells(s), flat.space
    centre, z = sp.p[:, sp.t].mean(1), np.full(sp.T, 0.5 * sp.z[-1])
    B, H, number = flat.fields_at(s, centre[0], centre[1], z)
    assert np.abs(B - c["B"]).max() < 1e-5 and np.abs(c["B_corner"].mean(2) - c["B"]).max() < 1e-5
    iron = np.isin(number, [motor.names[r.name] for r in motor.section.regions if r.kind == "iron"])
    near = centre[:, None] + 0.999999 * (sp.p[:, sp.t] - centre[:, None])
    for k in range(3):
        at = flat.fields_at(s, near[0, k], near[1, k], np.zeros(sp.T))[0]
        assert np.abs(at - c["B_corner"][:, :, k])[:, iron].max() < 1e-4
    # smooth between neighbours: the mean of |B| over the iron does not hang on how it is read, and nothing exceeds the steel
    assert 0.5 < np.linalg.norm(c["B"][:, iron], axis=0).mean() < np.linalg.norm(c["B"][:, iron], axis=0).max() < 3.2
    flat.watch = lambda step, misfit: (_ for _ in ()).throw(KeyboardInterrupt())                                          # a run can be stopped between two steps
    with pytest.raises(KeyboardInterrupt):
        flat.solve({"A": 40.0, "B": -20.0, "C": -20.0}, tol=1e-3)
    flat.release()


@pytest.mark.parametrize("columns,empty", [(2, ()), (3, ()), (2, ((1, 0),))], ids=["two in a row", "three in a row", "two in a row, one place empty"])
def test_strips_side_by_side_are_turns_in_series(card, columns, empty):
    """The same slot filled with rows of one wide strip and with rows of narrow ones.  Every strip carries the ampere of the coil, so the magnets' flux linkage
    grows with the number of strips and the inductance with its square, as in the 2-D solver, whose number of series turns is :func:`winding.turns_per_coil`."""
    from motor_ai_sim.simulation.static3d.motor_geometry import load_motor_section
    from motor_ai_sim.simulation.static3d.winding3d import build_winding_T
    from motor_ai_sim.simulation.static3d.wound_machine import WoundMachine
    from motor_ai_sim.winding import turns_per_coil, wire_omit_mask
    gap = 2.0 * card["wire_spacing_x"]
    narrow = dict(card, wire_split=columns, wire_width=(card["wire_width"] - (columns - 1) * gap) / columns, wire_omit=wire_omit_mask(empty))
    seen = []
    for geo in (card, narrow):
        section = load_motor_section(geo_override=dict(geo))
        m = WoundMachine.build(section.geo, section=section, scale=2.0, box=3.0, check_only=True)
        n = m.coil.turns
        assert n == turns_per_coil(section.geo) == int(card["num_wires_per_slot"]) * int(section.geo.get("wire_split") or 1) - (len(empty) if geo is narrow else 0)
        v = np.stack([m.drive[p] for p in "ABC"])
        assert np.abs(np.abs(v[v != 0.0]) - 1.0).max() < 1e-9 and np.count_nonzero(v) == section.num_slots // 2
        flat = m.plane()
        pm, one = flat.solve({}, tol=1e-3), flat.solve({"A": 1.0}, magnets=False, linear_iron=True, tol=1e-6)
        seen.append((n, three(pm), one.linkage["A"]))
        flat.release()
        # the older smeared winding counts the same ampere-turns (as sampled on its grid)
        smeared = build_winding_T(section, {"A": 1.0, "B": -0.5, "C": -0.5}).ampere_turns_per_slot
        assert max(abs(q) for q in smeared.values()) == pytest.approx(n, rel=5e-3)
    (n0, pm0, l0), (n1, pm1, l1) = seen
    size = lambda q: math.sqrt(2.0 / 3.0 * float(((q - q.mean()) ** 2).sum()))
    assert size(pm1) / size(pm0) == pytest.approx(n1 / n0, rel=0.01)
    assert l1 / l0 == pytest.approx((n1 / n0) ** 2, rel=0.02)


def test_wound_stator_alone(card, motor):
    """As it is measured on the bench before assembly: no magnets, three equal phases, and no iron opposite the teeth."""
    from motor_ai_sim.simulation.static3d.wound_machine import WoundMachine
    m = WoundMachine.build(card, sect=motor.sect, section=motor.section, sizes=motor.sizes, rotor=False)
    s = m.solve({})
    assert np.abs(three(s)).max() < 1e-12
    M = m.inductances(at=s)[1]
    d = np.diag(M)
    assert np.ptp(d) < 0.01 * d.mean()
    whole = np.diag(motor.inductances()[1])
    assert d.mean() < whole.mean()
    z = m.impedances([1000.0], s)[1000.0]                                                                              # a meter: the sheets hold a little back
    assert np.all(np.diag(z["L"]) < d) and np.all(np.diag(z["L"]) > 0.9 * d)
    assert np.abs(z["loss"].sum(1) / (0.5 * np.diag(z["R"])) - 1.0).max() < 0.01
    m.release()


# ── the area gate of the cross-section, up to 500 mm ─────────────────────────────────────────────────────────────────

#: the public 24-slot / 28-pole example (config/dies/100 mm . 24s-28p mid-torque), all lengths in mm
G100 = {"stator_diameter": 100.0, "slot_height": 9.0, "core_thickness": 3.3, "air_gap": 0.5, "tooth_width": 6.5,
        "tooth2_width": 2.4, "cut_width": 4.0, "insulation_thickness": 0.2, "wire_width": 3.2, "wire_height": 0.65,
        "wire_spacing_x": 0.1, "wire_spacing_y": 0.13, "slot_hs": 0.13, "magnet_height": 11.5, "rotor_house_height": 1.0,
        "shaft_height": 4.0, "magnet_fill_radius": 1.5, "magnet_up_gap": 1.3, "rotor_hole": 0.6, "magnet_down_height": 1.3,
        "rotor_fill_r": 0.3, "motor_length": 15.0}
C100 = {"num_seg": 4, "num_slots_per_segment": 6, "num_poles_per_segment": 7, "num_slots": 24, "num_poles": 28,
        "num_wires_per_slot": 10, "wire_split": 1, "wire_parallel": 1, "magnet_fill_down": 0.9, "magnet_fill_up": 0.5,
        "magnet_lamination": 0, "stator_fillet_r": 0.0, "stator_fillet_r1": 0.0}


@pytest.mark.parametrize("diameter,round_mm", [(30.0, 0.0), (500.0, 0.0), (500.0, 0.4)])
def test_every_region_keeps_its_area_up_to_500_mm(diameter, round_mm):
    """The last case: every corner of the 500 mm stator rounded with edges of a few thousandths of a millimetre, about the
    distance at which the boolean joins two points."""
    from dataclasses import replace
    from motor_ai_sim.simulation.static3d import motor_mesh as MM
    from motor_ai_sim.simulation.static3d.motor_geometry import load_motor_section
    f = diameter / 100.0
    section = load_motor_section({**{k: v * f for k, v in G100.items()}, **C100})
    if round_mm:
        section = replace(section, regions=[replace(r, polygon=r.polygon.buffer(-round_mm).buffer(round_mm, quad_segs=300))
                                            if r.name == "stator" else r for r in section.regions])
    sect = MM.build_section_mesh_2d(section, h_gap=0.8 * f, h_solid=2.5 * f)        # refuses a region that lost or gained area
    off = {r.name: abs(sect.region_area_mm2(r.name) - r.area_mm2) / r.area_mm2 for r in section.regions}
    worst = max(off, key=off.get)
    print("%.0f mm, corners %.1f: worst region %s %.2e of its area, %d triangles" % (diameter, round_mm, worst, off[worst], sect.n_tri))
    assert off[worst] < MM.REGION_AREA_TOL


def test_a_lost_face_is_refused_at_500_mm():
    from motor_ai_sim.simulation.static3d.motor_mesh import check_region_area
    stator, corner = 60000.0, 0.25 * (4.0 - math.pi) * 1.5 ** 2 * 25.0      # a 500 mm stator; one rounded corner of a 500 mm magnet
    check_region_area("stator", stator * (1.0 - 1.2e-5), stator)
    for lost in (corner, 2.5):
        with pytest.raises(RuntimeError, match="lost or duplicated"):
            check_region_area("stator", stator - lost, stator)
    with pytest.raises(RuntimeError, match="lost or duplicated"):
        check_region_area("magnet", 8.0 - 0.01, 8.0, edge_mm=4.0)
    check_region_area("rotor", 146.5 + 0.0048, 146.5, edge_mm=20.0)         # the end of a long edge, moved to the point beside it
    with pytest.raises(RuntimeError, match="lost or duplicated"):
        check_region_area("rotor", 146.5 + 0.0048, 146.5, edge_mm=2.0)
