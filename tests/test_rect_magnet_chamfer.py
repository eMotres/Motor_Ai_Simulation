"""`magnet_width` / `magnet_chamfer` / `pocket_corner_r` (2026-12-14): the standard rectangular block magnet with 45° chamfers.

Owner (2026-12-14): «нужно создать новый штамп геометрии со стандартными прямоугольными магнитами и с фасками 45 градусов».
The block is 13.2 x 37.5 mm with 1 x 45° chamfers in the 14-pole Ø200 spoke rotor of the ferrite study (TASK_rect_magnet_chamfer.md).
The reference outlines are rebuilt from the dimensions alone (never from the builder).  Absent keys = the stored builder, bit for bit.
"""
import math

import pytest
from shapely.affinity import rotate
from shapely.geometry import Point, box
from shapely.ops import unary_union

from motor_ai_sim.cadquery_geometry import CadQueryMotor

# the DOE L65 rotor of the ferrite study, magnet as the flat approximation (fills chosen so both corner pairs are 13.236 mm apart)
G = dict(stator_diameter=200, slot_height=17.4, core_thickness=12, num_seg=2, num_slots_per_segment=6, num_poles_per_segment=7,
         num_slots=12, num_poles=14, air_gap=0.5, tooth_width=24.7, tooth2_width=11, cut_width=3, insulation_thickness=0.2,
         wire_width=11.0, wire_height=1.4, wire_spacing_x=0.1, wire_spacing_y=0.13, num_wires_per_slot=11, wire_split=1,
         slot_hs=0.2, magnet_height=38.5, rotor_house_height=4, shaft_height=5, magnet_fill_down=0.92, magnet_fill_up=0.42551,
         magnet_fill_radius=1.5, magnet_up_gap=1, rotor_hole=0.7896, magnet_down_height=13, magnet_lamination=5,
         stator_fillet_r=8, stator_fillet_r1=1.3, rotor_fill_r=0.6, motor_length=65, wire_parallel=1, sleeve_thickness=0,
         magnet_flat=1)
W, C, CLR, R_P = 13.2, 1.0, 0.04, 1.0
RECT = dict(magnet_width=W, magnet_chamfer=C, magnet_pocket_clearance=CLR, pocket_corner_r=R_P)

R_OR = 200 / 2 - 12 - 17.4 - 0.5          # 70.1
R_BOT = R_OR - 38.5                         # 31.6: the block's bottom edge on the pole centre line
R_TOP = R_OR - 1.0                          # 69.1: magnet_up_gap below the OD
HALF = math.pi / 14                         # half the pole pitch


def _corner_cut(x, y):
    """the triangle a c x 45° chamfer takes off the corner (x, y) of the block"""
    from shapely.geometry import Polygon
    sx, sy = (-1 if x < 0 else 1), (-1 if y < 40 else 1)
    return Polygon([(x, y), (x - sx * C, y), (x, y - sy * C)])


def ref_pocket():
    """the sharp block + clearance, corners R_P, plus the rotor_hole opening from the OD down 3 mm (magnet_up_gap + 2)"""
    pocket = box(-W / 2 - CLR, R_BOT - CLR, W / 2 + CLR, R_TOP + CLR).buffer(-R_P, join_style=2).buffer(R_P, quad_segs=64)
    fu = 2 * math.atan2(W / 2, R_TOP) / (2 * HALF)
    o = 2 * R_OR * math.sin(2 * HALF * fu * 0.7896 / 2)
    return pocket.union(box(-o / 2, R_OR - 3.0, o / 2, R_OR + 1)).intersection(Point(0, 0).buffer(R_OR, 1024))


def _built(**ov):
    m = CadQueryMotor()
    m.set_parameters({**G, **ov})
    return m.get_2d_polygons(rotor_angle_deg=0.0)


def _plain(x):
    return x[0] if isinstance(x, tuple) else x


