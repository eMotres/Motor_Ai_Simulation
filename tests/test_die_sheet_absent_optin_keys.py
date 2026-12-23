"""PATCH /die/{die}/geometry takes a registered opt-in die key the die does not store yet (2026-12-21).

A die cut before an opt-in key existed (``magnet_heel``, ``magnet_chamfer_bottom``, ``rotor_rib_root_fillet_r`` ...) does not store it (absent = off).  The
sheet edit now takes such a key when it is registered (``OPTIONAL_DIE_KEYS``) and sent as a number >= 0, stores what the builder reads for it, and runs the
same geometry validation as for a stored key.  An off value writes nothing; a key that is not registered is still refused.  Throwaway catalog, no FEM.
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from motor_ai_sim.routes import family as fam
from tests.test_die_sheet_in_place import AUDIT, _files, _patch, _yaml, cat  # noqa: F401 - the fixture

DIE_FILE = ("TEST 150 sheet die", "die.yaml")


def _die(root):
    return _yaml(root / DIE_FILE[0] / DIE_FILE[1])


def test_absent_heel_keys_are_written_as_the_builder_reads_them(cat):
    before_geo = _die(cat)["geometry"]
    assert "magnet_heel" not in before_geo and "magnet_chamfer_bottom" not in before_geo
    out = _patch({"magnet_heel": 1, "magnet_chamfer_bottom": 1.0})
    assert out["changed"] == ["magnet_chamfer_bottom", "magnet_heel"]
    assert out["before"] == {"magnet_chamfer_bottom": None, "magnet_heel": None}
    assert out["after"] == {"magnet_chamfer_bottom": 1.0, "magnet_heel": 1.0}
    geo = _die(cat)["geometry"]
    assert geo["magnet_heel"] == 1.0 and geo["magnet_chamfer_bottom"] == 1.0
    # nothing else of the sheet moved
    assert {k: v for k, v in geo.items() if k not in ("magnet_heel", "magnet_chamfer_bottom")} == before_geo
    assert len(AUDIT) == 1 and AUDIT[0][0][1] == "die.geometry"


def test_the_dry_run_names_the_new_key_and_writes_nothing(cat):
    before = _files(cat)
    out = _patch({"magnet_heel": 1}, dry=True)
    assert out["dry_run"] is True and out["changed"] == ["magnet_heel"] and out["after"] == {"magnet_heel": 1.0}
    assert _files(cat) == before and AUDIT == []


def test_an_off_value_for_an_absent_key_writes_nothing(cat):
    before = _files(cat)
    out = _patch({"magnet_heel": 0, "magnet_width": 0.0})
    assert out["changed"] == []
    assert _files(cat) == before and AUDIT == []


def test_an_explicit_zero_bottom_chamfer_differs_from_absent_and_is_stored(cat):
    out = _patch({"magnet_chamfer_bottom": 0})       # absent = the builder's default chamfer, 0 = sharp corners
    assert out["changed"] == ["magnet_chamfer_bottom"] and _die(cat)["geometry"]["magnet_chamfer_bottom"] == 0.0


@pytest.mark.parametrize("val", [-1.0, "1.0", True, float("nan"), float("inf")])
def test_an_absent_optin_key_takes_only_a_number_ge_zero(cat, val):
    before = _files(cat)
    with pytest.raises(HTTPException) as e:
        _patch({"magnet_heel": val})
    assert e.value.status_code == 422 and "magnet_heel" in str(e.value.detail)
    assert _files(cat) == before and AUDIT == []


def test_an_absent_key_that_is_not_registered_is_still_refused(cat):
    before = _files(cat)
    with pytest.raises(HTTPException) as e:
        _patch({"magnet_heel": 1, "no_such_key": 1.0})
    assert e.value.status_code == 422 and "not stored" in str(e.value.detail) and "no_such_key" in str(e.value.detail)
    assert _files(cat) == before and AUDIT == []


def test_the_new_key_goes_through_the_same_geometry_validation(cat):
    before = _files(cat)
    with pytest.raises(HTTPException) as e:
        _patch({"magnet_width": 400.0})                     # a block magnet far wider than the 150 mm rotor's pole pitch
    assert e.value.status_code == 422
    assert _files(cat) == before and AUDIT == []


@pytest.mark.parametrize("key", fam.OPTIONAL_DIE_KEYS)
def test_every_registered_die_key_is_taken_when_absent(key):
    assert fam._die_sheet_keys_refusals({key: 1.0}, {"stator_diameter": 150.0}) == []
