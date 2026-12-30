"""The air inside a CLOSED machine takes the rotor's heat to the end covers (2026-12-30).

A housed rotor had two ways out in the thermal map: across the air gap, and along the
shaft into the bearings.  Its end faces turn in the motor's own air, the coil heads stand
in the same air and the end covers close it in; that way was missing, and the magnets of a
closed machine came out too hot.  Pinned here:

  * closed = on without being asked, open = off, and a word says why;
  * the energy closes wherever the covers hang: holder, holder and rim, housing, core;
  * faces nobody stated are the least they can be, stated ones are taken as they are;
  * the lumped network behind the heat-up times is the machine of the map;
  * the records, the picture of the heat paths, the NDA, and the maps solved before.
"""
from __future__ import annotations

import json
import math

import numpy as np
import pytest
from fastapi import HTTPException

from motor_ai_sim import thermal_duty_cycle as dc
from motor_ai_sim.simulation import bearing_holder as bh
from motor_ai_sim.simulation import cooling_models as cm
from tests.test_bearing_holder_network import (CARD_618_8, DOM_SHAFT, DOM_STATOR, L_STACK, T_AMB,
                                               _solve as _conduct)

COIL = 2
PART = {DOM_STATOR: "stator", COIL: "winding", DOM_SHAFT: "rotor"}
FACES = {"rotor_face_mm2": 4000.0, "holder_face_mm2": 3000.0, "rim_face_mm2": 800.0,
         "winding_mm2": 2000.0}
STATED = {"inside_air": {"A": FACES, "B": FACES, "source": "test"}}
#: What the section and the coils of a machine show when nobody stated anything.
SECTION = {"rotor_face_m2": 90e-6, "winding_m2": 150e-6, "r_bore_m": 0.012, "r_od_m": 0.024}


def _holders(*, holder_to="stator", coolant=None, friction=0.0):
    cad = {"holder": {"contact_core_mm2": 60.0, "film_area_mm2": 600.0, "char_len_mm": 24.0,
                      "arm_segments_mm": [[4.0, 40.0], [4.0, 30.0]],
                      **({"coolant_area_mm2": 150.0} if coolant else {})}}
    ends = [{"end": e, "card": CARD_618_8, "f_r_n": 0.18, "p_w": friction,
             "geom": bh.end_geometry(end=e, cad=cad, card=CARD_618_8, stack_m=L_STACK,
                                     shaft_area_stack_m2=49.64e-6, shaft_bore_d_m=5.9e-3,
                                     stator_od_m=0.024, stator_bore_m=0.012, closed=True,
                                     inside_air=True, body_has_covers=holder_to != "stator")}
            for e in "AB"]
    return bh.network(ends=ends, k_shaft=42.0, rpm=13000, t_ambient_c=T_AMB, air_mode="still",
                      air_speed_mps=0.0, holder_wall_c={}, emissivity=0.9, symmetry_mult=1,
                      shaft_tags=[DOM_SHAFT], stator_tags=[DOM_STATOR], holder_to=holder_to,
                      coolant=coolant)


def _air(net=None, *, cad=STATED, body=None, rpm=13000.0, winding=(COIL,)):
    names = {n["name"] for n in (net or {}).get("nodes") or []}
    ends = [{"end": e, "r_seat_m": 0.008, **{k: "brg%s_%s" % (e, k) if "brg%s_%s" % (e, k) in names else None
                                             for k in ("holder", "rim")}} for e in "AB"]
    return bh.inside_air(cad, ends=ends, rpm=rpm, r_rotor_m=0.012, default=SECTION,
                         rotor_parts=[("hub", [DOM_SHAFT], 0.0)], winding_tags=list(winding),
                         stator_tags=[DOM_STATOR], body=body, t_air_c={}, t_ambient_c=T_AMB,
                         symmetry_mult=1)


# ---------------------------------------------------------------------------
# The film and the faces
# ---------------------------------------------------------------------------

