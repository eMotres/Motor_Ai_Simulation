# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""One run of the 3-D page with the real strip coils: from the settings of the page to the writer of its result files.

The page (``motor_ai_sim.field3d``) owns the formats of the request and of the result and calls :func:`solve_run`; this module only translates.  Now: one
rotor position (the d axis of the drawing, angle 0), without current or at the current of the 2-D point.  Rotation, torque and losses are not here yet
and are not in :data:`CAPABILITIES`, so the page does not offer them."""
from __future__ import annotations

import math
import os
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

import numpy as np

from .strip_coil import coil_angles_deg
from .wound_machine import Sizes, WoundMachine

__all__ = ["CAPABILITIES", "solve_run", "dq_inductances", "knee_flux_density"]

VERSION = "1"
_UNUSED = ["layers_stack", "layers_end", "layers_air", "element_order", "max_iter", "nonlinear", "air_axial", "theta_deg", "n_angles"]
CAPABILITIES: Dict[str, Any] = {"name": "prisms", "solve_types": ["no_load", "static"], "coil_models": ["strip"], "element_orders": [2], "symmetries": ["sector_half"],
                                "unused": {"no_load": _UNUSED, "static": _UNUSED}, "cost": {"no_load": "prisms", "static": "prisms"}}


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
    """``B`` along the magnetisation [T] below which a magnet of this card loses more than the part ``lost`` of its remanence for good: from that point of
    the card's curve the recoil line comes back to ``(1 - lost) Br``.  The rule and the recoil slope are those of ``simulation/demag.py``; 2 % is the
    owner's limit for every motor.  A curve that ends before gives its last point, a card without a curve ``None``.

    Not the curve at ``card.h_knee``: on most cards that is the field where the polarisation is already gone (150 C, 52SH: -0.57 T instead of +0.61 T)."""
    curve = sorted((float(h), float(b)) for h, b in (getattr(card, "bh_curve", None) or ()))
    if len(curve) < 2 or curve[-1][1] <= 0.0:
        return None
    h, b = np.array(curve).T
    branch = h >= 0.6 * float(card.h_knee)
    slope = np.polyfit(h[branch], b[branch], 1)[0] if branch.sum() >= 3 else (b[-1] - b[-2]) / (h[-1] - h[-2])
    back = (b - slope * h) / b[-1]
    for i in range(h.size - 2, -1, -1):
        if back[i] < 1.0 - lost:
            part = (back[i + 1] - 1.0 + lost) / (back[i + 1] - back[i])
            return float(b[i + 1] + part * (b[i] - b[i + 1]))
    return float(b[0])


def _peak_gb() -> Optional[float]:
    try:
        import resource
    except ImportError:
        return None
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1048576.0


def _magnets(m: WoundMachine, sol: Any, knee: Optional[float]) -> Dict[str, np.ndarray]:
    """``H`` along the magnetisation, mean of a prism, and how far the smallest ``B`` along it in the prism lies above the knee; NaN outside the magnets."""
    s, half = m.space, m.section.stack_mm / 2.0 * 1e-3
    h = np.full((s.n_slab, s.T), np.nan)
    margin = np.full((s.n_slab, s.T), np.nan)
    from .prism import GW, TRI_W
    w = GW[:, None] * TRI_W[None, :]
    parts = []
    for r in m.section.magnet_regions():
        v = np.asarray(r.M, float)
        parts.append((np.flatnonzero(m.sect.tri_region == m.names[r.name]), v / max(float(np.linalg.norm(v)), 1e-300)))
    u = s.full(sol.x)
    for k in np.flatnonzero(0.5 * (s.z[1:] + s.z[:-1]) < half):
        B, H = m.model.slab_points(sol, int(k), u)
        for tri, v in parts:
            h[k, tri] = np.einsum("d,dgqT,gq->T", v, H[..., tri], w)
            if knee is not None:
                margin[k, tri] = np.einsum("d,dgqT->gqT", v, B[..., tri]).min((0, 1)) - knee
    return {"demag_el": h.ravel(), **({"demag_margin": margin.ravel()} if knee is not None else {})}


def solve_run(spec: Mapping[str, Any], out: Any, progress: Callable[..., None], cancelled: Callable[[], bool]) -> None:
    from motor_ai_sim.field3d.engine import currents, hot_section, magnet_card
    from motor_ai_sim.field3d.run_format import kind_of, sector_copies
    from motor_ai_sim.winding import parse_connection
    from .motor_geometry import effective_material_assignments

    def go_on(stage: str, part: float, text: str = "") -> None:
        if cancelled():
            raise _Cancelled
        progress(stage, part, text)

    t0 = time.perf_counter()
    s, given = spec["settings"], spec["inputs"]
    loaded = s["solve_type"] == "static"
    m: Optional[WoundMachine] = None
    try:
        go_on("mesh", 0.02)
        section, _ = hot_section(spec)
        magnet, warm = magnet_card(effective_material_assignments().get("magnet")), given.get("magnet_temp_c")
        knee = knee_flux_density(magnet if warm is None else magnet.at_temperature(float(warm)))
        sizes = Sizes(gap=s["h_gap_mm"], solid=s["h_solid_mm"], end=s["h_end_mm"], stack=s["h_stack_mm"], winding=s["h_winding_mm"], box=1.0 + s["air_radial"])
        m = WoundMachine.build(section.geo, section=section, sizes=sizes)
        t1 = time.perf_counter()
        copies = sector_copies(section.n_sectors, section.sector_deg, section.antiperiodic, True)
        direction = {r.name: [float(v) for v in r.M] for r in section.regions if r.kind == "magnet"}
        cards = {"stator": "stator_core", "rotor": "rotor_core", "magnet": "magnet", "shaft": "shaft"}
        parts: List[Dict[str, Any]] = []
        for name, i in sorted(m.names.items(), key=lambda q: q[1]):
            kind = kind_of(name)
            card = section.materials.get(cards.get(kind, ""))
            parts.append({"id": int(i), "name": name, "kind": kind, **({"material": str(card)} if card else {}), **({"M_dir": direction[name]} if name in direction else {})})
        out.mesh_prism(m.space.p, m.space.t, m.space.z, m.model.material, parts,
                       {"sector_deg": section.sector_deg, "antiperiodic": section.antiperiodic, "half_length": True, "copies": copies}, unknowns=m.space.n)
        amps = currents(spec, section, 0.0) if loaded else {}
        tol, last = float(s["tol"]), [1.0]

        def step(it: int, misfit: float) -> None:
            last[0] = misfit
            done = math.log(max(1.0 / max(misfit, tol), 1.0)) / math.log(1.0 / tol)
            go_on("solve", 0.15 + 0.60 * done, "step %d, misfit of the field %.1e, wanted %.1e" % (it + 1, misfit, tol))

        m.model.watch = step
        go_on("solve", 0.15)
        sol = m.solve(amps, tol=tol)
        t2 = time.perf_counter()
        go_on("write", 0.78)
        magnets = _magnets(m, sol, knee)
        paths = max(int(parse_connection(str(given.get("connection") or "1S"))[0]), 1)
        coil_J = _coil(section, m, amps, out)
        out.state(0.0, electrical_deg=0.0, currents=amps, **m.model.cells(sol), **magnets, **({"coil_J": coil_J} if coil_J is not None else {}))
        if "demag_margin" in magnets and np.isfinite(magnets["demag_margin"]).any():
            out.number("demag_margin_min_T", float(np.nanmin(magnets["demag_margin"])))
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
        out.solver("wound_machine", version=VERSION, formulation="T0-Omega, prisms, order 2", converged=True, iterations=sol.info["newton"], tolerance=tol, error_bound=last[0],
                   error_meaning="energy norm; its square is the relative error of the co-energy", wall_s=t3 - t0,
                   stages_s={"mesh": t1 - t0, "solve": t2 - t1, "results": t3 - t2}, peak_gb=_peak_gb(), threads=int(os.environ.get("OMP_NUM_THREADS") or os.cpu_count() or 1))
        out.warning("leads_and_star_not_in_field")
        progress("write", 1.0, "")
    except _Cancelled:
        return
    finally:
        if m is not None:
            m.release()


def _coil(section: Any, m: WoundMachine, amps: Mapping[str, float], out: Any) -> Optional[np.ndarray]:
    """The copper for the picture, with phase and direction as the field has them, and the current density ``(coils, pieces)`` along the wire, start to end."""
    from motor_ai_sim.field3d.coil_body import coil_body
    body = coil_body(section)
    if not body:
        return None
    angles, area, J = coil_angles_deg(section.geo), m.coil.strip_w * m.coil.strip_h * 1e-6, []
    for c in body["coils"]:
        i = int(np.argmin(np.abs((angles - c["rot_deg"] + 180.0) % 360.0 - 180.0)))
        phase = next(p for p, v in m.drive.items() if v[i])
        c.update(phase=phase, sense=1 if m.drive[phase][i] > 0.0 else -1)            # the wire starts upward at -x: a positive drive runs along it
        J.append(amps.get(phase, 0.0) * float(m.drive[phase][i]) / area)
    out.coil(**body)
    return np.repeat(np.array(J, float)[:, None], body["x"].shape[2], axis=1)
