# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""One run of the 3-D page with the real strip coils: from the settings of the page to the writer of its result files.

The page (``motor_ai_sim.field3d``) owns the formats of the request and of the result and calls :func:`solve_run`; this module only translates.  Three
questions: the magnets alone and the current of the 2-D point, both at the rotor position of the drawing, and the machine at work (:mod:`operation`): one
sixth of an electrical period solved with the current and without it, the rest follows from the symmetry.

The machine at work stands on its own d axis, found where the linkages of its own magnets point; the run with the rotor at rest uses the one of the 2-D
side.

A run over a period is only signed as converged when the magnets have come to rest and its mean torque is the work of its currents over the period: the first
comes from the co-energy of every position, the second from the linkages between them, and only a sound field gives both the same."""
from __future__ import annotations

import math
import os
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from .coil_cells import CoilCells, coils_of_the_sector
from .motor_geometry import MM
from .phases import coils_of, equal_paths
from .prism import GW, TRI_W
from .strip_coil import coil_angles_deg
from .wound_machine import Sizes, WoundMachine

__all__ = ["CAPABILITIES", "solve_run", "prepare_coupled", "dq_inductances", "knee_flux_density"]

VERSION = "2"
_UNUSED = ["layers_stack", "layers_end", "layers_air", "element_order", "max_iter", "nonlinear", "theta_deg"]
_STILL = [*_UNUSED, "n_angles"]
CAPABILITIES: Dict[str, Any] = {"name": "prisms", "version": VERSION, "solve_types": ["no_load", "static", "period"], "coil_models": ["strip"], "element_orders": [2],
                                "symmetries": ["sector_half"], "unused": {"no_load": _STILL, "static": _STILL, "period": _UNUSED},
                                "cost": {"no_load": "prisms", "static": "prisms", "period": "turning"}}
#: electrical degrees: the d axis of the 2-D side may be this far from the one found here before the page says so
AXIS_APART = 2.0
#: a machine that repeats itself after 60 electrical degrees: its section is then not further from its image than this, linkages and flux density of the sheets
REPEATS = (5e-3, 2e-2)
#: per cent: mean torque from the co-energy against the work of the currents over the period
WORK_APART = 1.0
#: per cent: the loss density on the cells of the winding, added up, against the copper loss of the table
COPPER_APART = 1.0
#: S/m: a sleeve around the magnets that conducts better has losses to speak of, and without them there is no total; carbon fibre wound round a rotor has 50 to
#: 160 across its fibres and is only named as left out
SLEEVE_CONDUCTS = 1e3
#: what the losses of a period do not hold: friction of the bearings and of the air, currents in the housing, the end covers and other metal round the motor, the
#: leads with the star connection, the ripple an inverter adds to the current
LEFT_OUT = ("bearings", "air", "housing", "leads", "inverter")
#: what the voltages of a period are made of
VOLTAGE = "flux linkages of the magnetostatic field and the direct-current resistance; the reaction of the eddy-current losses is not in it"


class _Cancelled(Exception):
    pass


def amplitude(v: np.ndarray) -> float:
    """Peak value of a three-phase set from its three momentary values."""
    v = np.asarray(v, float)
    return math.sqrt(2.0 / 3.0 * float(((v - v.mean()) ** 2).sum()))


def dq_inductances(M: np.ndarray, pm: np.ndarray) -> Tuple[float, float]:
    """``(L_d, L_q)`` of a star from the phase matrix ``M``; the d axis is where the magnets' own linkages ``pm`` point."""
    e = np.exp(2j * np.pi / 3.0 * np.arange(3))
    axis = np.exp(-1j * np.angle(np.asarray(pm, float) @ e))
    d, q = (e * axis).real, (e * axis).imag
    return tuple(2.0 / 3.0 * float(v @ np.asarray(M) @ v) for v in (d, q))


def line_to_line(M: np.ndarray) -> float:
    """Mean inductance between two terminals of a star."""
    return float(np.mean([M[i, i] + M[j, j] - M[i, j] - M[j, i] for i, j in ((0, 1), (1, 2), (2, 0))]))


def knee_flux_density(card: Any, lost: float = 0.02) -> Optional[float]:
    """``B`` along the magnetisation [T] below which a magnet of this card loses more than the part ``lost`` of its remanence for good; ``None`` for a card
    without a curve.  The one rule of the application (``demag_limit.knee_point``); 2 % is the owner's limit for every motor.

    Not the curve at ``card.h_knee``: on most cards that is the field where the polarisation is already gone (150 C, 52SH: -0.57 T instead of +0.61 T)."""
    from motor_ai_sim.demag_limit import knee_point
    point = knee_point(getattr(card, "bh_curve", None), 100.0 * lost)
    return point[1] if point else None


def _peak_gb() -> Optional[float]:
    try:
        import resource
    except ImportError:
        return None
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1048576.0


