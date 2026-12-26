"""Which solver answers a run.

``motor_ai_sim.simulation.static3d.engine`` (``solve_run``, ``CAPABILITIES``) is looked up when a run starts, so it needs no change here on the day it
arrives.  Without it the two solvers of today answer: magnets only (scalar potential, tetrahedra) and one rotor angle with current (edge elements, end turns
smeared over a band).  What a solver does not deliver is switched off on the page with that reason, and is never written as a zero.
"""
from __future__ import annotations

import importlib
import math
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

import numpy as np

from .run_format import RunWriter, kind_of, sector_copies
from .settings import problem

MU0 = 4.0e-7 * math.pi
NEW = "motor_ai_sim.simulation.static3d.engine"
#: what the solvers of today take; ``unused`` = settings they do not read, per solve type (the edge elements exist in one order only)
TODAY: Dict[str, Any] = {"name": "today", "solve_types": ["no_load", "static"], "coil_models": ["simplified"], "element_orders": [1, 2], "symmetries": ["sector_half"],
                         "unused": {"no_load": ["h_end_mm", "h_stack_mm", "h_winding_mm", "air_axial", "n_angles", "theta_deg", "coil_model"], "static": ["h_end_mm", "h_stack_mm", "h_winding_mm", "air_axial", "n_angles", "theta_deg", "element_order"]}, "cost": {"no_load": "potential", "static": "edges"}}


class NotDelivered(ValueError):
    """The solver of this version does not do what was asked."""


def _new() -> Any:
    try:
        m = importlib.import_module(NEW)
    except ModuleNotFoundError as e:
        if e.name and NEW.startswith(e.name):
            return None
        raise
    return m if callable(getattr(m, "solve_run", None)) else None


def capabilities() -> Dict[str, Any]:
    m = _new()
    if m is None:
        return dict(TODAY)
    c = {"name": "prisms", "solve_types": ["static"], "coil_models": ["strip"], "element_orders": [2], "symmetries": ["sector_half"], "unused": {}, "cost": {},
         **dict(getattr(m, "CAPABILITIES", {}) or {})}
    c["unused"] = {t: list(c["unused"].get(t) or []) for t in c["solve_types"]}
    c["cost"] = {t: c["cost"].get(t, "prisms") for t in c["solve_types"]}
    return c


def not_delivered(s: Mapping[str, Any], caps: Optional[Mapping[str, Any]] = None) -> List[Dict[str, Any]]:
    caps = caps or capabilities()
    asked = (("solve_type", "solve_types"), ("coil_model", "coil_models"), ("element_order", "element_orders"), ("symmetry", "symmetries"))
    return [problem(k, "not_delivered", "%s = %s is not delivered by the solver yet" % (k, s[k])) for k, have in asked if s.get(k) not in caps[have]]


def solve(spec: Mapping[str, Any], out: RunWriter, progress: Callable[..., None], cancelled: Callable[[], bool]) -> None:
    bad = not_delivered(spec["settings"])
    if bad:
        raise NotDelivered("; ".join(b["text"] for b in bad))
    m = _new()
    if m is not None:
        m.solve_run(spec, out, progress, cancelled)
    else:
        solve_today(spec, out, progress, cancelled)


# ── the solvers of today ──

def hot_section(spec: Mapping[str, Any]) -> Tuple[Any, Optional[float]]:
    """``(section, B at the knee)``: the cross-section with the materials in work, the magnets at the temperature of the 2-D point (same rule as the 2-D solver: the card rescaled)."""
    from dataclasses import replace
    from motor_ai_sim.simulation.static3d.motor_geometry import effective_material_assignments, load_motor_section
    section = load_motor_section(geo_override=dict(spec["geometry"]))
    t = spec["inputs"].get("magnet_temp_c")
    card = magnet_card(effective_material_assignments().get("magnet"))
    hot = card.at_temperature(float(t)) if t is not None else card
    k = float(hot.Br) / float(card.Br)
    section.regions = [replace(r, M=tuple(k * float(v) for v in r.M), mu_r=float(hot.mu_rec)) if r.kind == "magnet" else r for r in section.regions]
    section.Br_T, section.mu_rec = float(hot.Br), float(hot.mu_rec)
    return section, knee_flux_density(hot)


