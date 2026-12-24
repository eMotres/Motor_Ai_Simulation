"""A saved run says when it is no longer the duty's latest answer (run_currency), and nothing is claimed that is not known."""
from __future__ import annotations

import copy

import pytest

from motor_ai_sim import duty_results as dr
from motor_ai_sim import run_currency as rc

RUN = {"recorded_at": "2026-11-16T10:00:00", "summary": {"rpm": 3000.0, "gamma_deg": 0.0, "I_phase_rms_A": 60.91}, "settings": {"sim.drive": "current"}}
DUTY = {"name": "peak", "rpm": 3000.0, "gamma_deg": 0.0, "current_arms": 60.91, "runs": {"current": RUN}}
ROW = {"computed_at": "2026-12-23T12:00:00", "drive": "sine", "point": {"rpm": 3000.0, "I_phase_rms": 60.91, "gamma_deg": 0.0}}


def _sup(run=None, row=None, drive="current", duty=None):
    d = copy.deepcopy(duty or DUTY)
    d["runs"] = {drive: {**RUN, **(run or {})}}
    return rc.superseded(d, drive, {"coupled": {**ROW, **(row or {})}})


def test_a_newer_coupled_result_at_the_same_point_supersedes_the_run():
    assert _sup() == {"reason": "newer_coupled", "coupled_at": "2026-12-23T12:00:00"}


@pytest.mark.parametrize("row", [
    {"computed_at": "2026-11-16T09:00:00"},                                         # older than the run
    {"computed_at": "2026-11-16T10:00:00"},                                         # the same moment
    {"computed_at": None}, {"computed_at": "yesterday"}, {"point": None},           # unknown is not superseded
    {"point": {**ROW["point"], "rpm": 3300.0}}, {"point": {**ROW["point"], "I_phase_rms": 39.28}}, {"point": {**ROW["point"], "gamma_deg": 10.0}},
])
def test_an_older_unknown_or_other_point_says_nothing(row):
    assert _sup(row=row) is None


def test_no_ledger_row_or_no_run_says_nothing():
    assert rc.superseded(DUTY, "current", None) is None
    assert rc.superseded(DUTY, "current", {"em_run": ROW}) is None
    assert rc.superseded(DUTY, "pwm_voltage", {"coupled": ROW}) is None
    assert rc.superseded(None, "current", {"coupled": ROW}) is None


def test_the_run_that_the_row_itself_was_saved_from_is_current():
    """The solve ends, the row is filed, the run is saved a minute later - or its own solve time equals the row's."""
    assert _sup(run={"recorded_at": "2026-12-23T12:01:00"}) is None
    assert _sup(run={"recorded_at": "2026-12-23T12:01:00", "computed_at": ROW["computed_at"]}) is None


def test_the_solve_time_decides_over_the_save_time():
    """An old answer saved late is still an old answer."""
    assert _sup(run={"recorded_at": "2026-12-24T09:00:00", "computed_at": "2026-12-20T09:00:00"})["reason"] == "newer_coupled"


def test_held_torque_and_continuous_rating_match_on_the_requested_current():
    held = {"point": {**ROW["point"], "I_phase_rms": 63.0}, "hold_torque": {"I_phase_rms_A": 60.91}}
    assert _sup(row=held)["reason"] == "newer_coupled"
    assert _sup(run={"summary": {**RUN["summary"], "I_phase_rms_A": 67.17}})["reason"] == "newer_coupled"


def test_a_run_of_another_operating_point_is_marked():
    """The current of a duty is changed and saved without a run: its old numbers stand under a point they were not solved at."""
    d = copy.deepcopy(DUTY)
    d["current_arms"] = 75.0
    assert rc.superseded(d, "current", {}) == {"reason": "other_point", "current_arms": 60.91, "rpm": 3000.0, "gamma_deg": 0.0}
    for moved in ({"rpm": 3300.0}, {"gamma_deg": 10.0}):
        assert rc.superseded({**DUTY, **moved}, "current", {})["reason"] == "other_point"
    assert rc.view({**DUTY, "rpm": 3300.0}, "current", None)["superseded"]["rpm"] == 3000.0


