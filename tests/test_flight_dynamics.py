"""Flight S1: rigid-body invariants, hover trim, SE(3) recovery, motor limits, the S1 motor adapter and the API.  Closed-form
propeller and linear motor; the S1 test uses the synthetic model of the mission tests.  Small steps counts: no sweeps."""
from __future__ import annotations

import math

import numpy as np
import pytest

from motor_ai_sim.flight import control as ctl
from motor_ai_sim.flight import sim
from motor_ai_sim.flight.models import FlightError
from motor_ai_sim.flight.rotation import expm_so3, orthonormal_error

PROP = {"kind": "power_law", "diameter_m": 0.2, "ct": 0.1, "cp": 0.05, "rpm_max": 14000.0}


def _vehicle(**over):
    v = {"frame": {"layout": "quad_x", "arm_m": 0.12, "mass_kg": 0.6, "inertia_kgm2": [0.004, 0.004, 0.007],
                   "drag_area_m2": 0.0, "rotor_inertia_kgm2": 2.0e-6},
         "motor": {"kind": "linear", "kt_Nm_A": 0.02, "r_ohm": 0.05, "i_max_A": 40.0, "rpm_max": 14000.0},
         "propeller": PROP, "battery": {"chemistry": "lipo", "cells_s": 6, "capacity_ah": 5.0},
         "controller": {"avionics_W": 0.0}}
    for k, x in over.items():
        v[k] = {**v.get(k, {}), **x} if isinstance(x, dict) else x
    return v


def _mission(**over):
    m = {"duration_s": 1.0, "dt_s": 0.002, "trajectory": {"kind": "hover", "position": [0.0, 0.0, 1.0]}, "initial": {}}
    for k, x in over.items():
        m[k] = {**m.get(k, {}), **x} if isinstance(x, dict) else x
    return m


def test_expm_is_a_rotation():
    r = expm_so3(np.array([0.3, -1.2, 2.0]))
    assert orthonormal_error(r) < 1e-14 and abs(np.linalg.det(r) - 1) < 1e-14


def test_hover_trim_matches_the_curve_and_stays():
    out = sim.simulate(_vehicle(), _mission())
    tr = out["summary"]["hover_trim"]
    m = out["mass_kg"]
    assert tr["thrust_N"] * 4 == pytest.approx(m * ctl.G0)
    # T = ct rho n^2 D^4 at the reported rpm
    from motor_ai_sim import propeller as pp
    rho = pp.air_density(temp_c=15.0, altitude_m=0.0)
    n = tr["rpm"] / 60.0
    assert 0.1 * rho * n * n * 0.2 ** 4 == pytest.approx(tr["thrust_N"], rel=1e-9)
    assert out["summary"]["pos_err_max_m"] < 1e-3 and out["summary"]["max_attitude_error_psi"] < 1e-6
    assert max(out["series"]["rpm"][-1]) == pytest.approx(tr["rpm"], rel=1e-3)


