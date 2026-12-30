"""Common operating-angle and voltage-limit helpers.

The caller supplies the MTPA angle and the voltage evaluator.  The evaluator
is deliberately opaque so this module remains independent of the motor model.
"""
from __future__ import annotations

from typing import Callable, Optional, Tuple

Reason = str


def operating_angle(angle: Callable[[float], float],
                    voltage: Callable[[float, float, float], float],
                    v_limit: float, current: float, rpm: float
                    ) -> Tuple[Optional[float], Reason]:
    """Return the best-current angle when it fits, otherwise no point."""
    g = float(angle(float(current)))
    if voltage(float(current), g, float(rpm)) <= float(v_limit):
        return g, "best_angle"
    return None, "voltage"


def max_speed(angle: Callable[[float], float],
              voltage: Callable[[float, float, float], float],
              v_limit: float, current: float, rpm_max: float = 2.0e5,
              iterations: int = 60) -> Optional[float]:
    """Highest speed at which ``current`` fits at its best angle."""
    def fits(rpm: float) -> bool:
        g = float(angle(float(current)))
        return voltage(float(current), g, float(rpm)) <= float(v_limit)
    if fits(rpm_max):
        return float(rpm_max)
    samples = 128
    lo = next((float(rpm_max) * j / samples
               for j in range(samples - 1, -1, -1)
               if fits(float(rpm_max) * j / samples)), None)
    if lo is None:
        return None
    hi = lo + float(rpm_max) / samples
    for _ in range(iterations):
        mid = (lo + hi) / 2.0
        if fits(mid):
            lo = mid
        else:
            hi = mid
    return lo


def max_current(angle: Callable[[float], float],
                voltage: Callable[[float, float, float], float],
                v_limit: float, rpm: float, current_max: float,
                iterations: int = 60) -> Optional[float]:
    """Largest sampled feasible-current interval's upper voltage boundary.

    Best-angle voltage need not be monotone in current.  Sample the full
    interval to locate the highest feasible bracket before bisection.
    """
    def fits(current: float) -> bool:
        g = float(angle(float(current)))
        return voltage(float(current), g, float(rpm)) <= float(v_limit)
    if fits(current_max):
        return float(current_max)
    samples = 128
    lo = next((float(current_max) * j / samples
               for j in range(samples - 1, -1, -1)
               if fits(float(current_max) * j / samples)), None)
    if lo is None:
        return None
    hi = lo + float(current_max) / samples
    for _ in range(iterations):
        mid = (lo + hi) / 2.0
        if fits(mid):
            lo = mid
        else:
            hi = mid
    return lo
