"""A motor's card is rewritten on every save of the motor; other writers keep their fields on it.

``routes/catalog`` stores the share switch, the characterised passport and the typed Configure limits on the same row.  The settings save, the
rename and the overwrite build the row from the preset, so a row that was replaced whole lost all of them: a private card became public, a
passport of minutes of field solves disappeared on a changed name.
"""
from __future__ import annotations

import json

import pytest

GEO = {"stator_diameter": 40.0, "num_seg": 2, "num_slots_per_segment": 6, "num_poles_per_segment": 7, "motor_length": 12.0,
       "tooth_width": 3.3, "wire_width": 2.5}
PASSPORT = {"passport": {"L0_mm": 12.0, "psi_mWb": 1.0}, "geo": {"numSlots": 12, "numPoles": 14}}
LIMITS = {"L_max_mm": 40.0, "rpm_max": 12000.0}


@pytest.fixture()
def stores(tmp_path, monkeypatch):
    from motor_ai_sim import auth
    from motor_ai_sim.routes import catalog as cat_mod, presets as pre_mod
    presets, catalog = tmp_path / "motor_presets.json", tmp_path / "motor_catalog.json"
    presets.write_text("{}", encoding="utf-8")
    catalog.write_text(json.dumps({"tiers": [], "diameters_mm": [], "motors": []}), encoding="utf-8")
    monkeypatch.setattr(pre_mod, "_PRESETS_PATH", presets)
    monkeypatch.setattr(pre_mod, "_CATALOG_PATH", catalog)
    monkeypatch.setattr(cat_mod, "_CATALOG_PATH", catalog)
    monkeypatch.setattr(pre_mod, "_gen_thumb_svg", lambda geo: None)
    monkeypatch.setattr(pre_mod, "_enrich_card_entry", lambda entry, geo, sim, met: None)
    monkeypatch.setattr("motor_ai_sim.config.get_config", lambda: {"geometry": dict(GEO), "simulation": {}, "mesh": {}})
    monkeypatch.setattr(auth, "AUTH_ENFORCE", False)
    monkeypatch.setattr(auth, "resolve_user", lambda a: {"uid": "u", "email": "alice@example.com", "role": "user"})
    return {"presets": presets, "catalog": catalog}


def _card(stores, mid="cat_m"):
    return next(m for m in json.loads(stores["catalog"].read_text(encoding="utf-8"))["motors"] if m["id"] == mid)


def _saved_motor_with_foreign_fields(stores):
    from motor_ai_sim.routes import presets as pre_mod
    pre_mod.save_current_as_preset(pre_mod.SavePresetRequest(id="m", name="Motor", geometry=dict(GEO), simulation={"rpm": 1000}),
                                   authorization="Bearer x")
    doc = json.loads(stores["catalog"].read_text(encoding="utf-8"))
    doc["motors"][0].update({"visibility": "private", "passport": PASSPORT, "configure_limits": LIMITS, "voltage_pk_v": 99.0})
    stores["catalog"].write_text(json.dumps(doc), encoding="utf-8")


def _settings(**patch):
    from motor_ai_sim.routes import presets as pre_mod
    pre_mod.save_motor_settings("m", pre_mod.SettingsPatch(**patch), authorization="Bearer x")


def _rename():
    from motor_ai_sim.routes import presets as pre_mod
    pre_mod.rename_preset("m", pre_mod.RenamePresetRequest(name="New name"), authorization="Bearer x")


def _overwrite():
    from motor_ai_sim.routes import presets as pre_mod
    pre_mod.save_current_as_preset(pre_mod.SavePresetRequest(id="m", name="Motor", geometry=dict(GEO), simulation={"rpm": 2000}),
                                   authorization="Bearer x")


@pytest.mark.parametrize("write", [lambda: _settings(simulation={"rpm": 2000}), lambda: _settings(geometry=dict(GEO)), _rename, _overwrite],
                         ids=["simulation settings", "same geometry sent again", "rename", "overwrite"])
def test_a_save_of_the_same_machine_keeps_what_others_put_on_the_card(stores, write):
    _saved_motor_with_foreign_fields(stores)
    write()
    card = _card(stores)
    assert card["visibility"] == "private"
    assert card["passport"] == PASSPORT
    assert card["configure_limits"] == LIMITS


def test_another_geometry_drops_the_passport_and_keeps_the_decisions(stores):
    """The passport was solved on the old geometry; who may see the motor and the typed limits were not."""
    _saved_motor_with_foreign_fields(stores)
    _settings(geometry={**GEO, "tooth_width": 3.5})
    card = _card(stores)
    assert "passport" not in card
    assert card["visibility"] == "private" and card["configure_limits"] == LIMITS


def test_a_field_the_card_writer_leaves_out_does_not_come_back(stores):
    """No honest line-to-line voltage in this save: the old number must not stand in for it."""
    _saved_motor_with_foreign_fields(stores)
    _settings(simulation={"rpm": 2000})
    assert "voltage_pk_v" not in _card(stores)