def test_torque_free_body_keeps_energy_and_rotation():
    """No thrust, no motor torque, rotors free-wheeling at fixed speed: 1/2 W.J.W and |H| are constants (gyroscopic coupling)."""
    veh = sim._prepare(sim.build_vehicle(_vehicle(propeller={**PROP, "ct": 1e-9, "cp": 1e-9})))
    J = np.array([[0.004, 0, 0], [0, 0.005, 0], [0, 0, 0.007]])
    veh["J"], veh["Jinv"] = J, np.linalg.inv(J)
    n = veh["n"]
    W = np.array([3.0, 1.0, 5.0])
    y = np.concatenate([np.zeros(3), np.zeros(3), W, np.full(n, 500.0)])
    R, dt = np.eye(3), 0.0005
    e0 = 0.5 * W @ J @ W
    for _ in range(2000):
        k1, _a = sim._deriv(y, R, 20.0, veh, dt, np.zeros(n))
        k1[3:6] = 0.0
        # free-wheel: hold omega constant (the rotor torque balance is the test's input)
        k1[9:] = 0.0
        y2 = y + 0.5 * dt * k1
        k2, _a = sim._deriv(y2, R, 20.0, veh, dt, np.zeros(n)); k2[9:] = 0.0; k2[3:6] = 0.0
        y3 = y + 0.5 * dt * k2
        k3, _a = sim._deriv(y3, R, 20.0, veh, dt, np.zeros(n)); k3[9:] = 0.0; k3[3:6] = 0.0
        y4 = y + dt * k3
        k4, _a = sim._deriv(y4, R, 20.0, veh, dt, np.zeros(n)); k4[9:] = 0.0; k4[3:6] = 0.0
        wm = (y[6:9] + 2 * y2[6:9] + 2 * y3[6:9] + y4[6:9]) / 6
        R = R @ expm_so3(dt * wm)
        y = y + dt / 6 * (k1 + 2 * k2 + 2 * k3 + k4)
    W1 = y[6:9]
    assert 0.5 * W1 @ J @ W1 == pytest.approx(e0, rel=1e-6)
    h0 = J @ W + sum(2e-6 * veh["spins"][i] * 500.0 * veh["axes"][i] for i in range(n))
    h1 = R @ (J @ W1 + sum(2e-6 * veh["spins"][i] * 500.0 * veh["axes"][i] for i in range(n)))
    assert np.linalg.norm(h1 - h0) < 1e-6 * max(np.linalg.norm(h0), 1.0)
    assert orthonormal_error(R) < 1e-12


def test_recovers_from_178_degrees_upside_down():
    out = sim.simulate(_vehicle(), _mission(duration_s=2.5, initial={"tilt_deg": 178.0, "position": [0, 0, 50.0]},
                                            trajectory={"kind": "hover", "position": [0.0, 0.0, 50.0]}))
    s = out["series"]
    assert s["tilt_deg"][0] == pytest.approx(178.0, abs=0.01)
    assert s["tilt_deg"][-1] < 10.0 and out["summary"]["final_attitude_error_psi"] < 1e-3
    assert out["summary"]["orthonormality_max"] < 1e-9


def test_goto_tracks_the_reference():
    out = sim.simulate(_vehicle(), _mission(duration_s=4.0, trajectory={"kind": "goto", "from": [0, 0, 1], "to": [1.0, 0.5, 1.5], "duration_s": 2.0}))
    assert out["summary"]["final_pos_err_m"] < 0.02 and out["summary"]["pos_err_max_m"] < 0.2


def test_saturation_is_reported_when_the_motor_cannot_follow():
    weak = _vehicle(motor={"kt_Nm_A": 0.02, "r_ohm": 0.05, "i_max_A": 0.8})
    out = sim.simulate(weak, _mission(duration_s=1.0, initial={"tilt_deg": 120.0, "position": [0, 0, 5.0]},
                                      trajectory={"kind": "hover", "position": [0.0, 0.0, 5.0]}))
    assert out["summary"]["torque_limited_steps"] > 0


def test_battery_sags_and_energy_is_counted():
    out = sim.simulate(_vehicle(), _mission(duration_s=2.0))
    s = out["summary"]
    assert s["min_bus_voltage_V"] < out["series"]["V_bus"][0] + 1e-9 and s["energy_Wh"] > 0
    assert out["series"]["soc"][-1] < out["series"]["soc"][0]
    # power drawn ~ mean power * time
    assert s["energy_Wh"] == pytest.approx(s["mean_power_W"] * 2.0 / 3600.0, rel=0.02)


def test_run_is_reproducible_and_states_its_step():
    a = sim.simulate(_vehicle(), _mission(duration_s=0.5))
    b = sim.simulate(_vehicle(), _mission(duration_s=0.5))
    assert a["input_hash"] == b["input_hash"] and a["dt_s"] == 0.002 and a["series"]["x"] == b["series"]["x"]


def test_placeholders_are_marked_never_data():
    out = sim.simulate(_vehicle(), _mission(duration_s=0.1))
    assert set(out["inputs_placeholder"]) == set(sim.FRAME_KEYS)
    assert any("placeholder" in w for w in out["warnings"]) and any("static propeller data" in w for w in out["warnings"])
    veh = _vehicle()
    veh["frame_source"] = {"mass_kg": "measured"}
    assert "mass_kg" not in sim.simulate(veh, _mission(duration_s=0.1))["inputs_placeholder"]


