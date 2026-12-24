"""The field view of a run states the total loss and the efficiency of that run (review 2026-12-24).

Its total summed copper, iron and magnets; the shaft and the retaining sleeve, which the Simulation card counts, were left
out, so one run had two totals, and the thermal page printed the smaller one beside a map that contains the shaft."""
from __future__ import annotations

import math

import pytest

from tests.test_source_j_snapshot import _synthetic_snapshot

SERIES = {"P_cu_W": [100.0, 100.0], "P_fe_W": [40.0, 44.0], "P_mag_eddy_W": [5.0, 5.0], "P_shaft_eddy_W": [7.0, 9.0],
          "P_sleeve_eddy_W": [1.0, 1.0], "T_avg_Nm": 2.0, "rpm": 3000.0, "P_elec_in_W": 780.0, "f_elec_Hz": 350.0,
          "P_cu_ac_solve_W": 10.0, "P_cu_total_solve_W": 100.0, "V_peak": 40.0}


def _payload(monkeypatch, drop=()):
    from motor_ai_sim import cadquery_geometry as cq
    from motor_ai_sim.routes import simulation as sim
    from motor_ai_sim.simulation import fem_solver_2d as fs
    snap = sim._field_snapshot_entry(_synthetic_snapshot(with_jtri_src=True, with_jeddy=True), dict(SERIES), eddy=True,
                                     n_steps_per_period=24, n_periods=1.0, solve_time_s=1.0)
    snap["meta"] = {**snap["meta"], "eddy": True, "computed_at": "now", "key_fields": {"I_phase_rms": 90.0, "gamma_deg": 0.0}}
    for k in drop:
        snap["scalars"].pop(k, None)

    class _AlwaysHit(dict):
        def get(self, *a, **k):
            return snap
    monkeypatch.setattr(sim, "_transient_field_snap", _AlwaysHit())
    monkeypatch.setattr(sim, "_fem_field_cache", {})
    monkeypatch.setattr(cq.CadQueryMotor, "get_2d_polygons", lambda self, **kw: {"magnets": []})
    monkeypatch.setattr(fs, "_simplify_polys", lambda polys, **kw: polys)
    return sim.get_fem_field2d(n_steps_per_period=24, n_periods=1.0, eddy=True, rotor_eddy=True, I_phase_rms=90.0,
                               snapshot_only=True)


def test_the_shaft_and_the_sleeve_are_in_the_total(monkeypatch):
    out = _payload(monkeypatch)
    assert out["P_shaft_eddy_W"] == 8.0 and out["P_sleeve_eddy_W"] == 1.0
    assert out["P_loss_total_exact_W"] == pytest.approx(100.0 + 42.0 + 5.0 + 8.0 + 1.0)
    p_mech = 2.0 * 2.0 * math.pi * 3000.0 / 60.0
    assert out["efficiency"] == pytest.approx(p_mech / (p_mech + 156.0), abs=1e-4)


def test_a_snapshot_stored_before_reads_as_it_did(monkeypatch):
    out = _payload(monkeypatch, drop=("P_shaft_eddy_W", "P_sleeve_eddy_W"))
    assert out["P_loss_total_exact_W"] == pytest.approx(147.0) and out["P_shaft_eddy_W"] == 0.0
