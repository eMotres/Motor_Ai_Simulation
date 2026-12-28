# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""A machine at work: its rotor taken through an electrical period with the currents that belong to every position.

    w = Operation(WoundMachine.build(geo, steps=48), 48, workers=4)
    r = w.period(current_rms=48.9, gamma_deg=20.0, rpm=4000.0)     # current of one coil
    r["torque"], r["linkage"], r["voltage_line_peak"]
    lost = w.demagnetise(70.0, 20.0)                               # the magnets after the peak load; period() then runs with what is left
    w.release()

Conventions are those of the 2-D solver: the rotor turns counter-clockwise, ``gamma`` counts from the q axis against the direction of the magnets' flux (positive:
the current weakens the magnets), phase B follows A by 120 degrees.  The d axis is not a table: it is where the magnets' own linkages point.

One third of half a period is computed.  60 electrical degrees later the machine is in the same state again, with the phases changed over and the sign
turned, because the winding is symmetric; :meth:`Operation.symmetry` checks this on the section, for every winding anew.

``workers`` > 1: neighbouring positions go to a process of their own, which keeps its solutions as starts for the next time.  The processes are forked, so
nothing may have been solved in the parent before (the direct solver's threads do not survive a fork); where there is no fork, one process does everything."""
from __future__ import annotations

import math
import multiprocessing
import os
import threading
import time
from multiprocessing.connection import wait
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

from .magnets import MagnetLoss, MagnetState, same_places
from .omega import OmegaModel, OmegaSolution, in_the_plane
from . import shaft_loss, sheet_loss
from .rotation import torque, turning_field
from .shaft_loss import ShaftLoss
from .sheet_loss import SheetLoss
from .slot_loss import SlotLoss
from .strip_coil import coil_angles_deg
from .strip_loss import StripLoss
from .wound_machine import WoundMachine

__all__ = ["Operation", "whole_period", "derivative", "round_the_delta"]

_E3 = np.exp(2j * np.pi / 3.0 * np.arange(3))
PHASES = ("A", "B", "C")
#: eddy currents that take their power partly from the terminals and partly from the rotor, by the names their fields are brought under
EDDIES = ("slots", "magnets", "shaft")
#: a current round a closed delta that changes by less than this part of the coil's current is settled, and how many rounds it may take
LOOP_SETTLED, LOOP_ROUNDS = 2e-3, 8


def whole_period(sixth: np.ndarray, sense: int = 1) -> np.ndarray:
    """Phase values ``(n, 3)`` over 60 electrical degrees -> ``(6 n, 3)`` over the period: ``A(t + 60) = -B(t)`` and so on; ``sense`` = -1 for the phases in the
    order A, C, B."""
    out, turn = [np.asarray(sixth, float)], [1, 2, 0] if sense > 0 else [2, 0, 1]
    for _ in range(5):
        out.append(-out[-1][:, turn])
    return np.concatenate(out)


def derivative(v: np.ndarray) -> np.ndarray:
    """``dv / d angle`` [per electrical radian] of values sampled over exactly one period, by their Fourier series."""
    n = len(v)
    k = np.fft.fftfreq(n, 1.0 / n)
    if n % 2 == 0:
        k[n // 2] = 0.0
    return np.fft.ifft(1j * k.reshape((-1,) + (1,) * (np.ndim(v) - 1)) * np.fft.fft(v, axis=0), axis=0).real


def round_the_delta(zero: np.ndarray, was: np.ndarray, L0: float, R: float, w: float) -> np.ndarray:
    """The current that closes the loop of the three phases of a delta, in every coil alike, at the positions of a sixth: ``R i + d psi0 / dt = 0``.  ``zero`` = the
    linkage all phases have in common [Wb] while ``was`` flowed [A], ``L0`` its inductance [H], ``R`` the resistance of the coils of a phase in series [Ohm], ``w``
    the electrical angular frequency [1/s].  The common part turns its sign every 60 degrees: it holds the harmonics 3, 9, 15 ... and no others."""
    n = len(zero)
    p, i = (np.fft.rfft(np.r_[v, -np.asarray(v)]) for v in (zero, was))
    jw = 3j * w * np.arange(n + 1)
    out = np.zeros(n + 1, complex)
    out[1:n] = -jw[1:n] * (p[1:n] - L0 * i[1:n]) / (R + jw[1:n] * L0)
    return np.fft.irfft(out, 2 * n)[:n]


def _end_with_parent(for_good: bool) -> None:
    """The process that asked for the work is gone, killed for its memory, say: nobody would ever end its workers, and they hold some GB each.  The kernel sees
    to it even inside a long solve, when the thread that forked is the main one (``for_good``); another thread may end long before its process does."""
    from motor_ai_sim.process_guard import die_with
    parent = multiprocessing.parent_process()
    if for_good:
        die_with(parent.pid)

    def wait_for_it() -> None:
        parent.join()
        os._exit(4)

    threading.Thread(target=wait_for_it, daemon=True).start()


def _serve(pipe, op: "Operation", for_good: bool = False) -> None:
    """A worker: does what it is asked on its own copy of the machine until it is sent ``None``."""
    _end_with_parent(for_good)
    op.workers, op._crew = 1, []
    op._tell = lambda *a: pipe.send(("tell", a))
    op._watch_steps(lambda *a: pipe.send(("step", a)))
    while True:
        job = pipe.recv()
        if job is None:
            return
        try:
            pipe.send(("done", getattr(op, job[0])(*job[1:])))
        except Exception as exc:                                                              # the parent raises it again
            pipe.send(("failed", "%s: %s" % (type(exc).__name__, exc)))


class Operation:
    """One machine at any position of its rotor.  Positions are numbered in steps: ``steps`` of them make an electrical period."""

    def __init__(self, machine: WoundMachine, steps: int, *, tol: float = 3e-3, flat_tol: float = 1e-4, max_newton: int = 60, workers: int = 1):
        if machine.ring is None:
            raise ValueError("build the machine with steps=%d: its rotor cannot be turned" % steps)
        r, p = machine.ring, machine.section.pole_pairs
        edges = r.cells * r.sectors
        if edges % (p * steps):
            raise ValueError("a ring of %d edges cannot make %d steps in each of %d periods" % (edges, steps, p))
        if steps % 6:
            raise ValueError("the number of steps must be a multiple of 6")
        self.machine, self.steps, self.edges = machine, int(steps), edges // (p * steps)
        self.tol, self.flat_tol, self.max_newton = float(tol), float(flat_tol), int(max_newton)
        self.flat0 = machine.plane()
        self.share = turning_field(machine.sect, machine.section)
        self.names = list(machine.drive)
        self._kept: Dict[int, Tuple[Optional[OmegaSolution], OmegaSolution, Any]] = {}        #: position -> the last solution there, whole and section, and its load
        self._around: Dict[int, Tuple[OmegaSolution, Optional[OmegaSolution]]] = {}         #: position -> what was solved last there, for the inductances
        self._flats: Dict[int, OmegaSolution] = {}                                             #: position -> the section solved last there, for what the changing currents do to it
        self._slopes: Dict[int, Tuple[OmegaSolution, Dict[Any, Any]]] = {}                    #: the machine linearised, for the harmonics of currents in sheets and shaft
        self._axis: Optional[Tuple[float, int]] = None
        self.loop: Optional[np.ndarray] = None                                                #: what flows round a closed delta, in every coil alike, at the positions of a sixth [A]
        self.magnets: Optional[MagnetState] = None                                            #: what the magnets have lost; None = as new
        self.workers = min(int(workers), self.steps // 6) if "fork" in multiprocessing.get_all_start_methods() else 1
        self._crew: List[Tuple[Any, Any]] = []
        self._tell: Callable[..., None] = lambda *a: None
        self.on_step: Optional[Callable[[int, float], None]] = None                           #: told the number and the misfit of every Newton step with ends; it may raise
        self.on_results: Optional[Callable[[float], None]] = None                             #: told how much of the work behind the last field of a period is done, 0 to 1; it may raise
        self.steel: Dict[str, SheetLoss] = {}                                                 #: the fields in the sheets of the last period, for pictures
        self.copper: Tuple[Optional[SlotLoss], Optional[StripLoss]] = (None, None)            #: the same of the strips, in the stack and in the end turns

    # ── positions ──
    def _model(self, base: OmegaModel, j: int) -> OmegaModel:
        if j != int(j):
            raise ValueError("position %r lies between two positions of this mesh: only whole steps can be solved" % (j,))
        return base.turned(base.space.with_slip(self.machine.ring.ties(self.edges * int(j))))

    def _flat(self, j: int, currents: Dict[str, float], start: Optional[OmegaSolution] = None, slope: bool = False, wear: Optional[MagnetState] = None) -> OmegaSolution:
        mod = self._model(self.flat0, j)
        sol = mod.solve(currents, tol=self.flat_tol, max_newton=self.max_newton, start=None if start is None else mod.beginning(start), wear=wear)
        if slope:
            sol.info["slope"] = mod.incremental(sol)
        mod.release()                                                                       # matrices and factors; the solution keeps the elements
        return sol

    def linkage(self, sol: OmegaSolution) -> np.ndarray:
        return np.array([sol.linkage[n] for n in self.names])

    def torque(self, sol: OmegaSolution) -> float:
        return torque(sol, self.share)

    @property
    def axis(self) -> Tuple[float, int]:
        """``(angle, sense)``: where the magnets' linkages point in the plane of the phases at position 0 [rad], and the direction this angle takes when the
        rotor turns counter-clockwise."""
        if self._axis is None:
            self._axis = self._ask([("_find_axis",)])[0]
            if self._crew:
                self._ask([("_take_axis", self._axis)] * len(self._crew))
        return self._axis

    def _find_axis(self) -> Tuple[float, int]:
        a = self._flat(0, {})
        b = self._flat(1, {}, a)
        va, vb = (complex(self.linkage(q)[:3] @ _E3) for q in (a, b))
        return float(np.angle(va)), 1 if (vb * np.conj(va)).imag > 0.0 else -1

    def _take_axis(self, axis: Tuple[float, int]) -> None:
        self._axis = axis

    def _take_loop(self, loop: Optional[np.ndarray]) -> None:
        self.loop = loop

    def _driven(self, j: int, amplitude: float, gamma_deg: float) -> Dict[str, float]:
        a0, sense = self.axis
        te = a0 + sense * (0.5 * math.pi + math.radians(gamma_deg) + 2.0 * math.pi * j / self.steps)
        return {n: float(amplitude * math.cos(te - 2.0 * math.pi * k / 3.0)) for k, n in enumerate(PHASES)}

    def currents(self, j: int, amplitude: float, gamma_deg: float) -> Dict[str, float]:
        """Current of one coil of every phase [A] at position ``j``: ``amplitude`` at ``gamma`` from the q axis, and what flows round a closed delta (:attr:`loop`)."""
        more = 0.0
        if self.loop is not None:
            sixth, at = divmod(j, self.steps // 6)
            more = float(self.loop[at]) * (-1.0) ** sixth
        return {n: i + more for n, i in self._driven(j, amplitude, gamma_deg).items()}

    def symmetry(self, amplitude: float = 0.0, gamma_deg: float = 0.0) -> Tuple[float, float]:
        """By how much the section 60 degrees later differs from what the symmetry says, at this current: its linkages, as a part of the largest one, and the
        flux density in its sheets (:meth:`sheet_loss.SheetLoss.apart`).  The field sees what the linkages of the phases do not: a coil of the wrong phase
        elsewhere, poles that are not alike."""
        self.axis
        return self._ask([("_symmetry", amplitude, gamma_deg)])[0]

    def _symmetry(self, amplitude: float, gamma_deg: float) -> Tuple[float, float]:
        n, sheets = self.steps // 6, SheetLoss(self.machine, self.flat0)
        a, b = (self._flat(j, self.currents(j, amplitude, gamma_deg) if amplitude else {}) for j in (0, n))
        want = whole_period(self.linkage(a)[None, :3], self.axis[1])[1]
        return (float(np.abs(self.linkage(b)[:3] - want).max() / np.abs(want).max()), sheets.apart(*(SheetLoss.sample(q, sheets.index) for q in (a, b))))

    def at(self, j: int, currents: Dict[str, float], *, ends: bool = True, slope: bool = False, load: Any = None, wear: Optional[MagnetState] = None) -> Dict[str, Any]:
        """The machine at position ``j``: ``flat`` (the section over the length of the stack) and, with ``ends``, the whole one.  The start is the solution at
        the nearest position there is with the same ``load`` (any name for it); the first one with a load starts from its section without ends.  ``slope``:
        ``info["slope"]`` of both holds ``d linkage / d current`` around the solved state.  ``wear``: the magnets may lose remanence in the field of the whole one
        (without ends: of the section)."""
        t = time.perf_counter()
        order = sorted(self._kept, key=lambda k: (self._kept[k][2] != load, abs(k - j), k))
        flat = self._flat(j, currents, self._kept[order[0]][1] if order else None, slope, None if ends else wear)
        out: Dict[str, Any] = {"position": j, "currents": dict(currents), "flat": flat, "seconds_flat": time.perf_counter() - t}
        near = next((self._kept[k] for k in order if self._kept[k][0] is not None), None)
        if ends:
            t = time.perf_counter()
            mod = self._model(self.machine.model, j)
            x = mod.above(flat) if near is None or near[2] != load else mod.beginning(*near[:2], flat)
            sol = mod.solve(currents, tol=self.tol, max_newton=self.max_newton, start=x, wear=wear)
            if slope:
                sol.info["slope"] = mod.incremental(sol, tol=1e-3)                          # the error of the inductance is the square of this
            mod.release()
            self._kept[j] = (sol, flat, load)
            out.update(sol=sol, seconds=time.perf_counter() - t)
        elif near is None:
            self._kept[j] = (None, flat, load)
        return out

    # ── the workers ──
    def _ask(self, jobs: Sequence[Tuple[Any, ...]], watch: Optional[Callable[..., None]] = None) -> List[Any]:
        """Method names with their arguments, one per worker, done side by side; ``watch`` gets what they tell on the way."""
        if self.workers <= 1:
            self._tell = watch or (lambda *a: None)
            self._watch_steps(self.on_step)
            return [getattr(self, q[0])(*q[1:]) for q in jobs]
        if not self._crew:
            from motor_ai_sim.simulation import gmsh_worker
            gmsh_worker.stop()                               # the meshes are made: its memory is one of the shares given out now (field3d.settings.limits)
            ctx = multiprocessing.get_context("fork")
            for _ in range(self.workers):
                here, there = ctx.Pipe()
                p = ctx.Process(target=_serve, args=(there, self, threading.current_thread() is threading.main_thread()), daemon=True)
                p.start()
                there.close()
                self._crew.append((here, p))
        pipes = {}
        for i, q in enumerate(jobs):
            self._crew[i][0].send(q)
            pipes[self._crew[i][0]] = i
        out, wrong = [None] * len(jobs), None
        try:
            while pipes:
                for c in wait(list(pipes)):
                    try:
                        kind, what = c.recv()
                    except EOFError:
                        kind, what = "failed", "a worker died (memory?)"
                    if kind in ("tell", "step"):
                        told = watch if kind == "tell" else self.on_step
                        if told is not None:
                            told(*what)
                        continue
                    i = pipes.pop(c)
                    if kind == "done":
                        out[i] = what
                    else:
                        wrong = wrong or what
        except BaseException:                                                                 # the listener wants no more: they are in the middle of something
            for _c, p in self._crew:
                p.terminate()
            raise
        if wrong:
            raise RuntimeError(wrong)
        return out

    def _watch_steps(self, told: Optional[Callable[[int, float], None]]) -> None:
        if self.machine.model is not None:
            self.machine.model.watch = told

    def _shares(self, js: Sequence[int]) -> List[List[int]]:
        return [q.tolist() for q in np.array_split(np.asarray(js, int), max(self.workers, 1)) if q.size]

    # ── the magnets ──
    def demagnetise(self, current_rms: float, gamma_deg: float = 0.0, *, ends: bool = True, passes: int = 20, tol: float = 2e-5, alike: bool = True,
                    watch: Optional[Callable[..., None]] = None) -> Dict[str, Any]:
        """The magnets, as new, under this load until they stop losing: the rotor goes through the positions again and again, and every field may take from them
        (:class:`magnets.MagnetState`).  They stay as they are afterwards; :meth:`renew` takes it back.

        A round that takes less than ``tol`` of all remanence is the last one.  ``settled`` = ``False``: they were still losing after ``passes`` rounds (magnets
        far beyond the end of their curve); ``last_round_pct`` says how much."""
        told = None if watch is None else (lambda j, e: watch(j, e["lost_pct"], e.get("seconds", e["seconds_flat"])))
        self._open_loop()
        return self._rounds(range(self.steps // 6), math.sqrt(2.0) * float(current_rms), gamma_deg, ends, told, wear=(passes, tol, alike))[1]

    def _rounds(self, js: Sequence[int], amp: float, gamma_deg: float, ends: bool, watch: Optional[Callable[..., None]], wanted: Any = None, keep: Any = None,
                slopes: Sequence[int] = (), wear: Optional[Tuple[int, float, bool]] = None,
                loop: Optional[Dict[str, float]] = None) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]:
        """The positions ``js`` once, or with ``wear`` = (most rounds, ``tol``, ``alike``), as in :meth:`demagnetise`, until the magnets are settled, and with ``loop``
        = the ``w``, ``R`` and ``L0`` of :func:`round_the_delta` until the current round the delta is: what comes back is of the last round, whose fields are those of
        the settled state.  Beside it what the magnets have lost; ``loop`` takes up what became of the current."""
        at = tuple(slopes) or (tuple(js[:1]) if loop is not None and ends else ())
        self.axis                                                                             # where it points is asked here, while the magnets are new: a worker that asks itself no longer tells

        def go(*worn: Any) -> List[Any]:
            return self._ask([("_through", q, amp, gamma_deg, ends, wanted or {}, keep or {}, at, *worn) for q in self._shares(js)], watch)

        if wear is None and loop is None:
            return [e for q in go() for e in q[0]], None
        passes, tol, alike = wear or (0, 0.0, True)
        state = None
        if wear is not None:
            self.renew()
            state = MagnetState(self.machine, self.machine.model if ends else self.flat0, alike=alike)
        fell, moved = 0.0, 0.0
        for used in range(1, max(passes, LOOP_ROUNDS if loop is not None else 1) + 1):
            before = 1.0 if state is None else state.left()
            got = go() if state is None else go(state.points, alike)
            points = [e for q in got for e in q[0]]
            if state is not None:
                for _points, left in got:
                    state.take(left)
                fell = before - state.left()
            if loop is not None:
                if ends and used == 1:                                                        # the end turns have a part in it: asked at one position, around what was just solved there
                    around = self._ask([("_inductances", [j for j in q if j == at[0]]) for q in self._shares(js)])
                    loop["L0"] = next(float(L[:3, :3].sum()) / 3.0 for q in around for _j, k, L in q if k == "whole")
                moved = self._close_loop(points, "whole" if ends else "flat", loop, amp)
            if fell <= tol and moved <= LOOP_SETTLED:
                break
        if loop is not None:
            loop.update(rounds=used, settled=moved <= LOOP_SETTLED, last_round_pct=100.0 * moved)
        if state is None:
            return points, None
        self.magnets = state
        self._everybody("_weaken", state.strength, ends)
        return points, dict(state.summary(), passes=used, settled=fell <= tol, last_round_pct=100.0 * fell)

    # ── a closed delta ──
    def _open_loop(self) -> None:
        if self.loop is not None:
            self._everybody("_take_loop", None)

    def _close_loop(self, points: Sequence[Dict[str, Any]], which: str, loop: Dict[str, float], amp: float) -> float:
        """The next current round the delta from the linkages of a round, and by how much it differs from the last one, as a part of the coil's current.  One that
        hardly differs is not solved again: the fields are those of the old one, ``loop["i"]`` is the new one."""
        zero = np.array([np.mean(e[which]["linkage"][:3]) for e in points])
        was = np.zeros(len(zero)) if self.loop is None else self.loop
        before = loop.get("before")
        if before is not None and np.abs(was - before[0]).max() > 0.0:                        # what the last change of the current really did to the linkage
            d = was - before[0]
            seen = float(d @ (zero - before[1]) / (d @ d))
            loop["L0"] = seen if 0.5 < seen / loop["L0"] < 2.0 else loop["L0"]
        loop["before"] = (was.copy(), zero)
        loop["i"] = new = round_the_delta(zero, was, loop["L0"], loop["R"], loop["w"])
        moved = float(np.abs(new - was).max() / max(amp, np.abs(new).max(), 1e-30))
        if moved > LOOP_SETTLED:
            self._everybody("_take_loop", new)
        return moved

    def _common_inductance(self, js: Sequence[int], amp: float, gamma_deg: float) -> float:
        """Of the section, all coils of a phase in series: the linkage every phase gets of one ampere more in all of them [H]."""
        return float(np.mean([self._flat(j, self.currents(j, amp, gamma_deg), slope=True).info["slope"][:3, :3].sum() / 3.0 for j in js]))

    def _weaken(self, strength: Optional[np.ndarray], ends: bool) -> None:
        if ends:
            self.machine.model.weaken(strength)
            self.flat0.weaken(None if strength is None else in_the_plane(strength, 0))        # the lowest slab is the middle of the stack
        else:
            self.flat0.weaken(strength)

    def _everybody(self, name: str, *args: Any) -> None:
        self._ask([(name, *args)] * max(len(self._crew), 1))
        if self._crew:
            getattr(self, name)(*args)

    def renew(self) -> None:
        """Magnets as new."""
        if self.magnets is not None or self.flat0.strength is not None:
            self._everybody("_weaken", None, self.machine.model is not None)
        self.magnets = None

    def remagnetise(self, section: Any) -> None:
        """The magnets of ``section``, the same machine with another card or at another temperature, as new.  What was solved last stays the start of what comes."""
        if self._crew or self.workers <= 1:
            self._everybody("_take_magnets", section)
        else:                                                                                 # the processes are not there yet: they will be copies of this one
            self._take_magnets(section)
        self.magnets = None

    def _take_magnets(self, section: Any) -> None:
        told = None if self.machine.model is None else self.machine.model.watch
        self.machine.release()
        self.flat0.release()
        self.machine = self.machine.with_magnets(section)
        self.flat0, self._axis = self.machine.plane(), None
        self._watch_steps(told)

    # ── a period ──
    def period(self, current_rms: float, gamma_deg: float = 0.0, *, rpm: float = 0.0, parallel: int = 1, ends: bool = True, resistance: float = 0.0,
               watch: Optional[Callable[..., None]] = None, magnet_sigma: float = 0.0, slice_mm: float = 0.0, sheets: bool = False,
               shaft_sigma: float = 0.0, strip_resistivity: float = 0.0, every: int = 1, slopes: Sequence[int] = (), keep: Optional[Dict[str, Dict[str, Tuple[Any, ...]]]] = None,
               density: bool = False, wear: bool = False, delta: bool = False, closed: bool = True) -> Dict[str, Any]:
        """The machine over a period.  ``current_rms`` of one COIL [A]; ``parallel`` paths of the winding, ``resistance`` of a phase between terminal and star
        [Ohm].  Torque [N m], linkages of a phase at its terminals [Wb], voltages [V]; ``flat_*`` are the same without ends.

        ``delta``: the phases stand between two terminals each and not between a terminal and the star.  Their common voltage drives a current round the closed
        triangle: it is found, flows with the others and is told in ``loop``; ``closed`` = False leaves it out.

        ``sheets``: the loss in the sheets (:class:`sheet_loss.SheetLoss`), with ends also that of the currents in their plane, held off by their own field.
        ``magnet_sigma`` [S/m]: the loss in the magnets, whole or in slices of
        ``slice_mm`` along the shaft (:class:`magnets.MagnetLoss`).  ``shaft_sigma`` [S/m]: the loss in the shaft, whose currents hold off the field that drives them
        (:class:`shaft_loss.ShaftLoss`).  ``strip_resistivity`` [Ohm m]: what the strips lose beyond their plain resistance, ``slots`` in
        the stack (:class:`slot_loss.SlotLoss`) and ``strips`` in the end turns (:class:`strip_loss.StripLoss`; beside it ``plain``, the loss of an even current there).

        In ``slots``, ``magnets`` and ``shaft`` the entry ``rotor_share`` is the part of the loss that brakes the rotor; the torque knows nothing of it
        (:mod:`slot_loss`).

        ``every``: only every so many-th position.  ``slopes``: positions at which the incremental inductances are made, once, around what was solved last there:
        ``points[..]["whole"]["slope"]``.
        ``keep`` = ``{"flat" | "whole": {name: (positions or None for all, function, arguments after the solution ...)}}``: more to bring from the fields, in
        ``points[..]["kept"]``.  ``density``: the losses of the sheets also per volume, in ``magnets`` the maps of :meth:`magnets.MagnetLoss.maps`, and in ``slots``
        and ``strips`` the ``currents`` of every harmonic, whose places are those of :attr:`copper`.

        ``wear``: the magnets start as new and may lose remanence under this very load.  The rotor goes round until they are settled, and everything is of the last
        round; ``lost`` says what they have lost (as :meth:`demagnetise`), and they stay so."""
        n, p = self.steps // 6, self.machine.section.pole_pairs
        if n % every:
            raise ValueError("every %d-th of the %d positions of a sixth is not a whole number of them" % (every, n))
        amp = math.sqrt(2.0) * float(current_rms)
        eddy = MagnetLoss(self.machine, magnet_sigma, slice_mm) if magnet_sigma > 0.0 and rpm else None
        steel = {"flat": SheetLoss(self.machine, self.flat0)} if sheets and rpm else {}
        if steel and ends:
            steel["whole"] = SheetLoss(self.machine)
        js = list(range(0, n, every))
        wanted = {"flat": {}, "whole": {}}
        for k, m in steel.items():
            wanted[k]["sheets"] = (js, SheetLoss.sample, m.index)
        if eddy is not None:
            wanted["flat"]["magnets"] = (js, MagnetLoss.plane, eddy.tri)
            if ends:
                wanted["whole"]["magnets"] = (None, MagnetLoss.sample, eddy.tri, eddy.z)
        shafts = {k: ShaftLoss(self.machine, shaft_sigma, m) for k, m in (("flat", self.flat0), ("whole", None)) if k == "flat" or ends} if shaft_sigma > 0.0 and rpm else {}
        for k, m in shafts.items():
            wanted[k]["shaft"] = (js, ShaftLoss.sample, *m.place)
        strips = StripLoss(self.machine, strip_resistivity) if strip_resistivity > 0.0 and rpm and ends else None
        if strips is not None:
            wanted["whole"]["strips"] = (js, StripLoss.sample, *strips.points)
        slots, answer = {}, {}
        if strip_resistivity > 0.0 and rpm:
            slots = {k: SlotLoss(self.machine, strip_resistivity, m) for k, m in (("flat", self.flat0), ("whole", None)) if k == "flat" or ends}
        for k, m in slots.items():
            wanted[k]["slots"], wanted[k]["answer"] = (js, SlotLoss.sample, *m.points), (js[:1], SlotLoss.iron)
        if not set(slopes) <= set(js):
            raise ValueError("inductances at positions %s, which are not among those solved" % sorted(set(slopes) - set(js)))
        self._open_loop()
        loop = None
        if delta and closed and rpm:
            if every > 1:
                raise ValueError("the current round a closed delta needs every position")
            coil = self.machine.coil
            loop = {"w": 2.0 * math.pi * rpm / 60.0 * p, "R": strip_resistivity * coil.copper_volume() * len(coil_angles_deg(self.machine.section.geo)) / 3.0 * 1e3
                    / (coil.strip_w * coil.strip_h) ** 2}                                       # of all coils of a phase in series, mm3 and mm4
            loop["L0"] = self._ask([("_common_inductance", sorted({0, n // 3, 2 * n // 3}), amp, gamma_deg)])[0]
            if ends:                                                                        # the section finds most of it, for little
                self._rounds(js, amp, gamma_deg, False, None, loop=loop)
                loop.pop("before")
        points, lost = self._rounds(js, amp, gamma_deg, ends, watch, wanted, keep, slopes, (20, 2e-5, True) if wear else None, loop)
        asked = {k: wanted["flat"][k][1:] for k in EDDIES if k in wanted["flat"]}
        if amp and asked:                                                                     # who pays for the eddy currents: asked of the section
            push = [e for got in self._ask([("_pushed", q, amp, gamma_deg, asked) for q in self._shares(js)]) for e in got]
            for k, m in (("slots", slots.get("flat")), ("magnets", eddy), ("shaft", shafts.get("flat"))):
                if m is not None:
                    m.pushed = [e[k] for e in push]
        told = self.on_results or (lambda part: None)
        told(0.0)
        cur = [self.currents(j, amp, gamma_deg) for j in range(0, self.steps, every)]
        for e in points:
            f = e.pop("fields")
            for k, m in slots.items():
                m.samples.append(f[k]["slots"])
                answer[k] = f[k].get("answer", answer.get(k))
            if eddy is not None:
                eddy.flat.append(f["flat"]["magnets"])
                if ends:
                    eddy.fields.append(f["whole"]["magnets"])
            if strips is not None and "strips" in f["whole"]:
                strips.samples.append(f["whole"]["strips"])
            for k, m in steel.items():
                if "sheets" in f[k]:
                    m.samples.append(f[k]["sheets"])
            for k, m in shafts.items():
                m.fields.append(f[k]["shaft"])
        if slopes:
            for got in self._ask([("_inductances", [j for j in q if j in slopes]) for q in self._shares(js)]):
                for j, k, M in got:
                    points[js.index(j)][k]["slope"] = M
            told(0.3)
        amps = np.array([[c[q] for q in PHASES] for c in cur])
        out = {"steps": self.steps // every, "current_coil_rms": float(current_rms), "gamma_deg": float(gamma_deg), "rpm": float(rpm), "parallel": int(parallel), "points": points,
               "axis_deg": math.degrees(self.axis[0]), "sense": self.axis[1], **({"lost": lost} if wear else {})}
        if loop is not None:
            i = loop["i"]
            each = np.abs(np.fft.rfft(np.r_[i, -i]))[1::2] / n / math.sqrt(2.0)
            out["loop"] = {"coil_rms": float(np.sqrt((i ** 2).mean())), "harmonics": [(3 * (2 * k + 1), float(v)) for k, v in enumerate(each)], "L0": loop["L0"],
                           "loss": 3.0 * loop["R"] * float((i ** 2).mean()), **{k: loop[k] for k in ("rounds", "settled", "last_round_pct")}}
        out.update({"flat_" + k: v for k, v in self._results([e["flat"] for e in points], amps, rpm, parallel, resistance, delta).items()})
        if ends:
            out.update(self._results([e["whole"] for e in points], amps, rpm, parallel, resistance, delta))
        if eddy is not None:
            seconds = 60.0 * every / (rpm * p * self.steps)
            out["flat_magnets"] = eddy.section(seconds)
        if eddy is not None and ends:
            if density:
                s, sect, sec = self.machine.space, self.machine.sect, self.machine.section
                levels = s.z[s.z < 0.5e-3 * sec.stack_mm * (1.0 + 1e-9)]
                P, J, out["magnets"] = eddy.maps(seconds, levels, same_places(s, sect, sec, eddy.tri))
                out["magnets"].update(density=P, currents=J, triangles=eddy.tri)
            else:
                out["magnets"] = eddy.loss(seconds)
            out["magnets"]["rotor_share"] = out["flat_magnets"]["rotor_share"]
        for k, m in steel.items():
            out["sheets" if k == "whole" else "flat_sheets"] = m.loss(rpm / 60.0 * p, **({"density": density, "own": lambda tasks: self._own_field(js, "sheets", tasks)}
                                                                                         if k == "whole" else {}))
        told(0.7)
        for k, m in shafts.items():
            own = (lambda q, power, tasks, k=k: self._own_field(js, k, tasks, q, power))
            out["shaft" if k == "whole" else "flat_shaft"] = m.loss(rpm / 60.0 * p, own, **({"like": out["flat_shaft"], "density": density} if k == "whole" else {"harmonics": 8}))
        if "shaft" in out:
            out["shaft"]["rotor_share"] = out["flat_shaft"]["rotor_share"]
        if steel or shafts:
            self._everybody("_drop_slopes")
        told(0.95)
        for k, m in slots.items():
            out["slots" if k == "whole" else "flat_slots"] = m.loss(rpm / 60.0 * p, answer[k], currents=density and k == "whole")
        if slots:                                                                             # without current the rotor pays for all of it
            q = out["flat_slots"]
            q["rotor_share"] = q["from_the_rotor"] / q["loss"] if amp else 1.0
        if "slots" in out:
            out["slots"]["rotor_share"] = out["flat_slots"]["rotor_share"]
        if strips is not None:
            coil = self.machine.coil
            out["strips"] = dict(strips.loss(rpm / 60.0 * p, currents=density), plain=strip_resistivity * float(current_rms) ** 2 * 2.0 * float(strips.length.sum()) * coil.turns * strips.coils
                                 / (coil.strip_w * coil.strip_h * 1e-6))
        self.steel, self.copper = steel, (slots.get("whole"), strips)
        return out

    def _through(self, js: Sequence[int], amp: float, gamma_deg: float, ends: bool, wanted: Dict[str, Dict[str, Tuple[Any, ...]]],
                 keep: Dict[str, Dict[str, Tuple[Any, ...]]], slopes: Sequence[int], left: Optional[np.ndarray] = None, alike: bool = True) -> Tuple[List[Dict[str, Any]], Any]:
        """The positions ``js`` one after the other; ``wanted``, ``keep``: what to bring of the fields, see :meth:`period`.  With ``left``, what the magnets still
        have in every point, every field may take more of it: it comes back beside the points."""
        out, state = [], None
        if left is not None:
            state = MagnetState(self.machine, self.machine.model if ends else self.flat0, alike=alike)
            state.points[:] = left
            self._weaken(state.strength, ends)
        for j in js:
            q = self.at(j, self.currents(j, amp, gamma_deg), ends=ends, load=(amp, gamma_deg), wear=state)
            if j in slopes:
                self._around[j] = (q["flat"], q.get("sol"))
            if amp and any(k in wanted.get("flat", {}) for k in EDDIES):
                self._flats[j] = q["flat"]
            e = {"position": j, "currents": q["currents"], "flat": self._read(q["flat"]), "seconds_flat": q["seconds_flat"]}
            if ends:
                e.update(whole=self._read(q["sol"]), seconds=q["seconds"], newton=q["sol"].info["newton"], cg=q["sol"].info["cg"],
                         misfit=next(h["error"] for h in reversed(q["sol"].info["history"]) if "error" in h))
            brought = {to: {k: {name: f[1](q["flat" if k == "flat" else "sol"], *f[2:]) for name, f in w.items() if f[0] is None or j in f[0]} for k, w in what.items()}
                       for to, what in (("fields", wanted), ("kept", keep))}
            if state is not None:
                if state.take(q["sol" if ends else "flat"].info["left"]):
                    self._weaken(state.strength, ends)
                e["lost_pct"] = 100.0 * (1.0 - state.left())
            self._tell(j, e)
            out.append({**e, **brought})
        return out, None if state is None else state.points

    def _pushed(self, js: Sequence[int], amp: float, gamma_deg: float, asked: Dict[str, Tuple[Any, ...]]) -> List[Dict[str, np.ndarray]]:
        """What the changing currents alone do to the field of the section, per electrical radian [T], around what was solved last at the positions ``js``: the rotor
        stands still.  ``asked`` = ``{name: (function, arguments after the solution ...)}``.  Of the currents only what the terminals drive: what flows round a
        closed delta takes nothing from them."""
        out = []
        for j in js:
            flat = self._flats.pop(j)
            change = flat.model.answer(flat, self._driven(j, amp, gamma_deg + 90.0))            # a quarter of a period on = the rate
            out.append({k: f[0](change, *f[1:]) for k, f in asked.items()})
            flat.model.release()
        return out

    def _own_field(self, js: Sequence[int], where: str, tasks: Sequence[Any], *body: Any) -> List[Any]:
        """The harmonics ``tasks`` of the currents in the sheets (:func:`sheet_loss.own_field`) or in the shaft ``body`` (:func:`shaft_loss.own_field`; ``where``: of the
        ``flat`` or the ``whole`` machine), shared out among the workers.  Each solves its own around one of the positions it solved last."""
        shares = self._shares(js)
        asked = [[(i, tasks[i]) for i in range(k, len(tasks), len(shares))] for k in range(len(shares))]
        out: List[Any] = [None] * len(tasks)
        for got in self._ask([("_alternating", share[len(share) // 2], where, mine, *body) for share, mine in zip(shares, asked)]):
            for i, what in got:
                out[i] = what
        return out

    def _alternating(self, j: int, where: str, asked: Sequence[Tuple[int, Any]], *body: Any) -> List[Tuple[int, Any]]:
        if not asked:
            return []
        k, tasks = int(where == "flat"), [q[1] for q in asked]
        sol = self._kept[j][k]
        if k not in self._slopes or self._slopes[k][0] is not sol:
            self._slopes[k] = (sol, {})
        made = self._slopes[k][1]
        return list(zip([q[0] for q in asked], shaft_loss.own_field(sol, *body, tasks, made) if body else sheet_loss.own_field(sol, tasks, made)))

    def _drop_slopes(self) -> None:
        for sol, _made in self._slopes.values():
            sol.model.release()
        self._slopes = {}

    def _inductances(self, js: Sequence[int]) -> List[Tuple[int, str, np.ndarray]]:
        """``d linkage / d current`` around what was solved last at the positions ``js``, of the section and of the whole machine."""
        out = []
        for j in js:
            for k, sol, tol in zip(("flat", "whole"), self._around.pop(j), (1e-4, 1e-3)):        # the error of an inductance is the square of this
                if sol is not None:
                    out.append((j, k, sol.model.incremental(sol, tol=tol)))
                    sol.model.release()
        return out

    def held(self) -> int:
        """Bytes of the fields that are kept as starts, in all processes."""
        return sum(self._ask([("_held",)] * max(len(self._crew), 1)))

    def _held(self) -> int:
        return sum(int(sol.x.nbytes) + sum(int(h.nbytes) for h in sol.state or ()) for q in self._kept.values() for sol in q[:2] if sol is not None)

    def memory(self) -> int:
        """The most this process and its workers have held, added up [bytes]; 0 where the system does not say."""
        return sum(self._ask([("_most_held",)] * len(self._crew))) + self._most_held() if self._crew else self._most_held()

    def _most_held(self) -> int:
        try:
            import resource
        except ImportError:
            return 0
        return int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss) * 1024

    def _read(self, sol: OmegaSolution) -> Dict[str, Any]:
        return {"linkage": self.linkage(sol).tolist(), "torque": self.torque(sol), "co_energy": sol.co_energy, **({"slope": sol.info["slope"]} if "slope" in sol.info else {})}

    def _results(self, q: Sequence[Dict[str, Any]], amps: np.ndarray, rpm: float, parallel: int, resistance: float, delta: bool = False) -> Dict[str, Any]:
        T = np.array([e["torque"] for e in q])
        psi = whole_period(np.array([e["linkage"][:3] for e in q]), self.axis[1])                       # of all coils of a phase in series
        d = derivative(psi)
        p = self.machine.section.pole_pairs
        mean = float(T.mean())
        out = {"torque": mean, "torque_points": T.tolist(), "ripple_pct": 100.0 * float(T.max() - T.min()) / abs(mean) if mean else float("nan"),
               "torque_from_linkages": p * float((amps * d).sum(1).mean()),                              # work of the currents over a period: the check of the mean
               "linkage": (psi / parallel).tolist(), "linkage_first": (np.abs(np.fft.fft(psi, axis=0)[1]) * 2.0 / len(psi) / parallel).tolist()}
        if rpm:
            w = 2.0 * math.pi * rpm / 60.0 * p
            v = resistance * amps * parallel + w * d / parallel
            line = v - v.mean(1, keepdims=True) if delta else v - np.roll(v, -1, axis=1)             # round a delta the three add up to nothing: a current sees to it
            out.update(voltage_phase=v.tolist(), voltage_line_peak=float(np.abs(line).max()), voltage_line_rms=float(np.sqrt((line ** 2).mean())))
        return out

    def release(self) -> None:
        for pipe, p in self._crew:
            try:
                pipe.send(None)
            except (BrokenPipeError, OSError):
                pass
            p.join(5.0)
            if p.is_alive():
                p.terminate()
        self._crew = []
        self._kept.clear()
        self._around.clear()
        self._flats.clear()
        self.flat0.release()
        self.machine.release()