def _magnet_cells(m: WoundMachine) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Slabs of the stack, triangles of the magnets, and the direction of the magnetisation in each, ``(2, triangles)``."""
    number = np.zeros(max(m.names.values()) + 1), np.zeros((2, max(m.names.values()) + 1))
    for r in m.section.magnet_regions():
        v = np.asarray(r.M, float)
        number[0][m.names[r.name]], number[1][:, m.names[r.name]] = 1.0, v[:2] / max(float(np.linalg.norm(v)), 1e-300)
    tri, s = np.flatnonzero(number[0][m.sect.tri_region]), m.space
    return np.flatnonzero(0.5 * (s.z[1:] + s.z[:-1]) < 0.5e-3 * m.section.stack_mm), tri, number[1][:, m.sect.tri_region[tri]]


def _in_magnets(sol: Any, slabs: np.ndarray, tri: np.ndarray, along: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """In every prism of the magnets: the mean flux density ``(2, slabs, triangles)``, the mean ``H`` and the smallest ``B`` along the magnetisation."""
    model, w = sol.model, GW[:, None] * TRI_W[None, :]
    u, b, h, low = model.space.full(sol.x), [], [], []
    for k in slabs:
        B, H = (v[:2][..., tri] for v in model.slab_points(sol, int(k), u))
        b.append(np.einsum("dgqT,gq->dT", B, w))
        h.append(np.einsum("dT,dgqT,gq->T", along, H, w))
        low.append(np.einsum("dT,dgqT->gqT", along, B).min((0, 1)))
    return np.stack(b, 1), np.stack(h), np.stack(low)


def _picture(sol: Any) -> Dict[str, np.ndarray]:
    return sol.model.cells(sol)


def _on_cells(m: WoundMachine, slabs: np.ndarray, tri: np.ndarray, v: np.ndarray) -> np.ndarray:
    """Values ``(.., slabs, triangles)`` of a part on all prisms of the mesh, NaN where the part is not."""
    out = np.full(np.shape(v)[:-2] + m.model.material.shape, np.nan)
    out[(..., *np.ix_(slabs, tri))] = v
    return out.reshape(np.shape(v)[:-2] + (-1,))


def _flux_density(sol: Any, x: np.ndarray, y: np.ndarray, z: np.ndarray) -> np.ndarray:
    return sol.fields_at(x, y, z)[0].astype(np.float32)


class _Winding:
    """The copper for the picture: the cells of one coil, the coils of the solved sector, and what every cell of them carries."""

    def __init__(self, m: WoundMachine):
        z, self.m, sec = m.space.z / MM, m, m.section
        self.cells, self.coils = CoilCells(m.coil, z[z < 0.5 * sec.stack_mm * (1.0 + 1e-9)]), coils_of_the_sector(sec)
        self.angles, self.area = coil_angles_deg(sec.geo), m.coil.strip_w * m.coil.strip_h * MM * MM
        spots = [self.cells.points(self.angles[i], sec) for i in self.coils]
        self.spots, self._back = tuple(np.stack([q[0][k] for q in spots]) for k in range(3)), np.stack([q[1] for q in spots])

    def wire(self, i: int) -> Tuple[str, float]:
        """The phase of coil ``i`` and which way its current runs along the wire: it starts upward at -x, and there a positive drive runs with it."""
        phase = next(p for p, v in self.m.drive.items() if v[i])
        return phase, float(self.m.drive[phase][i])

    def describe(self, out: Any) -> None:
        c = self.cells
        out.coil(x=c.x, coils=[{"rot_deg": float(self.angles[i]), "phase": self.wire(i)[0], "sense": 1 if self.wire(i)[1] > 0.0 else -1, "path": 1} for i in self.coils],
                 **{k: getattr(c, k) for k in ("turn", "layer", "strip", "part", "across", "thick", "volume", "faces")})

    def flux_density(self, there: np.ndarray) -> np.ndarray:
        """``(3, coils, cells)`` in the axes of the machine, from the samples at :attr:`spots`."""
        return np.einsum("cdek,eck->dck", self._back, there)

    def evenly(self, amps: Mapping[str, float]) -> np.ndarray:
        """Current density along the wire ``(coils, cells)`` when the current is spread evenly."""
        return np.repeat(np.array([[amps.get(p, 0.0) * s / self.area] for p, s in map(self.wire, self.coils)]), self.cells.size, axis=1)

    def carry(self, currents: Sequence[Mapping[str, float]], unit: Sequence[Mapping[str, float]], rho: float, slots: Mapping[str, Any], strips: Mapping[str, Any],
              edges: np.ndarray) -> Dict[str, np.ndarray]:
        """Current density with its uneven part, that part alone and the loss density of the period, ``(coils, cells)`` each.  ``currents``: of a coil of every phase at
        all positions of the period, ``unit``: the same for one ampere, to know how much later one coil is than another; ``slots``, ``strips``: the results of the two
        loss models with their ``currents``, ``edges``: of the cells of the second across a strip [mm]."""
        n, sec, got = len(currents), self.m.section, []
        of = lambda rows: {p: np.fft.rfft([q[p] for q in rows]) * (2.0 / n) for p in rows[0]}                            # noqa: E731    peak values, complex
        waves, one = of(currents), of(unit)
        top = max(float(np.abs(v).max()) for v in waves.values())
        phasor = lambda i: one[self.wire(i)[0]][1] * self.wire(i)[1]                                                     # noqa: E731
        apart = len(self.angles) // sec.n_sectors                                              # so many coils further on the machine is the same again
        for i in self.coils:
            phase, s = self.wire(i)
            even = {h: v * s / self.area for h, v in enumerate(waves[phase][:n // 2]) if h and abs(v) > 1e-9 * top}
            turned, later = (-1.0 if sec.antiperiodic else 1.0) ** (i // apart), phasor(i) / phasor(0)
            got.append(self.cells.carry(rho, currents[0][phase] * s / self.area, even, [(h, turned * J[i % apart]) for h, J in slots["currents"]],
                                        [(h, J * later ** h) for h, J in strips["currents"]], edges))
        return {k: np.stack([q[k] for q in got]) for k in got[0]}

    def check(self, J_eddy: np.ndarray, p: np.ndarray, loss: float) -> Dict[str, Any]:
        """The loss density added up over the machine against the copper ``loss`` of the table [W], the uneven current through a cross-section of a strip, which is
        nothing, and the step between the two models at the end face of the stack."""
        total = self.m.section.n_sectors * float((p * self.cells.volume).sum())
        return {"cells": self.cells.size, "cells_across": self.cells.cut[0], "cells_over_the_thickness": self.cells.cut[1], "loss_W": total,
                "loss_apart_pct": 100.0 * abs(total - loss) / loss if loss else 0.0, "uneven_current_A": max(map(self.cells.uneven_current, J_eddy)),
                "at_the_end_face": self.cells.step(p.mean(0))}


def _machine(spec: Mapping[str, Any], steps: int = 0, **how: Any) -> WoundMachine:
    from motor_ai_sim.field3d.engine import hot_section
    from motor_ai_sim.field3d.settings import GROWTH
    s, section = spec["settings"], hot_section(spec)[0]
    sizes = Sizes(gap=s["h_gap_mm"], solid=s["h_solid_mm"], end=s["h_end_mm"], stack=s["h_stack_mm"], winding=s["h_winding_mm"], box=1.0 + s["air_radial"], thin=float(s.get("n_thin") or 0),
                  growth=GROWTH, air_growth=GROWTH, above=s["air_axial"])
    return WoundMachine.build(section.geo, section=section, sizes=sizes, steps=steps, **how)


def _describe(m: WoundMachine, out: Any) -> None:
    """The mesh and its parts, for the page."""
    from motor_ai_sim.field3d.run_format import kind_of, sector_copies
    section = m.section
    copies = sector_copies(section.n_sectors, section.sector_deg, section.antiperiodic, True)
    direction = {r.name: [float(v) for v in r.M] for r in section.regions if r.kind == "magnet"}
    cards = {"stator": "stator_core", "rotor": "rotor_core", "magnet": "magnet", "shaft": "shaft"}
    parts: List[Dict[str, Any]] = []
    for name, i in sorted(m.names.items(), key=lambda q: q[1]):
        kind = kind_of(name)
        card = section.materials.get(cards.get(kind, ""))
        parts.append({"id": int(i), "name": name, "kind": kind, **({"material": str(card)} if card else {}), **({"M_dir": direction[name]} if name in direction else {})})
    out.mesh_prism(m.space.p, m.space.t, m.space.z, m.parts[1] if m.model is None else m.model.material, parts,
                   {"sector_deg": section.sector_deg, "antiperiodic": section.antiperiodic, "half_length": True, "copies": copies}, unknowns=m.space.n)


def _thin_iron(m: WoundMachine, spec: Mapping[str, Any], out: Any) -> Dict[str, Any]:
    """What the finished mesh has across thin iron (:func:`motor_mesh.layers_across`), for the file and the page.  Fewer triangles than asked for: a Final run is
    refused, any other one says so."""
    seen = dict(m.sect.meta.get("thin") or {"asked": 0.0, "places": 0})
    if seen.get("few"):
        if (spec.get("head") or {}).get("preset") == "final":
            raise ValueError("the mesh has %.1f elements across iron of %.2f mm, and %g were asked for; %d of %d thin places have fewer.  A Final run is not solved on such "
                             "a mesh: choose a smaller element size in the iron" % (seen["across"], seen["at_mm"], seen["asked"], seen["few"], seen["places"]))
        out.warning("thin_iron_coarse")
    return seen


def _paths(given: Mapping[str, Any], section: Any) -> int:
    """Parallel paths of a phase, which must get the same voltages: the run gives each of them the same current."""
    from motor_ai_sim.winding import parse_connection
    from .winding3d import winding_layout
    paths = max(int(parse_connection(str(given.get("connection") or "1S"))[0]), 1)
    if not equal_paths(coils_of(winding_layout(section)), section.pole_pairs, paths):
        raise ValueError("the %d parallel paths of a phase cannot be given coils with the same voltages: their currents are not equal, and a 3-D run takes equal ones" % paths)
    return paths


def _settled(misfit: float, tol: float) -> float:
    """How much of the way of Newton's method is behind it, 0 to 1."""
    return min(math.log(max(1.0 / max(misfit, tol), 1.0)) / math.log(1.0 / tol), 1.0)


