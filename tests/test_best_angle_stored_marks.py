"""Legacy result marks are served on copies, without altering saved data."""
from __future__ import annotations

import json
import runpy
from pathlib import Path

from motor_ai_sim import config_archive, passport_store, propeller_mission_api


def test_mission_mark_checks_version_point_values_and_archive(tmp_path, monkeypatch):
    folder = tmp_path / "runs"
    folder.mkdir()
    monkeypatch.setattr(propeller_mission_api, "_runs_dir", lambda: folder)
    archived = [False]
    monkeypatch.setattr(config_archive, "is_archived", lambda die, config: archived[0])
    run_id = "msn-0000000000"
    path = folder / (run_id + ".run.json")
    old = {"run_id": run_id, "status": "done", "version": "propeller-mission-2",
           "motor": {"die": "Example", "config": "A"},
           "result": {"results": [{"voltage_status": "deeper_fw"}]}}
    path.write_text(json.dumps(old), encoding="utf-8")
    saved = path.read_bytes()
    assert propeller_mission_api.get_run(run_id)["superseded"] == {"reason": "before_best_angle"}
    assert propeller_mission_api.list_runs()["runs"][0]["superseded"] == {"reason": "before_best_angle"}
    assert path.read_bytes() == saved
    archived[0] = True
    assert "superseded" not in propeller_mission_api.get_run(run_id)
    archived[0] = False
    old["version"] = propeller_mission_api.pm.MODEL_VERSION
    assert "superseded" not in propeller_mission_api._mark_before_best_angle(old)
    old["version"] = "propeller-mission-99"
    assert "superseded" not in propeller_mission_api._mark_before_best_angle(old)
    old["version"] = "propeller-mission-2"
    old["result"] = {"results": [{"voltage_status": "ok"}]}
    assert "superseded" in propeller_mission_api._mark_before_best_angle(old)  # old point did not state the angle rule
    old["angle_rule"] = "best"
    assert "superseded" not in propeller_mission_api._mark_before_best_angle(old)
    old["result"] = {"results": [{"limit": {"fw_floor": True}}]}
    assert propeller_mission_api._mark_before_best_angle(old)["superseded"] == {"reason": "before_best_angle"}


def test_passport_mark_requires_a_legacy_point_and_respects_archive(tmp_path, monkeypatch):
    root = tmp_path / "passports"
    folder = root / "Example"
    folder.mkdir(parents=True)
    path = folder / "A.json"
    card = {"schema": "passport-v1", "points": [{"mode": "field weakening", "torque_Nm": 4.0}]}
    path.write_text(json.dumps(card), encoding="utf-8")
    saved = path.read_bytes()
    monkeypatch.setattr(passport_store, "store_dir", lambda: root)
    monkeypatch.setattr(config_archive, "is_archived", lambda die, config: False)
    assert passport_store.card_of("Example A")["superseded"] == {"reason": "before_best_angle"}
    assert path.read_bytes() == saved
    monkeypatch.setattr(config_archive, "is_archived", lambda die, config: True)
    assert "superseded" not in passport_store.card_of("Example A")
    card["angle_rule"] = "best"
    assert "superseded" not in passport_store._slim(card)
    card.pop("angle_rule")
    card["points"][0]["mode"] = "best angle"
    assert "superseded" not in passport_store._slim(card)
    card["pwm_variants"] = [{"id": "example", "device": "example", "carrier_hz": 1000,
                             "points": {"example": {"gamma_mode": "field weakening"}}}]
    assert passport_store._slim(card)["superseded"] == {"reason": "before_best_angle"}
    card["pwm_variants"] = []
    card["propeller_match"] = [{"curve": [{"voltage_status": "deeper_fw"}]}]
    assert passport_store._slim(card)["superseded"] == {"reason": "before_best_angle"}
    card["propeller_match"] = [{"curve": [{"fw_floor": True}]}]
    assert passport_store._slim(card)["superseded"] == {"reason": "before_best_angle"}
    card["propeller_match"] = [{"curve": [{"fw_floor": False}]}]
    assert "superseded" not in passport_store._slim(card)
    card["angle_rule"] = "best"
    assert "superseded" not in passport_store._slim(card)


def test_passport_export_preserves_angle_provenance(tmp_path):
    script = Path(__file__).resolve().parents[1] / "scripts" / "export_passport_store.py"
    export = runpy.run_path(str(script))["export"]
    export.__globals__["STORE"] = tmp_path / "store"
    source = tmp_path / "source.json"
    source.write_text(json.dumps({"schema": "passport-v1", "angle_rule": "best",
                                  "machine": {"die": "Example", "configuration": "A"},
                                  "pwm_variants": []}), encoding="utf-8")
    out = export(source)
    assert json.loads(out.read_text(encoding="utf-8"))["angle_rule"] == "best"
