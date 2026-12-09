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
