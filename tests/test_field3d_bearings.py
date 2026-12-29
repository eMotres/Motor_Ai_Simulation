"""Frozen bearing identity for coupled 3-D runs.

Notebook restriction: these regression tests are written but not run here.
"""
from __future__ import annotations

import json

import pytest


def test_given_machine_scopes_nested_values_and_resets_after_error(monkeypatch):
    from motor_ai_sim import mech_losses, run_target
    from motor_ai_sim.routes import family

    monkeypatch.setattr(family, "_read_ctx", lambda: {})
    monkeypatch.setattr(run_target, "job_machine", lambda: None)
    assert mech_losses.machine_bearings() == (None, None, None)
    with pytest.raises(RuntimeError):
        with mech_losses.given_machine(None, "outer", "configuration"):
            assert mech_losses.machine_bearings() == (None, "outer", "configuration")
            with mech_losses.given_machine({"A": {"card": "example"}}, "inner", "configuration"):
                assert mech_losses.machine_bearings()[1] == "inner"
            assert mech_losses.machine_bearings() == (None, "outer", "configuration")
            raise RuntimeError("restore")
    assert mech_losses.machine_bearings() == (None, None, None)


def test_given_machine_never_overrides_an_explicit_lookup(monkeypatch):
    from motor_ai_sim import mech_losses, run_target
    from motor_ai_sim.routes import family

    monkeypatch.setattr(family, "_check_name", lambda value, kind: value)
    monkeypatch.setattr(family, "_cfg_file", lambda die, cfg: "unused")
    monkeypatch.setattr(family, "_load_yaml", lambda path, kind: {"bearings": {"kind": "explicit"}})
    monkeypatch.setattr(family, "_read_ctx", lambda: {})
    monkeypatch.setattr(run_target, "job_machine", lambda: None)
    with mech_losses.given_machine({"kind": "frozen"}, "frozen", "config"):
        assert mech_losses.machine_bearings("explicit", "config") == ({"kind": "explicit"}, "explicit", "config")
        assert mech_losses.machine_bearings("partial", None) == (None, None, None)


def test_settings_and_spec_carry_frozen_assignment():
    from motor_ai_sim.field3d import settings
    from motor_ai_sim.routes import field3d

    raw = dict(settings.presets(100, 1)["quick"], solve_type="coupled", n_angles=48)
    raw["coupled"] = {"bearings": {"assignment": {"kind": "pair"}, "die": "family", "config": "variant"}}
    validated = settings.validate(raw)
    assert validated["coupled"]["bearings"]["assignment"] == {"kind": "pair"}
    spec = field3d._spec({"settings": validated, "inputs": {}, "preset": "quick", "machine": {},
                          "machine_print": "print", "capabilities": {"cost": {"coupled": "engine"}},
                          "override": {}, "geometry": {}, "materials": {}}, "motor", "run")
    assert spec["settings"]["coupled"]["bearings"] == validated["coupled"]["bearings"]


def test_named_snapshot_and_public_response_do_not_change_internal_spec(monkeypatch):
    from motor_ai_sim import mech_losses, construction_privacy
    from motor_ai_sim.routes import field3d

    monkeypatch.setattr(mech_losses, "machine_bearings", lambda die, cfg: ({"thermal_path": {"level": "high"}}, die, cfg))
    frozen = field3d._coupled_bearings({"die": "family", "config": "variant"})
    assert frozen["assignment"]["thermal_path"]["level"] == "high"
    settings = {"coupled": {"bearings": frozen, "thermal_settings": {"ambient": 20}}}
    monkeypatch.setattr(construction_privacy, "may_see_full_construction", lambda authorization=None: False)
    public = field3d._public_settings(settings)
    assert "bearings" not in public["coupled"]
    assert settings["coupled"]["bearings"] == frozen
    monkeypatch.setattr(construction_privacy, "may_see_full_construction", lambda authorization=None: True)
    assert field3d._public_settings(settings)["coupled"]["bearings"] == frozen


