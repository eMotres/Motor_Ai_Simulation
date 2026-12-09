"""An unlocked die that does not follow a geometry save says why (2026-12-09: a sweep point was applied on an unlocked single-configuration
die, the sheet stayed on the old values and the next duty save was refused as "another lamination"; no log line named the reason)."""
from __future__ import annotations

import json
import logging

import yaml

from tests.test_no_implicit_die import CFG, DIE, GEO, _yaml, cat, fam   # noqa: F401  (the throwaway catalog fixture)

LIVE = dict(GEO, tooth_width=4.4, magnet_down=0.9, rotor_house_height=1.5)


def _unlock(cat):
    d = _yaml(cat / DIE / "die.yaml")
    d["locked"] = False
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
    assert fam.sync_active_die_geometry(dict(GEO), report=report) is None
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
