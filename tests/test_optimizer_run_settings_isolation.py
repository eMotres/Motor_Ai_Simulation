"""The objective settings of an optimisation run (penalty weights, hard limits) belong to that run.

They used to be plain module dicts, one set for the whole server: a second person starting a run replaced the limits the first
person's run was being judged by, and a one-click run switched them off.  No FEM here: only the cost function and the settings."""
from __future__ import annotations

import threading

import pytest

from motor_ai_sim import workspace as W
from motor_ai_sim.routes import optimization as O


@pytest.fixture
def people(tmp_path):
    def _ws(name):
        return W.Workspace(id="t-" + name, email=name + "@x.test", root=tmp_path / name, shared_root=tmp_path)
    return _ws("a"), _ws("b")


def _plan(**limits):
    lim = {"mode": "", "eff_min": 0.0, "j_max": 0.0, "vll_max": 0.0, **limits}
    return {"ripple_pen0": 2.0 if limits else 0.0, "thd_pen": (0.0, 5.0), "run_limits": lim, "init_state": {}}


_OVER = {"efficiency": 0.95, "torque_per_mass_Nm_kg": 10.0, "T_ripple_pct": 3.0, "V_line_peak_V": 700.0}


def test_a_run_started_by_someone_else_does_not_change_the_limits_of_mine(people):
    a, b = people
    with W.use_workspace(a):
        O.begin_descent_state(_plan(vll_max=480.0))
    with W.use_workspace(b):
        O.begin_descent_state(_plan())                       # no limits
        assert O._RUN_LIMITS["vll_max"] == 0.0 and O._RIPPLE_PEN_LAM["v"] == 0.0
        assert O._limit_violation(_OVER) == 0.0
    with W.use_workspace(a):
        assert O._RUN_LIMITS["vll_max"] == 480.0 and O._RIPPLE_PEN_LAM["v"] == 2.0
        assert O._limit_violation(_OVER) > 0.0


def test_a_running_job_keeps_the_settings_it_was_started_with(people):
    """The run holds its own copy from its start to its end, in every pool thread, whatever is installed meanwhile."""
    a, _ = people
    seen = {}

    def worker():
        with O._OptimizerJob("descent"):
            O._RIPPLE_PEN_LAM["v"] = 4.0                     # the ripple ramp of this run
            gate.wait(10)
            with W.WorkspaceThreadPoolExecutor(max_workers=1) as ex:
                seen["limit"] = ex.submit(lambda: O._limit_violation(_OVER)).result()
                seen["lam"] = ex.submit(lambda: O._RIPPLE_PEN_LAM["v"]).result()

    gate = threading.Event()
    with W.use_workspace(a):
        O.begin_descent_state(_plan(vll_max=480.0))
        th = threading.Thread(target=W.bind(O._bind_run_settings(worker)), daemon=True)
        O._reset_run_limits()                                # e.g. the workspace's memory was dropped while the run waited
        O._RIPPLE_PEN_LAM.update(v=0.0, v0=0.0)
        th.start()
        gate.set()
        th.join(20)
    assert seen["limit"] == pytest.approx((700.0 - 480.0) / 480.0)
    assert seen["lam"] == 4.0


# ── the other campaigns: what a sweep, a refinement, a screening study and a one-click run read ───────────────────────────
def _with_all_limits():
    """A search of this workspace with every limit on (it may still wait in the queue)."""
    plan = _plan(eff_min=0.9, j_max=10.0, vll_max=480.0)
    plan.update(cogging_limit={"max": 0.1, "steps": 144}, demag_limit={"max_pct": 1.0},
                mech_limit={"sf_min": 1.5, "rpm": 9000.0, "mesh_mm": 1.0})
    O.begin_descent_state(plan)


def _settings_now():
    return {g._name: dict(g) for g in O._RUN_SETTING_GROUPS}


_NONE = {g._name: dict(g._off) for g in O._RUN_SETTING_GROUPS}


