"""The owner changes the sheet of his unlocked motor from the web interface, no agent in between (2026-12-09, CILNFA14 200 / L150).

The sequence: unlock -> hand edits of two sheet keys that the sheet did not follow -> a sweep point changing two more -> the normal Save.
Either the sheet followed the edits (the guard knows the machine its own context left) or, for a motor already in the deadlock state, the dialog's
button writes the values through the guarded route (PATCH /api/family/die/{die}/geometry).  Throwaway catalog.  Never: a new die, a write into a
locked die, a write by an account that is not an admin."""
from __future__ import annotations

import pytest
import yaml
from fastapi import HTTPException

from tests.test_no_implicit_die import CFG, DIE, GEO, _live, _names, _save, _write, _yaml, cat, fam   # noqa: F401

EDITS = {"magnet_height": 5.0, "tooth_width": 4.4, "rotor_house_height": 1.5}
ADMIN = {"is_admin": True, "user": {"email": "owner@example.com"}}


def _prepare(cat, unlocked=True):
    d = _yaml(cat / DIE / "die.yaml")
    d["locked"] = not unlocked
    d["geometry"]["magnet_fill_down"] = 0.9
    _write(cat / DIE / "die.yaml", d)
    c = _yaml(cat / DIE / f"{CFG}.yaml")
    c["geometry_overrides"]["magnet_fill_down"] = 0.8         # the configuration's own motor key
    _write(cat / DIE / f"{CFG}.yaml", c)


def _machine(**edits):
    return dict(GEO, magnet_fill_down=0.8, **edits)


def test_the_sheet_follows_hand_edits_and_a_sweep_point_and_the_normal_save_goes_through(cat, monkeypatch):
    from motor_ai_sim import takes
    _prepare(cat)
    monkeypatch.setattr(fam, "_ws_layering", lambda: False)
    on = {"v": True}
    info = {"code": "take_required", "message": "Result not stored: a take is required", "holder": ""}
    monkeypatch.setattr(takes, "system_write_refusal_info", lambda *_a, **_k: info if on["v"] else None)
    hand = _machine(rotor_house_height=1.5)
    assert fam.sync_active_die_geometry(dict(hand), prev_geo=_machine(), report={}) is None           # not adopted: the sheet stays behind
    on["v"] = False
    point = dict(hand, magnet_height=5.0, tooth_width=4.4)                                          # the sweep point lands on top
    r = {}
    assert fam.sync_active_die_geometry(dict(point), prev_geo=dict(hand), report=r) == DIE
    assert "skipped" not in r
    _live(monkeypatch, point)
    _save()                                                                                          # the normal Save: no refusal
    g = _yaml(cat / DIE / "die.yaml")["geometry"]
    assert (g["magnet_height"], g["tooth_width"], g["rotor_house_height"]) == (5.0, 4.4, 1.5)
    assert g["magnet_fill_down"] == 0.9                                                              # the override stays the configuration's
    assert _names(cat) == {DIE}                                                                       # no implicit new die


def test_a_motor_already_in_the_deadlock_state_is_written_through_the_guarded_route_and_then_saves(cat, monkeypatch):
    _prepare(cat)
    monkeypatch.setattr(fam, "_ws_layering", lambda: False)
    _live(monkeypatch, _machine(**EDITS))
    with pytest.raises(HTTPException) as e:
        _save()
    assert e.value.detail["code"] == "new_die_requires_explicit_save"                                 # the dialog opens here
    keys = {k: v for k, v in EDITS.items()}
    plan = fam.patch_die_geometry(DIE, fam.DieGeometryPatch(keys=keys, dry_run=True), _w=ADMIN)       # what the dialog lists
    assert plan["dry_run"] is True and sorted(plan["changed"]) == sorted(EDITS)
    assert (_yaml(cat / DIE / "die.yaml")["geometry"]["tooth_width"]) == GEO["tooth_width"]           # a dry run writes nothing
    done = fam.patch_die_geometry(DIE, fam.DieGeometryPatch(keys=keys), _w=ADMIN)
    assert done["ok"] and not done["dry_run"]
    _save()                                                                                           # the normal Save, repeated by the dialog
    assert _yaml(cat / DIE / "die.yaml")["geometry"]["tooth_width"] == 4.4 and _names(cat) == {DIE}


def test_a_locked_die_and_a_non_admin_are_refused_by_the_same_route(cat, monkeypatch):
    _prepare(cat, unlocked=False)
    monkeypatch.setattr(fam, "_ws_layering", lambda: False)
    before = (cat / DIE / "die.yaml").read_bytes()
    with pytest.raises(HTTPException) as e:
        fam.patch_die_geometry(DIE, fam.DieGeometryPatch(keys=dict(EDITS), dry_run=True), _w=ADMIN)
    assert e.value.status_code == 409 and "locked" in e.value.detail                                  # the dialog says: unlock in Motors
    with pytest.raises(HTTPException) as e:
        fam.patch_die_geometry(DIE, fam.DieGeometryPatch(keys=dict(EDITS)), _w={"is_admin": False})
    assert e.value.status_code == 403
    assert (cat / DIE / "die.yaml").read_bytes() == before
