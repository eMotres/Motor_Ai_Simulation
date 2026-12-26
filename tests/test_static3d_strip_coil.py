"""The wound coil of the 3-D model: the shape comes from the card, and nothing runs into anything.

Owner 2026-12-26: «нужно проверить, пересечений катушек не должно быть для правильного решения».  Two strips that share space are a shorted turn,
so this is a condition of the model, not of the picture:

* every card in the repository builds a coil with ZERO intersections: turn, crossing, lead, neighbour coil, iron, rotor, magnets;
* a card that does not allow it stops the builder with the PAIR and the PLACE;
* the closed-form distances are checked once against solids of the CAD kernel (common volume and distance of every pair).
"""
from __future__ import annotations

import dataclasses
import itertools
import math
import re
from pathlib import Path

import numpy as np
import pytest

from motor_ai_sim.simulation.static3d import strip_coil as SC

ROOT = Path(__file__).resolve().parents[1]


def _cards():
    out = []
    for die in sorted((ROOT / "config" / "dies").glob("*/die.yaml")):
        out += [pytest.param(die, cfg, id="%s-%s" % (die.parent.name.replace(" ", "_"), cfg.stem)) for cfg in sorted(die.parent.glob("*.yaml"))
                if cfg.name != "die.yaml"]
    return out


def _geometry(die: Path, cfg: Path) -> dict:
    import yaml
    from motor_ai_sim.passport_v1.snapshot import resolve_geometry
    return resolve_geometry(yaml.safe_load(die.read_text(encoding="utf-8")), yaml.safe_load(cfg.read_text(encoding="utf-8")))


def _open_card() -> dict:
    """The 30 mm machine: its geometry is open."""
    d = ROOT / "config" / "dies" / "CIANO14 30_10"
    return _geometry(d / "die.yaml", d / "L10.yaml")


#: a coil by itself, no machine around it: 7 layers of 2.5 x 0.6 mm about a 3.3 mm tooth
G40 = {"tooth_width": 3.3, "wire_width": 2.5, "wire_height": 0.6, "num_wires_per_slot": 7, "insulation_thickness": 0.07, "wire_spacing_x": 0.1,
       "wire_spacing_y": 0.1, "stator_diameter": 40.0, "core_thickness": 1.9, "motor_length": 4.0, "num_slots": 12}


def _several_strips(rows: int = 5, columns: int = 3, empty=()) -> dict:
    from motor_ai_sim.winding import wire_omit_mask
    return dict(G40, wire_width=0.7, num_wires_per_slot=rows, wire_split=columns, wire_omit=wire_omit_mask(empty))


# ── every card ────────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("die,cfg", _cards())
@pytest.mark.parametrize("stack", [None, 4.0])
def test_every_card_has_zero_intersections(die, cfg, stack):
    from motor_ai_sim.simulation.static3d.motor_geometry import load_motor_section
    geo = _geometry(die, cfg)
    L = float(stack or geo["motor_length"])
    section = load_motor_section(geo_override=dict(geo, motor_length=L), stack_mm=L)
    coil = SC.strip_coil_from_geo(geo, stack_mm=L)
    rows = SC.require_no_intersections(coil, section.polys_full, geo)
    pairs = {r["pair"]: r["gap_mm"] for r in rows}
    for pair in ("turn / next turn", "crossing / own lead", "lead / lead", "copper / stator iron (in the slot)", "end turn / stator iron (along the shaft)",
                 "coil with end turns and leads / rotor iron", "coil with end turns and leads / magnets",
                 "coil / neighbour coil (end turns and leads included)"):
        assert pairs[pair] > 0.0, pair
    # the insulation between two layers is kept everywhere, also in the crossings and beside the leads
    assert pairs["crossing / own lead"] == pytest.approx(geo["wire_spacing_y"], abs=1e-9)
    assert pairs["crossing / next crossing"] == pytest.approx(geo["wire_spacing_y"], abs=1e-9)
    assert SC.check_against_section(coil, section.polys_full["coils"], geo)["worst_mm"] < 1e-9
    assert coil.stack_half == pytest.approx(L / 2.0) and coil.turns == int(geo["num_wires_per_slot"])


# ── the builder stops ─────────────────────────────────────────────────────────────────────────────────────────────────

def test_layers_without_insulation_stop_the_builder():
    with pytest.raises(SC.CoilIntersection) as e:
        SC.strip_coil_from_geo(dict(G40, wire_spacing_y=0.0))
    assert e.value.pair == "turn / next turn" and e.value.place.startswith("layers ") and "touch" in str(e.value)