def mesh_run(spec: Mapping[str, Any], out: Any) -> None:
    """The mesh of a run and the winding on it, made as the run itself makes them, and nothing solved: for the page that shows the mesh.  A few seconds."""
    s = spec["settings"]
    m = _machine(spec, int(s["n_angles"]) if s["solve_type"] == "period" else 0, check_only=True)
    _describe(m, out)
    _Winding(m).describe(out)
    out.solver("static3d.engine", VERSION, "mesh only", thin_iron=_thin_iron(m, {**spec, "head": {}}, out), ring_edges=int(m.sect.meta.get("ring") or 0) * m.section.n_sectors)


def solve_run(spec: Mapping[str, Any], out: Any, progress: Callable[..., None], cancelled: Callable[[], bool]) -> None:
    shown = [0.0]                                              # the bar never goes back

    def go_on(stage: str, part: float, text: str = "") -> None:
        if cancelled():
            raise _Cancelled
        shown[0] = max(shown[0], part)
        progress(stage, shown[0], text)

    hold: List[Any] = []                                       # what has to be given back, whatever happens
    try:
        go_on("mesh", 0.02)
        (_turning if spec["settings"]["solve_type"] == "period" else _standing)(spec, out, go_on, hold)
        out.warning("leads_and_star_not_in_field")
        progress("write", 1.0, "")
    except _Cancelled:
        return
    finally:
        for q in hold[::-1]:
            q.release()