def magnet_card(name: Optional[str]) -> Any:
    """The card of the page (own materials travel with the run), else the one of the library."""
    from motor_ai_sim import materials as ML
    from motor_ai_sim.material_context import get_request_materials
    own = ((get_request_materials() or {}).get("materials") or {}).get(name)
    return ML.material_from_dict((own or {}).get("category") or "magnet", str(name), own) if own else ML.get_magnet(str(name))


def knee_flux_density(card: Any, lost: float = 0.02) -> Optional[float]:
    """B along the magnetisation, T, below which the magnet loses more than ``lost`` of its remanence for good: from there the recoil line comes back to
    ``(1 - lost) Br``.  2 % is the limit every motor is judged by; the recoil slope is taken as in ``simulation/demag.py``, from the reversible branch.
    ``None`` for a card without a curve; a curve that ends before that point gives its last value.

    Not the curve at ``card.h_knee``: on most cards that is where the polarisation is already gone, and a margin counted from there looks safe when nothing is."""
    curve = sorted((float(h), float(b)) for h, b in (getattr(card, "bh_curve", None) or ()))
    knee = getattr(card, "h_knee", None)
    if len(curve) < 2 or knee is None or curve[-1][1] <= 0.0:
        return None
    h, b = np.array(curve).T
    line = h >= 0.6 * float(knee)
    slope = float(np.polyfit(h[line], b[line], 1)[0]) if line.sum() >= 3 else float((b[-1] - b[-2]) / (h[-1] - h[-2]))
    back = (b - slope * h) / b[-1]                                              # what is left of the remanence after a visit to each point
    for i in range(h.size - 2, -1, -1):
        if back[i] < 1.0 - lost:
            part = (back[i + 1] - (1.0 - lost)) / (back[i + 1] - back[i])
            return float(b[i + 1] + part * (b[i] - b[i + 1]))
    return float(b[0])


def _parts(tm: Any, section: Any) -> List[Dict[str, Any]]:
    from motor_ai_sim.simulation.static3d.viewer import _region_materials
    mats = _region_materials(section)
    m = {r.name: [float(v) for v in r.M] for r in section.regions if r.kind == "magnet"}
    return [{"id": int(i), "name": str(n), "kind": kind_of(str(n)), **({"material": mats[n]} if mats.get(n) else {}), **({"M_dir": m[n]} if n in m else {})}
            for n, i in sorted(dict(tm.names).items(), key=lambda x: int(x[1]))]


def _magnets(tm: Any, section: Any, B: np.ndarray, H: np.ndarray, knee: Optional[float]) -> Dict[str, np.ndarray]:
    """H along the magnetisation, and how far B along it lies above the knee."""
    h, m = np.full(B.shape[1], np.nan), np.full(B.shape[1], np.nan)
    for r in section.magnet_regions():
        el = tm.elements(r.name)
        v = np.asarray(r.M, float)
        v = v / max(float(np.linalg.norm(v)), 1e-300)
        h[el] = v @ H[:, el]
        if knee is not None:
            m[el] = v @ B[:, el] - knee
    return {"demag_el": h, **({"demag_margin": m} if knee is not None else {})}


def solved_gamma(inputs: Mapping[str, Any]) -> float:
    """The angle that goes into the solver: a generator runs at the angle of the page plus 180 degrees, as in 2-D (``routes/simulation.py``)."""
    return float(inputs["gamma_deg"]) + (180.0 if str(inputs.get("mode") or "motor").lower() == "generator" else 0.0)


def currents(spec: Mapping[str, Any], section: Any, theta_deg: float) -> Dict[str, float]:
    """Phase currents of one coil at this rotor angle, from the 2-D solver's own excitation."""
    from motor_ai_sim.simulation.static3d.winding3d import phase_currents
    i = spec["inputs"]
    amps, _ = phase_currents(section, float(i["current_A_rms"]), solved_gamma(i), theta_deg, connection=i.get("connection"), daxis_deg=float(i["daxis_deg"]))
    return {k: float(v) for k, v in amps.items()}