@pytest.mark.parametrize("veh,mis,word", [
    ({"frame": {}}, {"duration_s": 1.0}, "frame"),
    (_vehicle(frame={"mass_kg": -1.0}), {"duration_s": 1.0}, "mass_kg"),
    (_vehicle(), {"duration_s": 1.0, "dt_s": 0.5}, "dt_s"),
    (_vehicle(), {"duration_s": 1e5}, "duration_s"),
    (_vehicle(), {"duration_s": 1.0, "trajectory": {"kind": "loop"}}, "kind"),
    (_vehicle(motor={"kind": "magic"}), {"duration_s": 1.0}, "motor.kind"),
    (_vehicle(frame={"inertia_kgm2": [0.0, 1.0, 1.0]}), {"duration_s": 1.0}, "inertia"),
])
def test_bad_inputs_are_refused_with_the_field(veh, mis, word):
    with pytest.raises(FlightError) as e:
        sim.simulate(veh, mis)
    assert word in str(e.value)


def test_s1_motor_adapter_reads_the_stored_map():
    from tests.test_propeller_mission import _raw
    veh = _vehicle(motor={"kind": "s1_raw", "model": _raw(), "v_ref": 22.0})
    out = sim.simulate(veh, _mission(duration_s=0.3, trajectory={"kind": "hover", "position": [0, 0, 1]}))
    assert out["motor"]["kind"] == "s1" and "TEST DIE" in out["motor"]["source"] and out["motor"]["voltage_limit_modelled"] is True
    assert out["summary"]["peak_phase_current_A"] > 0
    nov = sim.simulate(_vehicle(motor={"kind": "s1_raw", "model": _raw()}), _mission(duration_s=0.1))
    assert any("voltage limit not modelled" in w for w in nov["warnings"])


def test_api_caps_the_run_to_what_a_worker_can_hold():
    from fastapi.testclient import TestClient
    from motor_ai_sim.api import app
    r = TestClient(app).post("/api/flight/run", json={"vehicle": _vehicle(), "mission": _mission(duration_s=100.0, dt_s=0.002)})
    assert r.status_code == 422 and "exceed the limit 40000" in r.json()["detail"]


def test_api_route_runs_and_refuses():
    from fastapi.testclient import TestClient
    from motor_ai_sim.api import app
    c = TestClient(app)
    t = c.get("/api/flight/template").json()
    assert all(v == "placeholder" for v in t["vehicle"]["frame_source"].values())
    o = c.get("/api/flight/options")
    assert o.status_code == 200 and {"motors", "propellers", "chemistries", "max_steps"} <= set(o.json())
    r = c.post("/api/flight/run", json={"vehicle": _vehicle(), "mission": _mission(duration_s=0.2)})
    assert r.status_code == 200 and r.json()["schema"] == "flight-run-1"
    bad = c.post("/api/flight/run", json={"vehicle": {}, "mission": {}})
    assert bad.status_code == 422


def _s1_vehicle(**mo):
    from tests.test_propeller_mission import _raw
    return _vehicle(motor={"kind": "s1_raw", "model": _raw(), **mo})


