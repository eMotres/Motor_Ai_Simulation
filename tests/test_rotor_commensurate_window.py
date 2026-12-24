"""Commensurate rotor-frame window (held-item fix of c582449, 2026-09-24).

No FEM: a synthetic stator-frame field with the machine's symmetries is
sampled in the rotor frame over the long window directly and compared with the
window ``rotor_window`` assembles from ONE electrical period — they must be the
same numbers, because equation (1) of the module is an identity.
"""
from fractions import Fraction
import math

import numpy as np
import pytest

from motor_ai_sim.simulation import losses
from motor_ai_sim.simulation.rotor_window import (
    assemble_history, commensurate_rotor_window, model_window_count,
    observed_period_electrical, partial_image_maps, pole_pair_image_maps, window_verdict)


@pytest.mark.parametrize("pp,ns,sign,m,q", [
    (7, 2, -1, 1, 7),     # 12s/14p half model (7 poles per sector)
    (5, 2, -1, 1, 5),     # 12s/10p half model
    (14, 4, -1, 1, 7),    # 24s/28p quarter model
    (7, 1, 1, 1, 7),      # full ring: one revolution
    (14, 1, 1, 1, 14),
    (4, 2, 1, 1, 2),      # 12s/8p half model, periodic sector
    (7, 2, -1, 7, 1),     # a 7-period capture is already commensurate
])
def test_window_count(pp, ns, sign, m, q):
    assert model_window_count(pp, ns, sign, m) == q


def _field(x, y, theta, pp):
    """Stator-frame B (x, y) at mechanical rotor angle theta.

    Radial field of odd spatial orders (anti-periodic over pi), time only via
    pp*theta (periodic in one electrical period): synchronous order pp, a
    backward order pp-2 and a slot-modulated order pp+12.
    """
    phi = np.arctan2(y, x)
    br = (np.cos(pp * phi - pp * theta)
          + 0.3 * np.cos((pp - 2) * phi + pp * theta + 0.4)
          + 0.2 * np.cos((pp + 12) * phi - pp * theta - 1.1))
    return br * np.cos(phi), br * np.sin(phi)


