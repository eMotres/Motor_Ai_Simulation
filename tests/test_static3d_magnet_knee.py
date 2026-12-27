# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""The knee of a magnet as a law of the material: where the field rests on it, the rule of the 2-D solver has nothing more to take."""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from motor_ai_sim.simulation.demag import MagnetDemag
from motor_ai_sim.simulation.static3d.magnets import curve_of
from motor_ai_sim.simulation.static3d.omega import MU0, FadingMagnet

BR, AXIS = 1.2, np.array([0.6, -0.8])
H = np.array([-467e3, -453e3, -447e3, -440e3, -300e3, -200e3, -100e3, 0.0])
LEFT = np.array([0.0, 0.03, 0.75, 1.0, 1.0, 1.0, 1.0, 1.0])


def magnet(mu_r=1.05, slope=1.05):
    """What the solver knows of a magnet, and what the 2-D rule makes of it; ``slope`` = that of the curve above its knee, ``mu_r`` = that of the card."""
    M = BR / MU0
    card = SimpleNamespace(Mx=M * AXIS[0], My=M * AXIS[1], mu_r=mu_r, bh_curve=[(h, slope * MU0 * h + BR * f) for h, f in zip(H, LEFT)])
    return card, MagnetDemag({0: np.arange(1)}, {0: card}, None, np.ones(1)).mags[0]


def law_of(d, n, left=1.0):
    return FadingMagnet(MU0 * d["mu_r"], d["Br0"], curve_of(d), np.repeat(AXIS[:, None], n, 1), np.full((1, 1, 1, n), left))


def along(v):
    return np.stack([v * AXIS[0], v * AXIS[1], 0.0 * v])[:, None, None, None]


@pytest.mark.parametrize("mu_r", [1.05, 1.04, 1.06])
def test_a_load_line_meets_the_law_where_the_rule_of_the_2d_solver_rests(mu_r):
    """``B = -P mu0 H + Be`` with a field from outside against the magnet: the rule walks down to the same remanence in up to thousands of rounds.  Also where the
    slope of the card is not that of its curve."""
    card, d = magnet(mu_r)
    P, Be = (q.ravel() for q in np.meshgrid([0.1, 0.4, 1.0, 3.0, 10.0], BR * np.array([0.0, -0.2, -0.4, -0.6, -0.8])))
    n, mu = P.size, MU0 * mu_r
    law = law_of(d, n)
    lo, hi = np.full(n, -1e7), np.zeros(n)
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        above = law.along(law.linearise(along(mid), tangent=False)[1])[0, 0, 0] + P * MU0 * mid > Be
        lo, hi = np.where(above, lo, mid), np.where(above, mid, hi)
    left = law.taken(along(hi))[0, 0, 0]
    assert (left > 0.999).any() and (left < 0.9).any()
    f = np.ones(n)
    rule = MagnetDemag({0: np.arange(n)}, {0: card}, None, f)
    for _ in range(20000):
        before = f.copy()
        B = mu * (Be - BR * f) / (mu + P * MU0) + BR * f
        rule.update(B * AXIS[0], B * AXIS[1])
        if np.abs(before - f).max() < 1e-12:
            break
    on = left > 0.3                                                                                     # further down the two slopes drive the rule into a run, or stop it early
    assert np.abs(left - f)[on].max() < 5e-3 and (left[on] < 0.9).sum() > 1 and f[~on].max(initial=0.0) < 0.35, (left.tolist(), f.tolist())
    rest = left.copy()                                                                                  # and what the law leaves is a rest of the rule
    MagnetDemag({0: np.arange(n)}, {0: card}, None, rest).update(*(law.linearise(along(hi), tangent=False)[1][:2, 0, 0, 0]))
    assert (left - rest)[on].max() < 5e-3


def test_the_law_its_inverse_its_slope_and_its_energies_belong_together():
    d = magnet()[1]
    rng, n = np.random.default_rng(3), 4000
    law = law_of(d, n)
    law.start(rng.uniform(0.0, 1.0, (1, 1, 1, n)))
    h = np.stack([rng.uniform(-6e5, 2e5, n) * a for a in AXIS] + [rng.uniform(-1e5, 1e5, n)])[:, None, None, None] + rng.normal(0.0, 5e4, (3, 1, 1, 1, n))
    _h, b, D = law.linearise(h)
    assert np.abs(law.settle(h, b) - h).max() < 1e-6 * np.abs(h).max()
    assert np.abs(law.mismatch(h, b)).max() < 1e-6 * 0.5 * BR * 4e5 and law.mismatch(h, np.roll(b, 1, -1)).min() > 0.0
    e = rng.normal(size=h.shape)
    step = 0.5 * (law.linearise(h + e, tangent=False)[1] - law.linearise(h - e, tangent=False)[1])
    want = np.einsum("ij...,j...->i...", D, e)
    assert (np.abs(step - want).max(0) < 1e-6 * np.abs(want).max(0) + 1e-13).mean() > 0.995             # but for the few that stand on a corner
    left = law.taken(h)
    assert (left <= law.left).all() and (left >= 0.0).all()
    again = law.co_energy(h, left)                                                                      # on the recoil line it now stands on it has the same B
    law.start(left)
    assert np.abs(law.linearise(h, tangent=False)[1] - b).max() < 1e-9 and np.isfinite(again).all()


def test_a_magnet_that_is_helped_stays_on_its_line_beyond_the_end_of_the_curve():
    """A curve whose last point is one rounding below the full remanence: the points with more flux than that were held at ``H`` = 0 and the field never closed."""
    mu = 1.1 * MU0
    law = FadingMagnet(mu, 0.3, (H, np.r_[LEFT[:-1], 1.0] * (1.0 - 1e-16)), np.repeat(AXIS[:, None], 3, 1), np.ones((1, 1, 1, 3)))
    law.F[-1] = np.nextafter(1.0, 0.0)
    law.start(np.ones((1, 1, 1, 3)))
    h = along(np.array([-1e3, 5e4, 2e5]))
    assert np.abs(law.settle(h, law.linearise(h, tangent=False)[1]) - h).max() < 1e-3


def test_a_curve_always_rises():
    """A card whose slope is far from that of its own curve folds the curve back on itself, seen from the solved field; what falls is refused."""
    for mu_r in (0.9, 1.10, 1.30):
        h, f = curve_of(magnet(mu_r)[1])
        assert (np.diff(h) > 0.0).all() and (np.diff(f) >= 0.0).all() and h.size >= H.size
        assert (np.diff(f) / np.diff(h)).max() < 2.001 * (np.diff(LEFT) / np.diff(H)).max()
    with pytest.raises(ValueError, match="rise"):
        FadingMagnet(MU0, 1.0, ([-2.0, -1.0, 0.0], [0.0, 1.0, 0.9]), np.zeros((2, 1)), np.ones((1, 1, 1, 1)))
