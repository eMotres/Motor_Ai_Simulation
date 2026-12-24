"""A temperature map is given only when every point of it was solved (2026-12-24).

Until then a point without an answer was set to the ambient temperature and the result was still "ok", so a machine that has no steady
temperature read as a cold one; and the loop between the map and its cooling stopped after the fourth pass without saying that it had not
settled.  The copper heat was divided by the nominal volume of the strips instead of the copper the mesh really has.
"""
from __future__ import annotations

import numpy as np
import pytest

from tests.test_thermal_open_rotor import _isolate, client, em_run, _req, _field  # noqa: F401  (fixtures)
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


def test_a_cooling_loop_that_does_not_settle_is_refused(client, em_run, monkeypatch):  # noqa: F811
    from motor_ai_sim.simulation import thermal_solver_2d as ts
    real, n = ts.solve_steady_thermal, [0]

    def restless(*a, **kw):
        th = real(*a, **kw)
        n[0] += 1
        for s in th["surfaces"]:
            if s["name"] == "outer":
                s["heat_removed_W"] *= 1.0 + 9.0 * (n[0] % 2)          # ten times the heat into the coolant on every second pass
        return th
    monkeypatch.setattr(ts, "solve_steady_thermal", restless)
    r = client.get("/api/thermal/field", params=_req(cooling_mode="liquid", fluid="water", fluid_temp_in_c=22.0, flow_lpm=0.2))
    assert r.status_code == 422, r.text[:400]
    d = r.json()["detail"]
    assert d["error_code"] == "thermal_not_settled" and "did not settle" in d["error"]


def test_the_copper_heat_does_not_follow_the_nominal_strip_count(client, em_run, monkeypatch):  # noqa: F811
    """The mesh carries the copper; a nominal count that is not the mesh's must not change the watts put into it."""
    from motor_ai_sim import winding
    a = _field(client, ambient_temp=23.0)["cooling"]["heat_budget"]
    real = winding.conductors_per_slot
    monkeypatch.setattr(winding, "conductors_per_slot", lambda g: 2 * real(g))
    b = _field(client, ambient_temp=24.0)["cooling"]["heat_budget"]
    assert b["losses_W"] == pytest.approx(a["losses_W"], rel=1e-4)
    assert a["losses_W"] == pytest.approx(a["em_loss_total_W"] + a["mech_loss_in_map_W"], rel=0.02)
