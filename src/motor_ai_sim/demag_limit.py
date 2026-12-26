"""THE MAGNET'S Br LOSS AS A LIMIT (owner 2026-12-23).

A demagnetisation solve reports how much of the magnets' remanence is lost for
good, by volume (``summary.demag.loss_pct``).  Past :data:`BR_LOSS_LIMIT_PCT`
the operating point is not permitted, so the peak ("to the limit") and the
continuous (S1) searches stop at the FIRST of three: the winding, the magnet's
card temperature, this loss.

The threshold is stated here and nowhere else; it is one for every motor.

Pure arithmetic: no solver, no route.  The loss grows with current and, on a
magnet whose coercivity falls with temperature (NdFeB, SmCo), with temperature,
roughly exponentially near the knee, so both searches work on ln(loss).

A FERRITE IS THE OTHER WAY ROUND: its coercivity grows with temperature, so the
worst state is the coldest start and a hot point says nothing about it.  The
search for a temperature is not made for such a card; its verdict carries
``cold_start``, the loss of the same current at the start temperature the
request names.  None is assumed: without one the verdict says "not judged".
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Optional, Sequence, Tuple

import numpy as np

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


def knee_point(bh_curve: Any, lost_pct: float = BR_LOSS_LIMIT_PCT) -> Optional[Tuple[float, float]]:
    """THE KNEE EVERY READER IS SHOWN: ``(H [A/m], B [T])`` of the point of a card's demagnetisation curve from which
    ``lost_pct`` of the remanence does not come back, or ``None`` without a usable curve.

    From a point (H, B) of the curve the magnet returns along the recoil line to B - slope * H at H = 0; the knee is where
    that is (1 - lost) * Br.  The slope is the curve's own over its reversible branch, as in ``simulation.demag``.

    IT IS NOT THE FIELD THE SOLVER READS (``MagnetMaterial.h_knee``, the second point of the curve): on most cards that one
    is the intrinsic coercivity, where the magnet is gone, so a margin counted from it came out too good.  The solver uses
    it only to find the reversible branch and works on the whole curve; nothing that is calculated reads this function.

    A curve that never loses that much (two points, a straight line) answers with its last point."""
    try:
        pts = [(float(p[0]), float(p[1])) for p in (bh_curve or ())]
    except (TypeError, ValueError, IndexError):
        return None
    if len(pts) < 2 or not all(math.isfinite(v) for p in pts for v in p):
        return None
    read = pts[1][0] if pts[0][1] <= 0 else pts[0][0]
    h, b = np.array(sorted(pts)).T
    if b[-1] <= 0.0 or h[-1] <= h[0]:
        return None
    line = h >= 0.6 * read
    if int(line.sum()) >= 3:
        slope = float(np.polyfit(h[line], b[line], 1)[0])
    else:
        slope = float((b[-1] - b[-2]) / max(h[-1] - h[-2], 1e-9))
    back = (b - slope * h) / b[-1]
    kept = 1.0 - float(lost_pct) / 100.0
    for i in range(h.size - 2, -1, -1):
        if back[i] < kept:
            part = (back[i + 1] - kept) / (back[i + 1] - back[i])
            return float(h[i + 1] + part * (h[i] - h[i + 1])), float(b[i + 1] + part * (b[i] - b[i + 1]))
    return float(h[0]), float(b[0])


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


def weakest_cold(summary: Optional[Mapping[str, Any]]) -> bool:
    """The run's magnet loses more Br the COLDER it is (ferrite)."""
    return (summary or {}).get("magnet_weakest_cold") is True


def verdict(summary: Optional[Mapping[str, Any]],
            cold_start: Optional[Mapping[str, Any]] = None) -> Optional[dict]:
    """``{loss_pct, limit_pct, over, start}`` of a solved run, or ``None``;
    ``magnet_temp_c`` is the magnet temperature the loss was solved at.

    A magnet weakest cold also gets ``cold_start``: the judged one handed in
    (:func:`cold_verdict`), else ``{"judged": False}``.  ``over`` is then True
    when either of the two is."""
    loss = loss_pct(summary)
    if loss is None:
        return None
    out = {"loss_pct": round(loss, 3), "limit_pct": BR_LOSS_LIMIT_PCT,
           "over": over(loss),
           "start": (summary or {}).get("demag_start") or "undamaged"}
    t = _num((summary or {}).get("magnet_temp_used_c"))
    if t is not None:
        out["magnet_temp_c"] = t
    if weakest_cold(summary):
        out["cold_start"] = dict(cold_start or {"judged": False})
        out["over"] = out["over"] or out["cold_start"].get("over") is True
    return out


def cold_verdict(loss: Optional[float], *, temp_c: float,
                 current_a: Optional[float]) -> dict:
    """The loss of one pass with the magnets at the start temperature."""
    if loss is None:
        return {"judged": False, "magnet_temp_c": float(temp_c)}
    return {"judged": True, "magnet_temp_c": float(temp_c),
            "loss_pct": round(float(loss), 3), "over": over(loss),
            "I_phase_rms_A": current_a}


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
