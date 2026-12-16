"""The chain of the identity audit (2026-12-09), end to end through the routes on a throw-away catalogue: the previous motor's wire_bore_margin survives a catalogue
load and the next ordinary edit writes it into the shared sheet (die.yaml of an unlocked die shared by two configurations).  The load half is fixed here; the sheet half
(die comparators blind to an optional die key) is the next PR, so this test pins the load half and records what the second half still does."""
import json
import os
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from motor_ai_sim.api import app
from motor_ai_sim.routes import family as fam

DIE, C1, C2 = "Generic Die 1", "C1", "C2"


@pytest.fixture()
def chain(tmp_path, monkeypatch):
    from motor_ai_sim.config import clear_config_cache
    from motor_ai_sim.routes import presets as _presets
    cfgp = Path(os.environ["MOTOR_AI_SIM_CONFIG"])
    before = cfgp.read_text(encoding="utf-8")
    base = yaml.safe_load(before)
    geo = {k: v for k, v in base["geometry"].items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
    root = tmp_path / "dies"
    (root / DIE).mkdir(parents=True)
    (root / DIE / "die.yaml").write_text(yaml.safe_dump({"name": DIE, "locked": False, "geometry": dict(geo)}, sort_keys=False), encoding="utf-8")
    for c in (C1, C2):
        (root / DIE / f"{c}.yaml").write_text(yaml.safe_dump({"name": c, "die": DIE, "role": "motor", "locked": False, "geometry_overrides": {},
                                                               "winding": {"connection": (base.get("winding") or {}).get("connection", "4S")},
                                                               "materials": {"magnet": "N52UH"}, "duties": []}, sort_keys=False), encoding="utf-8")
    monkeypatch.setattr(fam, "_DIES_DIR", root)
    monkeypatch.setattr(fam, "_CTX_FILE", tmp_path / ".family_context.json")
    monkeypatch.setattr(fam, "_acting_account", lambda *a, **k: ("Owner", "owner@example.com"))
    monkeypatch.setattr(fam, "_autolink_new_config", lambda *a, **k: None)
    monkeypatch.setattr(fam, "_live_parts", lambda: {})
    monkeypatch.setattr(fam, "may_see_die", lambda *a, **k: True)
    monkeypatch.setattr(_presets, "_gen_thumb_svg", lambda *a, **k: None)
    (tmp_path / ".family_context.json").write_text(json.dumps({"die": DIE, "config": C1, "duty": "rated"}), encoding="utf-8")
    live = dict(base)
    live["geometry"] = {**base["geometry"], "wire_bore_margin": 0.05}                # the PREVIOUS motor's margin is on screen
    cfgp.write_text(yaml.safe_dump(live, sort_keys=False), encoding="utf-8")
    clear_config_cache()
    yield TestClient(app), root, geo, base
    cfgp.write_text(before, encoding="utf-8")
    clear_config_cache()


def _load_body(geo, base):
    conn = (base.get("winding") or {}).get("connection")
    return {"geometry": {**geo, **fam._ABSENT_MEANS}, "winding": {"connection": conn} if conn else {}}


def test_the_previous_motors_bore_margin_does_not_survive_the_load_and_never_reaches_the_sheet(chain):
    client, root, geo, base = chain
    r = client.put("/api/geometry/load", json=_load_body(geo, base))                  # the ▶ load of the catalogue machine (it names no margin)
    assert r.status_code == 200, r.text
    r = client.put("/api/geometry?allow_die_transition=false", json={"wire_height": float(geo["wire_height"]) + 0.01})     # the next ordinary edit
    assert r.status_code == 200, r.text
    sheet = yaml.safe_load((root / DIE / "die.yaml").read_text(encoding="utf-8"))["geometry"]
    assert "wire_bore_margin" not in sheet, sheet.get("wire_bore_margin")              # on the base this is 0.05: the margin of the motor that was on screen before
    for c in (C1, C2):
        assert "wire_bore_margin" not in (yaml.safe_load((root / DIE / f"{c}.yaml").read_text(encoding="utf-8")).get("geometry_overrides") or {})