def test_the_film_is_the_free_discs_and_there_is_none_at_rest():
    f = cm.end_space_h(rpm=3000.0, radius_m=0.07, t_film_c=90.0)
    air = cm.air_properties(90.0)
    re = 3000.0 * 2.0 * math.pi / 60.0 * 0.07 ** 2 / air.nu
    assert f["re_omega"] == pytest.approx(re) and re < 2.4e5
    assert f["h_W_per_m2K"] == pytest.approx(0.36 * math.sqrt(re) * air.k / 0.07)
    assert 35.0 < f["h_W_per_m2K"] < 50.0
    half = cm.end_space_h(rpm=750.0, radius_m=0.07, t_film_c=90.0)["h_W_per_m2K"]
    assert half == pytest.approx(0.5 * f["h_W_per_m2K"])
    rest = _air(rpm=0.0)
    assert rest["mode"] == "off" and not (rest["nodes"] or rest["links"] or rest["sinks"])


def test_faces_nobody_stated_are_the_section_and_a_flat_cover():
    a = _air(cad={"holder": {}})
    assert a["mode"] == "default" and "the least they can be" in a["note"]
    got = a["ends"][0]["areas_mm2"]
    assert got["rotor_face"] == pytest.approx(90.0) and got["winding"] == pytest.approx(150.0)
    assert got["holder_face"] == pytest.approx(math.pi * (12.0 ** 2 - 8.0 ** 2), abs=0.1)
    assert got["rim_face"] == pytest.approx(math.pi * (24.0 ** 2 - 12.0 ** 2), abs=0.1)
    s = _air()
    assert s["mode"] == "stated" and s["source"] == "test" and "measured on the assembly" in s["note"]
    assert s["ends"][1]["areas_mm2"] == {k[:-4]: v for k, v in FACES.items()}
    # one end stated: the other keeps the least, and the whole is not called stated
    one = _air(cad={"inside_air": {"A": FACES}})
    assert [e["faces"] for e in one["ends"]] == ["stated", "default"] and one["mode"] == "default"


def test_an_end_can_be_said_to_have_no_air_and_a_slip_of_the_pen_is_refused():
    none = _air(cad={"inside_air": {"A": {}, "B": {}}})
    assert none["mode"] == "off" and not none["nodes"]
    assert bh.inside_air_flows({}, none)["why"] == "no_faces"
    with pytest.raises(ValueError, match="states rotor_face_mm2, holder_face_mm2, rim_face_mm2, winding_mm2"):
        _air(cad={"inside_air": {"A": {"rotor_mm2": 10.0}}})
    with pytest.raises(ValueError, match="unknown C"):
        _air(cad={"inside_air": {"C": FACES}})


# ---------------------------------------------------------------------------
# Where the covers hang, and the energy
# ---------------------------------------------------------------------------

def test_the_cover_hands_its_heat_to_what_it_hangs_on():
    ends = lambda a: {(v["b"], round(v["G_W_per_K"] / a["ends"][0]["h_W_per_m2K"] * 1e6, 1))  # noqa: E731
                      for v in a["links"] if v["a"] == "airA"}
    core = _air()
    assert {v["b"] for v in core["links"]} == {"airA_cover", "airB_cover"}   # the cover, at the core
    seat = next(s for s in core["sinks"] if s["name"] == "inside_air_A_core")
    assert seat["tags"] == [DOM_STATOR] and seat["node"] == "airA_cover"
    assert seat["G_W_per_K"] == pytest.approx(3800e-6 * core["ends"][0]["h_W_per_m2K"])
    assert ends(_air(body="heat_path")) == {("heat_path", 3800.0)}
    assert ends(_air(_holders())) == {("brgA_holder", 3800.0)}
    wet = _holders(coolant={"h_W_per_m2K": 1060.0, "t_sink_c": T_AMB, "source": "test"})
    assert ends(_air(wet)) == {("brgA_holder", 3000.0), ("brgA_rim", 800.0)}


