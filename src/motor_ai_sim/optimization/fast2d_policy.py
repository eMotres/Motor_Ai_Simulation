"""Selection and provenance of the experimental optimisation evaluator."""
from __future__ import annotations

import os
import math

METHOD = "sixth_static_2d"
DISCRETISATION = "exact_repeated_cell_v1"
PROFILE = "exact_repeated_cell_v1_geometric_axis_v1_cad_grid_v2"
SEARCH_PROFILE = "magnetostatic_settled_demag_power_search_v7"

def geometry_refusal(geo):
    """Use the CAD policy without importing the field solver."""
    from motor_ai_sim.simulation.fast2d_geometry import geometry_refusal as check
    return check(geo)

def preflight(*, geo, winding=None, sim=None, settings=None, search_profile=False):
    """Cheap request/geometry gate shared by entry points, before any solve."""
    reason = geometry_refusal(geo)
    if reason:
        return reason
    sim = sim or {}; settings = settings or {}; winding = winding or {}
    if settings.get("sampling_purpose", "optimization") != "optimization":
        return "sixth_static_2d is only an optimisation estimate"
    if settings.get("element_order", 2) != 2:
        return "sixth_static_2d requires the native P2 formulation"
    if settings.get("airgap_macro"):
        return "airgap_macro=True has no exact structured moving-band image"
    if str(sim.get("drive") or "current").lower() != "current":
        return "sixth_static_2d requires sine current supply"
    if sim.get("pwm") or sim.get("pwm_enabled") or sim.get("block_current"):
        return "PWM and block currents require the full run"
    if str(sim.get("current_waveform") or "sine").lower() not in ("sine", "sinusoidal"):
        return "the current waveform is not sinusoidal"
    try:
        phases = int(sim.get("phase_count", sim.get("phases", 3)) or 3)
        winding_phases = int(winding.get("phases", 3) or 3)
    except (TypeError, ValueError, OverflowError):
        return "invalid phase count"
    if phases != 3 or winding_phases != 3 or sim.get("six_phase"):
        return "sixth_static_2d requires three phases"
    if sim.get("unbalanced") or sim.get("unbalanced_winding"):
        return "unbalanced winding/current requires the full run"
    if not search_profile and (sim.get("transient_demagnetisation") or sim.get("demag_transient")
            or sim.get("tdm_demag") in ("full", "transient", "march")
            or (settings.get("demag") if settings.get("demag") is not None else sim.get("demag"))):
        return "transient demagnetisation requires the full run"
    if not search_profile and (sim.get("eddy") or sim.get("eddy_reaction")):
        return "coupled eddy-current reaction requires the full run"
    if search_profile:
        from motor_ai_sim.simulation.virtual_work_torque import resolve_torque_method
        try:
            torque = resolve_torque_method(settings.get("torque_method"), sim)
        except ValueError as exc:
            return str(exc)
        if torque != "coulomb":
            return "static source-work search requires rotor-side Coulomb torque"
        speed = settings.get("rpm")
        if speed is None:
            speed = sim.get("rpm")
        if speed is not None:
            try:
                speed = float(speed)
            except (TypeError, ValueError, OverflowError):
                return "static source-work search requires a finite positive rpm"
            if not math.isfinite(speed) or speed <= 0.0:
                return "static source-work search requires a finite positive rpm"
    try:
        slots = int(geo.get("num_slots") or int(geo.get("num_seg") or 0) * int(geo.get("num_slots_per_segment") or 0))
        poles = int(geo.get("num_poles") or int(geo.get("num_seg") or 0) * int(geo.get("num_poles_per_segment") or 0))
    except (TypeError, ValueError, OverflowError):
        return "invalid slot/pole topology counts"
    from motor_ai_sim.simulation.exact_repeated_2d import PUBLIC_CELLS
    if (slots, poles) not in PUBLIC_CELLS:
        return "exact repeated-cell mode requires a supported public slot/pole topology"
    try:
        sectors = int(settings.get("n_sectors") or -1)
    except (TypeError, ValueError, OverflowError):
        return "invalid sector count"
    if sectors == -1:
        sectors = math.gcd(slots, poles)
    if sectors <= 1 or slots % sectors or poles % sectors:
        return "exact repeated-cell mode requires a divisible sector wedge"
    from motor_ai_sim.simulation.geometry_2d import build_winding_layout, daxis_of_layout
    from motor_ai_sim.simulation.static3d.phases import coils_of, equal_paths, every_sixth, sixth_shift
    try:
        layers = int(winding.get("layers", 1) or 1)
        layout = build_winding_layout(slots, poles // 2, single_layer=layers == 1,
                                      layout_str=winding.get("layout") or None)
    except (TypeError, ValueError, OverflowError) as exc:
        return "invalid winding layout or layers: " + str(exc)
    if layers != 1:
        return "CAD mirror winding requires one layer"
    try:
        coils = coils_of(layout)
    except (TypeError, ValueError) as exc:
        return "the winding cannot be checked for sixth symmetry: " + str(exc)
    if not every_sixth(coils, poles // 2):
        return "the actual winding has no sixth-period rotor image"
    connection = settings.get("connection") or winding.get("connection")
    try:
        if settings.get("n_parallel") is not None:
            paths = int(settings["n_parallel"])
        elif settings.get("connection") is not None:
            from motor_ai_sim.winding import parse_connection
            paths = int(parse_connection(connection)[0])
        else:
            paths = int(winding.get("n_parallel", 2) or 1)
    except (TypeError, ValueError, OverflowError) as exc:
        return "invalid winding connection or parallel paths: " + str(exc)
    if paths < 1:
        return "parallel winding paths must be positive"
    if not equal_paths(coils, poles // 2, paths):
        return "parallel winding paths do not have equal coil voltages"
    try:
        strands = int(geo.get("wire_parallel") or 1)
    except (TypeError, ValueError, OverflowError):
        return "invalid wire_parallel value"
    if strands < 1:
        return "wire_parallel must be positive"
    bond = str(settings.get("strand_bonding") or "").lower()
    if not bond:
        bond = "series" if strands > 1 else "transposed"
    if strands > 1 and bond.startswith(("ser", "sold", "par")):
        return "bonded multiple strips need coupled path-current constraints"
    if sixth_shift(len(coils), poles // 2) is None:
        return "the winding has no integral sixth turn"
    canonical = build_winding_layout(slots, poles // 2, single_layer=True)
    if layout != canonical:
        return "winding differs from canonical CAD symmetry"
    if daxis_of_layout(slots, poles, layout) is None:
        return "winding has no geometric d-axis basis"
    return None


def initial_shortlist_size(candidate_count):
    """Return the campaign's minimum full-preset validation window."""
    n = max(0, int(candidate_count))
    return min(n, max(8, int(math.ceil(n / 4.0)))) if n else 0


def shortlist_batches(candidate_count, initial=None):
    """Yield deterministic cumulative limits for ripple-constrained extension."""
    n = max(0, int(candidate_count))
    limit = initial_shortlist_size(n) if initial is None else min(n, max(0, int(initial)))
    while limit:
        yield limit
        if limit >= n:
            break
        limit = min(n, max(limit + 1, limit * 2))


def enabled(purpose="optimization", requested=None):
    """Final solves always use the full method; omission keeps the switch off."""
    if purpose != "optimization":
        return False
    return (os.environ.get("OPT_FAST2D", "").strip() == "1"
            if requested is None else requested is True)


def same_method(record, requested=None, search_profile=False):
    """Keep surrogate training and warm starts within one evaluation method."""
    # The caller passes the frozen campaign choice.  Ordinary full records and
    # the combined field/axis experiment are disjoint training families.
    if requested is None:
        requested = enabled()
    if not requested:
        return (record.get("method") != METHOD
                and not record.get("fast2d_requested")
                and record.get("axis_method") != "geometric_unvalidated")
    metadata = record.get("fast2d") or {}
    return (record.get("method") == METHOD
            and metadata.get("discretisation") == DISCRETISATION
            and (record.get("fast2d_profile") or {}).get("profile") == PROFILE
            and ((record.get("fast2d_profile") or {}).get("search_profile")
                 == (SEARCH_PROFILE if search_profile else None)))


def evaluate(full, *args, fast2d=None, search_profile=False, **kwargs):
    """Fall back with every original argument when the fast method refuses."""
    purpose = kwargs.get("sampling_purpose", "optimization")
    active = enabled(purpose, fast2d)
    if not active:
        return full(*args, **kwargs)
    from motor_ai_sim.simulation.daxis_optimizer import geometric_optimizer_scope
    # Axis eligibility is checked by the native calibration path regardless of
    # whether the exact repeated-cell field approximation accepts this motor.
    from motor_ai_sim.run_recording import no_record
    from motor_ai_sim.simulation.search_profile import search_scope
    with geometric_optimizer_scope(True), no_record(), search_scope(search_profile is True):
        return _evaluate_field(full, args, kwargs, search=search_profile is True)


def _evaluate_field(full, args, kwargs, *, search=False):
    from motor_ai_sim.simulation.sixth_static_2d import (
        SixthStaticRefused, run_one,
    )
    try:
        result = run_one(*args, **kwargs)
        return _profile(result, field=METHOD, search=search)
    except SixthStaticRefused as exc:
        from motor_ai_sim.simulation.daxis_optimizer import geometric_optimizer_scope
        from motor_ai_sim.simulation.search_profile import search_scope
        # A refusal runs the complete ordinary Optimization path, including
        # its calibrated d-axis. The experimental axis scope must not leak.
        with geometric_optimizer_scope(False), search_scope(False):
            result = full(*args, **kwargs)
        # Native full evaluations use sliding-band P2; label only this opt-in
        # envelope so the ordinary evaluator's result mapping stays unchanged.
        return _profile(result, field=(result.get("field_method")
                                       or result.get("method") or "sliding_band_p2"),
                        refusal=str(exc), search=search)


def _axis_method(result):
    source = result.get("daxis_source")
    return source or "unknown"


def _profile(result, *, field, refusal=None, search=False):
    axis = _axis_method(result)
    axis_policy = result.get("daxis_policy") or {}
    axis_refusal = (axis_policy.get("reason") if axis != "geometric_unvalidated" else None)
    return {**result, "fast2d_requested": True,
            "fast2d_method": METHOD, "field_method": field,
            "axis_method": axis,
            "axis_refusal": axis_refusal,
            "fast2d_profile": {"profile": PROFILE, "field_method": field, "axis_method": axis,
                               "search_profile": SEARCH_PROFILE if search else None,
                               "search_applied": bool(search and field == METHOD and not refusal),
                               "field_refusal": refusal,
                               "axis_refusal": axis_refusal},
            **({"fast2d_refusal": refusal} if refusal else {})}
