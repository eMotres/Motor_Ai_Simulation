"""A solve that finished must not become an HTTP 500 because the diagnostics of a REJECTED attempt hold inf / nan (orbit-error estimate of a refused time-periodic attempt)."""
import inspect

import numpy as np
from fastapi import FastAPI
from fastapi.testclient import TestClient

from motor_ai_sim.json_finite import finite_answer, finite_json

# the shape of the bad answer: an accepted result that still carries the rejected attempt's estimate
REJECTED = {"T_avg": 149.96, "ripple_pct": 6.66, "tdm": {"attempt": 1, "rejected": True, "orbit_error_estimate": {
    "error_norm": float("nan"), "torque": float("inf"), "ripple_pp": float("inf"), "total_loss_W": float("-inf"), "rho_eff": 1.412,
    "by_group": [float("nan"), 2.0], "np": np.float64("inf"), "arr": np.array([1.0, np.nan])}}}


def test_finite_json_turns_only_the_non_finite_into_none_and_keeps_the_rest():
    out = finite_json(REJECTED)
    e = out["tdm"]["orbit_error_estimate"]
    assert out["T_avg"] == 149.96 and out["ripple_pct"] == 6.66 and e["rho_eff"] == 1.412 and out["tdm"]["rejected"] is True
    assert e["error_norm"] is None and e["torque"] is None and e["ripple_pp"] is None and e["total_loss_W"] is None
    assert e["by_group"] == [None, 2.0] and e["np"] is None and e["arr"] == [1.0, None]
    assert np.isnan(REJECTED["tdm"]["orbit_error_estimate"]["error_norm"])                  # the input is not modified


def test_a_route_returning_a_rejected_attempts_diagnostics_answers_200_not_500():
    app = FastAPI()

    @app.get("/plain")
    def plain():
        return REJECTED

    @app.get("/safe")
    @finite_answer
    def safe():
        return REJECTED

    c = TestClient(app, raise_server_exceptions=False)
    assert c.get("/plain").status_code == 500                                                 # the defect, as it was
    r = c.get("/safe")
    assert r.status_code == 200 and r.json()["tdm"]["orbit_error_estimate"]["torque"] is None and r.json()["T_avg"] == 149.96


def test_the_fem_transient_route_is_wrapped():
    from motor_ai_sim.routes import simulation as sim
    fn = sim.get_fem_transient
    found = False
    while fn is not None:
        found = found or bool(getattr(fn, "finite_answer", False))
        fn = getattr(fn, "__wrapped__", None)
    assert found
    assert "n_steps_per_period" in inspect.signature(sim.get_fem_transient).parameters