@pytest.mark.parametrize("named", [False, True])
def test_plan_replaces_client_bearings_with_named_snapshot(monkeypatch, named):
    from motor_ai_sim.routes import field3d

    monkeypatch.setattr(field3d, "_motor", lambda die, cfg, auth: (die, cfg))
    monkeypatch.setattr(field3d, "parse_geo_override", lambda value: {})
    monkeypatch.setattr(field3d, "parse_mat_override", lambda value: {})
    monkeypatch.setattr(field3d.I, "geometry", lambda value: {})
    monkeypatch.setattr(field3d.I, "materials", lambda value: {})
    monkeypatch.setattr(field3d.I, "block", lambda point, geo, mats: point)
    monkeypatch.setattr(field3d.I, "machine_print", lambda *a: "print")
    monkeypatch.setattr(field3d.I, "ready", lambda *a: [])
    monkeypatch.setattr(field3d.C, "stored_2d", lambda *a: {})
    monkeypatch.setattr(field3d.DX, "known", lambda *a: None)
    monkeypatch.setattr(field3d.S, "machine_of", lambda geo: {"od_mm": 100, "gap_mm": 1, "slots": 12, "poles": 14})
    monkeypatch.setattr(field3d.S, "preset_of", lambda *a: "quick")
    monkeypatch.setattr(field3d.E, "capabilities", lambda: {"cost": {},
        "solve_types": ["period", "coupled"], "coil_models": ["stranded"],
        "element_orders": [1, 2], "symmetries": ["full"]})
    monkeypatch.setattr(field3d.E, "coupled_available", lambda: True)
    monkeypatch.setattr(field3d.E, "not_delivered", lambda *a: [])
    monkeypatch.setattr(field3d, "_coupled_limits", lambda *a: ({}, []))
    monkeypatch.setattr(field3d, "_coupled_bearings", lambda inputs: {"assignment": None, "die": inputs["die"], "config": inputs["config"]})
    raw = dict(field3d.S.PRESETS["quick"], solve_type="coupled")
    raw["coupled"] = {"thermal_settings": {"ambient": 20}, "bearings": {
        "assignment": {"kind": "forged"}, "die": "forged", "config": "forged"}}
    plan = field3d._plan(field3d.PlanRequest(die="family" if named else "",
                                                config="variant" if named else "",
                                                settings=raw), None)
    frozen = plan["settings"]["coupled"].get("bearings")
    if named:
        assert frozen == {"assignment": None, "die": "family", "config": "variant"}
    else:
        assert frozen is None


def test_outdated_checks_bearings_and_frozen_cooling_without_exposing_values():
    from motor_ai_sim.routes import field3d

    class Run:
        doc = {"solve_type": "coupled", "inputs": {}, "geometry": {}, "settings": {"coupled": {
            "bearings": {"assignment": None}, "thermal_settings": {"ambient": 20}}}}

    plan = {"inputs": {}, "geometry": {}, "settings": {"coupled": {
        "bearings": {"assignment": None}, "thermal_settings": {"ambient": 20}}}}
    assert field3d._outdated(Run(), plan) == []
    plan["settings"]["coupled"]["bearings"] = {"assignment": {"thermal_path": {"level": "high"}}}
    plan["settings"]["coupled"]["thermal_settings"] = {"ambient": 21}
    changes = field3d._outdated(Run(), plan)
    assert {row["key"] for row in changes} == {"bearings", "thermal_settings"}
    assert all(row["from"] is None and row["to"] is None for row in changes)


def test_coupled_history_machine_hash_uses_frozen_assignment(monkeypatch):
    from motor_ai_sim import mech_losses, config
    from motor_ai_sim.routes import coupled, simulation

    monkeypatch.setattr(config, "get_config", lambda: {"materials": {}})
    monkeypatch.setattr(simulation, "_card_values_print", lambda: {})
    monkeypatch.setattr(coupled, "_winding_limit_for", lambda body: None)
    monkeypatch.setattr(coupled, "_winding_peak_limit_for", lambda body: None)
    monkeypatch.setattr(coupled, "_active_application", lambda: None)
    with mech_losses.given_machine({"A": {"card": "first"}}, "family", "variant"):
        first = coupled._machine_inputs({}, answer=False)["bearings"]
    with mech_losses.given_machine({"A": {"card": "second"}}, "family", "variant"):
        second = coupled._machine_inputs({}, answer=False)["bearings"]
    assert first != second


def test_child_coupled_solve_sees_frozen_assignment(monkeypatch, tmp_path):
    from motor_ai_sim.field3d import child, coupled, inputs, run_format
    from motor_ai_sim import material_context, mech_losses

    assignment = {"A": {"card": "example"}}
    spec = {"settings": {"solve_type": "coupled", "coupled": {"bearings": {
        "assignment": assignment, "die": "family", "config": "variant"}}},
        "inputs": {"daxis_deg": 0}, "head": {"solve_type": "coupled"},
        "materials": {}, "geometry": {}}
    (tmp_path / child.SPEC).write_text(json.dumps(spec), encoding="utf-8")
    seen = []
    monkeypatch.setattr(inputs, "winding_in_work", lambda: {})
    monkeypatch.setattr(inputs, "WINDING", ())
    monkeypatch.setattr(material_context, "set_request_materials", lambda value: None)
    monkeypatch.setattr(run_format, "RunWriter", lambda *a, **k: _Writer())
    monkeypatch.setattr(coupled, "solve", lambda *a, **k: seen.append(mech_losses.machine_bearings()))
    assert child.main(tmp_path) == 0
    assert seen == [(assignment, "family", "variant")]


class _Writer:
    doc = {"regions": {}}

    def finish(self):
        pass
