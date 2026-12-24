"""An unlocked die that does not follow a geometry save says why (2026-12-09: a sweep point was applied on an unlocked single-configuration
die, the sheet stayed on the old values and the next duty save was refused as "another lamination"; no log line named the reason)."""
from __future__ import annotations

import json
import logging

import yaml

from tests.test_no_implicit_die import CFG, DIE, GEO, _yaml, cat, fam   # noqa: F401  (the throwaway catalog fixture)

BASE = dict(GEO, magnet_fill_down=0.9)
LIVE = dict(GEO, tooth_width=4.4, magnet_down=0.9, rotor_house_height=1.5)


def _unlock(cat):
    d = _yaml(cat / DIE / "die.yaml")
    d["locked"] = False
    d["geometry"]["magnet_fill_down"] = 0.9
    (cat / DIE / "die.yaml").write_text(yaml.safe_dump(d, sort_keys=False), encoding="utf-8")


def test_an_unlocked_single_configuration_die_follows_and_reports_nothing_skipped(cat):
    _unlock(cat)
    report = {}
    assert fam.sync_active_die_geometry(dict(LIVE), report=report) == DIE
    assert "skipped" not in report
    g = _yaml(cat / DIE / "die.yaml")["geometry"]
    assert (g["tooth_width"], g["magnet_down"], g["rotor_house_height"]) == (4.4, 0.9, 1.5)


def test_a_locked_die_says_it_is_locked(cat, caplog):
    caplog.set_level(logging.INFO)
    report = {}
    before = (cat / DIE / "die.yaml").read_bytes()
    assert fam.sync_active_die_geometry(dict(LIVE), report=report) is None
    assert report["skipped"]["reason"] == "locked" and DIE in report["skipped"]["message"]
    assert (cat / DIE / "die.yaml").read_bytes() == before
    assert any("die sheet not updated (locked)" in r.getMessage() for r in caplog.records)


def test_no_loaded_motor_and_an_unchanged_sheet_say_so(cat, tmp_path):
    _unlock(cat)
    report = {}
    assert fam.sync_active_die_geometry(dict(BASE), report=report) is None
    assert report["skipped"]["reason"] == "unchanged"
    (tmp_path / ".family_context.json").write_text(json.dumps({"die": None}), encoding="utf-8")
    report = {}
    assert fam.sync_active_die_geometry(dict(LIVE), report=report) is None
    assert report["skipped"]["reason"] == "no_context"


def test_a_foreign_machine_says_which_keys_differ(cat):
    _unlock(cat)
    report = {}
    assert fam.sync_active_die_geometry(dict(LIVE), prev_geo=dict(GEO, tooth_width=9.0), report=report) is None
    assert report["skipped"]["reason"] == "foreign_machine" and "tooth_width" in report["skipped"]["message"]


def _override(cat, **ov):
    p = cat / DIE / f"{CFG}.yaml"
    c = _yaml(p)
    c.setdefault("geometry_overrides", {}).update(ov)
    p.write_text(yaml.safe_dump(c, sort_keys=False), encoding="utf-8")


def test_a_motor_key_the_configuration_overrides_is_not_a_stranger(cat):
    """2026-12-09: L150 overrides magnet_down (0.9 -> 0.8); the live machine before the save is die + that override, so the die follows."""
    _unlock(cat)
    _override(cat, magnet_fill_down=0.8)
    pre = dict(BASE, magnet_fill_down=0.8)                       # the machine on screen before the edit
    live = dict(pre, tooth_width=4.4, rotor_house_height=1.5)
    report = {}
    assert fam.sync_active_die_geometry(dict(live), prev_geo=pre, report=report) == DIE
    assert "skipped" not in report
    g = _yaml(cat / DIE / "die.yaml")["geometry"]
    assert (g["tooth_width"], g["rotor_house_height"]) == (4.4, 1.5)
    assert g["magnet_fill_down"] == BASE["magnet_fill_down"]          # the override is not written into the sheet


def test_a_machine_that_differs_beyond_the_overrides_is_still_a_stranger(cat):
    """The 2026-08-24 / 09-01 guard: another die's machine landing is refused, overrides or not."""
    _unlock(cat)
    _override(cat, magnet_fill_down=0.8)
    stranger = dict(BASE, magnet_fill_down=0.8, tooth_width=9.0)
    report = {}
    assert fam.sync_active_die_geometry(dict(stranger, tooth_width=9.5), prev_geo=stranger, report=report) is None
    assert report["skipped"]["reason"] == "foreign_machine" and "tooth_width" in report["skipped"]["message"]
    assert fam.preview_die_transition(dict(stranger, tooth_width=9.5), prev_geo=stranger) is None   # the preview agrees


# ── the guard no longer deadlocks after an edit the sheet did not follow (2026-12-09) ─────────────────────────────────────────────────────────────

def _take_refusal(monkeypatch, on):
    from motor_ai_sim import takes
    info = {"code": "take_required", "message": "Result not stored: a take is required", "holder": ""}
    monkeypatch.setattr(takes, "system_write_refusal_info", lambda *_a, **_k: info if on["v"] else None)
    monkeypatch.setattr(fam, "_ws_layering", lambda: False)


