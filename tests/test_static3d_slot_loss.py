# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""Extra currents in bars on a mesh that knows nothing of them, against closed forms, and the strips in the slots of a machine."""
import math

import numpy as np
import pytest

from motor_ai_sim.simulation.static3d.omega import MU0
from motor_ai_sim.simulation.static3d.operation import Operation
from motor_ai_sim.simulation.static3d.prism import PlaneSpace
from motor_ai_sim.simulation.static3d.slot_loss import Bars, SlotLoss, potential_space
from motor_ai_sim.simulation.static3d.strip_loss import Pile
from motor_ai_sim.simulation.static3d.wound_machine import WoundMachine

from test_static3d_rotation import STEPS, card, machine, work                                                   # noqa: F401 (fixtures)

RHO = 2.4e-8


def _grid(x, y):
    """Triangles on the crossings of the lines ``x`` and ``y``."""
    nx, ny = len(x), len(y)
    p = np.stack([np.repeat(x, ny), np.tile(y, nx)])
    i, j = (q.ravel() for q in np.meshgrid(np.arange(nx - 1), np.arange(ny - 1), indexing="ij"))
    a, b, c, d = i * ny + j, (i + 1) * ny + j, (i + 1) * ny + j + 1, i * ny + j + 1
    return p, np.hstack([np.stack([a, b, c]), np.stack([a, c, d])])


def _space(x, y):
    return potential_space(PlaneSpace(*_grid(x, y), 1.0), False)


def _wide(near, step, far, grow=1.35):
    """Lines ``step`` apart up to ``near`` on both sides, then further and further to ``far``."""
    q = list(np.arange(0.0, near + 0.5 * step, step))
    while q[-1] < far:
        q.append(q[-1] + grow * (q[-1] - q[-2]))
    return np.concatenate([-np.array(q[:0:-1]), q])


def _air(space, mu_r=1.0):
    D = np.zeros((2, 2, 6, space.T))
    D[0, 0] = D[1, 1] = MU0 * mu_r
    return D


def _strip(width, height, at, cells=(8, 1)):
    """A strip as points: two of Gauss in each cell, centres and weights."""
    g = 0.5 / math.sqrt(3.0) * np.array([-1.0, 1.0])
    u, v = (((np.arange(n)[:, None] + 0.5 + g[None]) / n - 0.5).ravel() * q for n, q in zip(cells, (width, height)))
    xy = np.stack([np.repeat(u, v.size) + at[0], np.tile(v, u.size) + at[1]])
    return xy, np.full(xy.shape[1], width * height / xy.shape[1])


@pytest.mark.parametrize("frequency", [100.0, 1000.0, 4000.0])
def test_a_pile_of_strips_in_free_air(frequency):
    """The same pile by the field of long wires (:class:`strip_loss.Pile`) and on a mesh, in an even field along the tooth."""
    b, h, w, B = 6e-3, 0.5e-3, 2.0 * math.pi * frequency, 0.02
    lines = _wide(5e-3, 0.6e-3, 0.25)
    s = _space(lines, lines)
    q = [_strip(b, h, (0.0, y)) for y in (-0.9e-3, 0.0, 0.9e-3)]
    xy, area, bar = np.hstack([v[0] for v in q]), np.concatenate([v[1] for v in q]), np.repeat(np.arange(3), 32)
    m = Bars(s, _air(s), xy, area, bar, RHO)
    got = m.loss((-B * xy[0])[:, None].astype(complex), w)[0]
    x = (np.arange(40) + 0.5) / 40 * b - 0.5 * b
    cells = np.hstack([np.stack([x, 0.0 * x + y]) for y in (-0.9e-3, 0.0, 0.9e-3)])
    want = Pile(cells, np.full(120, b * h / 40), np.repeat(np.arange(3), 40), RHO, size=0.5 * (math.sqrt(b * h / 40) + 0.5 * (b / 40 + h))).loss((-B * cells[0])[:, None].astype(complex), w)[0]
    assert got == pytest.approx(want, rel=0.02)
    J = m.currents((-B * xy[0])[:, None].astype(complex), w)[:, 0]
    assert np.abs(np.bincount(bar, J.real * area) + 1j * np.bincount(bar, J.imag * area)).max() < 1e-9 * np.abs(J).max() * b * h


