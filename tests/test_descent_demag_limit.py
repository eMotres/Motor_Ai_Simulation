"""The opt-in demagnetisation limit of the Descent (TASK_descent_demag_limit.md, owner 2026-12-05, ferrite traction project): demag_max_pct is a HARD limit on the share of the
magnet area whose Br factor fell below 0.99 at the eval's magnet temperature; reported per eval; refused without demag ON.  A request without the field is the run it always was."""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from motor_ai_sim.routes import optimization as O


def _m(**kw):
    m = {"efficiency": 0.97, "torque_per_mass_Nm_kg": 4.0, "T_ripple_pct": 5.0, "T_avg_Nm": 41.0,
         "J_coil_A_per_mm2": 11.0, "V_line_peak_V": 500.0, "V_peak": 290.0, "THD_LL_pct": 8.0}
    m.update(kw)
    return m


def _req(**kw):
    body = {"variables": [{"name": "tooth_width", "min": 0.0, "max": 0.0}],
            "operating_point": {"current_a": 10.0, "gamma_deg": 5.0, "rpm": 3000.0},
            "max_iters": 2, "gap_layers": 1, "run_id": "demag-limit-test"}
    body.update(kw)
    return O.DescentRequest(**body)


@pytest.fixture(autouse=True)
def _clean():
    saved = (dict(O._RUN_LIMITS), dict(O._COG_LIMIT), dict(O._MECH_LIMIT), dict(O._DEMAG_LIMIT))
    O._reset_run_limits()
    yield
    O._RUN_LIMITS.update(saved[0]); O._COG_LIMIT.update(saved[1]); O._MECH_LIMIT.update(saved[2]); O._DEMAG_LIMIT.update(saved[3])


def test_a_request_without_the_field_plans_and_costs_as_before():
    req = _req()
    assert req.demag_max_pct == 0.0
    plan = O.prepare_descent(req)
    assert "demag_limit" not in plan and "demag_limit" not in plan["response"] and "demag_limit" not in plan["init_state"]
    O.begin_descent_state(plan)
    assert O._DEMAG_LIMIT["max_pct"] == 0.0 and O._reports_demag(False) is False and O._reports_demag(True) is True
    assert O._limit_violation(_m(demag_share_pct=90.0)) == O._limit_violation(_m()) == 0.0          # a share on the metrics changes nothing while the limit is off


def test_the_limit_needs_demag_on_and_the_plan_carries_it(monkeypatch):
    monkeypatch.setattr(O, "_effective_demag", lambda demag=None: False)
    with pytest.raises(HTTPException) as e:
        O.prepare_descent(_req(demag_max_pct=5.0))
    assert e.value.status_code == 422 and "demag_max_pct" in str(e.value.detail)
    monkeypatch.setattr(O, "_effective_demag", lambda demag=None: True)
    plan = O.prepare_descent(_req(demag_max_pct=5.0))
    assert plan["demag_limit"] == {"max_pct": 5.0} and plan["response"]["demag_limit"] == plan["init_state"]["demag_limit"] == plan["demag_limit"]
    O.begin_descent_state(plan)
    assert O._DEMAG_LIMIT["max_pct"] == 5.0 and O._reports_demag(False) is True                    # every eval of the run reports its demag numbers
    O.begin_descent_state(O.prepare_descent(_req()))                                                 # the next run does not inherit it
    assert O._DEMAG_LIMIT["max_pct"] == 0.0 and O._reports_demag(False) is False


def test_a_design_above_the_limit_is_infeasible_a_missing_share_is_never_assumed_met(monkeypatch):
    monkeypatch.setattr(O, "_effective_demag", lambda demag=None: True)
    O.begin_descent_state(O.prepare_descent(_req(demag_max_pct=10.0)))
    assert O._limit_violation(_m(demag_share_pct=4.0)) == 0.0
    assert O._limit_violation(_m(demag_share_pct=10.0)) == 0.0
    assert O._limit_violation(_m(demag_share_pct=15.0)) == pytest.approx(0.5)                       # the relative overshoot, like j_max / v_ll
    assert O._limit_violation(_m()) == 1.0 and O._limit_violation(_m(demag_share_pct=None)) == 1.0


def test_the_share_is_reported_in_every_eval_row_of_a_limit_run_and_only_there():
    assert O._msum(_m(demag_share_pct=3.25))["demag_share_pct"] == 3.25
    assert "demag_share_pct" not in O._msum(_m())                                                    # a run without the limit: the row is what it always was