def test_the_energy_closes_and_the_rotor_gets_colder():
    """Heat made in the rotor alone, rims in the jacket: with and without the air inside."""
    net = _holders(friction=0.05, coolant={"h_W_per_m2K": 1060.0, "t_sink_c": T_AMB, "source": "test"})
    air = _air(net, winding=())
    how = dict(q_shaft=2e7, h_outer=1000.0)
    was = _conduct(sinks=net["sinks"], nodes=net["nodes"], links=net["links"], **how)
    now = _conduct(sinks=net["sinks"] + air["sinks"], nodes=net["nodes"] + air["nodes"],
                   links=net["links"] + air["links"], **how)
    a, b = (bh.summarize(r, net, t_ambient_c=T_AMB) for r in (was, now))
    f = bh.inside_air_flows(now, air)
    for e, x, y in zip(f["ends"], a["ends"], b["ends"]):
        assert e["from_rotor_W"] == pytest.approx(e["to_covers_W"], abs=3e-4) and e["from_rotor_W"] > 0.1
        assert y["holder_rim_c"] < e["t_air_c"] < e["t_rotor_face_c"]
        assert y["shaft_seat_mean_c"] < x["shaft_seat_mean_c"] - 1.0        # the rotor
        assert y["holder_c"] > x["holder_c"]                                # the cover
        assert (y["shaft_to_bearing_W"] + y["stator_to_holder_W"] + y["friction_W"] + e["to_covers_W"]
                == pytest.approx(y["holder_to_air_W"] + y["holder_to_coolant_W"], abs=5e-4))
    out = now["surfaces"][0]["heat_removed_W"] + b["holders_to_air_W"] + b["holders_to_coolant_W"]
    assert out == pytest.approx(now["q_generated_W"] + b["friction_W"], rel=1e-5)
    assert now["q_generated_W"] == pytest.approx(was["q_generated_W"])


# ---------------------------------------------------------------------------
# The lumped network behind the heat-up times
# ---------------------------------------------------------------------------

LOSS = {"winding": 10.0, "stator": 1.0, "rotor": 2.0, "magnet": 0.2}
CAPS = {n: 30.0 for n in LOSS}
JACKET = {"h_W_per_m2K": 1060.0, "t_sink_c": T_AMB + 31.0, "source": "test"}


def _machine(*, bearings=True, housing=False, coolant=None, friction=0.0):
    """``(steady map, temperatures)`` of a small closed machine solved exactly: its four
    parts, the REAL bearing and holder net and the REAL net of the inside air."""
    body = "heat_path" if housing else "stator"
    net = _holders(holder_to=body, coolant=coolant, friction=friction) if bearings else {}
    air = _air(net, body="heat_path" if housing else None)
    nodes = [*(net.get("nodes") or []), *air["nodes"],
             *([{"name": "heat_path", "G_W_per_K": 0.8, "t_sink_c": T_AMB}] if housing else [])]
    links, sinks = ([*(net.get(k) or []), *air[k]] for k in ("links", "sinks"))
    names = [*LOSS, *(n["name"] for n in nodes)]
    ix = {n: i for i, n in enumerate(names)}
    K, q = np.zeros((len(names),) * 2), np.zeros(len(names))

    def tie(a, g, b=None, t=0.0):
        K[ix[a], ix[a]] += g
        if b is None:
            q[ix[a]] += g * t
            return
        K[ix[b], ix[b]] += g
        K[ix[a], ix[b]] -= g
        K[ix[b], ix[a]] -= g

    t_in = coolant["t_sink_c"] - 6.0 if coolant else T_AMB
    for n in nodes:
        q[ix[n["name"]]] += float(n.get("q_W") or 0.0)
        tie(n["name"], n["G_W_per_K"], t=n["t_sink_c"])
    for v in links:
        tie(v["a"], v["G_W_per_K"], v["b"])
    for s in sinks:
        tie(PART[s["tags"][0]], s["G_W_per_K"], s["node"])
    tie("winding", 1.0, "stator"), tie("rotor", 0.05, "stator"), tie("magnet", 0.05, "rotor")
    tie("rotor", 0.02, t=t_in)
    tie("stator", *((2.0, "heat_path") if housing else (0.8,)), t=t_in)
    for n, p in LOSS.items():
        q[ix[n]] += p
    T = dict(zip(names, np.linalg.solve(K, q).tolist()))
    solved = {
        "nodes": [{**n, "t_c": T[n["name"]], "heat_removed_W": n["G_W_per_K"] * (T[n["name"]] - n["t_sink_c"])}
                  for n in nodes],
        "sinks": [{**s, "t_mean_c": T[PART[s["tags"][0]]],
                   "heat_removed_W": s["G_W_per_K"] * (T[PART[s["tags"][0]]] - T[s["node"]])} for s in sinks],
        "node_links": [{**v, "heat_W": v["G_W_per_K"] * (T[v["a"]] - T[v["b"]])} for v in links]}
    # what the route does with a solved map
    bh.with_inside_air(net, air, solved=solved, part_of=PART, t_ambient_c=T_AMB)
    flows = bh.inside_air_flows(solved, air, holder_to=body, t_ambient_c=T_AMB)
    node = ({**bh.summarize(solved, net, t_ambient_c=T_AMB), "mode": "solved", "holder_to": body}
            if bearings else {"mode": "off"})
    film = {"mode": "liquid" if coolant else "manual", "t_in_c": t_in if coolant else None,
            "t_sink_c": coolant["t_sink_c"] if coolant else T_AMB, "area_m2": 0.004}
    shell = 2.0 * (T["stator"] - T["heat_path"]) if housing else 0.8 * (T["stator"] - t_in)
    return {
        "components": {n: {"avg": T[n], "max": T[n]} for n in LOSS},
        "cooling": {"outer": film, "inner": film, "bearing_node": node, "inside_air": flows,
                    **({"heat_path": {"option": "housing", "body": "housing", "t_body_c": T["heat_path"],
                                      "G_film_W_per_K": 0.8,
                                      "contact": {"G_W_per_K": 2.0, "heat_W": shell}}} if housing else {}),
                    "heat_budget": {"losses_W": sum(LOSS.values()), "coil_W": LOSS["winding"],
                                    "gap_W": 0.05 * (T["rotor"] - T["stator"]), "housing_W": shell,
                                    "bore_W": 0.02 * (T["rotor"] - t_in), "shaft_ends_W": 0.0,
                                    "bearings_W": float(node.get("shaft_to_bearings_W") or 0.0)}},
        "P_cu_exact_W": LOSS["winding"], "P_mag_eddy_W": LOSS["magnet"], "ambient_temp": T_AMB,
    }, {n: T[n] for n in LOSS}


