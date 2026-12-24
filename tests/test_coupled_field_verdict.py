"""A coupled answer says when the magnetic field of its own reported pass did not converge (review 2026-12-24).

The Simulation card marks such a run; the coupled record, the S1 current found with it and the magnet state kept for later
runs took it as a settled one."""
from __future__ import annotations

import pytest

from tests.test_coupled import client, sandbox  # noqa: F401 (fixtures)
from tests.test_coupled_history import LOOP_BODY

OPEN = {"nonlinear_converged": False, "nonlinear_unconverged_frames": [3, 7], "nonlinear_resid_max": 2.4e-3,
        "nonlinear_tol": 1.0e-3}


def _halves(monkeypatch, **summary):
    from motor_ai_sim.routes import coupled as cp

    def _em(body, *, coil_temp_c, magnet_temp_c, **_k):
        return {"summary": {"P_loss_total_W": 700.0, "T_em_avg_Nm": 5.0, "rpm": 1000.0,
                            "coil_temp_C": float(coil_temp_c), **summary},
                "geo_fingerprint": "fake-fp", "computed_at": "2026-12-24T00:00:00+00:00"}

    def _th(body, cooling, *, coil_temp_c, magnet_temp_c, rpm, **_k):
        return {"ok": True, "components": {"winding": {"avg": 120.0, "max": 124.0}, "magnet": {"avg": 90.0, "max": 92.0}}}

    monkeypatch.setattr(cp, "_em_run", _em)
    monkeypatch.setattr(cp, "_thermal_solve", _th)
    monkeypatch.setattr(cp, "_attach_coupling", lambda em, block: False)


def _run(client, amps):
    body = {**LOOP_BODY, "I_phase_rms": amps, "coil_temp_c": 120.0, "max_iter": 3}
    r = client.post("/api/coupled/run", json=body)
    assert r.status_code == 200, r.text[:600]
    return r.json()["coupling"]


def test_a_field_that_did_not_converge_is_said_in_the_record(client, sandbox, monkeypatch):  # noqa: F811
    from motor_ai_sim.routes import coupled as cp
    _halves(monkeypatch, **OPEN)
    c = _run(client, 21.01)
    assert c["converged"] is True                                   # the temperatures settled, the field did not
    assert c["warning_code"] == "field_not_converged"
    assert "2 time step(s)" in c["warning"] and "2.4e-03" in c["warning"]
    assert c["em"]["nonlinear_converged"] is False and c["history"][-1]["nonlinear_converged"] is False
    assert cp._answer_accepted({"coupling": c}) is False            # its magnets start no later run


@pytest.mark.parametrize("summary, amps", [({"nonlinear_converged": True}, 21.02), ({}, 21.03)])
def test_a_converged_field_changes_nothing(client, sandbox, monkeypatch, summary, amps):  # noqa: F811
    from motor_ai_sim.routes import coupled as cp
    _halves(monkeypatch, **summary)
    c = _run(client, amps)
    assert c["converged"] is True and c["warning"] is None and "warning_code" not in c
    assert cp._answer_accepted({"coupling": c}) is True


def test_the_magnets_of_a_point_held_at_its_limit_are_judged_by_the_same_rule():
    from motor_ai_sim.routes import coupled as cp
    c = {"warning_code": "limited_operation", "limited": {"em_run": True}, "em": {"nonlinear_converged": False}}
    assert cp._answer_accepted({"coupling": c}) is False
    c["em"] = {"nonlinear_converged": True}
    assert cp._answer_accepted({"coupling": c}) is True