@pytest.mark.parametrize("duty,summary", [
    ({"current_arms": 61.3}, {}), ({"rpm": 3000.9}, {}), ({"gamma_deg": 0.04}, {}),       # what the save itself accepts as this point
    ({}, {"I_phase_rms_A": 35.17, "I_terminal_rms_A": 60.91}),                            # delta: the duty states the line current
    ({"current_arms": None}, {}), ({}, {"I_phase_rms_A": None}), ({}, {"rpm": None}), ({"rpm": None, "gamma_deg": None}, {}),     # unknown
])
def test_the_same_or_an_unstated_point_is_not_marked(duty, summary):
    d = {**DUTY, **duty, "runs": {"current": {**RUN, "summary": {**RUN["summary"], **summary}}}}
    assert rc.superseded(d, "current", {}) is None


def test_an_older_pwm_run_beside_a_new_sine_run_is_marked_alone():
    d = {**DUTY, "current_arms": 75.0, "runs": {"current": {**RUN, "summary": {**RUN["summary"], "I_phase_rms_A": 75.0}}, "pwm_voltage": RUN}}
    assert rc.superseded(d, "current", {}) is None
    assert rc.superseded(d, "pwm_voltage", {})["reason"] == "other_point"


def test_each_excitation_is_judged_by_its_own_answer():
    pwm = {"drive": "pwm", "reference_sine": {**ROW, "computed_at": "2026-12-22T12:00:00"}}
    assert _sup(row=pwm, drive="pwm_voltage")["coupled_at"] == "2026-12-23T12:00:00"
    assert _sup(row=pwm, drive="current")["coupled_at"] == "2026-12-22T12:00:00"
    assert _sup(row={"drive": "pwm"}, drive="current") is None
    assert _sup(drive="pwm_voltage") is None
    assert _sup(drive="bldc_current") is None


def test_a_coupled_run_from_before_the_gap_correction_is_marked_only_when_its_solve_time_is_known():
    d = copy.deepcopy(DUTY)
    d["runs"]["current"].update(computed_at="2026-12-01T10:00:00", coupled=True)
    assert rc.superseded(d, "current", {}) == {"reason": "before_gap_fix"}
    d["runs"]["current"]["computed_at"] = "2026-12-24T10:00:00"
    assert rc.superseded(d, "current", {}) is None
    d["runs"]["current"].update(computed_at="2026-12-01T10:00:00", coupled=None)    # an electromagnetic run has no thermal answer
    assert rc.superseded(d, "current", {}) is None
    assert rc.superseded(DUTY, "current", {}) is None                               # an old record: unknown, not flagged


def test_the_stamp_takes_the_solver_of_the_same_solve_or_none(monkeypatch):
    node = {"coupled": {"computed_at": "T1", "solver": {"commit": "abc"}}, "em_run": {"computed_at": "T2", "solver": {"commit": "def"}}}
    monkeypatch.setattr(dr, "get", lambda die, cfg: {"peak": node})
    assert rc.stamp("D", "C", "peak", {"computed_at": "T1"}) == {"computed_at": "T1", "solver": {"commit": "abc"}, "coupled": True}
    assert rc.stamp("D", "C", "peak", None, {"computed_at": "T2"}) == {"computed_at": "T2", "solver": {"commit": "def"}}
    assert rc.stamp("D", "C", "peak", {"computed_at": "T3"}) == {"computed_at": "T3"}
    assert rc.stamp("D", "C", "peak", {}, None) == {}
    monkeypatch.setattr(dr, "get", lambda *a: 1 / 0)
    assert rc.stamp("D", "C", "peak", {"computed_at": "T1"}) == {"computed_at": "T1"}
