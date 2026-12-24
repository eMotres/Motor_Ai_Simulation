"""A temperature map is given only when every point of it was solved (2026-12-24).

Until then a point without an answer was set to the ambient temperature and the result was still "ok", so a machine that has no steady
temperature read as a cold one; and the loop between the map and its cooling stopped after the fourth pass without saying that it had not
settled.  The copper heat was divided by the nominal volume of the strips instead of the copper the mesh really has.
"""
from __future__ import annotations

import numpy as np
import pytest

from tests.test_thermal_open_rotor import _isolate, client, em_run, _req  # noqa: F401  (fixtures)
from tests.test_thermal_slip_tie import _solve


def test_a_loss_that_is_not_a_number_gives_no_temperatures():
    """It used to come back as a machine at ambient temperature."""
    with pytest.raises(ValueError, match="no steady temperature"):
        _solve(0.65e-3, 1, source=lambda a: np.where(np.abs(a) < 0.1, np.nan, 1.0), nth=120)
    out, _, _ = _solve(0.65e-3, 1, nth=120)
    assert out["n_nonfinite"] == 0


def test_the_route_refuses_such_a_map_instead_of_answering(client, em_run, monkeypatch):  # noqa: F811
    from motor_ai_sim.simulation import thermal_solver_2d as ts
    real = ts.solve_steady_thermal

    def spoiled(p, t, tags, k, q, **kw):
        q = np.array(q, float)
        q[0] = np.nan
        return real(p, t, tags, k, q, **kw)
    monkeypatch.setattr(ts, "solve_steady_thermal", spoiled)
    r = client.get("/api/thermal/field", params=_req(ambient_temp=21.0))
    assert r.status_code == 422, r.text[:400]
    assert "no steady temperature" in r.json()["detail"]["error"]