def _pole_frame(poly):
    a = math.degrees(math.atan2(poly.centroid.x, poly.centroid.y))
    return rotate(poly, a, origin=(0, 0))


def _magnet0(P):
    return _pole_frame(_plain(P["magnets"][0]))


def _pockets(P):
    disk = Point(0, 0).buffer(R_OR, 1024)
    bore = Point(0, 0).buffer(R_BOT - 2.0, 256)     # inside the hub iron (bore 27.6, pockets from 31.56)
    pockets = disk.difference(bore).difference(_plain(P["rotor"]))
    return [g for g in (list(pockets.geoms) if hasattr(pockets, "geoms") else [pockets]) if g.area > 1.0]


def test_magnet_is_the_chamfered_block():
    got = _magnet0(_built(**RECT))
    assert got.area == pytest.approx(W * 37.5 - 4 * 0.5 * C * C, abs=0.1)      # 493.0 mm²
    ys = [y for _x, y in got.exterior.coords]
    xs = [x for x, _y in got.exterior.coords]
    assert min(ys) == pytest.approx(R_BOT, abs=1e-6) and max(ys) == pytest.approx(R_TOP, abs=1e-6)
    assert max(xs) == pytest.approx(W / 2, abs=1e-6) and min(xs) == pytest.approx(-W / 2, abs=1e-6)
    bottom = [x for x, y in got.exterior.coords if abs(y - R_BOT) < 1e-6]
    assert max(bottom) == pytest.approx(W / 2 - C, abs=1e-6)                   # the flat ends where the chamfer starts
    from shapely.geometry import Polygon
    ref = box(-W / 2, R_BOT, W / 2, R_TOP).difference(unary_union([_corner_cut(x, y) for x in (-W / 2, W / 2) for y in (R_BOT, R_TOP)]))
    assert isinstance(ref, Polygon)
    assert got.symmetric_difference(ref).area < 1e-6


def test_pocket_is_the_rounded_block_with_the_opening():
    P = _built(**RECT)
    geoms = _pockets(P)
    assert len(geoms) == 14
    m0 = _plain(P["magnets"][0])
    pocket0 = next(g for g in geoms if g.contains(m0.centroid))
    a = math.degrees(math.atan2(m0.centroid.x, m0.centroid.y))            # the block is symmetric: its centroid is on the pole axis
    pk, mag = rotate(pocket0, a, origin=(0, 0)), rotate(m0, a, origin=(0, 0))
    # compared below the OD by 0.8 mm: rotor_fill_r 0.6 rounds the iron where the opening meets the OD (every magnet shape),
    # and the builder's 256-gon and this test's circle strand slivers along the rim
    inside = Point(0, 0).buffer(R_OR - 0.8, 1024)
    got, ref = pk.intersection(inside), ref_pocket().intersection(inside)
    assert got.area == pytest.approx(ref.area, rel=0.002)
    far = max(((Point(c).distance(ref.exterior), c) for c in got.exterior.coords), key=lambda t: t[0])
    back = max(((Point(c).distance(got.exterior), c) for c in ref.exterior.coords), key=lambda t: t[0])
    assert got.hausdorff_distance(ref) <= 0.05, (far, back)
    assert mag.difference(pk).area < 1e-6                                     # the block is inside its pocket
    # pocket air = the clearance ring + the four corners between chamfer and radius + the opening above the magnet
    ring = (W + 2 * CLR) * (37.5 + 2 * CLR) - W * 37.5 - 4 * (4 - math.pi) * R_P ** 2 / 4
    assert pk.area - mag.area > ring + 4 * 0.5 * C * C


