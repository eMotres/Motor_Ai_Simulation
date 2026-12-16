"""The gearbox CONSTRUCTION in the assembly answer (gears/construction.py, owner 2026-11-30): members built from the stage specs' own fields, derived defaults marked,
opt-in (no field = no ``construction`` key = the answer as before), the plain-field route that can set the fields.  Generic values only."""
from __future__ import annotations

import math

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from motor_ai_sim import auth
from motor_ai_sim.gears import (CarrierSpec, GearBearingSpec, GearSpec, GearboxRequest, GearboxResponse, PairStageSpec, PlanetPinSpec, PlanetaryStageSpec,
                                RingRimFixationSpec, ShaftSectionSpec)
from motor_ai_sim.gears.construction import revolved_volume_mm3
from motor_ai_sim.routes.gears import router


def gear(z, m=1.0, b=10.0, **kw):
    return GearSpec(z, m, b, tooth_thickness_allowance_mm=.04, **kw)


def bearing(name="b", d=6.0, D=15.0, B=5.0):
    return GearBearingSpec(name, d_mm=d, D_mm=D, B_mm=B)


def planetary(i=0, **kw):
    return PlanetaryStageSpec(f"pl{i}", gear(22), gear(22), gear(66, is_internal=True), n_planets=3, stage_id=f"stage_{i}", **kw)


def assembly(stages):
    resp = GearboxRequest(stages, operation="assembly", request_id="r").execute()
    return resp, resp.result


def test_a_request_without_construction_fields_is_answered_as_before():
    resp, asm = assembly([planetary()])
    assert asm.construction is None
    d = resp.to_dict()
    assert "construction" not in d["result"]                                         # the key is absent: bytes of the answer are unchanged
    again = GearboxResponse.from_dict(d)                                              # the strict decoder still reads it
    assert again.to_dict() == d
    _, pair = assembly([PairStageSpec("p", gear(20), gear(40), stage_id="stage_p")])
    assert pair.construction is None


def test_the_construction_is_built_from_the_given_fields_and_survives_the_strict_round_trip():
    st = planetary(planet_bearing=bearing("pb", 4.0, 9.0, 4.0), planet_pin=PlanetPinSpec(4.0, 10.0, 4.0), carrier=CarrierSpec(4.0, 1.5, n_plates=2, n_posts=3, arm_width_mm=4.0, arm_thickness_mm=4.0, arm_length_mm=10.0),
                   input_bearing=bearing("ib", 5.0, 13.0, 4.0), output_bearing=bearing("ob", 8.0, 18.0, 5.0), input_shaft_section=ShaftSectionSpec("in", 5.0), output_shaft_section=ShaftSectionSpec("out", 8.0),
                   ring_rim_fixation=RingRimFixationSpec(d_f_ring_mm=66.0, rim_thickness_mm=3.0, b_ring_mm=10.0, m_n_mm=1.0, n_fasteners=6, fastener_diameter_mm=3.0, bolt_circle_diameter_mm=74.0, flange_thickness_mm=4.0))
    resp, asm = assembly([st])
    by = {m.member_id: m for m in asm.construction}
    assert {m.role for m in asm.construction} >= {"carrier_plate", "carrier_post", "planet_pin", "planet_bearing", "input_shaft", "input_bearing", "output_shaft", "output_bearing", "housing", "housing_cap", "flange_bolt"}
    a_orb = [m for m in asm.members if m.role == "planet"][0].orbital_radius_mm
    pins = by["stage0.planet_pins"]
    assert pins.instances == 3 and math.isclose(pins.instance_orbit_mm, a_orb) and pins.dims_mm["od"] == 4.0 and not pins.derived and pins.source == "carrier.pin_diameter_mm"
    # the pins reach through both plates: front plate at z0 - t, back plate at z1
    front, back = by["stage0.carrier_plate_front"], by["stage0.carrier_plate_back"]
    assert math.isclose(front.center_mm[2], -1.5) and math.isclose(back.center_mm[2], 10.0)
    assert math.isclose(pins.center_mm[2], front.center_mm[2]) and math.isclose(pins.dims_mm["length"], 10.0 + 3.0)
    carrier = [m for m in asm.members if m.role == "planet"][0].carrier_speed_ratio_to_input
    assert front.speed_ratio_to_input == carrier and pins.carrier_speed_ratio_to_input == carrier                  # the plates turn with the carrier, the pins are carried round with it
    assert by["stage0.planet_bearing_0"].bearing_name == "pb" and by["stage0.planet_bearing_0"].instances == 3
    assert by["stage0.flange_bolts"].instances == 6 and by["stage0.flange_bolts"].instance_orbit_mm == 37.0
    assert all(m.mass_kg > 0 for m in asm.construction)
    d = resp.to_dict()
    assert GearboxResponse.from_dict(d).to_dict() == d                              # decode is strict and canonical: the new records fit it


