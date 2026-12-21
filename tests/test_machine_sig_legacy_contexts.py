"""A context signature recorded by an EARLIER build must still be recognised after the canonical signature of the optional die keys (review of #1137, round 2):
otherwise the owner's first save after the deploy is skipped as foreign_machine (PUT 200, die.yaml not synced).  Contexts written by the base (v0) and by the first head
of #1137 (v1); the canonical value is re-recorded after the match."""
from __future__ import annotations

import json

import pytest
import yaml

from tests.test_die_sync_says_why import BASE, _ctx, _unlock                      # noqa: F401
from tests.test_no_implicit_die import CFG, DIE, GEO, _yaml, cat, fam            # noqa: F401

# (die carries the key?, the PRE-save live machine's state of it): the cases the reviewer found
CASES = [("magnet_flat", True, 0, 1e-12), ("magnet_flat", True, 0, 0.5), ("wire_bore_margin", False, None, 0.042), ("magnet_pocket_clearance", False, None, 0.04),
         ("magnet_flat", True, 0, 1), ("sleeve_thickness", False, None, 0.2)]


def _setup(cat, key, die_has, die_val):
    d = _yaml(cat / DIE / "die.yaml")
    d["locked"] = False
    d["geometry"]["magnet_fill_down"] = 0.9
    if die_has:
        d["geometry"][key] = die_val
    (cat / DIE / "die.yaml").write_text(yaml.safe_dump(d, sort_keys=False), encoding="utf-8")
    return d["geometry"]


def _write_ctx(tmp_path, sig):
    c = json.loads((tmp_path / ".family_context.json").read_text(encoding="utf-8"))
    c["machine_sig"] = sig
    (tmp_path / ".family_context.json").write_text(json.dumps(c), encoding="utf-8")


@pytest.mark.parametrize("which", ["v0", "v1"])
@pytest.mark.parametrize("key,die_has,die_val,live_val", CASES)
def test_a_context_recorded_by_an_earlier_build_still_continues(cat, tmp_path, key, die_has, die_val, live_val, which):
    die_geo = _setup(cat, key, die_has, die_val)
    prev = dict(BASE, **{key: live_val})                                                # the machine on screen before this edit: the die with the key in another state
    legacy = {"v0": fam._machine_sig_legacy_v0, "v1": fam._machine_sig_legacy_v1}[which]
    _write_ctx(tmp_path, legacy(die_geo, prev))
    report = {}
    saved = dict(prev, rotor_house_height=1.5)
    assert fam._is_foreign_save(_yaml(cat / DIE / "die.yaml"), prev, {}), "the case must be a stranger without the signature"
    out = fam.sync_active_die_geometry(dict(saved), prev_geo=dict(prev), report=report)
    assert out == DIE and "skipped" not in report, report                                # the owner's save is an edit of the machine the context left
    assert _ctx(tmp_path)["machine_sig"]                                                  # and a signature is recorded again


@pytest.mark.parametrize("key,die_has,die_val,live_val", CASES[:3])
def test_the_canonical_signature_is_recorded_after_a_legacy_match(cat, tmp_path, key, die_has, die_val, live_val):
    die_geo = _setup(cat, key, die_has, die_val)
    prev = dict(BASE, **{key: live_val})
    _write_ctx(tmp_path, fam._machine_sig_legacy_v0(die_geo, prev))
    assert fam._sig_matches(_ctx(tmp_path)["machine_sig"], die_geo, prev)
    fam.sync_active_die_geometry(dict(prev, rotor_house_height=1.5), prev_geo=dict(prev), report={})
    assert fam._machine_sig(die_geo, prev) != fam._machine_sig_legacy_v0(die_geo, prev)         # these three are the cases where the two forms differ
    assert _ctx(tmp_path)["machine_sig"] and _ctx(tmp_path)["machine_sig"] != fam._machine_sig_legacy_v0(die_geo, prev)     # the recorded value left the legacy form


def test_a_signature_of_another_machine_is_still_a_stranger(cat, tmp_path):
    die_geo = _setup(cat, "magnet_flat", True, 0)
    prev = dict(BASE, magnet_flat=0.5)
    other = dict(BASE, magnet_flat=0.5, tooth_width=9.0)
    for legacy in (fam._machine_sig_legacy_v0, fam._machine_sig_legacy_v1, fam._machine_sig):
        _write_ctx(tmp_path, legacy(die_geo, other))
        report = {}
        assert fam.sync_active_die_geometry(dict(prev, rotor_house_height=1.5), prev_geo=dict(prev), report=report) is None
        assert report["skipped"]["reason"] == "foreign_machine"
    _write_ctx(tmp_path, "")
    report = {}
    assert fam.sync_active_die_geometry(dict(prev, rotor_house_height=1.5), prev_geo=dict(prev), report=report) is None
    assert report["skipped"]["reason"] == "foreign_machine"


def test_the_legacy_functions_are_the_old_ones_verbatim_for_the_cases_that_matter(cat):
    die = {"stator_diameter": 80.0, "magnet_flat": 0.0}
    assert fam._machine_sig_legacy_v0(die, {**die, "magnet_flat": 1e-12}) == fam._machine_sig_legacy_v0(die, {**die, "magnet_flat": 0})      # v0 hashed 1e-12 as off
    assert fam._machine_sig(die, {**die, "magnet_flat": 1e-12}) != fam._machine_sig(die, {**die, "magnet_flat": 0})                         # the canonical one does not