@pytest.mark.parametrize("xi", [0.7, 1.5, 3.0])
def test_bars_over_the_whole_width_of_a_deep_slot(xi):
    """Two bars one over the other between walls of ideal iron: ``R / R0 = phi(xi) + m (m - 1) psi(xi)`` for the m-th from the bottom, ``xi`` = height over skin depth."""
    b, h, gap, I = 8e-3, 5e-3, 1e-3, 100.0
    w = 2.0 * RHO * xi ** 2 / (MU0 * h ** 2)
    s = _space(np.linspace(0.0, b, 5), np.linspace(0.0, 2.0 * h + 3.0 * gap, 27))                                   # the slot alone: its sides, bottom and mouth are the edge of the mesh
    foot = (gap, 2.0 * gap + h)
    q = [_strip(b, h, (0.5 * b, y + 0.5 * h), (12, 14)) for y in foot]                                              # several points in every triangle: fewer make the current uneven across the slot
    xy, area, bar = np.hstack([v[0] for v in q]), np.concatenate([v[1] for v in q]), np.repeat([0, 1], q[0][1].size)
    # the field of the even currents goes straight across: dA/dy = -mu0 I(below y) / b
    y = xy[1] - np.array(foot)[bar]
    A = -MU0 * I / b * (bar * y + 0.5 * y ** 2 / h)
    p = 0.5 * RHO * np.bincount(bar, area * np.abs(Bars(s, _air(s), xy, area, bar, RHO).currents(A[:, None].astype(complex), w)[:, 0]) ** 2)
    sh, si, ch, co = math.sinh(2 * xi), math.sin(2 * xi), math.cosh(2 * xi), math.cos(2 * xi)
    phi, psi = xi * (sh + si) / (ch - co), 2.0 * xi * (math.sinh(xi) - math.sin(xi)) / (math.cosh(xi) + math.cos(xi))
    even = 0.5 * RHO * I ** 2 / (b * h)
    assert p / even == pytest.approx([phi - 1.0, phi + 2.0 * psi - 1.0], rel=5e-3)


def test_a_wall_of_iron_doubles_the_pile():
    """A strip in front of a wall of permeable iron behaves like the strip and its mirror image, both in air."""
    b, h, y0, B, w = 6e-3, 0.5e-3, 0.45e-3, 0.02, 2.0 * math.pi * 6000.0
    lines = _wide(5e-3, 0.3e-3, 0.25)
    s = _space(lines, lines)
    low = s.p[1][s.t].mean(0) < 0.0
    D = _air(s)
    D[:, :, :, low] *= 1e5
    xy, area = _strip(b, h, (0.0, y0))
    m = Bars(s, D, xy, area, np.zeros(area.size, int), RHO)
    x = (np.arange(40) + 0.5) / 40 * b - 0.5 * b
    cells = np.hstack([np.stack([x, 0.0 * x + y]) for y in (y0, -y0)])
    pair = Pile(cells, np.full(80, b * h / 40), np.repeat([0, 1], 40), RHO, size=0.5 * (math.sqrt(b * h / 40) + 0.5 * (b / 40 + h)))
    both = pair.loss((-B * cells[0])[:, None].astype(complex), w)[0]
    alone = Pile(cells[:, :40], np.full(40, b * h / 40), np.zeros(40, int), RHO, size=0.5 * (math.sqrt(b * h / 40) + 0.5 * (b / 40 + h))).loss((-B * cells[0, :40])[:, None].astype(complex), w)[0]
    got = m.loss((-B * xy[0])[:, None].astype(complex), w)[0]
    assert got == pytest.approx(0.5 * both, rel=0.03) and 0.5 * both < 0.85 * alone                                # the image is felt


def test_a_long_stack_is_the_section_in_its_middle_and_loses_less_at_its_ends(card):                          # noqa: ARG001,F811 (the materials of the fixture)
    """Every slab for itself: the first ones of a stack of 90 mm, a slot being 4 mm wide, know nothing of the ends; at the face little more than half is left."""
    from test_static3d_rotation import geometry
    m = WoundMachine.build({**geometry("100 mm \u00b7 24s-28p mid-torque", "L15.yaml"), "motor_length": 90.0}, scale=2.0, box=3.0, steps=12)
    r = Operation(m, 12, flat_tol=2e-5).period(15.0, 10.0, rpm=3800.0, strip_resistivity=RHO)
    along = np.array(r["slots"]["per_metre"]) / r["flat_slots"]["per_metre"][0]
    assert along[:2] == pytest.approx(1.0, abs=5e-3) and np.all(np.diff(along) < 1e-3) and 0.45 < along[-1] < 0.7
    assert r["slots"]["loss"] == pytest.approx(1e-3 * 2.0 * np.dot(r["slots"]["per_metre"], r["slots"]["height_mm"])) and 0.9 < r["slots"]["loss"] / r["flat_slots"]["loss"] < 0.98


