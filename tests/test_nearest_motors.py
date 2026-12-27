"""The motors nearest to a specification: what fits, the lightest first; then what nearly fits, the closest first.  All numbers are made up."""
from __future__ import annotations

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

from motor_ai_sim.development import motors, nearest_motors as near, requirement_check as RQ, store

ASKED = {"torque_nm": 60, "speed_rpm": 2400, "voltage_v": 240, "diameter_mm": 210, "length_mm": 90, "mass_kg": 15, "cooling": "air", "continuous": True}


def _point(torque=70.0, rpm=2400, v=200.0, kg=11.0, *, duty="cont", partial=False, cooling="air", steps=96, short=None, lasts=True, rated=False, mode="motor"):
    return {"duty": duty, "steps": steps, "cooling": cooling, "short_time_s": short, "lasts": lasts and not short, "rated": rated, "operating_point": {"rpm": rpm, "mode": mode},
            "comparison": {"torque_nm": torque, "power_w": torque * rpm / 9.5493, "efficiency_pct": 93.0, "ripple_pct": 3.0, "v_line_peak_v": v, "mass_kg": kg, "mass_partial": partial}}


def _motor(name, *points, d=180, length=60):
    return {"die": "DEMO", "config": name, "diameter_mm": d, "stack_mm": length, "disabled": False, "points": list(points)}


def _names(rows):
    return [r["config"] for r in rows]


def test_what_fits_comes_lightest_first_and_the_rest_closest_first():
    res = near.nearest(ASKED, [_motor("heavy", _point(kg=14)), _motor("light", _point(kg=10)), _motor("weak23", _point(46.2)), _motor("weak5", _point(57)),
                               _motor("volt16", _point(v=278.4, kg=16.35))])
    assert _names(res["fits"]) == ["light", "heavy"] and _names(res["nearly"]) == ["weak5", "volt16", "weak23"]
    assert res["fits"][0]["torque_margin_pct"] == pytest.approx(16.67, abs=0.01) and res["fits"][0]["missing"] == []
    assert res["fits"][0]["kw_per_kg"] == pytest.approx(70 * 2400 / 9.5493 / 10 / 1000)
    assert [m["what"] for m in res["nearly"][1]["missing"]] == ["voltage_v", "mass_kg"] and res["nearly"][1]["missing"][0]["off_pct"] == pytest.approx(16)
    assert "points" not in res["fits"][0] and "stack_mm" not in res["fits"][0]


def test_a_motor_is_shown_once_with_the_duty_that_comes_closest():
    res = near.nearest(ASKED, [_motor("a", _point(20, duty="low"), _point(66, duty="right"), _point(90, 900, duty="slow"))])
    assert [(r["config"], r["duty"]) for r in res["fits"]] == [("a", "right")] and res["nearly"] == []


def test_a_value_nobody_computed_is_no_fit():
    p = _point(); p["comparison"].pop("v_line_peak_v")
    res = near.nearest(ASKED, [_motor("novolt", p), _motor("nocool", _point(cooling=None)), _motor("weak", _point(59))])
    assert res["fits"] == [] and _names(res["nearly"])[:2] == ["novolt", "nocool"]        # nothing is known to be wrong with them
    assert res["nearly"][0]["missing"] == [{"what": "voltage_v", "unknown": True}]
    idle = _point(0.0); idle["comparison"].pop("torque_nm")
    assert near.nearest(ASKED, [_motor("idle", idle, _point(0.0), _point(-60)), _motor("none")]) == {"fits": [], "nearly": []}


def test_limits_are_those_of_the_report():
    def missing(asked=None, **kw):
        rows = near.nearest({**ASKED, **(asked or {})}, [_motor("m", _point(**kw))])
        return [m["what"] for m in (rows["fits"] + rows["nearly"])[0]["missing"]]
    assert missing(torque=59.98) == [] and missing(torque=59.9) == ["torque_nm"]
    assert missing(rpm=2399.5) == [] and missing(rpm=2300) == ["speed_rpm"]
    assert missing(v=239.9) == [] and missing(v=240) == ["voltage_v"]                       # the line voltage has to stay below the battery
    assert missing(kg=15) == [] and missing(cooling="robotics") == [] and missing(cooling="liquid") == ["cooling"]
    assert missing({"voltage_v": None, "mass_kg": None, "cooling": None}, v=900, kg=90, cooling="liquid") == []
    assert missing(torque=70, mode="generator") == [] and missing(torque=-70, mode="generator") == []


