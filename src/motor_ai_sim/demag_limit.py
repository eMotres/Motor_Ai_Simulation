"""THE MAGNET'S Br LOSS AS A LIMIT (owner 2026-12-23).

A demagnetisation solve reports how much of the magnets' remanence is lost for
good, by volume (``summary.demag.loss_pct``).  Past :data:`BR_LOSS_LIMIT_PCT`
the operating point is not permitted, so the peak ("to the limit") and the
continuous (S1) searches stop at the FIRST of three: the winding, the magnet's
card temperature, this loss.

The threshold is stated here and nowhere else; it is one for every motor.

Pure arithmetic: no solver, no route.  The loss only grows with temperature and
with current and it grows roughly exponentially near the knee, so both searches
work on ln(loss).
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Optional, Sequence, Tuple

#: The largest Br loss by volume an operating point may have [%].
BR_LOSS_LIMIT_PCT = 2.0

#: The name the limit has among the judged parts (``limiting_part``).
PART = "magnet_br"

#: A solved loss this close under the limit is AT the limit.
CLOSE_FRACTION = 0.85
#: What a search aims at: under the limit, inside the window above.
AIM_FRACTION = 0.93

#: Electromagnetic passes the search for the temperature may spend.
TEMP_MAX_PROBES = 2
#: …and the extra S1 verification passes the search for the current may.
CURRENT_MAX_EXTRA = 4

#: The first guess of d ln(loss) / dT [1/K], before two solved points give the
#: machine's own (NdFeB near its knee: 1.1 % at 169 °C, 4.5 % at 180 °C).
_SLOPE_PER_K = 0.12
_TINY = 1e-3


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def loss_pct(summary: Optional[Mapping[str, Any]]) -> Optional[float]:
    """The Br loss of a solved run [%], ``None`` when the run judged none."""
    d = (summary or {}).get("demag")
    return _num(d.get("loss_pct")) if isinstance(d, Mapping) else None


def over(loss: Optional[float]) -> bool:
    return loss is not None and float(loss) > BR_LOSS_LIMIT_PCT


def close(loss: Optional[float]) -> bool:
    """At the limit: not over it and not far under."""
    return (loss is not None and not over(loss)
            and float(loss) >= CLOSE_FRACTION * BR_LOSS_LIMIT_PCT)


def verdict(summary: Optional[Mapping[str, Any]]) -> Optional[dict]:
    """``{loss_pct, limit_pct, over, start}`` of a solved run, or ``None``."""
    loss = loss_pct(summary)
    if loss is None:
        return None
    return {"loss_pct": round(loss, 3), "limit_pct": BR_LOSS_LIMIT_PCT,
            "over": over(loss),
            "start": (summary or {}).get("demag_start") or "undamaged"}


def words() -> str:
    return "%g %%" % BR_LOSS_LIMIT_PCT


def part_words(part: Any) -> str:
    """The limiting part as a reader names it; every other part unchanged."""
    return "magnet Br loss %s" % words() if part == PART else str(part or "")


def _ln(loss: float) -> float:
    return math.log(max(float(loss), _TINY))


_AIM = math.log(AIM_FRACTION * BR_LOSS_LIMIT_PCT)


def _split(trials: Sequence[Tuple[float, float]]):
    """The solved points around the limit: the highest one under it and the
    lowest one over it."""
    under = [t for t in trials if not over(t[1])]
    past = [t for t in trials if over(t[1])]
    return (max(under) if under else None), (min(past) if past else None)


def _between(lo: Tuple[float, float], hi: Tuple[float, float]) -> float:
    """Where ln(loss) crosses the aim between two solved points, kept off
    both ends."""
    a, b = _ln(lo[1]), _ln(hi[1])
    f = (_AIM - a) / (b - a) if b > a else 0.5
    return lo[0] + min(max(f, 0.1), 0.9) * (hi[0] - lo[0])


def next_temperature(trials: Sequence[Tuple[float, float]], *,
                     floor_c: float) -> Optional[float]:
    """The next magnet temperature to solve at, from ``[(T, loss), …]``.
    ``None`` = there is nothing more to find."""
    lo, hi = _split(trials)
    if hi is None:
        return None
    if lo is not None:
        if close(lo[1]) or hi[0] - lo[0] < 1.0:
            return None
        return _between(lo, hi)
    if hi[0] <= floor_c + 1e-6:
        return None
    slope = _SLOPE_PER_K
    past = sorted(trials)
    if len(past) >= 2:
        (t1, l1), (t2, l2) = past[0], past[1]
        s = (_ln(l2) - _ln(l1)) / max(t2 - t1, 1e-6)
        if s > 0.01:
            slope = s
    drop = (_ln(hi[1]) - _AIM) / slope
    return max(hi[0] - min(max(drop, 1.0), 40.0), floor_c)


def limit_temperature(trials: Sequence[Tuple[float, float]], *,
                      floor_c: float) -> Tuple[float, bool]:
    """``(the magnet temperature the limit is reached at, solved)`` —
    ``solved`` False when it is interpolated between solved points."""
    lo, hi = _split(trials)
    if hi is None:
        raise ValueError("no solved point is over the limit")
    if lo is None:
        if hi[0] <= floor_c + 1e-6:
            return float(floor_c), True
        return float(next_temperature(trials, floor_c=floor_c)), False
    if close(lo[1]) or hi[0] - lo[0] < 1.0:
        return float(lo[0]), True
    return _between(lo, hi), False


def next_current(trials: Sequence[Tuple[float, float]], *,
                 magnet_rise_k: float) -> float:
    """The next current to verify, from ``[(I, loss), …]`` in the order solved.

    One point: the magnet's rise over the coolant goes with I², so
    d ln(loss) / d ln(I) is about ``2 · slope · rise``, plus the winding's own
    field.  Two points on both sides: between them."""
    lo, hi = _split(trials)
    if lo is not None and hi is not None:
        return _between(lo, hi)
    i, loss = hi if hi is not None else lo
    n = 2.0 * _SLOPE_PER_K * max(float(magnet_rise_k), 0.0) + 3.0
    pts = sorted(trials)
    if len(pts) >= 2 and pts[-1][0] > pts[0][0] * 1.001:
        s = ((_ln(pts[-1][1]) - _ln(pts[0][1]))
             / math.log(pts[-1][0] / pts[0][0]))
        if s > 1.0:
            n = s
    k = math.exp((_AIM - _ln(loss)) / n)
    return i * min(max(k, 0.7), 1.1)
