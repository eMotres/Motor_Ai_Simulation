# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""Heat in the sheets: currents in their plane against exact solutions, and the history of every point of the steel from one sixth of a period."""
import math
from types import SimpleNamespace

import numpy as np
import pytest

from motor_ai_sim.simulation.static3d.omega import MU0, EdgeField, Linear, OmegaModel, SheetIron
from motor_ai_sim.simulation.static3d.prism import GW, PrismSpace
from motor_ai_sim.simulation.static3d.sheet_eddies import SheetEddies
from motor_ai_sim.simulation.static3d.sheet_loss import _AT, _FIT, SheetLoss, _Plane, sheet_resistivity, sixth_turn, steel_records

from test_static3d_magnets import _torsion
from test_static3d_real_coil import grid
from test_static3d_rotation import STEPS, card, machine, work                                                   # noqa: F401 (fixtures)


def test_a_sheet_in_an_alternating_field_across_it():
    """A rectangular sheet in air: ``sigma (w B)^2 K / 8`` per metre of stack, K its torsion constant; two harmonics, each on its own."""
    a, b, sigma, n = 7e-3, 4e-3, 1.7e6, 24
    p, t = grid(np.r_[-2e-3, np.linspace(0.0, a, 15), 9e-3], np.r_[-2e-3, np.linspace(0.0, b, 9), 6e-3])
    s = PrismSpace(p, t, [0.0, 1e-3])
    c = p[:, t].mean(1)
    tri = np.flatnonzero((c[0] > 0.0) & (c[0] < a) & (c[1] > 0.0) & (c[1] < b))
    q = _Plane(s, tri, sigma)
    time = 2.0 * np.pi * np.arange(n) / n
    B = 0.3 * np.cos(time + 0.4) + 0.05 * np.sin(5.0 * time)
    h = q.drive(np.repeat(B[:, None], 3 * tri.size, 1))
    w = 2.0 * np.pi * 400.0 * np.arange(1, n // 2)
    P = q.loss(h[1:n // 2], w)
    want = sigma * _torsion(a, b) / 8.0
    assert P[0] == pytest.approx(want * (w[0] * 0.3) ** 2, rel=2e-3) and P[4] == pytest.approx(want * (w[4] * 0.05) ** 2, rel=2e-3)
    assert np.delete(P, [0, 4]).max() < 1e-12 * P[0]
    each = q.density(h[1:n // 2], w)
    assert each.min() >= 0.0 and float(each @ s.area[tri]) == pytest.approx(P.sum(), rel=1e-9)                    # the picture holds the same watts


def test_currents_driven_by_a_solved_field_are_the_ones_of_the_coil():
    """The field of the machine without currents in the sheets goes in, their own field is added: the same as solving coil and sheets together."""
    w, h, kf, sigma = 8e-3, 1e-3, 0.95, 1.8e6
    p, t = grid(np.linspace(0.0, 2e-3, 3), np.r_[-6e-3, -5e-3, np.linspace(-0.5 * w, 0.5 * w, 17), 5e-3, 6e-3])
    s = PrismSpace(p, t, [0.0, h], zero_bottom=True, zero_top=True)
    law = SheetIron([(q, MU0 * (kf * 1000.0 + 1.0 - kf) * q) for q in (0.0, 1e3, 2e3)], kf)
    iron = np.abs(p[1, t].mean(0)) < 0.5 * w
    m = OmegaModel(s, [Linear(), law], iron.astype(int)[None], EdgeField(["c"], np.zeros((1, 2, s.E)), (np.abs(p[1]) < 5.5e-3).astype(float)[None, None]))
    q = m.solve({"c": 0.05}, tol=1e-10)
    e = SheetEddies(q, {1: sigma})
    g = m._iron[0]
    Bz = np.einsum("g,cq,gqT->cT", GW, _FIT, g["law"].linearise(q.state[0], tangent=False)[1][2, 0])                      # corners
    at = np.einsum("pc,cT->pT", _AT, Bz).reshape(1, -1)
    b = _Plane(s, g["tri"], kf * sigma).drive(np.concatenate([at, 0.0 * at, -at, 0.0 * at]))[1] * h                      # one period in four samples
    for f in (100.0, 3000.0):
        whole = e.at(f, tol=1e-11)["loss"][0, 0] * 0.05 ** 2
        assert e.driven(f, {(1, 0): b}, tol=1e-11)[0] == pytest.approx(whole, rel=2e-3)
        free = _Plane(s, g["tri"], kf * sigma).loss(b[None] / h, np.array([2.0 * math.pi * f]))[0] * h
        assert free > whole and (free > 2.0 * whole if f > 1e3 else free == pytest.approx(whole, rel=0.05))       # the currents hold their field off, more so when it is fast
    m.release()


@pytest.mark.parametrize("slots,poles", [(12, 14), (12, 10), (24, 28), (24, 20), (36, 42), (48, 56)])
def test_a_winding_repeats_itself_after_a_sixth(slots, poles):
    angle, m, sign = sixth_turn(SimpleNamespace(pole_pairs=poles // 2, geo={"num_slots": slots}))
    # the rotor has turned by 60 / p degrees; seen from the stator the field turned by ``angle``: the difference is a whole number of poles
    assert (60.0 / (poles // 2) - angle) / (360.0 / poles) == pytest.approx(m, abs=1e-9)
    assert angle % (720.0 / slots) == pytest.approx(0.0, abs=1e-9) and sign == (-1) ** m


def test_every_point_finds_its_history_in_a_sixth(work):
    """Positions of the first sixth, and one of the second solved as well: stator and rotor steel hold there what the images say."""
    n, amp = STEPS // 6, 70.0
    q = SheetLoss(work.machine, work.flat0)
    assert {e["name"] for e in q.parts} == {"stator", "rotor"} and [e["sixths"] for e in q.parts if not e["rotor"]] == [6]
    last = None
    for j in range(n + 2):
        last = work._flat(j, work.currents(j, amp, 15.0), last)
        if j < n:
            q.see(last)
    direct = SheetLoss.sample(last, q.index)                                                                      # position n + 1
    for i, e in enumerate(q.parts):
        B = q.history(i, 0)
        assert B.shape[1] == e["sixths"] * n
        at = np.einsum("pc,dcT->dpT", _AT, direct[i][:, 0]).reshape(3, -1)
        w = e["area"] / e["area"].sum()
        off = math.sqrt(float((((B[:2, n + 1] - at[:2]) ** 2).sum(0) * w).sum()) / float(((at[:2] ** 2).sum(0) * w).sum()))
        assert off < 2e-3, (e["name"], off)                                                                       # poles and coils are copies: only the solver's tolerance is left
        assert np.abs(B[2]).max() < 1e-9
    r = q.loss(500.0, density=True)
    for e in r["parts"].values():
        assert e["along"] > 0.0 and e["across"] < 1e-9 * e["along"] and e["along_by_slab"][0] == pytest.approx(e["along"], rel=1e-9)
    # the same losses from a period solved position by position
    full = SheetLoss(work.machine, work.flat0)
    for p in full.parts:
        p["images"], p["sixths"] = p["images"][:1], 6
    for j in range(n + 2, STEPS):
        last = work._flat(j, work.currents(j, amp, 15.0), last)
        full.see(last)
    first = None
    for j in range(n + 2):
        first = work._flat(j, work.currents(j, amp, 15.0), first)
        full.samples.insert(j, SheetLoss.sample(first, full.index))
    assert len(full.samples) == STEPS
    for i, e in enumerate(full.parts):
        if not e["rotor"]:
            a, b = q.history(i, 0), full.history(i, 0)
            sw = e["area"] / e["area"].sum()
            assert a.shape == b.shape and math.sqrt(float((((a - b) ** 2).sum((0, 1)) * sw).sum() / ((b ** 2).sum((0, 1)) * sw).sum())) < 2e-3


def test_ends_of_a_stack_have_their_own_loss(work):
    """With the ends: more flux in the outer sheets, and currents in their plane that a section without ends cannot have."""
    r = work.period(40.0, 0.0, rpm=6000.0, sheets=True)
    whole, flat = r["sheets"], r["flat_sheets"]
    for name in ("stator", "rotor"):
        a, b = whole["parts"][name], flat["parts"][name]
        assert 0.6 < a["along"] / b["along"] < 1.4 and a["across"] > 0.0 and len(a["across_by_slab"]) == len(a["along_by_slab"])
    s = whole["parts"]["stator"]
    each = np.array(s["across_by_slab"]) / np.diff(s["levels_mm"])
    assert each[-1] == each.max() and each[0] < 0.2 * each[-1]                                                    # the last sheets take most of it, the middle little
    sol, f = work.at(0, work.currents(0, 40.0 * math.sqrt(2.0), 0.0))["sol"], 100.0 * work.machine.section.pole_pairs
    free, held, few = (work.steel["whole"].loss(f, density=True, **how)["parts"] for how in ({}, {"own": sol, "harmonics": 4}, {"own": sol, "harmonics": 2}))
    for g in work.steel["whole"].parts:
        copies, name = 2.0 * work.machine.section.n_sectors, g["name"]
        for of in (free[name], held[name], few[name]):
            assert of["density"].shape == (g["slabs"].size, g["tri"].size) and sum(of["across_by_slab"]) == pytest.approx(of["across"], rel=1e-9)
            assert copies * float(np.diff(work.machine.space.z)[g["slabs"]] @ of["density"] @ work.machine.space.area[g["tri"]]) == pytest.approx(of["along"] + of["across"], rel=1e-6)
        assert 0.0 < held[name]["across"] < held[name]["across_unhindered"] == pytest.approx(free[name]["across"], rel=1e-9)      # the currents hold their field off
        assert few[name]["across"] == pytest.approx(held[name]["across"], rel=0.1)
        assert whole["parts"][name]["across"] == pytest.approx(held[name]["across"], rel=0.1)                                      # the period: every harmonic around another position
    slow = work.steel["whole"].loss(1e-3 * f, own=sol, harmonics=1)
    assert slow["across"] == pytest.approx(slow["across_unhindered"], rel=1e-3)
    # half the resistivity on the card of the stator's steel: twice the watts of the currents in its sheets, nothing else
    from dataclasses import replace
    cards = steel_records(work.machine.section)
    assert sheet_resistivity(cards["stator"]) == (5.5e-7, False) and sheet_resistivity(SimpleNamespace(sigma=2.5e6)) == (pytest.approx(4e-7), True)
    other = SheetLoss(work.machine, steels={**cards, "stator": replace(cards["stator"], sigma=1.0 / 2.75e-7)})
    other.samples = work.steel["whole"].samples
    new, old = (q.loss(100.0 * work.machine.section.pole_pairs)["parts"] for q in (other, work.steel["whole"]))
    assert new["stator"]["across"] == pytest.approx(2.0 * old["stator"]["across"], rel=1e-9) and new["rotor"]["across"] == pytest.approx(old["rotor"]["across"], rel=1e-9)
    assert (new["stator"]["resistivity"], new["stator"]["resistivity_of_the_card"], old["stator"]["resistivity_of_the_card"]) == (pytest.approx(2.75e-7), True, False)
    assert new["stator"]["along"] == pytest.approx(old["stator"]["along"], rel=1e-9)
