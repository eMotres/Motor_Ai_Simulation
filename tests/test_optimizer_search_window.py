"""A search stays inside its windows and above the manufacturing floor.

The descent and evolution-strategy workers clamped a value into its window and THEN rounded it to the 0.1 mm grid: a lower bound
of 0.15 mm (the smallest corner radius that can be made) became 0.1 mm, an upper bound of 2.95 mm became 3.0.  A window that walks
after its optimum stopped at the minimum of the geometry schema, 0 for a corner radius, and not at the floor it had started from.

The start design was rounded too: the baseline point and the line A-B, against which every candidate is judged, then belonged to a
neighbour of the loaded machine.
"""
from __future__ import annotations

import math
import random

import pytest

from motor_ai_sim.routes import optimization as O


@pytest.mark.parametrize("window, x, want", [
    ({"lo": 0.15, "hi": 2.0, "quant": 0.1}, 0.15, 0.2), ({"lo": 0.15, "hi": 2.0, "quant": 0.1}, -3.0, 0.2),
    ({"lo": 2.4, "hi": 2.95, "quant": 0.1}, 9.0, 2.9), ({"lo": 0.3, "hi": 0.6, "quant": 0.1}, 0.3, 0.3),
    ({"lo": 0.3, "hi": 0.6, "quant": 0.1}, 0.3400001, 0.3), ({"lo": 2.41, "hi": 2.47, "quant": 0.1}, 2.44, 2.44),
    ({"lo": 0.5, "hi": 0.9, "quant": 0.0}, 0.7234, 0.7234), ({"lo": 0.5, "hi": 0.9}, 1.5, 0.9),
    ({"lo": 7, "hi": 9, "is_int": True}, 8.4, 8.0), ({"lo": 6.5, "hi": 9.4, "is_int": True, "quant": 0.1}, 99, 9.0),
    ({"lo": 0.0, "hi": None, "quant": 0.1}, 12.34, 12.3)])
def test_a_value_is_on_the_grid_and_inside_the_window(window, x, want):
    assert O._grid_value(window, x) == want


def test_no_value_ever_leaves_its_window():
    rnd = random.Random(7)
    for _ in range(4000):
        lo = rnd.uniform(0.0, 5.0)
        hi = lo + rnd.uniform(0.0, 1.5)
        y = O._grid_value({"lo": lo, "hi": hi, "quant": 0.1}, rnd.uniform(-2.0, 8.0))
        assert lo - 1e-9 <= y <= hi + 1e-9
        on_grid = abs(y / 0.1 - round(y / 0.1)) < 1e-6
        assert on_grid or math.floor(hi / 0.1 + 1e-9) < math.ceil(lo / 0.1 - 1e-9)      # off the grid only when it holds none


@pytest.mark.parametrize("unit, grid", [("mm", 0.1), (" MM ", 0.1), ("", 0.01), (None, 0.01), ("deg", 0.0)])
def test_a_distance_has_a_tenth_and_a_number_without_unit_a_hundredth(unit, grid):
    assert O._search_grid(unit) == grid


# ── the two workers, with an analytic machine in the place of the field solve ─────────────────────────────────────────────
class Machine:
    """``td`` (torque per mass) as a function of the design; torque rises with the current, efficiency falls."""

    def __init__(self, td, i_ref=10.0):
        self.td, self.i_ref, self.calls = td, i_ref, []
        self.ordered = []                                             # (sampling purpose, steps per period, gap rows)

    def __call__(self, overrides, current_a, *a, **kw):
        self.calls.append((dict(overrides), float(current_a), kw.get("sampling_purpose")))
        self.ordered.append((kw.get("sampling_purpose"), a[0] if a else None, kw.get("gap_layers")))
        k = float(current_a) / self.i_ref
        t = float(self.td(overrides)) * k
        return {"ok": True, "res": {"T_em_Nm": 3.0 * t, "torque_per_mass_Nm_kg": t, "efficiency": 0.95 - 0.02 * (k - 1.0),
                                    "T_ripple_pct": 2.0, "V_peak": 10.0, "mass_total_kg": 3.0, "P_loss_total_W": 100.0}}