def test_s1_map_never_returns_the_cap_as_a_computed_current():
    """Inside the accepted S1 nodes the current is a computed value, down to a standstill; beyond them the call is counted and continued along the
    last slope - never answered with the current cap."""
    from motor_ai_sim.flight.models import S1Motor
    from tests.test_propeller_mission import _raw
    m = S1Motor(_raw(), v_ref=22.0)
    assert m.nodes_refused > 0 and sum(m.refusals.values()) == m.nodes_refused and m.summary()["map_refusals"] == m.refusals      # the synthetic model refuses its hot corner
    q_top = m._rows[0][-1][0]
    for omega in (0.0, 5.0, 100.0):
        for frac in (0.0, 0.3, 0.9, 1.0):
            e = m.electrical(omega, frac * q_top, 22.0)
            assert e["extrapolated"] is False and 0.0 <= e["I_phase_A"] < m.i_max, (omega, frac, e)
            assert e["P_elec_W"] >= frac * q_top * omega - 1e-9
    assert m.extrapolated_calls == 0
    lo, hi = m.electrical(0.0, 0.01 * q_top, 22.0), m.electrical(0.0, 0.9 * q_top, 22.0)
    assert hi["I_phase_A"] > lo["I_phase_A"] > 0                                         # the current follows the torque at a standstill
    beyond = m.electrical(0.0, 3.0 * q_top, 22.0)
    top = m.electrical(0.0, q_top, 22.0)
    assert beyond["extrapolated"] is True and m.extrapolated_calls == 1
    assert top["I_phase_A"] < beyond["I_phase_A"] <= m.i_max                              # continued along the slope, bounded by the cap, not equal to it by default
    assert beyond["I_phase_A"] != m.i_max or 3.0 * q_top * (top["I_phase_A"] / q_top) >= m.i_max


def test_the_run_reports_extrapolated_map_steps():
    out = sim.simulate(_s1_vehicle(v_ref=22.0), _mission(duration_s=0.3))
    assert "map_extrapolated_steps" in out["summary"] and out["summary"]["map_extrapolated_steps"] == 0
    assert not any("extrapolated" in w for w in out["warnings"])
    assert out["motor"]["regeneration_modelled"] is False


def test_s1_electrical_refuses_speed_above_the_cap_without_a_held_value():
    from motor_ai_sim.flight.models import S1Motor
    from tests.test_propeller_mission import _raw
    motor = S1Motor(_raw(), v_ref=22.0)
    last = motor.electrical(motor.rpm_max * math.pi / 30.0, 0.01, 22.0)
    missing = motor.electrical(1.01 * motor.rpm_max * math.pi / 30.0, 0.01, 22.0)
    assert last["P_elec_W"] is not None
    assert missing == {"I_phase_A": None, "P_elec_W": None, "P_loss_W": None,
                       "extrapolated": True, "reason": "voltage"}
    assert motor.max_torque(1.01 * motor.rpm_max * math.pi / 30.0, 22.0) is None
    assert motor.summary()["angle_unverified"] is True


def test_a_demand_above_the_reachable_speed_is_held_at_it_and_counted():
    """A bus voltage too low for the hover: the flight runs to its end, no rotor passes the reachable speed, and the run says so."""
    ref = sim.simulate(_s1_vehicle(v_ref=22.0), _mission(duration_s=0.3))
    assert ref["summary"]["speed_unreached_steps"] == 0
    from motor_ai_sim.flight.models import S1Motor
    from tests.test_propeller_mission import _raw
    top = S1Motor(_raw(), v_ref=22.0)
    hover = max(max(r) for r in ref["series"]["rpm"])
    v_ref = ref["series"]["V_bus"][0] * top._rpm[-1] / hover * 1.1                       # the hover speed now lies about 10 % above the reachable one
    out = sim.simulate(_s1_vehicle(v_ref=v_ref), _mission(duration_s=0.3))
    assert out["summary"]["speed_unreached_steps"] > 0
    assert any("in %d step(s)" % out["summary"]["speed_unreached_steps"] in w for w in out["warnings"])
    assert out["series"]["rpm"][-1][0] < hover
    assert None not in out["series"]["P_elec_W"][-1]


def test_s1_speed_curve_ends_at_an_unusable_interior_row(monkeypatch):
    from motor_ai_sim.flight.models import S1Motor
    from tests.test_propeller_mission import _raw
    original = S1Motor._max_torque_rpm
    monkeypatch.setattr(S1Motor, "_max_torque_rpm",
                        lambda self, rpm: None if rpm >= self.rpm_max / 2 else original(self, rpm))
    motor = S1Motor(_raw(), v_ref=22.0)
    assert motor._rpm[-1] < motor.rpm_max / 2
    missing = motor.electrical(motor.rpm_max * math.pi / 30.0 * 0.75, 0.01, 22.0)
    assert missing["P_elec_W"] is None and missing["reason"] == "loss_data"