def prepare_coupled(spec: Mapping[str, Any], *, progress: Callable[..., None], cancelled: Callable[[], bool]) -> Any:
    """The machine of ``spec`` ready to be solved over a period as often as its temperatures change: a :class:`session.Session`."""
    from .session import Session
    return Session(spec, progress, cancelled)


def _standing(spec: Mapping[str, Any], out: Any, go_on: Callable[..., None], hold: List[Any]) -> None:
    """The rotor where the drawing has it, without current or at the current of the 2-D point."""
    from motor_ai_sim.field3d.engine import currents, hot_magnet, remanence_left
    t0 = time.perf_counter()
    s, given = spec["settings"], spec["inputs"]
    loaded = s["solve_type"] == "static"
    m = _machine(spec)
    hold.append(m)
    section, magnet, paths = m.section, hot_magnet(spec), _paths(given, m.section)
    knee = knee_flux_density(magnet)
    t1 = time.perf_counter()
    _describe(m, out)
    thin = _thin_iron(m, spec, out)
    amps = currents(spec, section, 0.0, m.axis_turned_deg) if loaded else {}
    tol, last = float(s["tol"]), [1.0]

    def step(it: int, misfit: float) -> None:
        last[0] = misfit
        go_on("solve", 0.15 + 0.60 * _settled(misfit, tol), "step %d, misfit of the field %.1e, wanted %.1e" % (it + 1, misfit, tol))

    m.model.watch = step
    go_on("solve", 0.15)
    sol = m.solve(amps, tol=tol)
    t2 = time.perf_counter()
    go_on("write", 0.78)
    slabs, tri, along = _magnet_cells(m)
    _b, h, low = _in_magnets(sol, slabs, tri, along)
    magnets = {"demag_el": _on_cells(m, slabs, tri, h), **({"demag_margin": _on_cells(m, slabs, tri, low - knee)} if knee is not None else {})}
    copper = _Winding(m)
    copper.describe(out)
    winding = {"coil_B": copper.flux_density(_flux_density(sol, *copper.spots)), **({"coil_J": copper.evenly(amps)} if loaded else {})}
    cells, of = m.model.cells(sol), np.asarray(m.model.material).ravel()
    magnets.update(remanence_left(cells["B"], [(np.flatnonzero(of == m.names[r.name]), r) for r in section.magnet_regions()], magnet))
    out.state(0.0, electrical_deg=0.0, currents=amps, **cells, **magnets, **winding)
    psi = np.array([sol.linkage[p] for p in ("A", "B", "C")])
    out.number("flux_linkage_Wb" if loaded else "flux_linkage_pm_Wb", amplitude(psi) / paths)
    if not loaded:
        go_on("solve", 0.85, "the same section without ends, inductances")
        flat = m.plane()
        try:
            ref = flat.solve({}, tol=min(tol, 1e-4), max_newton=80)
            out.number("k_flux", amplitude(psi) / amplitude(np.array([ref.linkage[p] for p in ("A", "B", "C")])))
            go_on("solve", 0.90)
            M = m.model.incremental(sol) / paths ** 2
            Ld, Lq = dq_inductances(M, psi)
            out.number("inductance_d_H", Ld)
            out.number("inductance_q_H", Lq)
            out.number("inductance_end_H", 0.5 * (line_to_line(M) - line_to_line(flat.incremental(ref) / paths ** 2)))
        finally:
            flat.release()
    t3 = time.perf_counter()
    _signed(out, sol.info["newton"], tol, last[0], t3 - t0, {"mesh": t1 - t0, "solve": t2 - t1, "results": t3 - t2}, thin_iron=thin)


def _signed(out: Any, newton: int, tol: float, misfit: float, seconds: float, stages: Mapping[str, float], converged: bool = True, **more: Any) -> None:
    out.solver("wound_machine", version=VERSION, formulation="T0-Omega, prisms, order 2", converged=converged, iterations=newton, tolerance=tol, error_bound=misfit,
               error_meaning="energy norm; its square is the relative error of the co-energy", wall_s=seconds, stages_s=dict(stages), peak_gb=_peak_gb(),
               threads=int(os.environ.get("OMP_NUM_THREADS") or os.cpu_count() or 1), **more)


# ── the machine at work ──

def _axes(M: np.ndarray, angle: float) -> Tuple[float, float]:
    """``(L_d, L_q)`` of a phase matrix when the magnets' linkages point to ``angle`` [rad]."""
    return dq_inductances(M, np.cos(angle - 2.0 * np.pi / 3.0 * np.arange(3)))


