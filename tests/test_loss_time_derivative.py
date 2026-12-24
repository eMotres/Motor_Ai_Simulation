"""dB/dt of a closed window, harmonic by harmonic (losses.periodic_derivative, 2026-12-24).

A central difference reads harmonic m of an N-step window sin(x)/x too low, x = 2 pi m / N, and its loss by the square of
that: the classical iron loss of the tooth ripple and the AC loss of the wire came out 10 to 60 % low per harmonic at the
48 steps the optimiser uses, so the same point read a different loss at 48, 96 and 240 steps."""
from __future__ import annotations

import math
from types import SimpleNamespace

import numpy as np
import pytest

from motor_ai_sim.simulation import losses as L

F = 933.0
ORDERS = {1: (1.4, 0.2), 3: (0.22, 1.0), 5: (0.11, -0.4), 7: (0.06, 2.0), 12: (0.05, 0.3)}


def _b(n, k=0.0):
    t = np.arange(n) / n
    return sum(a * np.cos(2 * math.pi * m * t + ph + k) for m, (a, ph) in ORDERS.items())[:, None]


def _exact():
    return sum((2 * math.pi * F * m * a) ** 2 / 2 for m, (a, _) in ORDERS.items())


@pytest.mark.parametrize("n", [25, 40, 48, 96, 240])
def test_the_mean_square_is_the_sum_over_the_harmonics_at_any_step_count(n):
    d = L.periodic_derivative(1.0 / F / n)(_b(n))
    assert float(np.mean(d ** 2)) == pytest.approx(_exact(), rel=1e-9)
    old = L.central_difference(1.0 / F / n)(_b(n))
    sinc = {m: math.sin(2 * math.pi * m / n) / (2 * math.pi * m / n) for m in ORDERS}
    want = sum((2 * math.pi * F * m * a * sinc[m]) ** 2 / 2 for m, (a, _) in ORDERS.items())
    assert float(np.mean(old ** 2)) == pytest.approx(want, rel=1e-9) and want < 0.995 * _exact()      # what it read before


def test_an_open_window_keeps_the_difference_and_short_ones_have_none():
    dt = 1e-5
    x = np.random.default_rng(1).normal(size=(24, 3))
    assert np.array_equal(L.window_derivative(dt, False)(x), L.central_difference(dt)(x))
    assert np.array_equal(L.window_derivative(dt, True)(x), L.periodic_derivative(dt)(x))
    assert not L.periodic_derivative(dt)(np.ones((2, 3))).any() and not L.periodic_derivative(dt)(np.ones((24, 3))).any()
    alternating = np.where(np.arange(24) % 2, 1.0, -1.0)[:, None]          # order N/2: no derivative at its own samples
    assert np.allclose(L.periodic_derivative(dt)(alternating), 0.0)


def test_the_iron_loss_of_a_steel_without_a_table_does_not_depend_on_the_steps():
    steel = SimpleNamespace(name="no table", stacking_factor=0.95)

    def loss(n):
        terms = {}
        series, rest = L.iron_loss_series(_b(n), _b(n, 0.7), np.array([0]), np.array([1e-4]), steel, 0.05, F, n,
                                          L.window_derivative(1.0 / F / n, True), lambda m: (120.0, 0.08, 3.0), terms=terms,
                                          closed_window=True)
        assert terms["model"] == "bertotti" and terms["eddy_W"] == pytest.approx(float(np.mean(series)))
        return terms["eddy_W"]
    want = 2 * _exact() * 0.08 / L.TWO_PI_SQ * 1e-4 * 0.05 / 0.95
    for n in (40, 48, 96, 240):
        assert loss(n) == pytest.approx(want, rel=1e-9)
