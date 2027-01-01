"""Focused production strategy-choice tests."""
import math
import json

import pytest

from motor_ai_sim.machining.process.strategy_selection import select_strategy


def candidate(name, minutes, *, axis=None, accepted=True, reason=None):
    return {"strategy": name, "minutes": minutes, "axis": axis,
            "accepted": accepted, "reason": reason}


def test_fastest_wins_outside_three_percent_window():
    selected = select_strategy([candidate("Linear clearing", 10, axis="Y"),
                                candidate("Circular", 10.301)])
    assert selected["chosen"]["strategy"] == "Linear clearing"
    assert selected["chosen"]["axis"] == "Y"
    assert selected["chosen_index"] == 0


def test_three_percent_window_prefers_smoother_and_retains_axis():
    selected = select_strategy([candidate("Linear clearing", 10, axis="X"),
                                candidate("Linear clearing", 10.1, axis="Y"),
                                candidate("Circular", 10.3)])
    assert selected["chosen"]["strategy"] == "Circular"
    assert [row["axis"] for row in selected["candidates"]] == ["X", "Y", None]
    assert all(row["accepted"] for row in selected["candidates"])


def test_smooth_tier_order_and_deterministic_equal_times():
    selected = select_strategy([candidate("Contour", 10), candidate("Spiral", 10.2),
                                candidate("Helical bore", 10.3), candidate("Circular", 10.1)])
    assert selected["chosen"]["strategy"] == "Helical bore"
    equal = select_strategy([candidate("Linear clearing", 5, axis="Y"),
                             candidate("Linear clearing", 5, axis="X")])
    assert equal["chosen"]["axis"] == "Y"
    assert equal["chosen_index"] == 0


@pytest.mark.parametrize("round_wall,bore", [(True, False), (False, True)])
def test_round_finishing_excludes_linear_even_when_caller_marks_accepted(round_wall, bore):
    selected = select_strategy([candidate("Linear clearing", 1, axis="X"),
                                candidate("Circular", 2)],
                               finishing_round_wall=round_wall, finishing_bore=bore)
    assert selected["chosen"]["strategy"] == "Circular"
    assert selected["candidates"][0]["accepted"] is False
    assert "ineligible" in selected["candidates"][0]["reason"]


def test_invalid_or_failed_candidates_retained_with_reasons():
    entries = [candidate("Spiral", math.nan), candidate("Circular", -1),
               candidate("Contour", math.inf), candidate("Slot", 1, axis="Z"),
               candidate("Linear clearing", 2, accepted=False, reason="Missing cells"),
               candidate("Circular", 4)]
    selected = select_strategy(entries)
    assert selected["chosen"]["minutes"] == 4
    assert [row["accepted"] for row in selected["candidates"]] == [False] * 5 + [True]
    assert selected["candidates"][4]["reason"] == "Missing cells"
    assert selected["candidates"][0]["minutes"] is None
    assert selected["candidates"][1]["minutes"] is None
    json.dumps(selected, allow_nan=False)


def test_none_accepted_is_explicit_failure():
    with pytest.raises(ValueError, match="No accepted"):
        select_strategy([candidate("Circular", 1, accepted=False)])


def test_boundary_zero_and_rejected_fastest_do_not_skew_window():
    exact = select_strategy([candidate("Linear clearing", 100),
                             candidate("Contour", 103)])
    assert exact["chosen"]["strategy"] == "Contour"
    zero = select_strategy([candidate("Circular", 0), candidate("Spiral", 0.001),
                            candidate("Linear clearing", 0, accepted=False)])
    assert zero["chosen"]["strategy"] == "Circular"
    rejected = select_strategy([candidate("Linear clearing", 1, accepted=False),
                                candidate("Slot", 10)])
    assert rejected["chosen_index"] == 1