@pytest.fixture
def run_search(monkeypatch):
    """``run_search(machine, variables, **request)`` -> the finished state of one real worker."""
    monkeypatch.setattr(O, "_save_descent_state", lambda *a, **k: None)
    monkeypatch.setattr(O, "_archive_descent_run", lambda *a, **k: None)
    seen = {}

    def final(**kw):
        seen.update(kw)
        return {"status": "failed", "reason": "not part of this test", "cancelled": True}     # the search's best stays as it is
    monkeypatch.setattr(O, "_finalize_standard_shortlist", final)

    def run(machine, variables, algorithm="cmaes", **req):
        monkeypatch.setattr(O, "_subprocess_eval", machine)
        req.setdefault("max_iters", 6)
        plan = O.prepare_descent(O.DescentRequest(
            variables=[O.OptVariable(**v) for v in variables], algorithm=algorithm, optimize_gamma=False,
            operating_point={"current_a": 10.0, "rpm": 3000.0, "gamma_deg": 0.0}, **req))
        O.begin_descent_state(plan)
        plan["worker"](*plan["args"], **plan["kwargs"])
        state = dict(O._descent_state)
        assert not state.get("error"), state.get("error")
        state["final_call"] = dict(seen)
        return state
    return run


@pytest.mark.parametrize("algorithm", ["cmaes", "gradient"])
def test_a_walking_window_stops_at_the_smallest_radius_that_can_be_made(run_search, loaded, algorithm):
    loaded(stator_fillet_r1=0.4)                                                         # a sharp corner (0) would stay as it is, unsearched
    m = Machine(lambda ov: 10.0 - ov["stator_fillet_r1"])                                # sharper corners look better
    state = run_search(m, [{"name": "stator_fillet_r1", "min": 0.0, "max": 1.0, "step": 0.1}], algorithm=algorithm,
                       auto_expand=True, max_rounds=6)
    radii = [ov["stator_fillet_r1"] for ov, _i, _p in m.calls]
    assert min(radii) == pytest.approx(0.2)                                             # 0.15 is not on the 0.1 mm grid
    assert state["best"]["x"]["stator_fillet_r1"] == pytest.approx(0.2)


def test_a_search_over_one_variable_finds_its_best_value(run_search):
    """The library's own cap of the step raised in one dimension: the search died in its first generations."""
    m = Machine(lambda ov: 10.0 - (ov["tooth_width"] - 13.4) ** 2)
    state = run_search(m, [{"name": "tooth_width", "min": 10.0, "max": 14.0, "step": 0.5}], max_iters=25)
    assert state["best"]["x"]["tooth_width"] == pytest.approx(13.4, abs=0.11)


@pytest.mark.parametrize("algorithm", ["cmaes", "gradient"])
def test_an_upper_bound_off_the_grid_is_never_passed(run_search, algorithm):
    m = Machine(lambda ov: 10.0 + ov["tooth_width"])
    run_search(m, [{"name": "tooth_width", "min": 11.04, "max": 11.96, "step": 0.1}], algorithm=algorithm, auto_expand=False)
    assert max(ov["tooth_width"] for ov, _i, _p in m.calls) == pytest.approx(11.9)
    assert min(ov["tooth_width"] for ov, _i, _p in m.calls) >= 11.1 - 1e-9


# ── the start design is the loaded machine ────────────────────────────────────────────────────────────────────────────────
@pytest.fixture
def loaded(monkeypatch):
    """``loaded(tooth_width=11.36, ...)``: the test machine with these values."""
    import copy
    real = copy.deepcopy(dict(O.get_config()))

    def load(**geo):
        cfg = copy.deepcopy(real)
        cfg["geometry"].update(geo)
        monkeypatch.setattr(O, "get_config", lambda *a, **k: cfg)
        monkeypatch.setattr("motor_ai_sim.config.get_config", lambda *a, **k: cfg)
    return load


