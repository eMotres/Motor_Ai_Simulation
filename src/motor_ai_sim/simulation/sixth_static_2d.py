"""Eligibility and phase symmetry for the eight-position static 2-D run."""
from __future__ import annotations

import math
from typing import Any, Dict, List, Mapping, Sequence

POSITIONS = 8
FULL_POSITIONS = 48
METHOD = "sixth_static_2d"


class SixthStaticRefused(ValueError):
    """The requested operating point is not invariant over one sixth."""


def refusal_reasons(config: Mapping[str, Any]) -> List[str]:
    """Return explicit reasons a one-sixth run cannot represent ``config``."""
    reasons: List[str] = []
    phases = int(config.get("phases", config.get("phase_count", 3)) or 3)
    if phases != 3:
        reasons.append("sixth symmetry requires a balanced three-phase winding")
    if config.get("pwm") or config.get("pwm_enabled"):
        reasons.append("PWM contains carrier harmonics and is not one-sixth periodic")
    supply = str(config.get("supply", config.get("drive", "current"))).lower()
    if "voltage" in supply or config.get("voltage_drive"):
        reasons.append("voltage supply requires the full circuit transient")
    if config.get("block_current") or str(config.get("current_waveform", "sine")).lower() in {"block", "square", "six_step"}:
        reasons.append("block currents do not have the required sine phase shift")
    if config.get("unbalanced") or config.get("unbalanced_winding"):
        reasons.append("unbalanced winding/current has no sixth-period rotor image")
    layout = config.get("winding_layout")
    pole_pairs = config.get("pole_pairs")
    if layout is not None and pole_pairs is not None:
        from .static3d.phases import coils_of, every_sixth
        try:
            if not every_sixth(coils_of(layout), int(pole_pairs)):
                reasons.append("the actual winding has no sixth-period rotor image")
        except (TypeError, ValueError) as exc:
            reasons.append("the winding cannot be checked for sixth symmetry: " + str(exc))
    else:
        reasons.append("the winding layout and pole-pair count are required to prove sixth symmetry")
    if config.get("transient_demagnetisation") or config.get("demag_transient"):
        reasons.append("transient demagnetisation must be solved over the full period")
    return reasons


def require_supported(config: Mapping[str, Any]) -> None:
    """Raise with all applicable reasons instead of silently changing physics."""
    why = refusal_reasons(config)
    if why:
        raise SixthStaticRefused("sixth_static_2d refused: " + "; ".join(why))


def can_run(config: Mapping[str, Any]) -> bool:
    """Whether the caller may select this opt-in method."""
    return not refusal_reasons(config)


validate_config = require_supported


def expand_sixth(values: Sequence[Any], *, phase_shift: int = 1) -> List[Any]:
    """Expand phase triplets with the three-phase sixth-period identity.

    This function accepts phase triplets only.  Torque and spatial fields need
    different image rules; silently negating a scalar torque is incorrect.
    """
    if len(values) != POSITIONS:
        raise ValueError(f"sixth_static_2d needs {POSITIONS} positions, got {len(values)}")
    if not all(isinstance(v, Mapping) and all(k in v for k in ("A", "B", "C"))
               for v in values):
        raise TypeError("sixth expansion requires A/B/C phase triplets; field and torque images must be derived separately")
    out = list(values)
    for _ in range(5):
        out.extend(_phase_image(v, phase_shift) for v in out[-POSITIONS:])
    return out


def _phase_image(value: Any, shift: int) -> Any:
    if isinstance(value, Mapping) and all(k in value for k in ("A", "B", "C")):
        keys = ("B", "C", "A") if shift >= 0 else ("C", "A", "B")
        return {**value, "A": _neg(value[keys[0]]), "B": _neg(value[keys[1]]), "C": _neg(value[keys[2]])}
    raise TypeError("a sixth image is defined here only for phase triplets")


def _neg(x: Any) -> Any:
    try:
        return -x
    except TypeError:
        return x


def summarize(samples: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """Compute common torque/ripple summaries from the expanded samples."""
    torque = [float(s["torque_Nm"]) for s in samples if "torque_Nm" in s]
    if not torque:
        return {}
    mean = sum(torque) / len(torque)
    ripple = (max(torque) - min(torque)) / abs(mean) * 100.0 if mean else math.inf
    return {"torque_mean_Nm": mean, "torque_ripple_pct": ripple,
            "torque_samples_Nm": torque}


def run_one(*args, **kwargs):
    """Evaluate one candidate on the native P2 mesh without recording a final run."""
    from .sixth_static_entry import run_one as evaluate
    return evaluate(*args, **kwargs)


__all__ = ["METHOD", "POSITIONS", "FULL_POSITIONS", "SixthStaticRefused",
           "refusal_reasons", "require_supported", "validate_config", "can_run",
           "expand_sixth", "summarize", "run_one"]