def test_a_mission_motor_is_resolved_like_the_mission_tab_and_an_estimate_is_labelled(monkeypatch):
    from motor_ai_sim import propeller_mission_api as pma
    from motor_ai_sim.routes import flight as rf
    from motor_ai_sim.routes import propellers as rp
    from tests.test_propeller_mission import _raw
    raw = {**_raw(), "estimate": {"label": "estimate from stored duties, not an S1 model"}}
    seen = {}

    def fake(cfg, cards, access):
        seen.update(cfg["motor"])
        return raw, {"kind": "duties", "name": "TEST DIE L1"}
    monkeypatch.setattr(pma, "resolve_motor", fake)
    monkeypatch.setattr(rp, "_mission_cards", lambda a: [])
    monkeypatch.setattr(rp, "_mission_access", lambda a: {})
    veh = rf._resolve_motor(_vehicle(motor={"kind": "mission", "die": "TEST DIE", "config": "L1", "motor_kind": "duties", "v_ref": 22.0}), None)
    assert seen == {"die": "TEST DIE", "config": "L1", "source": "duties"} and veh["motor"]["kind"] == "s1_raw" and veh["motor"]["v_ref"] == 22.0
    out = sim.simulate(veh, _mission(duration_s=0.2))
    assert out["motor"]["estimate"] and any("motor model is an estimate" in w for w in out["warnings"])
    assert rf._resolve_motor(_vehicle(), None)["motor"]["kind"] == "linear"                # other kinds pass untouched


def test_options_leave_out_other_applications_grey_what_a_run_refuses_and_never_guess(monkeypatch):
    from motor_ai_sim import duty_results as dr
    from motor_ai_sim import propeller_mission_api as pma
    from motor_ai_sim.routes import family as fam
    from motor_ai_sim.routes import flight as rf
    from motor_ai_sim.routes import propellers as rp
    rows = [{"die": "A", "config": "c1", "id": None, "name": "A c1", "kind": "s1"}, {"die": "B", "config": "c2", "id": None, "name": "B c2", "kind": "s1"},
            {"die": "C", "config": "c3", "id": None, "name": "C c3", "kind": "duties"}, {"die": None, "config": None, "id": "card1", "name": "card", "kind": "estimate",
                                                                                        "reason": "no Kv (no-load EMF) in the stored passport"},
            {"die": "D", "config": "c4", "id": None, "name": "D c4", "kind": "duties"}]
    docs = {("A", "c1"): {"applications": ["propeller"]}, ("B", "c2"): {"applications": ["robot"]}, ("C", "c3"): {}, ("D", "c4"): {"applications": ["propeller"]}}
    monkeypatch.setattr(pma, "motor_entries", lambda cards, access: rows)
    monkeypatch.setattr(rp, "_mission_cards", lambda a: [])
    monkeypatch.setattr(rp, "_mission_access", lambda a: {})
    monkeypatch.setattr(fam, "config_doc", lambda die, cfg: docs.get((die, cfg)))
    monkeypatch.setattr(dr, "get", lambda die, cfg: {} if die == "C" else {"x": {}})
    out = rf.get_options(None, {})
    names = [m["name"] for m in out["motors"]]
    assert names == ["A c1", "D c4", "C c3", "card"]                                   # the propeller ones first, the unclassified ones after; the robot one is out
    by = {m["name"]: m for m in out["motors"]}
    assert by["A c1"]["application"] == "propeller" and by["C c3"]["application"] is None and by["A c1"]["unusable"] is None
    assert by["C c3"]["unusable"] == "no stored duties for this configuration"
    assert by["D c4"]["unusable"] and "fewer than two stored coupled duties" in by["D c4"]["unusable"]     # the run's own refusal, shown before the run
    assert by["card"]["unusable"] == "no Kv (no-load EMF) in the stored passport"
    assert out["motor_filter"] == {"field": "configuration applications", "propeller": 2, "not_set": 2, "left_out": 1}


