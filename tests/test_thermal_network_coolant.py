"""A motor cooled by a liquid gives its heat to the COOLANT, not to the room (2026-12-24).

The four-node network behind the heat-up times and the first continuous rating sent every watt to the room.  With coolant at another
temperature than the room it could not reproduce the map it was fitted to: the holders' rims in the jacket carried 19 to 32 % of the losses
of four stored motors to the wrong place, the machine settled some 20 K too cold, and a cold start began at the room, not at the coolant.
"""
from __future__ import annotations

import numpy as np
import pytest

from motor_ai_sim import thermal_duty_cycle as dc
from tests.test_bearing_holder_network import T_AMB, _rim_net

T_IN, T_OUT = T_AMB + 25.0, T_AMB + 31.0                       # the coolant; the jacket on the rims is given at its outlet
NODES = {"winding": "W", "stator": "S", "rotor": "R", "magnet": "M"}
P = {"W": 10.0, "S": 1.0, "R": 2.0, "M": 0.2}
CAPS = {n: 30.0 for n in NODES}


def _machine(t_in=T_IN, t_out=T_OUT, mode="liquid", scale=1.0):
    """``(steady map, temperatures)`` of a small machine solved exactly: winding, stator, rotor, magnets and the REAL bearing and holder network with
    its rims in the jacket, every path with its own medium."""
    net = _rim_net({"h_W_per_m2K": 1060.0, "t_sink_c": t_out, "source": "test"})
    names = ["W", "S", "R", "M"] + [n["name"] for n in net["nodes"]]
    ix = {n: i for i, n in enumerate(names)}
    K, q = np.zeros((len(names),) * 2), np.zeros(len(names))

    def tie(a, b, g, t=0.0):
        K[ix[a], ix[a]] += g
        if b is None:
            q[ix[a]] += g * t
            return
        K[ix[b], ix[b]] += g
        K[ix[a], ix[b]] -= g
        K[ix[b], ix[a]] -= g
    for n in net["nodes"]:
        q[ix[n["name"]]] += float(n.get("q_W") or 0.0)
        if n["G_W_per_K"] > 0.0:
            tie(n["name"], None, n["G_W_per_K"], n["t_sink_c"])
    for l in net["links"]:
        tie(l["a"], l["b"], l["G_W_per_K"])
    for s in net["sinks"]:
        tie(s["node"], "R" if 6 in s["tags"] else "S", s["G_W_per_K"])
    G = {"ws": 1.0, "rs": 0.05, "mr": 0.05, "house": 0.8, "bore": 0.02}
    tie("W", "S", G["ws"]), tie("R", "S", G["rs"]), tie("M", "R", G["mr"])
    tie("S", None, G["house"], t_in), tie("R", None, G["bore"], t_in)
    for n, p in P.items():
        q[ix[n]] += scale * p
    T = dict(zip(names, np.linalg.solve(K, q)))
    from motor_ai_sim.simulation import bearing_holder as bh
    solved = {"nodes": [{"name": n["name"], "t_c": T[n["name"]], "heat_removed_W": n["G_W_per_K"] * (T[n["name"]] - n["t_sink_c"])} for n in net["nodes"]],
              "sinks": [{"name": s["name"], "heat_removed_W": s["G_W_per_K"] * (T["R" if 6 in s["tags"] else "S"] - T[s["node"]])} for s in net["sinks"]],
              "node_links": [{"name": l["name"], "heat_W": l["G_W_per_K"] * (T[l["a"]] - T[l["b"]])} for l in net["links"]]}
    node = {**bh.summarize(solved, net, t_ambient_c=T_AMB), "mode": "solved"}
    house, bore = G["house"] * (T["S"] - t_in), G["bore"] * (T["R"] - t_in)
    film = {"mode": mode, "t_in_c": (t_in if mode == "liquid" else None), "t_sink_c": t_out, "area_m2": 0.004}
    steady = {
        "components": {n: {"avg": T[k], "max": T[k]} for n, k in NODES.items()},
        "cooling": {"outer": film, "inner": film, "bearing_node": node,
                    "heat_budget": {"losses_W": 13.3, "housing_W": house, "bore_W": bore, "gap_W": G["rs"] * (T["R"] - T["S"]),
                                    "shaft_ends_W": 0.0, "bearings_W": node["shaft_to_bearings_W"], "coil_W": P["W"]}},
        "P_cu_exact_W": P["W"], "P_mag_eddy_W": P["M"], "ambient_temp": T_AMB}
    return steady, {n: float(T[k]) for n, k in NODES.items()}