@pytest.mark.parametrize("case, slack", [
    (dict(bearings=False), 2e-3), (dict(bearings=False, housing=True), 2e-3), (dict(), 2e-3),
    (dict(housing=True), 2e-3), (dict(coolant=JACKET), 2e-3),
    # of the friction the few per cent that reach the coil heads are put on the core
    (dict(friction=0.05), 2e-2)],
    ids=["on the core", "on the housing", "on the holders", "holders in the housing", "rims in the jacket",
         "with friction"])
def test_the_time_network_is_the_machine_of_the_map(case, slack):
    steady, T = _machine(**case)
    air = steady["cooling"]["inside_air"]
    assert air["from_winding_W"] > 0.1 and air["from_rotor_W"] > 0.1
    net = dc.network_from_steady(steady)
    assert not net.merged and all(float(g) >= 0.0 for g in net.G.values())
    assert net.G["r_w_inside"] > 0.0
    # covers on the core give nothing to the room themselves
    assert (net.G["winding_inside"] > 0.0) == bool(case.get("bearings", True) or case.get("housing"))
    d = dc.solved_bearing_delta(steady["cooling"])
    seg = dc.Segment("point", 1.0, {**LOSS, "stator": LOSS["stator"] + d["P_to_stator_W"],
                                    "rotor": LOSS["rotor"] + d["P_to_rotor_W"]}, copper_feedback=False)
    rate, _p, flow = dc._derivatives(seg, {net.rep(n): t for n, t in T.items()}, net, CAPS)
    assert max(abs(v) * CAPS[n] for n, v in rate.items()) < slack            # of 13.2 W
    rest = dc.steady_state(seg, net, CAPS)
    assert all(rest[n] == pytest.approx(T[n], abs=0.2 if slack > 0.01 else 0.05) for n in LOSS)
    out = sum(flow.get(k, 0.0) for k in dc.EXTERNAL_FLOWS)
    assert out == pytest.approx(sum(LOSS.values()) + d["P_to_stator_W"] + d["P_to_rotor_W"]
                                + (d.get("P_to_body_W") or 0.0), abs=4.0 * slack)


# ---------------------------------------------------------------------------
# The route
# ---------------------------------------------------------------------------

