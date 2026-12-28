"""Per-duty heat input validation and replay defaults (no thermal solve)."""
from __future__ import annotations

import pytest
from fastapi import HTTPException


def test_duty_heat_snapshot_is_normalized_to_panel_strings():
    from motor_ai_sim.routes.family import _normalize_duty_thermal_settings

    normalized = _normalize_duty_thermal_settings({
        "addedHeat": [{"name": "external heater", "W": "12.5",
                       "into": "housing"}],
        "armGWPerK": "1.25", "armTempC": 31, "heatPath": "shaft"})
    assert normalized == {
        "addedHeat": '[{"name":"external heater","W":12.5,"into":"housing"}]',
        "armGWPerK": "1.25", "armTempC": "31.0", "heatPath": "shaft"}


@pytest.mark.parametrize("snapshot", [
    {"addedHeat": [{"W": 3.0, "into": "housing"}]},
    {"addedHeat": [{"name": "bad target", "W": 3.0, "into": "somewhere"}]},
    {"armGWPerK": -1.0},
    {"armTempC": "not a temperature"},
    {"heatPath": "unknown"},
    {"unexpected": True},
])
def test_invalid_duty_heat_snapshot_is_rejected(snapshot):
    from motor_ai_sim.routes.family import _normalize_duty_thermal_settings

    with pytest.raises(HTTPException) as error:
        _normalize_duty_thermal_settings(snapshot)
    assert error.value.status_code == 422


def test_duty_replay_resets_only_new_heat_inputs_and_preserves_omitted_path():
    from motor_ai_sim.duty_thermal_settings import overlay_duty_thermal_settings

    motor = {"coolMode": "manual", "heatPath": "shaft",
             "addedHeat": '[{"name":"motor source","W":8,"into":"housing"}]',
             "armGWPerK": "2", "armTempC": "45"}
    result = overlay_duty_thermal_settings(motor, {"name": "old duty"})
    assert result["addedHeat"] == "[]"
    assert result["armGWPerK"] == "0"
    assert result["armTempC"] == ""
    assert result["heatPath"] == "shaft"
    assert result["coolMode"] == "manual"


def test_duty_replay_applies_named_sources_and_arm():
    from motor_ai_sim.duty_thermal_settings import overlay_duty_thermal_settings

    row = {"name": "duty source", "W": 17.0, "into": "shaft"}
    applied = overlay_duty_thermal_settings(
        {"heatPath": "none"}, {"thermal_settings": {
            "addedHeat": '[{"name":"duty source","W":17,"into":"shaft"}]',
            "armGWPerK": "0.5", "armTempC": "30"}})
    assert applied["addedHeat"] == '[{"name":"duty source","W":17,"into":"shaft"}]'
    assert applied["armGWPerK"] == "0.5" and applied["armTempC"] == "30"
    assert applied["heatPath"] == "none"


def test_malformed_duty_snapshot_is_refused():
    from motor_ai_sim.duty_thermal_settings import overlay_duty_thermal_settings

    with pytest.raises(ValueError, match="must be an object"):
        overlay_duty_thermal_settings(
            {}, {"thermal_settings": ["malformed"]})


@pytest.mark.parametrize("why", ["not in the catalogue", "no motor loaded", "catalogue unreadable"])
def test_a_coupled_run_of_an_unsaved_duty_runs_as_before(monkeypatch, why):
    """A duty that is not saved yet has no added heat of its own: the run goes on with the motor's cooling.
    Only a catalogue that cannot be read refuses, for then nobody knows what the duty adds."""
    from motor_ai_sim import duty_results, thermal_settings
    from motor_ai_sim.routes import coupled, family

    class Reached(Exception):
        pass

    def duties(die, cfg):
        if why == "catalogue unreadable":
            raise OSError("disk")
        return []

    def stop(settings):
        raise Reached

    monkeypatch.setattr(duty_results, "active_context", lambda: None if why == "no motor loaded" else ("D", "C", "other"))
    monkeypatch.setattr(family, "config_duties", duties)
    monkeypatch.setattr(thermal_settings, "motor_thermal_settings", lambda authorization, die=None, cfg=None: ({}, {}))
    monkeypatch.setattr(thermal_settings, "settle_application_cooling", lambda settings, authorization, **kw: (settings, None))
    monkeypatch.setattr(thermal_settings, "propeller_cooling_context_issue", lambda *a, **k: None)
    monkeypatch.setattr(thermal_settings, "cooling_issue", lambda settings: None)
    monkeypatch.setattr(thermal_settings, "cooling_fields", stop)
    monkeypatch.setattr(coupled, "_preflight", lambda *a, **k: None)
    if why == "catalogue unreadable":
        with pytest.raises(HTTPException) as error:
            coupled._run({"duty": "missing"})
        assert error.value.detail["error_code"] == "duty_thermal_settings_unavailable"
    else:
        with pytest.raises(Reached):
            coupled._run({"duty": "missing"})


