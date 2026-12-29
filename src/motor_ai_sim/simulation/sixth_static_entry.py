"""Isolated optimiser entry for the eight-position static approximation."""
from __future__ import annotations

import inspect
import math

from .sixth_static_2d import METHOD, SixthStaticRefused


def check_request(sim, settings):
    """Reject requests whose meaning would change before the native mesh check."""
    from .search_profile import search_enabled
    search_profile = search_enabled()
    if settings.get("sampling_purpose", "optimization") != "optimization":
        raise SixthStaticRefused("sixth_static_2d is only an optimisation estimate")
    if settings.get("element_order", 2) != 2:
        raise SixthStaticRefused("sixth_static_2d requires the native P2 formulation")
    drive = str(sim.get("drive") or "current").lower()
    if drive != "current":
        raise SixthStaticRefused(
            "sixth_static_2d requires sine current supply; requested " + drive)
    if sim.get("pwm") or sim.get("pwm_enabled") or sim.get("block_current"):
        raise SixthStaticRefused("PWM and block currents require the full run")
    if str(sim.get("current_waveform") or "sine").lower() not in ("sine", "sinusoidal"):
        raise SixthStaticRefused("the current waveform is not sinusoidal")
    if int(sim.get("phase_count", sim.get("phases", 3)) or 3) != 3 or sim.get("six_phase"):
        raise SixthStaticRefused("sixth_static_2d requires three phases")
    if sim.get("unbalanced") or sim.get("unbalanced_winding"):
        raise SixthStaticRefused("unbalanced winding/current requires the full run")
    if not search_profile and (sim.get("transient_demagnetisation") or sim.get("demag_transient")
            or sim.get("tdm_demag") in ("full", "transient", "march")):
        raise SixthStaticRefused("transient demagnetisation requires the full run")
    if not search_profile and (settings.get("demag") if settings.get("demag") is not None
            else sim.get("demag")):
        raise SixthStaticRefused("per-element transient demagnetisation requires the full run")
    if not search_profile and (sim.get("eddy") or sim.get("eddy_reaction")):
        raise SixthStaticRefused("coupled eddy-current reaction requires the full run")


def run_one(*args, **kwargs):
    """Use the ordinary result projection with static fields and isolated stores."""
    from motor_ai_sim.config import get_config
    from motor_ai_sim.optimization.refine_proc import run_one as full
    from motor_ai_sim.routes import simulation as route
    from motor_ai_sim.run_recording import no_record
    from motor_ai_sim.simulation import fem_solver_2d as solver
    from .search_profile import search_enabled

    bound = inspect.signature(full).bind(*args, **kwargs)
    bound.apply_defaults()
    settings = bound.arguments
    sim = dict(get_config().get("simulation") or {})
    check_request(sim, settings)
    from .geometry_2d import merge_geo_override
    base_geo = dict(get_config().get("geometry") or {})
    overrides = settings.get("overrides") or {}
    geo = merge_geo_override(base_geo, overrides)
    for key in ("magnet_lamination_tan", "magnet_lamination"):
        try:
            if float(geo.get(key) or 0.0) != 0.0:
                raise SixthStaticRefused("segmented magnets require the full run")
        except (TypeError, ValueError) as exc:
            if isinstance(exc, SixthStaticRefused):
                raise
            raise SixthStaticRefused("invalid magnet segmentation setting") from exc
    slots = int(geo.get("num_slots") or 0)
    poles = int(geo.get("num_poles") or 0)
    from .exact_repeated_2d import PUBLIC_CELLS
    if (slots, poles) not in PUBLIC_CELLS:
        raise SixthStaticRefused("exact repeated-cell mode requires a supported public slot/pole topology")
    sectors = int(settings.get("n_sectors") or -1)
    if sectors == -1:
        sectors = math.gcd(slots, poles)
    if sectors <= 1 or slots % sectors or poles % sectors:
        raise SixthStaticRefused("exact repeated-cell mode requires a divisible sector wedge")
    search_profile = search_enabled()
    state = {
        "static_demag": not search_profile,
        "static_screen": search_profile,
        "requested_coupled_eddy": bool(sim.get("eddy", False)),
        "requested_steps": settings["steps"],
        "requested_periods": settings["n_periods"],
        "demag_policy": ("settled_static_candidate" if search_profile
                         else "worst_static_position"),
        "validation": "experimental; numerical qualification needs server runs",
        "exact_repeated": True,
        "image_correction": False,
    }
    settings.update(steps=48, n_periods=1.0, rotor_eddy=True, demag=False,
                    report_demag_loss=True, optimizer_candidate=True,
                    n_sectors=sectors, structured_gap=True, geo_mesh=True)
    tokens = [(solver._SIXTH_STATIC_2D, solver._SIXTH_STATIC_2D.set(state)),
              (solver._NO_WARM_CACHE_CTX, solver._NO_WARM_CACHE_CTX.set(True)),
              (route._BACKGROUND_RUN, route._BACKGROUND_RUN.set(True))]
    try:
        with no_record():
            try:
                result = full(**settings)
            except Exception as exc:
                # The kernel translates solver exceptions into failed results.
                if state.get("refusal"):
                    raise SixthStaticRefused(state["refusal"]) from exc
                raise
        if result.get("method") != METHOD:
            raise SixthStaticRefused("the exact repeated-cell solver returned no method marker")
        inductance = result.get("inc_ldq") or {}
        if inductance.get("Ld_mH") is None or inductance.get("Lq_mH") is None:
            raise SixthStaticRefused("the native differential Ld/Lq measurement failed")
        return {**result, "qualified": False, "fast2d_requested": True,
                **({"search_loss_model": {
                    "magnet_shaft_sleeve": "eddy_solver_2d.rotor_eddy_solver_bc",
                    "field": "magnetostatic_without_coupled_eddy_reaction",
                    "transient_demagnetisation": "omitted; native settled static Br candidate",
                }} if search_profile else {})}
    finally:
        for variable, token in reversed(tokens):
            variable.reset(token)