from tests.test_bearing_path_levels import with_bearings  # noqa: E402,F401
from tests.test_thermal_robotics import (L13_GEO, ROBOT, _solve as _route, em_run,  # noqa: E402,F401
                                         sandbox)

CLOSED = dict(cooling_mode="manual", ambient_temp=40.0, h_conv=300.0, bore_mode="none")


@pytest.fixture(scope="module")
def closed(em_run):                                                         # noqa: F811
    return {k: _route(**CLOSED, inside_air=k) for k in ("auto", "off")}


def test_a_closed_machine_has_the_path_without_being_asked(closed):
    on, off = (closed[k]["cooling"] for k in ("auto", "off"))
    a, hb = on["inside_air"], on["heat_budget"]
    assert a["mode"] == "default" and off["inside_air"] == {"mode": "off", "why": "switched_off"}
    walls = [t for e in a["ends"] for t in (e["t_rotor_face_c"], e["t_winding_c"])]
    core = closed["auto"]["components"]["stator"]["avg"]
    for e in a["ends"]:
        assert min(*walls, core) - 0.5 < e["t_air_c"] < max(walls)
        assert (e["from_rotor_W"] + e["from_winding_W"]
                == pytest.approx(e["to_covers_W"] + e["to_core_W"], abs=1e-3))
    assert a["to_core_W"] > 0.0                         # no bearing node: the covers hang on the core
    assert hb["inside_air_from_rotor_W"] == pytest.approx(a["from_rotor_W"], abs=1e-3)
    assert abs(hb["residual_W"]) < 0.05
    assert abs(hb["rotor_heat_split"]["closure_W"]) < 0.05 and abs(hb["stator_heat_split"]["closure_W"]) < 0.05
    assert not [k for k in off["heat_budget"] if k.startswith("inside_air")]
    assert closed["auto"]["components"] != closed["off"]["components"]


def test_an_open_machine_has_no_air_of_its_own(em_run):                      # noqa: F811
    why = lambda **kw: _route(**kw)["cooling"]["inside_air"]  # noqa: E731
    assert why(cooling_mode="air", air_speed_mps=20.0, ambient_temp=40.0, bore_mode="none", frame="open",
               open_air_speed_mps=5.0) == {"mode": "off", "why": "open"}
    assert why(**ROBOT) == {"mode": "off", "why": "open_ends"}               # a joint without end covers
    with pytest.raises(HTTPException) as bad:
        _route(**CLOSED, inside_air="maybe")
    assert bad.value.status_code in (400, 422)


def test_stated_faces_hang_on_the_holders_and_the_housing_gets_it_all(with_bearings):  # noqa: F811
    r = with_bearings(level="low", **STATED)
    c = r["cooling"]
    a, bn, hp = c["inside_air"], c["bearing_node"], c["heat_path"]
    assert a["mode"] == "stated" and a["to_core_W"] == 0.0
    assert hp["holders_W"] == pytest.approx(bn["shaft_to_bearings_W"] + bn["friction_W"] + a["to_covers_W"], abs=0.02)
    assert abs(c["heat_budget"]["residual_W"]) < 0.05
    # the time network comes to rest where the map stands, as near as it does without the air
    away = []
    for m in (r, with_bearings(level="low", inside_air={"A": {}, "B": {}})):
        net = dc.network_from_steady(m, geometry=L13_GEO, surface_fit=True)
        d = dc.solved_bearing_delta(m["cooling"])
        p_mag, hb = float(m["P_mag_eddy_W"]), m["cooling"]["heat_budget"]
        p_rot = float(hb["rotor_heat_split"]["rotor_W"]) - p_mag
        p_cu = float(m["P_cu_exact_W"])
        seg = dc.Segment("point", 1.0, {
            "winding": p_cu, "magnet": p_mag, "rotor": p_rot + d["P_to_rotor_W"],
            "stator": float(hb["losses_W"]) - p_cu - p_mag - p_rot + d["P_to_stator_W"]}, copper_feedback=False)
        rest = dc.steady_state(seg, net, CAPS)
        away.append(max(abs(rest[n] - m["components"][n]["avg"]) for n in LOSS))
    assert away[0] < away[1] + 1.0


# ---------------------------------------------------------------------------
# The records, the picture, the NDA, and the maps solved before
# ---------------------------------------------------------------------------

