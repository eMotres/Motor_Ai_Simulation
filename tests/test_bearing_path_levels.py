"""The rotor's heat path through the bearings on a stated LEVEL (2026-12-26).

What these tests pin, all without the FEM except the last two:

  * a machine that chose no level gets the numbers it always had, to the digit;
  * the three levels against MEASURED bearings: the low one is not above what was
    measured, the high one meets the greased motor bearings, and low < middle < high;
  * the energy closes, also where the OUTER ring turns and where the holder ends
    in a housing body;
  * the two limits: a path that conducts nothing leaves the temperatures of the
    machine without one; a path without resistance holds the rotor at its seat;
  * a case worked by hand;
  * the air of a closed machine, the fits, and what the answer says of itself.
"""
from __future__ import annotations

import math

import numpy as np
import pytest

from motor_ai_sim.simulation import bearing_holder as bh
from motor_ai_sim.simulation import cooling_models as cm
from tests.test_bearing_holder_network import (DOM_SHAFT, DOM_STATOR, L_STACK, T_AMB,
                                               _solve)

C608 = {"name": "618/8", "d": 8.0, "D": 16.0, "B": 4.0, "n_balls": 10, "ball_d": 2.0}
#: ISO 15 sizes; the ball set of the first is the one stated in the paper.
C104 = {"name": "104", "d": 20.0, "D": 42.0, "B": 12.0, "n_balls": 11, "ball_d": 6.35}
C6206 = {"name": "6206", "d": 30.0, "D": 62.0, "B": 16.0, "n_balls": 9, "ball_d": 9.525}
C6211 = {"name": "6211", "d": 55.0, "D": 100.0, "B": 21.0, "n_balls": 10, "ball_d": 14.288}

GEOM = dict(stack_m=L_STACK, shaft_area_stack_m2=49.64e-6, shaft_bore_d_m=5.9e-3,
            stator_od_m=0.024, stator_bore_m=0.012)
#: An end whose OUTER ring turns: a hub round the ring, the inner ring on a tube.
OUTER = {"rotating_ring": "outer", "shaft_segments_mm": [[2.0, 120.0], [1.0, 60.0, 42.0]],
         "shaft_joints_mm2": [150.0],
         "holder": {"contact_core_mm2": 200.0, "film_area_mm2": 900.0, "char_len_mm": 24.0,
                    "arm_segments_mm": [[4.0, 25.0], [6.0, 40.0]]}}


def _end(cad=None, level=None, p_w=0.05, card=C608, end="A", **kw):
    return {"end": end, "card": card, "f_r_n": 5.0, "f_a_n": 0.0, "p_w": p_w,
            "geom": bh.end_geometry(end=end, card=card, cad=cad, level=level,
                                    **{**GEOM, **kw})}


def _net(ends, holder_to="stator", **kw):
    a = dict(k_shaft=42.0, rpm=3000, t_ambient_c=T_AMB, air_mode="still",
             air_speed_mps=0.0, holder_wall_c={}, emissivity=0.9, symmetry_mult=1,
             shaft_tags=[DOM_SHAFT], stator_tags=[DOM_STATOR], holder_to=holder_to)
    return bh.network(ends=ends, **{**a, **kw})


def _run(net, **kw):
    r = _solve(sinks=net["sinks"], nodes=net["nodes"] + kw.pop("extra", []),
               links=net["links"], **kw)
    return r, bh.summarize(r, net, t_ambient_c=T_AMB)


def _rr(card, level, *, rpm, f_r=0.0, f_a=0.0, t=80.0):
    return 1.0 / bh.bearing_internal(card, rpm=rpm, f_r_n=f_r, f_a_n=f_a, t_c=t,
                                     level=level)["R_ring_to_ring_K_per_W"]


# ---------------------------------------------------------------------------
# Off = as it was
# ---------------------------------------------------------------------------

def test_a_machine_that_chose_no_level_keeps_its_numbers():
    """Recorded from the module before the levels existed; the holder's film
    (the last node, ``delta``) again on 2026-12-27, when it kept its radiation
    and natural convection in moving air.  (1e-12: another machine's exp and
    pow may differ in the last bit.)"""
    net = _net([_end(end="A"), _end(end="B")], rpm=13000, air_mode="wash", air_speed_mps=12.0)
    assert [s["G_W_per_K"] for s in net["sinks"]] == pytest.approx(GOLDEN["sinks"], rel=1e-12)
    assert [v["G_W_per_K"] for v in net["links"]] == pytest.approx(GOLDEN["links"], rel=1e-12)
    assert [n["G_W_per_K"] for n in net["nodes"]] == pytest.approx(GOLDEN["nodes"], rel=1e-12)
    s = _run(net)[1]
    assert not {"level", "path", "basis"} & set(s)
    assert s["delta"] == GOLDEN["delta"]
    assert bh.path_level(None) is None and bh.path_level({"A": {}}) is None


