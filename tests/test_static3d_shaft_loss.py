# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""Currents in the shaft: a round bar against Bessel functions, a short one against the solver of the magnets, and what every point of a shaft meets over the
whole time from one sixth of a period."""
import math
from dataclasses import replace

import numpy as np
import pytest

from motor_ai_sim.simulation.static3d.magnets import BlockCurrents, MagnetLoss
from motor_ai_sim.simulation.static3d.omega import MU0, Linear, OmegaModel
from motor_ai_sim.simulation.static3d.operation import Operation
from motor_ai_sim.simulation.static3d.prism import PlaneSpace, PrismSpace
from motor_ai_sim.simulation.static3d.shaft_loss import Shaft, ShaftCurrents, ShaftLoss
from motor_ai_sim.simulation.static3d.sheet_loss import sixth_turn

from test_static3d_rotation import STEPS, card, machine, work                                                   # noqa: F401 (fixtures)

A, SIGMA = 10e-3, 2.5e7


def _round(n, inside, outside):
    """Rings of ``n`` points round the axis at the radii ``inside`` (the last one the surface of the bar) and ``outside``; the bar has the area of the circle."""
    turn, r = 2.0 * math.pi / n, np.r_[inside, outside] * math.sqrt(2.0 * math.pi / n / math.sin(2.0 * math.pi / n))
    p = np.concatenate([np.zeros((2, 1))] + [q * np.stack([np.cos(turn * (np.arange(n) + 0.5 * (k % 2))), np.sin(turn * (np.arange(n) + 0.5 * (k % 2)))]) for k, q in enumerate(r)], 1)
    at = lambda k, i: 1 + n * k + np.asarray(i) % n                                            # noqa: E731
    i = np.arange(n)
    t = [np.stack([0 * i, at(0, i), at(0, i + 1)])]
    for k in range(len(r) - 1):
        odd = k % 2                                                                            # the next ring stands half a step on, or back
        t += [np.stack([at(k, i), at(k + 1, i + odd), at(k, i + 1)]), np.stack([at(k + 1, i), at(k + 1, i + 1), at(k, i + 1 - odd)])]
    t = np.concatenate(t, 1)
    x, y = p[:, t]
    turned = (x[1] - x[0]) * (y[2] - y[0]) - (x[2] - x[0]) * (y[1] - y[0]) < 0.0
    t[1:, turned] = t[:0:-1, turned]
    return p, t, np.arange(t.shape[1]) < n * (2 * len(inside) - 1)


def _bar(levels=None, top=(), mu_r=1.0, skin=2e-3):
    inside = np.unique(np.round(np.r_[A - skin * np.array([0.0, 0.25, 0.6, 1.1, 1.8, 2.8]), np.linspace(0.15, 0.7, 4) * A], 9))
    inside = inside[inside > 1e-3]
    p, t, bar = _round(48, inside[np.r_[True, np.diff(inside) > 2e-4]], A * 1.35 ** np.arange(1, 12))
    far = np.hypot(*p) > 0.99 * np.hypot(*p).max()
    if levels is None:
        s = PlaneSpace(p, t, 1.0, zero=far)
        mat = bar.astype(int)[None]
    else:
        s = PrismSpace(p, t, np.r_[levels, top], zero=far)
        mat = np.where(np.arange(s.n_slab)[:, None] < len(levels) - 1, bar.astype(int), 0)
    m = OmegaModel(s, [Linear(), Linear(mu_r)], mat, copies=1.0 if levels is None else 2.0)
    return m, m.solve({})


def _wanted(f, mu_r, B0):
    """Watts per metre of a round bar in the field ``B0`` across it (peak, far away)."""
    from scipy.special import jv, jvp
    w = 2.0 * math.pi * f
    k = (1.0 - 1.0j) * math.sqrt(0.5 * w * MU0 * mu_r * SIGMA)
    c = 2.0 * B0 / (jv(1, k * A) / A + k * jvp(1, k * A) / mu_r)
    r = (np.arange(4000) + 0.5) / 4000 * A
    return 0.5 * SIGMA * w * w * math.pi * float((np.abs(c * jv(1, k * r)) ** 2 * r).sum() * A / 4000)


def _across(q, B0):
    return q.drive(np.concatenate([np.full((q.modes.shape[0], 6 * q.tri.size), B0), np.zeros((q.modes.shape[0], 6 * q.tri.size))], 1))


@pytest.mark.parametrize("mu_r,f", [(1.0, 20.0), (1.0, 1000.0), (40.0, 100.0)])
def test_a_round_bar_in_a_field_across_it(mu_r, f):
    m, sol = _bar(mu_r=mu_r, skin=1.0 / math.sqrt(math.pi * f * MU0 * mu_r * SIGMA) if f > 50.0 else 4e-3)
    q = Shaft(m, 1, SIGMA)
    B0 = 0.01
    g = _across(q, 2.0 * mu_r / (mu_r + 1.0) * B0)                                             # what stands in the bar while nothing flows
    P, t = ShaftCurrents(sol, q).driven(f, g, tol=1e-8)
    assert P == pytest.approx(_wanted(f, mu_r, B0), rel=0.01)
    assert P == pytest.approx(math.pi * f * np.vdot(t, g).imag, rel=1e-5)                       # what the field gives is what becomes heat
    assert float((q.heat(t) * q.h[:, None] * q.edges.area).sum()) == pytest.approx(P, rel=1e-9)
    m.release()


def test_a_short_bar_has_the_currents_of_a_block():
    """Slow: only the resistance is left, and the solver of the magnets knows the same bar.  Fast: every metre more of a long bar takes what an endless one takes."""
    fine, B0 = 1e-3 * np.r_[0.0, 0.6, 1.4, 2.6, 4.4], 0.01
    levels = lambda half: np.sort(half - np.r_[fine, np.arange(7.5e-3, half - 2e-3, 4e-3), half])     # noqa: E731
    m, sol = _bar(levels(12e-3), 12e-3 + 1e-3 * np.r_[1.0, 3.0, 7.0, 15.0, 35.0, 80.0])
    q = Shaft(m, 1, SIGMA)
    g, f = _across(q, B0), 0.05
    P = 2.0 * ShaftCurrents(sol, q).driven(f, g, tol=1e-6)[0]
    s = m.space
    z = levels(12e-3)
    b = BlockCurrents(s.p, s.t[:, q.tri], np.r_[-z[:0:-1], z], SIGMA)
    dB = np.zeros((3, b.z.size, 6, q.tri.size))
    dB[0] = 2.0 * math.pi * f * B0
    assert P == pytest.approx(0.5 * b.loss(dB), rel=2e-3)
    m.release()
    f, got = 1000.0, []
    for half in (30e-3, 50e-3):
        m, sol = _bar(levels(half), half + 1e-3 * np.r_[1.0, 3.0, 7.0, 15.0, 35.0, 80.0], skin=3.2e-3)
        q = Shaft(m, 1, SIGMA)
        g = _across(q, B0)
        P, t = ShaftCurrents(sol, q).driven(f, g, tol=1e-6)
        assert P == pytest.approx(math.pi * f * np.vdot(q.split(t)[0], g).imag, rel=1e-4)       # the field across it has no part along it
        assert float((q.heat(t) * q.h[:, None] * q.edges.area).sum()) == pytest.approx(P, rel=1e-9)
        got.append(2.0 * P)
        m.release()
    assert (got[1] - got[0]) / 40e-3 == pytest.approx(_wanted(f, 1.0, B0), rel=0.02)            # at the middle of the shorter one the ends are still felt


def test_every_point_of_the_shaft_finds_its_history_in_a_sixth(work):
    n, amp = STEPS // 6, 70.0
    q, last = ShaftLoss(work.machine, SIGMA, work.flat0), None
    for j in range(n + 2):
        last = work._flat(j, work.currents(j, amp, 15.0), last)
        if j < n:
            q.see(last)
    at, c, z, sign = q.later[1]
    v = q.fields[1][..., at] * sign
    v = np.stack([c * v[0] - z * v[1], z * v[0] + c * v[1]])                                   # what position 1 says of position n + 1
    B = ShaftLoss.sample(last, *q.place)
    assert B.shape == v.shape == (2, 3, 6 * q.shaft.tri.size)
    assert math.sqrt(float(((v - B) ** 2).sum() / ((B - q.fields[1]) ** 2).sum())) < 2e-2       # against what has changed there meanwhile
    poles = 2 * work.machine.section.pole_pairs
    assert len(q.later) == poles // math.gcd(poles, abs(sixth_turn(work.machine.section)[1]))


def test_loss_in_the_shaft_of_a_machine(work):
    """An aluminium shaft holds the field off, one that hardly conducts does not; without ends the current needs no way back and there is more of it."""
    r = work.period(40.0, 0.0, rpm=6000.0, shaft_sigma=SIGMA, density=True)
    a, b = r["shaft"], r["flat_shaft"]
    for e in (a, b):
        assert 0.0 < e["loss"] < e["unhindered"] and 0.8 * e["loss"] < e["solved"] <= e["loss"] * (1.0 + 1e-9)
        assert sum(q[1] for q in e["by_frequency"]) == pytest.approx(e["loss"], rel=0.05)
    assert a["loss"] < b["loss"]
    s = work.machine.space
    assert a["density"].shape == (a["slabs"].size, a["triangles"].size) and a["density"].min() >= 0.0
    assert 2.0 * work.machine.section.n_sectors * float(s.h[a["slabs"]] @ a["density"] @ s.area[a["triangles"]]) == pytest.approx(a["loss"], rel=1e-6)
    poor = work.period(40.0, 0.0, rpm=6000.0, shaft_sigma=1e2)
    for k in ("shaft", "flat_shaft"):
        assert poor[k]["loss"] == pytest.approx(poor[k]["unhindered"], rel=2e-3)
        assert poor[k]["unhindered"] / 1e2 == pytest.approx(r[k]["unhindered"] / SIGMA, rel=2e-2)


def test_who_pays_for_the_currents_in_magnets_and_shaft(work):
    """What the changing currents do at a standing rotor is drawn at the terminals, what the turning rotor does with standing currents brakes it, and the two ways of
    asking agree.  With nothing but air around it the shaft meets only the wave of the winding with one pair of poles.  It outruns this rotor of seven sevenfold: of
    the loss that it makes it gives the rotor a sixth, too.  (The field in the shaft is a thousandth of the one in the teeth: hence the small tolerance.  Both parts
    together make 1.016 of the loss of the shaft with 24 positions, 1.009 with 48, 1.005 with 96: that is the coarse time.)"""
    amp, f, p, js = 40.0 * math.sqrt(2.0), 700.0, work.machine.section.pole_pairs, range(2, STEPS // 6 + 2)
    work.flat_tol = 1e-7
    m, q = MagnetLoss(work.machine, 6.7e5), ShaftLoss(work.machine, SIGMA, work.flat0)
    held = [(j, work.currents(j, amp, 10.0)) for j in js]

    def look(op, j, currents, rate=None):
        sol = op._flat(j, currents)
        sol = sol if rate is None else sol.model.answer(sol, rate)
        return MagnetLoss.plane(sol, m.tri), ShaftLoss.sample(sol, *q.place)

    def shares(op, pushed):
        m.flat, q.fields = zip(*[look(op, j, c) for j, c in held])
        m.pushed, q.pushed = ([e[k] for e in pushed] for k in (0, 1))
        r = q.loss(f, op._flat(*held[0]), harmonics=1)
        return m.section(1.0 / (STEPS * f))["rotor_share"], r["rotor_share"], next(e[0] for e in r["by_frequency"] if e[3])

    def by_the_terminals(op):
        return shares(op, [look(op, j, c, op._driven(j, amp, 100.0)) for j, c in held])

    def turned(op, j, currents):                                                          # per electrical radian, from four positions of the rotor
        far = [look(op, j + k, currents) for k in (-2, -1, 1, 2)]
        return [(a - 8.0 * b + 8.0 * c - d) * STEPS / (24.0 * math.pi) for a, b, c, d in zip(*far)]

    for magnets in (True, False):
        if not magnets:
            work.flat0.weaken(np.zeros(work.flat0.material.shape))
        a, b = by_the_terminals(work), shares(work, [turned(work, j, c) for j, c in held])
        print("magnets", magnets, "paid by the rotor: magnets %.4f / %.4f, shaft %.4f / %.4f, at %.1f Hz" % (a[0], 1.0 - b[0], a[1], 1.0 - b[1], a[2]))
        assert 1.0 - b[0] == pytest.approx(a[0], abs=0.02) and 1.0 - b[1] == pytest.approx(a[1], abs=0.02)
        assert a[2] == pytest.approx(f * (p - 1) / p)

    law, material, coils = work.machine.parts
    s = work.machine.sect
    material = np.array(material)
    material[:, (np.hypot(*s.p[:, s.t].mean(1)) < work.machine.section.r_rotor_out_mm) & (s.tri_region != work.machine.names["shaft"])] = len(law)
    law = list(law) + [Linear()]
    even = replace(work.machine, model=OmegaModel(work.machine.space, law, material, coils, copies=2.0 * work.machine.section.n_sectors), parts=(law, material, coils))
    op = Operation(even, STEPS, flat_tol=1e-7)
    op._take_axis(work.axis)                                                               # without magnets it has none of its own
    a = by_the_terminals(op)
    print("a shaft in air: %.5f at %.1f Hz" % (a[1], a[2]))
    op.flat0.release()
    even.model.release()
    assert a[2] == pytest.approx(f * (p - 1) / p) and a[1] == pytest.approx(-1.0 / (p - 1), abs=2e-3)
