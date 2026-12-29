"""Selection and provenance of the experimental optimisation evaluator."""
from __future__ import annotations

import os
import math

METHOD = "sixth_static_2d"
DISCRETISATION = "exact_repeated_cell_v1"
PROFILE = "exact_repeated_cell_v1_geometric_axis_v1"
SEARCH_PROFILE = "magnetostatic_settled_demag_power_search_v4"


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
