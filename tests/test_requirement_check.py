"""The specification beside the computed values of a motor: the verdicts of the report, on the figures of the project page.  All numbers are made up."""
from __future__ import annotations

import pytest

from motor_ai_sim import report_customer as RC
from motor_ai_sim.development import requirement_check as Q


def _draft(**fields):
    base = {
        "key_points": [{"row_id": "a", "name": "Cruise", "torque_Nm": 3.2, "speed_rpm": 2500, "duration_s": "continuous"},
                       {"row_id": "b", "name": "Take-off", "torque_Nm": 6.8, "speed_rpm": 1500, "duration_s": 3}],
        "1_6": {"maximum_rpm": 4000}, "1_7": 90, "1_8": {"torque_ripple_pct_pkpk": 5},
        "2_1": {"supply_type": "battery", "voltage_min_V": 39, "voltage_nominal_V": 48, "voltage_max_V": 54.6},
        "2_6": {"continuous_Arms": 30, "peak_Arms": 60},
        "4_1": {"outer_diameter_mm": 90}, "4_2": {"active_mass_kg": 0.65},
    }
    base.update(fields)
    return {"fields": {k: {"value": v, "status": "filled"} for k, v in base.items() if v is not None}}


def _point(duty, rpm, torque, amps, *, eff=91.0, ripple=4.0, v=36.0, mass=0.58, stored=None, steps=96, mode="motor"):
    return {"duty": duty, "has_result": True, "steps": steps, "stored": stored or {},
            "operating_point": {"rpm": rpm, "current_arms": amps, "mode": mode},
            "comparison": {"torque_nm": torque, "power_w": torque * rpm * 3.141592653589793 / 30, "efficiency_pct": eff, "ripple_pct": ripple, "v_line_peak_v": v, "mass_kg": mass, "mass_partial": True}}


def _motor(*points, **more):
    return {"points": list(points), "diameter_mm": 80, "stack_mm": 15, "winding_c": 180, "winding_peak_c": 200, **more}


GOOD = (_point("cruise", 2500, 3.4, 26.5), _point("peak", 1500, 7.1, 61.0, eff=84.6, v=36.2), _point("fast", 4000, 0.1, 1.0, eff=None, v=38.0))


def _check(draft=None, motor=None):
    spec = Q.requirements(draft or _draft(), "v3")
    return spec, Q.judge(spec, motor or _motor(*GOOD))


def test_every_stated_requirement_has_a_row_in_the_groups_of_the_page():
    spec, res = _check()
    assert [r["id"] for r in spec["rows"]] == ["torque:a", "torque:b", "max_speed", "efficiency", "ripple", "line_voltage", "current_cont", "current_peak",
                                               "held:a", "held:b", "overspeed", "diameter", "mass_active", "power_mass"]
    assert set(res["cells"]) == {r["id"] for r in spec["rows"]} and {r["group"] for r in spec["rows"]} == set(Q.GROUPS)
    assert not any(k.startswith("_") for r in Q.public(spec)["rows"] for k in r) and Q.public(spec)["source"] == "v3"


def test_met_or_not_and_by_how_much():
    c = _check()[1]["cells"]
    assert c["torque:a"]["state"] == "met" and c["torque:a"]["delta"] == pytest.approx(6.25) and c["torque:a"]["duty"] == "cruise"
    assert c["torque:b"]["state"] == "met" and c["max_speed"]["state"] == "met" and c["line_voltage"]["state"] == "met"
    assert c["efficiency"] == {"state": "not_met", "value": 84.6, "delta": pytest.approx(-5.4), "delta_unit": "abs", "duty": "peak"}   # the worst of the key points
    assert c["current_peak"]["state"] == "not_met" and c["current_cont"]["state"] == "met" and c["ripple"]["state"] == "met"
    weak = _check(motor=_motor(_point("cruise", 2500, 2.7, 26.5)))[1]["cells"]
    assert weak["torque:a"]["state"] == "not_met" and weak["torque:a"]["delta"] == pytest.approx(-15.625)


def test_nothing_is_guessed():
    c = _check()[1]["cells"]
    assert c["held:a"]["state"] == c["held:b"]["state"] == c["overspeed"]["state"] == "not_computed"
    slow = _check(motor=_motor(GOOD[0]))[1]["cells"]
    assert slow["torque:b"]["state"] == "not_computed" and slow["max_speed"] == {"state": "not_computed", "reason": "speed_not_computed"}
    assert c["diameter"]["state"] == "open" and c["diameter"]["note"] == "active_part"       # 80 mm of the active part says nothing about the housing
    assert _check(motor=_motor(*GOOD, diameter_mm=95))[1]["cells"]["diameter"]["state"] == "not_met"
    left_open = _check(_draft(**{"1_8": None, "1_7": None}))[1]["cells"]
    assert left_open["ripple"] == {"state": "open", "value": 4.0, "duty": "cruise"} and left_open["efficiency"]["state"] == "open"
    assert Q.requirements({"fields": {}})["rows"] == [] and Q.requirements(None)["rows"] == []