def _segment(node_blk, scale=1.0):
    """The machine's own losses, the bearing friction where the reduced holder network puts it."""
    d = node_blk["delta"]
    return dc.Segment("point", 1.0, {"winding": scale * P["W"], "stator": scale * P["S"] + d["P_to_stator_W"],
                                     "rotor": scale * P["R"] + d["P_to_rotor_W"], "magnet": scale * P["M"]}, copper_feedback=False)


def _imbalance(net, seg, T):
    d, _p, _f = dc._derivatives(seg, {net.rep(n): t for n, t in T.items()}, net, CAPS)
    return max(abs(v) * CAPS[n] for n, v in d.items())


def test_the_network_is_in_balance_at_the_temperatures_of_its_own_map():
    steady, T = _machine()
    net = dc.network_from_steady(steady)
    assert not net.merged and T["stator"] > T_OUT
    assert _imbalance(net, _segment(steady["cooling"]["bearing_node"]), T) < 1e-3          # 13 W go through
    # … and it comes to rest there when it is marched from the coolant
    rest = dc.steady_state(_segment(steady["cooling"]["bearing_node"]), net, CAPS)
    assert all(rest[n] == pytest.approx(T[n], abs=0.1) for n in NODES)


def test_what_goes_to_the_coolant_is_stated_beside_the_sums():
    steady, T = _machine()
    d = steady["cooling"]["bearing_node"]["delta"]
    assert 0.0 < d["G_stator_coolant_W_per_K"] < d["G_stator_air_W_per_K"]
    assert 0.0 < d["G_rotor_coolant_W_per_K"] < d["G_rotor_air_W_per_K"]
    assert d["coolant_sink_c"] == T_OUT
    net = dc.network_from_steady(steady)
    assert net.sink_c == {"housing": T_IN, "bore": T_IN, "stator_coolant": T_IN, "rotor_coolant": T_IN}
    # the sums are what they were: the room's part and the coolant's part
    assert net.G["s_holders"] == pytest.approx(d["G_stator_air_W_per_K"] - d["G_stator_coolant_W_per_K"])


def test_a_cold_start_is_the_coolant_when_that_is_warmer_than_the_room():
    steady, _T = _machine()
    net = dc.network_from_steady(steady)
    seg = _segment(steady["cooling"]["bearing_node"])
    r = dc.time_to_limits(seg, net, CAPS, [("winding", "winding", 70.0, 0.0)])
    assert r["start_state_c"] == {n: T_IN for n in NODES}
    # colder coolant than the room: the machine has been standing in the room
    cold, _ = _machine(t_in=T_AMB - 20.0, t_out=T_AMB - 15.0)
    assert dc.network_from_steady(cold).t_start_c == T_AMB


def test_a_coolant_at_the_temperature_of_the_room_changes_nothing():
    """The motors with a typed water film: their coolant IS the ambient of the request."""
    steady, T = _machine(t_in=T_AMB, t_out=T_AMB, mode="manual")
    net = dc.network_from_steady(steady)
    d = steady["cooling"]["bearing_node"]["delta"]
    assert net.sink_c == {} and "sink_c" not in net.as_record()
    assert "stator_coolant" not in net.G and net.G["s_holders"] == pytest.approx(d["G_stator_air_W_per_K"])
    assert net.t_start_c == T_AMB
    assert _imbalance(net, _segment(steady["cooling"]["bearing_node"]), T) < 1e-3