def test_every_default_is_marked_derived_and_says_its_rule():
    resp, asm = assembly([planetary(planet_bearing=bearing("pb", 4.0, 9.0, 4.0))])        # one field: everything else is derived, and says so
    derived = [m for m in asm.construction if m.derived]
    assert derived and all(m.derived_fields for m in derived)
    pins = next(m for m in asm.construction if m.role == "planet_pin")
    assert pins.dims_mm["od"] == 4.0 and pins.source == "planet_bearing.d_mm" and not pins.derived          # taken from the bearing bore, not invented
    plate = next(m for m in asm.construction if m.member_id.endswith("carrier_plate_back"))
    assert plate.derived and any("plate_thickness_mm" in f for f in plate.derived_fields)
    assert not [m for m in asm.construction if m.role == "housing"]                  # one stage, no caps, no fixation: the ring blank IS the housing, nothing is stacked on it
    shaft = next(m for m in asm.construction if m.role == "input_shaft")
    assert shaft.derived and any("sun root diameter" in f for f in shaft.derived_fields)


def test_a_given_plate_thicker_than_the_stage_gap_is_flagged_not_shrunk():
    st0 = planetary(0, carrier=CarrierSpec(4.0, 4.0, n_plates=2))                    # a gap of 5 mm holds two plates of 2.5 mm
    st1 = planetary(1)
    _, asm = assembly([st0, st1])
    plate = next(m for m in asm.construction if m.member_id == "stage0.carrier_plate_back")
    assert plate.dims_mm["thickness"] == 4.0 and "exceeds_stage_gap" in plate.flags


def test_two_stages_share_one_housing_and_the_carrier_hub_drives_the_next_sun():
    s0 = planetary(0, planet_bearing=bearing("pb", 4.0, 9.0, 4.0), output_shaft_section=ShaftSectionSpec("o", 7.0))
    s1 = planetary(1, planet_bearing=bearing("pb", 4.0, 9.0, 4.0))
    _, asm = assembly([s0, s1])
    gap = [m for m in asm.construction if m.role == "housing"]
    assert [m.member_id for m in gap] == ["stage0.housing_gap_0"]                                                   # ONE housing for both rings: a sleeve between them
    hub = next(m for m in asm.construction if m.role == "carrier_hub")
    sun1 = [m for m in asm.members if m.role == "sun" and m.stage_index == 1][0]
    assert hub.stage_index == 0 and math.isclose(hub.center_mm[2] + hub.dims_mm["length"], sun1.center_mm[2])
    assert hub.speed_ratio_to_input == pytest.approx(sun1.speed_ratio_to_input)                                    # the carrier of stage 1 IS the sun of stage 2
    assert not [m for m in asm.construction if m.role == "input_shaft" and m.stage_index == 1]


def test_a_pair_stage_gets_its_shafts_and_bearings():
    st = PairStageSpec("p", gear(20), gear(40), shaft1_section=ShaftSectionSpec("s1", 6.0), bearing_1a=bearing("a"), bearing_1b=bearing("b"), shaft1_span_mm=24.0, stage_id="stage_p")
    _, asm = assembly([st])
    roles = sorted(m.role for m in asm.construction)
    assert roles == ["pair_bearing", "pair_bearing", "shaft"]
    sh = next(m for m in asm.construction if m.role == "shaft")
    assert sh.dims_mm["od"] == 6.0 and not sh.derived and sh.speed_ratio_to_input == [m for m in asm.members if m.role == "gear1"][0].speed_ratio_to_input