def test_the_picture_and_the_record_carry_the_path(closed):
    from motor_ai_sim import duty_results as dr, report as rep
    from motor_ai_sim.thermal_heat_paths import heat_path_model
    on = closed["auto"]
    a = on["cooling"]["inside_air"]
    through = [s for s in heat_path_model(on)["sinks"] if s["mode"] == "inside_air"]
    assert {s["id"] for s in through} == {"end_face_winding", "end_face_rotor", "end_face_magnet"}
    assert sum(s["W"] for s in through) == pytest.approx(
        a["from_rotor_W"] + a["from_winding_W"] - a["to_core_W"], abs=0.01)
    assert not [s for s in heat_path_model(closed["off"])["sinks"] if s["mode"] == "inside_air"]
    row = dr.compact_thermal(on, {}, None)["cooling"]
    assert row["inside_air"]["mode"] == "default" and len(row["inside_air"]["ends"]) == 2
    assert row["heat_budget"]["inside_air_from_winding_W"] == on["cooling"]["heat_budget"]["inside_air_from_winding_W"]
    assert abs(rep.heat_budget_residual_w(on["cooling"])) < 0.05


def test_faces_measured_on_the_assembly_stay_under_the_nda(with_bearings):    # noqa: F811
    from motor_ai_sim import construction_privacy as cp
    c = with_bearings(**STATED)["cooling"]
    assert cp.cooling_is_cad_sensitive({"inside_air": c["inside_air"]})
    assert not cp.cooling_is_cad_sensitive({"inside_air": {"mode": "default", "ends": [{"faces": "default"}]}})
    shut = cp._withhold_cad_paths(c)["inside_air"]
    assert shut == {"mode": "stated", "ends": [], "note": cp.NDA_DETAIL, "detail": cp.NDA_DETAIL}


def test_a_map_from_before_the_path_is_solved_again_where_it_matters():
    from motor_ai_sim import thermal_map_identity as identity

    def snap(**cooling):
        return identity.capture(
            geometry_fingerprint="one", point={"rpm": 1000.0}, cooling={"cooling_mode": "manual", **cooling},
            bearings={"raw": None, "assignment": None, "cards": {}, "lubricants": {}},
            materials={"assignment": {}, "cards": {}, "insulation": {}, "slot_k": 0.0})

    def before(s):
        return {**s, "cooling": {k: v for k, v in s["cooling"].items() if k != "inside_air"}}
    same = dict(point_matches=True, state_matches=True)
    now = snap(frame="housed")
    assert identity.compare(now, now, **same) == (True, "")
    ok, why = identity.compare(before(now), now, **same)
    assert not ok and "air inside a closed motor" in why and "again" in why
    # an open machine and a joint without end covers keep the maps they have
    for kept in (snap(frame="open"), snap(cooling_mode="robotics", end_faces="still")):
        assert "inside_air" not in kept["cooling"]
        assert identity.compare(kept, kept, **same)[0]


# ---------------------------------------------------------------------------
# After the review (2026-12-30): who sees it, what older answers say, other speeds
# ---------------------------------------------------------------------------

_HIDDEN = ("areas_mm2", "delta_by_film", "holder_film", "G_rotor_winding_W_per_K", "G_winding_air_W_per_K")


def _keys(o):
    if isinstance(o, dict):
        for k, v in o.items():
            yield k, v
            yield from _keys(v)
    elif isinstance(o, (list, tuple)):
        for v in o:
            yield from _keys(v)


def _shut(o):
    """Nothing of the path is left in ``o`` but the word that it was calculated."""
    for k, v in _keys(o):
        assert k not in _HIDDEN, k
        if k == "winding_inside_W" or (k.startswith("inside_air_") and k.endswith(("_W", "_pct"))):
            assert v is None, k
        if k == "inside_air" and isinstance(v, dict) and v.get("mode") != "off":
            assert set(v) == {"mode", "ends", "note", "detail"} and v["ends"] == []


