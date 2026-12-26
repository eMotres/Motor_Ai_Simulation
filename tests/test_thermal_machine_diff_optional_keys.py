"""The Thermal tab must not heat a machine with the loss map of ANOTHER machine that differs only in an optional geometry key (2026-12-09, identity audit R3).

``_machine_diff`` compared only the geometry keys BOTH sides carry.  The live object omits ``stator_outer_notches`` when the notches are on and the optional
keys (`magnet_flat`, `wire_bore_margin`, ...) when they are not set, so a run stored on one machine was served for the same machine with notches off / a flat magnet /
a bore margin.  A key missing on one side now reads as its default.  Generic fixtures; the machine changes go through the real PUT /api/geometry."""
import copy

import pytest
from fastapi.testclient import TestClient

from motor_ai_sim.api import app
from motor_ai_sim.routes import simulation as S
from motor_ai_sim.routes import thermal as T


def _record():
    return S._snapshot_machine_record()


def _current():
    return T._current_machine(None)


def _run():
    """the key fields of a run solved today: on the slot counts whose coils came onto their own teeth on 2026-12-26 it says so"""
    return {"coil_placement": S._coil_placement_tag()}


@pytest.fixture()
def sharp_run():
    """the run record of the machine that is loaded NOW, and the geometry to restore afterwards"""
    from motor_ai_sim.services import geometry_service as GS
    previous = GS._geom_get()
    rec = copy.deepcopy(_record())
    yield rec
    GS._geom_set(previous)


@pytest.mark.parametrize("edit", [{"magnet_flat": 1}, {"magnet_pocket_clearance": 0.04}, {"wire_bore_margin": 0.05}, {"stator_outer_notches": False}])
def test_a_run_of_another_machine_that_differs_in_one_optional_key_is_refused(sharp_run, edit):
    client = TestClient(app)
    assert T._machine_diff(_run(), sharp_run, _current(), None) == {}                      # the same machine: served
    r = client.put("/api/geometry", json=edit)
    assert r.status_code == 200, r.text
    diff = T._machine_diff(_run(), sharp_run, _current(), None)
    assert diff.get("geometry"), (edit, diff)                                          # on the base this is {}: the stale run was served
    assert next(iter(edit)) in diff["geometry"][0]


def test_a_record_that_carries_a_default_and_a_current_machine_that_omits_it_are_the_same_machine(sharp_run):
    rec = copy.deepcopy(sharp_run)
    rec["geometry"]["magnet_flat"] = 0                                                  # an older / explicit record names the default
    rec["geometry"]["magnet_pocket_clearance"] = 0.0
    rec["geometry"]["sleeve_thickness"] = rec["geometry"].get("sleeve_thickness", 0.0)
    cur = _current()
    cur["geometry"].pop("magnet_flat", None)
    cur["geometry"].pop("magnet_pocket_clearance", None)
    assert T._machine_diff(_run(), rec, cur, None) == {}


def test_a_real_difference_in_a_both_sides_key_is_still_reported(sharp_run):
    cur = _current()
    cur["geometry"]["magnet_height"] = float(cur["geometry"]["magnet_height"]) + 0.5
    assert T._machine_diff(_run(), sharp_run, cur, None)["geometry"][0].startswith("magnet_height")
