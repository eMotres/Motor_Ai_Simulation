"""Real field-solver integration for named external heat destinations."""
from __future__ import annotations

import json

import pytest
from fastapi import HTTPException

from tests.test_thermal_added_heat_zero_regression import _FAST, _real_em_map
from tests.test_thermal_routes import GEO_30MM


_HEAT_CASES = {
    "housing": (
        "housing",
        [{"name": "housing integration heater", "W": 20.0,
          "into": "housing"}],
    ),
    "shaft": (
        "shaft",
        [{"name": "shaft integration heater", "W": 20.0,
          "into": "shaft"}],
    ),
    "both": (
        "both",
        [{"name": "housing integration heater", "W": 20.0,
          "into": "housing"},
         {"name": "shaft integration heater", "W": 20.0,
          "into": "shaft"}],
    ),
}

# The report stores closure to 0.0001 W and motor/system totals to 0.01 W.
# 0.02 W allows both independently rounded values to agree without hiding a
# meaningful heat-balance error.
_BUDGET_ROUNDING_TOL_W = 0.02


@pytest.mark.parametrize("case", ["housing", "shaft", "both"])
def test_real_field_added_heat_closes_and_keeps_motor_losses_separate(
        case, _real_em_map):
    from motor_ai_sim.routes import thermal as th

    heat_path, sources = _HEAT_CASES[case]
    solve_kw = {
        **_FAST,
        "geo": json.dumps(GEO_30MM),
        "cooling_mode": "robotics",
        "frame": "housed",
        "heat_path": heat_path,
        "bearing_node": "off",
        "end_faces": "still",
        "ambient_temp": 40.0,
        "bore_mode": "none",
    }

    # Clear before each field calculation so neither active source physics nor
    # its result can be satisfied by a previous field-cache entry.
    th._FIELD_CACHE.clear()
    base = th.solve_thermal_field(**solve_kw)
    th._FIELD_CACHE.clear()
    heated = th.solve_thermal_field(**solve_kw, added_heat=sources)

    base_budget = base["cooling"]["heat_budget"]
    budget = heated["cooling"]["heat_budget"]
    external_total = sum(float(row["W"]) for row in sources)
    assert budget["losses_total_W"] == base_budget["losses_total_W"]
    assert budget["added_heat_W"] == pytest.approx(external_total, abs=1e-6)
    assert heated["added_heat"] == sources
    assert budget["added_heat_sources"] == [
        {"name": row["name"], "added_heat_W": row["W"], "into": row["into"]}
        for row in sources
    ]
    displayed_closure = (budget["losses_total_W"] + budget["added_heat_W"]
                         - budget["heat_to_surroundings_W"])
    assert displayed_closure == pytest.approx(
        budget["closure_error_W"], abs=_BUDGET_ROUNDING_TOL_W)
    assert budget["closure_error_W"] == pytest.approx(
        0.0, abs=_BUDGET_ROUNDING_TOL_W)
    assert heated["cooling"]["end_faces"]["mode"] == "still"

    if case in ("housing", "both"):
        assert heated["cooling"]["heat_path"]["t_body_c"] > (
            base["cooling"]["heat_path"]["t_body_c"] + 0.1)
    if case == "shaft":
        base_components = base["components"]
        hot_components = heated["components"]
        winding_rise = (hot_components["winding"]["avg"]
                        - base_components["winding"]["avg"])
        for node in ("rotor", "magnet"):
            assert hot_components[node] is not None
            assert (hot_components[node]["avg"] - base_components[node]["avg"]
                    > winding_rise + 0.1)


@pytest.mark.parametrize("into", ["bearing_cover_front", "bearing_cover_rear"])
def test_real_field_cover_heat_without_bearing_nodes_refuses_with_source_name(
        into, _real_em_map):
    from motor_ai_sim.routes import thermal as th

    th._FIELD_CACHE.clear()
    solve_kw = {
        **_FAST,
        "geo": json.dumps(GEO_30MM),
        "cooling_mode": "robotics",
        "frame": "housed",
        "heat_path": "none",
        "bearing_node": "off",
        "end_faces": "still",
        "ambient_temp": 40.0,
        "bore_mode": "none",
        "added_heat": [{"name": "named cover integration source", "W": 5.0,
                        "into": into}],
    }
    with pytest.raises(HTTPException) as error:
        th.solve_thermal_field(**solve_kw)
    details = error.value.detail
    assert "named cover integration source" in str(details)
    assert "high side" in str(details).lower()
    assert into.replace("_", " ") in str(details)