def test_the_peak_current_never_includes_an_extrapolated_step():
    from motor_ai_sim.flight.models import S1Motor
    from tests.test_propeller_mission import _raw
    m = S1Motor(_raw(), v_ref=22.0)
    q_top = m._rows[0][-1][0]
    ok = m.electrical(0.0, q_top, 22.0)
    ext = m.electrical(0.0, 4.0 * q_top, 22.0)
    assert ok["extrapolated"] is False and ext["extrapolated"] is True
    out = sim.simulate(_s1_vehicle(v_ref=22.0, ), _mission(duration_s=0.3))
    s = out["summary"]
    assert "peak_phase_current_extrapolated_A" in s and (s["peak_phase_current_extrapolated_A"] is None) == (s["map_extrapolated_steps"] == 0)


def test_the_motor_source_is_readable_text_without_a_file_name():
    from motor_ai_sim.flight.models import S1Motor
    from tests.test_propeller_mission import _raw
    raw = {**_raw(), "source": {"kind": "full v1 passport", "file": "passport_L12.json", "snapshot_sha256": "67f8abcdef0123", "store_variant": "si_48k"}}
    m = S1Motor(raw, v_ref=22.0)
    assert "passport_L12" not in m.source and "{" not in m.source and "full v1 passport" in m.source and "si_48k" in m.source and "#67f8abcd" in m.source


def _own_vector():
    from motor_ai_sim import propeller_design as pd
    from motor_ai_sim import propeller_mission as pm
    return pm.helix_vector(pd.seed_vector(pm.mission_design(), 12, 2), 12.0, 0.35, 1.0, 2)


def test_a_blade_geometry_propeller_flies_in_axial_inflow_and_a_climb_needs_more_rpm():
    from motor_ai_sim import propeller_axial as pa
    from motor_ai_sim.flight.models import AxialPropeller
    pr = AxialPropeller(_own_vector(), 1.225, 15.0)
    om = 4000.0 * 2 * math.pi / 60.0
    assert pr.inflow_modelled and pr.thrust(om, 0.0) > pr.thrust(om, 5.0) > 0                    # thrust falls with the inflow speed
    ref = pa.axial_point(_own_vector(), 4000.0, 0.0, rho=1.225)
    assert pr.thrust(om, 0.0) == pytest.approx(ref["thrust_N"], rel=0.03) and pr.torque(om, 0.0) == pytest.approx(ref["torque_Nm"], rel=0.03)
    t = 0.5 * pr.thrust(om, 0.0)
    assert pr.omega_for_thrust(t, 6.0) > pr.omega_for_thrust(t, 0.0)


def test_a_climb_run_with_a_blade_propeller_states_the_axial_basis():
    veh = _vehicle(propeller={"vector": _own_vector(), "rpm_max": 12000.0}, frame={"mass_kg": 0.3, "inertia_kgm2": [0.002, 0.002, 0.003], "arm_m": 0.1})
    veh["propeller"] = {"vector": _own_vector(), "rpm_max": 12000.0}
    out = sim.simulate(veh, _mission(duration_s=2.0, trajectory={"kind": "goto", "from": [0, 0, 1], "to": [0, 0, 4], "duration_s": 1.5}))
    assert out["propeller"]["inflow_modelled"] is True and out["propeller"]["axial_only"] is True
    assert any("AXIAL inflow only" in w for w in out["warnings"]) and not any("static propeller data" in w for w in out["warnings"])
    assert out["summary"]["final_pos_err_m"] < 0.3