GOLDEN = {
    "sinks": [0.09120258015272438, 0.0718261328445749] * 2,
    "links": [0.13972177900105137, 0.14945479860028194, 0.7311342902899882,
              0.011349423280210717] * 2,
    "nodes": [0.0, 0.0, 0.0, 0.04699879319067054] * 2,
    "delta": {"G_rotor_air_W_per_K": 0.02418, "G_rotor_stator_W_per_K": 0.036953,
              "G_stator_air_W_per_K": 0.042203, "P_to_rotor_W": 0.047887,
              "P_to_stator_W": 0.031501, "P_to_air_W": 0.020612}}


# ---------------------------------------------------------------------------
# The levels beside measured bearings
# ---------------------------------------------------------------------------

def test_the_levels_are_ordered():
    for card, f in ((C608, 5.0), (C104, 40.0), (C6206, 100.0)):
        low, mid, high = (_rr(card, x, rpm=3000, f_r=f) for x in bh.LEVELS)
        assert 0.0 < low < mid < high
        assert high == pytest.approx(bh.MEASURED_MOTOR_RATIO * mid, rel=1e-9)
        assert mid == _rr(card, None, rpm=3000, f_r=f)


def test_the_low_level_is_not_above_the_measured_bearing_with_little_oil():
    """20 x 42 x 12 mm, 40 N axial: 0.09 W/K after run-in at rest, 0.18 at 10 000 rpm
    (Takeuchi et al., TFAWS 2004).  Its test had no air; ours has."""
    assert _rr(C104, "low", rpm=0, f_a=40.0, t=25.0) < 0.12
    assert _rr(C104, "low", rpm=10000, f_a=40.0, t=25.0) < 0.19
    assert _rr(C104, "middle", rpm=0, f_a=40.0, t=25.0) > 0.18


def test_the_high_level_meets_the_greased_motor_bearings():
    """0.88 K/W at a mean diameter of 46 mm (4 kW) and 0.48 K/W at 77.5 mm (15 kW),
    1450 rpm (Kylander 1995, section 5.7)."""
    for card, r0 in ((C6206, 0.88), (C6211, 0.48)):
        assert _rr(card, "high", rpm=1450, f_r=200.0) == pytest.approx(1.0 / r0, rel=0.15)
        assert _rr(card, "low", rpm=1450, f_r=200.0) < 0.5 / r0


def test_the_fits_name_their_clearance_and_the_low_level_takes_the_largest():
    k = cm.air_properties(80.0).k
    low, words = bh.seat_resistance(level="low", fit="loose", d_mm=25.0,
                                    clearance_mm=None, k_air=k)
    assert low == pytest.approx(2.75e-4 + 0.5 * 13e-6 / k, rel=1e-12) and "ISO 286" in words
    said = bh.seat_resistance(level="low", fit="loose", d_mm=25.0, clearance_mm=0.02, k_air=k)[0]
    assert said == pytest.approx(2.75e-4 + 10e-6 / k, rel=1e-12)
    assert bh.seat_resistance(level="low", fit="shrunk", d_mm=25.0, clearance_mm=0.02,
                              k_air=k)[0] == 2.75e-4
    assert bh.seat_resistance(level=None, fit="loose", d_mm=25.0, clearance_mm=0.02,
                              k_air=k)[0] == bh.CONTACT_R_M2K_W
    with pytest.raises(ValueError, match="shrunk"):
        bh.seat_resistance(level="low", fit="glued", d_mm=25.0, clearance_mm=None, k_air=k)


