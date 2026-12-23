"""A duty run saved by EXPLICIT ROUTES files its EM map too (2026-12-21).

The UI loads a duty and then solves, so the solve route files the run's map
under the loaded duty.  An agent / headless save deactivates, solves the target
configuration as a ``geo`` override (not the workspace's live machine), then
stores the result with ``POST /duty`` + ``/duty_run`` by name: the numbers were
stored and the map was dropped (EU audit of 2026-12-21: 148 stored point
results, em maps for 97).

Under test:

* ``/duty_run`` files the EM map of THIS run from the field the workspace still
  holds (the parked one-deep field of a non-live run, or the live snapshot
  store), matched by ``computed_at`` and rpm, and says what happened;
* a map of the same run is never rewritten; another run's field is never filed;
* only the primary excitation files a map;
* inside a job whose request named a duty, ``active_context`` is that duty,
  and a job that named a machine but no duty files nothing;
* a real ``fem_transient`` of a non-live machine with ``field_snapshot`` parks
  its field and the ``/duty_run`` that follows stores it.
"""
from __future__ import annotations

import json
import pathlib
import shutil
import tempfile

import numpy as np
import pytest
import yaml
from fastapi.testclient import TestClient

from motor_ai_sim.api import app

DIE = "NAMEDDIE 40"
CFG = "L40"
DUTY = "rated"
RUN_AT = "2026-12-21T10:00:00"

client = TestClient(app)


@pytest.fixture()
def dies(tmp_path, monkeypatch):
    from motor_ai_sim.routes import family as fam
    from motor_ai_sim import duty_fields as df

    root = tmp_path / "dies"
    (root / DIE).mkdir(parents=True)
    (root / DIE / "die.yaml").write_text(yaml.safe_dump({
        "name": DIE, "locked": False, "created": "2026-12-21T09:00:00",
        "geometry": {"num_slots": 12, "num_poles": 14, "stator_diameter": 40.0,
                     "magnet_height": 3.0, "motor_length": 40.0},
    }, sort_keys=False), encoding="utf-8")
    (root / DIE / f"{CFG}.yaml").write_text(yaml.safe_dump({
        "name": CFG, "die": DIE, "role": "motor",
        "geometry_overrides": {"motor_length": 40.0},
        "winding": {"connection": "star"},
        "materials": {"magnet": "N42SH", "stator_core": "20SW1200"},
        "duties": [{"name": DUTY, "mode": "motor", "saved_at": RUN_AT,
                    "current_arms": 20.0, "rpm": 3000.0, "gamma_deg": 0.0,
                    "note": ""}],
    }, sort_keys=False), encoding="utf-8")
    monkeypatch.setattr(fam, "_DIES_DIR", root)
    monkeypatch.setattr(df, "_UNFILED", {})
    return root


def _entry(computed_at=RUN_AT, rpm=3000.0, b=0.5):
    """A snapshot-store entry of the shape ``_field_snapshot_entry`` builds."""
    p = np.array([[0.0, 1.0, 0.0, 1.0], [0.0, 0.0, 1.0, 1.0]])
    t = np.array([[0, 1], [1, 3], [2, 2]])
    return {"field": {"P_mm": p, "T": t, "tags": np.array([1, 2]),
                      "Bx": np.array([b, b]), "By": np.array([0.0, 0.0]),
                      "loss_dens": np.array([1.0, 2.0])},
            "scalars": {"rpm": rpm, "T_avg_Nm": 1.0},
            "meta": {"computed_at": computed_at, "eddy": True,
                     "n_steps_per_period": 96}}


def _run(drive="current", computed_at=RUN_AT, rpm=3000.0):
    return client.post("/api/family/duty_run", json={
        "die": DIE, "config": CFG, "duty": DUTY, "drive": drive,
        "settings": {"sim.drive": drive},
        "summary": {"drive": drive, "rpm": rpm, "T_em_avg_Nm": 1.0},
        "payload": {"drive": drive, "computed_at": computed_at,
                    "T_em_Nm": [1.0, 1.0], "summary": {"rpm": rpm}}})


def test_a_parked_field_is_filed_by_the_duty_run_that_stores_its_result(dies):
    from motor_ai_sim import duty_fields as df

    assert df.load(DIE, CFG, DUTY, "em") is None
    df.park_unfiled(_entry())
    r = _run()
    assert r.status_code == 200, r.text
    assert r.json()["fields"] == {"em": "stored"}
    got = df.load(DIE, CFG, DUTY, "em")
    assert got is not None and got["meta"]["computed_at"] == RUN_AT
    np.testing.assert_allclose(got["b_mag_per_tri"], [0.5, 0.5])
    # the same run again: the map of this run is there, nothing rewritten
    mtime = df.field_path(DIE, CFG, DUTY, "em").stat().st_mtime_ns
    r = _run()
    assert r.json()["fields"] == {"em": "present"}
    assert df.field_path(DIE, CFG, DUTY, "em").stat().st_mtime_ns == mtime


