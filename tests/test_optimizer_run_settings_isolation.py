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


def test_the_settings_are_ordinary_mappings():
    before = dict(O._MECH_LIMIT)
    try:
        O._MECH_LIMIT.update(sf_min=1.5, rpm=9000.0)
        assert dict(O._MECH_LIMIT)["sf_min"] == 1.5 and O._rotor_sf_on()
        O._reset_run_limits()
        assert O._MECH_LIMIT == {"sf_min": 0.0, "rpm": 0.0, "mesh_mm": 1.0, "timeout_s": 0.0}
    finally:
        O._MECH_LIMIT.update(before)