def test_pockets_do_not_meet_and_the_web_is_reported():
    from motor_ai_sim.geometry_validation import rect_magnet_figures
    P = _built(**RECT)
    geoms = _pockets(P)
    for i, a in enumerate(geoms):
        for b in geoms[i + 1:]:
            assert a.distance(b) > 0.5
    f = rect_magnet_figures({**G, **RECT})
    # the closest point is on the R1 corner arc: its centre (W/2 + CLR - R_P, R_BOT - CLR + R_P) minus R_P, twice
    web = 2 * ((R_BOT - CLR + R_P) * math.sin(HALF) - (W / 2 + CLR - R_P) * math.cos(HALF) - R_P)
    assert f["web"] == pytest.approx(web, abs=1e-9)
    assert f["web"] == pytest.approx(1.49, abs=0.01)
    assert rect_magnet_figures({**G, **RECT, "pocket_corner_r": 0.0})["web"] == pytest.approx(1.10, abs=0.01)    # sharp corners
    assert min(a.distance(b) for i, a in enumerate(geoms) for b in geoms[i + 1:]) == pytest.approx(f["web"], abs=0.02)
    assert f["lip"] == pytest.approx((W - f["opening"]) / 2) and f["lip"] > 1.0
    assert f["lip_flat"] == pytest.approx(f["lip"] - C) and 0.0 < f["lip_flat"] < 0.4      # 0.33 mm of flat face under each lip
    built = CadQueryMotor()
    built.set_parameters({**G, **RECT})
    assert built.parameters["magnet_fill_down"] == pytest.approx(f["fill_down"], abs=1e-12)
    assert built.parameters["magnet_fill_up"] == pytest.approx(f["fill_up"], abs=1e-12)
    assert built.parameters["magnet_flat"] == 1.0


def test_the_block_stays_a_block_when_height_and_fills_move():
    base = _magnet0(_built(**RECT))
    moved = _magnet0(_built(**RECT, magnet_fill_down=0.7, magnet_fill_up=0.6, magnet_fill_radius=3.0, magnet_down_height=2.0))
    assert moved.symmetric_difference(base).area < 1e-6                       # fills and fillet are not read for the block
    tall = _magnet0(_built(**RECT, magnet_height=36.0))
    xs = [x for x, _y in tall.exterior.coords]
    assert max(xs) == pytest.approx(W / 2, abs=1e-6)
    assert tall.area == pytest.approx(W * 35.0 - 2 * C * C, abs=0.1)


def test_sharp_block_and_default_corner_radius():
    sharp = _magnet0(_built(magnet_width=W))
    assert sharp.area == pytest.approx(W * 37.5, abs=1e-6)
    from motor_ai_sim.cadquery_geometry import POCKET_CORNER_R_DEFAULT, _magnet_rect
    assert _magnet_rect({"magnet_width": W}) == (W, 0.0, POCKET_CORNER_R_DEFAULT)
    assert _magnet_rect({"magnet_width": W, "pocket_corner_r": 0}) == (W, 0.0, 0.0)
    assert _magnet_rect({"magnet_width": 0}) is None and _magnet_rect({}) is None


def test_without_the_keys_the_build_is_the_stored_one():
    old = _built()
    off = _built(magnet_width=0, magnet_chamfer=0)
    for k in ("magnets",):
        assert all(_plain(p).equals(_plain(q)) for p, q in zip(old[k], off[k]))
    assert _plain(old["rotor"]).equals(_plain(off["rotor"]))
    # the chamfer and the corner radius alone change nothing: they are read only for the block
    lone = _built(magnet_chamfer=1.0, pocket_corner_r=1.0)
    assert all(_plain(p).equals(_plain(q)) for p, q in zip(old["magnets"], lone["magnets"]))
    assert _plain(old["rotor"]).equals(_plain(lone["rotor"]))