def test_a_long_mission_is_a_queue_job_with_the_same_result_shape(monkeypatch, tmp_path):
    from motor_ai_sim import workspace
    from motor_ai_sim.flight import runs
    monkeypatch.setattr(workspace, "root", lambda: tmp_path)
    out = runs.start_run(_vehicle(), _mission(duration_s=0.4), background=False)
    assert out["run_id"].startswith("flt-") and out["total"] == 200
    done = runs.get_run(out["run_id"])
    assert done["status"] == "done" and done["run"]["schema"] == "flight-run-1" and done["run"]["steps"] == 200
    assert [r["run_id"] for r in runs.list_runs()["runs"]] == [out["run_id"]]
    assert runs.delete_run(out["run_id"])["deleted"] is True
    with pytest.raises(runs.RunProblem):
        runs.get_run(out["run_id"])
    with pytest.raises(runs.RunProblem):
        runs.get_run("../etc")
    with pytest.raises(runs.RunProblem) as e:
        runs.start_run(_vehicle(), _mission(duration_s=3000.0, dt_s=0.0001))
    assert e.value.status == 422


def test_a_stopped_batch_run_is_stored_as_stopped(monkeypatch, tmp_path):
    from motor_ai_sim import jobs
    from motor_ai_sim import workspace
    from motor_ai_sim.flight import runs
    monkeypatch.setattr(workspace, "root", lambda: tmp_path)
    monkeypatch.setattr(jobs, "is_cancelled", lambda rid: True)
    out = runs.start_run(_vehicle(), _mission(duration_s=3.0), background=False)
    assert runs.get_run(out["run_id"])["status"] == "stopped"


def test_mission_map_voltage_defaults_and_explicit_value_wins(monkeypatch):
    from motor_ai_sim import propeller_mission_api as pma
    from motor_ai_sim.routes import flight as rf
    from motor_ai_sim.routes import propellers as rp
    from tests.test_propeller_mission import _raw
    raw = {**_raw(), "voltage": {"v_dc_grid": 44.0}}
    monkeypatch.setattr(pma, "resolve_motor", lambda *_: (raw, {"kind": "s1", "name": "Test map"}))
    monkeypatch.setattr(rp, "_mission_cards", lambda _: [])
    monkeypatch.setattr(rp, "_mission_access", lambda _: {})
    base = {"kind": "mission", "die": "TEST DIE", "config": "L1"}
    resolved = rf._resolve_motor(_vehicle(motor=base), None)
    assert resolved["motor"]["v_ref"] == 44.0
    assert rf._resolve_motor(_vehicle(motor={**base, "v_ref": 22.0}), None)["motor"]["v_ref"] == 22.0
    from motor_ai_sim.flight.models import S1Motor
    motor = S1Motor(resolved["motor"]["model"], v_ref=resolved["motor"]["v_ref"])
    assert motor.speed_limit(22.0) == pytest.approx(motor.speed_limit(44.0) / 2)


def test_raw_model_caller_still_has_no_implicit_voltage_limit():
    from tests.test_propeller_mission import _raw
    raw = {**_raw(), "voltage": {"v_dc_grid": 44.0}}
    out = sim.simulate(_vehicle(motor={"kind": "s1_raw", "model": raw}), _mission(duration_s=0.1))
    assert out["motor"]["voltage_limit_modelled"] is False
    assert any("voltage limit not modelled" in warning for warning in out["warnings"])


@pytest.mark.parametrize("kind,card_id", [("estimate", "card1"), ("duties", None)])
def test_mission_estimate_without_map_voltage_keeps_warning(monkeypatch, kind, card_id):
    from motor_ai_sim import propeller_mission_api as pma
    from motor_ai_sim.routes import flight as rf
    from motor_ai_sim.routes import propellers as rp
    from tests.test_propeller_mission import _raw
    raw = {**_raw(), "voltage": {}, "estimate": {"label": "estimated motor"}}
    monkeypatch.setattr(pma, "resolve_motor", lambda *_: (raw, {"kind": kind, "name": "Test estimate"}))
    monkeypatch.setattr(rp, "_mission_cards", lambda _: [])
    monkeypatch.setattr(rp, "_mission_access", lambda _: {})
    pick = {"kind": "mission", "die": "TEST DIE", "config": "L1", "motor_kind": kind}
    if card_id:
        pick["card_id"] = card_id
    resolved = rf._resolve_motor(_vehicle(motor=pick), None)
    assert "v_ref" not in resolved["motor"]
    out = sim.simulate(resolved, _mission(duration_s=0.1))
    assert any("voltage limit not modelled" in warning for warning in out["warnings"])


