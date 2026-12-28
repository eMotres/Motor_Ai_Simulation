# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""The copper of a tooth coil in cells: the body is the wound coil, and what a cell shows is what the two loss models calculated."""
import copy
import math

import numpy as np
import pytest

from motor_ai_sim.simulation.static3d import engine as real
from motor_ai_sim.simulation.static3d import strip_coil as SC
from motor_ai_sim.simulation.static3d.coil_cells import CUTS, END_TURN, IN_SLOT, LEAD, MOST, CoilCells
from motor_ai_sim.simulation.static3d.slot_loss import SlotLoss
from motor_ai_sim.simulation.static3d.strip_loss import places_along

from test_static3d_rotation import STEPS, card, machine, work                                                   # noqa: F401 (fixtures)
from test_static3d_strip_coil import G40, _several_strips

RHO, MM = 2.4e-8, 1e-3
COILS = [pytest.param(G40, id="one_column"), pytest.param(_several_strips(), id="three_columns"), pytest.param(_several_strips(rows=4, columns=2, empty=[(1, 0)]), id="an_empty_place"),
         pytest.param(dict(G40, tooth_width=9.0), id="with_a_bridge")]
#: corners of the faces, bit 0 to 5
FACES = [(0, 1, 2, 3), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (3, 2, 6, 7), (0, 3, 7, 4)]


def _cells(geo, slabs=3, **more):
    coil = SC.strip_coil_from_geo(geo, SC.template_coil(geo))
    return coil, CoilCells(coil, coil.stack_half * np.linspace(0.0, 1.0, slabs + 1) ** 0.7, **more)


def _faces(x, bit):
    """Area of the faces ``bit`` of the cells with the corners ``x`` (3, 8, K)."""
    a, b, c, d = (x[:, i] for i in FACES[bit])
    return 0.5 * np.linalg.norm(np.cross(c - a, d - b, axis=0), axis=0)


def _hexes(x):
    """Their volumes, six tetrahedra each."""
    out = 0.0
    for a, b, c, d in ((0, 1, 2, 6), (0, 2, 3, 6), (0, 3, 7, 6), (0, 7, 4, 6), (0, 4, 5, 6), (0, 5, 1, 6)):
        u, v, w = (x[:, i] - x[:, a] for i in (b, c, d))
        out = out + np.einsum("dk,dk->k", np.cross(u, v, axis=0), w) / 6.0
    return np.abs(out)


# ── the body ──

@pytest.mark.parametrize("geo", COILS)
def test_the_cells_are_the_copper_of_the_coil(geo):
    coil, c = _cells(geo)
    assert c.cut == CUTS[0] and c.turn.max() + 1 == coil.turns and set(np.unique(c.part)) == {IN_SLOT, END_TURN, LEAD}
    assert c.volume.sum() == pytest.approx(coil.copper_volume() * MM ** 3, rel=1e-9)
    assert _hexes(c.x) == pytest.approx(c.volume, rel=0.05) and _hexes(c.x).sum() == pytest.approx(c.volume.sum(), rel=0.01)          # straight edges cut the bends a little short
    assert c.volume[c.part == IN_SLOT].sum() == pytest.approx(4.0 * coil.turns * coil.stack_half * coil.strip_w * coil.strip_h * MM ** 3)
    for s in np.unique(c.strip):                                                              # one wire per column, without a gap from its first lead to its last
        for j, t in ((0, 0), (c.cut[0] - 1, c.cut[1] - 1)):
            q = np.flatnonzero((c.strip == s) & (c.across == j) & (c.thick == t))
            assert np.all(np.diff(c.piece[q]) > 0) and np.abs(c.x[:, 4:, q[:-1]] - c.x[:, :4, q[1:]]).max() < 1e-9
        first = np.flatnonzero((c.strip == s) & (c.part == IN_SLOT))[0]
        assert c.x[0, 0, first] < 0.0 and c.x[2, 4, first] > c.x[2, 0, first] and c.x[1, 0, first] > c.x[1, 3, first]                  # up at -x, yoke side first
    # the faces that are marked are the surface of the strips
    area = [float(_faces(c.x, b)[(c.faces >> b & 1).astype(bool)].sum()) for b in range(6)]
    ends, columns = coil.strip_w * coil.strip_h * MM ** 2, len(np.unique(c.strip))
    assert area[:2] == pytest.approx([columns * ends] * 2, rel=1e-6)
    long = c.volume.sum() / ends
    assert area[2] == pytest.approx(long * coil.strip_w * MM, rel=0.03) and area[4] == pytest.approx(area[2], rel=0.02)
    assert 0.5 * (area[3] + area[5]) == pytest.approx(long * coil.strip_h * MM, rel=0.03) and area[3] > area[5]