def test_power_per_mass_is_a_figure_on_one_mass_and_says_which():
    c = _check()[1]["cells"]["power_mass"]
    assert c["state"] == "open" and c["note"] == "active_part_only"
    assert c["value"] == pytest.approx(3.4 * 2500 * 3.14159265 / 30 / 0.58 / 1000) and c["value2"] == pytest.approx(7.1 * 1500 * 3.14159265 / 30 / 0.58 / 1000)
    whole = [_point("cruise", 2500, 3.4, 26.5, mass=0.9), _point("peak", 1500, 7.1, 61)]
    whole[0]["comparison"]["mass_partial"] = False
    both = _check(motor=_motor(*whole))[1]["cells"]["power_mass"]                       # one mass for both, never one of each
    assert "note" not in both and both["value2"] == pytest.approx(7.1 * 1500 * 3.14159265 / 30 / 0.9 / 1000)
    assert _check(motor=_motor(GOOD[0]))[1]["cells"]["power_mass"]["value2"] is None
    assert _check(motor=_motor())[1]["cells"]["power_mass"] == {"state": "not_computed"}


def test_a_row_without_a_requirement_is_not_counted_as_open():
    spec, res = _check(_draft(**{"1_7": None, "1_8": None}), _motor())
    missing = {k for k, c in res["cells"].items() if c["state"] == "not_computed"}
    assert {"efficiency", "ripple", "power_mass"} < missing and res["not_computed"] == len(missing) - 3


def test_a_coolant_temperature_is_not_judged_by_the_air_of_the_map():
    hot = {"thermal": {"point": {"ambient_temp": 60}}}
    air = _check(_draft(**{"3_1": {"cooling_medium": "air"}, "3_2": {"temperature_max_C": 40}}), _motor(_point("cruise", 2500, 3.4, 26.5, stored=hot)))[1]["cells"]["ambient"]
    assert air == {"state": "met", "value": 60.0, "delta": 20.0, "delta_unit": "abs"}
    liquid = _check(_draft(**{"3_1": {"cooling_medium": "liquid", "inlet_temperature_C": 40}}), _motor(_point("cruise", 2500, 3.4, 26.5, stored=hot)))
    assert liquid[1]["cells"]["ambient"] == {"state": "not_computed", "reason": "coolant_not_stated"}
    draft = _draft(**{"3_1": {"cooling_medium": "liquid", "inlet_temperature_C": 40}})
    inlet = lambda t: {"thermal": {"point": {"ambient_temp": 60}, "cooling": {"outer": {"mode": "liquid", "t_in_c": t, "t_sink_c": t + 4}, "inner": {"mode": "air", "t_in_c": 60}}}}
    cold = _check(draft, _motor(_point("cruise", 2500, 3.4, 26.5, stored=inlet(25))))[1]["cells"]["ambient"]
    assert cold == {"state": "not_met", "value": 25.0, "delta": -15.0, "delta_unit": "abs"}
    assert _check(draft, _motor(_point("cruise", 2500, 3.4, 26.5, stored=inlet(40))))[1]["cells"]["ambient"]["state"] == "met"


def _coolant_row(record):
    cols = [{"duty": "cruise", "d": {"rpm": 2500}, "em": {}, "res": {"thermal": record}}]
    return next(r for r in RC.requirements_rows({"ambient_max_c": 40.0, "thermal_medium": "liquid"}, cols, winding_limit_c=180) if r[0].startswith("Coolant inlet"))


def test_the_report_compares_a_coolant_requirement_with_the_inlet_of_the_run():
    run = {"point": {"ambient_temp": 60}, "cooling": {"outer": {"mode": "liquid", "t_in_c": 25, "t_sink_c": 29}}}
    row = _coolant_row(run)
    assert row[1] == "solved at 25 °C" and row[3] == RC.NOT_MET
    run["cooling"]["outer"]["t_in_c"] = 40
    assert _coolant_row(run)[3] == RC.MET


def test_the_report_says_not_computed_when_the_run_states_no_coolant_inlet():
    row = _coolant_row({"point": {"ambient_temp": 60}, "cooling": {"outer": {"mode": "air", "t_in_c": 60, "t_sink_c": 60}}})
    assert row[1] == "—" and row[3] == RC.NOT_COMPUTED


def test_the_active_part_is_never_weighed_as_the_complete_motor():
    both = {"active_mass_kg": 0.65, "complete_mass_kg": 0.9}
    part = _check(_draft(**{"4_2": both}))[1]
    assert part["cells"]["mass_active"]["state"] == "met" and part["cells"]["mass_complete"] == {"state": "open", "value": 0.58, "note": "active_part"}
    p = _point("cruise", 2500, 3.4, 26.5, mass=0.95)
    p["comparison"]["mass_partial"], p["mass_active_kg"] = False, 0.6
    whole = _check(_draft(**{"4_2": both}), _motor(p))[1]
    assert whole["cells"]["mass_complete"]["state"] == "not_met" and whole["cells"]["mass_active"]["value"] == 0.6 and whole["mass_kg"] == 0.95


