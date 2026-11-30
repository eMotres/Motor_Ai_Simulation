"""The gearbox in THE part tree (part_tree.py, owner 2026-11-30): one tree, the gearbox's parts ``gb_*`` in their own groups or the motor's existing ones; the motor tree is unchanged."""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from motor_ai_sim import auth, part_tree as PT
from motor_ai_sim.gears import (CarrierSpec, GearBearingSpec, GearSpec, GearboxRequest, KeyOrSplineSpec, PairStageSpec, PlanetPinSpec, PlanetaryStageSpec, RingRimFixationSpec,
                                ShaftSectionSpec)
from motor_ai_sim.routes.gears import router


def gear(z, m=1.0, b=10.0, **kw):
    return GearSpec(z, m, b, tooth_thickness_allowance_mm=.04, **kw)


def test_the_motor_tree_is_unchanged():
    rows = [{"key": "other_9", "name": "Mystery", "role": "other"}, {"key": "screws", "name": "x", "role": "fastener"}, {"key": "stator_core", "name": "x", "role": "magnetic"},
            {"key": "bearings", "name": "x", "role": "structural"}, {"key": "shaft", "name": "x", "role": "structural"}, {"key": "magnet", "name": "x", "role": "magnetic"}]
    t = PT.build(rows)
    assert [p["id"] for p in t["parts"]] == ["stator_core", "magnet", "shaft", "bearings", "screws", "other_9"]
    assert [g["id"] for g in t["groups"]] == ["stator", "magnets", "shaft", "bearings", "fasteners", "other"]       # no gearbox group appears in a motor tree
    old = ["stator", "winding", "rotor", "magnets", "shaft", "housing", "bearings", "electronics", "fasteners", "other"]
    assert [g for g in PT.GROUP_IDS if g in old] == old                                                              # the old groups keep their relative order
    assert PT.group_of("holder_front") == "housing" and PT.names_of("magnet") == {"en": "Magnets", "zh": "磁钢"} and PT.families_of("bearings")[0] == "Bearings_front"


def test_the_gearbox_parts_are_gb_ids_in_known_groups_with_both_languages():
    tree = PT.gearbox_tree()
    ids = [p["id"] for p in tree["parts"]]
    assert ids == PT.gearbox_part_ids() and len(ids) == len(set(ids)) and all(i.startswith("gb_") for i in ids)
    assert not set(ids) & {p for p in PT.part_ids() if not p.startswith("gb_")}
    for p in tree["parts"]:
        assert p["group"] in PT.GROUP_IDS and p["names"]["en"] and any("一" <= ch <= "鿿" for ch in p["names"]["zh"]), p["id"]
        assert tree["roles"][p["role"]] == p["id"]
    assert {"gears", "carriers"} <= {g["id"] for g in tree["groups"]}
    assert [g["id"] for g in tree["groups"]] == [g for g in PT.GROUP_IDS if g in {p["group"] for p in tree["parts"]}]      # the server's order


def test_every_member_role_the_core_can_draw_has_a_part():
    bearing = GearBearingSpec("b", d_mm=4.0, D_mm=9.0, B_mm=4.0)
    s0 = PlanetaryStageSpec("a", gear(22), gear(22), gear(66, is_internal=True), stage_id="stage_a", planet_bearing=bearing, input_bearing=bearing, output_bearing=bearing, planet_pin=PlanetPinSpec(4.0, 10.0, 4.0),
                            carrier=CarrierSpec(4.0, 1.5), key_or_spline_in=KeyOrSplineSpec("k", "key", 5.0, 6.0), key_or_spline_out=KeyOrSplineSpec("s", "spline", 5.0, 6.0),
                            input_shaft_section=ShaftSectionSpec("i", 5.0), output_shaft_section=ShaftSectionSpec("o", 7.0),
                            ring_rim_fixation=RingRimFixationSpec(d_f_ring_mm=66.0, rim_thickness_mm=6.0, b_ring_mm=10.0, m_n_mm=1.0, fixation_kind="pins", bolt_circle_diameter_mm=80.0))
    s1 = PlanetaryStageSpec("b", gear(20), gear(20), gear(60, is_internal=True), planet2=gear(18), stage_id="stage_b", planet_bearing=bearing)
    s2 = PairStageSpec("p", gear(20), gear(40), stage_id="stage_p", shaft1_section=ShaftSectionSpec("x", 5.0), bearing_1a=bearing)
    asm = GearboxRequest([s0, s1, s2], operation="assembly", request_id="r", through_bore_mm=2.0).execute().result
    roles = {m.role for m in asm.members} | {m.role for m in asm.construction}
    known = PT.gearbox_tree()["roles"]
    assert not roles - set(known), sorted(roles - set(known))
    assert {"flange_pin", "spline", "key", "carrier_hub", "pair_bearing", "planet2"} <= roles                 # the check really saw the rare roles


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(auth, "AUTH_ENFORCE", False)
    monkeypatch.setattr(auth, "_ADMIN_EMAILS", set())
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_the_route_serves_the_gearbox_share_and_is_staff_only(client, monkeypatch):
    r = client.get("/api/gears/part_tree")
    assert r.status_code == 200 and r.json() == PT.gearbox_tree()
    monkeypatch.setattr(auth, "AUTH_ENFORCE", True)
    monkeypatch.setattr(auth, "_ADMIN_EMAILS", {"owner@example.com"})
    monkeypatch.setattr(auth, "resolve_user", lambda authorization, **kw: ({"uid": "u", "email": "u@example.com", "role": authorization.split()[-1]} if authorization else None))
    assert client.get("/api/gears/part_tree").status_code == 401
    assert client.get("/api/gears/part_tree", headers={"Authorization": "Bearer user"}).status_code == 403
    assert client.get("/api/gears/part_tree", headers={"Authorization": "Bearer engineer"}).status_code == 200
