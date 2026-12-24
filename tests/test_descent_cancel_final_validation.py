"""Stop means stop: a cancelled descent / auto run starts no further final-quality solve (measured 2026-11-25: a cancelled run sat 5+
minutes in ``final_validation``, six paid 6x solves for a result nobody reads, holding the worker), and its best stays as the
PRELIMINARY one (not apply-eligible, no error)."""
from __future__ import annotations

import pytest

from motor_ai_sim.routes import optimization as O
from tests.test_points_cloud_and_scoring import _CountingBowl, offline  # noqa: F401 - the fixture


@pytest.fixture()
def state():
    keep = {k: O._descent_state.get(k) for k in ("cancel", "final_validation_status", "apply_eligible", "error", "best", "result")}
    yield O._descent_state
    for k, v in keep.items():
        O._descent_state[k] = v


def _args(evaluate):
    return dict(points=[], best_x={"tooth_width": 3.0}, best_metrics={"current_a": 10.0}, coarse_base={"current_a": 10.0},
                base_x={"tooth_width": 3.0}, base_current=10.0, bump_pct=10.0, evaluate=evaluate, score=lambda m, b: (0.0, 0.0))


def test_a_cancelled_run_starts_no_final_solve(state):
    calls = []
    state["cancel"] = True
    out = O._finalize_standard_shortlist(**_args(lambda d, c: calls.append((d, c))))
    assert calls == [] and out["status"] == "failed" and out["cancelled"] is True and out["reason"] == "run was cancelled"


def test_a_cancel_after_baseline_a_starts_no_parallel_wave(state):
    calls = []

    def evaluate(d, c):
        calls.append((d, c))
        O._descent_state["cancel"] = True                                      # the user presses Stop while baseline A is solving
        return {"ok": True, "res": {"current_a": c}, "overrides": d}
    state["cancel"] = False
    out = O._finalize_standard_shortlist(**_args(evaluate))
    assert len(calls) <= 1                                                     # baseline A at most; no B, no finalists
    assert out["status"] == "failed" and (out.get("cancelled") is True or "baseline A" in out["reason"])


def test_a_cancelled_run_keeps_its_best_as_preliminary(state):
    best = {"x": {"tooth_width": 3.0}, "metrics": {"current_a": 10.0}}
    state["cancel"] = True
    result = {"best": best}
    ok = O._publish_standard_final(result, {"status": "failed", "reason": "run was cancelled", "cancelled": True}, [])
    assert ok is False
    assert state["final_validation_status"] == "preliminary" and state["apply_eligible"] is False and state["error"] is None
    assert result["screening_best"] == best and state["result"]["best"] == best          # the best is kept, not wiped
    assert result["final_validation"]["status"] == "failed" and result["final_validation"]["reason"] == "run was cancelled"


def test_a_failed_validation_still_wipes_the_best(state):
    state["cancel"] = False
    result = {"best": {"x": {"a": 1.0}}}
    O._publish_standard_final(result, {"status": "failed", "reason": "no shortlisted design passed standard FEM"}, [])
    assert state["final_validation_status"] == "failed" and result["best"] is None and "final 6x FEM validation failed" in state["error"]


# ── the one-click modes ─────────────────────────────────────────────────────

def _one_click(mode, monkeypatch, solve):
    plan = O._auto_assemble(5.0, 60, mode)
    monkeypatch.setattr(O, "_subprocess_eval", solve)
    (O._screen_worker if mode == "screen" else O._auto_worker)(plan, "test", "local", "test_point")


@pytest.mark.parametrize("mode", ["screen", "cmaes"])
def test_every_solve_of_a_one_click_run_is_one_that_stop_can_end(offline, mode):
    """``/descent/cancel`` kills the solves whose owner is "descent".  Those of the one-click modes had none: after Stop a whole
    generation went on to its end, up to an hour of work nobody reads."""
    bowl, owners = _CountingBowl({"tooth_width": (1.0, 0.6)}), []
    bowl.I = O._auto_assemble(5.0, 60, mode)["operating_point"]["current_a"]
    _one_click(mode, offline, lambda *a, **kw: owners.append(kw.get("owner")) or bowl(*a, **kw))
    assert len(owners) > 4 and set(owners) == {"descent"}


@pytest.mark.parametrize("mode", ["screen", "cmaes"])
@pytest.mark.parametrize("stopped", [True, False])
def test_a_run_stopped_at_its_baseline_does_not_blame_the_design(offline, state, mode, stopped):
    def solve(*a, **kw):
        O._descent_state["cancel"] = stopped
        return {"ok": False, "error": "eval subprocess was killed"}
    _one_click(mode, offline, solve)
    assert state["running"] is False and state["phase"] == "done"
    if stopped:
        assert state["error"] is None
    else:
        assert "the CURRENT design does not evaluate" in state["error"]
