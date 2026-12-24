"""A re-save changes what it says it changes and nothing else (results review, 2026-12-24).

* a key the save does not know (``duty_class`` / ``continuous_source`` of a saved continuous point) stays on the duty;
* a re-saved duty keeps its place: without a named default "the first duty" is what the catalogue shows;
* settings saved alone do not give the stored numbers a new build stamp;
* a small motor's power and torque keep their digits;
* a result that is not a finite number is refused: stored, it made the whole catalogue answer unreadable.
"""
from __future__ import annotations

import pytest
import yaml
from fastapi import HTTPException

from motor_ai_sim.routes import family as fam

DIE, CFG = "TEST 40 die", "L12"
GEO = {"stator_diameter": 40.0, "num_seg": 4, "num_slots_per_segment": 3, "num_poles_per_segment": 7, "motor_length": 12}
CLASS = {"duty_class": "continuous", "continuous_source": {"duty": "peak", "verified": True}, "someone_elses_key": {"a": 1}}


@pytest.fixture
def motor(tmp_path, monkeypatch):
    root = tmp_path / "dies"
    (root / DIE).mkdir(parents=True)
    (root / DIE / "die.yaml").write_text(yaml.safe_dump({"name": DIE, "locked": False, "geometry": GEO}, sort_keys=False), encoding="utf-8")

    def write(*duties, **cfg):
        (root / DIE / f"{CFG}.yaml").write_text(yaml.safe_dump({
            "name": CFG, "die": DIE, "role": "motor", "geometry_overrides": {"motor_length": 12, "wire_height": 0.5},
            "winding": {"connection": "4S", "star_delta": "star"}, "materials": {"magnet": "N45SH"}, **cfg,
            "duties": list(duties)}, sort_keys=False), encoding="utf-8")

    monkeypatch.setattr(fam, "_DIES_DIR", root)
    monkeypatch.setattr(fam, "_CTX_FILE", tmp_path / ".family_context.json")
    monkeypatch.setattr(fam, "_acting_account", lambda *_a, **_k: ("A", "a@example.com"))
    monkeypatch.setattr(fam, "may_see_die", lambda *_a, **_k: True)
    monkeypatch.setattr(fam, "_live_cfg", lambda: {})
    return write, lambda: yaml.safe_load((root / DIE / f"{CFG}.yaml").read_text(encoding="utf-8"))


def _entry(name, amps=10.0, **kw):
    return {"name": name, "mode": "motor", "saved_at": "2026-12-01T10:00:00", "current_arms": amps, "rpm": 3000.0,
            "gamma_deg": 0.0, "note": "", **kw}


def _save(name, amps=10.0, **kw):
    return fam.upsert_duty(fam.DutyCreate(die=DIE, config=CFG, duty=fam.DutySpec(
        name=name, mode="motor", current_arms=amps, rpm=3000.0, gamma_deg=0.0, **kw)), _w={})


def _duty(doc, name):
    return next(d for d in doc["duties"] if d["name"] == name)


def test_a_key_the_save_does_not_know_stays(motor):
    write, read = motor
    write(_entry("rated", **CLASS))
    _save("rated", note="checked")
    d = _duty(read(), "rated")
    assert d["note"] == "checked"
    assert {k: d[k] for k in CLASS} == CLASS


def test_the_statement_continuous_point_goes_with_its_point(motor):
    write, read = motor
    write(_entry("rated", **CLASS))
    _save("rated", amps=14.0)
    d = _duty(read(), "rated")
    assert "duty_class" not in d and "continuous_source" not in d
    assert d["someone_elses_key"] == {"a": 1}


def test_a_re_saved_duty_keeps_its_place_and_the_default_does_not_jump(motor):
    write, read = motor
    write(_entry("cruise"), _entry("climb", 20.0))
    before = fam.config_default_duty(read())
    _save("cruise", note="again")
    assert [d["name"] for d in read()["duties"]] == ["cruise", "climb"]
    assert fam.config_default_duty(read()) == before == "cruise"
    _save("dash", 30.0)
    assert [d["name"] for d in read()["duties"]] == ["cruise", "climb", "dash"]


def test_settings_alone_do_not_make_an_older_builds_numbers_current(motor):
    write, read = motor
    run = {"recorded_at": "2026-12-01T10:00:00", "build_sig": "0ld0ld0ld0ld", "computed_at": "2026-12-01T09:59:00",
           "settings": {"sim.stepsPP": 48}, "summary": {"rpm": 3000.0, "I_phase_rms_A": 10.0, "drive": "current", "P_loss_total_W": 80.0}}
    write(_entry("rated", mesh={"sim.stepsPP": 48}, summary=run["summary"], runs={"current": run}))
    _save("rated", mesh={"sim.stepsPP": 96})
    d = _duty(read(), "rated")
    assert d["mesh"] == {"sim.stepsPP": 96}                 # the definition of the next run
    assert d["runs"]["current"] == run                      # the numbers keep the stamp, the time and the settings of their solve
    row = fam._build_config_row({"geometry": GEO}, read(), CFG, {})["duties"][0]["runs"][0]
    assert row["stale"] is True
    _save("rated", mesh={"sim.stepsPP": 96}, summary={**run["summary"], "P_loss_total_W": 81.0})      # new numbers: a new stamp
    now = _duty(read(), "rated")["runs"]["current"]
    assert now["build_sig"] != run["build_sig"] and now["settings"] == {"sim.stepsPP": 96}


@pytest.mark.parametrize("value,stored", [(0.0063, 0.0063), (0.12534, 0.1253), (0.88052, 0.8805), (3.3949, 3.395), (33.0797, 33.08),
                                          (252.0923, 252.09), (-3.3949, -3.395), (0.0, 0.0)])
def test_a_small_motor_keeps_four_digits(motor, value, stored):
    write, read = motor
    write(_entry("rated"))
    _save("rated", torque_nm=value, power_kw=value)
    d = _duty(read(), "rated")
    assert d["torque_nm"] == pytest.approx(stored, abs=1e-12) and d["power_kw"] == pytest.approx(stored, abs=1e-12)


def test_a_result_that_is_not_a_number_is_refused(motor):
    write, read = motor
    write(_entry("rated"))
    before = read()
    for bad in (float("nan"), float("inf")):
        with pytest.raises(HTTPException) as e:
            fam.record_duty_result(fam.DutyResult(die=DIE, config=CFG, duty="rated", result={"efficiency_pct": bad}), _w={})
        assert e.value.status_code == 422
    assert read() == before


def test_the_steps_of_a_run_are_the_steps_it_was_solved_with(motor):
    write, read = motor
    write(_entry("rated", summary={"rpm": 3000.0}, runs={"current": {
        "settings": {"sim.stepsPP": 48, "mesh.gapLayers": 1}, "summary": {"n_steps_per_period": 108, "gap_layers_effective": 2}}}),
          _entry("old", runs={"current": {"settings": {"sim.stepsPP": 48, "mesh.gapLayers": 1}, "summary": {"rpm": 3000.0}}}))
    rows = {d["name"]: d["runs"][0] for d in fam._build_config_row({"geometry": GEO}, read(), CFG, {})["duties"]}
    assert (rows["rated"]["steps"], rows["rated"]["gap_layers"]) == (108, 2)
    assert (rows["old"]["steps"], rows["old"]["gap_layers"]) == (48, 1)