def solve_today(spec: Mapping[str, Any], out: RunWriter, progress: Callable[..., None], cancelled: Callable[[], bool]) -> None:
    from motor_ai_sim.simulation.static3d import end_effect as EE, loaded as L
    from motor_ai_sim.simulation.static3d.motor_mesh import build_section_mesh_2d
    s = spec["settings"]
    loaded = s["solve_type"] == "static"
    progress("mesh", 0.02, "section")
    section, knee = hot_section(spec)
    sect = build_section_mesh_2d(section, box_factor=1.0 + s["air_radial"], h_gap=s["h_gap_mm"], h_solid=s["h_solid_mm"])
    if cancelled():
        return
    progress("solve", 0.08, "")
    amps = currents(spec, section, 0.0) if loaded else {}
    if loaded:
        run = L.solve_sector_loaded(section, sect, I_ph=amps, n_stack=s["layers_stack"], n_cap=s["layers_air"], n_ew=s["layers_end"], tol=s["tol"], max_iter=s["max_iter"],
                                    linear_iron=not s["nonlinear"])
        B, H = np.asarray(run.sol.B_elementwise()), np.asarray(run.sol.H_elementwise())
    else:
        run = EE.solve_sector(section, sect, order=s["element_order"], n_stack=s["layers_stack"], n_cap=s["layers_end"] + s["layers_air"], tol=s["tol"], max_iter=s["max_iter"],
                              linear_iron=not s["nonlinear"])
        B = np.asarray(run.sol.B_elementwise())
        H = (B - MU0 * np.asarray(run.sol.M_el)) / np.asarray(run.sol.mu_diag())
    if cancelled():
        return
    progress("write", 0.90, "")
    tm = run.tm
    out.mesh_tet(tm.mesh.p, tm.mesh.t, tm.cell_region, _parts(tm, section),
                 {"sector_deg": section.sector_deg, "antiperiodic": section.antiperiodic, "half_length": True,
                  "copies": sector_copies(section.n_sectors, section.sector_deg, section.antiperiodic, True)}, unknowns=int(run.sol.ndofs))
    mag = _magnets(tm, section, B, H, knee)
    out.state(0.0, electrical_deg=0.0, currents=amps, B=B, H=H, **mag)
    pic = dict(run.sol.picard or {})
    out.solver("static3d", formulation="edge elements, tetrahedra" if loaded else "scalar potential, tetrahedra, order %d" % s["element_order"],
               converged=pic.get("converged") if s["nonlinear"] else True, residual=(pic.get("history") or [None])[-1], iterations=pic.get("iterations"))
    if s["nonlinear"] and pic.get("converged") is False:
        out.warning("not_converged")
    if loaded:
        out.warning("simplified_end_turns")
    progress("write", 0.93, "")
    try:
        # one parallel path carries 1/n of the coils: the linkage of a phase is that of all its coils in series divided by the paths
        from motor_ai_sim.winding import parse_connection
        paths = max(int(parse_connection(str(spec["inputs"].get("connection") or "1S"))[0]), 1)
        units = L.unit_phase_windings(section)
        lam = L.flux_linkage(run, units) if loaded else L.coil_linkage(run, units)
        out.number("flux_linkage_Wb" if loaded else "flux_linkage_pm_Wb", L.linkage_amplitude(lam) / paths)
    except Exception as e:                                   # noqa: BLE001 - the field stands on its own; the number is then absent
        out.warning("no flux linkage: %s" % e)
    if not loaded:
        try:
            out.number("gap_spill", EE.spill_profile(run, n_in=25, n_out=6)["k_flux_self"])
        except Exception as e:                               # noqa: BLE001
            out.warning("no profile along the shaft: %s" % e)
    try:
        from .coil_body import coil_body
        body = coil_body(section)
        if body:
            out.coil(**body)
    except Exception as e:                                   # noqa: BLE001 - a picture of the copper is not a condition of the field
        out.warning("no winding body: %s" % e)
