"""Choose a checked milling path by time and surface continuity.

This module does not generate or certify paths. Callers must supply candidates
whose accepted status reflects the same safe-tip and material checks.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
import math


_PREFERENCE = {
    "Helical bore": 0,
    "Circular": 1,
    "Spiral": 2,
    "Contour": 3,
    "Slot": 4,
    "Linear clearing": 5,
}
_ROUND_FINISH_LINEAR_REASON = "Linear passes are ineligible for finishing a round wall or bore."


def select_strategy(
    candidates: Sequence[Mapping], *, finishing_round_wall: bool = False,
    finishing_bore: bool = False,
) -> dict:
    """Return ``{'chosen': record, 'candidates': records}``.

    The fastest accepted time defines the 3% window. Within that window,
    smoother strategies take precedence in the order above. Each public record
    preserves the candidate's strategy, axis, minutes, accepted flag and reason;
    invalid times and forbidden finishing lines are marked rejected. Ties are
    deterministic: shorter time, then original input order.
    """
    public: list[dict] = []
    for candidate in candidates:
        if not isinstance(candidate, Mapping):
            raise TypeError("Each strategy candidate must be a mapping")
        record = {key: candidate.get(key) for key in ("strategy", "axis", "minutes", "accepted", "reason")}
        strategy = record.get("strategy")
        axis = record.get("axis")
        minutes = record.get("minutes")
        accepted = record.get("accepted") is True
        reason = record.get("reason")
        valid_time = (not isinstance(minutes, bool) and isinstance(minutes, (int, float))
                      and math.isfinite(minutes) and minutes >= 0)
        if not valid_time:
            minutes = None
        if not isinstance(strategy, str) or strategy not in _PREFERENCE:
            accepted = False
            reason = "Unknown strategy."
        elif axis is not None and axis not in ("X", "Y"):
            accepted = False
            reason = "Invalid strategy axis."
        elif not valid_time:
            accepted = False
            reason = "Strategy time must be finite and nonnegative."
        elif strategy == "Linear clearing" and (finishing_round_wall or finishing_bore):
            accepted = False
            reason = _ROUND_FINISH_LINEAR_REASON
        elif not accepted and not reason:
            reason = "Path did not pass material and safe-tip checks."
        record.update({"strategy": strategy, "axis": axis, "minutes": minutes,
                       "accepted": accepted, "reason": None if accepted else str(reason)})
        public.append(record)
    admitted = [(index, row) for index, row in enumerate(public) if row["accepted"]]
    if not admitted:
        raise ValueError("No accepted milling strategy candidate")
    fastest = min(float(row["minutes"]) for _, row in admitted)
    limit = fastest * 1.03
    within = ((index, row) for index, row in admitted if float(row["minutes"]) <= limit)
    chosen_index, chosen = min(within, key=lambda item: (
        _PREFERENCE[item[1]["strategy"]], float(item[1]["minutes"]), item[0]))
    return {"chosen": dict(chosen), "chosen_index": chosen_index, "candidates": public}