def test_the_revolved_volume_of_a_ring_is_pappus():
    assert revolved_volume_mm3([(2.0, 0.0), (5.0, 0.0), (5.0, 3.0), (2.0, 3.0)]) == pytest.approx(math.pi * (25 - 4) * 3)


# ---- the plain-field route can set the fields (a client could not before: planet_pin etc. had to be spec objects)
@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(auth, "AUTH_ENFORCE", False)
    monkeypatch.setattr(auth, "_ADMIN_EMAILS", set())
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def plain_stage(**extra):
    g = {"m_n_mm": 1.0, "b_mm": 10.0, "tooth_thickness_allowance_mm": 0.04}
    return {"name": "s1", "stage_id": "stage_a", "n_planets": 3, "gears": {"sun": {"z": 22, **g}, "planet": {"z": 22, **g}, "ring": {"z": 66, **g}}, **extra}


def test_the_template_route_builds_the_part_specs_from_plain_objects(client):
    stage = plain_stage(planet_pin={"diameter_mm": 4.0, "span_mm": 10.0, "seat_length_mm": 4.0, "mounting": "straddle"},
                        carrier={"pin_diameter_mm": 4.0, "plate_thickness_mm": 1.5, "n_plates": 2, "n_posts": 3, "arm_width_mm": 4.0, "arm_thickness_mm": 4.0, "arm_length_mm": 10.0},
                        input_shaft_section={"name": "in", "diameter_mm": 5.0}, ring_rim_fixation={"d_f_ring_mm": 66.0, "rim_thickness_mm": 3.0, "b_ring_mm": 10.0, "m_n_mm": 1.0})
    r = client.post("/api/gears/template", json={"stages": [stage]})
    assert r.status_code == 200, r.text
    st = r.json()["stages"][0]
    assert st["planet_pin"]["diameter_mm"] == 4.0 and st["carrier"]["n_posts"] == 3 and st["ring_rim_fixation"]["rim_thickness_mm"] == 3.0
    a = client.post("/api/gears/assembly", json={**r.json(), "operation": "assembly"})
    assert a.status_code == 200, a.text
    assert {m["role"] for m in a.json()["result"]["construction"]} >= {"carrier_plate", "planet_pin", "carrier_post"}


def test_a_bad_part_value_is_a_field_error_at_its_own_path(client):
    r = client.post("/api/gears/template", json={"stages": [plain_stage(planet_pin={"diameter_mm": -1.0, "span_mm": 10.0, "seat_length_mm": 4.0})]})
    assert r.status_code == 422
    assert r.json()["detail"]["errors"][0]["path"].startswith("/stages/0/planet_pin")


def test_a_template_without_the_fields_gives_the_same_stage_as_before(client):
    r = client.post("/api/gears/template", json={"stages": [plain_stage()]})
    assert r.status_code == 200
    st = r.json()["stages"][0]
    assert st["planet_pin"] is None and st["carrier"] is None and st["ring_rim_fixation"] is None


def ring_blank_radius(asm, stage):
    ring = next(m for m in asm.members if m.role == "ring" and m.stage_index == stage)
    return ring.outline.outer_diameter_mm / 2.0


def test_a_derived_housing_never_exceeds_the_ring_blank():
    s0 = planetary(0, planet_bearing=bearing("pb", 4.0, 9.0, 4.0), input_bearing=bearing("ib", 5.0, 13.0, 4.0))
    s1 = planetary(1, planet_bearing=bearing("pb", 4.0, 9.0, 4.0), output_bearing=bearing("ob", 8.0, 18.0, 5.0))
    _, asm = assembly([s0, s1])
    blank = max(ring_blank_radius(asm, 0), ring_blank_radius(asm, 1))
    parts = [m for m in asm.construction if m.role in ("housing", "housing_cap")]
    assert parts and all(max(r for r, _ in m.profile_mm) <= blank + 1e-9 for m in parts)
    assert all(m.derived for m in parts if m.role == "housing")                                                     # the sleeve walls are derived, and say so
    assert not [m for m in asm.construction if "flange" in m.member_id]


