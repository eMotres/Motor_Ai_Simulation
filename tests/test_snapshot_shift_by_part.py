"""The time-to-limit snapshot (``rescale_map_to_nodes``) shifts a vertex shared by several parts by the mean over the distinct PARTS touching it, never over
its triangles (2026-12-21).  Measured case: M1-L200-15t take-off, a periodic 90° wedge whose solve ties the two cuts to 0.000 K; the snapshot then gave the
rotor-surface node 125.3 °C at 0° and 112.0 °C at 90° because it saw 2 rotor + 3 gap-air triangles on one cut and 2 + 2 on the other."""
from __future__ import annotations

import math

import pytest

ROTOR, GAP, STATOR, COIL = 5, 64, 1, 2


def _half_fan(centre_deg, r0, tags, verts, tris, doms):
    """A half fan of len(tags) triangles round the vertex at (r0, centre_deg) - what one cut of a wedge sees - opening towards the inside of the wedge."""
    c = len(verts)
    a = math.radians(centre_deg)
    cx, cy = r0 * math.cos(a), r0 * math.sin(a)
    verts.append((cx, cy))
    # the half plane on the wedge side: from the radial outward direction round to the radial inward one
    inward = 1.0 if centre_deg == 0 else -1.0
    ring = []
    for k in range(len(tags) + 1):
        phi = a + inward * math.pi * k / len(tags)
        ring.append(len(verts))
        verts.append((cx + 1.0 * math.cos(phi), cy + 1.0 * math.sin(phi)))
    for k, tag in enumerate(tags):
        tris.append((c, ring[k], ring[k + 1]))
        doms.append(tag)
    return c


def _two_cut_map():
    verts, tris, doms = [], [], []
    a = _half_fan(0, 73.15, [ROTOR, ROTOR, GAP, GAP, GAP], verts, tris, doms)        # the 0° cut: 2 rotor + 3 gap triangles
    b = _half_fan(90, 73.15, [GAP, GAP, ROTOR, ROTOR], verts, tris, doms)           # the 90° cut: 2 + 2
    # a stator triangle and a coil triangle elsewhere, one part each
    n = len(verts)
    verts += [(90.0, 10.0), (91.0, 10.0), (90.0, 11.0), (95.0, 20.0), (96.0, 20.0), (95.0, 21.0)]
    tris += [(n, n + 1, n + 2), (n + 3, n + 4, n + 5)]
    doms += [STATOR, COIL]
    T = [100.0] * len(verts)
    m = {"ok": True, "vertices": [list(v) for v in verts], "triangles": [list(t) for t in tris], "domain_per_tri": doms,
         "temperature_per_node": T, "T_max": 100.0, "T_min": 100.0,
         "components": {"rotor": {"avg": 100.0, "max": 100.0}, "stator": {"avg": 100.0, "max": 100.0},
                        "winding": {"avg": 100.0, "max": 100.0}}}
    return m, a, b, n


def test_a_cut_vertex_and_its_image_get_the_same_shift_whatever_their_triangle_counts():
    from motor_ai_sim.routes.thermal import rescale_map_to_nodes
    m, a, b, _ = _two_cut_map()
    out = rescale_map_to_nodes(m, {"rotor": 0.0, "stator": 80.0, "winding": 150.0})
    T = out["temperature_per_node"]
    # rotor shift -100, gap = mean(rotor, stator) = -60: the interface vertex is the mean of the two PARTS, (-100 - 60) / 2 = -80
    assert T[a] == pytest.approx(20.0, abs=1e-9)
    assert T[b] == pytest.approx(20.0, abs=1e-9)
    # the old triangle-weighted rule gave (2*-100 + 3*-60) / 5 = -76 at 0° and -80 at 90°: a 4 K step between two tied nodes
    assert abs(T[a] - T[b]) < 1e-9


def test_a_vertex_inside_one_part_moves_by_that_part_alone():
    from motor_ai_sim.routes.thermal import rescale_map_to_nodes
    m, a, b, n = _two_cut_map()
    out = rescale_map_to_nodes(m, {"rotor": 0.0, "stator": 80.0, "winding": 150.0})
    T = out["temperature_per_node"]
    assert T[n] == pytest.approx(80.0) and T[n + 3] == pytest.approx(150.0)    # stator -20, winding +50
    # the rim of the 0° fan: a vertex touching only rotor triangles, one touching only gap triangles
    assert T[a + 1] == pytest.approx(0.0)                                      # first rim vertex: rotor only
    assert T[a + 6] == pytest.approx(40.0)                                     # last rim vertex: gap only (-60)
    assert T[a + 3] == pytest.approx(20.0)                                     # the rim vertex between rotor and gap


def test_the_solved_map_is_not_touched_and_the_snapshot_is_marked():
    from motor_ai_sim.routes.thermal import rescale_map_to_nodes
    m, *_ = _two_cut_map()
    before = list(m["temperature_per_node"])
    out = rescale_map_to_nodes(m, {"rotor": 0.0, "stator": 80.0})
    assert m["temperature_per_node"] == before and out is not m
    assert out["transient_snapshot"]["kind"] == "time_to_limit"
    assert out["T_min"] == pytest.approx(min(out["temperature_per_node"]), abs=0.05)