def test_too_many_layers_for_a_narrow_tooth_stop_the_builder():
    """The crossings are parallel curves: with a tooth of 1 mm there is no room for forty of them."""
    with pytest.raises(SC.CoilIntersection) as e:
        SC.strip_coil_from_geo(dict(G40, tooth_width=1.0, num_wires_per_slot=40, stator_diameter=100.0))
    assert "crossings of 40 layers" in e.value.pair and "lead" in e.value.place


def _machine():
    from shapely.geometry import Point, Polygon
    coil = SC.strip_coil_from_geo(G40, SC.template_coil(G40))
    strips = []
    for ang in SC.coil_angles_deg(G40):
        strips += [Polygon(q) for _k, q in SC._strips_xy(coil, ang)]
    ring = Point(0, 0).buffer(20.0).difference(Point(0, 0).buffer(18.6))
    return coil, {"coils": strips, "stator": ring, "rotor": Point(0, 0).buffer(11.0), "shaft": Point(0, 0).buffer(3.0), "magnets": []}


def test_iron_in_the_way_is_named_with_its_place():
    from shapely.geometry import box
    coil, polys = _machine()
    assert min(r["gap_mm"] for r in SC.require_no_intersections(coil, polys, G40)) > 0.0
    bad = dict(polys, stator=polys["stator"].union(box(4.0, 15.0, 6.0, 15.4)))      # a tooth tip that reaches 0.27 mm into the third layer
    with pytest.raises(SC.CoilIntersection) as e:
        SC.require_no_intersections(coil, bad, G40)
    assert e.value.pair == "copper / stator iron (in the slot)" and "coil 1, +x side" in e.value.place and e.value.gap_mm < 0.0
    with pytest.raises(SC.CoilIntersection) as e:
        SC.require_no_intersections(coil, dict(polys, magnets=[(box(-0.5, 12.0, 0.5, 13.5), 1)]), G40)
    assert e.value.pair == "coil with end turns and leads / magnets"


def test_a_coil_that_stands_on_the_iron_is_refused():
    _coil, polys = _machine()
    flat = SC.strip_coil_from_geo(G40, dict(SC.template_coil(G40), coil_straight_extra=0.0))
    with pytest.raises(SC.CoilIntersection) as e:
        SC.require_no_intersections(flat, polys, G40)
    assert e.value.pair == "end turn / stator iron (along the shaft)"


def test_neighbour_coils_that_overlap_are_refused():
    """Same coil, a ring so small that the coils of two teeth meet."""
    g = dict(G40, stator_diameter=20.0)
    coil = SC.strip_coil_from_geo(g, SC.template_coil(G40))
    from shapely.geometry import Point, Polygon
    strips = [Polygon(q) for a in SC.coil_angles_deg(g) for _k, q in SC._strips_xy(coil, a)]
    far = Point(0, 0).buffer(60.0).difference(Point(0, 0).buffer(50.0))
    with pytest.raises(SC.CoilIntersection) as e:
        SC.require_no_intersections(coil, {"coils": strips, "stator": far, "rotor": None, "shaft": None, "magnets": []}, g)
    assert e.value.pair.startswith("coil / neighbour coil") and re.match(r"coils \d and \d, x = ", e.value.place) and e.value.gap_mm < -1.0


def test_a_check_against_another_machine_is_refused():
    coil, polys = _machine()
    other = dataclasses.replace(coil, x_in=coil.x_in + 0.01)
    with pytest.raises(ValueError, match="away from the copper of the 2-D section"):
        SC.require_no_intersections(other, polys, G40)


# ── the crossing ──────────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_strip_changes_layer_only_between_the_legs():
    c = SC.strip_coil_from_geo(G40, SC.template_coil(G40))
    for k, k2 in c.crossings(0):
        ramp, e = c.crossing_curve(k, k2)
        out = np.linspace(c.x_in, c.x_in + c.strip_w, 7)
        for side in (+0.5, 0.0, -0.5):
            mid = -c.strip_h / 2.0 + side * c.strip_h
            np.testing.assert_allclose(ramp.height(out, e + side * c.strip_h), c.layer_top[k] + mid, atol=1e-12)
            np.testing.assert_allclose(ramp.height(-out, e + side * c.strip_h), c.layer_top[k2] + mid, atol=1e-12)
    # no kink: the slope is continuous where arcs and straight piece meet
    x = np.linspace(-c.x_in, c.x_in, 200001)
    y = c.ramp.height(x, 0.7)
    assert np.abs(np.diff(y, 2)).max() < 1.2 * (x[1] - x[0]) ** 2 / (c.ramp.radius - 0.7)
    assert np.diff(y).min() >= -1e-12