@pytest.mark.parametrize("algorithm", ["cmaes", "gradient"])
def test_the_baseline_is_the_loaded_machine_and_not_a_rounded_one(run_search, loaded, algorithm):
    loaded(tooth_width=11.36, magnet_fill_up=0.4437)
    m = Machine(lambda ov: 10.0 + 0.1 * ov["tooth_width"])
    state = run_search(m, [{"name": "tooth_width", "min": 10.0, "max": 12.0, "step": 0.1},
                           {"name": "magnet_fill_up", "min": 0.3, "max": 0.6, "step": 0.01}], algorithm=algorithm)
    own = {"tooth_width": 11.36, "magnet_fill_up": 0.4437}
    assert m.calls[0][:2] == (own, 10.0) and m.calls[1][:2] == (own, pytest.approx(11.0))        # points A and B
    assert state["final_call"]["base_x"] == own
    assert not [e for e in state["range_events"] if e["side"] == "start"]
    for ov, _i, _p in m.calls[2:]:
        assert ov["tooth_width"] == 11.36 or abs(ov["tooth_width"] * 10 - round(ov["tooth_width"] * 10)) < 1e-6


@pytest.mark.parametrize("algorithm", ["cmaes", "gradient"])
def test_a_start_outside_the_window_is_moved_and_said(run_search, loaded, algorithm):
    loaded(tooth_width=9.0)
    m = Machine(lambda ov: 10.0 + 0.1 * ov["tooth_width"])
    state = run_search(m, [{"name": "tooth_width", "min": 10.04, "max": 12.0, "step": 0.1}], algorithm=algorithm)
    assert m.calls[0][0] == {"tooth_width": 10.1}
    assert [e for e in state["range_events"] if e["side"] == "start"] == [
        {"iter": 0, "name": "tooth_width", "side": "start", "from": 9.0, "to": 10.1}]


# ── the line A-B when the run is asked for a torque ───────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("algorithm", ["cmaes", "gradient"])
def test_with_a_torque_target_point_b_is_above_the_current_of_point_a(run_search, algorithm):
    m = Machine(lambda ov: 10.0)                                    # 30 N*m at the requested 10 A: 40 N*m need 13.33 A
    state = run_search(m, [{"name": "tooth_width", "min": 10.0, "max": 12.0, "step": 0.1}], algorithm=algorithm,
                       target_torque_nm=40.0, current_bump_pct=10.0)
    assert [i for _o, i, _p in m.calls[:3]] == pytest.approx([10.0, 40.0 / 3.0, 1.1 * 40.0 / 3.0])      # probe, A, B
    line = state["baseline_line"]
    assert line["current_b"] / line["current_a"] == pytest.approx(1.1)
    assert state["final_call"]["base_current"] == pytest.approx(40.0 / 3.0)
    assert state["final_call"]["bump_current"] == pytest.approx(1.1 * 40.0 / 3.0)


@pytest.mark.parametrize("algorithm", ["cmaes", "gradient"])
def test_without_a_torque_target_the_currents_are_the_requested_ones(run_search, algorithm):
    m = Machine(lambda ov: 10.0)
    state = run_search(m, [{"name": "tooth_width", "min": 10.0, "max": 12.0, "step": 0.1}], algorithm=algorithm)
    assert [i for _o, i, _p in m.calls[:2]] == pytest.approx([10.0, 11.0])
    assert state["final_call"]["bump_current"] == pytest.approx(11.0)


def test_the_line_drawn_before_a_run_is_solved_at_the_speed_of_the_run(monkeypatch):
    seen = []

    def solve(overrides, current_a, *a, **kw):
        seen.append((overrides, float(current_a), kw.get("rpm")))
        return Machine(lambda ov: 10.0)(overrides, current_a)
    monkeypatch.setattr(O, "_subprocess_eval", solve)
    out = O.descent_baseline(O.BaselineRequest(operating_point={"current_a": 10.0, "rpm": 5210.0, "gamma_deg": 0.0},
                                               current_bump_pct=10.0))
    assert seen == [({}, 10.0, 5210.0), ({}, pytest.approx(11.0), 5210.0)]
    assert out["baseline_line"]["current_b"] == pytest.approx(11.0)