def test_a_point_that_does_not_last_and_another_cooling_come_after_every_difference():
    motor = [_motor("short", _point(short=60)), _motor("wet", _point(cooling="liquid")), _motor("far", _point(33))]
    res = near.nearest(ASKED, motor)
    assert res["fits"] == [] and _names(res["nearly"])[0] == "far" and res["nearly"][1]["missing"][0]["what"] in ("short_time", "cooling")
    assert _names(near.nearest({**ASKED, "continuous": False}, motor)["fits"]) == ["short"]


def test_a_peak_never_stands_for_a_continuous_requirement():
    unknown = _motor("m", _point(55, duty="rated", lasts=False, rated=True), _point(90, duty="peak", lasts=False))
    row = near.nearest(ASKED, [unknown])["nearly"][0]
    assert row["duty"] == "rated" and [m["what"] for m in row["missing"]] == ["torque_nm", "short_time"] and row["missing"][1]["unknown"] is True
    known = _motor("m", _point(55, duty="rated"), _point(90, duty="peak", lasts=False))
    assert near.nearest(ASKED, [known])["nearly"][0]["duty"] == "rated"
    assert near.nearest({**ASKED, "continuous": False}, [known])["fits"][0]["duty"] == "peak"


def test_far_motors_are_left_out_unless_there_are_no_closer_ones():
    close = [_motor(f"c{i}", _point(55 - i)) for i in range(4)]
    assert _names(near.nearest(ASKED, [*close, _motor("far", _point(5))])["nearly"]) == ["c0", "c1", "c2", "c3"]
    assert _names(near.nearest(ASKED, [*close[:2], _motor("far", _point(5))])["nearly"]) == ["c0", "c1", "far"]


def test_what_is_known_only_of_the_active_part_is_marked():
    row = near.nearest(ASKED, [_motor("a", _point(partial=True, steps=48))])["fits"][0]
    assert row["mass_active_only"] is True and row["ripple_final"] is False
    rows = near.nearest(ASKED, [_motor("bare", _point(kg=5, partial=True)), _motor("whole", _point(kg=12))])["fits"]
    assert _names(rows) == ["whole", "bare"]                                              # 5 kg of the active part is not a lighter motor


def _draft(**more):
    fields = {"key_points": [{"row_id": "a", "name": "Cruise", "torque_Nm": 60, "speed_rpm": 2400, "duration_s": "continuous"},
                             {"row_id": "b", "name": "Peak", "torque_Nm": 120, "speed_rpm": 1200, "duration_s": 10}],
              "2_1": {"supply_type": "battery", "voltage_min_V": 240}, "3_1": {"cooling_medium": "air"}, "4_1": {"outer_diameter_mm": 210, "length_mm": 90}, "4_2": {"complete_mass_kg": 15}, **more}
    return {"fields": {k: {"value": v, "status": "filled"} for k, v in fields.items()}}


def test_the_fields_open_with_the_specification():
    assert near.asked_from(RQ.requirements(_draft()), "air") == ASKED
    assert near.asked_from(RQ.requirements(_draft()), "underwater")["cooling"] is None
    empty = near.asked_from({"rows": []}, None)
    assert empty["torque_nm"] is None and empty["continuous"] is False