def test_with_a_rim_fixation_the_rim_is_measured_from_the_ring_root_and_added_only_where_thicker():
    thick = RingRimFixationSpec(d_f_ring_mm=66.0, rim_thickness_mm=6.0, b_ring_mm=10.0, m_n_mm=1.0, n_fasteners=6, fastener_diameter_mm=3.0, bolt_circle_diameter_mm=80.0, flange_thickness_mm=4.0)
    _, asm = assembly([planetary(ring_rim_fixation=thick)])
    ring = next(m for m in asm.members if m.role == "ring")
    root = ring.outline.d_f_mm / 2.0
    rim = next(m for m in asm.construction if m.member_id == "stage0.housing_ring_rim")
    assert max(r for r, _ in rim.profile_mm) == pytest.approx(root + 6.0) and min(r for r, _ in rim.profile_mm) == pytest.approx(ring.outline.outer_diameter_mm / 2.0)
    flange = next(m for m in asm.construction if m.member_id == "stage0.housing_flange")
    assert "flange_wider_than_ring_blank" in flange.flags                                                           # said: the bolt circle makes the envelope wider than the ring
    thin = RingRimFixationSpec(d_f_ring_mm=66.0, rim_thickness_mm=1.0, b_ring_mm=10.0, m_n_mm=1.0, bolt_circle_diameter_mm=60.0)
    _, asm2 = assembly([planetary(ring_rim_fixation=thin)])
    assert not [m for m in asm2.construction if m.member_id == "stage0.housing_ring_rim"]                           # the blank is already thicker than the rim: the ring is the housing


def test_only_a_planet_bearing_counts_as_a_construction_field_and_nothing_else_of_the_answer_changes():
    _, plain = assembly([planetary()])
    _, with_bearing = assembly([planetary(planet_bearing=bearing("pb", 4.0, 9.0, 4.0))])
    assert plain.construction is None and with_bearing.construction
    a, b = plain.to_dict(), with_bearing.to_dict()
    b.pop("construction"); b.pop("metric_availability"); a.pop("metric_availability")
    assert a == b                                                                                                   # the toothed part of the answer is identical


def test_a_planetary_stage_followed_by_a_pair_stage_has_a_hub_to_the_pairs_first_gear():
    _, asm = assembly([planetary(0, planet_bearing=bearing("pb", 4.0, 9.0, 4.0)), PairStageSpec("p", gear(20), gear(40), stage_id="stage_p")])
    hub = next(m for m in asm.construction if m.role == "carrier_hub")
    g1 = next(m for m in asm.members if m.role == "gear1")
    assert math.isclose(hub.center_mm[2] + hub.dims_mm["length"], g1.center_mm[2])


def test_what_the_editor_sends_back_rebuilds_the_saved_request_exactly():
    """Open -> Build / Save round trip (the web fixtures: a record with every construction field, a non-library bearing, a gear field the editor has no input for, a foreign
    request id, shaft diameters): the plain body the page sends is turned by the template route into the SAME canonical request, so its hash is unchanged."""
    import json
    from pathlib import Path
    from motor_ai_sim.gears import request_hash
    from motor_ai_sim.routes.gears import build_template
    fx = Path(__file__).resolve().parents[1] / "web" / "src" / "modules" / "gears" / "__tests__" / "fixtures"
    saved = json.loads((fx / "rich_request.json").read_text(encoding="utf-8"))
    sent = json.loads((fx / "rich_plain.json").read_text(encoding="utf-8"))
    back = build_template(sent)
    assert back == saved
    assert request_hash(GearboxRequest.from_dict(back)) == request_hash(GearboxRequest.from_dict(saved))


# ---- through bore and torque joints (owner 2026-11-30: «дыра во всю длину 7 мм + какая-то защита от вращения шестерён»)
from motor_ai_sim.gears import KeyOrSplineSpec                                              # noqa: E402


def bored_request(bore=7.0, **kw):
    return GearboxRequest([planetary(0, **kw.pop("s0", {})), planetary(1, **kw.pop("s1", {}))], operation="assembly", request_id="r", through_bore_mm=bore, **kw)