def test_a_long_wire_gets_fewer_cells():
    coil, c = _cells(G40, slabs=120)
    assert c.cut in CUTS[1:] and c.size <= MOST and c.volume.sum() == pytest.approx(coil.copper_volume() * MM ** 3, rel=1e-9)


# ── what a cell carries ──

@pytest.mark.parametrize("cut", [None, (4, 1)])
@pytest.mark.parametrize("geo", COILS)
def test_a_cell_has_the_mean_of_the_loss_model(geo, cut):
    """Currents made up for every strip, slab and place: nothing of them is lost or doubled on the way to the cells, and through no cross-section goes more than the
    current of the strip."""
    coil, c = _cells(geo, cut=cut)
    rng, n = np.random.default_rng(5), len(coil.positions)
    legs, arc, tops = places_along(coil)
    edges = np.concatenate([[0.0], np.cumsum(rng.uniform(1.0, 2.0, 14))])
    edges *= coil.strip_w / edges[-1]
    some = lambda *s: rng.normal(size=s) + 1j * rng.normal(size=s)                            # noqa: E731
    slots = [(h, 1e6 * some(2, n, 16, 2, c.slabs)) for h in (1, 3)]
    slots = [(h, J - J.mean((2, 3), keepdims=True)) for h, J in slots]
    share = np.diff(edges)[:, None] / coil.strip_w / 3.0
    ends = [(h, 1e6 * some(2 * (legs + arc) + tops, n, 14, 3)) for h in (1, 5)]
    ends = [(h, J - (J * share).sum((2, 3), keepdims=True)) for h, J in ends]
    even, now = {1: 3e6 * np.exp(0.4j), 3: 2e5, 7: 1e5j}, 2.5e6
    got = c.carry(RHO, now, even, slots, ends, edges)
    assert c.uneven_current(got["J_eddy"]) < 1e-9 * now * coil.strip_w * coil.strip_h * MM ** 2
    lead = c.part == LEAD
    assert np.isnan(got["J_eddy"][lead]).all() and np.isfinite(got["J_eddy"][~lead]).all()
    assert np.allclose(got["J"][~lead] - got["J_eddy"][~lead], now) and np.all(got["J"][lead] == now)
    plain = 0.5 * RHO * sum(abs(v) ** 2 for v in even.values())
    assert got["p"][lead] == pytest.approx(plain)
    inside, area = c.part == IN_SLOT, coil.strip_w * coil.strip_h * MM ** 2
    slab = np.array([2.0 * np.ptp(c.x[2, :, np.flatnonzero(c.slab == k)[0]]) for k in range(c.slabs)])                                # both halves of the stack
    want = plain * c.volume[inside].sum() + sum(0.5 * RHO * area / 32.0 * float((np.abs(J) ** 2 @ slab).sum()) for _h, J in slots)
    assert (got["p"] * c.volume)[inside].sum() == pytest.approx(want, rel=1e-9)
    # in the end turns piece by piece: the watts of a cross-section, and in the crossings of the two strips it joins.  In a bend every cell keeps the watts of a straight
    # strip as long as its middle, on the volume that it has: the inner side shows more, the outer one less
    W, V = got["p"] * c.volume, c.volume
    up = (c.place >= 0) & (c.x[2].mean(0) > 0.0)
    J2 = sum(0.5 * RHO * (np.abs(J + even.get(h, 0.0)) ** 2 * share).sum((2, 3)) for h, J in ends) + 0.5 * RHO * sum(abs(v) ** 2 for h, v in even.items() if h not in (1, 5))
    number = {p: i for i, p in enumerate(coil.positions)}
    for k in np.unique(c.piece[up])[::7]:
        q = c.piece == k
        i = np.flatnonzero(q)[0]
        assert W[q].sum() / V[q].sum() == pytest.approx(J2[c.place[i], number[c.layer[i], c.strip[i]]])
    down = (c.place >= 0) & (c.next_layer != c.layer)
    if down.any():
        assert c.down[down].min() < 0.05 and c.down[down].max() > 0.95
        f, i = c.down[down], np.array([[number[a, s], number[b, s]] for a, b, s in zip(c.layer[down], c.next_layer[down], c.strip[down])])
        piece = np.unique(c.piece[down], return_inverse=True)[1]
        mean = np.bincount(piece, W[down]) / np.bincount(piece, V[down])
        both = ((1.0 - f) * J2[c.place[down], i[:, 0]] + f * J2[c.place[down], i[:, 1]])[::c.cut[0] * c.cut[1]]
        assert mean == pytest.approx(both)
    alone = c.carry(RHO, now, even, [(1, 0.0 * slots[0][1])], [(1, 0.0 * ends[0][1])], edges)["p"]                # an even current has the same watts in every thread of a bend
    bend = c.piece == c.piece[np.flatnonzero(c.place == c.places[0])[0]]
    assert alone[c.place < 0] == pytest.approx(plain) and (alone * V)[bend] == pytest.approx(plain * V[bend].mean())
    if c.cut[0] > 1:
        assert alone[bend][c.across[bend] == 0].min() > plain > alone[bend][c.across[bend] == c.cut[0] - 1].max()


