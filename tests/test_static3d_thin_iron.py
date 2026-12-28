# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""Thin iron (a neck at the shaft, a rib over a magnet) needs two triangles across: with one the flux through it comes out too large.  They are asked for, and the
mesh that comes back is measured: meshed again where they are missing, said where they stay missing, and never solved as a Final run."""
from __future__ import annotations

import math
import pathlib
from types import SimpleNamespace

import numpy as np
import pytest

from motor_ai_sim.simulation.static3d import motor_mesh as M


def grid(x, y, name="rotor", sector_deg=90.0, more=()):
    """Two triangles in every cell of a grid of lines, one region of iron; ``more``: further grids of the same section."""
    p, t = [], []
    for u, v in ((x, y), *more):
        X, Y = np.meshgrid(np.asarray(u, float), np.asarray(v, float), indexing="ij")
        n = sum(q.shape[1] for q in p)
        k = n + np.arange(X.size).reshape(X.shape)
        a, b, c, d = k[:-1, :-1].ravel(), k[1:, :-1].ravel(), k[1:, 1:].ravel(), k[:-1, 1:].ravel()
        p.append(np.stack([X.ravel(), Y.ravel()]))
        t.append(np.hstack([np.stack([a, b, c]), np.stack([a, c, d])]))
    p, t = np.hstack(p), np.hstack(t)
    return M.Section2D(p=p, t=t, tri_region=np.full(t.shape[1], 1), names={name: 1}, masters=np.empty(0, int), slaves=np.empty(0, int), r_box_mm=50.0, meta={"sector_deg": sector_deg})


@pytest.mark.parametrize("x, want", [([10, 11], 1.0), ([10, 10.5, 11], 2.0), ([10, 10.6, 11], 1.0 / 0.6), ([10, 10.25, 10.5, 10.75, 11], 4.0)])
def test_the_triangles_across_are_counted_on_the_mesh_that_was_made(x, want):
    """One over the part of the way that the tallest triangle takes: two layers, one of them thicker, are fewer than two."""
    rib = grid(x, np.linspace(2.0, 6.0, 9))
    assert M.layers_across(rib, [(10.0, 4.1, 0.5, 1.0, 1.0, 0.0)]) == pytest.approx(want, rel=1e-9)
    assert M.layers_across(rib, [(11.0, 4.1, 0.5, 1.0, -1.0, 0.0)]) == pytest.approx(want, rel=1e-9)         # from the other wall
    assert M.layers_across(rib, []).size == 0


def test_a_way_through_the_cut_of_the_sector_goes_on_in_its_copy():
    """A neck in the middle of the cut: half of it is at one end of the sector, half at the other."""
    here, there = (np.linspace(8.0, 12.0, 9), [0.0, 0.5]), ([0.0, 0.25, 0.5], np.linspace(8.0, 12.0, 9))
    neck = grid(*here, more=(there,))
    got = M.layers_across(neck, [(10.1, 0.5, 0.5, 1.0, 0.0, -1.0)])                                             # half a millimetre in one triangle, the other half in two
    assert got == pytest.approx(2.0, rel=1e-9)


def test_a_mesh_with_too_few_is_made_again_with_smaller_ones_there():
    asked = []

    def mesher(obeys):
        def build(places):
            asked.append(places)
            n = max(int(places[0][3] / places[0][2]) - (0 if obeys(len(asked)) else 1), 1)                      # so many layers as asked, or one less
            return grid(np.linspace(10.0, 11.0, n + 1), np.linspace(2.0, 6.0, 9))
        return build

    rib, far = (10.0, 4.1, 0.5, 1.0, 1.0, 0.0), (10.0, 5.9, 0.5, 1.0, 1.0, 0.0)
    sect, found = M._mesh_with_thin([rib, far], 2.0, mesher(lambda n: n > 1))
    assert len(asked) == 2 and asked[0][0][2] == 0.5 and asked[1][0][2] < 0.4 and [g for _t, g in found] == pytest.approx([2.0, 2.0])
    said = M._thin_report(2.0, found)
    assert said["few"] == 0 and said["places"] == 2 and said["across"] == pytest.approx(2.0) and said["thinnest_mm"] == 1.0
    asked.clear()
    sect, found = M._mesh_with_thin([rib], 2.0, lambda places: asked.append(places) or grid([10.0, 11.0], np.linspace(2.0, 6.0, 9)))      # a mesher that never does it
    assert len(asked) == M.THIN_AGAIN and M._thin_report(2.0, found)["few"] == 1 and M._thin_report(2.0, found)["across"] == pytest.approx(1.0)
    assert M._thin_report(2.0, []) == {"asked": 2.0, "places": 0}


class Said:
    def __init__(self):
        self.warnings = []
        self.warning = self.warnings.append


@pytest.mark.parametrize("few, preset, warned", [(0, "final", []), (0, "quick", []), (3, "quick", ["thin_iron_coarse"]), (3, "custom", ["thin_iron_coarse"]), (3, "final", None)])
def test_a_final_run_is_not_solved_on_a_mesh_that_lacks_them(few, preset, warned):
    from motor_ai_sim.simulation.static3d.engine import _thin_iron
    seen = {"asked": 2.0, "places": 9, "across": 1.1 if few else 2.0, "at_mm": 0.6, "thinnest_mm": 0.6, "few": few}
    m, out = SimpleNamespace(sect=SimpleNamespace(meta={"thin": seen})), Said()
    if warned is None:
        with pytest.raises(ValueError, match="1.1 elements across iron of 0.60 mm"):
            _thin_iron(m, {"head": {"preset": preset}}, out)
    else:
        assert _thin_iron(m, {"head": {"preset": preset}}, out) == seen and out.warnings == warned
    assert _thin_iron(SimpleNamespace(sect=SimpleNamespace(meta={})), {"head": {"preset": "final"}}, Said()) == {"asked": 0.0, "places": 0}      # nobody asked for any


def geometry(die, config):
    import yaml
    from motor_ai_sim.passport_v1.snapshot import resolve_geometry
    d = pathlib.Path(__file__).resolve().parents[1] / "config" / "dies" / die
    return resolve_geometry(*(yaml.safe_load((d / n).read_text(encoding="utf-8")) for n in ("die.yaml", config)))


def test_iron_thinner_than_the_elements_of_the_gap_gets_its_two():
    """A public motor with 0.58 mm of iron between a magnet pocket and the gap.  Before, no triangle was asked to be smaller than two elements of the gap, here a whole
    millimetre: one from wall to wall, and nobody said so."""
    from motor_ai_sim.simulation.static3d.motor_geometry import load_motor_section
    from motor_ai_sim.simulation.static3d.wound_machine import Sizes, WoundMachine
    geo = geometry("100 mm \u00b7 24s-28p mid-torque", "L15.yaml")
    s = {"h_gap_mm": 1.5, "h_solid_mm": 4.0, "h_end_mm": 1.25, "h_stack_mm": 7.5, "h_winding_mm": 4.0, "n_thin": 2, "air_radial": 1.0}         # Quick as it was when this was found
    sizes = Sizes(gap=s["h_gap_mm"], solid=s["h_solid_mm"], end=s["h_end_mm"], stack=s["h_stack_mm"], winding=s["h_winding_mm"], box=1.0 + s["air_radial"], thin=float(s["n_thin"]))
    m = WoundMachine.build(geo, sizes=sizes, steps=48, check_only=True)
    said = m.sect.meta["thin"]
    assert said["asked"] == 2.0 and said["few"] == 0 and said["across"] > 1.5 and said["places"] > 10 and said["thinnest_mm"] < 2.0 * s["h_gap_mm"]
    sec = load_motor_section(geo)
    places = M.thin_places(sec, s["h_solid_mm"], 2.0)
    first = [q for q in places if math.atan2(q[1], q[0]) % (2.0 * math.pi) < math.radians(m.sect.meta["sector_deg"])]
    assert M.layers_across(m.sect, first).min() > 1.45                                      # the whole sector, every wall, not only the piece that was meshed
    bare = WoundMachine.build(geo, sizes=Sizes(**{**vars(sizes), "thin": 0.0}), steps=48, check_only=True)
    assert "thin" not in bare.sect.meta and M.layers_across(bare.sect, first).min() < 1.2     # without the care: one