def test_the_through_bore_goes_through_the_suns_the_shafts_the_hub_and_the_carrier_plate():
    asm = bored_request().execute().result
    suns = [m for m in asm.members if m.role == "sun"]
    assert [m.bore_mm for m in suns] == [7.0, 7.0] and all(m.bore_mm is None for m in asm.members if m.role != "sun")
    by = {m.member_id: m for m in asm.construction}
    for key in ("stage0.input_shaft", "stage0.carrier_hub", "stage1.output_shaft"):
        assert min(r for r, _ in by[key].profile_mm) == pytest.approx(3.5) and by[key].dims_mm["id"] == 7.0, key        # hollow: inner radius = bore / 2
    assert min(r for r, _ in by["stage1.carrier_plate_back"].profile_mm) == pytest.approx(3.5)
    assert not [m for m in asm.construction if "bore_exceeds_member" in m.flags]
    assert asm.to_dict()["members"][0]["bore_mm"] == 7.0


def test_a_bore_that_does_not_fit_a_member_is_flagged_and_that_member_stays_solid():
    asm = bored_request(bore=25.0, s0={"input_shaft_section": ShaftSectionSpec("i", 10.0)}).execute().result
    sun = [m for m in asm.members if m.role == "sun"][0]
    assert sun.bore_mm is None and "bore_exceeds_member" in sun.flags                       # the sun root (19.5 mm) is smaller than the 25 mm bore: said, not hidden
    shaft = next(m for m in asm.construction if m.member_id == "stage0.input_shaft")
    assert "bore_exceeds_member" in shaft.flags and min(r for r, _ in shaft.profile_mm) == 0.0


def test_the_bore_alone_opts_in_and_without_it_nothing_changes():
    resp = bored_request().execute()
    assert resp.result.construction                                                          # derived members, all marked
    plain = GearboxRequest([planetary(0)], operation="assembly", request_id="r").execute().result
    assert plain.construction is None and all(m.bore_mm is None for m in plain.members)
    d = GearboxRequest([planetary(0)], operation="assembly", request_id="r").execute().to_dict()
    assert "through_bore_mm" not in GearboxRequest([planetary(0)], request_id="r").to_dict() and "bore_mm" not in d["result"]["members"][0]
    full = resp.to_dict()
    assert GearboxResponse.from_dict(full).to_dict() == full                                 # the strict round trip of the new fields


def test_the_joints_are_drawn_a_spline_as_a_ring_a_key_as_a_post_and_integral_means_no_joint():
    spline = KeyOrSplineSpec("sp", "spline", 6.0, 8.0, tooth_contact_height_mm=0.5)
    key = KeyOrSplineSpec("k", "key", 8.0, 10.0, key_width_mm=2.0, key_height_mm=2.0, n_keys=2)
    st = planetary(0, key_or_spline_in=spline, key_or_spline_out=key, input_shaft_section=ShaftSectionSpec("in", 6.0))
    asm = assembly([st])[1]
    by = {m.member_id: m for m in asm.construction}
    sp = by["stage0.spline_in"]
    assert sp.role == "spline" and sp.dims_mm["length"] == 8.0 and "spline_drawn_as_ring" in sp.flags
    assert min(r for r, _ in sp.profile_mm) == 3.0 and max(r for r, _ in sp.profile_mm) == 3.5
    ky = by["stage0.key_out"]
    assert ky.role == "key" and ky.instances == 2 and "key_drawn_as_round_post" in ky.flags and ky.instance_orbit_mm == 5.0
    integral = planetary(0, input_joint="integral", output_joint="integral", input_shaft_section=ShaftSectionSpec("in", 6.0))
    asm2 = assembly([integral])[1]
    assert not [m for m in asm2.construction if m.role in ("key", "spline")]
    assert "integral_with_sun" in next(m for m in asm2.construction if m.role == "input_shaft").flags
    assert "integral_with_carrier" in next(m for m in asm2.construction if m.role == "output_shaft").flags


def test_an_integral_joint_cannot_also_have_a_key_or_spline_and_only_integral_is_a_choice():
    with pytest.raises(ValueError, match="integral"):
        planetary(0, input_joint="integral", key_or_spline_in=KeyOrSplineSpec("k", "key", 6.0, 8.0))
    with pytest.raises(ValueError, match="integral"):
        planetary(0, output_joint="glued")


