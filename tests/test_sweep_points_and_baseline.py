"""The points of a Sweep: the reference point, a point whose evaluation died, the grid, and a sweep that continues after a restart."""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from motor_ai_sim.routes import optimization as O

GEO = [{"name": "tooth_width", "min": 2.0, "max": 3.0, "mode": "sweep", "step": 0.5}]
OPS = [{"gamma_deg": 7.0, "current_a": 20.0, "rpm": 9000.0}, {"gamma_deg": 7.0, "current_a": 40.0, "rpm": 9000.0}]


@pytest.fixture()
def sweep(monkeypatch):
    """``sweep(solve=None, variables=GEO, **worker arguments)`` -> (stored result, calls of the solve)."""
    cache, calls, saved = {}, [], {}
    monkeypatch.setattr(O, "_EVAL_CACHE", cache)
    monkeypatch.setattr(O, "_store_eval", lambda k, v: cache.setdefault(k, v))
    monkeypatch.setattr(O, "_geometry_reject_detail", lambda ov: None)
    monkeypatch.setattr(O, "_save_last_scan", lambda r: None)
    monkeypatch.setattr(O._sweep_saves, "autosave", lambda r, **k: saved.setdefault("result", r))
    monkeypatch.setattr(O, "_job_workers", lambda: 2)

    def run(solve=None, variables=GEO, ops=OPS, **kw):
        def fake(overrides, current_a, steps, coil_temp_c, **k):
            calls.append((dict(overrides), current_a, k))
            if solve is not None:
                solve(dict(overrides), current_a)
            return {"ok": True, "res": {"T_em_Nm": current_a, "efficiency": 0.9, "torque_per_mass_Nm_kg": 1.0, "T_ripple_pct": 3.0,
                                        "mass_total_kg": 1.0, "P_loss_total_W": 10.0, "V_peak": 10.0}}
        monkeypatch.setattr(O, "_subprocess_eval", fake)
        cache.clear(), calls.clear(), saved.clear()
        with O._scan_lock:
            O._scan_state.update({"running": True, "done": 0, "total": 0, "result": None, "points": [], "run_id": "pts", "error": None,
                                  "cancel": False, "cached": 0})
        O._scan_worker(variables, ops, 48, 120.0, 100.0, 24, 1, "pts", mesh_size_mm=4.0, min_size_mm=0.3, n_sectors=-1, gap_layers=1.0,
                       element_order=2, **kw)
        with O._scan_lock:
            assert not O._scan_state.get("error"), O._scan_state.get("error")
        return saved["result"], list(calls)
    return run


def test_the_reference_point_is_solved_at_the_speed_of_its_operating_point(sweep):
    res, calls = sweep(with_baseline=True)
    (_ov, current, kw), = [c for c in calls if c[0] == {}]
    assert (current, kw["gamma_deg"], kw["rpm"]) == (20.0, 7.0, 9000.0)
    assert (res["baseline"]["rpm"], res["baseline"]["gamma_deg"]) == (9000.0, 7.0) and res["baseline"]["feasible"]
    assert {p["rpm"] for p in res["points"]} == {9000.0}                                # the family it anchors


def test_the_journal_of_a_sweep_keeps_its_magnet_temperature_and_its_screen(sweep, monkeypatch):
    """What a restart builds from it: tests/test_sweep_resume.py."""
    written = {}
    monkeypatch.setattr(O._sweep_journal, "load_sweep_journal", lambda *a, **k: None)      # not the one of the test before
    monkeypatch.setattr(O._sweep_journal, "create_sweep_journal", lambda *a, **k: written.update(k["request_body"]) or None)
    sweep(magnet_temp_c=20.0, cogging_screen=True)
    assert written["magnet_temp_c"] == 20.0 and written["cogging_screen"] is True


def test_a_point_lost_to_a_change_of_the_machine_says_so():
    """The point in flight carried the reason as text only when it was harvested before the sweep noticed the change."""
    out = {"ok": False, "error": "source config changed during FEM scan", "source_changed": True}
    assert O._point_from_eval(out, {"tooth_width": 2.0}, 20.0, 0, 0, 100.0)["source_changed"] is True
    assert "source_changed" not in O._point_from_eval({"ok": False, "error": "mesh"}, {"tooth_width": 2.0}, 20.0, 0, 0, 100.0)


@pytest.mark.parametrize("solo", [True, False])
def test_a_point_whose_evaluation_dies_is_a_failed_point_with_its_reason(sweep, monkeypatch, solo):
    monkeypatch.setattr(O, "serial_first_decision", lambda *a, **k: (solo, "test"))

    def solve(overrides, current):
        if overrides.get("tooth_width") in (2.0, 2.5) and current == 20.0:
            raise RuntimeError("the worker went away")
    res, _calls = sweep(solve)
    assert res["n_total_points"] == 6 and (res["n_built"], res["n_failed"]) == (4, 2)
    dead = [p for p in res["points"] if not p["feasible"]]
    assert {(p["overrides"]["tooth_width"], p["current_a"], p["gamma_deg"]) for p in dead} == {(2.0, 20.0, 7.0), (2.5, 20.0, 7.0)}
    assert all("the worker went away" in p["error"] and p["eligible"] is False and p["apply_eligible"] is False for p in dead)
    assert not set(res["pareto_indices"]) & {res["points"].index(p) for p in dead}


@pytest.mark.parametrize("lo, hi, step, want", [
    (1.0, 2.0, 0.35, [1.0, 1.35, 1.7]), (2.0, 3.0, 0.5, [2.0, 2.5, 3.0]), (0.4, 0.6, 0.1, [0.4, 0.5, 0.6]),
    (120.2082, 127.2792, 7.0711, [120.2082, 127.2792]), (1.0, 1.05, 0.2, [1.0]), (0.1, 0.7, 0.2, [0.1, 0.3, 0.5, 0.7])])
def test_the_values_of_a_swept_variable_end_at_the_upper_one(lo, hi, step, want):
    got = O._enumerate_geometries([{"name": "tooth_width", "min": lo, "max": hi, "step": step, "mode": "sweep"}], 400, 4, 1)
    assert [g["tooth_width"] for g in got] == pytest.approx(want, abs=1e-9)


def test_a_grid_beyond_the_limit_is_refused_and_not_cut():
    two = [O.OptVariable(name="tooth_width", min=2.0, max=3.0, step=0.1, mode="sweep"),
           O.OptVariable(name="magnet_height", min=5.0, max=6.0, step=0.5, mode="sweep")]
    ops = [{"current_a": 20.0, "gamma_deg": 0.0, "rpm": 1000.0}]
    with pytest.raises(HTTPException) as refused:
        O.prepare_scan(O.ScanRequest(variables=two, operating_points=ops, max_geometries=24))
    assert refused.value.status_code == 422 and "33 geometries, 24 are allowed" in refused.value.detail
    assert O.prepare_scan(O.ScanRequest(variables=two, operating_points=ops, max_geometries=33))["args"][5] == 33
