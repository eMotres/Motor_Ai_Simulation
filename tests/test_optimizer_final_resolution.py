"""A result that is stored or shown is solved at the Simulation preset: 96 steps per electrical period or more, two gap rows.

A search runs at 48 steps and one gap row.  Its final check kept the one row, and the solver raised the steps only to six per
cogging cycle, 72 or 80 on the usual machines; the certificate said "final" all the same.  At 72 steps the ripple under load reads
up to 14 % low and the cogging up to 19 %.  What the solver delivered is checked now, not only what it was asked for.
"""
from __future__ import annotations

import copy

import pytest

from motor_ai_sim.routes import optimization as O
from tests.test_optimizer_search_window import Machine, run_search      # noqa: F401 - the fixture
from tests.test_points_cloud_and_scoring import _CountingBowl, offline  # noqa: F401 - the fixture


@pytest.fixture
def machine(monkeypatch):
    real = copy.deepcopy(dict(O.get_config()))

    def load(slots, poles):
        cfg = copy.deepcopy(real)
        cfg["geometry"].update(num_slots=slots, num_poles=poles)
        monkeypatch.setattr(O, "get_config", lambda *a, **k: cfg)
        return cfg
    return load


@pytest.mark.parametrize("slots, poles, run, want", [
    (12, 14, (48, 1.0), (108, 2.0)),        # 12 cogging cycles per period, nine samples each
    (24, 28, (48, 1.0), (108, 2.0)), (12, 8, (48, 1.0), (96, 2.0)), (9, 8, (48, 1.0), (162, 2.0)),
    (12, 14, (144, 2.0), (144, 2.0)),       # a run that is already finer keeps its own
])
def test_a_final_evaluation_is_ordered_at_the_simulation_preset(machine, slots, poles, run, want):
    machine(slots, poles)
    assert O._final_resolution(*run) == want
    assert O._eval_resolution("cogging_quality", *run) == O._eval_resolution("standard", *run) == want
    assert O._eval_resolution("optimization", *run) == run                          # a candidate keeps the run's own


def _res(**kw):
    return dict({"cogging_sampling_purpose": "cogging_quality", "cogging_sampling_final_quality_sufficient": True,
                 "n_steps_per_period_solved": 108, "gap_layers_per_side": 2.0}, **kw)


def test_the_delivered_steps_and_rows_are_what_is_judged():
    assert O._final_sampling(_res()) == (True, "")
    for bad, word in (({"n_steps_per_period_solved": 72}, "72 steps"), ({"gap_layers_per_side": 1.0}, "1 gap rows"),
                      ({"n_steps_per_period_solved": None}, "unknown number of steps"),
                      ({"cogging_sampling_final_quality_sufficient": False}, "below final-quality"),
                      ({"cogging_sampling_purpose": "optimization"}, "final-quality (cogging) sampling")):
        ok, why = O._final_sampling(_res(**bad))
        assert not ok and word in why, why
        pt = O._pt({"ok": True, "res": _res(**bad), "overrides": {}}, "final_validation")
        assert pt["sampling_quality"] == "preliminary"
    assert O._pt({"ok": True, "res": _res(), "overrides": {}}, "final_validation")["sampling_quality"] == "standard"


def _check(ordered, run_steps, run_rows):
    want = O._final_resolution(run_steps, run_rows)
    assert want[0] >= 96 and want[1] == 2.0
    finals = {(n, rows) for purpose, n, rows in ordered if purpose in O._FINAL_OK_PURPOSES}
    search = {(n, rows) for purpose, n, rows in ordered if purpose == "optimization"}
    assert finals == {want} and search == {(run_steps, run_rows)}


@pytest.mark.parametrize("algorithm", ["cmaes", "gradient"])
def test_the_descent_workers_order_it(run_search, algorithm):
    m = Machine(lambda ov: 10.0 + 0.1 * ov["tooth_width"])
    state = run_search(m, [{"name": "tooth_width", "min": 10.0, "max": 12.0, "step": 0.1}], algorithm=algorithm,
                       steps_per_period=48, gap_layers=1.0)
    state["final_call"]["evaluate"]({"tooth_width": 11.0}, 10.0)
    _check(m.ordered, 48, 1.0)


class _Bowl(_CountingBowl):
    def __init__(self, movers):
        super().__init__(movers)
        self.ordered = []

    def __call__(self, overrides, current_a, *a, **kw):
        self.ordered.append((kw["sampling_purpose"], a[0], kw["gap_layers"]))
        return super().__call__(overrides, current_a, *a, **kw)


@pytest.mark.parametrize("mode", ["screen", "cmaes"])
def test_the_one_click_workers_order_it(offline, mode):
    bowl = _Bowl({"tooth_width": (1.0, 0.6)})
    plan = O._auto_assemble(5.0, 60, mode)
    plan["eval"].update(steps_per_period=48, gap_layers=1.0)
    bowl.I = plan["operating_point"]["current_a"]
    offline.setattr(O, "_subprocess_eval", bowl)
    (O._screen_worker if mode == "screen" else O._auto_worker)(plan, "test", "local", "test_point")
    assert not O._descent_state.get("error"), O._descent_state.get("error")
    assert O._descent_state["final_validation"]["status"] == "certified"
    _check(bowl.ordered, 48, 1.0)
    assert O._descent_state["best"]["metrics"]["n_steps_per_period_solved"] >= 96


def test_the_note_beside_the_run_settings_says_what_the_final_designs_need(machine):
    machine(12, 14)

    def note(preset, mode):
        return O._resolve_run_settings(O.RunSettingsIn(preset=preset, overrides={}), mode)["finalist_note"]
    assert note("optimization", "descent") == {"min_steps": 108, "run_steps": 48, "min_rows": 2.0, "run_rows": 1.0,
                                               "reason": "simulation_preset"}
    assert note("simulation", "descent") is None
    assert note("optimization", "sweep") is None                                     # a sweep certifies nothing