def _ctx(tmp_path):
    return json.loads((tmp_path / ".family_context.json").read_text(encoding="utf-8"))


def test_an_edit_the_sheet_did_not_follow_does_not_make_every_later_save_a_stranger(cat, tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    _unlock(cat)
    on = {"v": True}
    _take_refusal(monkeypatch, on)
    first = dict(BASE, tooth_width=4.4)
    r1 = {}
    assert fam.sync_active_die_geometry(dict(first), prev_geo=dict(BASE), report=r1) is None and r1["skipped"]["reason"] == "take"
    assert _ctx(tmp_path)["machine_sig"]                                   # recorded for a take skip
    on["v"] = False
    second = dict(first, rotor_house_height=1.5)
    r2 = {}
    assert fam.sync_active_die_geometry(dict(second), prev_geo=dict(first), report=r2) == DIE        # the sheet differs from `first`, the context left it
    assert "skipped" not in r2
    g = _yaml(cat / DIE / "die.yaml")["geometry"]
    assert (g["tooth_width"], g["rotor_house_height"]) == (4.4, 1.5)
    line = next(r.getMessage() for r in caplog.records if "context left" in r.getMessage())
    assert "tooth_width" in line and "rotor_house_height" in line
    assert _ctx(tmp_path)["machine_sig"]


def test_an_edit_that_met_a_busy_catalogue_says_so_and_the_next_edit_writes_the_sheet(cat, tmp_path, monkeypatch):
    """The geometry is saved before the sheet follows: a save of somebody else that takes too long must not look like nothing happened."""
    import threading

    from motor_ai_sim import catalog_lock as CL
    monkeypatch.setenv("MOTRES_OBJECT_REGISTRY_ROOT", str(tmp_path / "registry"))
    monkeypatch.setattr(CL, "CLICK_WAIT_S", 0.05)
    _unlock(cat)
    before = (cat / DIE / "die.yaml").read_bytes()
    held, done = threading.Event(), threading.Event()

    def other():
        with CL.LOCK:
            held.set()
            done.wait(10)

    t = threading.Thread(target=other)
    t.start()
    assert held.wait(5)
    first, report = dict(BASE, tooth_width=4.4), {}
    try:
        assert fam.sync_active_die_geometry(dict(first), prev_geo=dict(BASE), report=report) is None
    finally:
        done.set()
        t.join(5)
    assert report["skipped"]["reason"] == "busy" and DIE in report["skipped"]["message"]
    assert (cat / DIE / "die.yaml").read_bytes() == before
    report = {}
    assert fam.sync_active_die_geometry(dict(first, rotor_house_height=1.5), prev_geo=dict(first), report=report) == DIE
    g = _yaml(cat / DIE / "die.yaml")["geometry"]
    assert (g["tooth_width"], g["rotor_house_height"]) == (4.4, 1.5) and "skipped" not in report


def test_a_locked_skip_records_nothing_so_an_unlock_never_adopts_the_edits_made_while_locked(cat, tmp_path):
    first = dict(BASE, tooth_width=4.4)
    assert fam.sync_active_die_geometry(dict(first), prev_geo=dict(BASE), report={}) is None      # locked
    assert "machine_sig" not in _ctx(tmp_path)
    _unlock(cat)
    r = {}
    assert fam.sync_active_die_geometry(dict(first, rotor_house_height=1.5), prev_geo=dict(first), report=r) is None
    assert r["skipped"]["reason"] == "foreign_machine"
    assert _yaml(cat / DIE / "die.yaml")["geometry"]["tooth_width"] == BASE["tooth_width"]


def test_2026_08_24_a_stale_put_right_after_a_die_switch_does_not_overwrite_the_new_die(cat, tmp_path, monkeypatch):
    """The context was switched: it carries no signature, and the pre-save live machine is another die's, not this sheet."""
    _unlock(cat)
    on = {"v": True}
    _take_refusal(monkeypatch, on)
    other_die_machine = dict(BASE, tooth_width=7.0, slot_height=11.0)
    fam.sync_active_die_geometry(dict(other_die_machine), prev_geo=dict(BASE), report={})            # an earlier context records its signature
    on["v"] = False
    (tmp_path / ".family_context.json").write_text(json.dumps({"die": DIE, "config": CFG, "duty": "rated"}), encoding="utf-8")   # a switch rewrites the context
    before = (cat / DIE / "die.yaml").read_bytes()
    r = {}
    assert fam.sync_active_die_geometry(dict(other_die_machine, tooth_width=7.5), prev_geo=dict(other_die_machine), report=r) is None
    assert r["skipped"]["reason"] == "foreign_machine"
    assert (cat / DIE / "die.yaml").read_bytes() == before


def test_2026_09_01_a_load_of_another_diameter_never_overwrites_the_active_die(cat):
    _unlock(cat)
    before = (cat / DIE / "die.yaml").read_bytes()
    r = {}
    assert fam.sync_active_die_geometry(dict(BASE, stator_diameter=200.0, num_poles_per_segment=28), prev_geo=dict(BASE), allow_transition=False, report=r) is None
    assert r["blocked"] is True and r["reason"] == "die_identity"
    assert (cat / DIE / "die.yaml").read_bytes() == before