def _between(v: np.ndarray, n: int) -> np.ndarray:
    """Values at even places of one period, ``n`` of them instead of ``len(v)``: the same Fourier series."""
    f, k = np.fft.rfft(np.asarray(v, float)), len(v)
    if n == k:
        return np.asarray(v, float)
    if k % 2 == 0:
        f[-1] *= 0.5                                                      # the highest one belongs to both signs
    return np.fft.irfft(f, n) * (n / k)


def _spread(n: int, least: int = 4) -> range:
    """Positions of a sixth of a period, evenly spread, the fewest that are at least ``least`` (or all ``n``): over four of them the sixth, twelfth and eighteenth
    harmonic of an inductance add up to nothing."""
    return range(0, n, max(d for d in range(1, n + 1) if n % d == 0 and n // d >= min(least, n)))


def _repeats(w: Any, amplitude: float, gamma: float) -> List[float]:
    """``ValueError`` when the machine is not in the same state again after 60 electrical degrees, without current and with it.  Per cent it is apart: linkages
    and sheets without current, then with it."""
    apart: List[float] = []
    for what, load in (("without current", ()), ("with the current of this point", (amplitude, gamma))):
        got = w.symmetry(*load)
        apart += [100.0 * g for g in got]
        if not all(g <= most for g, most in zip(got, REPEATS)):
            raise ValueError("60 electrical degrees later this machine is not in the same state again, %s: its linkages are %.2g %% apart, the flux density in its "
                             "sheets %.2g %%. A run over a period is not possible, one at a single angle is" % (what, 100.0 * got[0], 100.0 * got[1]))
    return apart


def _doubts(r: Mapping[str, Any], apparent: float, sign: float = 1.0) -> Tuple[List[str], Dict[str, float]]:
    """What speaks against the numbers of a period, as warnings of the page, and the check of its torque: the mean from the co-energy of the positions against
    the work of the currents between them, per cent of the torque, or of a fifth of the ``apparent`` one (flux linkage times current) where the current hardly
    makes any.  ``sign``: with which the torque is quoted."""
    bad: List[str] = []
    more: Dict[str, float] = {}
    if apparent > 0.0:
        more = {"torque_from_linkages_Nm": sign * r["torque_from_linkages"],
                "work_apart_pct": 100.0 * abs(r["torque"] - r["torque_from_linkages"]) / max(abs(r["torque"]), 0.2 * apparent)}
        if not more["work_apart_pct"] <= WORK_APART:
            bad.append("work_apart")
    if "lost" in r and not r["lost"]["settled"]:
        bad.append("magnets_still_losing")
    if "loop" in r and not r["loop"]["settled"]:
        bad.append("delta_current_unsettled")
    return bad, more


def _sleeve(geo: Mapping[str, Any], temp_c: Optional[float], out: Any, more: Dict[str, Any]) -> None:
    """The currents in a sleeve round the magnets are not calculated yet.  One that conducts leaves the losses without a total, and so does one of which nobody
    knows whether it conducts; one that hardly does is named among what the total leaves out."""
    from motor_ai_sim.field3d.engine import sleeve_conductivity
    if not float(geo.get("sleeve_thickness") or 0.0) > 0.0:
        return
    band = more["sleeve_conductivity_S_m"] = sleeve_conductivity(temp_c)
    if band is None:
        out.warning("sleeve_conductivity_unknown")
    elif band > SLEEVE_CONDUCTS:
        out.warning("sleeve_currents_missing")
    elif band > 0.0:
        more["left_out"].append("sleeve")


class Turning:
    """The machine of a run over a period with its processes.  A run solves it once, one coupled with the temperatures as often as these change
    (:mod:`session`): on the same mesh, in the same processes, every field from the last one at its position."""

    def __init__(self, spec: Mapping[str, Any], out: Any, hold: List[Any], steps: int, go_on: Callable[..., None]):
        from .operation import Operation
        self.steps, self.tol, self.began = int(steps), float(spec["settings"]["tol"]), time.perf_counter()
        self.m = m = _machine(spec, self.steps)
        hold.append(m)
        self.paths = _paths(spec["inputs"], m.section)
        _describe(m, out)
        self.thin = _thin_iron(m, spec, out)
        self.w = Operation(m, self.steps, tol=self.tol, workers=int(os.environ.get("MOTRES_FIELD3D_WORKERS") or 1))
        hold.append(self.w)
        self.winding, ready = _Winding(m), time.perf_counter()
        go_on("solve", 0.03)
        _rpm, gamma, coil_rms = self.point(spec["inputs"])
        self.apart = _repeats(self.w, math.sqrt(2.0) * coil_rms, gamma)
        self.seconds = {"mesh": ready - self.began, "check": time.perf_counter() - ready}

    def point(self, given: Mapping[str, Any]) -> Tuple[float, float, float]:
        """Speed [rpm], current angle as it goes into the solver, current of one coil [A rms]."""
        from motor_ai_sim.field3d.engine import solved_gamma
        from motor_ai_sim.field3d.inputs import winding_current
        return float(given["rpm"]), solved_gamma(given), winding_current(given) / self.paths

    def warm(self, spec: Mapping[str, Any]) -> bool:
        """The magnets at the temperature ``spec`` has now; ``False`` when they are at it already."""
        from motor_ai_sim.field3d.engine import section_at
        was, now = self.m.section, section_at(self.m.section, spec)
        if (now.Br_T, now.mu_rec) == (was.Br_T, was.mu_rec):
            return False
        self.w.remagnetise(now)
        self.m = self.w.machine
        return True


def _solved(q: Turning, spec: Mapping[str, Any], go_on: Callable[..., None], every: int = 1, last: bool = True) -> Dict[str, Any]:
    """One sixth of an electrical period of ``q`` at the point and the temperatures of ``spec``.  ``every``: only so many-th positions.  ``last`` = ``False``: torque, voltage and
    losses only, the magnets taken as new; else also the period without current, the inductances, what the magnets lose for good and the pictures."""
    from motor_ai_sim.field3d.engine import magnet_conductivity, shaft_conductivity, winding_resistivity
    from motor_ai_sim.field3d.settings import passes
    from .magnets import MagnetState
    t1 = time.perf_counter()
    given, m, w, steps, tol, paths = spec["inputs"], q.m, q.w, q.steps, q.tol, q.paths
    section, (rpm, gamma, coil_rms) = m.section, q.point(given)
    n = steps // 6
    idle, busy = passes(steps) if last else (0, n // every)
    todo, seen, spent, misfit, newton = idle + busy, [0, 0.0], [], [0.0], [0]                               # seen: positions behind us, the way of the one in work

    def said() -> None:
        k = min(seen[0], todo - 1) if seen[0] <= todo else seen[0] - todo                    # beyond the planned ones: once more, with what the magnets have left
        go_on("solve" if seen[0] <= todo else "demag", 0.05 + 0.80 * min((seen[0] + seen[1]) / todo, 1.0), "%d / %d" % ((k + 1, todo) if seen[0] <= todo else (k % busy + 1, busy)))

    def step(it: int, miss: float) -> None:
        seen[1] = max(seen[1], 0.9 * _settled(miss, tol))                                    # two processes tell of two positions
        said()

    def done(j: int, e: Mapping[str, Any]) -> None:
        seen[0], seen[1] = seen[0] + 1, 0.0
        spent.append(e["seconds"] + e["seconds_flat"])
        misfit[0], newton[0] = max(misfit[0], e["misfit"]), newton[0] + e["newton"]
        if seen[0] == todo:
            go_on("losses", 0.85)
        else:
            said()

    w.on_step = step
    said()
    w.renew()                                                                                # an earlier pass may have taken from the magnets
    empty = w.period(0.0, rpm=rpm, parallel=paths, every=n // idle, watch=done) if last else None
    where = _magnet_cells(m)
    warm = given.get("coil_temp_c")
    rho = winding_resistivity(float(warm)) if warm is not None else 0.0
    sigma, said_so = magnet_conductivity()
    shaft, shaft_said = shaft_conductivity(given.get("magnet_temp_c")) if "shaft" in m.names else (0.0, True)            # as warm as the magnets, like in the 2-D solver
    copper = rho * (coil_rms / (m.coil.strip_w * m.coil.strip_h)) ** 2 * 1e3 * m.coil.copper_volume() * len(coil_angles_deg(section.geo))                # W; A2/mm4, mm3
    keep = {"whole": {"magnets": (range(n), _in_magnets, *where), "picture": ((0,), _picture), "winding": ((0,), _flux_density, *q.winding.spots)}} if last else None
    delta = str(given.get("star_delta") or "").lower().startswith("d")
    under = dict(rpm=rpm, parallel=paths, watch=done, magnet_sigma=sigma, slice_mm=float(section.geo.get("magnet_lamination") or 0.0), sheets=True, density=True,
                 shaft_sigma=shaft, strip_resistivity=rho, resistance=copper / (3.0 * (coil_rms * paths) ** 2) if coil_rms else 0.0, slopes=tuple(_spread(n)) if last else (), keep=keep, delta=delta, every=every)
    if last:
        try:
            MagnetState(m, m.model)
            under["wear"] = True
        except ValueError:                                                                   # a card without a curve: nothing can be said, and nothing is
            pass
    w.on_results = lambda part: go_on("losses", 0.85 + 0.07 * part)
    r = w.period(coil_rms, gamma, **under)
    bad, check = _doubts(r, 1.5 * section.pole_pairs * float(np.mean(r["linkage_first"])) * paths * math.sqrt(2.0) * coil_rms, _sign(given))
    return {"spec": spec, "m": m, "period": r, "idle": empty, "slopes": under["slopes"], "where": where, "copper": copper, "rho": rho, "magnet_sigma": (sigma, said_so), "shaft_sigma": (shaft, shaft_said),
            "steel": w.steel.get("whole"), "strips": w.copper[1], "magnets": w.magnets, "bad": bad, "check": check, "misfit": misfit[0], "newton": newton[0], "spent": spent, "todo": todo,
            "began": t1, "ended": time.perf_counter()}


def _sign(given: Mapping[str, Any]) -> float:
    """A generator's torque is quoted positive, its curve keeps its sign."""
    return -1.0 if str(given.get("mode") or "motor").lower() == "generator" else 1.0


def _turning(spec: Mapping[str, Any], out: Any, go_on: Callable[..., None], hold: List[Any]) -> None:
    """One sixth of an electrical period without current and with the current of the 2-D point: torque, voltage, inductances, magnets, losses."""
    q = Turning(spec, out, hold, int(spec["settings"]["n_angles"]), go_on)
    _written(q, _solved(q, spec, go_on), out, go_on)


def _carried(q: Turning, got: Mapping[str, Any]) -> Dict[str, np.ndarray]:
    """What the copper carries (:meth:`_Winding.carry`): at the positions of the whole period, whatever was solved of it."""
    r, (gamma, coil_rms) = got["period"], q.point(got["spec"]["inputs"])[1:]
    around, one = ([q.w.currents(j, a, gamma) for j in range(q.steps)] for a in (math.sqrt(2.0) * coil_rms, 1.0))
    return q.winding.carry(around, one, got["rho"], r["slots"], r["strips"], got["strips"].edges)


def _written(q: Turning, got: Mapping[str, Any], out: Any, go_on: Callable[..., None], **told: Any) -> None:
    """The numbers, curves and pictures of a solved period into the files of the run; ``told``: more for its account of how it was made."""
    from motor_ai_sim.field3d.engine import currents, hot_magnet
    go_on("write", 0.92)
    t2 = time.perf_counter()
    spec, m, w, steps, paths, r, empty, winding = got["spec"], got["m"], q.w, q.steps, q.paths, got["period"], got["idle"], q.winding
    given, section, (rpm, gamma, coil_rms), rho, copper, where, state = spec["inputs"], m.section, q.point(spec["inputs"]), got["rho"], got["copper"], got["where"], got["magnets"]
    (sigma, said_so), (shaft, shaft_said), knee, turns = got["magnet_sigma"], got["shaft_sigma"], knee_flux_density(hot_magnet(spec)), rpm / 60.0 * section.pole_pairs
    pm, pm_flat = (float(np.mean(empty[k])) for k in ("linkage_first", "flat_linkage_first"))
    e0 = np.array(empty["voltage_phase"]) if rpm else None
    more: Dict[str, Any] = {"thin_iron": q.thin, "left_out": list(LEFT_OUT), **told}
    # numbers
    sign = _sign(given)
    out.number("torque_mean_Nm", sign * r["torque"], "energy")
    if abs(r["torque"]) > 1e-9 and math.isfinite(r["ripple_pct"]):
        out.number("torque_ripple_pct", r["ripple_pct"], "energy")
    out.number("flux_linkage_pm_Wb", pm)
    out.number("flux_linkage_Wb", float(np.mean(r["linkage_first"])))
    out.number("k_flux", pm / pm_flat)
    if e0 is not None:
        out.number("emf_phase_rms_V", math.sqrt(float((e0 ** 2).mean())))
        if rho:                                                                              # a winding of no known temperature has no known resistance
            out.number("voltage_line_peak_V", r["voltage_line_peak"])
            out.number("voltage_line_rms_V", r["voltage_line_rms"])
            more["voltage_from"] = VOLTAGE
    a0, sense = w.axis
    L, ends = [], []
    for j in got["slopes"]:
        M, F = (r["points"][j][k]["slope"][:3, :3] / paths ** 2 for k in ("whole", "flat"))
        L.append(_axes(M, a0 + sense * 2.0 * math.pi * j / steps))
        ends.append(0.5 * (line_to_line(M) - line_to_line(F)))
    out.number("inductance_d_H", np.mean([v[0] for v in L]))
    out.number("inductance_q_H", np.mean([v[1] for v in L]))
    out.number("inductance_end_H", np.mean(ends))
    more.update({"inductance_positions": len(L), "sixth_apart_pct": q.apart, "section_torque_Nm": sign * r["flat_torque"], "section_ripple_pct": r["flat_ripple_pct"]})
    more.update(got["check"])
    for doubt in got["bad"]:
        out.warning(doubt)
    if rho:
        out.number("loss_copper_dc_W", copper)
    iron = np.full(m.model.material.size, np.nan)
    if turns:
        steel = r["sheets"]["parts"]
        for name, rotor in (("loss_iron_stator_W", False), ("loss_iron_rotor_W", True)):
            of = [q for q in steel.values() if q["rotor"] == rotor]
            if of:
                out.number(name, sum(q["along"] + q["across"] for q in of))
        more["sheets_across_W"], more["sheets_across_unhindered_W"] = r["sheets"]["across"], r["sheets"]["across_unhindered"]
        more["sheet_resistivity_Ohm_m"] = {k: q["resistivity"] for k, q in steel.items()}
        more["sheet_resistivity_assumed"] = [k for k, q in steel.items() if not q["resistivity_of_the_card"]]
        for g in got["steel"].parts:
            iron = np.fmax(iron, _on_cells(m, g["slabs"], g["tri"], steel[g["name"]]["density"]))
        if rho:
            inside, outside = r["slots"], r["strips"]
            out.number("loss_copper_ac_W", inside["loss"] + outside["loss"])
            more["copper_beyond_dc_in_slots_W"], more["slots_up_to_harmonic"] = inside["loss"], inside["up_to_harmonic"]
            more["copper_beyond_dc_in_end_turns_W"], more["end_turns_up_to_harmonic"] = outside["loss"], outside["up_to_harmonic"]
            more["copper_beyond_dc_in_slots_of_the_section_W"] = r["flat_slots"]["loss"]
            # what of it brakes the rotor: in the slots by the section, in the end turns, where the field is the winding's own, only without current
            more["taken_from_the_rotor_W"] = {"loss_copper_ac_W": inside["rotor_share"] * inside["loss"] + (0.0 if coil_rms else outside["loss"])}
        if "loop" in r:
            loop = r["loop"]
            if rho:
                out.number("loss_copper_circulating_W", loop["loss"])
            more["round_the_delta"] = {"current_A_rms": loop["coil_rms"] * paths, "harmonics_A_rms": [[h, i * paths] for h, i in loop["harmonics"]],
                                       "rounds": loop["rounds"], "settled": bool(loop["settled"])}
    eddy = r.get("magnets")
    more["magnet_conductivity_S_m"], more["magnet_conductivity_of_the_card"] = sigma, said_so
    if eddy or (turns and not sigma):
        out.number("loss_magnet_W", eddy["loss"] if eddy else 0.0)                           # nothing flows in a magnet that does not conduct
    if eddy:
        more["magnet_slices"], more["magnet_slice_mm"], more["loss_magnet_of_the_section_W"] = eddy["slices"], eddy["slice_mm"], r["flat_magnets"]["loss"]
    if not said_so:
        out.warning("magnet_conductivity_assumed")
    more["shaft_conductivity_S_m"], more["shaft_conductivity_of_the_card"], hub = shaft, shaft_said, r.get("shaft")
    if turns:
        out.number("loss_shaft_W", hub["loss"] if hub else 0.0)
        _sleeve(section.geo, given.get("magnet_temp_c"), out, more)
        for name, e in (("loss_magnet_W", eddy), ("loss_shaft_W", hub)):
            if e and "taken_from_the_rotor_W" in more:
                more["taken_from_the_rotor_W"][name] = e["rotor_share"] * e["loss"]
    if hub:
        more["loss_shaft_of_the_section_W"], more["loss_shaft_unhindered_W"] = r["flat_shaft"]["loss"], hub["unhindered"]
        more["loss_shaft_by_frequency"] = [[f, p] for f, p, _free, solved in hub["by_frequency"] if solved]
    if "lost" in r:
        out.number("magnet_lost_pct", r["lost"]["flux_lost_pct"])
        more["magnet_lost_by_slab_mm_pct"], more["magnets_settled"] = r["lost"]["flux_lost_pct_by_slab"], bool(r["lost"]["settled"])

    # pictures: the first position with its fields, the magnets as the whole turn left them
    kept = [e["kept"]["whole"] for e in r["points"]]
    cells = kept[0]["picture"]
    magnets = {"demag_el": _on_cells(m, *where[:2], kept[0]["magnets"][1])}
    if knee is not None:
        magnets["demag_margin"] = _on_cells(m, *where[:2], np.min([q["magnets"][2] for q in kept], axis=0) - knee)
    if state is not None:
        magnets["br_left_pct"] = _on_cells(m, state.slabs, state.tri, 100.0 * state.part)
    if eddy:
        magnets["J"] = _on_cells(m, *where[:2], eddy["currents"])
    amps, around = r["points"][0]["currents"], [w.currents(j, math.sqrt(2.0) * coil_rms, gamma) for j in range(steps)]
    winding.describe(out)
    strips, coil_p = {"coil_B": winding.flux_density(kept[0]["winding"]), **({"coil_J": winding.evenly(amps)} if coil_rms else {})}, None
    if rho and turns:
        flows = _carried(q, got)
        strips.update(coil_J=flows["J"], coil_J_eddy=flows["J_eddy"])
        coil_p = flows["p"]
        more["winding"] = winding.check(flows["J_eddy"], coil_p, copper + r["slots"]["loss"] + r["strips"]["loss"] + (r["loop"]["loss"] if "loop" in r else 0.0))
        if not more["winding"]["loss_apart_pct"] <= COPPER_APART:
            out.warning("copper_picture_apart")
    step_deg = 360.0 / steps
    for j in range(steps):                                                                   # the period is there in full, its pictures only once
        more_fields = {**cells, **magnets, **strips} if j == 0 else {}
        out.state(j * step_deg / section.pole_pairs, electrical_deg=j * step_deg, currents=around[j], fields=j == 0, **more_fields)
    out.mean(p_iron=iron if turns else None, p_magnet=_on_cells(m, *where[:2], eddy["density"]) if eddy else None,
             p_solid=_on_cells(m, hub["slabs"], hub["triangles"], hub["density"]) if hub else None, coil_p=coil_p)
    out.series("torque_Nm", np.tile(r["torque_points"], 6), "energy")
    out.series("flux_linkage_A_Wb", np.array(r["linkage"])[:, 0])
    if e0 is not None:
        out.series("emf_A_V", _between(e0[:, 0], steps))
    if given.get("daxis_deg") is not None and coil_rms:
        theirs = currents(spec, section, 0.0, m.axis_turned_deg)
        vector = lambda q: complex(np.array([q[p] for p in "ABC"]) @ np.exp(2j * np.pi / 3.0 * np.arange(3)))                    # noqa: E731
        off = math.degrees(float(np.angle(vector(theirs) / vector(amps))))
        more["daxis_2d_off_deg"] = off
        if abs(off) > AXIS_APART:
            out.warning("daxis_2d_elsewhere")
    stages = {"mesh": q.seconds["mesh"], "solve and losses": q.seconds["check"] + got["ended"] - got["began"], "results": time.perf_counter() - t2}
    each, seconds = float(np.median(got["spent"])) / w.workers, sum(stages.values())
    out.timing(first_s=max(seconds - each * (got["todo"] - 1), each), next_s=each, states=got["todo"])
    _signed(out, got["newton"], q.tol, got["misfit"], seconds, stages, not got["bad"], positions=got["todo"], workers=w.workers, **more)
