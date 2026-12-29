"""Focused server tests for the prepared 3-D field retry."""

import pytest

from motor_ai_sim.field3d.coupled import Prepared3DSource
from motor_ai_sim.field3d.coupled_thermal import CoupledSourceError
from motor_ai_sim.routes import coupled as cp


class Operation:
    def __init__(self):
        self.releases = 0

    def release(self):
        self.releases += 1


class Session:
    def __init__(self, flags):
        self.flags = list(flags)
        self.calls = []
        self.machine = type("Machine", (), {"w": Operation()})()

    def solve_pass(self, *, body, coil_temp_c, magnet_temp_c, n_angles):
        self.calls.append((body["I_phase_rms"], coil_temp_c,
                           magnet_temp_c, n_angles,
                           self.machine.w.releases))
        flag = self.flags.pop(0)
        if isinstance(flag, Exception):
            raise flag
        return {"summary": {"nonlinear_converged": flag,
                            "worst_misfit": 0.02 if not flag else 0.001,
                            "newton_steps": 9},
                "losses_W": {}, "thermal_projection": {}}


def _source(monkeypatch, flags, *, final=False, count=0):
    session = Session(flags)
    source = Prepared3DSource(session, lambda: False)
    source.final_angles = final
    budget = {"count": count, "final": final,
              "limits": {"winding": 80.0, "magnet": 90.0}}
    token = cp._SOURCE_CONT_EM_BUDGET.set(budget)
    monkeypatch.setattr("motor_ai_sim.field3d.coupled.loss_ledger",
                        lambda losses: {"copper_dc_slot": 1.0})
    monkeypatch.setattr("motor_ai_sim.field3d.coupled.thermal_projection",
                        lambda projection, losses: {"ok": True})
    return source, session, budget, token


def _solve(source):
    return source.solve_em(body={"I_phase_rms": 200.0},
                           coil_temp_c=74.5, magnet_temp_c=84.5)


@pytest.mark.parametrize("final,count,angles", [(False, 1, 48), (True, 7, 96)])
def test_one_cold_retry_counts_real_attempt_and_keeps_good_pass(
        monkeypatch, final, count, angles):
    source, session, budget, token = _source(
        monkeypatch, [False, True], final=final, count=count)
    try:
        em = _solve(source)
    finally:
        cp._SOURCE_CONT_EM_BUDGET.reset(token)
    assert budget["count"] == count + 1
    assert session.machine.w.releases == 1
    assert [row[3] for row in session.calls] == [angles, angles]
    assert source.pass_count == 2
    assert [row["status"] for row in source.pass_log] == [
        "nonlinear_unverified", "converged"]
    assert source.latest_em is em
    assert source.latest_em["n_angles"] == angles
    assert not source.balances


def test_second_unverified_pass_stops_after_two_attempts(monkeypatch, caplog):
    source, session, budget, token = _source(monkeypatch, [False, False])
    try:
        with pytest.raises(CoupledSourceError, match="did not converge"):
            _solve(source)
    finally:
        cp._SOURCE_CONT_EM_BUDGET.reset(token)
    assert len(session.calls) == source.pass_count == 2
    assert budget["count"] == 1
    assert source.latest_em == {}
    assert "worst_misfit" in caplog.text


def test_budget_blocks_retry_before_reset(monkeypatch):
    source, session, budget, token = _source(monkeypatch, [False], count=7)
    try:
        with pytest.raises(cp._SourceRecoveryRefusal) as exc:
            _solve(source)
    finally:
        cp._SOURCE_CONT_EM_BUDGET.reset(token)
    assert exc.value.detail["error_code"] == "coupled_source_em_budget"
    assert budget["count"] == 7
    assert session.machine.w.releases == 0
    assert source.pass_count == 1


def test_other_solver_error_does_not_retry(monkeypatch):
    source, session, _, token = _source(monkeypatch, [RuntimeError("Newton failed")])
    try:
        with pytest.raises(RuntimeError, match="Newton failed"):
            _solve(source)
    finally:
        cp._SOURCE_CONT_EM_BUDGET.reset(token)
    assert len(session.calls) == 1
    assert session.machine.w.releases == 0


def test_steady_unverified_pass_does_not_retry(monkeypatch):
    source, session, _, token = _source(monkeypatch, [False])
    cp._SOURCE_CONT_EM_BUDGET.reset(token)
    with pytest.raises(CoupledSourceError, match="did not converge"):
        _solve(source)
    assert len(session.calls) == 1
    assert session.machine.w.releases == 0


def test_missing_cold_reset_capability_preserves_refusal(monkeypatch):
    source, session, budget, token = _source(monkeypatch, [False])
    session.machine.w.release = None
    try:
        with pytest.raises(CoupledSourceError, match="did not converge"):
            _solve(source)
    finally:
        cp._SOURCE_CONT_EM_BUDGET.reset(token)
    assert len(session.calls) == 1
    assert budget["count"] == 0


def test_cancellation_after_bad_pass_prevents_retry(monkeypatch):
    source, session, budget, token = _source(monkeypatch, [False])
    checks = iter((False, False, True))
    source.cancelled = lambda: next(checks)
    try:
        with pytest.raises(cp._LoopCancelled):
            _solve(source)
    finally:
        cp._SOURCE_CONT_EM_BUDGET.reset(token)
    assert len(session.calls) == 1
    assert session.machine.w.releases == 0
    assert budget["count"] == 0


def test_only_one_cold_retry_across_whole_source(monkeypatch):
    source, session, budget, token = _source(monkeypatch, [False, True, False])
    try:
        _solve(source)
        with pytest.raises(CoupledSourceError, match="did not converge"):
            _solve(source)
    finally:
        cp._SOURCE_CONT_EM_BUDGET.reset(token)
    assert len(session.calls) == 3
    assert session.machine.w.releases == 1
    assert budget["count"] == 1
    assert source.pass_count == 3


def test_malformed_summary_does_not_retry(monkeypatch):
    source, session, budget, token = _source(monkeypatch, [])
    session.solve_pass = lambda **kw: {"losses_W": {}}
    try:
        with pytest.raises(CoupledSourceError, match="no EM summary"):
            _solve(source)
    finally:
        cp._SOURCE_CONT_EM_BUDGET.reset(token)
    assert session.machine.w.releases == 0
    assert budget["count"] == 0
    assert source.pass_count == 1


def test_converged_first_pass_keeps_warm_field(monkeypatch):
    source, session, budget, token = _source(monkeypatch, [True])
    try:
        em = _solve(source)
    finally:
        cp._SOURCE_CONT_EM_BUDGET.reset(token)
    assert em is source.latest_em
    assert source.pass_count == 1
    assert source.pass_log[0]["status"] == "converged"
    assert session.machine.w.releases == budget["count"] == 0


def test_cancellation_during_reset_prevents_second_solve(monkeypatch):
    source, session, budget, token = _source(monkeypatch, [False])
    stop = {"now": False}
    source.cancelled = lambda: stop["now"]
    session.machine.w.release = lambda: stop.__setitem__("now", True)
    try:
        with pytest.raises(cp._LoopCancelled):
            _solve(source)
    finally:
        cp._SOURCE_CONT_EM_BUDGET.reset(token)
    assert len(session.calls) == 1
    assert source.pass_count == 1
    assert budget["count"] == 1
