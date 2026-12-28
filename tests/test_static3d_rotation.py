# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""The rotor turned on one mesh: ties across the torn ring, torque from the co-energy, a period with its symmetry, magnets that lose, currents in them.

The machine is the public example card on a coarse mesh.  The section alone is used wherever the ends change nothing in what is tested."""
from __future__ import annotations

import math
import multiprocessing
import os
import pathlib
import sys
import time

import numpy as np
import pytest

from motor_ai_sim.simulation.static3d.operation import LOOP_SETTLED, Operation, derivative, round_the_delta, whole_period

STEPS = 24
MATERIALS = {"assignment": {"stator_core": "B15AHV950M", "rotor_core": "B15AHV950M", "magnet": "F52SH_120C", "shaft": "Aluminium_6061"}, "materials": {}}


def geometry(die, config):
    import yaml
    from motor_ai_sim.passport_v1.snapshot import resolve_geometry
    d = pathlib.Path(__file__).resolve().parents[1] / "config" / "dies" / die
    return resolve_geometry(*(yaml.safe_load((d / n).read_text(encoding="utf-8")) for n in ("die.yaml", config)))


@pytest.fixture(scope="module")
def card():
    from motor_ai_sim.material_context import set_request_materials
    set_request_materials(MATERIALS)
    yield geometry("CIANO14 30_10", "L10.yaml")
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


class _Asked(Operation):
    """No machine: only what a worker needs to be asked something."""

    def __init__(self):
        self.workers, self._crew, self.on_step = 3, [], None

    def _watch_steps(self, told):
        pass

    def pid(self):
        return os.getpid()


    def stuck(self):
        """In native code, and the interpreter with it: no other thread of this process runs any more."""
        import ctypes
        ctypes.PyDLL(None).pause()


def _killed_at_work(answer, busy):
    op = _Asked()
    answer.send(op._ask([("pid",)] * 3))
    if busy:
        for pipe, _p in op._crew:
            pipe.send(("stuck",))
        time.sleep(1.0)
    os.kill(os.getpid(), 9)


@pytest.mark.skipif("fork" not in multiprocessing.get_all_start_methods(), reason="no workers without a fork")
@pytest.mark.parametrize("busy", [False, pytest.param(True, marks=pytest.mark.skipif(not sys.platform.startswith("linux"), reason="needs the kernel's signal"))])
def test_workers_do_not_outlive_the_process_that_asked_them(busy):
    """Killed for its memory it cannot tell them, and each of them holds some GB; a long solve inside a library is no excuse."""
    import psutil
    ctx = multiprocessing.get_context("fork")
    here, there = ctx.Pipe()
    p = ctx.Process(target=_killed_at_work, args=(there, busy))
    p.start()
    pids = here.recv()
    p.join(20.0)
    assert p.exitcode == -9 and len(set(pids)) == 3

    def alive(pid):
        try:
            return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
        except psutil.NoSuchProcess:
            return False
    end = time.monotonic() + 10.0
    while any(map(alive, pids)) and time.monotonic() < end:
        time.sleep(0.05)
    assert not any(map(alive, pids))


def test_a_third_of_half_a_period_makes_the_whole():
    n, th = 4, None
    te = 2.0 * np.pi * np.arange(6 * n) / (6 * n)
    for sense in (1, -1):
        full = np.stack([np.cos(te - sense * k * 2.0 * np.pi / 3.0) + 0.2 * np.cos(5.0 * (te - sense * k * 2.0 * np.pi / 3.0)) for k in range(3)], 1)
        assert np.abs(whole_period(full[:n], sense) - full).max() < 1e-12
        d = np.stack([-np.sin(te - sense * k * 2.0 * np.pi / 3.0) - np.sin(5.0 * (te - sense * k * 2.0 * np.pi / 3.0)) for k in range(3)], 1)
        assert np.abs(derivative(full) - d).max() < 1e-12


def test_with_straight_iron_torque_and_flux_lose_the_same_at_the_ends(machine):
    """The standing control of what the ends of the stack cost.  Where every law is a straight line, the part of the co-energy that turns its sign with the current
    is the current times the linkages of the magnets, (W(+i) - W(-i)) / 2 = i psi, at every position; so between two positions the currents do exactly the work
    i dpsi.  The whole machine and its section have to keep to it both, and then torque and flux lose the same share at the ends.  Whoever finds two shares on a
    machine with real sheets has found what the sheets do, and no fault of the comparison.  Found here: the same to 1e-6; allowed: 1e-5."""
    from dataclasses import replace
    from motor_ai_sim.simulation.static3d.omega import Linear, OmegaModel, SheetIron
    materials, material, coils = machine.parts
    mu = 100.0                                                                             # sheets of this permeability with the air that is between them; the rest as it is
    law = [Linear(1.0 + a.kf * (mu - 1.0), mu_rz=1.0 / (a.kf / mu + 1.0 - a.kf)) if isinstance(a, SheetIron) else a for a in materials]
    assert sum(a is not b for a, b in zip(law, materials)) >= 2
    m = replace(machine, model=OmegaModel(machine.space, law, material, coils, copies=2.0 * machine.section.n_sectors), parts=(law, material, coils))
    op = Operation(m, STEPS, flat_tol=1e-8)
    i = op.currents(1, 40.0, 0.0)                                                          # in phase with the voltage of the magnets: the same at both positions
    work, flux = {}, {}
    for name, base in (("section", op.flat0), ("whole", m.model)):
        odd, psi = [], []
        for j in (1, 2):
            mod = op._model(base, j)
            W = {s: mod.solve({n: s * v for n, v in i.items()}, tol=1e-8) for s in (1.0, -1.0, 0.0)}
            odd.append(0.5 * (W[1.0].co_energy - W[-1.0].co_energy))
            psi.append(float(op.linkage(W[0.0]) @ np.array([i[n] for n in op.names])))
            assert odd[-1] == pytest.approx(psi[-1], rel=1e-5), (name, j)
            mod.release()
        work[name], flux[name] = odd[1] - odd[0], psi[1] - psi[0]
    op.flat0.release()
    m.model.release()
    share = {k: q["whole"] / q["section"] for k, q in (("torque", work), ("flux", flux))}
    print("left at the ends:", share)
    assert share["torque"] == pytest.approx(share["flux"], rel=1e-5) and 0.95 < share["flux"] < 0.99       # 0.971: the ends do take something, so there is something to compare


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


def test_every_pole_and_every_coil_has_the_same_triangles(machine):
    """The mesh of a machine that turns is one pole and one coil pitch, repeated: the same corners in the same order, only turned."""
    m, p = machine, machine.sect.p[:, machine.sect.t]
    pieces = m.sect.meta["pieces"]
    assert pieces["rotor"][2] == m.section.num_poles // m.section.n_sectors and pieces["stator"][2] == m.section.num_slots // 2 // m.section.n_sectors
    assert sum(T * n for _first, T, n in pieces.values()) == m.sect.n_tri
    from motor_ai_sim.simulation.static3d.motor_mesh import _classify_triangles
    named, names = _classify_triangles(m.sect.p, m.sect.t, m.section)                                    # by place: the same but for slivers beside a circle
    assert names == m.sect.names and (named != m.sect.tri_region).mean() < 2e-3
    for side, pitch in (("rotor", 2.0 * math.pi / m.section.num_poles), ("stator", 4.0 * math.pi / m.section.num_slots)):
        first, T, n = pieces[side]
        for k in range(1, n):
            c, s = math.cos(k * pitch), math.sin(k * pitch)
            assert np.abs(np.einsum("ab,bcT->acT", np.array([[c, -s], [s, c]]), p[..., first:first + T]) - p[..., first + k * T:first + (k + 1) * T]).max() < 1e-9 * m.sect.r_box_mm


@pytest.mark.parametrize("die,config", [("CIANO14 30_10", "L10.yaml"), ("100 mm \u00b7 24s-28p mid-torque", "L15.yaml"), ("CIANO20 150_35 new", "L35.yaml")])
def test_poles_and_coils_are_taken_for_alike_when_only_the_corners_of_the_circles_differ(card, die, config):     # noqa: ARG001
    """A hole of 0.4 mm in one place of the stator or the shaft makes the pieces of that side different: it is meshed whole."""
    from dataclasses import replace
    from motor_ai_sim.simulation.static3d.motor_geometry import load_motor_section
    from motor_ai_sim.simulation.static3d.motor_mesh import equal_pieces, one_piece
    sec = load_motor_section(geometry(die, config))
    poles, coils = equal_pieces(sec)
    assert (poles, coils) == (sec.num_poles // sec.n_sectors, sec.num_slots // 2 // sec.n_sectors) and min(poles, coils) > 1
    for side, n, part in (("rotor", poles, "shaft"), ("stator", coils, "stator")):
        assert one_piece(sec, side).n_sectors == n * sec.n_sectors
        cut = replace(sec, regions=[replace(q, polygon=q.polygon.difference(q.polygon.representative_point().buffer(0.2))) if q.name == part else q for q in sec.regions])
        assert one_piece(cut, side).n_sectors == sec.n_sectors


def test_what_a_magnet_has_lost_stays_where_it_is(card, work):
    """Damage is shared by the images of a piece in the other poles and by nobody else, however often.  Between poles meshed one by one it is refused."""
    from motor_ai_sim.simulation.static3d.magnets import MagnetState
    from motor_ai_sim.simulation.static3d.wound_machine import WoundMachine
    s = MagnetState(work.machine, work.flat0)
    poles = work.machine.section.num_poles // work.machine.section.n_sectors
    assert s.same.shape == (s.tri.size, poles) and all(np.array_equal(np.sort(q), np.arange(s.tri.size)) for q in s.same.T)
    s.points[0][:, 2, [3, 40]] = 0.4, 0.7                                                                # one corner of the triangle: it stays that corner in every pole
    for _ in range(20):
        s.share()
    assert (s.points[0, :, 2] == 0.4).sum() == (s.points[0, :, 2] == 0.7).sum() == 3 * poles and (s.points < 1.0).sum() == 6 * poles
    fixed = WoundMachine.build(card, scale=2.0, box=3.0, check_only=True)
    with pytest.raises(ValueError, match="not copies"):
        MagnetState(fixed, fixed.plane())
    assert MagnetState(fixed, fixed.plane(), alike=False).same is None


def test_a_field_that_takes_from_the_magnets_is_in_balance_with_what_it_leaves(work):
    """Solved once with magnets that may lose, and once more with what they have left: the same field, and the rule of the 2-D solver takes nothing more from it."""
    from motor_ai_sim.simulation.demag import MagnetDemag
    from motor_ai_sim.simulation.static3d.magnets import MagnetState
    from types import SimpleNamespace
    s, I, m = MagnetState(work.machine, work.flat0), work.currents(0, 420.0, 60.0), work.machine
    new, sol = work._flat(0, I), work._flat(0, I, wear=s)
    assert s.points.min() == 1.0 and work.flat0.strength is None                                          # nobody has taken it yet
    left = sol.info["left"]
    assert s.take(left) and not s.take(left) and 0.0 < s.summary()["flux_lost_pct"] < 60.0
    assert np.linalg.norm(three(sol) - three(new)) > 1e-3 * np.linalg.norm(three(new))
    work.flat0.weaken(left)
    again = work._flat(0, I)
    assert three(again) == pytest.approx(three(sol), rel=1e-4) and work.torque(again) == pytest.approx(work.torque(sol), rel=1e-4)
    assert again.co_energy == pytest.approx(sol.co_energy, abs=1e-6 * abs(again.co_energy) + 1e-7)
    mats = {m.names[r.name]: SimpleNamespace(Mx=r.M[0], My=r.M[1], mu_r=r.mu_r, bh_curve=r.demag_curve) for r in m.section.regions if r.kind == "magnet"}
    B, own, tag = sol.model.slab_points(sol, 0)[0][:2][..., s.tri].reshape(2, -1), left[0].ravel().copy(), np.tile(m.sect.tri_region[s.tri], 18)
    MagnetDemag({k: np.flatnonzero(tag == k) for k in mats}, mats, None, own).update(*B)
    more = left[0].ravel() - own
    assert more.sum() < 1e-3 * (1.0 - left).sum() and more.max() < 5e-3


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


def test_a_sixth_later_the_machine_is_in_the_same_state(work):
    """Linkages and the field in the sheets, without current and with it: poles and coils are copies, what is left is the solver's tolerance.  One position
    further the field is another one, and that is seen."""
    from motor_ai_sim.simulation.static3d.sheet_loss import SheetLoss
    for load in ((), (60.0, 20.0)):
        linkages, field = work.symmetry(*load)
        assert linkages < 2e-4 and field < 2e-3, (load, linkages, field)
    q, n, start, seen = SheetLoss(work.machine, work.flat0), STEPS // 6, None, {}
    for j in (0, n, n + 1):
        start = work._flat(j, work.currents(j, 60.0, 20.0), start)
        seen[j] = SheetLoss.sample(start, q.index)
    assert q.apart(seen[0], seen[n]) < 2e-3 and q.apart(seen[0], seen[n + 1]) > 0.05 and q.samples == []
    with pytest.raises(ValueError, match="between two positions"):
        work._model(work.flat0, 0.5)


def test_a_period(work):
    r = work.period(60.0 / math.sqrt(2.0), 20.0, rpm=6000.0, ends=False, resistance=0.05)
    assert r["flat_torque"] == pytest.approx(r["flat_torque_from_linkages"], rel=0.01) and r["flat_torque"] > 0.0
    v = np.array(r["flat_voltage_phase"])
    assert v.shape == (STEPS, 3) and np.abs(v.sum(1)).max() < 0.1 * np.abs(v).max()                      # what the phases have in common: a small third harmonic
    two = work.period(60.0 / math.sqrt(2.0), 20.0, rpm=6000.0, ends=False, parallel=2)
    one = work.period(60.0 / math.sqrt(2.0), 20.0, rpm=6000.0, ends=False)
    assert two["flat_voltage_line_peak"] == pytest.approx(0.5 * one["flat_voltage_line_peak"], rel=1e-3)
    delta = work.period(60.0 / math.sqrt(2.0), 20.0, rpm=6000.0, ends=False, delta=True, closed=False)     # a delta: a phase between two terminals, without what all three share
    v = np.array(delta["flat_voltage_phase"])
    assert "loop" not in delta and v == pytest.approx(np.array(one["flat_voltage_phase"]), abs=1e-3 * np.abs(v).max())
    assert delta["flat_voltage_line_peak"] == pytest.approx(np.abs(v - v.mean(1, keepdims=True)).max()) and delta["flat_voltage_line_peak"] < 0.7 * one["flat_voltage_line_peak"]
    back = work.period(60.0 / math.sqrt(2.0), 200.0, rpm=6000.0, ends=False)                             # the current turned round: the machine brakes
    assert back["flat_torque"] < 0.0


def test_the_loop_of_a_delta_against_its_own_formula():
    """``R i + d(psi + L i) / dt = 0`` for a linkage of the harmonics 3, 9 and 15: found at once from any current, and as large as the impedance lets it be."""
    n, w, L, R = 8, 2.0 * math.pi * 400.0, 3e-4, 0.4
    t = np.arange(n) * math.pi / 3.0 / n
    psi = 2e-3 * np.cos(3.0 * t - 0.3) + 4e-4 * np.cos(9.0 * t + 1.0) + 1e-4 * np.cos(15.0 * t)
    i = round_the_delta(psi, np.zeros(n), L, R, w)
    assert round_the_delta(psi + L * i, i, L, R, w) == pytest.approx(i, abs=1e-12 * np.abs(i).max())
    whole = np.tile(np.r_[i, -i], 3)
    assert np.abs(R * whole + w * derivative(np.tile(np.r_[psi + L * i, -(psi + L * i)], 3))).max() < 1e-9 * w * 2e-3
    size = np.abs(np.fft.rfft(whole)) / (3 * n)
    assert size[3] == pytest.approx(3.0 * w * 2e-3 / math.hypot(R, 3.0 * w * L)) and size[9] == pytest.approx(9.0 * w * 4e-4 / math.hypot(R, 9.0 * w * L)) and size[1] < 1e-12


def test_a_closed_delta(work):
    """What the three phases have in common drives a current round the triangle until resistance and inductance take it up; it burns copper and the shaft pays."""
    at = dict(rpm=6000.0, ends=False, delta=True, strip_resistivity=2.4e-8)
    left_open = work.period(60.0 / math.sqrt(2.0), 20.0, closed=False, **at)
    r = work.period(60.0 / math.sqrt(2.0), 20.0, **at)
    loop, w = r["loop"], 2.0 * math.pi * 100.0 * work.machine.section.pole_pairs
    assert loop["settled"] and loop["rounds"] <= 5
    i, off = np.array([work.currents(j, 0.0, 0.0)["A"] for j in range(STEPS)]), 60.0 * LOOP_SETTLED           # what flows in the fields, and how far it may be from the current sought
    common = lambda q: w * derivative(np.array(q["flat_linkage"]).mean(1))                                  # noqa: E731
    R = loop["loss"] / (3.0 * loop["coil_rms"] ** 2)
    assert np.sqrt((i ** 2).mean()) == pytest.approx(loop["coil_rms"], abs=off) and loop["harmonics"][0][0] == 3 and loop["harmonics"][0][1] == pytest.approx(loop["coil_rms"], rel=0.05)
    assert np.abs(i).max() > 10.0 * off and np.abs(R * i + common(r)).max() < 1.5 * off * math.hypot(R, 3.0 * w * loop["L0"])
    third = lambda v: abs(np.fft.fft(v)[3]) * 2.0 / STEPS / math.sqrt(2.0)                                 # noqa: E731
    assert loop["harmonics"][0][1] == pytest.approx(third(common(left_open)) / math.hypot(R, 3.0 * w * loop["L0"]), rel=0.15)
    assert r["flat_torque"] == pytest.approx(r["flat_torque_from_linkages"], rel=0.01)
    v = np.array(r["flat_voltage_phase"]) + R * np.array([[work.currents(j, 60.0, 20.0)[p] for p in "ABC"] for j in range(STEPS)])
    assert np.abs(v.sum(1)).max() < 0.1 * 3.0 * np.abs(common(left_open)).max()                             # round the triangle the voltages add up to nothing
    with pytest.raises(ValueError, match="every position"):
        work.period(60.0 / math.sqrt(2.0), 20.0, every=2, **at)
    assert work.period(60.0 / math.sqrt(2.0), 20.0, rpm=6000.0, ends=False)["flat_torque"] == pytest.approx(left_open["flat_torque"], rel=1e-4) and work.loop is None


@pytest.mark.parametrize("die,config", [("CIANO14 30_10", "L10.yaml"), ("100 mm \u00b7 24s-28p mid-torque", "L15.yaml"), ("CIANO20 150_35 new", "L35.yaml")])
def test_the_current_stands_where_gamma_says_against_the_magnets_own_flux(card, die, config):                # noqa: ARG001 (the materials of the fixture)
    """The standing check of every quantity of a loaded machine, on 12 and on 24 slots (28 and 20 poles): in one and the same model the current is ahead of the
    magnets' own flux by 90 degrees and gamma at every position, and the torque is the one of this flux and this current.  A winding turned by a slot against
    the axis it is fed from (2026-12-26) cannot pass."""
    from motor_ai_sim.simulation.static3d.wound_machine import WoundMachine
    w = Operation(WoundMachine.build(geometry(die, config), scale=2.0, box=3.0, steps=STEPS), STEPS, flat_tol=1e-4)
    p, turn, start, psi = w.machine.section.pole_pairs, np.exp(2j * np.pi / 3.0 * np.arange(3)), None, []
    try:
        sense = w.axis[1]
        for j in range(STEPS // 6):
            start = w._flat(j, {}, start)
            psi.append(three(start))
            for gamma in (0.0, 20.0):
                i = w.currents(j, 10.0, gamma)
                ahead = np.degrees(np.angle(np.array([i[q] for q in "ABC"]) @ turn / (psi[-1] @ turn))) * sense
                assert ahead == pytest.approx(90.0 + gamma, abs=3.0), (j, gamma)
        first = np.abs(np.fft.fft(whole_period(np.array(psi), sense), axis=0)[1]).mean() * 2.0 / STEPS
        amp = 0.05 * first / (np.abs(three(w._flat(0, {"A": 1.0}, start)) - psi[0])[0])                      # a twentieth of the magnets' own flux: no saturation by it
        T = w.period(amp / math.sqrt(2.0), 0.0, ends=False)["flat_torque"]
        assert T == pytest.approx(1.5 * p * first * amp, rel=0.02)
    finally:
        w.release()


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
    assert part.max() <= 1.0 and np.array_equal(part, part[:, work.magnets.same].min(2))                 # every pole has seen everything
    weak = three(work._flat(0, {}))
    assert np.linalg.norm(weak) < np.linalg.norm(new)
    alone = work.demagnetise(300.0, 60.0, ends=False, alike=False)
    assert alone["flux_lost_pct"] < lost["flux_lost_pct"]
    work.renew()
    assert three(work._flat(0, {})) == pytest.approx(new, rel=1e-6)


@pytest.mark.parametrize("straight", [True, False])
def test_the_ends_take_more_from_the_torque_than_from_the_flux_only_because_the_sheets_saturate(card, straight):
    """The whole machine against its section.  With a straight B-H line fields add: the torque of any current loses at the ends the share the magnets' own flux
    loses there.  With the real sheets a large current takes more: the ends of the teeth carry its flux round the ends as well."""
    import yaml
    from motor_ai_sim.material_context import set_request_materials
    from motor_ai_sim.simulation.static3d.wound_machine import WoundMachine
    library = yaml.safe_load((pathlib.Path(__file__).resolve().parents[1] / "config" / "materials_library.yaml").read_text(encoding="utf-8"))["steel"]
    own = {**library["B15AHV950M"], "category": "steel", "bh_curve": [[0.0, 0.0], [1e4 / (100.0 * 4e-7 * math.pi), 1e4]]}       # past the last point the slope is that of air: far above what the bridges carry
    if straight:
        set_request_materials({"assignment": {**MATERIALS["assignment"], "stator_core": "straight", "rotor_core": "straight"}, "materials": {"straight": own}})
    try:
        w = Operation(WoundMachine.build(card, scale=2.0, box=3.0, steps=STEPS), STEPS, tol=1e-3, flat_tol=2e-5)
        idle, busy = (w.period(amp, 0.0) for amp in (0.0, 60.0))
        w.release()
    finally:
        set_request_materials(MATERIALS)
    flux = np.mean(idle["linkage_first"]) / np.mean(idle["flat_linkage_first"])
    torque = (busy["torque"] - idle["torque"]) / (busy["flat_torque"] - idle["flat_torque"])              # without the little of the cogging these few positions leave
    assert 0.9 < flux < 1.0
    if straight:
        assert torque == pytest.approx(flux, abs=0.001)
    else:
        assert 0.9 < torque < flux - 0.02


def test_a_magnet_finds_its_whole_history_in_the_other_poles(work):
    """Positions of one sixth give the rate of change of every point as a rotor solved all the way round does, until the poles meet the same field again."""
    from motor_ai_sim.simulation.losses import periodic_derivative
    from motor_ai_sim.simulation.static3d.magnets import MagnetLoss
    q, n, start, full = MagnetLoss(work.machine, 6e5), STEPS // 6, None, []
    assert len(q.later) == 7                                                                             # 14 poles: every other pole in a sixth, seven sixths to be back
    for j in range(n * len(q.later)):
        start = work._flat(j, work.currents(j, 60.0, 15.0), start)
        full.append(MagnetLoss.sample(start, q.tri, q.z))
    q.fields = full[:n]
    B, dt = np.stack(full).astype(float), 1e-4
    want, got = periodic_derivative(dt)(B)[:n], q.rates(dt)
    assert np.linalg.norm(got - want) < 0.02 * np.linalg.norm(want)
    P = q.loss(dt)
    assert len(P["steps"]) == n
    q.fields, q.later = full, q.later[:1]                                                                # the same from the whole round, no pole standing in for another
    assert q.loss(dt)["loss"] == pytest.approx(P["loss"], rel=0.01)
    # a difference between neighbouring positions is the rate half a step later, and too small: at 24 positions the sixth harmonic keeps 0.81 of its loss, the
    # slow fields around the first one almost everything
    steps = (np.roll(B, -1, axis=0) - B) / dt
    assert np.linalg.norm(steps) < 0.98 * np.linalg.norm(periodic_derivative(dt)(B))


def test_loss_in_the_magnets_falls_with_the_square_of_the_slice(work):
    from motor_ai_sim.simulation.static3d.magnets import MagnetLoss
    m = work.machine
    all4 = whole, *_rest = [MagnetLoss(m, 7.7e5, d) for d in (0.0, 1.0, 0.5, 0.25)]
    for j in range(STEPS // 6):
        s = work.at(j, work.currents(j, 40.0, 0.0))["sol"]
        for q in all4:
            q.see(s)
    P = [q.loss(1e-4)["loss"] for q in all4]
    assert P[0] > P[1] > P[2] > P[3] > 0.0
    L = m.section.stack_mm                                                                             # a stack holds a whole number of slices: what is told is the length used, not the one asked
    for asked, count in ((0.0, 1), (L / 2.4, 2), (L / 2.6, 3), (5.0 * L, 1)):
        q = MagnetLoss(m, 7.7e5, asked)
        assert (q.count, q.slice_mm) == (count, pytest.approx(L / count))
    assert whole.loss(2e-4)["loss"] == pytest.approx(0.25 * P[0], rel=1e-9)
    # the field across the shaft drives currents that a cut stops; what is left in ever thinner slices are those of the field along it, which no cut stops
    seen, part = [q.fields for q in all4], []
    for keep in ([1.0, 1.0, 0.0], [0.0, 0.0, 1.0]):
        for q, f in zip(all4, seen):
            q.fields = [b * np.array(keep, np.float32)[:, None, None, None] for b in f]
        part.append([q.loss(1e-4)["loss"] for q in all4])
    for q, f in zip(all4, seen):
        q.fields = f
    # a slice d of a magnet of the width w loses d^2 (1 - 0.63 d / w): the square is reached where the slice is thin against the magnet
    thick, thin = part[0][1] / part[0][2], part[0][2] / part[0][3]
    assert 3.0 < thick < thin < 4.0 and thin > 3.45
    assert part[1][3] == pytest.approx(part[1][2], rel=0.05) and P[3] == pytest.approx(part[0][3] + part[1][3], rel=1e-6)
    assert part[1][0] < 1e-9 * part[1][3]                                                              # over a whole magnet it has no mean: its currents come with div B = 0
    # the flux density it works with is the one of the solution
    z = np.full(1, 0.5 * (m.space.z[0] + m.space.z[1]))
    B = s.model.linear_B(s, whole.tri, z)[:, 0]
    assert np.abs(B - s.model.slab_points(s, 0)[0][:, 1][..., whole.tri]).max() < 1e-12


@pytest.mark.skipif("fork" not in __import__("multiprocessing").get_all_start_methods(), reason="no fork here")
def test_half_the_positions_and_what_is_brought_along(work):
    """Every second position is the same machine; inductances and whatever a caller wants of the fields come with the positions they were asked for."""
    full = work.period(30.0, 10.0, rpm=6000.0, magnet_sigma=6e5)
    alone = work.period(30.0, 10.0, rpm=6000.0, magnet_sigma=6e5, ends=False)                         # the section may be asked for them by itself
    assert "magnets" not in alone and alone["flat_magnets"]["loss"] == pytest.approx(full["flat_magnets"]["loss"], rel=2e-3)
    half = work.period(30.0, 10.0, rpm=6000.0, magnet_sigma=6e5, every=2, density=True, slopes=(0,), keep={"flat": {"energy": ((2,), _co_energy, 2.0)}, "whole": {"energy": (None, _co_energy, 1.0)}})
    assert half["steps"] == STEPS // 2 and half["torque_points"] == pytest.approx(full["torque_points"][::2], rel=2e-3)
    assert [sorted(e["kept"]["flat"]) for e in half["points"]] == [[], ["energy"]] and half["points"][1]["kept"]["flat"]["energy"] == pytest.approx(2.0 * half["points"][1]["flat"]["co_energy"])
    assert all(e["kept"]["whole"]["energy"] == pytest.approx(e["whole"]["co_energy"]) for e in half["points"])
    for k in ("flat", "whole"):
        L = half["points"][0][k]["slope"]
        assert "slope" not in half["points"][1][k] and np.abs(L - L.T).max() < 5e-3 * np.abs(L).max() and np.linalg.eigvalsh(0.5 * (L + L.T))[-2] > 0.0
    # the picture of the magnets holds the watts of the loss, on every pole the same
    m, s = half["magnets"], work.machine.space
    h = np.diff(s.z[: m["density"].shape[0] + 1])
    assert 2.0 * work.machine.section.n_sectors * float(h @ m["density"] @ s.area[m["triangles"]]) == pytest.approx(m["loss"], rel=1e-9)
    assert m["map_before_scaling"] == pytest.approx(m["loss"], rel=0.1) and m["currents"].shape == (3,) + m["density"].shape
    of = work.machine.sect.tri_region[m["triangles"]]
    each = [float(h @ m["density"][:, of == r] @ s.area[m["triangles"][of == r]]) for r in np.unique(of)]
    assert min(each) == pytest.approx(max(each), rel=1e-6)
    with pytest.raises(ValueError, match="whole number"):
        work.period(30.0, every=3)
    with pytest.raises(ValueError, match="not among those solved"):
        work.period(30.0, every=2, slopes=(1,), ends=False)


def _co_energy(sol, times):
    return times * sol.co_energy


def test_a_listener_may_end_a_period(card):
    """What the page does on Cancel: the exception comes through at once and nothing goes on, one process or several (in a process of its own, as below).
    With several of them the mesher is gone before they begin: its memory is a part of theirs."""
    import json
    import subprocess
    import sys
    code = """
