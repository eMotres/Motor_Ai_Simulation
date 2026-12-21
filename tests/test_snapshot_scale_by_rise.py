"""The time-to-limit snapshot (``rescale_map_to_nodes``) SCALES each part's rise above ambient by target rise / solved rise (owner 2026-12-21,
«Да, масштабируй»), instead of shifting the part's level.  Measured case: M1-L200-15t take-off, ambient 35 °C, a runaway steady map with the rotor at
342.1 °C and the limit at 49.38 °C: the shift (-292.72 K) put a pocket-air node solved at 224.2 °C at -68.5 °C.  The numbers below are that case's."""
from __future__ import annotations

import pytest

ROTOR, POCKET, GAP, STATOR, COIL, MAG = 5, 65, 64, 1, 2, 4
AMB = 35.0
STEADY = {"winding": 197.5, "stator": 155.1, "rotor": 342.1, "magnet": 342.2}
LIMIT = {"winding": 186.6, "stator": 128.23, "rotor": 49.38, "magnet": 45.0}


def _m1_map(ambient=AMB):
    """Separate triangles per part (no shared vertices) plus one gap triangle bridging a rotor and a stator vertex."""
    verts, tris, doms, T = [], [], [], []

    def tri(tag, temps):
        n = len(verts)
        for i, t in enumerate(temps):
            verts.append((float(n + i), float(tag)))
            T.append(float(t))
        tris.append((n, n + 1, n + 2))
        doms.append(tag)
        return n

    r = tri(ROTOR, [342.1, 342.1, 342.1])            # at the rotor's mean
    p = tri(POCKET, [224.2, 300.0, 340.0])           # the coolest pocket-air node of the measured map: -68.5 °C after the shift
    s = tri(STATOR, [155.1, 120.0, 175.2])
    w = tri(COIL, [197.5, 189.9, 226.1])
    m = tri(MAG, [342.2, 340.0, 345.7])
    # the gap: one vertex of the rotor triangle, one of the stator triangle, one of its own (a gap-only vertex)
    g = len(verts)
    verts.append((99.0, 99.0))
    T.append(240.0)
    tris.append((r, s, g))
    doms.append(GAP)
    res = {"ok": True, "vertices": [list(v) for v in verts], "triangles": [list(t) for t in tris], "domain_per_tri": doms,
           "temperature_per_node": T, "T_max": max(T), "T_min": min(T),
           "components": {k: {"avg": v, "max": v} for k, v in STEADY.items()}}
    if ambient is not None:
        res["ambient_temp"] = ambient
    return res, dict(r=r, p=p, s=s, w=w, m=m, g=g)


def _rise(part):
    return (LIMIT[part] - AMB) / (STEADY[part] - AMB)


def test_m1_no_node_goes_below_ambient_and_the_old_shift_did():
    from motor_ai_sim.routes.thermal import rescale_map_to_nodes
    m, ix = _m1_map()
    out = rescale_map_to_nodes(m, LIMIT)
    T = out["temperature_per_node"]
    assert min(T) >= AMB - 1e-9 and out["T_min"] >= AMB
    # the pocket-air node: 35 + 0.0468 * (224.2 - 35) = 43.86 °C; the shift put it at 224.2 - 292.72 = -68.5 °C
    assert T[ix["p"]] == pytest.approx(AMB + _rise("rotor") * (224.2 - AMB), abs=1e-9)
    assert 224.2 + (LIMIT["rotor"] - STEADY["rotor"]) == pytest.approx(-68.52, abs=0.01)


def test_a_part_mean_lands_on_its_target_and_its_spread_shrinks_by_the_rise_ratio():
    from motor_ai_sim.routes.thermal import rescale_map_to_nodes
    m, ix = _m1_map()
    T = rescale_map_to_nodes(m, LIMIT)["temperature_per_node"]
    assert T[ix["w"]] == pytest.approx(LIMIT["winding"], abs=1e-9)             # a winding vertex at the winding's mean
    assert T[ix["m"]] == pytest.approx(LIMIT["magnet"], abs=1e-9)
    # the winding's hot spot keeps its place above the mean, scaled: (226.1 - 197.5) * r
    assert T[ix["w"] + 2] - T[ix["w"]] == pytest.approx((226.1 - 197.5) * _rise("winding"), abs=1e-9)
    # the stator vertex the gap touches takes the mean of the stator's and the gap's maps
    r_gap = ((LIMIT["rotor"] + LIMIT["stator"]) / 2 - AMB) / ((STEADY["rotor"] + STEADY["stator"]) / 2 - AMB)
    assert T[ix["g"]] == pytest.approx(AMB + r_gap * (240.0 - AMB), abs=1e-9)
    assert T[ix["s"]] == pytest.approx(AMB + 0.5 * (_rise("stator") + r_gap) * (155.1 - AMB), abs=1e-9)


def test_the_snapshot_names_the_rule_the_ambient_and_each_scale():
    from motor_ai_sim.routes.thermal import rescale_map_to_nodes
    m, _ = _m1_map()
    snap = rescale_map_to_nodes(m, LIMIT)["transient_snapshot"]
    assert snap["rule"] == "scale_rise" and snap["ambient_c"] == AMB
    assert snap["scale"]["rotor"] == pytest.approx(_rise("rotor"), abs=1e-4)
    assert snap["shift_K"]["rotor"] == pytest.approx(LIMIT["rotor"] - STEADY["rotor"], abs=0.01)


def test_without_an_ambient_the_part_is_shifted_as_before():
    from motor_ai_sim.routes.thermal import rescale_map_to_nodes
    m, ix = _m1_map(ambient=None)
    out = rescale_map_to_nodes(m, LIMIT)
    assert out["temperature_per_node"][ix["w"] + 2] == pytest.approx(226.1 + LIMIT["winding"] - STEADY["winding"], abs=1e-9)
    assert out["transient_snapshot"]["ambient_c"] is None and out["transient_snapshot"]["scale"]["winding"] == 1.0


def test_a_part_with_no_rise_to_scale_or_a_target_below_ambient_is_shifted():
    from motor_ai_sim.routes.thermal import rescale_map_to_nodes
    m, ix = _m1_map(ambient=197.0)          # the winding's mean is 0.5 K above it, its target below it
    T = rescale_map_to_nodes(m, LIMIT)["temperature_per_node"]
    assert T[ix["w"] + 2] == pytest.approx(226.1 + LIMIT["winding"] - STEADY["winding"], abs=1e-9)


def test_tied_cut_vertices_stay_tied_under_the_scale():
    from tests.test_snapshot_shift_by_part import _two_cut_map
    from motor_ai_sim.routes.thermal import rescale_map_to_nodes
    m, a, b, _ = _two_cut_map()
    m["ambient_temp"] = 20.0
    T = rescale_map_to_nodes(m, {"rotor": 60.0, "stator": 80.0, "winding": 150.0})["temperature_per_node"]
    assert abs(T[a] - T[b]) < 1e-9
    # rotor r = 40/80, gap r = (70-20)/80: the interface vertex is 20 + mean(0.5, 0.625) * 80 = 65
    assert T[a] == pytest.approx(65.0, abs=1e-9)