def test_the_next_stage_sun_cut_on_the_hub_is_marked_on_the_hub_and_ring_pins_are_drawn():
    pins = RingRimFixationSpec(d_f_ring_mm=66.0, rim_thickness_mm=6.0, b_ring_mm=10.0, m_n_mm=1.0, fixation_kind="pins", n_fasteners=4, fastener_diameter_mm=3.0, bolt_circle_diameter_mm=80.0)
    asm = assembly([planetary(0, ring_rim_fixation=pins), planetary(1, input_joint="integral")])[1]
    hub = next(m for m in asm.construction if m.role == "carrier_hub")
    assert "integral_with_next_sun" in hub.flags
    p = next(m for m in asm.construction if m.role == "flange_pin")
    assert p.instances == 4 and not [m for m in asm.construction if m.role == "flange_bolt"]


# ---- C2: the core takes the bore into account (hollow DIN 743 sections, the sun's rim factor) and derived members keep a wall
from motor_ai_sim.gears import rate_shaft_din743                                          # noqa: E402


def test_a_hollow_shaft_section_is_rated_with_the_annulus_and_the_record_is_unchanged_without_a_bore():
    solid = ShaftSectionSpec("s", 12.0)
    hollow = ShaftSectionSpec("s", 12.0, inner_diameter_mm=7.0)
    assert "inner_diameter_mm" not in solid.to_dict() and hollow.to_dict()["inner_diameter_mm"] == 7.0
    assert ShaftSectionSpec.from_dict(hollow.to_dict()) == hollow
    a = rate_shaft_din743(solid, torque_duty_Nm=10.0)
    b = rate_shaft_din743(hollow, torque_duty_Nm=10.0)
    w_t = math.pi * (12 ** 4 - 7 ** 4) / (16 * 12)
    assert b.stress_summary["tau_ta_MPa"] == pytest.approx(10.0 * 1000 / w_t)
    assert b.stress_summary["tau_ta_MPa"] > a.stress_summary["tau_ta_MPa"] and b.min_safety_factor < a.min_safety_factor
    assert "hollow_section_annulus_moduli" in b.flags and b.applicability_evidence["wall_mm"] == 2.5
    assert not [f for f in a.flags if "hollow" in f]
    thin = rate_shaft_din743(ShaftSectionSpec("t", 12.0, inner_diameter_mm=11.0), torque_duty_Nm=1.0)
    assert "thin_wall_hollow_shaft_DIN743_solid_notch_factors" in thin.flags                  # a 0.5 mm wall: said
    for bad in (12.0, 0.0, -1.0):
        with pytest.raises(ValueError):
            ShaftSectionSpec("x", 12.0, inner_diameter_mm=bad)


def robot_stage(i, m, z, b, **kw):
    return PlanetaryStageSpec(f"s{i}", gear(z[0], m, b), gear(z[1], m, b), gear(z[2], m, b, is_internal=True), stage_id=f"stage_{i}", **kw)


def min_sf(result):
    vals = []
    for st in result.stage_results:
        for pr in st.pair_ratings.values():
            for g in (pr.gear1_rating, pr.gear2_rating):
                if g.S_F is not None:
                    vals.append((g.member_name, g.S_F))
    return dict(vals)


def test_the_through_bore_gives_the_sun_the_wall_it_leaves_and_the_rating_reads_it():
    base = [robot_stage(0, 0.5, (22, 44, 110), 4.0)]
    req0 = GearboxRequest(base, operation="point", request_id="r")
    d_f = 0.5 * (22 - 2.5)                                                                      # root diameter of m0.5 z22 (x = 0): 9.75 mm
    sun_spec = PlanetaryStageSpec.from_dict(req0.to_dict()["stages"][0]).sun
    assert sun_spec.rim_thickness_mm is None
    r_solid = req0.execute().result
    r_ok = GearboxRequest(base, operation="point", request_id="r", through_bore_mm=7.0).execute().result
    r_thin = GearboxRequest(base, operation="point", request_id="r", through_bore_mm=8.2).execute().result
    import json
    text = lambda r: json.dumps(r.to_dict())                                                    # noqa: E731
    assert "bored_rim_thin_Y_B_applied" not in text(r_solid) and "through_bore" not in text(r_solid)
    assert "bored_rim_thin_Y_B_applied" not in text(r_ok)                                       # wall 1.375 = 1.22 x h_t: at the ISO 6336-3 limit, no penalty
    assert "bored_rim_thin_Y_B_applied" in text(r_thin)                                         # wall 0.775 = 0.69 x h_t: Y_B applies, said
    sf = lambda r: r.stage_results[0].pair_ratings["sun_planet"].gear1_rating.S_F               # the sun's bending safety   # noqa: E731
    assert sf(r_ok) == pytest.approx(sf(r_solid)) and sf(r_thin) < sf(r_solid)                  # the thin rim lowers the sun's bending safety
    assert d_f - 7.0 == pytest.approx(2.75)                                                     # (the sun's rim is half of this: 1.375 mm)


