"""'Save as Compare point' files the result of the run, not a mixture with whatever is loaded now.

The button built the row from the machine loaded at the moment of the click (its geometry and materials under the winner's values) and from
the tabs' present mesh and temperatures.  With another machine loaded in between, the row had the metrics of one motor and the
cross-section and materials of another, under one geometry signature.
"""
from __future__ import annotations

import copy

import pytest
from fastapi import HTTPException

from motor_ai_sim.routes import optimization as O


@pytest.fixture
def finished(monkeypatch):
    """A finished, certified one-click run of the loaded machine; ``filed`` receives what the button files."""
    plan = O._auto_assemble(5.0, 60, "cmaes")
    names = sorted(v["name"] for v in plan["variables"])
    ev = dict(plan["eval"], steps_per_period=60, mesh_size_mm=2.75, coil_temp_c=133.0)
    state = {"running": False, "machine_fp_excl": names, "machine_fp": O._config_fingerprint(tuple(names)),
             "eval_params": {k: ev[k] for k in ("steps_per_period", "mesh_size_mm", "min_size_mm", "coil_temp_c", "n_sectors",
                                                "end_winding_factor")},
             "auto": {"max_ripple_pct": 5.0, "budget_evals": 60, "mode": "cmaes",
                      "operating_point": dict(plan["operating_point"], current_a=77.0)},
             "result": {"auto": True, "final_validation": {"status": "certified"}, "best": {"overrides": {}, "metrics": {}}}}
    monkeypatch.setattr(O, "_descent_state", state)
    filed = []
    monkeypatch.setattr(O, "_auto_compare_point",
                        lambda bucket, name, plan, result: filed.append((name, plan, result)) or {"id": "1", "name": name})
    return state, filed


def test_the_row_carries_the_settings_the_run_was_solved_with(finished):
    _state, filed = finished
    assert O.auto_save_compare_point(O.AutoPointRequest(name="a"), None)["saved"] is True
    _name, plan, _result = filed[0]
    assert (plan["eval"]["steps_per_period"], plan["eval"]["mesh_size_mm"], plan["eval"]["coil_temp_c"]) == (60, 2.75, 133.0)
    assert plan["operating_point"]["current_a"] == 77.0


def test_a_result_is_not_filed_over_another_machine(finished, monkeypatch):
    state, filed = finished
    other = copy.deepcopy(dict(O.get_config()))
    fixed = next(k for k in ("stator_diameter", "motor_length", "num_wires_per_slot") if k not in state["machine_fp_excl"])
    other["geometry"][fixed] = other["geometry"][fixed] + 2
    monkeypatch.setattr(O, "get_config", lambda *a, **k: other)
    monkeypatch.setattr("motor_ai_sim.config.get_config", lambda *a, **k: other)
    with pytest.raises(HTTPException) as refused:
        O.auto_save_compare_point(O.AutoPointRequest(name="a"), None)
    assert refused.value.status_code == 409 and "not the one this optimization ran on" in refused.value.detail
    assert filed == []


def test_the_applied_winner_is_still_the_machine_of_the_run(finished, monkeypatch):
    """Applying the result changes only the searched values: the button works after Apply as well."""
    state, filed = finished
    applied = copy.deepcopy(dict(O.get_config()))
    nm = next(n for n in state["machine_fp_excl"] if isinstance(applied["geometry"].get(n), float))
    applied["geometry"][nm] = applied["geometry"][nm] * 1.01
    monkeypatch.setattr(O, "get_config", lambda *a, **k: applied)
    monkeypatch.setattr("motor_ai_sim.config.get_config", lambda *a, **k: applied)
    O.auto_save_compare_point(O.AutoPointRequest(name="a"), None)
    assert len(filed) == 1
