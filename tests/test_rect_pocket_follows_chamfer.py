"""`pocket_follows_chamfer` (2026-12-14): the block magnet's pocket follows its chamfered outline, no air at the chamfers.

Owner (2026-12-14): «и магнит и ротор должны быть без зазора ротор должне повторять форму магнита»; «главное не сломать нашу
структуру мотора» (TASK_rect_pocket_follows_chamfer.md).  Key absent or 0 = the #1159 pocket, bit for bit; without magnet_width
the key changes nothing.  Same Ø200 14-pole spoke rotor and 13.2 x 37.5 mm block as tests/test_rect_magnet_chamfer.py.
"""
import math

import pytest

from motor_ai_sim.cadquery_geometry import CadQueryMotor, _magnet_local_from_params, _rect_magnet_poly, _rect_pocket_poly
from test_rect_magnet_chamfer import CLR, C, G, HALF, R_BOT, R_OR, R_TOP, RECT, W, _built, _plain, _pockets

FOLLOW = dict(RECT, pocket_follows_chamfer=1)


def _pocket_and_magnet(**ov):
    m = CadQueryMotor()
    m.set_parameters({**G, **ov})
    p = m.parameters
    pts, _ = _magnet_local_from_params(p)
    return _rect_pocket_poly(pts, p, 200.0), _rect_magnet_poly(pts, p)


def _same(a, b):
    return all(_plain(p).equals(_plain(q)) for p, q in zip(a["magnets"], b["magnets"])) and _plain(a["rotor"]).equals(_plain(b["rotor"]))


def test_key_absent_or_off_is_the_1159_pocket_and_alone_changes_nothing():
    assert _same(_built(**RECT), _built(**RECT, pocket_follows_chamfer=0))
    assert _same(_built(), _built(pocket_follows_chamfer=1))                  # read only for the block


def test_line_to_line_pocket_is_the_magnet():
    pk, mag = _pocket_and_magnet(**dict(FOLLOW, magnet_pocket_clearance=0))
    assert pk.area == pytest.approx(mag.area, abs=0.05) and pk.symmetric_difference(mag).area < 1e-6


def test_clearance_ring_follows_every_face():
    pk, mag = _pocket_and_magnet(**FOLLOW)
    assert mag.difference(pk).area < 1e-9
    # mitre offset of the octagon: perimeter x clearance + clearance² x Σ tan(45°/2) over its 8 corners
    ring = mag.length * CLR + CLR ** 2 * 8 * math.tan(math.pi / 8)
    assert pk.area - mag.area == pytest.approx(ring, abs=0.05)
    assert pk.hausdorff_distance(mag) == pytest.approx(CLR / math.cos(math.pi / 8), abs=1e-6)


def test_full_build_has_no_corner_air():
    old, new = _built(**RECT), _built(**dict(FOLLOW, magnet_pocket_clearance=0))
    assert len(_pockets(new)) == 14
    m_new = sum(_plain(m).area for m in new["magnets"])
    assert m_new == pytest.approx(sum(_plain(m).area for m in old["magnets"]), abs=1e-6)      # the magnet is the same block
    air_old = sum(g.area for g in _pockets(old)) - m_new
    air_new = sum(g.area for g in _pockets(new)) - m_new
    # the #1159 pocket holds the clearance ring and four chamfer corners per pole more air than the line-to-line one
    assert air_old - air_new > 14 * (4 * 0.5 * C * C * 0.5)
    assert _plain(new["rotor"]).intersection(_plain(new["magnets"][0])).area < 1e-6


def test_figures_from_the_chamfered_outline():
    from motor_ai_sim.geometry_validation import rect_magnet_figures
    f = rect_magnet_figures({**G, **FOLLOW, "magnet_pocket_clearance": 0})
    assert f["follows"] == 1.0 and f["corner_r"] == 0.0
    assert f["od_margin"] == pytest.approx(R_OR - math.hypot(W / 2 - C, R_TOP), abs=1e-9)      # the top chamfer's upper corner
    web = 2 * min(y * math.sin(HALF) - x * math.cos(HALF) for x, y in ((W / 2 - C, R_BOT), (W / 2, R_BOT + C)))
    assert f["web"] == pytest.approx(web, abs=1e-9)
    old = rect_magnet_figures({**G, **RECT})
    assert f["od_margin"] > old["od_margin"] and f["web"] > old["web"]
    g = rect_magnet_figures({**G, **FOLLOW})
    assert g["od_margin"] < f["od_margin"]                                     # the clearance moves the corners out


def test_validation_skips_the_corner_radius_and_keeps_the_block_limits():
    from motor_ai_sim.geometry_validation import validate_parameter_values

    def fields(**ov):
        return {b["field"] for b in validate_parameter_values({**G, **FOLLOW, **ov})}
    assert "pocket_corner_r" not in fields(pocket_corner_r=1.8)               # not used by this pocket
    assert "magnet_chamfer" in fields(magnet_chamfer=6.6)
    assert "rotor_hole" in fields(rotor_hole=0.95)
    for c in (0.3, 1.0, 2.0):                                                  # the optimiser's chamfer range builds
        assert not fields(magnet_chamfer=c) & {"magnet_chamfer", "magnet_width", "rotor_hole", "pocket_corner_r"}
        _built(**dict(FOLLOW, magnet_chamfer=c))


def test_sheet_identity():
    from motor_ai_sim.die_sheet import sheet_id
    assert sheet_id({**G, **RECT, "pocket_follows_chamfer": 0}) == sheet_id({**G, **RECT})
    assert sheet_id({**G, **FOLLOW}) != sheet_id({**G, **RECT})
    assert sheet_id({**G, **FOLLOW}) != sheet_id({**G, **FOLLOW, "magnet_chamfer": 0.5})   # the chamfer now cuts the sheet
    assert sheet_id({**G, **FOLLOW}) == sheet_id({**G, **FOLLOW, "pocket_corner_r": 1.0})  # the corner radius does not


def test_registry_fingerprint_schema():
    from motor_ai_sim.geo_fingerprint import canonical_geometry
    from motor_ai_sim.geometry.motor_geometry import identity_view, optional_value, registry_keys
    from motor_ai_sim.routes._validation import SCHEMA_FALLBACK
    assert "pocket_follows_chamfer" in registry_keys("die") and SCHEMA_FALLBACK["pocket_follows_chamfer"]["unset_ok"] is True
    assert identity_view({"pocket_follows_chamfer": 0, "a": 1}) == {"a": 1}
    assert identity_view({"pocket_follows_chamfer": True}) == {"pocket_follows_chamfer": 1.0}
    assert optional_value("pocket_follows_chamfer", {}) == 0.0
    assert canonical_geometry({**G, "pocket_follows_chamfer": 0}) == canonical_geometry(G)


def test_mechanics_line_to_line_and_with_clearance():
    from motor_ai_sim.simulation.mechanical import pocket_clearance as pkc
    for clr in (0.0, CLR):
        m = CadQueryMotor()
        m.set_parameters({**G, **FOLLOW, "magnet_pocket_clearance": clr})
        polys = m.get_2d_polygons(0.0)
        out = pkc.mechanical_polys(polys, m.parameters)
        assert len(out["magnets"]) == 14
        assert (out is polys) == (clr == 0.0)                                  # line-to-line: the drawn magnet is the seat


def test_the_eval_path_drops_an_infeasible_block():
    from motor_ai_sim.optimization import refine_proc
    with pytest.raises(ValueError, match="block magnet"):
        refine_proc.run_one({**G, **FOLLOW, "magnet_chamfer": 6.6}, current_a=10.0, steps=8, coil_temp_c=20.0)
