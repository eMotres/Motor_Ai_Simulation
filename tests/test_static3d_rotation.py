# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""The rotor turned on one mesh: ties across the torn ring, torque from the co-energy, a period with its symmetry, magnets that lose, currents in them.

The machine is the public example card on a coarse mesh.  The section alone is used wherever the ends change nothing in what is tested."""
from __future__ import annotations

import math
import pathlib

import numpy as np
import pytest

from motor_ai_sim.simulation.static3d.operation import Operation, derivative, whole_period

STEPS = 24


@pytest.fixture(scope="module")
def card():
    import yaml
    from motor_ai_sim.material_context import set_request_materials
    from motor_ai_sim.passport_v1.snapshot import resolve_geometry
    d = pathlib.Path(__file__).resolve().parents[1] / "config" / "dies" / "CIANO14 30_10"
    die, cfg = (yaml.safe_load((d / n).read_text(encoding="utf-8")) for n in ("die.yaml", "L10.yaml"))
    set_request_materials({"assignment": {"stator_core": "B15AHV950M", "rotor_core": "B15AHV950M", "magnet": "F52SH_120C", "shaft": "Aluminium_6061"}, "materials": {}})
    yield resolve_geometry(die, cfg)
    set_request_materials(None)


@pytest.fixture(scope="module")
def machine(card):
    from motor_ai_sim.simulation.static3d.wound_machine import WoundMachine
    m = WoundMachine.build(card, scale=2.0, box=3.0, steps=STEPS)
    yield m
    m.release()


@pytest.fixture()
def work(machine):
    w = Operation(machine, STEPS, flat_tol=2e-5)
    yield w
    w.renew()
    w.flat0.release()


def three(sol):
    return np.array([sol.linkage[p] for p in "ABC"])


def test_a_third_of_half_a_period_makes_the_whole():
    n, th = 4, None
    te = 2.0 * np.pi * np.arange(6 * n) / (6 * n)
    for sense in (1, -1):
        full = np.stack([np.cos(te - sense * k * 2.0 * np.pi / 3.0) + 0.2 * np.cos(5.0 * (te - sense * k * 2.0 * np.pi / 3.0)) for k in range(3)], 1)
        assert np.abs(whole_period(full[:n], sense) - full).max() < 1e-12
        d = np.stack([-np.sin(te - sense * k * 2.0 * np.pi / 3.0) - np.sin(5.0 * (te - sense * k * 2.0 * np.pi / 3.0)) for k in range(3)], 1)
        assert np.abs(derivative(full) - d).max() < 1e-12


def test_the_torn_mesh_tied_together_is_the_mesh(card):
    """Position 0 against the same triangles never torn."""
    from motor_ai_sim.simulation.static3d.motor_geometry import load_motor_section
    from motor_ai_sim.simulation.static3d.motor_mesh import build_section_mesh_2d
    from motor_ai_sim.simulation.static3d.omega import MU0, Linear, SheetIron, section_model
    from motor_ai_sim.simulation.static3d.prism import PrismSpace
    from motor_ai_sim.simulation.static3d.rotation import ring_cells, tear
    sec = load_motor_section(card)
    n, k = ring_cells(sec, STEPS, 0.6)
    assert n == k * STEPS * sec.pole_pairs // sec.n_sectors
    one = build_section_mesh_2d(sec, h_gap=0.4, h_solid=0.9, box_factor=1.5, ring=n)
    two, ring = tear(one, sec)
    assert two.t.shape == one.t.shape and two.p.shape[1] == one.p.shape[1] + n + 1
    W = []
    for sect, slip in ((one, None), (two, ring.ties(0)), (two, ring.ties(n))):                       # as drawn, and turned by a whole sector
        rad = np.hypot(*sect.p)
        apex = np.flatnonzero(rad < 1e-6)
        ties = (np.r_[sect.slaves, apex], np.r_[sect.masters, apex], np.full(sect.slaves.size + apex.size, -1))
        s = PrismSpace(sect.p * 1e-3, sect.t, [0.0, 5e-3], ties=ties, zero=rad > sect.r_box_mm * (1 - 1e-6), zero_top=False, slip=slip)
        mats = [Linear() for _ in sect.names]
        for r in sec.regions:
            mats[sect.names[r.name]] = Linear(float(r.mu_r), tuple(MU0 * float(v) for v in r.M)) if r.kind == "magnet" else SheetIron(r.bh_curve, r.stack_kf) if r.bh_curve else Linear(float(r.mu_r))
        q = section_model(s, mats, sect.tri_region[None, :], None)
        W.append(q.solve({}, tol=1e-6, max_newton=60).co_energy)
        q.release()
    assert W[1] == pytest.approx(W[0], rel=1e-9) and W[2] == pytest.approx(W[0], rel=1e-9)


def test_torque_is_the_change_of_the_co_energy(work):
    """At constant currents, position by position: the integral of the torque is what the co-energy gained."""
    I = work.currents(0, 60.0, 0.0)
    q, start = [], None
    for j in range(5):
        start = work._flat(j, I, start)
        q.append((start.co_energy, work.torque(start)))
    W, T = np.array(q).T
    step = 2.0 * math.pi / (work.steps * work.machine.section.pole_pairs)
    simpson = step / 3.0 * (T[0] + 4.0 * T[1] + 2.0 * T[2] + 4.0 * T[3] + T[4])
    assert simpson == pytest.approx(W[4] - W[0], rel=0.01)
    assert T[0] > 0.0                                                                                # gamma 0 drives the rotor the way it is counted


def test_a_period(work):
    assert work.symmetry(60.0, 20.0) < 5e-3
    r = work.period(60.0 / math.sqrt(2.0), 20.0, rpm=6000.0, ends=False, resistance=0.05)
    assert r["flat_torque"] == pytest.approx(r["flat_torque_from_linkages"], rel=0.01) and r["flat_torque"] > 0.0
    v = np.array(r["flat_voltage_phase"])
    assert v.shape == (STEPS, 3) and np.abs(v.sum(1)).max() < 0.1 * np.abs(v).max()                      # what the phases have in common: a small third harmonic
    two = work.period(60.0 / math.sqrt(2.0), 20.0, rpm=6000.0, ends=False, parallel=2)
    one = work.period(60.0 / math.sqrt(2.0), 20.0, rpm=6000.0, ends=False)
    assert two["flat_voltage_line_peak"] == pytest.approx(0.5 * one["flat_voltage_line_peak"], rel=1e-3)
    back = work.period(60.0 / math.sqrt(2.0), 200.0, rpm=6000.0, ends=False)                             # the current turned round: the machine brakes
    assert back["flat_torque"] < 0.0


def test_ends_take_torque_and_the_magnets_lose_and_are_new_again(work):
    """One pass over a short list of positions with the ends in the field."""
    amp = 60.0
    q = [work.at(j, work.currents(j, amp, 0.0)) for j in range(2)]
    for e in q:
        assert 0.7 < work.torque(e["sol"]) / work.torque(e["flat"]) < 1.0
    assert q[1]["sol"].info["newton"] <= q[0]["sol"].info["newton"]
    new = three(work._flat(0, {}))
    lost = work.demagnetise(300.0, 60.0, ends=False)
    assert 0.0 < lost["flux_lost_pct"] < lost["energy_lost_pct"] < 100.0 and 0.0 <= lost["worst_part"] < 1.0
    part = work.magnets.part
    assert part.max() <= 1.0 and np.allclose(part, part[:, work.magnets.same].min(2), atol=1e-3)         # every pole has seen everything
    weak = three(work._flat(0, {}))
    assert np.linalg.norm(weak) < np.linalg.norm(new)
    alone = work.demagnetise(300.0, 60.0, ends=False, alike=False)
    assert alone["flux_lost_pct"] < lost["flux_lost_pct"]
    work.renew()
    assert three(work._flat(0, {})) == pytest.approx(new, rel=1e-6)


def test_loss_in_the_magnets_falls_with_the_square_of_the_slice(work):
    from motor_ai_sim.simulation.static3d.magnets import MagnetLoss
    m = work.machine
    all4 = whole, *_rest = [MagnetLoss(m, 7.7e5, d) for d in (0.0, 1.0, 0.5, 0.25)]
    for j in range(2):
        s = work.at(j, work.currents(j, 40.0, 0.0))["sol"]
        for q in all4:
            q.see(s)
    P = [q.loss(1e-4)["loss"] for q in all4]
    assert P[0] > P[1] > P[2] > P[3] > 0.0
    assert whole.loss(2e-4)["loss"] == pytest.approx(0.25 * P[0], rel=1e-9)
    # the field across the shaft drives currents that a cut stops, the field along it others that no cut stops
    seen, part = [q.fields for q in all4], []
    for keep in ([1.0, 1.0, 0.0], [0.0, 0.0, 1.0]):
        for q, f in zip(all4, seen):
            q.fields = [b * np.array(keep, np.float32)[:, None, None, None] for b in f]
        part.append([q.loss(1e-4)["loss"] for q in all4])
    for q, f in zip(all4, seen):
        q.fields = f
    # a slice d of a magnet of the width w loses d^2 (1 - 0.63 d / w): the square is reached where the slice is thin against the magnet
    thick, thin = part[0][1] / part[0][2], part[0][2] / part[0][3]
    assert 3.0 < thick < thin < 4.0 and thin > 3.5
    assert part[1][0] == pytest.approx(part[1][3], rel=0.05)
    # the flux density it works with is the one of the solution
    z = np.full(1, 0.5 * (m.space.z[0] + m.space.z[1]))
    B = s.model.linear_B(s, whole.tri, z)[:, 0]
    assert np.abs(B - s.model.slab_points(s, 0)[0][:, 1][..., whole.tri]).max() < 1e-12


@pytest.mark.skipif("fork" not in __import__("multiprocessing").get_all_start_methods(), reason="no fork here")
def test_workers_give_the_same_period(card):
    """In a process of its own: nothing may have been solved before the workers are forked."""
    import json
    import subprocess
    import sys
    code = """
