"""The solves of one run share the memory of its container.

A final solve runs at 96 or more steps per period with two gap rows and keeps one matrix factor per frame: two to three times the memory
of an evaluation of the search.  Baseline B and the finalists were started together, as many as there are workers, and each of them was
told by nobody that others run beside it, so its memory guard counted on the whole container: the container was killed with all of them,
after the whole search had been paid.  The time shown before a one-click run left the final solves out altogether.
"""
from __future__ import annotations

import threading

import pytest

from motor_ai_sim.routes import optimization as O


@pytest.fixture
def final_wave(monkeypatch):
    """``final_wave(peak_mb, free_mb, workers)`` -> (result, siblings told to each solve, most solves at the same time)."""
    def run(peak_mb, free_mb, workers):
        lock, now, told, most = threading.Lock(), [0], [], [0]

        def evaluate(x, current):
            with lock:
                now[0] += 1
                most[0] = max(most[0], now[0])
                told.append((dict(x), float(current), O._EVAL_SIBLINGS.get()))
            threading.Event().wait(0.05)
            with lock:
                now[0] -= 1
            return {"ok": True, "res": {
                "T_em_Nm": 1.0, "efficiency": 0.9 + 0.01 * x["g"], "torque_per_mass_Nm_kg": 2.0 + x["g"], "T_ripple_pct": 4.0,
                "current_a": current, "nonlinear_converged": True, "cogging_sampling_purpose": O._FINAL_PURPOSE,
                "cogging_sampling_final_quality_sufficient": True, "n_steps_per_period_solved": 108, "gap_layers_per_side": 2.0,
                "eddy_settled": True, "peak_rss_mb": peak_mb}}

        monkeypatch.setattr(O, "_descent_state", {"cancel": False})
        monkeypatch.setattr(O, "_job_workers", lambda: workers)
        monkeypatch.setattr(O, "_free_memory_mb", lambda: free_mb)
        points = [{"kind": "cmaes", "overrides": {"g": g}, "current_a": 10.0, "eff": 0.9, "td": 3.0, "ripple": 4.0, "v_peak": 2.0,
                   "thd": 1.0} for g in (2, 3)]
        out = O._finalize_standard_shortlist(
            points=points, best_x={"g": 1}, best_metrics={"efficiency": 0.91, "current_a": 10.0},
            coarse_base={"efficiency": 0.9, "_bline": {"w_td": 1.0, "w_eff": 1.0}}, base_x={"g": 0}, base_current=10.0, bump_pct=10.0,
            evaluate=evaluate, score=lambda m, b: (-float(m["efficiency"]), float(m["efficiency"])))
        return out, told, most[0]
    return run


@pytest.mark.parametrize("peak_mb, free_mb, workers, together", [
    (7000.0, 28000.0, 7, 3),            # a real one: 7.1 GB each in a container of 28 GB, four at a time killed it
    (7000.0, 60000.0, 7, 4),            # room for all four
    (7000.0, 60000.0, 3, 3),            # never more than the workers
    (12000.0, 14000.0, 3, 1),           # one after the other
    (None, 28000.0, 3, 3), (7000.0, None, 3, 3)])
def test_as_many_final_solves_at_a_time_as_the_memory_holds(final_wave, peak_mb, free_mb, workers, together):
    out, told, most = final_wave(peak_mb, free_mb, workers)
    assert out["status"] == "certified" and out["winner"]["x"] == {"g": 3}
    assert len(told) == 5 and most <= together                                      # A, B and three finalists, none is left out
    assert out["timings"]["parallel_workers"] == together
    assert told[0] == ({"g": 0}, 10.0, None)                                        # baseline A runs alone, it may use everything
    assert {s for _x, _i, s in told[1:]} == ({together} if together > 1 else {None})


def test_every_evaluation_of_a_search_knows_how_many_run_beside_it(monkeypatch):
    from test_optimizer_search_window import Machine
    monkeypatch.setattr(O, "_save_descent_state", lambda *a, **k: None)
    monkeypatch.setattr(O, "_archive_descent_run", lambda *a, **k: None)
    monkeypatch.setattr(O, "_finalize_standard_shortlist", lambda **k: {"status": "failed", "reason": "-", "cancelled": True})
    monkeypatch.setattr(O, "_job_workers", lambda: 3)

    class Told(Machine):
        def __call__(self, overrides, current_a, *a, **kw):
            siblings.append(O._EVAL_SIBLINGS.get())
            return super().__call__(overrides, current_a, *a, **kw)

    for algorithm in ("cmaes", "gradient"):
        siblings = []
        monkeypatch.setattr(O, "_subprocess_eval", Told(lambda ov: 10.0 - (ov["tooth_width"] - 12.0) ** 2))
        plan = O.prepare_descent(O.DescentRequest(
            variables=[O.OptVariable(name="tooth_width", min=10.0, max=14.0, step=0.5)], algorithm=algorithm, optimize_gamma=False,
            operating_point={"current_a": 10.0, "rpm": 3000.0, "gamma_deg": 0.0}, max_iters=2))
        O.begin_descent_state(plan)
        plan["worker"](*plan["args"], **plan["kwargs"])
        assert not O._descent_state.get("error"), O._descent_state.get("error")
        assert set(siblings) - {None} <= {2, 3} and any(s for s in siblings), algorithm


def test_the_quote_of_a_one_click_run_counts_the_final_solves():
    for mode in ("cmaes", "screen"):
        plan = O._auto_assemble(5.0, 60, mode)
        cost, ev = plan["cost"], plan["eval"]
        fin = cost["final_solves"]
        assert fin["steps_per_period"] >= 96 and fin["gap_layers"] >= 2.0 and fin["n_solves"] == 5
        finer = O._FINAL_ROWS_TIME if fin["gap_layers"] > float(O._resolve_gap_layers(ev["gap_layers"])[0]) else 1.0
        assert fin["s_per_solve"] == pytest.approx(cost["s_per_eval"] * fin["steps_per_period"] / ev["steps_per_period"] * finer, abs=0.02)
        assert cost["est_cpu_seconds"] == int(round(plan["budget_evals"] * cost["s_per_eval"])) + fin["cpu_seconds"]
        assert cost["est_wall_seconds"] > fin["wall_seconds"] >= 2 * int(fin["s_per_solve"])


@pytest.mark.parametrize("search_s, final_s", [(366.2, 1348.1), (169.3, 639.1)])
def test_the_quote_of_a_final_solve_is_what_it_took(monkeypatch, search_s, final_s):
    """Two machines, 48 steps with one gap row against 108 with two; without the finer gap the quote was 40 % too low."""
    monkeypatch.setattr(O, "_final_resolution", lambda *a, **k: (108, 2.0))
    assert O._final_solves_quote(search_s, 48, 1.0, 4)["s_per_solve"] == pytest.approx(final_s, rel=0.05)


def test_the_quote_of_a_run_that_has_two_gap_rows_already_counts_the_frames_only(monkeypatch):
    monkeypatch.setattr(O, "_final_resolution", lambda *a, **k: (108, 2.0))
    assert O._final_solves_quote(100.0, 108, 2.0, 4)["s_per_solve"] == pytest.approx(100.0)


def test_an_evaluation_reports_the_memory_it_took():
    from motor_ai_sim.optimization import refine_proc
    assert refine_proc._peak_memory_mb() > 10.0