def test_direct_and_batch_routes_resolve_map_voltage(monkeypatch):
    from motor_ai_sim import propeller_mission_api as pma
    from motor_ai_sim.flight import runs
    from motor_ai_sim.routes import flight as rf
    from motor_ai_sim.routes import propellers as rp
    from tests.test_propeller_mission import _raw
    raw = {**_raw(), "voltage": {"v_dc_grid": 44.0}}
    monkeypatch.setattr(pma, "resolve_motor", lambda *_: (raw, {"kind": "s1", "name": "Test map"}))
    monkeypatch.setattr(rp, "_mission_cards", lambda _: [])
    monkeypatch.setattr(rp, "_mission_access", lambda _: {})
    monkeypatch.setattr(sim, "simulate", lambda vehicle, mission, **_: vehicle["motor"]["v_ref"])
    monkeypatch.setattr(runs, "start_run", lambda vehicle, mission: {"v_ref": vehicle["motor"]["v_ref"]})
    body = {"vehicle": _vehicle(motor={"kind": "mission", "die": "TEST DIE", "config": "L1"}), "mission": _mission()}
    assert rf.run(body, None, {}) == 44.0
    assert rf.start_batch_run(body, None, {})["v_ref"] == 44.0


def test_options_voltage_uses_last_model_layer_and_cached_scalar(monkeypatch, tmp_path):
    import json
    from motor_ai_sim import duty_results as dr
    from motor_ai_sim import propeller_mission_api as pma
    from motor_ai_sim import propeller_s1 as s1
    from motor_ai_sim.routes import family as fam
    from motor_ai_sim.routes import flight as rf
    from motor_ai_sim.routes import propellers as rp
    roots = [tmp_path / "repo", tmp_path / "shared"]
    for root, value in zip(roots, (30.0, 44.0)):
        folder = root / "Test die"
        folder.mkdir(parents=True)
        (folder / "Map.json").write_text(json.dumps({"voltage": {"v_dc_grid": value}}), encoding="utf-8")
    monkeypatch.setattr(s1, "model_dirs", lambda: roots)
    monkeypatch.setattr(s1, "load_model", lambda *_: pytest.fail("options must not load a model"))
    monkeypatch.setattr(pma, "motor_entries", lambda *_: [
        {"die": "Test die", "config": "Map", "id": None, "name": "Test map", "kind": "s1"},
        {"die": None, "config": None, "id": "card", "name": "Test card", "kind": "estimate"},
        {"die": "Test die", "config": "Duty", "id": None, "name": "Test duty", "kind": "duties"}])
    monkeypatch.setattr(rp, "_mission_cards", lambda _: [])
    monkeypatch.setattr(rp, "_mission_access", lambda _: {})
    monkeypatch.setattr(fam, "config_doc", lambda *_: {})
    monkeypatch.setattr(dr, "get", lambda *_: {})
    rf._cached_model_voltage.cache_clear()
    rows = rf.get_options(None, {})["motors"]
    assert {m["name"]: m["map_bus_v"] for m in rows} == {"Test map": 44.0, "Test card": None, "Test duty": None}
    first = rf._cached_model_voltage.cache_info()
    assert first.misses == 1
    rf.get_options(None, {})
    assert rf._cached_model_voltage.cache_info().hits == first.hits + 1
    model_path = roots[-1] / "Test die" / "Map.json"
    model_path.write_text(json.dumps({"voltage": {"v_dc_grid": 22.0, "note": "changed"}}), encoding="utf-8")
    assert next(m for m in rf.get_options(None, {})["motors"] if m["kind"] == "s1")["map_bus_v"] == 22.0
    assert rf._entry_map_voltage("..", "Map") is None
    assert rf._entry_map_voltage("Test die", "../Map") is None
    for value in (0, -1, True, "44", float("inf")):
        model_path.write_text(json.dumps({"voltage": {"v_dc_grid": value, "note": "changed again"}}), encoding="utf-8")
        assert rf._entry_map_voltage("Test die", "Map") is None
