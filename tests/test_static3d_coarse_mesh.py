# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""The one mesh of both presets of the 3-D page: two layers of triangles in the air gap with the sliding ring between them, the same mesh for 48 and for 96 rotor
positions, circles with their corners where the mesh wants them, air above the end turns by the longest wave of the winding, and a mesh without a run."""
from __future__ import annotations

import math
import pathlib

import numpy as np
import pytest

from motor_ai_sim.field3d import settings as S
from motor_ai_sim.simulation.static3d import motor_mesh as M

MATERIALS = {"assignment": {"stator_core": "B15AHV950M", "rotor_core": "B15AHV950M", "magnet": "F52SH_120C", "shaft": "Aluminium_6061"}, "materials": {}}
MOTORS = [("CIANO14 30_10", "L10.yaml"), ("100 mm \u00b7 24s-28p mid-torque", "L15.yaml"), ("CIANO20 150_35 new", "L35.yaml")]


def spec_of(die, config, preset="quick", **more):
    import yaml
    from motor_ai_sim.passport_v1.snapshot import resolve_geometry
    d = pathlib.Path(__file__).resolve().parents[1] / "config" / "dies" / die
    geo = resolve_geometry(*(yaml.safe_load((d / n).read_text(encoding="utf-8")) for n in ("die.yaml", config)))
    machine = S.machine_of(geo)
    s = S.validate({**S.presets(machine["od_mm"], machine["gap_mm"], machine["slots"], machine["poles"])[preset], **more})
    return {"head": {"run_id": "m", "solve_type": s["solve_type"], "preset": preset, "machine": machine}, "geometry": geo, "override": geo, "materials": MATERIALS, "settings": s,
            "inputs": {"current_A_rms": 10.0, "rpm": 3000.0, "connection": "1S", "gamma_deg": 0.0, "mode": "motor", "magnet_temp_c": 20.0, "star_delta": "star"}}


@pytest.fixture(scope="module", autouse=True)
def materials():
    from motor_ai_sim.material_context import set_request_materials
    set_request_materials(MATERIALS)
    yield
    set_request_materials(None)


@pytest.fixture(scope="module")
def section():
    from motor_ai_sim.simulation.static3d.motor_geometry import load_motor_section
    made = {}

    def get(die, config):
        if (die, config) not in made:
            made[die, config] = load_motor_section(spec_of(die, config)["geometry"])
        return made[die, config]
    return get


def leaning(section):
    """How many corners of a part lie on a side of another one, not on its corners."""
    out = 0
    seen = corners(section)
    P = np.array(sorted(seen))
    for r in section.regions:
        for part in M._poly_parts(r.polygon):
            for ring in M._shapely_rings(part):
                q = np.array(ring)
                for a, b in zip(q, np.roll(q, -1, 0)):
                    d, w = b - a, P - a
                    along = w @ d / (d @ d)
                    out += int(((np.abs(w[:, 0] * d[1] - w[:, 1] * d[0]) < 1e-4 * math.hypot(*d)) & (along * math.hypot(*d) > 1e-3) & ((1.0 - along) * math.hypot(*d) > 1e-3)).sum())
    return out


def corners(section):
    return {(round(x, 6), round(y, 6)) for r in section.regions for part in M._poly_parts(r.polygon) for ring in M._shapely_rings(part) for x, y in ring}


@pytest.mark.parametrize("die,config", MOTORS)
def test_circles_get_the_corners_a_mesh_wants_and_the_rest_stays_as_drawn(section, die, config):
    sec = section(die, config)
    gap, mid = sec.r_stator_in_mm - sec.r_rotor_out_mm, sec.mid_r_mm
    for side in ("rotor", "stator"):
        piece = M.one_piece(sec, side)
        edges, step = 48, math.radians(piece.sector_deg) / 48
        fair = M.fair_circles(piece, edges)
        assert fair is not piece and [q.name for q in fair.regions] == [q.name for q in piece.regions]
        assert leaning(fair) == leaning(piece)                                                       # a corner that lies on a side of another part still does
        assert [q.polygon.area for q in fair.regions] == pytest.approx([q.polygon.area for q in piece.regions], rel=2e-3)
        old, new = corners(piece), corners(fair)
        put, gone = np.array(sorted(new - old)).T, np.array(sorted(old - new)).T
        # what is new stands on a face of the gap at the middle of an edge of the ring, at the radius the drawing has there
        assert put.shape[1] > 10 and np.abs(np.hypot(*put) - mid).max() < 1.5 * gap
        at = np.arctan2(put[1], put[0]) / step
        assert np.abs(at - np.floor(at) - 0.5).max() < 1e-3
        # what is gone stood on such a face or on a circle round the axis: no corner of a tooth tip, a pocket or a pole edge
        r = np.hypot(*gone)
        for q in np.flatnonzero(np.abs(r - mid) > 1.5 * gap):
            assert (np.abs(np.hypot(*np.array(sorted(old)).T) - r[q]) < 3e-3).sum() > 2


def test_a_circle_keeps_the_fewest_corners_that_hold_it():
    a = np.linspace(0.0, 0.5 * math.pi, 397)
    q = 30.0 * np.stack([np.cos(a), np.sin(a)], 1)
    tol = np.full(397, 0.02)
    left = M._longest_sides(q, tol)
    assert left[0] == 0 and left[-1] == 396 and len(left) == math.ceil(0.5 * math.pi / (2.0 * math.acos(1.0 - 0.02 / 30.0))) + 1
    for i, j in zip(left, left[1:]):
        a, d = q[i], q[j] - q[i]
        away = np.abs((q[i:j + 1] - a) @ np.array([-d[1], d[0]])) / math.hypot(*d)
        assert away.max() <= 0.02 * (1.0 + 1e-9)
    assert max(np.diff(left)) - min(np.diff(left)) <= 1


@pytest.mark.parametrize("die,config", MOTORS)
def test_two_layers_in_the_air_gap_and_nothing_floats_in_them(die, config):
    from motor_ai_sim.simulation.static3d.engine import _machine
    m = _machine(spec_of(die, config), 48, check_only=True)
    s, sec = m.sect, m.section
    r, ri, rs, mid = np.hypot(*s.p), sec.r_rotor_out_mm, sec.r_stator_in_mm, sec.mid_r_mm
    gap, ring = rs - ri, np.abs(np.hypot(*s.p) - mid) < 1e-6 * mid
    assert ring.sum() == 2 * (int(s.meta["ring"]) + (sec.n_sectors > 1))                              # torn: once for the rotor and once for the stator
    assert not ((r > ri + 0.05 * gap) & (r < rs - 0.05 * gap) & ~ring).any()
    # every edge of the ring carries one triangle on either side, and over a face of the stator the row is closed with triangles that stand on the face
    on = ring[s.t].sum(0)
    c = s.p[:, s.t].mean(1)
    here = np.hypot(*c)
    assert (on == 2).sum() == 2 * int(s.meta["ring"]) and (on[(here > ri) & (here < rs) & (s.tri_region == 0)] >= 1).mean() > 0.97
    x, y = s.p[0][s.t], s.p[1][s.t]
    twice = (x[1] - x[0]) * (y[2] - y[0]) - (x[2] - x[0]) * (y[1] - y[0])
    assert twice.min() > 0.0
    for q in sec.regions:                                                                             # and every part has its area
        assert 0.5 * twice[s.tri_region == s.names[q.name]].sum() == pytest.approx(q.polygon.area, rel=4e-3)


def test_quick_and_final_are_one_mesh():
    from motor_ai_sim.simulation.static3d.engine import _machine
    quick, final = (_machine(q, q["settings"]["n_angles"], check_only=True) for q in (spec_of(*MOTORS[0], preset=n) for n in ("quick", "final")))
    assert np.array_equal(quick.sect.p, final.sect.p) and np.array_equal(quick.sect.t, final.sect.t) and np.array_equal(quick.levels_mm, final.levels_mm)
    assert quick.ring.cells == final.ring.cells and quick.ring.cells * quick.ring.sectors % (96 * quick.section.pole_pairs) == 0


def test_the_air_above_the_ends_is_the_setting():
    from motor_ai_sim.simulation.static3d.engine import _machine
    tops = {}
    for part in (0.5, 1.0):
        q = spec_of(*MOTORS[0], air_axial=part)
        m = _machine(q, 48, check_only=True)
        high = q["head"]["machine"]["end_mm"]
        tops[part] = m.levels_mm[-1]
        assert tops[part] == pytest.approx(0.5 * m.section.stack_mm + high + part * m.section.r_stator_out_mm, rel=1e-6)
        assert m.levels_mm.size - 1 == S.layers(q["settings"], q["head"]["machine"], "turning")
    assert tops[1.0] > tops[0.5]


def test_a_mesh_without_a_run_opens_like_a_run(tmp_path):
    """The mesh of the calculation and the winding on it, for the page that shows the mesh: the same files, no rotor angle, no number."""
    from motor_ai_sim.field3d import engine as page, pack
    from motor_ai_sim.field3d.run_format import MESH_ONLY, FormatError, Run, RunWriter
    from motor_ai_sim.simulation.static3d.engine import _machine
    q = spec_of(*MOTORS[0])
    w = RunWriter(tmp_path / "a", {**q["head"], "settings": q["settings"], "inputs": q["inputs"], "only": MESH_ONLY})
    page.mesh_only(q, w)
    doc, run = w.finish(), Run.open(tmp_path / "a")
    m = _machine(q, 48, check_only=True)
    assert doc["states"] == [] and doc["numbers"] == {} and doc["only"] == "mesh" and doc["solver"]["ring_edges"] % (96 * m.section.pole_pairs) == 0
    mesh = run.mesh()
    assert np.allclose(mesh["p2"], 1e-3 * m.sect.p, atol=1e-9) and np.array_equal(mesh["t2"], m.sect.t) and mesh["z"].size == m.levels_mm.size
    block, coil = pack.unpack(pack.mesh_block(run))["arrays"], pack.unpack(pack.coil_block(run))["arrays"]
    assert block["material"].size == m.sect.t.shape[1] * (m.levels_mm.size - 1) and coil["x"].shape[-1] == coil["faces"].size > 0
    # a run that was asked for and has no rotor angle is still no run
    w = RunWriter(tmp_path / "b", {**q["head"], "settings": q["settings"], "inputs": q["inputs"]})
    page.mesh_only(q, w)
    with pytest.raises(FormatError):
        w.finish()