def test_malformed_explicit_coupled_settings_refuse_without_duty_fallback():
    from fastapi import HTTPException
    from motor_ai_sim.routes import coupled

    with pytest.raises(HTTPException) as error:
        coupled._run({"duty": "any", "thermal_settings": ["bad"]})
    assert error.value.detail["error_code"] == "thermal_settings_invalid"


def test_coupled_route_successfully_overlays_saved_duty_then_root_overrides(monkeypatch):
    from motor_ai_sim import duty_results, run_recording, thermal_settings
    from motor_ai_sim.routes import coupled, family

    class StopAfterCooling(Exception):
        pass

    seen = []

    def stop(settings):
        seen.append(dict(settings))
        raise StopAfterCooling

    monkeypatch.setattr(duty_results, "active_context", lambda: ("D", "C", "other"))
    monkeypatch.setattr(run_recording, "suppressed", lambda: False)
    monkeypatch.setattr(family, "config_duties", lambda die, cfg: [{
        "name": "saved", "thermal_settings": {
            "addedHeat": '[{"name":"saved source","W":9,"into":"housing"}]',
            "armGWPerK": "0.25", "armTempC": "30", "heatPath": "both"}}])
    monkeypatch.setattr(thermal_settings, "motor_thermal_settings",
                        lambda authorization, die=None, cfg=None: ({
                            "coolMode": "manual", "heatPath": "shaft",
                            "addedHeat": "[]", "armGWPerK": "0",
                            "armTempC": ""}, {"source": "saved", "motor": "D|C"}))
    monkeypatch.setattr(thermal_settings, "settle_application_cooling",
                        lambda settings, authorization, **kwargs: (settings, None))
    monkeypatch.setattr(thermal_settings, "propeller_cooling_context_issue",
                        lambda *args, **kwargs: None)
    monkeypatch.setattr(thermal_settings, "cooling_issue", lambda settings: None)
    monkeypatch.setattr(thermal_settings, "cooling_fields", stop)
    monkeypatch.setattr(coupled, "_preflight", lambda *args, **kwargs: None)

    with pytest.raises(StopAfterCooling):
        coupled._run({"duty": "saved", "max_iter": 1,
                      "added_heat": [{"name": "request source", "W": 4,
                                      "into": "shaft"}],
                      "arm_g_w_per_k": 0.75, "arm_temp_c": None})
    assert len(seen) == 1
    assert seen[0]["addedHeat"] == (
        '[{"name":"request source","W":4,"into":"shaft"}]')
    assert seen[0]["armGWPerK"] == 0.75
    assert seen[0]["armTempC"] == ""
    assert seen[0]["heatPath"] == "both"

    # Explicit panel settings are the complete highest-priority block: no named
    # duty lookup occurs, and root-level values still override those fields.
    monkeypatch.setattr(family, "config_duties", lambda *args: pytest.fail(
        "explicit thermal_settings must skip saved-duty lookup"))
    with pytest.raises(StopAfterCooling):
        coupled._run({"duty": "saved", "max_iter": 1,
                      "thermal_settings": {"coolMode": "manual", "heatPath": "none",
                                           "addedHeat": "[]", "armGWPerK": "0",
                                           "armTempC": ""},
                      "added_heat": [{"name": "explicit source", "W": 2,
                                      "into": "housing"}]})
    assert len(seen) == 2
    assert seen[1]["addedHeat"] == (
        '[{"name":"explicit source","W":2,"into":"housing"}]')
    assert seen[1]["heatPath"] == "none"


@pytest.mark.parametrize("cooling, refused", [
    ({"coolMode": "air", "airSpeed": "5", "heatPath": "housing"}, True),
    ({"coolMode": "robotics", "heatPath": "shaft"}, True),
    ({"coolMode": "robotics", "heatPath": "housing"}, False),
    ({"coolMode": "robotics", "heatPath": "both"}, False)])
def test_housing_heat_needs_the_housing_path(cooling, refused):
    from motor_ai_sim.thermal_settings import cooling_issue
    heat = '[{"name":"gear","W":4,"into":"housing"}]'
    for extra in ({"addedHeat": heat}, {"armGWPerK": "0.4"}):
        said = cooling_issue({**cooling, **extra})
        assert ("housing" in said) if refused else said is None
    assert cooling_issue({**cooling, "addedHeat": '[{"name":"gear","W":4,"into":"shaft"}]'}) is None