def test_strips_in_the_slots_of_a_machine(work):                                                              # noqa: F811
    """The section alone.  The history of a strip is put together from one sixth of a period, and the answer does not hang on the position at which the iron is taken."""
    m, f = work.machine, 2000.0
    q = SlotLoss(m, RHO, work.flat0)
    n = STEPS // 6
    r = work.period(20.0, 0.0, rpm=60.0 * f / m.section.pole_pairs, ends=False, keep={"flat": {"slot": (None, SlotLoss.sample, *q.points), "iron": ((0, n // 2), SlotLoss.iron)}})
    q.samples = [e["kept"]["flat"]["slot"] for e in r["points"]]
    up, out = q.history()
    # one sixth later the machine really holds the field the images promise
    s = work.at(n, work.currents(n, 20.0 * math.sqrt(2.0), 0.0), ends=False)["flat"]
    B = SlotLoss.sample(s, *(v[:1] for v in q.points))[:, 0]
    c, si, sg = np.cos(q._turn[0])[:, None], np.sin(q._turn[0])[:, None], q._images[0][2][:, None]
    assert np.abs(up[n] - sg * (si * B[0] + c * B[1])).max() < 0.02 * np.abs(up).max()
    iron = [e["kept"]["flat"]["iron"] for e in r["points"] if "iron" in e["kept"]["flat"]]
    a = q.loss(f, iron[0])
    b = q.loss(f, iron[1], slip=m.ring.ties(work.edges * (n // 2)))
    assert b["loss"] == pytest.approx(a["loss"], rel=0.02)
    assert 0.0 < a["loss"] <= a["without_reaction"] and a["loss"] == pytest.approx(sum(p for _f, p in a["by_frequency"])) == pytest.approx(sum(a["by_strip"]))
    assert q.loss(0.1 * f, iron[0])["loss"] == pytest.approx(0.01 * a["without_reaction"], rel=0.02)                 # slowly: with the square of the frequency, no field of their own
    assert max(h for h, _A in q.potentials(15)) <= STEPS // 2 and all(h % 2 == 1 for h, _A in q.potentials(15))


def test_who_pays_for_the_extra_currents(work):                                                               # noqa: F811
    """The changing currents draw their part at the terminals, the rest brakes the rotor.  Both are found a second way: what the currents do to the field from a little more
    and a little less of them, what the rotor does from its neighbouring positions with the currents held.  With hardly any current the rotor pays for everything, without
    magnets only for what its shape and its saturation do."""
    q, amp, j, part = SlotLoss(work.machine, RHO, work.flat0), 20.0 * math.sqrt(2.0), 1, 0.05
    look = lambda j, currents: SlotLoss.sample(work._flat(j % STEPS, currents), *q.points)
    here, rate = work.currents(j, amp, 10.0), work._driven(j, amp, 100.0)
    a, b = work.currents(j + 1, amp, 10.0), work.currents(j - 1, amp, 10.0)                                     # the rate per electrical radian
    assert [rate[k] * math.sin(2.0 * math.pi / STEPS) for k in rate] == pytest.approx([0.5 * (a[k] - b[k]) for k in rate], abs=1e-9)
    more, less = (look(j, {k: here[k] + s * part * rate[k] for k in here}) for s in (1.0, -1.0))
    sol, want = work._flat(j, here), (more - less) / (2.0 * part)
    assert np.abs(SlotLoss.sample(sol.model.answer(sol, rate), *q.points) - want).max() < 0.02 * np.abs(want).max()

    f = 2000.0
    run = dict(rpm=60.0 * f / work.machine.section.pole_pairs, ends=False, strip_resistivity=RHO)
    both = work.period(20.0, 10.0, **run)["flat_slots"]
    assert both["from_the_rotor"] == pytest.approx(both["rotor_share"] * both["loss"]) and not work._flats
    held = [work.currents(j, amp, 10.0) for j in range(STEPS // 6)]
    q.samples = [look(j, c) for j, c in enumerate(held)]
    q.pushed = [(look(j + 1, c) - look(j - 1, c)) * STEPS / (4.0 * math.pi) for j, c in enumerate(held)]
    turned = q.loss(f, SlotLoss.iron(work._flat(0, held[0])))
    assert turned["loss"] == pytest.approx(both["loss"], rel=1e-3)
    assert turned["loss"] - turned["from_the_rotor"] == pytest.approx(both["from_the_rotor"], rel=0.03)          # 1.6 % is the step of the rotor: 0.4 % with half of it
    assert work.period(0.2, 10.0, **run)["flat_slots"]["rotor_share"] == pytest.approx(1.0, abs=1e-3)
    assert work.period(0.0, **run)["flat_slots"]["rotor_share"] == 1.0
    work.flat0.weaken(np.zeros(work.flat0.material.shape))
    assert 0.0 < work.period(20.0, 10.0, **run)["flat_slots"]["rotor_share"] < 0.1 < 0.9 < both["rotor_share"] < 1.0