@pytest.fixture
def site(tmp_path, monkeypatch):
    from motor_ai_sim import duty_results, motor_access, report_customer
    from motor_ai_sim.routes import family
    monkeypatch.setenv("MOTRES_PROJECTS_ROOT", str(tmp_path / "projects"))
    (tmp_path / "projects").mkdir()
    store.create_project({"id": "alpha", "members": [], "linked_motors": [{"die": "DEMO", "config": "LINKED"}], "motor_history": []})
    die = tmp_path / "die"; die.mkdir()
    (die / "die.yaml").write_text(yaml.safe_dump({"geometry": {"stator_diameter": 180, "num_slots": 12, "num_poles": 14, "motor_length": 60}}), encoding="utf-8")
    for name, kg in (("A", 11.0), ("B", 9.0), ("LINKED", 8.0), ("TAKEN", 10.0), ("OLD", 7.0)):
        result = {"T_em_avg_Nm": 70.0, "P_mech_W": 17593.0, "efficiency_pct": 93.0, "v_ll_peak_v": 200.0, "mass_kg": kg}
        (die / f"{name}.yaml").write_text(yaml.safe_dump({"duties": [{"name": "cont", "duty_class": "continuous", "rpm": 2400.0, "mode": "motor", "result": result,
                                                                      "summary": {**result, "n_steps_per_period": 96, "V_line_peak_V": 200.0}}]}), encoding="utf-8")
    entry = {"name": "DEMO", "die": "DEMO", "layer": "shared", "owner": None, "dir": die}
    monkeypatch.setattr(family, "_iter_die_entries", lambda: [entry])
    monkeypatch.setattr(family, "_die_dir", lambda name: die)
    monkeypatch.setattr(motor_access, "catalog_access", lambda auth: {"is_admin": True})
    monkeypatch.setattr(motor_access, "may_see_config_file", lambda access, d, cfg, *a, **k: cfg != "OLD")     # archived: no reader sees it
    monkeypatch.setattr(duty_results, "index", lambda d, shared=False: {n: {"cont": {"thermal": {"cooling_mode": "air"}}} for n in ("A", "B", "TAKEN")})
    monkeypatch.setattr(report_customer, "_latest_spec_draft", lambda pid: (_draft(), "v1"))
    monkeypatch.setattr(motors, "_identity", lambda request: {"id": "admin", "email": "admin@example.test", "is_admin": True})
    store.save_index({"motors": {motors._key("DEMO", "TAKEN"): {"project_id": "beta", "die": "DEMO", "config": "TAKEN"}}})
    staff = {"on": True}
    monkeypatch.setattr(motors.access, "require_project", lambda request, pid, edit=False: ({"email": "a@example.test", "role": "admin"}, store.get_project(pid), None))
    monkeypatch.setattr(motors.access, "is_staff", lambda user: staff["on"])
    app = FastAPI(); app.include_router(motors.router)
    return TestClient(app), staff, die


def test_the_route_answers_from_the_specification_and_from_changed_values(site):
    client, staff, _die = site
    got = client.get("/api/projects/alpha/motors/nearest")
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["asked"] == ASKED and body["source"] == "v1"
    assert [(r["config"], r["disabled"]) for r in body["fits"]] == [("B", False), ("TAKEN", True), ("A", False)] and body["nearly"] == []       # neither the linked nor the archived one
    more = client.get("/api/projects/alpha/motors/nearest?own=1&torque_nm=100&speed_rpm=2400").json()
    assert more["fits"] == [] and more["asked"]["voltage_v"] is None and more["nearly"][0]["missing"] == [{"what": "torque_nm", "off_pct": pytest.approx(-30)}]
    assert client.get("/api/projects/alpha/motors/nearest?own=1&torque_nm=-1&speed_rpm=2400").status_code == 422
    assert client.get("/api/projects/alpha/motors/nearest?own=1&torque_nm=nan&speed_rpm=2400").status_code == 422
    assert client.get("/api/projects/alpha/motors/nearest?own=1&speed_rpm=2400").json()["fits"] == []
    staff["on"] = False
    assert client.get("/api/projects/alpha/motors/nearest").status_code == 403


def test_nothing_is_written(site):
    client, _staff, die = site
    before = {p.name: p.read_bytes() for p in die.iterdir()}
    client.get("/api/projects/alpha/motors/nearest")
    assert {p.name: p.read_bytes() for p in die.iterdir()} == before