def test_validation():
    from motor_ai_sim.geometry_validation import validate_parameter_values

    def fields(**ov):
        return {b["field"] for b in validate_parameter_values({**G, **RECT, **ov})}
    assert not fields() & {"magnet_width", "magnet_chamfer", "pocket_corner_r", "rotor_hole", "magnet_height"}
    assert "pocket_corner_r" in fields(pocket_corner_r=1.8)                   # > 1.707 x 1.0
    assert "pocket_corner_r" not in fields(pocket_corner_r=1.7)
    assert "pocket_corner_r" in fields(magnet_chamfer=0.0, pocket_corner_r=None)   # sharp block, default R0.5: refused
    assert "magnet_chamfer" in fields(magnet_chamfer=6.6)
    assert "rotor_hole" in fields(rotor_hole=0.95)                            # lip < 1 mm
    assert "rotor_hole" in fields(rotor_hole=1.0)                             # the block needs the opening pocket
    assert "magnet_width" in fields(magnet_width=16.0)                        # neighbouring pockets overlap
    with pytest.raises(ValueError):
        _built(**RECT, rotor_hole=1.0)


def test_registry_and_schema():
    from motor_ai_sim.geometry.motor_geometry import identity_view, merge_machine, optional_value, registry_keys
    from motor_ai_sim.routes._validation import SCHEMA_FALLBACK
    for k in ("magnet_width", "magnet_chamfer", "pocket_corner_r"):
        assert k in registry_keys("die")
        assert SCHEMA_FALLBACK[k]["unset_ok"] is True
    assert identity_view({"magnet_width": 0, "magnet_chamfer": 0.0, "a": 1}) == {"a": 1}
    assert identity_view({"magnet_width": "13.2"}) == {"magnet_width": 13.2}
    assert identity_view({"pocket_corner_r": 0}) == {"pocket_corner_r": 0.0}       # an explicit sharp corner is a value
    assert optional_value("pocket_corner_r", {}) is None
    whole = {k: 1.0 for k in __import__("motor_ai_sim.geometry.motor_geometry", fromlist=["WHOLE_MACHINE_KEYS"]).WHOLE_MACHINE_KEYS}
    assert "magnet_width" not in merge_machine({**G, **RECT}, whole, whole=True)   # another machine does not inherit the block
    assert merge_machine({**G, **RECT}, {"magnet_height": 36.0})["magnet_width"] == W   # a partial edit (a sweep candidate) does


def test_fingerprint_and_sheet():
    from motor_ai_sim.die_sheet import sheet_id
    from motor_ai_sim.geo_fingerprint import canonical_geometry
    assert canonical_geometry({**G, "magnet_width": 0.0, "pocket_corner_r": None}) == canonical_geometry(G)
    assert sheet_id({**G, **RECT}) != sheet_id(G)
    assert sheet_id({**G, **RECT}) == sheet_id({**G, **RECT, "magnet_chamfer": 0.5})     # the chamfer is the magnet's, not the sheet's
    assert sheet_id({**G, **RECT}) != sheet_id({**G, **RECT, "pocket_corner_r": 0.5})


def test_mechanics_places_the_block_in_its_pocket():
    """The mechanical model meshes the block as the body that fills its clearance ring; the corner air between the chamfer
    and the pocket radius is pocket air the clearance and the up gap explain (no refusal)."""
    from motor_ai_sim.simulation.mechanical import pocket_clearance as pkc
    m = CadQueryMotor()
    m.set_parameters({**G, **RECT})
    polys = m.get_2d_polygons(0.0)
    out = pkc.mechanical_polys(polys, m.parameters)
    assert out is not polys and len(out["magnets"]) == 14
    seat0 = _plain(out["magnets"][0])
    assert seat0.area > _plain(polys["magnets"][0]).area


def test_the_rib_root_fillet_is_not_applied_to_the_block_pocket():
    from motor_ai_sim.geometry_validation import validate_parameter_values
    fields = {b["field"] for b in validate_parameter_values({**G, **RECT, "magnet_pocket_clearance": 0, "rotor_rib_root_fillet_r": 1.0})}
    assert {"rotor_rib_root_fillet_r", "magnet_width"} <= fields
    plain, fil = _built(**RECT, magnet_pocket_clearance=0), _built(**RECT, magnet_pocket_clearance=0, rotor_rib_root_fillet_r=1.0)
    assert _plain(plain["rotor"]).equals(_plain(fil["rotor"]))