# ---------------------------------------------------------------------------
# Energy, also with the outer ring turning and into a housing body
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("cad", [None, OUTER])
@pytest.mark.parametrize("level", bh.LEVELS)
def test_the_energy_closes_whichever_ring_turns(level, cad):
    net = _net([_end(cad, level), _end(cad, level, end="B")])
    r, s = _run(net, q_shaft=2e7)
    for e in s["ends"]:
        assert (e["shaft_to_bearing_W"] + e["stator_to_holder_W"] + e["friction_W"]
                == pytest.approx(e["holder_to_air_W"], abs=2e-4))
    out = r["surfaces"][0]["heat_removed_W"] + s["holders_to_air_W"]
    assert out == pytest.approx(r["q_generated_W"] + s["friction_W"], rel=1e-4)
    # the delta and its equivalent sources are the solved network again
    d, t = s["ends"][0]["delta"], s["ends"][0]
    tr = t["shaft_seat_mean_c"]
    ts = next(x for x in r["sinks"] if x["name"] == "bearing_A_holder_stator")["t_mean_c"]
    assert (d["G_rotor_air_W_per_K"] * (tr - T_AMB) + d["G_rotor_stator_W_per_K"] * (tr - ts)
            - d["P_to_rotor_W"] == pytest.approx(t["shaft_to_bearing_W"], rel=5e-3))


def test_the_turning_ring_is_the_one_on_the_rotor():
    """Without friction the heat runs hot to cold: rotor, turning ring, balls,
    standing ring, holder."""
    for cad, order in ((None, ("inner_ring_c", "balls_c", "outer_ring_c")),
                       (OUTER, ("outer_ring_c", "balls_c", "inner_ring_c"))):
        e = _run(_net([_end(cad, "low", p_w=0.0)]), q_shaft=2e7)[1]["ends"][0]
        t = [e["shaft_seat_mean_c"], *(e[k] for k in order), e["holder_c"]]
        assert t == sorted(t, reverse=True) and t[0] - t[-1] > 5.0
    with pytest.raises(ValueError, match="needs shaft_segments_mm and holder"):
        _end({"rotating_ring": "outer"}, "low")


def _into_body(level="low", p_w=0.4, g_body=0.3, **kw):
    net = _net([_end(OUTER, level, p_w=p_w, closed=True, body_has_covers=True)],
               holder_to="heat_path")
    return net, *_run(net, extra=[{"name": "heat_path", "G_W_per_K": g_body,
                                   "t_sink_c": T_AMB, "symmetry_mult": 1}], **kw)


def test_a_holder_that_ends_in_the_housing_hands_it_everything():
    net, r, s = _into_body(q_shaft=2e7)
    e = s["ends"][0]
    assert e["holder_to_air_W"] == 0.0                  # the body's skin counts the covers
    body = next(n for n in r["nodes"] if n["name"] == "heat_path")
    assert body["heat_removed_W"] == pytest.approx(
        e["shaft_to_bearing_W"] + e["friction_W"], abs=2e-4)
    # a transient network without a node for the body: the same watts off the rotor
    d = s["delta"]
    assert d["G_rotor_stator_W_per_K"] == 0.0 and d["P_to_stator_W"] == 0.0
    assert (d["G_rotor_air_W_per_K"] * (e["shaft_seat_mean_c"] - T_AMB) - d["P_to_rotor_W"]
            == pytest.approx(e["shaft_to_bearing_W"], rel=2e-3))
    assert d["P_to_rotor_W"] + d["P_to_air_W"] == pytest.approx(0.4, abs=1e-5)


# ---------------------------------------------------------------------------
# The two limits, and a case worked by hand
# ---------------------------------------------------------------------------

def test_a_path_that_conducts_nothing_leaves_the_machine_as_it_was():
    old = _solve()
    e = _end(None, "low", p_w=0.0)
    e["geom"].update(inner_fit_area_m2=0.0, holder_contact_m2=0.0)
    r, s = _run(_net([e]))
    assert s["shaft_to_bearings_W"] == 0.0
    assert np.max(np.abs(np.asarray(r["T_node"]) - np.asarray(old["T_node"]))) < 1e-9


def test_a_path_without_resistance_holds_the_rotor_at_the_seat(monkeypatch):
    monkeypatch.setitem(bh.CONTACT_R_BY_LEVEL, "high", 1e-12)
    e = _end({"shaft_segments_mm": [[1e-6, 1e3]], "inner_fit": "shrunk",
              "holder": OUTER["holder"]}, "high", p_w=0.0)
    e["geom"]["shaft_segments_m"] = e["geom"]["shaft_segments_m"][1:]
    t = _run(_net([e]), q_shaft=2e7)[1]["ends"][0]
    assert t["shaft_to_bearing_W"] > 0.5
    assert t["shaft_seat_mean_c"] == pytest.approx(t["inner_ring_c"], abs=0.01)


