"""Applying a whole preset must not keep the optional keys of the machine that was on screen (2026-12-09, identity audit R4).

`POST /api/presets/{id}/apply` wrote the preset's keys over the live ``geometry`` block, so the keys the preset predates (flat magnet, pocket clearance, notches off, a bore
margin, omitted wires, the end-turn rule) survived and the preset was built - and validated - as a different machine.  Seed preset of the public repo, generic fixtures."""
import copy
import json
import os
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from motor_ai_sim.api import app
from motor_ai_sim.routes import presets as P

REPO = Path(__file__).resolve().parents[1]
LIVE_EXTRA = {"magnet_flat": 1, "magnet_pocket_clearance": 0.3, "stator_outer_notches": False, "wire_bore_margin": 0.05, "wire_omit": 2, "k_end_by_turns": 1}


def _cfg() -> Path:
    return Path(os.environ["MOTOR_AI_SIM_CONFIG"])


@pytest.fixture()
def applied(monkeypatch):
    from motor_ai_sim.config import clear_config_cache
    from motor_ai_sim.routes import family as fam
    p = _cfg()
    before = p.read_text(encoding="utf-8")
    c = yaml.safe_load(before)
    c["geometry"].update(LIVE_EXTRA)
    c["geometry"]["rotor_fill_r"] = 0.77
    p.write_text(yaml.safe_dump(c, sort_keys=False), encoding="utf-8")
    clear_config_cache()
    from motor_ai_sim.services import geometry_service as _GS
    _GS._geom_set(None)                                                   # the live object is the edited block, as after a restart
    seeds = json.loads((REPO / "config" / "motor_presets.json").read_text(encoding="utf-8"))
    pgeo = copy.deepcopy(next(iter(seeds.values()))["geometry"])
    for k in LIVE_EXTRA:
        pgeo.pop(k, None)                                                 # a preset that predates the optional keys
    preset = {"id": "p1", "name": "Generic Preset 1", "geometry": pgeo, "simulation": {}, "mesh": {}}
    monkeypatch.setattr(P, "_load_presets", lambda: {"p1": preset})
    monkeypatch.setattr(P, "_with_shared", lambda x: x)
    monkeypatch.setattr(P, "_hidden_view", lambda *_a: (set(), set()))
    monkeypatch.setattr(fam, "release_context", lambda *_a, **_k: None)
    yield TestClient(app), pgeo, preset
    p.write_text(before, encoding="utf-8")
    clear_config_cache()
    from motor_ai_sim.services import geometry_service as GS
    GS._geom_set(None)                                                    # the apply reloaded the live object from the edited block: do not leak it into other tests


def test_a_whole_preset_drops_the_live_optional_keys_it_does_not_name(applied):
    client, pgeo, _ = applied
    r = client.post("/api/presets/p1/apply")
    assert r.status_code == 200, r.text
    after = yaml.safe_load(_cfg().read_text(encoding="utf-8"))["geometry"]
    for k in LIVE_EXTRA:
        assert k not in after, (k, after.get(k))                          # on the base each of these kept the live value
    assert after["rotor_fill_r"] == pgeo["rotor_fill_r"]                  # what the preset names is the preset's
    live = client.get("/api/geometry").json()
    assert not live.get("magnet_flat") and not live.get("wire_bore_margin") and live.get("stator_outer_notches", True) is not False


def test_the_kept_values_on_a_combination_that_is_still_buildable(applied):
    """without the omitted-wire bit (which makes the combination unbuildable on the preset's slot, see the first test) the base applied the preset and silently kept the other five"""
    client, pgeo, preset = applied
    c = yaml.safe_load(_cfg().read_text(encoding="utf-8"))
    c["geometry"].pop("wire_omit")
    _cfg().write_text(yaml.safe_dump(c, sort_keys=False), encoding="utf-8")
    from motor_ai_sim.config import clear_config_cache
    from motor_ai_sim.services import geometry_service as GS
    clear_config_cache()
    GS._geom_set(None)
    assert client.post("/api/presets/p1/apply").status_code == 200
    after = yaml.safe_load(_cfg().read_text(encoding="utf-8"))["geometry"]
    for k in ("magnet_flat", "magnet_pocket_clearance", "stator_outer_notches", "wire_bore_margin", "k_end_by_turns"):
        assert k not in after, (k, after.get(k))


def test_a_preset_that_names_an_optional_key_keeps_its_own_value(applied):
    client, pgeo, preset = applied
    preset["geometry"].update({"magnet_flat": 0, "wire_bore_margin": 0.02})
    assert client.post("/api/presets/p1/apply").status_code == 200
    after = yaml.safe_load(_cfg().read_text(encoding="utf-8"))["geometry"]
    assert after["wire_bore_margin"] == 0.02 and after["magnet_flat"] == 0


def test_the_preset_is_validated_as_the_machine_that_is_written(applied):
    """a preset that needs the live machine's optional key to be buildable must not pass for it: an impossible combination is refused with nothing written"""
    client, pgeo, preset = applied
    before = _cfg().read_text(encoding="utf-8")
    preset["geometry"]["wire_height"] = 99.0                              # impossible on any slot
    r = client.post("/api/presets/p1/apply")
    assert r.status_code in (400, 422), r.text
    assert _cfg().read_text(encoding="utf-8") == before