import json, sys
import numpy as np
from motor_ai_sim.material_context import set_request_materials
from motor_ai_sim.simulation.static3d.operation import Operation
from motor_ai_sim.simulation.static3d.wound_machine import WoundMachine
set_request_materials({"assignment": {"stator_core": "B15AHV950M", "rotor_core": "B15AHV950M", "magnet": "F52SH_120C", "shaft": "Aluminium_6061"}, "materials": {}})
geo, out = json.loads(sys.argv[1]), []
for k in (2, 1):
    w = Operation(WoundMachine.build(geo, scale=2.0, box=3.0, steps=12), 12, workers=k, flat_tol=1e-6)
    seen = []
    r = w.period(40.0, 20.0, rpm=6000.0, ends=False, watch=lambda j, e: seen.append(j))
    d = w.demagnetise(200.0, 60.0, ends=False)
    weak = w.period(40.0, 20.0, rpm=6000.0, ends=False)
    w.release()
    out.append([r["flat_torque"], r["flat_voltage_line_peak"], d["flux_lost_pct"], weak["flat_torque"], sorted(seen)])
print("RESULT" + json.dumps(out))
"""
    q = subprocess.run([sys.executable, "-c", code, json.dumps(card, default=float)], capture_output=True, text=True, timeout=600)
    line = [v for v in q.stdout.splitlines() if v.startswith("RESULT")]
    assert line, q.stderr[-1500:]
    two, one = json.loads(line[0][6:])
    assert two[4] == one[4] == [0, 1]
    assert two[:2] == pytest.approx(one[:2], rel=1e-4)
    assert two[2:4] == pytest.approx(one[2:4], rel=5e-2)                            # side by side the positions do not see each other's damage at once, and damage depends on its order
    assert abs(two[3]) < abs(two[0])