# ── the start from what was learned (surrogate) ───────────────────────────────────────────────────────────────────────────
def test_the_learned_start_moves_the_search_and_not_the_baseline(run_search, loaded, monkeypatch):
    loaded(tooth_width=11.36)
    asked = {}

    def learned(specs, ripple_max, min_n=20, cfg_fp=None):
        asked["cfg_fp"] = cfg_fp
        return {"tooth_width": 10.2}
    monkeypatch.setattr(O, "_surrogate_seed_overrides", learned)
    m = Machine(lambda ov: 10.0 + 0.1 * ov["tooth_width"])
    state = run_search(m, [{"name": "tooth_width", "min": 10.0, "max": 12.0, "step": 0.1}], surrogate_seed=True, max_iters=1)
    assert state["seeded_from_surrogate"] is True and asked["cfg_fp"] == O._config_fingerprint()
    assert [ov["tooth_width"] for ov, _i, _p in m.calls[:2]] == [11.36, 11.36]                 # A and B: the loaded machine
    assert state["final_call"]["base_x"] == {"tooth_width": 11.36}


def test_a_start_is_learned_from_this_machine_only(monkeypatch):
    from motor_ai_sim.optimization import surrogate as S
    small = [{"cfg_fp": "small", "overrides": {"tooth_width": 3.0 + 0.01 * i}, "torque": 5.0} for i in range(25)]
    big = [{"cfg_fp": "big", "overrides": {"tooth_width": 11.0 + 0.01 * i}, "torque": 400.0} for i in range(90)]
    learned_from = []

    def suggest(recs, **kw):
        learned_from[:] = recs
        return {"ok": True, "suggestions": [{"overrides": dict(recs[0]["overrides"])}]}
    monkeypatch.setattr(S, "load_dataset", lambda *a: big + small)
    monkeypatch.setattr(S, "suggest", suggest)
    specs = [{"name": "tooth_width", "lo": 2.0, "hi": 12.0}]
    assert O._surrogate_seed_overrides(specs, 5.0, cfg_fp="small") == {"tooth_width": 3.0}
    assert learned_from == small
    assert O._surrogate_seed_overrides(specs, 5.0, cfg_fp="another") is None                    # nothing known about it


@pytest.mark.parametrize("algorithm", ["cmaes", "gradient"])
def test_a_number_without_a_unit_is_searched_in_hundredths(run_search, loaded, algorithm):
    """A magnet fill of 0.7796511309269115 is no design: nobody makes it, and the rounded one was never solved."""
    loaded(magnet_fill_down=0.7234)
    m = Machine(lambda ov: 10.0 - 30.0 * (ov["magnet_fill_down"] - 0.8137) ** 2)
    state = run_search(m, [{"name": "magnet_fill_down", "min": 0.6, "max": 0.95, "step": 0.05}], algorithm=algorithm, max_iters=12)
    fills = {ov["magnet_fill_down"] for ov, _i, _p in m.calls}
    assert 0.7234 in fills                                                               # the loaded machine itself
    assert all(abs(f * 100.0 - round(f * 100.0)) < 1e-6 for f in fills - {0.7234}), sorted(fills)
    assert state["best"]["x"]["magnet_fill_down"] == pytest.approx(round(state["best"]["x"]["magnet_fill_down"], 2), abs=1e-9)


def test_the_one_click_plan_has_the_same_grid():
    for mode in ("cmaes", "screen"):
        for v in O._auto_assemble(5.0, 60, mode)["variables"]:
            want = 0.0 if v["is_int"] else {"mm": 0.1, "": 0.01}.get(str(v["unit"]).strip().lower(), 0.0)
            assert v["quant"] == want, v