import json, multiprocessing, sys
from motor_ai_sim.material_context import set_request_materials
from motor_ai_sim.simulation import gmsh_worker as W
from motor_ai_sim.simulation.static3d.operation import Operation
from motor_ai_sim.simulation.static3d.wound_machine import WoundMachine
set_request_materials({"assignment": {"stator_core": "B15AHV950M", "rotor_core": "B15AHV950M", "magnet": "F52SH_120C", "shaft": "Aluminium_6061"}, "materials": {}})
class Enough(Exception): pass
mesher = lambda: W._persistent._proc is not None and W._persistent._proc.poll() is None
out = []
for k in (2, 1):
    m, seen = WoundMachine.build(json.loads(sys.argv[1]), scale=2.5, box=2.0, steps=12), []
    out.append(mesher())
    w = Operation(m, 12, tol=3e-3, workers=k)
    def step(number, misfit):
        seen.append(mesher())
        if len(seen) > 2: raise Enough
    w.on_step = step
    try: w.period(10.0); out.append("went on")
    except Enough: out.append(seen)
    w.release(); m.release(); out.append(len(multiprocessing.active_children()))
print("RESULT" + json.dumps(out))
"""
    q = subprocess.run([sys.executable, "-c", code, json.dumps(card, default=float)], capture_output=True, text=True, timeout=600)
    line = [v for v in q.stdout.splitlines() if v.startswith("RESULT")]
    assert line and json.loads(line[0][6:]) == [True, [False] * 3, 0, True, [True] * 3, 0], (line, q.stderr[-1500:])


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
