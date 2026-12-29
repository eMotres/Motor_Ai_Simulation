"""Which solver answers a run.

``motor_ai_sim.simulation.static3d.engine`` (``solve_run``, ``CAPABILITIES``) is looked up when a run starts, so it needs no change here on the day it
arrives.  Without it the two solvers of today answer: magnets only (scalar potential, tetrahedra) and one rotor angle with current (edge elements, end turns
smeared over a band).  What a solver does not deliver is switched off on the page with that reason, and is never written as a zero.
"""
from __future__ import annotations

import importlib
import math
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from motor_ai_sim.simulation.static3d.engine import knee_flux_density      # the one limit of the magnet, for both solvers

from .inputs import winding_current
from .run_format import RunWriter, kind_of, sector_copies
from .settings import problem

MU0 = 4.0e-7 * math.pi
NEW = "motor_ai_sim.simulation.static3d.engine"
#: what the solvers of today take; ``unused`` = settings they do not read, per solve type (the edge elements exist in one order only)
TODAY: Dict[str, Any] = {"name": "today", "solve_types": ["no_load", "static"], "coil_models": ["simplified"], "element_orders": [1, 2], "symmetries": ["sector_half"],
                         "unused": {"no_load": ["n_thin", "h_end_mm", "h_stack_mm", "h_winding_mm", "air_axial", "n_angles", "theta_deg", "coil_model"], "static": ["n_thin", "h_end_mm", "h_stack_mm", "h_winding_mm", "air_axial", "n_angles", "theta_deg", "element_order"]}, "cost": {"no_load": "potential", "static": "edges"}}


#: remanence [T] that no ferrite reaches: a magnet card below it that does not say how well it conducts is taken for a ceramic
CERAMIC_BR_T = 0.6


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


def coupled_available() -> bool:
    """Whether the prepared field source needed by thermal coupling is installed."""
    m = _new()
    return callable(getattr(m, "prepare_coupled", None))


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


def mesh_only(spec: Mapping[str, Any], out: RunWriter) -> None:
    """The mesh and the winding of the run ``spec`` without its fields: ``only`` = "mesh" in what :func:`runner.run` gets."""
    m = _new()
    if m is None:
        raise NotDelivered("the mesh of a run is shown by the solver on prisms, which is not here")
    m.mesh_run(spec, out)


# ── the solvers of today ──

def hot_magnet(spec: Mapping[str, Any]) -> Any:
    """The magnet's card at the temperature of the 2-D point."""
    from motor_ai_sim.simulation.static3d.motor_geometry import effective_material_assignments
    card, t = magnet_card(effective_material_assignments().get("magnet")), spec["inputs"].get("magnet_temp_c")
    return card if t is None else card.at_temperature(float(t))


def remanence_left(B: np.ndarray, magnets: Sequence[Tuple[np.ndarray, Any]], card: Any) -> Dict[str, np.ndarray]:
    """``br_left_pct``: what every magnet cell keeps of its remanence after this field, per cent; NaN outside the magnets, absent without a curve.

    The rule and the code are those of the 2-D map (``simulation.demag.MagnetDemag``).  ``magnets``: (cells, region) of each.  One field, one rotor
    position: the worst of a period needs a run that turns."""
    from types import SimpleNamespace
    from motor_ai_sim.simulation.demag import MagnetDemag
    B = np.asarray(B, float)
    left, out = np.ones(B.shape[1]), np.full(B.shape[1], np.nan)
    curve = getattr(card, "bh_curve", None)
    rule = MagnetDemag({i: el for i, (el, _) in enumerate(magnets)},
                       {i: SimpleNamespace(Mx=float(r.M[0]), My=float(r.M[1]), mu_r=float(r.mu_r), bh_curve=curve) for i, (_, r) in enumerate(magnets)}, None, left)
    if not rule.active:
        return {}
    rule.update(B[0], B[1])
    for d in rule.mags:
        out[d["idx"]] = 100.0 * left[d["idx"]]
    return {"br_left_pct": out}