def test_the_overlap_of_the_full_half_circle_drop_would_be_found():
    """What the CAD drawing does: the drop runs over the whole half circle, so beside the lead the strip is only 64 % of a layer lower."""
    c = SC.strip_coil_from_geo(G40, SC.template_coil(G40))
    ro = c.x_in + c.strip_w
    phi = math.acos(-c.x_in / ro)                                     # outer rim of the crossing under the lead's inner edge
    lower = c.pitch * 0.5 * (1.0 - math.cos(phi))                     # a drop with zero slope at both legs
    assert lower < c.strip_h                                          # metal in metal ...
    assert min(r["gap_mm"] for r in c.clearances()) == pytest.approx(0.1, abs=1e-9)      # ... and not here


# ── lengths, volume, contour ──────────────────────────────────────────────────────────────────────────────────────────

def test_length_and_volume():
    c = SC.strip_coil_from_geo(dict(G40, motor_length=12.0), SC.template_coil(G40))
    mid = math.pi * (1.72 + 1.25) + 0.10
    assert c.turn_length() == pytest.approx(4 * 6.5 + 2 * mid, rel=1e-12)
    half_circle = math.pi * (1.77 + 1.25)
    flat = 7 * 26.0 + 7 * mid + 6 * half_circle + 2 * 9.1
    assert flat < c.wound_length() < flat + 6 * 0.7 ** 2 / 2.0 / 2.0      # the drop makes the crossings a little longer, not more than its hypotenuse
    assert c.copper_volume() == pytest.approx(c.wound_length() * 2.5 * 0.6, rel=3e-4)


def test_the_contour_is_a_distance():
    c = SC.strip_coil_from_geo(G40, SC.template_coil(G40))
    rng = np.random.default_rng(1)
    x, z = rng.uniform(-6, 6, 4000), rng.uniform(-9, 9, 4000)
    h = 1e-6
    g = np.hypot((c.distance(x + h, z) - c.distance(x - h, z)) / (2 * h), (c.distance(x, z + h) - c.distance(x, z - h)) / (2 * h))
    assert np.percentile(np.abs(g - 1.0), 99) < 1e-6
    for end, z0 in ((+1, 1.0), (-1, -1.0)):
        q = c._end_xz(1.3, end, 3.0)
        np.testing.assert_allclose(c.distance(q[:, 0], z0 * (c.z_leg + q[:, 1])), 1.3, atol=1e-12)


# ── several strips in a layer ─────────────────────────────────────────────────────────────────────────────────────────

def test_an_inner_column_that_ends_early_has_no_straight_way_out():
    c = SC.strip_coil_from_geo(_several_strips(empty=[(0, 0)]))          # the innermost strip of the outermost layer is missing
    assert c.lead_of(0, False) == 0.0 and c.lead_of(0, True) > 0.0
    assert c.lead_of(1, False) == c.lead_of(2, True) == c.lead > 0.0
    assert c.summary()["ends_without_lead"] == 1
    c = SC.strip_coil_from_geo(_several_strips(empty=[(0, 2)]))          # the outermost column may end early: nothing passes outside it
    assert c.summary()["ends_without_lead"] == 0


# ── against the CAD kernel ────────────────────────────────────────────────────────────────────────────────────────────