@pytest.mark.parametrize("faces", ["default", "default with bearings", "stated"])
def test_a_caller_without_the_nda_sees_nothing_of_the_path(closed, with_bearings, faces):  # noqa: F811
    from motor_ai_sim import construction_privacy as cp, duty_results as dr, mcp_tools as mt, report as rep
    from motor_ai_sim.thermal_heat_paths import heat_path_model
    res = (closed["auto"] if faces == "default" else with_bearings(level="low") if faces != "stated"
           else with_bearings(level="low", **STATED))
    res = json.loads(json.dumps(res, default=str))
    card = json.loads(json.dumps(dr.compact_thermal(res, {}, None), default=str))
    net = dc.network_from_steady(res, geometry=L13_GEO, surface_fit=True).as_record()
    for name, full in (("map", res), ("compact record", card), ("picture", heat_path_model(res)), ("network", net)):
        assert cp.needs_redaction(json.dumps(full, default=str).encode()), name
        _shut(cp.redact(full))
    rows = rep.thermal_budget_rows(cp.redact(res), cp.redact(res))
    assert not [r for r in rows if "inside the motor" in r[0] or r[0].startswith("End covers")]
    assert [r for r in rep.thermal_budget_rows(res, res) if "inside the motor" in r[0]]
    with pytest.raises(AssertionError):
        mt.assert_no_geometry(res)                          # the washed areas may not leave through the MCP
    mt.assert_no_geometry({"inside_air": cp.redact(res)["cooling"]["inside_air"]})


def test_a_network_that_may_be_shown_goes_without_the_inside_legs(closed, monkeypatch):
    from motor_ai_sim import construction_privacy as cp
    monkeypatch.setattr(cp._Ctx, "cad", lambda *a: False)
    net = dc.network_from_steady(closed["auto"], geometry=L13_GEO, surface_fit=True).as_record()
    assert net["G_W_per_K"]["r_w_inside"] > 0.0
    out = cp.redact(net)
    assert out["G_W_per_K"]["r_w_inside"] is None and out["G_W_per_K"]["winding_inside"] is None
    assert out["G_W_per_K"]["w_s"] == net["G_W_per_K"]["w_s"]
    assert "air inside" not in str(out["links"])


def test_the_page_and_the_report_say_how_the_covers_meet_the_room(closed, with_bearings):  # noqa: F811
    from motor_ai_sim import duty_results as dr, report as rep
    res = with_bearings()
    assert res["cooling"]["holder_film"] == "in_housing" and res["cooling"]["bearing_node"]["holders_to_air_W"] == 0.0
    card = dr.compact_thermal(res, {}, None)
    assert ["End covers to the room", "counted in the housing"] in rep.thermal_budget_rows(card, card)
    assert "holder_film" not in closed["auto"]["cooling"]       # no bearings, no covers of their own


def test_a_map_at_standstill_is_still_good_and_an_older_one_gives_its_bearing_temperature():
    from motor_ai_sim import thermal_map_identity as identity

    def snap(rpm, **cooling):
        return identity.capture(
            geometry_fingerprint="one", point={"rpm": rpm}, cooling={"cooling_mode": "manual", **cooling},
            bearings={"raw": None, "assignment": None, "cards": {}, "lubricants": {}},
            materials={"assignment": {}, "cards": {}, "insulation": {}, "slot_k": 0.0})

    def before(s):
        return {**s, "cooling": {k: v for k, v in s["cooling"].items() if k != "inside_air"}}
    same = dict(point_matches=True, state_matches=True)
    assert identity.compare(before(snap(0.0)), snap(0.0), **same) == (True, "")
    now = snap(1000.0)
    assert identity.compare(before(now), now, **same) == (False, identity.OLDER_AIR)
    assert identity.compare(identity.with_inside_air(before(now), now), now, **same)[0]
    # only the path may be missing: other cooling still does not match
    other = snap(1000.0, h_conv=77.0)
    assert not identity.compare(identity.with_inside_air(before(now), other), other, **same)[0]