def hot_section(spec: Mapping[str, Any]) -> Tuple[Any, Optional[float]]:
    """``(section, B at the knee)``: the cross-section with the materials in work, the magnets at the temperature of the 2-D point (same rule as the 2-D solver: the card rescaled)."""
    from motor_ai_sim.simulation.static3d.motor_geometry import effective_material_assignments, load_motor_section
    card, hot = magnet_card(effective_material_assignments().get("magnet")), hot_magnet(spec)
    return _with_card(load_motor_section(geo_override=dict(spec["geometry"])), hot, float(card.Br)), knee_flux_density(hot)


def section_at(section: Any, spec: Mapping[str, Any]) -> Any:
    """The ``section`` of :func:`hot_section` with its magnets at the temperature ``spec`` has now."""
    return _with_card(section, hot_magnet(spec), float(section.Br_T))


def plane_mesh(spec: Mapping[str, Any], sectors: int) -> Dict[str, Any]:
    """One of the ``sectors`` of the cross-section as the 2-D side and the thermal model have it, triangles and their parts, with the mesh settings of the motor; not solved."""
    import asyncio
    import json
    from motor_ai_sim.routes.simulation import build_fem_mesh_2d_sliding_band
    got = asyncio.run(build_fem_mesh_2d_sliding_band(geo=json.dumps(spec["geometry"]), n_sectors=int(sectors), geo_mesh=True, structured_gap=True))
    return {k: got[k] for k in ("vertices", "triangles", "domain_per_tri", "r_slip_m", "extent")}


def _with_card(section: Any, hot: Any, was: float) -> Any:
    """``section`` with the magnets of the card ``hot`` instead of the ones with a remanence of ``was`` [T]."""
    from dataclasses import replace
    k = float(hot.Br) / was
    regions = [replace(r, M=tuple(k * float(v) for v in r.M), mu_r=float(hot.mu_rec), demag_curve=list(hot.bh_curve or []) or None) if r.kind == "magnet" else r
               for r in section.regions]
    return replace(section, regions=regions, Br_T=float(hot.Br), mu_rec=float(hot.mu_rec))


def magnet_card(name: Optional[str]) -> Any:
    """The card of the page (own materials travel with the run), else the one of the library."""
    from motor_ai_sim import materials as ML
    from motor_ai_sim.material_context import get_request_materials
    own = ((get_request_materials() or {}).get("materials") or {}).get(name)
    return ML.material_from_dict((own or {}).get("category") or "magnet", str(name), own) if own else ML.get_magnet(str(name))


def magnet_conductivity() -> Tuple[float, bool]:
    """Conductivity of the magnets [S/m], and whether their card gives it.

    A card that gives zero is believed: such a magnet carries no current and loses nothing.  Only a card without the value is helped out, a rare-earth magnet
    with what the 2-D solver takes for a sintered one, a ferrite with nothing: it is a ceramic and practically an insulator."""
    from motor_ai_sim import materials as ML
    from motor_ai_sim.material_context import get_request_materials
    from motor_ai_sim.simulation.fem_solver_2d import SIGMA_NDFEB
    from motor_ai_sim.simulation.static3d.motor_geometry import effective_material_assignments
    name = str(effective_material_assignments().get("magnet"))
    card = magnet_card(name)
    if float(card.sigma or 0.0) > 0.0:
        return float(card.sigma), True
    row = ((get_request_materials() or {}).get("materials") or {}).get(name) or (ML._load().get("magnet") or {}).get(ML.canonical_material_name(name)) or {}
    if row.get("sigma") is not None:
        return 0.0, True
    return (SIGMA_NDFEB if float(card.Br) > CERAMIC_BR_T else 0.0), False


