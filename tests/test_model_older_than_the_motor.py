"""A 3-D model built from other dimensions than today's motor is not shown as current.

The rebuild status compared the CAD-only edits only, although docs/CAD_GENERATOR.md names the geometry signature as the trigger: a
tooth or a stack length changed after the build left the old STEP "current", with nothing on any page (2026-12-24).
"""
from __future__ import annotations

import json

import pytest
import yaml

from motor_ai_sim import cad_params as CP
from motor_ai_sim.cad import store
from motor_ai_sim.routes import construction as C
from motor_ai_sim.routes import family as fam
from tests.test_model3d import CFG, DIE, MID, client, env  # noqa: F401 - `env` is the fixture

GEO = {"stator_diameter": 40.0, "motor_length": 12.0, "tooth_width": 2.6, "num_seg": 2, "magnet_height": 1.7, "rotor_fill_r": 0.3,
       "wire_parallel": 1, "num_slots": 12, "slot_hs": 0.15}


@pytest.fixture()
def motor(env, tmp_path, monkeypatch):                                              # noqa: F811
    ddir = tmp_path / "dies" / DIE
    ddir.mkdir(parents=True)
    monkeypatch.setattr(fam, "_die_dir", lambda die: tmp_path / "dies" / die)
    monkeypatch.setattr(fam, "_ws_layering", lambda: False)

    def save(geometry=GEO, overrides=None):
        (ddir / "die.yaml").write_text(yaml.safe_dump({"name": DIE, "geometry": geometry}), encoding="utf-8")
        (ddir / f"{CFG}.yaml").write_text(yaml.safe_dump({"name": CFG, "geometry_overrides": overrides or {}}), encoding="utf-8")
    save()
    out = tmp_path / "cad" / DIE / CFG
    drawn = [k for k in GEO if k not in ("wire_parallel", "num_slots", "slot_hs")] + ["bearing_D", "slot_hs"]
    (out / "params.json").write_text(json.dumps({"user_parameters": [{"name": k, "value": 1.0} for k in drawn]}), encoding="utf-8")

    def stamp(**kw):
        p = out / "manifest.json"
        man = json.loads(p.read_text(encoding="utf-8"))
        man.update({"kind": "store", "geo_sig": store.geo_sig(GEO), "cad_overrides_hash": "none", **kw})
        p.write_text(json.dumps(man), encoding="utf-8")
    stamp()
    listed = lambda: next(m for m in client.get("/api/model3d/models", headers=env["admin"]).json()["models"] if m["motor_id"] == MID)
    return dict(save=save, stamp=stamp, status=lambda: C._status(DIE, CFG, {}), listed=listed)


def test_the_model_of_the_saved_motor_is_current(motor):
    st = motor["status"]()
    assert st["state"] == "current" and st["stale"] is False and st["changed"] == []
    assert motor["listed"]()["up_to_date"] is True


@pytest.mark.parametrize("how", ["die", "configuration"])
def test_a_changed_dimension_makes_the_model_old(motor, how):
    if how == "die":
        motor["save"](dict(GEO, tooth_width=2.7, magnet_height=1.75))
    else:
        motor["save"](GEO, {"tooth_width": 2.7, "magnet_height": 1.75})
    st = motor["status"]()
    assert st["state"] == "pending" and st["stale"] is True and st["requested"] is False
    assert st["changed"] == ["magnet_height", "tooth_width"]
    assert motor["listed"]()["up_to_date"] is False
    motor["stamp"](geo_sig=store.geo_sig(dict(GEO, tooth_width=2.7, magnet_height=1.75)))        # built again
    assert motor["status"]()["state"] == "current" and motor["listed"]()["up_to_date"] is True


def test_values_the_model_does_not_draw_do_not_make_it_old(motor):
    motor["save"](dict(GEO, wire_parallel=2, num_slots=99, slot_hs=0.2, tooth_width=2.6 + 1e-9, wire_omit=0, magnet_pocket_clearance=0.0))
    assert motor["status"]()["state"] == "current"


def test_a_key_added_later_counts_only_with_a_value(motor):
    built = {k: {} for k in list(GEO) + ["wire_omit"]}
    man = {"kind": "store", "geo_sig": store.geo_sig(GEO)}
    assert CP.changed_since_build(man, built, dict(GEO, wire_omit=0)) == []
    assert CP.changed_since_build(man, built, dict(GEO, wire_omit=256)) == ["wire_omit"]


def test_a_model_from_a_fusion_file_says_it_cannot_be_told(motor):
    motor["stamp"](kind="imported")
    motor["save"](dict(GEO, tooth_width=3.0))
    st = motor["status"]()
    assert st["state"] == "current" and st["changed"] is None                  # the CAD edits alone decide, as before
    assert motor["listed"]()["up_to_date"] is None
