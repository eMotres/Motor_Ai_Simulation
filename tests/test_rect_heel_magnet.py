"""`magnet_heel` / `magnet_chamfer_bottom` (2026-12-15): the block magnet with a magnet-A heel.

Owner (2026-12-15, TASK_rect_heel_magnet.md): «мы сейчас должны использовать этот вариант, но с параллельными боковыми стенками
вверху, чтобы его можно было сделать из прямоугольника только шлифованием; в верху фаски 45 с переменной длиной»; the bottom as in
the original magnet, and the magnet cut at the bottom so it clears the rotor's corner fillet; the tapered side parallel to the
facing side of the neighbouring magnet, so the iron web between two heels has a constant width (owner on the render, same day).
The outline: flat bottom at r_b with its corners on the magnet_fill_down rays, sides parallel to the half-pole line up to
magnet_width, then parallel to the flat top; c x 45° on the top corners, cb x 45° on the bottom ones.  Same Ø200 14-pole rotor as tests/test_rect_magnet_chamfer.py, magnet_height 50,
fill_down 0.80, w 13.8, c 1, cb 0.5 (the reference point of the task).  Reference outlines are rebuilt from the dimensions alone.
Absent keys = the stored builder and the #1159 / #1161 block, bit for bit.
"""
import math

import pytest
from shapely.geometry import Polygon

from motor_ai_sim.cadquery_geometry import CadQueryMotor, _magnet_local_from_params, _rect_magnet_poly, _rect_pocket_poly
from test_rect_magnet_chamfer import G, HALF, R_OR, R_TOP, RECT, _built, _magnet0, _plain

W, C, CB, FD, H = 13.8, 1.0, 0.5, 0.80, 50.0
R_B = R_OR - H                               # 20.1: the bottom edge on the pole centre line
A = HALF * FD                                # the fill_down half-angle
HEEL = dict(magnet_width=W, magnet_chamfer=C, magnet_chamfer_bottom=CB, magnet_heel=1, magnet_height=H, magnet_fill_down=FD,
            pocket_follows_chamfer=1, magnet_pocket_clearance=0, rotor_hole=0.68)


def ref_hexagon():
    """the sharp outline from the dimensions: bottom corners on the fill_down rays, the side parallel to the half-pole line up to
    the knee where it is w/2 off the axis"""
    xb = R_B * math.tan(A)
    yk = R_B + (W / 2 - xb) / math.tan(HALF)
    return [(xb, R_B), (W / 2, yk), (W / 2, R_TOP), (-W / 2, R_TOP), (-W / 2, yk), (-xb, R_B)]


def _cut(P, i, c):
    B, prev, nxt = P[i], P[i - 1], P[(i + 1) % len(P)]
    u = [((q[0] - B[0]) / math.hypot(q[0] - B[0], q[1] - B[1]), (q[1] - B[1]) / math.hypot(q[0] - B[0], q[1] - B[1])) for q in (prev, nxt)]
    return Polygon([B, (B[0] + c * u[0][0], B[1] + c * u[0][1]), (B[0] + c * u[1][0], B[1] + c * u[1][1])])


def ref_magnet():
    P = ref_hexagon()
    poly = Polygon(P)
    for i, c in ((0, CB), (2, C), (3, C), (5, CB)):
        poly = poly.difference(_cut(P, i, c))
    return poly


def _params(**ov):
    m = CadQueryMotor()
    m.set_parameters({**G, **HEEL, **ov})
    return m.parameters


def _same(a, b):
    return all(_plain(p).equals(_plain(q)) for p, q in zip(a["magnets"], b["magnets"])) and _plain(a["rotor"]).equals(_plain(b["rotor"]))


def test_keys_absent_or_off_change_nothing():
    assert _same(_built(**RECT), _built(**RECT, magnet_heel=0))                       # the #1159 block
    assert _same(_built(**RECT), _built(**RECT, magnet_chamfer_bottom=0.8))           # the bottom chamfer alone: not read
    assert _same(_built(), _built(magnet_heel=1, magnet_chamfer_bottom=0.5))          # without magnet_width: the stored builder


def test_outline_is_the_tapered_heel_with_parallel_top():
    p = _params()
    pts, _ = _magnet_local_from_params(p)
    for got, want in zip(pts, ref_hexagon()):
        assert got == pytest.approx(want, abs=1e-9)
    mag = _rect_magnet_poly(pts, p)
    sharp = Polygon(ref_hexagon()).area
    assert mag.area == pytest.approx(sharp - 2 * 0.5 * C * C - 2 * 0.125, abs=0.1)    # the task's figure
    assert mag.symmetric_difference(ref_magnet()).area < 1e-9
    assert p["magnet_fill_down"] == FD                                                 # the stored fill is used, not derived


def test_the_built_rotor_holds_14_magnets_in_their_pockets():
    P = _built(**HEEL)
    mags = [_plain(m) for m in P["magnets"]]
    assert len(mags) == 14
    assert sum(mags[i].intersection(mags[j]).area for i in range(14) for j in range(i + 1, 14)) < 1e-9
    assert _plain(P["rotor"]).intersection(mags[0]).area < 1e-6                        # no iron inside a magnet
    assert _magnet0(P).symmetric_difference(ref_magnet()).area < 1e-3                  # the same outline in the machine