def test_a_case_by_hand():
    """All of the rotor's heat through one bearing into a body at a known film:
    each kelvin is a watt times a resistance written out here."""
    net, r, s = _into_body(level="low", p_w=0.0, q_shaft=2e7, h_outer=1e-9)
    e = s["ends"][0]
    q = r["q_generated_W"]                              # the outer film is shut
    assert q > 10.0 and e["shaft_to_bearing_W"] == pytest.approx(q, rel=1e-3)
    k_air = cm.air_properties(80.0).k
    r_shaft = (0.002 / (42.0 * 49.64e-6) + 0.002 / (42.0 * 120e-6) + 0.001 / (42.0 * 60e-6)
               + 2.75e-4 / 150e-6)
    r_outer_seat = 2.75e-4 / (math.pi * 0.016 * 0.004)                         # shrunk in the hub
    r_inner_seat = (2.75e-4 + 0.5 * 9e-6 / k_air) / (math.pi * 0.008 * 0.004)  # h6, 8 mm: 9 um
    b = bh.bearing_internal(C608, rpm=3000, f_r_n=5.0, level="low", rotating_ring="outer")
    r_holder = 0.004 / (167.0 * 25e-6) + 0.006 / (167.0 * 40e-6) + 2.75e-4 / 200e-6
    total = r_shaft + r_outer_seat + b["R_ring_to_ring_K_per_W"] + r_inner_seat + r_holder + 1 / 0.3
    assert e["shaft_seat_mean_c"] - T_AMB == pytest.approx(q * total, rel=2e-3)


# ---------------------------------------------------------------------------
# The air of a closed machine, and what the answer says
# ---------------------------------------------------------------------------

def test_the_covers_of_a_closed_machine_are_counted_once():
    film = lambda **k: _end(None, **k)["geom"]["holder_film_area_m2"]  # noqa: E731
    both = film()
    assert film(closed=True, body_has_covers=True) == both              # nothing asked, nothing moved
    assert film(level="low") == both
    assert film(level="low", closed=True) == pytest.approx(0.5 * both)
    assert film(level="low", closed=True, body_has_covers=True) == 0.0
    stated = _end(OUTER, "low", closed=True)["geom"]["holder_film_area_m2"]
    assert stated == pytest.approx(900e-6)                              # measured stays measured


def test_the_answer_names_the_path_its_watts_and_that_it_is_not_measured():
    s = _run(_net([_end(None, "low"), _end(None, "low", end="B")]))[1]
    assert s["level"] == "low" and "not measured" in s["basis"]
    assert "%.2f W leave the rotor" % s["shaft_to_bearings_W"] in s["path"]
    assert "not measured" in s["path"]
    with pytest.raises(ValueError, match="low, middle, high"):
        bh.path_level({"level": "best"})
    assert bh.path_level({"level": "high"}, "low") == "low"


def test_where_the_holders_heat_the_rotor_the_low_level_is_not_called_safe():
    """A lossless rotor beside a bearing with friction: the watts run inwards."""
    net = _net([_end(OUTER, "low", p_w=1.0)], holder_to="stator")
    s = _run(net, q_shaft=0.0)[1]
    assert s["shaft_to_bearings_W"] < 0.0
    assert "ENTER the rotor" in s["path"] and "(dry contacts" in s["path"]
    assert "not the safe side" in s["path"]


