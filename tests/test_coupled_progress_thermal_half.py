"""The coupled run's progress bar survives its thermal half (2026-12-17, triage of test_coupled's progress test).

Inside a run every router's ``_progress`` resolves to THAT run (progress.py), so the thermal half's own start()/finish() used to
re-target the coupled run's bar: total 2, stage row and clock reset, kind left at "field" (the Simulation strip lost its "Coupled
EM <-> thermal" name) and finish() marked the loop done after its first thermal pass.  Display only: no solved number moves.
The thermal solve itself is replaced here; only the bar is under test."""
from __future__ import annotations

import pytest

from motor_ai_sim import progress as P
from motor_ai_sim.routes import coupled as cp
from motor_ai_sim.routes import thermal as th


@pytest.fixture()
def fake_solve(monkeypatch):
    seen = []

    def _solve(progress=None, **kw):
        seen.append(progress)
        if progress is not None:
            progress(1, 2, "conduction", "")
        return {"ok": True, "components": {}}
    monkeypatch.setattr(th, "solve_thermal_field", _solve)
    P.reset_registry()
    yield seen
    P.reset_registry()


def _half():
    return cp._thermal_solve({"I_phase_rms": 10.0}, {}, coil_temp_c=90.0, magnet_temp_c=80.0, rpm=1000.0)


def test_inside_a_coupled_run_the_thermal_half_leaves_the_bar_alone(fake_solve):
    stages = cp._pstg.plan_coupled(max_iter=4, pwm=False, max_passes=cp.PWM_FINAL_MAX_PASSES)   # the loop's own stage row
    with P.use_run("cr-1", route="coupled"):
        cp._progress.start(total=8, kind="coupled", phase="iteration 1/4 — electromagnetic", stages=stages, stage_kind="coupled")
        cp._progress.update(done=1, phase="iteration 1/4 — thermal")
        _half()
        snap = P.registry().entry("cr-1").snapshot()
    assert fake_solve == [None]                                    # no callback into the run's own bar
    assert P.registry().entry("cr-1").kind == "coupled"
    assert snap["running"] is True and snap["total"] == 8 and snap["step"] == 1
    assert snap["phase"] == "iteration 1/4 — thermal"
    assert snap["stages"]                                          # the stage row is still there


def test_after_the_run_the_poll_still_names_the_coupled_run(fake_solve):
    with P.use_run("cr-2", route="coupled"):
        cp._progress.start(total=2, kind="coupled", phase="iteration 1/1 — electromagnetic")
        _half()
        cp._progress.finish()
    assert P.poll("coupled", "cr-2")["kind"] == "coupled"


def test_outside_a_run_the_thermal_half_reports_as_before(fake_solve):
    _half()
    assert fake_solve and fake_solve[0] is not None                # its own tracker, as before
    assert P.poll("thermal")["kind"] == "field"