def winding_resistivity(temp_c: float) -> float:
    """Resistivity of the winding's conductor at ``temp_c`` [Ohm m], from its card; copper by the constants of the 2-D solver, so both have the same loss."""
    from motor_ai_sim import materials as ML
    from motor_ai_sim.material_context import get_request_materials
    from motor_ai_sim.simulation.field_ops import ALPHA_CU, RHO_CU_20
    from motor_ai_sim.simulation.static3d.motor_geometry import effective_material_assignments
    name = effective_material_assignments().get("slot")
    own = ((get_request_materials() or {}).get("materials") or {}).get(name)
    card = ML.material_from_dict((own or {}).get("category") or "conductor", str(name), own) if own else ML.get_material("conductor", str(name)) if name else None
    if card is None or abs(card.sigma * RHO_CU_20 - 1.0) < 0.01:
        return RHO_CU_20 * (1.0 + ALPHA_CU * (float(temp_c) - 20.0))
    return 1.0 / ML.conductivity_at(card, float(temp_c))[0]


def _said_by_the_card(part: str, temp_c: Optional[float]) -> Tuple[Optional[float], str]:
    """Conductivity [S/m] the card of a part's material states at ``temp_c``, ``None`` when it states none, and the kind of the card ("" = in no library)."""
    from motor_ai_sim import materials as ML
    from motor_ai_sim.material_context import get_request_materials
    from motor_ai_sim.simulation.static3d.motor_geometry import effective_material_assignments
    name = str(effective_material_assignments().get(part) or "")
    own = ((get_request_materials() or {}).get("materials") or {}).get(name)
    kinds = [own.get("category") or "steel"] if own else [k for k in ("conductor", "steel", "magnet", "insulator") if ML.canonical_material_name(name) in (ML._load().get(k) or {})]
    if not kinds:
        return None, ""
    card = ML.material_from_dict(kinds[0], name, own) if own else ML.get_material(kinds[0], name)
    sigma = ML.conductivity_at(card, temp_c)[0]
    row = own or ML._load()[kinds[0]][ML.canonical_material_name(name)]
    return (float(sigma) if sigma > 0.0 or row.get("sigma") is not None else None), kinds[0]


def conductivity_of(part: str, temp_c: Optional[float], otherwise: float) -> Tuple[float, bool]:
    """Conductivity of the material of a part [S/m] at ``temp_c``, and whether its card gives it.  An insulator, or a card that says zero, carries no current; a metal
    whose card says nothing gets ``otherwise``."""
    sigma, kind = _said_by_the_card(part, temp_c)
    if sigma is None:
        return (0.0, True) if kind == "insulator" else (float(otherwise), False)
    return sigma, True


def shaft_conductivity(temp_c: Optional[float]) -> Tuple[float, bool]:
    """:func:`conductivity_of` the shaft; a metal whose card says nothing is taken as the 2-D solver takes it."""
    from motor_ai_sim.simulation.fem_solver_2d import SIGMA_SHAFT
    return conductivity_of("shaft", temp_c, SIGMA_SHAFT)


def sleeve_conductivity(temp_c: Optional[float]) -> Optional[float]:
    """Conductivity [S/m] of the sleeve round the magnets as its card states it, ``None`` when nobody knows: a material of no library, or a card that says nothing,
    whatever its kind (the fibre composites stand among the insulators, and they do conduct a little).  What is not known is never made a zero."""
    return _said_by_the_card("sleeve", temp_c)[0]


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


def currents(spec: Mapping[str, Any], section: Any, theta_deg: float, axis_turned_deg: float = 0.0) -> Dict[str, float]:
    """Phase currents of one coil at this rotor angle, from the 2-D solver's own excitation.

    ``axis_turned_deg`` is added to the d axis of the 2-D side [electrical deg] when the phases of the 3-D model stand elsewhere than those it was measured
    with (``WoundMachine.axis_turned_deg``).  The real coils sit on the teeth they are wound on; with 24 or 48 slots the 2-D numbers of the slots put them one
    slot further, 210 degrees with 28 or 56 poles."""
    from motor_ai_sim.simulation.static3d.winding3d import phase_currents
    i = spec["inputs"]
    amps, _ = phase_currents(section, winding_current(i), solved_gamma(i), theta_deg, connection=i.get("connection"),
                             daxis_deg=(float(i["daxis_deg"]) + axis_turned_deg) % 360.0)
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
    mag.update(remanence_left(B, [(tm.elements(r.name), r) for r in section.magnet_regions()], hot_magnet(spec)))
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