def test_a_field_of_the_machine_is_found_at_every_coil(machine):                                              # noqa: F811
    """A field written down for the whole machine, the solved sector alone being asked for it."""
    w, p = real._Winding(machine), machine.section.pole_pairs
    assert machine.section.antiperiodic and len(w.coils) * machine.section.n_sectors == len(w.angles)

    def field(x, y, z):
        a, r = np.arctan2(y, x), np.hypot(x, y)
        across, along = r * np.cos(p * a) * (1.0 + z * z), r * np.sin(p * a + 0.3)
        return np.stack([across * np.cos(a) - along * np.sin(a), across * np.sin(a) + along * np.cos(a), 20.0 * z * r * np.cos(p * a - 0.2)])

    x, y, z = w.spots
    whole = 2.0 * math.pi / machine.section.n_sectors
    assert np.all((np.arctan2(y, x) % (2.0 * math.pi) <= whole + 1e-9) & (z >= 0.0))
    got, X = w.flux_density(field(x, y, z)), w.cells.x.mean(1)
    for i, k in enumerate(w.coils):
        c, s = math.cos(math.radians(w.angles[k])), math.sin(math.radians(w.angles[k]))
        want = field(c * X[0] - s * X[1], s * X[0] + c * X[1], X[2])
        assert np.abs(got[:, i] - want).max() < 1e-9 * np.abs(want).max()


