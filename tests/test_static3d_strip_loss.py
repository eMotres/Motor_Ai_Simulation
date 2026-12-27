# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""Alternating current in piles of bars against closed forms, and the end turns of a machine."""
import math
from dataclasses import replace

import numpy as np
import pytest

from motor_ai_sim.simulation.static3d.omega import MU0
from motor_ai_sim.simulation.static3d.strip_loss import Pile, StripLoss

from test_static3d_rotation import card, machine, work                                                          # noqa: F401 (fixtures)

RHO = 2.4e-8


def _disc(radius, rings):
    """Cells of a round wire: rings cut into nearly square pieces."""
    r = np.linspace(0.0, radius, rings + 1)
    out, ar = [], []
    for a, b in zip(r[:-1], r[1:]):
        n = max(int(round(2.0 * math.pi * 0.5 * (a + b) / (b - a))), 4)
        t = 2.0 * math.pi * (np.arange(n) + 0.5) / n
        m = 2.0 / 3.0 * (b ** 3 - a ** 3) / (b * b - a * a)
        out.append(np.stack([m * np.cos(t), m * np.sin(t)]))
        ar.append(np.full(n, math.pi * (b * b - a * a) / n))
    return np.hstack(out), np.concatenate(ar)


@pytest.mark.parametrize("ratio", [0.5, 1.5, 3.0])
def test_round_wire_in_a_field_across_it(ratio):
    """``P = 2 pi H0^2 rho x (ber x ber' x + bei x bei' x) ...``: the loss of a round wire in an alternating field across it, by Bessel functions."""
    from scipy.special import jv
    a = 1e-3
    delta = a / ratio
    w = 2.0 * RHO / (MU0 * delta ** 2)
    xy, ar = _disc(a, 16)
    B0 = 0.01
    got = Pile(xy, ar, np.zeros(ar.size, int), RHO).loss((-B0 * xy[0])[:, None].astype(complex), w)[0]               # B along y: dA/dx = -B
    k = (1.0 - 1.0j) / delta
    # inside: A = -2 B0 J1(k r) / (k J0(k a)) cos(t); J = -j w A / rho
    r = (np.arange(4000) + 0.5) / 4000 * a
    J = w / RHO * np.abs(2.0 * B0 * jv(1, k * r) / (k * jv(0, k * a)))
    want = 0.5 * RHO * math.pi * float((J ** 2 * r).sum() * a / 4000)
    assert got == pytest.approx(want, rel=0.02)


def test_round_wire_with_its_own_current():
    """The rise of the resistance by the skin effect: the field of the even current is what drives it."""
    from scipy.special import jv
    a = 1e-3
    delta = a / 2.0
    w = 2.0 * RHO / (MU0 * delta ** 2)
    xy, ar = _disc(a, 16)
    r = np.hypot(*xy)
    got = Pile(xy, ar, np.zeros(ar.size, int), RHO).loss((-MU0 / (4.0 * math.pi) * (r / a) ** 2)[:, None].astype(complex), w)[0]      # 1 A, even
    k = (1.0 - 1.0j) / delta
    Rdc = RHO / (math.pi * a * a)
    Rac = (RHO * k / (2.0 * math.pi * a) * jv(0, k * a) / jv(1, k * a)).real
    assert got / (0.5 * Rdc) == pytest.approx(Rac / Rdc - 1.0, rel=0.02)