def test_a_ripple_of_a_short_run_says_so():
    c = _check(motor=_motor(_point("cruise", 2500, 3.4, 26.5, steps=48)))[1]["cells"]
    assert c["ripple"]["note"] == "ripple_not_final"


def _s1(torque_w, limit=180):
    return {"coupled_limit": {"continuous_rating": {"limits_c": {"winding": limit}, "reference": {"rpm": 2500}, "power": {"P_shaft_W": torque_w}}}}


def _s2(seconds, limit=200):
    return {"coupled": {"time_to_limit": {"starts": {"cold": {"time_to_limit_s": seconds}}, "limits_c": {"winding": limit}}}}


def test_held_continuously_and_for_a_time_at_the_limit_of_the_configuration():
    w = 3.5 * 2 * 3.141592653589793 * 2500 / 60
    c = _check(motor=_motor(_point("cruise", 2500, 3.4, 26.5, stored=_s1(w)), _point("peak", 1500, 7.1, 61, stored=_s2(2.0))))[1]["cells"]
    assert c["held:a"]["state"] == "met" and c["held:a"]["value"] == pytest.approx(3.5) and c["held:a"]["limit_c"] == 180
    assert c["held:b"]["state"] == "not_met" and c["held:b"]["value"] == 2.0
    other = _check(motor=_motor(_point("cruise", 2500, 3.4, 26.5, stored=_s1(w, limit=155))))[1]["cells"]
    assert other["held:a"] == {"state": "not_computed", "duty": "cruise", "reason": "other_limit"}


def test_the_verdicts_are_those_of_the_report():
    """The same motor through the report's own table: a page and a report never disagree on met or not met."""
    w = 3.5 * 2 * 3.141592653589793 * 2500 / 60
    for t1, t2, v, held in ((3.4, 7.1, 36.0, 5.0), (3.4, 7.1, 39.0, 5.0), (3.19, 6.0, 41.0, 2.0), (3.1995, 6.8, 38.9, 3.0)):
        pts = (_point("cruise", 2500, t1, 26, v=v, stored=_s1(w)), _point("peak", 1500, t2, 60, v=v, stored=_s2(held)))
        spec, res = _check(motor=_motor(*pts))
        cols = [{"duty": p["duty"], "d": {"rpm": p["operating_point"]["rpm"]}, "res": p["stored"],
                 "em": {"rpm": p["operating_point"]["rpm"], "T_em_avg_Nm": p["comparison"]["torque_nm"], "V_line_peak_V": v}} for p in pts]
        table = RC.requirements_rows(RC.requirements_from_draft(_draft()), cols, winding_limit_c=180, winding_peak_limit_c=200)[1:]
        said = [("not_met" if r[3].startswith(RC.NOT_MET) else "not_computed" if r[3].startswith(RC.NOT_COMPUTED) else "met") for r in table]
        mine = [res["cells"][k]["state"] for k in ("torque:a", "held:a", "torque:b", "held:b", "line_voltage", "overspeed")]
        assert said == mine, (t1, t2, v, held)


def test_a_driven_motor_meets_no_torque_and_a_generator_is_judged_by_size():
    assert _check(motor=_motor(_point("cruise", 2500, -3.4, 26)))[1]["cells"]["torque:a"]["state"] == "not_met"
    assert _check(motor=_motor(_point("cruise", 2500, -3.4, 26, mode="generator")))[1]["cells"]["torque:a"]["state"] == "met"


def test_the_best_motor_comes_first():
    a = {"met": 8, "not_met": 0, "not_computed": 1, "mass_kg": 0.58}
    b = {"met": 6, "not_met": 3, "not_computed": 0, "mass_kg": 0.49}
    c = {"met": 8, "not_met": 0, "not_computed": 1, "mass_kg": 0.50}
    d = {"met": 8, "not_met": 0, "not_computed": 1, "mass_kg": None}
    unknown = {"met": 0, "not_met": 0, "not_computed": 9, "mass_kg": 0.1}
    assert sorted([unknown, b, d, a, c], key=Q.rank) == [c, a, d, b, unknown]


@pytest.mark.parametrize("staff", [True, False])
def test_only_staff_get_it(monkeypatch, staff):
    from motor_ai_sim.development import motors
    monkeypatch.setattr(motors.access, "is_staff", lambda user: staff)
    monkeypatch.setattr(RC, "_latest_spec_draft", lambda pid: (_draft(), "v3"))
    got = motors._requirements_for_staff({"email": "a@example.test"}, "p")
    assert (got is not None and len(got["rows"]) == 14) if staff else got is None


def test_a_broken_specification_never_fails_the_list(monkeypatch):
    from motor_ai_sim.development import motors
    monkeypatch.setattr(motors.access, "is_staff", lambda user: True)
    monkeypatch.setattr(RC, "_latest_spec_draft", lambda pid: 1 / 0)
    assert motors._requirements_for_staff({}, "p") is None
    assert motors._requirement_check({"rows": None}, "no die", {"duties": 5}, [], {}) is None