def test_the_uneven_current_is_the_one_the_field_drives(work):                                                # noqa: F811
    """Faraday's law between two pictures that come different ways: the flux density on the cells, taken from the solved field of two neighbouring positions, and the
    current density along the wire, carried over from the loss models.  So slowly that the currents have no field of their own, the current grows outward over the width
    of a strip as the sum of ``-dB/dt`` through it, and towards the yoke with the ``dB/dt`` along its width.  A coil, a leg, a layer or a sign mixed up anywhere cannot
    pass."""
    m, f, amp = work.machine, 2000.0, 30.0 * math.sqrt(2.0)
    w, near = real._Winding(m), []
    for q in (-0.375, -0.125, 0.125, 0.375):                                                  # four places over the width of every cell: the field changes much within a strip
        one = copy.copy(w.cells)
        one.x = (w.cells.x.mean(1) + q * (w.cells.x[:, [1, 2, 5, 6]] - w.cells.x[:, [0, 3, 4, 7]]).mean(1))[:, None]
        near.append([one.points(w.angles[i], m.section) for i in w.coils])
    spots = [np.stack([[at[0][k] for at in row] for row in near]) for k in range(3)]             # (places, coils, cells)
    back = np.stack([[at[1] for at in row] for row in near])
    run = work.period(30.0, 20.0, rpm=60.0 * f / m.section.pole_pairs, strip_resistivity=RHO, density=True, keep={"whole": {"winding": ((2, 3), real._flux_density, *spots)}})
    around = [work.currents(j, amp, 20.0) for j in range(STEPS)], [work.currents(j, 1.0, 20.0) for j in range(STEPS)]
    slots, strips = work.copper
    c, (nw, nt) = w.cells, w.cells.cut
    # the watts of the table, as close as a bend is a straight piece as long as its middle; and nothing but the strip's own current through a cross-section
    got = w.carry(*around, RHO, run["slots"], run["strips"], strips.edges)
    table = RHO * (30.0 / (m.coil.strip_w * m.coil.strip_h * MM ** 2)) ** 2 * float(c.volume.sum()) * len(w.angles) + run["slots"]["loss"] + run["strips"]["loss"]
    seen = w.check(got["J_eddy"], got["p"], table)
    print(seen)
    assert float((got["p"] * c.volume).sum()) * m.section.n_sectors == pytest.approx(seen["loss_W"]) and seen["loss_W"] == pytest.approx(table, rel=0.01)
    assert seen["loss_apart_pct"] == pytest.approx(100.0 * abs(seen["loss_W"] / table - 1.0)) and seen["uneven_current_A"] < 1e-6 * amp and all(v > 0.0 for v in seen["at_the_end_face"].values())

    B = [np.einsum("qcdek,eqck->dcqk", back, run["points"][j]["kept"]["whole"]["winding"].astype(float)) for j in (2, 3)]                       # where the field in the slots changes fastest
    slow, half = 1.0, math.pi / STEPS                                                         # the change of the field gives the mean of its rate over the step, and so the mean of the currents
    mean = lambda r: {"currents": [(h, J * np.exp(5j * h * half) * math.sin(h * half) / (h * half)) for h, J in r["currents"]]}                    # noqa: E731
    iron = SlotLoss.iron(work.at(0, work.currents(0, amp, 20.0), ends=False)["flat"])
    J = w.carry(*around, RHO, mean(slots.loss(slow, iron, currents=True)), mean(strips.loss(slow, currents=True)), strips.edges)["J_eddy"]
    assert nt == 2
    x = c.x.reshape(3, 8, -1, nw, nt)
    side = lambda q, r: x[:, q].mean(1)[:, :, 0].mean(-1) - x[:, r].mean(1)[:, :, 0].mean(-1)                                                       # noqa: E731
    out, along = side([1, 2, 5, 6], [0, 3, 4, 7]), side([4, 5, 6, 7], [0, 1, 2, 3])
    out, along = out / np.linalg.norm(out, axis=0), along / np.linalg.norm(along, axis=0)
    up = np.cross(out, along, axis=0)
    of = {k: getattr(c, k).reshape(-1, nw, nt)[:, 0, 0] for k in ("part", "side")}
    high = c.x[2].mean(0).reshape(-1, nw, nt)[:, 0, 0] > 0.0
    where = {"slot": of["part"] == IN_SLOT, "upper end": (of["part"] == END_TURN) & high, "lower legs": (of["part"] == END_TURN) & ~high & (of["side"] != 0)}
    towards = np.array([0.25, -0.25]) * m.coil.strip_h * MM                                    # the two rows, from the yoke to the gap
    for i, k in enumerate(w.coils):
        a = math.radians(w.angles[k])
        turn = np.array([[math.cos(a), -math.sin(a), 0.0], [math.sin(a), math.cos(a), 0.0], [0.0, 0.0, 1.0]])
        rate = np.moveaxis(((B[1] - B[0])[:, i] * STEPS * slow).reshape(3, 4, -1, nw, nt), 1, 3).reshape(3, -1, 4 * nw, nt)              # across the whole strip, tooth side first
        through, flat = (np.einsum("dm,dmut->mut", turn @ q, rate) for q in (up, out))
        through = through.mean(2, keepdims=True)                                              # out along the middle of the strip, then up or down
        want = flat * towards - (np.cumsum(through, axis=1) - 0.5 * through) * m.coil.strip_w * MM / (4 * nw)
        want = ((want - want.mean((1, 2), keepdims=True)) / RHO).reshape(-1, nw, 4, nt).mean(2)
        for name, q in where.items():
            if name != "slot" and i % 2:                                                       # wound the other way beside the first one, never at its place at another time
                continue
            g, h = J[i].reshape(-1, nw, nt)[q].ravel(), want[q].ravel()
            fit, alike = float(g @ h) / float(h @ h), float(g @ h) / math.sqrt(float(g @ g) * float(h @ h))
            print(name, i, round(fit, 3), round(alike, 4))
            assert alike > 0.99 and 0.95 < fit < 1.05, (name, i, fit, alike)
