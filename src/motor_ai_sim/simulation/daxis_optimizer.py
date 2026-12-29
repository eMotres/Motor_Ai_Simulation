"""Conservative geometric d-axis shortcut for optimizer candidates.

This module deliberately contains no FEM and is opt-in.  It is safe only when
the CAD inputs are known mirror-symmetric and the resolved winding has a
usable phase-A space vector.  Callers must fall back to the measured
calibration for every other case.
"""
from __future__ import annotations

from typing import Any, Mapping, Optional, Sequence, Tuple
import contextlib
import contextvars
import math
from numbers import Real

from motor_ai_sim.simulation.geometry_2d import build_winding_layout, daxis_of_layout


# The solver owns the CAD mirror-symmetry whitelist. The remaining fields are
# resolved topology or values derived from it by merge_geo_override.
_RESOLVED_KEYS = frozenset({
    "num_seg", "num_slots_per_segment", "num_poles_per_segment",
    "num_slots", "num_poles", "angle_slot", "slot_pitch",
    "angle_pole", "pole_pitch", "shaft_inner_radius",
})

_REQUEST = contextvars.ContextVar("daxis_geometric_optimizer_request", default=None)


@contextlib.contextmanager
def geometric_optimizer_scope(request: bool = True):
    token = _REQUEST.set(bool(request))
    try:
        yield
    finally:
        _REQUEST.reset(token)


def geometric_optimizer_requested() -> bool:
    return bool(_REQUEST.get())


def geometric_optimizer_daxis(
    geo: Mapping[str, Any],
    layout: Sequence[Tuple[str, int]],
    *,
    num_slots: int,
    num_poles: int,
    single_layer: bool = True,
) -> Tuple[Optional[float], dict]:
    """Return a geometry d-axis only for a proven eligible optimizer point.

    The angle is supplied by the existing CAD winding formula; this function
    never contains a topology-specific constant.  ``None`` means callers must
    use the full measured calibration.
    """
    from motor_ai_sim.simulation.fem_solver_2d import _DAXIS_SYMMETRIC_KEYS

    if not isinstance(geo, Mapping):
        return None, {"eligible": False, "reason": "geometry is not a mapping"}
    g = dict(geo)
    unknown = sorted(str(k) for k in set(g) - _DAXIS_SYMMETRIC_KEYS - _RESOLVED_KEYS)
    if unknown:
        return None, {"eligible": False, "reason": "unknown geometry keys: " + ", ".join(unknown)}
    if any((not isinstance(value, Real) or not math.isfinite(float(value)))
           for value in g.values()):
        return None, {"eligible": False, "reason": "invalid or nonfinite geometry value"}
    try:
        if (isinstance(num_slots, bool) or isinstance(num_poles, bool)
                or not isinstance(num_slots, int) or not isinstance(num_poles, int)):
            raise ValueError("slot/pole counts must be integral")
        ns, npoles = num_slots, num_poles
    except (TypeError, ValueError, OverflowError):
        return None, {"eligible": False, "reason": "invalid slot/pole counts"}
    if ns <= 0 or npoles <= 0 or ns % 2 or npoles % 2 or not layout:
        return None, {"eligible": False, "reason": "unsupported topology counts or empty winding"}
    if not single_layer:
        return None, {"eligible": False, "reason": "CAD mirror winding requires one layer"}
    if ("num_slots" in g and g["num_slots"] != ns) or ("num_poles" in g and g["num_poles"] != npoles):
        return None, {"eligible": False, "reason": "resolved geometry topology disagrees with CAD"}
    # Explicit resolved counts win over segment fields in the CAD builder;
    # retained segment fields may belong to the baseline of an override.
    for key, expected in (("angle_slot", 360.0 / ns), ("angle_pole", 360.0 / npoles),
                          ("slot_pitch", 2 * math.pi / ns), ("pole_pitch", 2 * math.pi / npoles)):
        if key in g:
            try:
                if not math.isclose(float(g[key]), expected, rel_tol=1e-8, abs_tol=1e-8):
                    return None, {"eligible": False, "reason": "inconsistent resolved " + key}
            except (TypeError, ValueError, OverflowError):
                return None, {"eligible": False, "reason": "invalid resolved " + key}
    phases = [str(row[0]) for row in layout if isinstance(row, (tuple, list)) and len(row) >= 2]
    if len(phases) != len(layout) or phases.count("A") == 0:
        return None, {"eligible": False, "reason": "winding has no usable phase-A basis"}
    try:
        signs = [row[1] for row in layout]
    except (TypeError, ValueError, OverflowError):
        return None, {"eligible": False, "reason": "winding sign is not integral"}
    if any(isinstance(sign, bool) or not isinstance(sign, int) for sign in signs):
        return None, {"eligible": False, "reason": "winding sign is not integral"}
    if any(str(row[0]) not in {"A", "B", "C"} or sign not in (-1, 1)
           for row, sign in zip(layout, signs)):
        return None, {"eligible": False, "reason": "winding phase/sign basis is unknown"}
    if len(layout) != ns or any(phases.count(p) == 0 for p in ("A", "B", "C")):
        return None, {"eligible": False, "reason": "winding is not a complete balanced three-phase layout"}
    # Explicit layouts may be asymmetric even when their phase counts match.
    # The canonical star-of-slots basis is the winding whose placement and
    # mirror axes are tied to the CAD tooth and rotor conventions.
    canonical = build_winding_layout(ns, npoles // 2, single_layer=single_layer)
    if list(map(tuple, layout)) != list(map(tuple, canonical)):
        return None, {"eligible": False, "reason": "winding differs from canonical CAD symmetry"}
    vectors = {}
    for phase in ("A", "B", "C"):
        vectors[phase] = sum(
            sign * complex(math.cos(2 * math.pi * (k + 0.5) * (npoles // 2) / ns),
                           math.sin(2 * math.pi * (k + 0.5) * (npoles // 2) / ns))
            for k, (ph, sign) in enumerate(layout) if ph == phase)
    amplitudes = [abs(vectors[phase]) for phase in ("A", "B", "C")]
    scale = max(amplitudes)
    if (scale < 1e-9 or min(amplitudes) < scale * (1 - 1e-8)
            or abs(sum(vectors.values())) > scale * 1e-8):
        return None, {"eligible": False, "reason": "winding phase space vectors are unbalanced"}
    axis = daxis_of_layout(ns, npoles, layout)
    if axis is None:
        return None, {"eligible": False, "reason": "winding space vector is degenerate"}
    return float(axis), {
        "eligible": True,
        "method": "geometry_2d.daxis_of_layout",
        "daxis_deg": float(axis),
    }