def _in_a_thread(fn):
    out = {}
    th = threading.Thread(target=W.bind(lambda: out.update(r=fn())), daemon=True)
    th.start()
    th.join(30)
    return out["r"]


def test_a_sweep_carries_no_limit_of_a_search(people):
    a, _ = people

    def sweep():
        with O._OptimizerJob("scan"):
            _in_a_thread(_with_all_limits)                   # ... and one started while it runs does not reach it either
            return _settings_now(), O._reports_demag(False), O._limit_violation(_OVER)
    with W.use_workspace(a):
        _with_all_limits()
        before = _settings_now()
        seen, reports, over = _in_a_thread(sweep)
        assert _settings_now() == before                     # the search keeps its own
    assert before != _NONE and seen == _NONE and reports is False and over == 0.0


@pytest.mark.parametrize("which", ["refine", "doe"])
def test_a_refinement_and_a_screening_study_carry_no_limit_of_a_search(people, monkeypatch, which):
    a, _ = people
    seen, done = {}, threading.Event()

    def body(*_a, **_k):
        seen.update(settings=_settings_now(), reports=O._reports_demag(False))
        done.set()
        return []
    with W.use_workspace(a):
        _with_all_limits()
        if which == "refine":
            monkeypatch.setattr(O, "_refine_worker", body)
            O.refine_designs(O.RefineRequest(designs=[O.RefineDesign()]))
        else:
            monkeypatch.setattr("motor_ai_sim.optimization.doe.run_doe", body)
            O.doe_start(O.DoeRequest(n=2))
        assert done.wait(30)
    assert seen == {"settings": _NONE, "reports": False}


@pytest.mark.parametrize("worker", ["_auto_worker", "_screen_worker"])
def test_a_one_click_run_is_judged_by_its_own_settings_only(people, monkeypatch, worker):
    """It is not queued, and it installs its whole set before the first evaluation."""
    pytest.importorskip("cma")
    a, _ = people
    seen = {}

    def first_eval(*_a, **_k):
        seen.update(_settings_now())
        return {"ok": False, "error": "stop here"}
    monkeypatch.setattr(O, "_subprocess_eval", first_eval)
    monkeypatch.setattr(O, "_save_descent_state", lambda *x, **k: None)
    plan = {"variables": [{"name": "tooth_width", "unit": "mm", "is_int": False, "quant": 0.1, "x0": 11.0, "lo": 10.0,
                           "hi": 12.0, "sigma": 0.2, "delta": 0.2}],
            "operating_point": {"current_a": 10.0, "rpm": 3000.0, "gamma_deg": 0.0}, "ripple_max_pct": 5.0,
            "budget_evals": 10, "population": 4, "generations": 2, "mode": "cmaes", "objective": "baseline_line",
            "eval": {"steps_per_period": 48, "coil_temp_c": 100.0, "mesh_size_mm": 4.0, "min_size_mm": 0.3, "n_sectors": 2,
                     "pole_copy": None, "torque_filter": False, "gap_layers": 1, "end_winding_factor": 0.0,
                     "rotor_eddy": False, "structured_gap": True, "airgap_macro": False, "iron_template": True,
                     "geo_mesh": True, "element_order": 2}}
    with W.use_workspace(a):
        _with_all_limits()
        _in_a_thread(lambda: O._bind_run_settings(getattr(O, worker))(plan, "t", "local", "t"))
    want = {**_NONE, "ripple_penalty": {"v": O._AUTO_RIPPLE_LAMBDA, "v0": O._AUTO_RIPPLE_LAMBDA}}
    assert seen == want


def test_the_settings_are_ordinary_mappings():
    before = dict(O._MECH_LIMIT)
    try:
        O._MECH_LIMIT.update(sf_min=1.5, rpm=9000.0)
        assert dict(O._MECH_LIMIT)["sf_min"] == 1.5 and O._rotor_sf_on()
        O._reset_run_limits()
        assert O._MECH_LIMIT == {"sf_min": 0.0, "rpm": 0.0, "mesh_mm": 1.0, "timeout_s": 0.0}
    finally:
        O._MECH_LIMIT.update(before)