def _rotor_points(pp, ns):
    base = np.array([0.013, 0.071, 0.101]) * (math.pi / pp)
    radii = (0.010, 0.013)
    ang = np.concatenate([base + i * math.pi / pp
                          for i in range(2 * pp // ns)])
    pts = np.array([[r * math.cos(a), r * math.sin(a)]
                    for r in radii for a in ang]).T
    return pts


def _rotor_history(pts, thetas, pp):
    X, Y = [], []
    for th in thetas:
        c, s = math.cos(th), math.sin(th)
        xs = c * pts[0] - s * pts[1]; ys = s * pts[0] + c * pts[1]
        fx, fy = _field(xs, ys, th, pp)
        # back to rotor coordinates
        X.append(c * fx + s * fy); Y.append(-s * fx + c * fy)
    return np.array(X), np.array(Y)


@pytest.mark.parametrize("pp,ns,sign", [(7, 2, -1), (5, 2, -1), (7, 1, 1)])
def test_assembled_window_equals_the_long_solve(pp, ns, sign):
    pts = _rotor_points(pp, ns)
    n = 24
    step = 2 * math.pi / pp / n
    q = model_window_count(pp, ns, sign, 1)
    long_th = np.arange(q * n) * step
    Xl, Yl = _rotor_history(pts, long_th, pp)
    X1, Y1 = Xl[:n], Yl[:n]
    idx = np.arange(pts.shape[1])
    maps, info = pole_pair_image_maps(pts, idx, np.full(idx.size, 1e-8),
                                      ns, sign, n * step, q)
    assert maps is not None, info
    Xq, Yq = assemble_history(X1, Y1, maps)
    np.testing.assert_allclose(Xq, Xl, atol=1e-12)
    np.testing.assert_allclose(Yq, Yl, atol=1e-12)
    # ...and the window CLOSES: one more window maps every element onto itself.
    Xn, Yn = _rotor_history(pts, np.arange(q * n, q * n + n) * step, pp)
    np.testing.assert_allclose(Xn, X1, atol=1e-12)
    np.testing.assert_allclose(Yn, Y1, atol=1e-12)


def test_one_period_is_open_and_the_commensurate_window_converges():
    """The open window's raw loss grows with Nyquist; the closed one does not."""
    pp, ns, sign = 7, 2, -1
    pts = _rotor_points(pp, ns)

    class Surface:
        n_points = 3
        f = np.array([100.0, 1000.0])

        def w_per_m3(self, a, f, exc=None, w=None):     # classical-like: A²f²
            return np.asarray(a) ** 2 * (f / 1000.0) ** 2

    def losses_at(n):
        step = 2 * math.pi / pp / n
        X, Y = _rotor_history(pts, np.arange(n) * step, pp)
        r = commensurate_rotor_window(
            list(X), list(Y), pts, np.arange(pts.shape[1]),
            np.full(pts.shape[1], 1e-8), pole_pairs=pp, n_sectors=ns,
            bc_sign=sign, theta_rad=np.arange(n) * step, window_periods=1.0)
        assert r["closed"] and r["q"] == 7
        closed = losses.surface_loss_density(
            r["X"], r["Y"], Surface(), 1.0, 1000.0, r["window_periods_total"],
            legacy_comparator=False).sum()
        opened = losses.surface_loss_density(
            X, Y, Surface(), 1.0, 1000.0, 1.0, legacy_comparator=False).sum()
        return closed, opened, r

    c12, o12, r12 = losses_at(24)
    c72, o72, _ = losses_at(72)
    c144, o144, _ = losses_at(144)
    assert abs(c72 / c144 - 1.0) < 1e-9 and abs(c12 / c144 - 1.0) < 1e-9
    assert o144 > 1.5 * c144            # the open window over-reads, growing
    assert o144 > o72 > o12 * 0.999
    # rotor-frame content: orders pp-2 backward and pp+12 → 12/7 f_e only
    assert Fraction(r12["observed_period_electrical"]) == Fraction(7, 12)


def test_non_periodic_mesh_keeps_the_open_window_and_says_why():
    pp, ns, sign = 7, 2, -1
    pts = _rotor_points(pp, ns)
    pts[:, 3] *= 1.001                     # one element off its image
    n = 12
    step = 2 * math.pi / pp / n
    X, Y = _rotor_history(pts, np.arange(n) * step, pp)
    r = commensurate_rotor_window(
        list(X), list(Y), pts, np.arange(pts.shape[1]),
        np.full(pts.shape[1], 1e-8), pole_pairs=pp, n_sectors=ns,
        bc_sign=sign, theta_rad=np.arange(n) * step, window_periods=1.0)
    assert not r["closed"]
    assert "not pole-pair periodic" in r["reason"]


def _loss(X, Y, periods, closed):
    """Per-element classical-like loss and the terms of a formula-only steel."""
    class Steel:
        name, stacking_factor = "test", 1.0
    n, dt = X.shape[0], periods / 1000.0 / X.shape[0]
    terms = {}
    ser, rest = losses.iron_loss_series(
        X, Y, np.arange(X.shape[1]), np.ones(X.shape[1]), Steel(), 1.0, 1000.0, n,
        losses.window_derivative(dt, closed), lambda m: (0.0, 1e-3, 0.0),
        terms=terms, n_periods=periods, closed_window=closed)
    return float(np.mean(ser)) + rest, terms


def test_a_few_elements_without_an_image_leave_the_window_closed_for_the_others():
    """One element off its image: its orbit is billed apart, all others exactly as in the long solve."""
    pp, ns, sign, n = 7, 2, -1, 24
    pts = _rotor_points(pp, ns)
    pts[:, 3] *= 1.001
    step = 2 * math.pi / pp / n
    Xl, Yl = _rotor_history(pts, np.arange(7 * n) * step, pp)
    areas = np.ones(pts.shape[1])
    orbit = np.arange(3, pts.shape[1] // 2, 3)          # the same place in every pole, at this radius
    orbit = np.union1d(orbit, [0])
    areas[orbit] = 1e-4                                  # surface slivers: far below the area limit
    kw = dict(pole_pairs=pp, n_sectors=ns, bc_sign=sign,
              theta_rad=np.arange(n) * step, window_periods=1.0)
    r = commensurate_rotor_window(list(Xl[:n]), list(Yl[:n]), pts,
                                  np.arange(pts.shape[1]), areas, **kw)
    assert r["closed"] and r["method"] == "pole_pair_image_mapping_partial"
    few = r["unmatched_mask"]
    np.testing.assert_array_equal(np.flatnonzero(few), orbit)
    np.testing.assert_allclose(r["X"], Xl[:, ~few], atol=1e-9)
    np.testing.assert_allclose(r["Y"], Yl[:, ~few], atol=1e-9)
    v = window_verdict(dict(r, unmatched_loss_pct=1.5))
    assert v == {"state": "partial", "reason": r["reason"], "unmatched_elements": 7,
                 "unmatched_area_pct": r["unmatched_area_pct"], "unmatched_loss_pct": 1.5}
    # the same mesh with the elements at their full size: a sixth of the iron, the whole rotor stays open
    r = commensurate_rotor_window(list(Xl[:n]), list(Yl[:n]), pts,
                                  np.arange(pts.shape[1]), np.ones(pts.shape[1]), **kw)
    assert not r["closed"] and "unmatched_mask" not in r
    assert r["unmatched_elements"] == 7
    assert r["unmatched_area_pct"] == pytest.approx(100.0 / 6.0, abs=1e-3)
    assert window_verdict(r)["state"] == "open"


def test_a_periodic_mesh_is_untouched_by_the_partial_path(monkeypatch):
    import motor_ai_sim.simulation.rotor_window as rw
    monkeypatch.setattr(rw, "partial_image_maps", lambda *a, **k: pytest.fail("not for a periodic mesh"))
    pp, n = 7, 12
    pts = _rotor_points(pp, 2)
    step = 2 * math.pi / pp / n
    X, Y = _rotor_history(pts, np.arange(n) * step, pp)
    r = rw.commensurate_rotor_window(
        list(X), list(Y), pts, np.arange(pts.shape[1]), np.ones(pts.shape[1]),
        pole_pairs=pp, n_sectors=2, bc_sign=-1, theta_rad=np.arange(n) * step, window_periods=1.0)
    assert r["method"] == "pole_pair_image_mapping" and "unmatched_elements" not in r
    maps, _ = pole_pair_image_maps(pts, np.arange(pts.shape[1]), np.ones(pts.shape[1]), 2, -1, n * step, 7)
    assert np.array_equal(r["X"], assemble_history(X, Y, maps)[0])
    assert window_verdict(r) == {"state": "closed"}
    # ... and on that mesh the partial search finds the very same maps
    matched, same = partial_image_maps(pts, np.arange(pts.shape[1]), np.ones(pts.shape[1]), 2, -1, n * step, 7)
    assert matched.all()
    for a, b in zip(maps, same):
        assert all(np.array_equal(u, v) for u, v in zip(a, b))


def test_a_run_without_rotor_iron_claims_nothing():
    assert window_verdict(None) is None
    assert window_verdict({"closed": False, "no_rotor_iron": True}) is None


def test_the_two_parts_of_one_half_add_up():
    a = {"hysteresis_W": 1.0, "eddy_W": 2.0, "excess_W": 1.0, "surface_W": 4.0, "bertotti_W": 3.0,
         "envelope_out_frac": 0.1, "window_closed": True, "billed": "table", "surface_detrended_candidate_W": None}
    losses.add_iron_terms(a, {"hysteresis_W": 0.5, "eddy_W": 0.25, "excess_W": 0.25, "surface_W": 1.0, "bertotti_W": 0.5,
                              "envelope_out_frac": 0.6, "window_closed": False, "billed": "formula",
                              "surface_detrended_candidate_W": 0.7})
    assert [a[k] for k in ("hysteresis_W", "eddy_W", "excess_W", "surface_W", "bertotti_W")] == [1.5, 2.25, 1.25, 5.0, 3.5]
    assert a["envelope_out_frac"] == pytest.approx(0.2)
    assert a["window_closed"] is True and a["billed"] == "table" and a["surface_detrended_candidate_W"] is None


def test_the_elements_read_apart_keep_the_open_windows_over_read_only():
    """Closed for the many + open for the few lies between the long solve and the open window."""
    pp, n = 7, 48
    pts = _rotor_points(pp, 2)
    pts[:, 3] *= 1.001
    step = 2 * math.pi / pp / n
    Xl, Yl = _rotor_history(pts, np.arange(7 * n) * step, pp)
    matched, maps = partial_image_maps(pts, np.arange(pts.shape[1]), np.ones(pts.shape[1]), 2, -1, n * step, 7)
    Xq, Yq = assemble_history(Xl[:n, matched], Yl[:n, matched], maps)
    long_, _ = _loss(Xl, Yl, 7.0, True)
    many, _ = _loss(Xq, Yq, 7.0, True)
    exact, _ = _loss(Xl[:, matched], Yl[:, matched], 7.0, True)
    few, _ = _loss(Xl[:n, ~matched], Yl[:n, ~matched], 1.0, False)
    whole_open, _ = _loss(Xl[:n], Yl[:n], 1.0, False)
    assert many == pytest.approx(exact, rel=1e-9)
    assert abs(many + few - long_) < abs(whole_open - long_)


def test_misaligned_or_partial_windows_are_refused():
    pp = 7
    pts = _rotor_points(pp, 2)
    X, Y = _rotor_history(pts, np.arange(12) * 0.01, pp)
    kw = dict(pole_pairs=pp, n_sectors=2, bc_sign=-1)
    r = commensurate_rotor_window(list(X), list(Y), pts,
                                  np.arange(pts.shape[1]),
                                  np.ones(pts.shape[1]), theta_rad=np.arange(12) * 0.01,
                                  window_periods=1.0, **kw)
    assert not r["closed"] and "span" in r["reason"]
    r = commensurate_rotor_window(list(X), list(Y), pts,
                                  np.arange(pts.shape[1]),
                                  np.ones(pts.shape[1]),
                                  theta_rad=np.arange(12) * 0.01,
                                  window_periods=1.5, **kw)
    assert not r["closed"] and "whole number" in r["reason"]


def _potential(x, y, theta, pp):
    """Stator-frame scalar A_z with the same symmetries as ``_field``."""
    phi = np.arctan2(y, x)
    r = np.hypot(x, y)
    return r * (np.cos(pp * phi - pp * theta)
                + 0.3 * np.cos((pp - 2) * phi + pp * theta + 0.4)
                + 0.2 * np.cos((pp + 12) * phi - pp * theta - 1.1))


def _rotor_potential(pts, thetas, pp):
    out = []
    for th in thetas:
        c, s = math.cos(th), math.sin(th)
        out.append(_potential(c * pts[0] - s * pts[1], s * pts[0] + c * pts[1],
                              th, pp))
    return np.array(out)


@pytest.mark.parametrize("pp,ns,sign", [(7, 2, -1), (5, 2, -1), (7, 1, 1)])
def test_potential_window_equals_the_long_solve(pp, ns, sign):
    """The nodal-A window (honest magnet/shaft eddy, no-filter 2026-09-24):
    a scalar under rotation, with the boundary sign; NODES on both sector
    boundaries (the same line seen twice) are allowed to share an image."""
    from motor_ai_sim.simulation.rotor_window import (
        commensurate_rotor_potential_window)
    pts = _rotor_points(pp, ns)
    if ns > 1:     # a pole-pitch node ring INCLUDING both boundaries 0, 2π/ns
        aj = np.arange(0, 2 * pp // ns + 1) * math.pi / pp
        pts = np.hstack([pts, 0.012 * np.vstack([np.cos(aj), np.sin(aj)])])
    n = 24
    step = 2 * math.pi / pp / n
    q = model_window_count(pp, ns, sign, 1)
    Al = _rotor_potential(pts, np.arange(q * n) * step, pp)
    r = commensurate_rotor_potential_window(
        Al[:n], pts, 1e-4, pole_pairs=pp, n_sectors=ns, bc_sign=sign,
        theta_rad=np.arange(n) * step, window_periods=1.0)
    assert r["closed"] and r["q"] == q, r
    np.testing.assert_allclose(r["A"], Al, atol=1e-12)


def test_potential_window_refuses_a_non_periodic_node_set():
    from motor_ai_sim.simulation.rotor_window import (
        commensurate_rotor_potential_window)
    pp = 7
    pts = _rotor_points(pp, 2)
    pts[:, 2] *= 1.001
    n = 12
    step = 2 * math.pi / pp / n
    A = _rotor_potential(pts, np.arange(n) * step, pp)
    r = commensurate_rotor_potential_window(
        A, pts, 1e-4, pole_pairs=pp, n_sectors=2, bc_sign=-1,
        theta_rad=np.arange(n) * step, window_periods=1.0)
    assert not r["closed"] and "not pole-pair periodic" in r["reason"]


def test_observed_period_of_a_pure_fundamental():
    t = np.arange(35) / 35.0 * 7.0                  # 7 periods, 5 per period
    X = np.cos(2 * np.pi * t)[:, None]
    assert observed_period_electrical(X, np.zeros_like(X), 7) == Fraction(1)