@pytest.mark.parametrize("ov", [dict(), dict(magnet_pocket_clearance=0.04),
                                dict(pocket_follows_chamfer=0, magnet_pocket_clearance=0.04, pocket_corner_r=0.5)])
def test_pocket_contains_the_magnet(ov):
    p = _params(**ov)
    pts, _ = _magnet_local_from_params(p)
    pocket, mag = _rect_pocket_poly(pts, p, 200.0), _rect_magnet_poly(pts, p)
    assert mag.difference(pocket).area < 1e-9
    if ov.get("pocket_follows_chamfer", 1) and not ov.get("magnet_pocket_clearance"):
        assert pocket.symmetric_difference(mag).area < 1e-9                           # line to line, no air (#1161)


def test_figures():
    from motor_ai_sim.geometry_validation import rect_magnet_figures
    f = rect_magnet_figures({**G, **HEEL})
    assert f["heel"] == 1.0 and f["fill_down"] == FD
    xb = R_B * math.tan(A)
    assert f["down_height"] == pytest.approx((W / 2 - xb) / math.sin(HALF), abs=1e-9)  # the side's length, derived
    assert f["web_heel"] == pytest.approx(2 * (R_B * math.sin(HALF) - xb * math.cos(HALF)), abs=1e-9)   # constant along the side
    assert f["width_bottom"] == pytest.approx(2 * R_B * math.tan(A), abs=1e-9)
    assert f["corner_r_max"] == pytest.approx(CB / (2 - math.sqrt(2)), abs=1e-9)
    assert f["web"] > 0 and f["od_margin"] > 0 and f["lip_flat"] >= 1.0
    print("heel figures:", {k: round(v, 3) for k, v in f.items()})


def test_validation():
    from motor_ai_sim.geometry_validation import rect_magnet_errors, validate_parameter_values

    def fields(**ov):
        return {b["field"] for b in validate_parameter_values({**G, **HEEL, **ov})}
    assert not rect_magnet_errors({**G, **HEEL})
    assert "magnet_width" in fields(magnet_width=7.0)                                  # the bottom is already that wide
    assert "magnet_width" in fields(magnet_width=30.0, magnet_fill_down=0.3)           # the knee would sit above the top
    assert "magnet_chamfer_bottom" in fields(magnet_chamfer_bottom=4.0)
    assert "pocket_corner_r" in fields(pocket_follows_chamfer=0, pocket_corner_r=0.9)  # > 1.707 x 0.5
    assert "pocket_corner_r" not in fields(pocket_follows_chamfer=0, pocket_corner_r=0.8)
    assert "rotor_hole" in fields(rotor_hole=0.95)                                     # the lip under the opening


def test_registry_fingerprint_sheet_schema():
    from motor_ai_sim.die_sheet import sheet_id
    from motor_ai_sim.geo_fingerprint import canonical_geometry
    from motor_ai_sim.geometry.motor_geometry import identity_view, optional_value, registry_keys
    from motor_ai_sim.routes._validation import SCHEMA_FALLBACK
    for k in ("magnet_heel", "magnet_chamfer_bottom"):
        assert k in registry_keys("die") and SCHEMA_FALLBACK[k]["unset_ok"] is True
    assert identity_view({"magnet_heel": 0, "a": 1}) == {"a": 1}
    assert identity_view({"magnet_chamfer_bottom": 0}) == {"magnet_chamfer_bottom": 0.0}      # an explicit sharp corner
    assert optional_value("magnet_chamfer_bottom", {}) is None
    assert canonical_geometry({**G, "magnet_heel": 0, "magnet_chamfer_bottom": None}) == canonical_geometry(G)
    base = {**G, **HEEL}
    assert sheet_id(base) != sheet_id({**G, **RECT, **{k: v for k, v in HEEL.items() if k != "magnet_heel"}})
    assert sheet_id(base) != sheet_id({**base, "magnet_fill_down": 0.85})              # the heel's fill shapes the pocket
    assert sheet_id(base) != sheet_id({**base, "magnet_chamfer_bottom": 0.3})          # followed chamfers cut the sheet
    plain = {**G, **RECT}
    assert sheet_id(plain) == sheet_id({**plain, "magnet_fill_down": 0.85})            # the plain block: still the motor's


def test_mechanics_and_eval_path():
    from motor_ai_sim.optimization import refine_proc
    from motor_ai_sim.simulation.mechanical import pocket_clearance as pkc
    m = CadQueryMotor()
    m.set_parameters({**G, **HEEL, "magnet_pocket_clearance": 0.04})
    polys = m.get_2d_polygons(0.0)
    assert len(pkc.mechanical_polys(polys, m.parameters)["magnets"]) == 14
    with pytest.raises(ValueError, match="block magnet"):
        refine_proc.run_one({**G, **HEEL, "magnet_width": 7.0}, current_a=10.0, steps=8, coil_temp_c=20.0)


def test_the_web_between_neighbouring_heels_is_constant():
    """The owner's rule: the tapered side runs parallel to the facing side of the next magnet."""
    p = _params()
    pts, _ = _magnet_local_from_params(p)
    (x0, y0), (x1, y1) = pts[0], pts[1]
    d = lambda x, y: y * math.sin(HALF) - x * math.cos(HALF)                           # noqa: E731 - distance to the half-pole line
    assert d(x0, y0) == pytest.approx(d(x1, y1), abs=1e-9)