def test_a_bore_wider_than_the_sun_root_leaves_the_rating_as_it_was():
    base = [robot_stage(0, 0.5, (22, 44, 110), 4.0)]
    a = GearboxRequest(base, operation="point", request_id="r").execute().result
    b = GearboxRequest(base, operation="point", request_id="r", through_bore_mm=15.0).execute().result
    assert min_sf(a) == min_sf(b)


def test_a_bore_makes_the_given_shaft_sections_hollow_in_the_rating_only():
    st = robot_stage(0, 0.8, (18, 36, 90), 7.5, input_shaft_section=ShaftSectionSpec("in", 12.0), output_shaft_section=ShaftSectionSpec("out", 7.0))
    req = GearboxRequest([st], operation="point", request_id="r", through_bore_mm=7.0)
    assert req.to_dict()["stages"][0]["input_shaft_section"].get("inner_diameter_mm") is None            # the request is stored as the user gave it
    rated = req.build_gearbox().stages[0]
    assert rated.input_shaft_section.inner_diameter_mm == 7.0                                             # what the DIN 743 check sees: hollow
    assert rated.output_shaft_section.inner_diameter_mm is None                                           # a 7 mm shaft cannot hold a 7 mm bore: left solid
    assert req.stages[0].input_shaft_section.inner_diameter_mm is None
    none = GearboxRequest([st], operation="point", request_id="r").build_gearbox().stages[0]
    assert none.input_shaft_section.inner_diameter_mm is None and none.sun.rim_thickness_mm is None       # no bore: the stages the rating sees are the request's own


def test_derived_members_keep_a_wall_round_the_bore_and_an_integral_hub_is_the_next_sun_blank():
    s0 = robot_stage(0, 0.5, (22, 44, 110), 4.0, planet_bearing=bearing("pb", 4.0, 9.0, 4.0))
    s1 = robot_stage(1, 0.8, (18, 36, 90), 7.5, planet_bearing=bearing("pb", 4.0, 9.0, 4.0), input_joint="integral")
    asm = GearboxRequest([s0, s1], operation="assembly", request_id="r", through_bore_mm=7.0).execute().result
    by = {m.member_id: m for m in asm.construction}
    shaft = by["stage0.input_shaft"]
    assert shaft.dims_mm["od"] >= 7.0 + 3.0 and "thin_wall" not in shaft.flags and "bore_exceeds_member" not in shaft.flags       # derived shafts are lifted: bore + 2 x 1.5 mm
    assert any("lifted to the bore" in f for f in shaft.derived_fields)
    sun1 = [m for m in asm.members if m.role == "sun" and m.stage_index == 1][0]
    hub = by["stage0.carrier_hub"]
    assert hub.dims_mm["od"] == pytest.approx(sun1.outline.d_f_mm) and "integral_with_next_sun" in hub.flags       # the hub IS the sun blank
    assert any("sun blank" in f for f in hub.derived_fields)


def test_a_given_member_with_a_wall_under_one_millimetre_is_flagged_thin():
    st = robot_stage(0, 0.5, (22, 44, 110), 4.0, output_shaft_section=ShaftSectionSpec("o", 7.8), input_shaft_section=ShaftSectionSpec("i", 12.0))
    asm = GearboxRequest([st], operation="assembly", request_id="r", through_bore_mm=7.0).execute().result
    out = next(m for m in asm.construction if m.role == "output_shaft")
    assert "thin_wall" in out.flags                                                           # 0.4 mm wall: flagged, not hidden
    assert "thin_wall" not in next(m for m in asm.construction if m.role == "input_shaft").flags      # a 2.5 mm wall is fine