def test_a_thin_strip_and_a_pile():
    """Slow: ``sigma w^2 B^2 b^3 h / 24``.  Fast: less than that, and strips in a pile shield each other."""
    b, h, n, B = 6e-3, 0.5e-3, 24, 0.02
    x = (np.arange(n) + 0.5) / n * b
    one = np.stack([x, 0.0 * x])
    ar = np.full(n, b / n * h)
    slow = 2.0 * math.pi * 5.0
    p = Pile(one, ar, np.zeros(n, int), RHO)
    A = lambda q: (-B * q[0])[:, None].astype(complex)
    law = lambda w: w * w * B * B * b ** 3 * h / (24.0 * RHO)
    assert p.loss(A(one), slow)[0] == pytest.approx(law(slow), rel=3e-3)
    fast = 2.0 * math.pi * 1000.0
    alone = p.loss(A(one), fast)[0]
    pile = np.concatenate([one + np.array([[0.0], [0.6e-3 * k]]) for k in range(8)], 1)
    q = Pile(pile, np.tile(ar, 8), np.repeat(np.arange(8), n), RHO)
    together = q.loss(A(pile), fast)[0]
    assert alone < law(fast) and together < 8.0 * alone
    assert q.loss(A(pile), slow)[0] == pytest.approx(8.0 * law(slow), rel=5e-3)


@pytest.mark.parametrize("wires", [None, (6, 10, 0.42), (2, 3, 0.42)])
def test_an_even_field_across_the_end_turns_costs_what_the_closed_form_says(machine, wires, monkeypatch):
    """``sigma w^2 / 24 (B1^2 b^3 h + B2^2 b h^3)`` a metre of strip while the currents are weak, with flat strips and with many round wires alike; and the full
    matrix of a coil of many wires stays one that can be solved."""
    from types import SimpleNamespace
    from motor_ai_sim.simulation.static3d.strip_loss import MOST
    c = machine.coil
    if wires:
        across, layers, d = wires
        c = replace(c, strip_w=d, strip_h=d, columns=across, column_pitch=1.1 * d, omit=frozenset(), layer_top=tuple(c.layer_top[0] - 1.1 * d * k for k in range(layers)))
    q = StripLoss(SimpleNamespace(coil=c, section=machine.section), RHO)
    assert c.turns * 4 <= q.pile.n <= MOST
    n, B1, B2, f = 48, 0.03, 0.02, 1.0
    wave = np.cos(2.0 * math.pi * np.arange(n) / n)[:, None, None, None] * np.ones(q._shape)
    thick = q._v.size > 1                                                                   # one row of cells: thin against its width, the second part is not looked at
    monkeypatch.setattr(q, "history", lambda: (B1 * wave, B2 * wave))
    b, h, w = 1e-3 * c.strip_w, 1e-3 * c.strip_h, 2.0 * math.pi * f
    metre = w * w / (24.0 * RHO) * (B1 ** 2 * b ** 3 * h + (B2 ** 2 * b * h ** 3 if thick else 0.0))
    assert q.loss(f)["loss"] == pytest.approx(metre * c.turns * 2 * q.coils * q.length.sum(), rel=1e-4)


def test_end_turns_of_a_machine(work):
    m = work.machine
    q = StripLoss(m, RHO)
    n = work.steps // 6
    for j in range(n):
        q.see(work.at(j, work.currents(j, 60.0, 0.0))["sol"])
    up, out = q.history()
    # the images fit: the field of the machine two positions further is the one of the next sixth, at the coil that has moved there
    s = work.at(n, work.currents(n, 60.0, 0.0))["sol"]
    B = StripLoss.sample(s, *(v[:1] for v in q.points))[:, 0]
    _x, _y, turn, sign = q._images[0]
    b = B * sign
    want = (np.sin(turn) * b[0] + np.cos(turn) * b[1]).reshape(q._shape)
    assert np.abs(up[n] - want).max() < 0.08 * np.abs(up).max()
    lo, hi = q.loss(200.0), q.loss(400.0)
    assert 0.0 < lo["loss"] <= lo["without_reaction"] * 1.001 and 3.0 < hi["loss"] / lo["loss"] < 4.001
    assert q.length.sum() == pytest.approx(1e-3 * (0.5 * m.coil.turn_length() - 2.0 * m.coil.stack_half), rel=0.01)
    r = work.period(60.0 / math.sqrt(2.0), 0.0, rpm=400.0 * 60.0 / m.section.pole_pairs, strip_resistivity=RHO)["strips"]
    assert r["loss"] == pytest.approx(hi["loss"], rel=0.02) and r["plain"] > 0.0