def test_another_runs_field_is_never_filed(dies):
    from motor_ai_sim import duty_fields as df

    df.park_unfiled(_entry(computed_at="2026-12-21T09:59:59"))
    assert _run().json()["fields"] == {"em": "no_snapshot"}
    df.park_unfiled(_entry(rpm=4000.0))                  # same second, other point
    assert _run().json()["fields"] == {"em": "no_snapshot"}
    assert df.load(DIE, CFG, DUTY, "em") is None
    # no computed_at on the saved run: nothing to match it by
    r = client.post("/api/family/duty_run", json={
        "die": DIE, "config": CFG, "duty": DUTY, "drive": "current",
        "summary": {"rpm": 3000.0}, "payload": {"T_em_Nm": [1.0]}})
    assert r.json()["fields"] == {"em": "no_snapshot"}


def test_the_live_snapshot_store_is_a_source_too(dies, monkeypatch):
    from motor_ai_sim import duty_fields as df
    from motor_ai_sim.routes import simulation as sim

    saved = dict(sim._transient_field_snap)
    try:
        sim._transient_field_snap.clear()
        sim._transient_field_snap[("named-duty-test",)] = _entry(b=0.8)
        assert _run().json()["fields"] == {"em": "stored"}
        np.testing.assert_allclose(df.load(DIE, CFG, DUTY, "em")["b_mag_per_tri"],
                                   [0.8, 0.8])
    finally:
        sim._transient_field_snap.clear()
        sim._transient_field_snap.update(saved)


def test_only_the_primary_excitation_files_a_map(dies):
    from motor_ai_sim import duty_fields as df

    assert _run().status_code == 200                     # current = primary
    df.park_unfiled(_entry())
    r = _run(drive="pwm_voltage")
    assert r.status_code == 200, r.text
    assert r.json()["primary"] is False and "fields" not in r.json()
    assert df.load(DIE, CFG, DUTY, "em") is None


def test_a_job_that_named_its_duty_is_the_context(monkeypatch):
    from motor_ai_sim import duty_fields as df
    from motor_ai_sim import duty_results as dr
    from motor_ai_sim import run_target as rt

    monkeypatch.setattr(dr, "active_context", lambda: ("LOADED", "C", "other"))
    # outside a job: the loaded context, as before
    monkeypatch.setattr(rt, "job_machine_named", lambda: False)
    assert df.active_context() == ("LOADED", "C", "other")
    # a job whose request named die / configuration / duty
    monkeypatch.setattr(rt, "job_machine_named", lambda: True)
    monkeypatch.setattr(rt, "job_machine",
                        lambda: {"die": DIE, "config": CFG, "duty": DUTY})
    assert df.active_context() == (DIE, CFG, DUTY)
    # …named a machine but no duty: nothing, never the loaded duty of another
    monkeypatch.setattr(rt, "job_machine", lambda: {"die": DIE, "config": CFG})
    assert df.job_duty() == ()
    assert df.active_context() is None


# ---------------------------------------------------------------------------
# The real route: a non-live solve parks its field, /duty_run files it
# ---------------------------------------------------------------------------


@pytest.fixture()
def quiet_stores(monkeypatch):
    from motor_ai_sim.routes import simulation as sim

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="named_duty_"))
    monkeypatch.setattr(sim, "_transient_field_store_path",
                        lambda: str(tmp / ".snap.pkl"))
    saved = dict(sim._transient_field_snap)
    yield tmp
    sim._transient_field_snap.clear()
    sim._transient_field_snap.update(saved)
    shutil.rmtree(tmp, ignore_errors=True)


def test_a_non_live_solve_parks_its_field_and_the_save_files_it(dies, quiet_stores):
    from motor_ai_sim import duty_fields as df

    g = client.get("/api/geometry")
    assert g.status_code == 200, g.text
    geo = dict(g.json())
    geo["motor_length"] = float(geo.get("motor_length") or 10.0) + 1.0   # not the live machine
    r = client.get("/api/simulation/physics/fem_transient", params={
        "n_steps_per_period": 4, "n_periods": 1.0, "mesh_size_mm": 2.5,
        "min_size_mm": 0.6, "I_phase_rms": 20.0, "rpm": 3000.0,
        "coil_temp_c": 120.0, "eddy": "false", "rotor_eddy": "false",
        "demag": "false", "fresh": "true", "ledger": "false",
        "field_snapshot": "true", "geo": json.dumps(geo)})
    assert r.status_code == 200, r.text[:600]
    tr = r.json()
    at = tr.get("computed_at")
    assert at, "the run carries no computed_at"
    parked = df._UNFILED.get(df._ws_key())
    assert parked is not None and parked["meta"]["computed_at"] == at
    s = client.post("/api/family/duty_run", json={
        "die": DIE, "config": CFG, "duty": DUTY, "drive": "current",
        "summary": tr.get("summary") or {},
        "payload": {k: v for k, v in tr.items()
                    if k not in ("frames", "field", "demag_field",
                                 "demag_coef_per_tri")}})
    assert s.status_code == 200, s.text[:600]
    assert s.json()["fields"] == {"em": "stored"}
    got = df.load(DIE, CFG, DUTY, "em")
    assert got is not None and got["meta"]["computed_at"] == at
    assert got["b_mag_per_tri"].size > 0