def test_an_older_coupled_answer_of_a_closed_motor_is_marked_and_nothing_else(monkeypatch):
    from motor_ai_sim import config_archive as ca, duty_results as dr, run_currency as rc
    from motor_ai_sim.routes import family as fam
    shut = {"thermal": {"cooling": {"end_windings": {"mode": "housed"}, "end_faces": {"mode": "off"}}}}
    free = {"thermal": {"cooling": {"end_windings": {"mode": "housed"}, "end_faces": {"mode": "still"}}}}
    wash = {"thermal": {"cooling": {"end_windings": {"mode": "end turns in the airflow"}}}}
    assert rc.closed_motor({"rated": shut, "peak": {}})
    assert not any(rc.closed_motor(n) for n in ({"rated": free}, {"rated": wash}, {"rated": {}}, {}, None))
    monkeypatch.setattr(ca, "state", lambda d, c: ca.ARCHIVED if c == "old" else ca.ACTIVE)
    assert rc.closed_motor({"rated": shut}, "D", "now") and not rc.closed_motor({"rated": shut}, "D", "old")
    run = {"coupled": True, "computed_at": "2026-12-28T10:00:00+00:00", "summary": {"rpm": 1000.0}}
    duty = {"name": "rated", "rpm": 1000.0, "runs": {"current": run}}
    assert rc.superseded(duty, "current", {}, closed=True) == {"reason": "before_inside_air"}
    assert rc.superseded(duty, "current", {}) is None
    for keep in ({**run, "inside_air": "default"}, {**run, "coupled": False}, {**run, "summary": {"rpm": 0.0}}):
        assert rc.superseded({**duty, "rpm": 0.0 if keep["summary"]["rpm"] == 0.0 else 1000.0, "runs": {"current": keep}},
                             "current", {}, closed=True) is None
    row = {"i_cont_A": 12.5, "note": "limited by winding"}
    marked = fam._older_air(row, {"point": {"rpm": 1000.0}}, True)
    assert marked["i_cont_A"] == 12.5 and marked["superseded"] == {"reason": "before_inside_air"}
    assert marked["note"].startswith("limited by winding; solved before") and row["note"] == "limited by winding"
    assert fam._older_air(row, {"point": {"rpm": 1000.0}, "inside_air": "off"}, True) is row
    new = dr.compact_coupled({"coupling": {"point": {"rpm": 1000.0}}, "thermal": {"cooling": {"inside_air": {"mode": "off"}}}})
    assert new["inside_air"] == "off" and "inside_air" not in dr.compact_coupled({"coupling": {}})


@pytest.mark.parametrize("holders", [False, True], ids=["covers on the core", "covers on the holders"])
def test_at_another_speed_the_legs_are_those_of_a_solve_there(em_run, with_bearings, monkeypatch, holders):  # noqa: F811
    """Half the speed: the film of the inside air falls with the square root, and every leg of the fitted network
    becomes what a map solved with the air of half the speed gives it."""
    from motor_ai_sim import coupled_continuous_rating as ccr
    from motor_ai_sim.routes import thermal as th
    cooling = ROBOT if holders else CLOSED

    def solve(**kw):
        th._FIELD_CACHE.clear()
        return with_bearings(**kw) if holders else _route(**CLOSED, **kw)
    full = solve()
    f = ccr.speed_factors(full, cooling, 0.5)
    assert f["inside"] == pytest.approx(0.5 ** 0.5, rel=1e-6)
    real = bh.inside_air
    monkeypatch.setattr(bh, "inside_air", lambda *a, rpm, **k: real(*a, rpm=0.5 * rpm, **k))
    half = solve()
    monkeypatch.undo()
    th._FIELD_CACHE.clear()
    assert half["cooling"]["inside_air"]["from_rotor_W"] < full["cooling"]["inside_air"]["from_rotor_W"]
    want, was = (dc.network_from_steady(m, geometry=L13_GEO, surface_fit=True).G for m in (half, full))
    got = ccr.network_at_speed(dc.network_from_steady(full, geometry=L13_GEO, surface_fit=True),
                               inside_legs=f["inside_legs"]).G
    print({k: (was[k], got[k], want.get(k)) for k in was})
    legs = [k for k in ("r_w_inside", "winding_inside", "r_bearings", "s_holders", "r_s_holders",
                         "r_bearings_body", "w_s") if (was.get(k) or 0.0) > 1e-4]
    assert "r_w_inside" in legs
    for leg in legs:
        assert got[leg] == pytest.approx(want[leg], rel=0.03), leg
    assert got["r_w_inside"] < 0.8 * was["r_w_inside"]
    assert "air inside" in ccr.SPEED_LAW
    assert "inside" not in ccr.speed_factors(_route(**CLOSED, inside_air="off"), CLOSED, 0.5)
