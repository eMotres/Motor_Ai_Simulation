"""A saved motor keeps the switches of its geometry, not only its numbers.

An optional geometry key means something by being absent, and one of them (``stator_outer_notches``, absent = notches on) is not a number.  A
save that filters numbers, or that lays the new numbers over the old record, stores another machine than the one on screen.
"""
from __future__ import annotations

import json

import pytest

#: a whole machine as the editor's configuration holds it (the six stator fields present)
GEO = {"stator_diameter": 80.0, "core_thickness": 3.0, "slot_height": 10.0, "tooth_width": 4.9, "tooth2_width": 2.6, "cut_width": 2.0,
       "num_seg": 4, "num_slots_per_segment": 6, "num_poles_per_segment": 7, "motor_length": 12.0, "wire_width": 3.0}
ALICE = "Bearer x"


@pytest.fixture()
def editor(tmp_path, monkeypatch):
    """The preset store and the geometry the editor holds (``live``: change it in place)."""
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
    live = dict(GEO)
    monkeypatch.setattr("motor_ai_sim.config.get_config", lambda: {"geometry": live, "simulation": {}, "mesh": {}})
    monkeypatch.setattr(auth, "AUTH_ENFORCE", False)
    monkeypatch.setattr(auth, "resolve_user", lambda a: {"uid": "u", "email": "alice@example.com", "role": "user"})

    class Editor:
        geometry = live

        @staticmethod
        def stored(pid="m"):
            return json.loads(presets.read_text(encoding="utf-8"))[pid]["geometry"]

        @staticmethod
        def save(geometry):
            pre_mod.save_current_as_preset(pre_mod.SavePresetRequest(id="m", name="Motor", geometry=geometry), authorization=ALICE)

        @staticmethod
        def file_applied(**kw):
            return pre_mod.archive_applied_design(pre_mod.ArchiveAppliedRequest(mode="auto", source_id="m", source_name="Motor", **kw),
                                                  authorization=ALICE)
    return Editor


# ── filing an applied design ────────────────────────────────────────────────

def test_an_applied_design_without_outer_notches_is_filed_without_them(editor):
    editor.geometry["stator_outer_notches"] = False
    out = editor.file_applied()
    assert editor.stored(out["id"])["stator_outer_notches"] is False


def test_an_applied_design_with_the_notches_says_nothing_about_them(editor):
    out = editor.file_applied()
    assert "stator_outer_notches" not in editor.stored(out["id"])


@pytest.mark.parametrize("before, after", [({}, {"stator_outer_notches": False}), ({"stator_outer_notches": False}, {}),
                                           ({"magnet_width": 4.0}, {})],
                         ids=["notches switched off", "notches switched on", "block magnet switched off"])
def test_a_switch_alone_is_an_edit_of_the_source_motor(editor, before, after):
    """Only the switch differs: the design is filed into the motor it came from, with the switch as it is now."""
    editor.save({**GEO, **before})
    editor.geometry.update(after)
    out = editor.file_applied()
    assert out["id"] == "m" and out["updated_in_place"]
    stored = editor.stored()
    for k in ("stator_outer_notches", "magnet_width"):
        assert stored.get(k) == after.get(k)


def test_an_optional_key_applied_as_off_is_not_a_deviation(editor):
    """Off is stored as absent (`merge_machine`): the machine is the one the optimizer scored."""
    out = editor.file_applied(overrides={"magnet_chamfer": 0.0, "stator_outer_notches": 1.0, "tooth_width": 4.9})
    assert out["deviations"] == []


def test_a_field_the_filed_machine_does_not_have_is_reported_as_json(editor):
    """The report of a deviation goes into the answer and into the store: NaN is not JSON, and the answer to a save that worked was a 500."""
    out = editor.file_applied(overrides={"magnet_width": 4.0})
    assert out["deviations"] == [{"field": "magnet_width", "applied": 4.0, "saved": None}]
    json.dumps(out, allow_nan=False)
    assert "magnet_width 4->absent" in out["description"]

# ── the editor's auto-save ──────────────────────────────────────────────────

def _numbers(g):
    return {k: v for k, v in g.items() if not isinstance(v, bool)}           # what the web client sends (motorSettings.ts)


def _autosave(geometry, **kw):
    from motor_ai_sim.routes import presets as pre_mod
    pre_mod.save_motor_settings("m", pre_mod.SettingsPatch(geometry=geometry, **kw), authorization=ALICE)


def test_the_autosave_drops_an_optional_key_the_machine_no_longer_has(editor):
    editor.save({**GEO, "magnet_width": 4.0, "wire_bore_margin": 0.05})
    _autosave(_numbers(editor.geometry))
    assert editor.stored() == GEO


@pytest.mark.parametrize("before, after", [({}, {"stator_outer_notches": False}), ({"stator_outer_notches": False}, {})],
                         ids=["switched off", "switched on"])
def test_the_autosave_stores_the_notch_switch_of_the_live_machine(editor, before, after):
    editor.save({**GEO, **before})
    editor.geometry.update(after)
    _autosave(_numbers(editor.geometry))
    assert editor.stored() == {**GEO, **after}


def test_an_autosave_of_another_machine_leaves_the_stored_switch_alone(editor):
    """The numbers are not the live configuration's (another tab loaded a motor meanwhile): nothing says what the switch is."""
    editor.save({**GEO, "stator_outer_notches": False})
    _autosave({**GEO, "tooth_width": 5.0})
    assert editor.stored() == {**GEO, "tooth_width": 5.0, "stator_outer_notches": False}


def test_a_partial_patch_changes_only_what_it_names(editor):
    editor.save({**GEO, "magnet_width": 4.0, "stator_outer_notches": False})
    _autosave({"tooth_width": 5.0})
    assert editor.stored() == {**GEO, "magnet_width": 4.0, "stator_outer_notches": False, "tooth_width": 5.0}


# ── a geometry that is no machine is not saved ──────────────────────────────

@pytest.mark.parametrize("broken", [{}, {k: 0 for k in GEO}, {**GEO, "stator_diameter": 0}, {**GEO, "num_seg": 0}],
                         ids=["empty", "all zero", "no diameter", "no segments"])
def test_an_emptied_geometry_is_refused_by_every_save(editor, broken):
    from fastapi import HTTPException
    editor.save(GEO)
    for write in (editor.save, _autosave, lambda g: editor.file_applied(geometry=g)):
        with pytest.raises(HTTPException) as e:
            write(broken)
        assert e.value.status_code == 422 and "nothing was saved" in e.value.detail
        assert editor.stored() == GEO


def test_a_save_that_names_no_geometry_still_takes_the_live_machine(editor):
    editor.save(None)
    assert editor.stored() == GEO