@pytest.mark.parametrize("level", [None, "low"])
def test_the_gap_of_the_cycle_network_is_not_read_off_two_equal_means(level):
    """0.36 W over 0.6 K is not a gap of 0.6 W/K.  Without a level: as it was."""
    from motor_ai_sim import thermal_duty_cycle as dc

    def net(gap_w, t_rotor):
        means = {"winding": 105.0, "stator": 100.0, "rotor": t_rotor, "magnet": t_rotor}
        node = {"mode": "solved", "shaft_to_bearings_W": 1.0,
                "delta": {"G_rotor_air_W_per_K": 0.02, "P_to_rotor_W": 0.1,
                          "P_to_stator_W": 0.0, "P_to_air_W": 0.1},
                **({"level": level} if level else {})}
        return dc.network_from_steady(
            {"components": {n: {"avg": t, "max": t} for n, t in means.items()},
             "cooling": {"bearing_node": node,
                         "gap": {"k_eff": 0.03, "delta_mm": 0.3, "r_mean_mm": 30.0},
                         "heat_budget": {"losses_W": 20.0, "housing_W": 18.0, "gap_W": gap_w,
                                         "bearings_W": 1.0, "coil_W": 15.0}},
             "P_cu_exact_W": 15.0, "P_mag_eddy_W": 1.0, "ambient_temp": T_AMB},
            geometry={"motor_length": 12.0, "air_gap": 0.3, "rotor_outer_radius": 29.85,
                      "stator_inner_radius": 30.15, "magnet_height": 7.0}).links["r_s"]
    closed = 0.03 * math.pi * 0.06 * 0.012 / 0.3e-3                     # conduction alone
    near = net(-0.36, 99.4)
    if level is None:
        assert near["kind"] == "calibrated" and near["G_W_per_K"] == pytest.approx(0.6)
    else:
        assert near["kind"] == "physical" and "times off" in near["why_not_calibrated"]
        assert closed < near["G_W_per_K"] < 1.2 * closed
    far = net(2.7, 115.0)                                               # a fit that means something
    assert far["kind"] == "calibrated" and far["G_W_per_K"] == pytest.approx(0.18)


# ---------------------------------------------------------------------------
# The route
# ---------------------------------------------------------------------------

from tests.test_thermal_robotics import _solve as _route, em_run, sandbox  # noqa: E402,F401

BLOCK = {"A": {"card": "618/8-2Z"}, "B": {"card": "618/8-2Z"}, "preload_n": 0.0}
JOINT = dict(cooling_mode="robotics", ambient_temp=40.0, emissivity=0.9, bore_mode="none",
             end_faces="none", heat_path="housing", frame="housed")


@pytest.fixture()
def with_bearings(em_run, monkeypatch):                                 # noqa: F811
    from motor_ai_sim.routes import thermal as th

    def go(**path):
        block = {**BLOCK, **({"thermal_path": path} if path else {})}
        monkeypatch.setattr(th, "_resolve_mech_losses", lambda *a, **k: {
            "has_any": True, "has_bearings": True, "P_bearings_W": 0.6,
            "P_windage_gap_W": 0.0, "P_windage_faces_W": 0.0, "per_end_W": {"A": 0.3, "B": 0.3},
            "mech": {"bearings": [{"end": "A", "F_r_N": 1.0}, {"end": "B", "F_r_N": 1.0}]},
            "windage": None, "bearing_temp_c": 80.0, "bearing_temp_source": "test",
            "assignment": block, "note": ""})
        return _route(**JOINT)
    return go


def test_the_route_takes_the_level_of_the_configuration_and_closes(with_bearings):
    old = with_bearings()
    assert "level" not in old["cooling"]["bearing_node"]
    low, mid, high = (with_bearings(level=x) for x in bh.LEVELS)
    for r, x in ((low, "low"), (mid, "middle"), (high, "high")):
        bn, hp, hb = (r["cooling"][k] for k in ("bearing_node", "heat_path", "heat_budget"))
        assert bn["level"] == x and "not measured" in bn["path"] and not bn["cad"]
        assert bn["holders_to_air_W"] == 0.0                            # the housing counts them
        inside = r["cooling"]["inside_air"]["to_covers_W"]              # what the air inside hands to the holders
        assert inside > 0.0
        assert hp["holders_W"] == pytest.approx(bn["shaft_to_bearings_W"] + 0.6 + inside, abs=0.01)
        assert hp["heat_to_room_W"] == pytest.approx(
            hp["contact"]["heat_W"] + hp["holders_W"], abs=0.02)
        assert hb["bearings_W"] == pytest.approx(bn["shaft_to_bearings_W"], abs=0.01)
        assert abs(hb["residual_W"]) < 0.05
    t = [r["components"]["magnet"]["avg"] for r in (low, mid, high)]
    assert t[0] > t[1] > t[2]


def test_the_heat_path_picture_shows_the_bearings_and_hides_them_without_the_nda(with_bearings):
    from motor_ai_sim import construction_privacy as cp
    from motor_ai_sim.thermal_heat_paths import heat_path_model
    m = heat_path_model(with_bearings(level="low"))
    s = next(x for x in m["sinks"] if x["id"] == "bearings")
    assert s["active"] and s["mode"] == "conduction" and "level low" in s["note"]
    hid = next(x for x in cp._redact_heat_path_model(m)["sinks"] if x["id"] == "bearings")
    assert hid.get("W") is None and hid["note"] == cp.NDA_DETAIL