def _solids(c: SC.StripCoil):
    """The wound coil as solids of planes and cylinders: legs with the +z turn, crossings, leads, column by column."""
    cq = pytest.importorskip("cadquery")

    def end_face(end, column, y, height):
        r, (d0, d1) = c.corner_radius(end), c._band(column)
        b, s = c.x_in - r, 1 if end > 0 else -1
        wp = cq.Workplane("XZ", origin=(0, y, 0))
        P = lambda rr, deg, sx: (sx * (b + rr * math.cos(math.radians(deg))), s * (c.z_leg + rr * math.sin(math.radians(deg))))
        ri, ro = r + d0, r + d1
        w = wp.moveTo(*P(ro, 0, 1)).threePointArc(P(ro, 45, 1), P(ro, 90, 1))
        w = w.lineTo(*P(ro, 90, -1)) if b > 1e-9 else w
        w = w.threePointArc(P(ro, 45, -1), P(ro, 0, -1)).lineTo(*P(ri, 0, -1)).threePointArc(P(ri, 45, -1), P(ri, 90, -1))
        w = w.lineTo(*P(ri, 90, 1)) if b > 1e-9 else w
        return w.threePointArc(P(ri, 45, 1), P(ri, 0, 1)).close().extrude(-height)       # XZ looks along -y

    def box(x0, x1, y1, z0, z1):
        return cq.Workplane("XY").box(x1 - x0, c.strip_h, z1 - z0, centered=False).translate((x0, y1 - c.strip_h, z0))

    out = []
    for col in range(c.columns):
        ks, (d0, d1) = c.column_layers(col), c._band(col)
        xi, xo = c.x_in + d0, c.x_in + d1
        for k in ks:
            y = c.layer_top[k]
            t = box(-xo, -xi, y, -c.z_leg, c.z_leg).union(box(xi, xo, y, -c.z_leg, c.z_leg)).union(end_face(+1, col, y - c.strip_h, c.strip_h))
            out.append((("turn", col, k, k), t.val()))
        for last, k, s in ((False, ks[0], -1), (True, ks[-1], +1)):
            if c.lead_of(col, last) > 0.0:
                x0, x1 = sorted((s * xi, s * xo))
                out.append((("lead", col, k, s), box(x0, x1, c.layer_top[k], -c.z_leg - c.lead, -c.z_leg).val()))
        for k, k2 in c.crossings(col):
            ramp, e = c.crossing_curve(k, k2)
            R, a, q, F = ramp.radius, ramp.angle, ramp.drop / 2.0, xo + 1.0
            up, lo = R + e + c.strip_h / 2.0, R - e - c.strip_h / 2.0
            up2, lo2 = up - c.strip_h, lo + c.strip_h
            pr = lambda u, t: (c.x_in - u * math.sin(t), ramp.y0 + q - R + u * math.cos(t))
            pl = lambda v, t: (-c.x_in + v * math.sin(t), ramp.y0 - q + R - v * math.cos(t))
            w = cq.Workplane("XY", origin=(0, 0, -c.z_leg - 50.0)).moveTo(F, pr(up, 0)[1]).lineTo(*pr(up, 0)).threePointArc(pr(up, a / 2), pr(up, a))
            w = w.lineTo(*pl(lo, a)).threePointArc(pl(lo, a / 2), pl(lo, 0)).lineTo(-F, pl(lo, 0)[1]).lineTo(-F, pl(lo2, 0)[1])
            w = w.lineTo(*pl(lo2, 0)).threePointArc(pl(lo2, a / 2), pl(lo2, a)).lineTo(*pr(up2, a)).threePointArc(pr(up2, a / 2), pr(up2, 0))
            band = w.lineTo(F, pr(up2, 0)[1]).close().extrude(60.0)
            y0, y1 = c.y_range
            out.append((("crossing", col, k, k2), band.intersect(end_face(-1, col, y0 - 5.0, y1 - y0 + 10.0)).val()))
    return out


def _joined(a, b) -> bool:
    """Parts that follow each other along the strip share one end face."""
    (ka, ca, ia, ja), (kb, cb, ib, jb) = sorted((a, b), key=lambda q: ("crossing", "lead", "turn").index(q[0]))
    if kb != "turn" or ca != cb:
        return False
    return (ka == "crossing" and ib in (ia, ja)) or (ka == "lead" and ib == ia)


@pytest.mark.parametrize("geo", [
    pytest.param(dict(G40, num_wires_per_slot=4), id="one_strip"),
    pytest.param(_several_strips(rows=4, columns=2, empty=[(1, 0)]), id="an_empty_place_inside_a_column"),
    pytest.param(_several_strips(rows=3, columns=3, empty=[(0, 0), (2, 1)]), id="columns_of_different_length"),
])
def test_solids_of_the_cad_kernel_have_no_common_volume(geo):
    c = SC.strip_coil_from_geo(geo, SC.template_coil(geo))
    parts = _solids(c)
    assert all(s.isValid() for _n, s in parts)
    assert sum(s.Volume() for _n, s in parts) == pytest.approx(c.copper_volume(), rel=1e-7)
    smallest = math.inf
    for (na, a), (nb, b) in itertools.combinations(parts, 2):
        assert a.intersect(b).Volume() < 1e-9, (na, nb)
        dist = a.distance(b)
        if _joined(na, nb):
            assert dist < 1e-9, (na, nb)
        else:
            smallest = min(smallest, dist)
            assert dist > 1e-3, (na, nb)
    assert smallest == pytest.approx(min(r["gap_mm"] for r in c.clearances()), abs=1e-6)
