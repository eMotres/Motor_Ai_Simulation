"""`rotor_rib_root_fillet_r` (2026-12-09): the rounding at the rib roots of the rotor, opt-in.

The rib root is the corner at the INNER end of a magnet pocket, where the thin iron rib between two neighbouring pockets meets the hub ring (a stress peak at
9000 rpm on a ferrite spoke rotor).  Absent / 0 = the sharp corners of every stored machine, bit for bit.  Generic 12 mm die only (no closed-motor data).
"""
import json
from pathlib import Path

import pytest
from shapely.ops import unary_union

from motor_ai_sim import geo_fingerprint as GF
from motor_ai_sim.cadquery_geometry import CadQueryMotor, _rib_root_fillet_r
from tests.test_magnet_flat import G

KEY = "rotor_rib_root_fillet_r"
R = 0.05


def _motor(**ov):
    m = CadQueryMotor()
    m.set_parameters({**G, **ov})
    return m


def _polys(**ov):
    return _motor(**ov).get_2d_polygons(rotor_angle_deg=0.0)


def _mags(P):
    return [x[0] if isinstance(x, tuple) else x for x in P["magnets"]]


def test_absent_zero_blank_and_negative_are_the_stored_builder_bit_for_bit():
    base = _polys()
    for v in (0, 0.0, None, "", -1.0, 1e-6):
        P = _polys(**{KEY: v})
        assert P["rotor"].wkt == base["rotor"].wkt, v
        assert [m.wkt for m in _mags(P)] == [m.wkt for m in _mags(base)], v
    assert [_rib_root_fillet_r({KEY: v}) for v in (None, 0, "x", -2, 0.5)] == [0.0, 0.0, 0.0, 0.0, 0.5]


def test_the_fillet_adds_iron_in_the_pocket_corners_and_the_magnets_lose_exactly_that():
    base, P = _polys(), _polys(**{KEY: R})
    assert P["rotor"].is_valid and P["rotor"].geom_type == base["rotor"].geom_type
    gain = P["rotor"].area - base["rotor"].area
    lost = sum(m.area for m in _mags(base)) - sum(m.area for m in _mags(P))
    assert gain > 1e-6 and lost > 1e-6
    assert gain == pytest.approx(lost, rel=5e-3)                                 # the iron never overlaps a magnet and no void is left: what the iron gains the magnets lose
    assert P["rotor"].intersection(unary_union(_mags(P))).area < 1e-6           # no iron inside a magnet
    n_poles = int(G["num_poles"])
    one_corner = (1 - 3.141592653589793 / 4) * R * R                             # the area of a 90 degree corner fillet; the pocket bottom is close to square
    assert 0.3 * 2 * n_poles * one_corner < gain < 3.0 * 2 * n_poles * one_corner   # two corners per pocket
    assert P["stator"].wkt == base["stator"].wkt and P["shaft"].wkt == base["shaft"].wkt     # nothing but the rotor side moves


def test_a_larger_radius_adds_more_and_a_radius_without_room_keeps_the_sharp_rotor():
    a, b = _polys(**{KEY: R}), _polys(**{KEY: 2 * R})
    assert b["rotor"].area > a["rotor"].area > _polys()["rotor"].area
    huge = _polys(**{KEY: 50.0})                                                 # more than the rotor has: the guard keeps a valid rotor, never a broken one
    assert huge["rotor"].is_valid and not huge["rotor"].is_empty


def test_the_mesh_builder_rounds_the_same_rotor():
    def area(mesh):
        v, t = mesh["rotor_core"]["vertices"], mesh["rotor_core"]["faces"]
        return sum(abs((v[b][0] - v[a][0]) * (v[c][1] - v[a][1]) - (v[c][0] - v[a][0]) * (v[b][1] - v[a][1])) / 2 for a, b, c in t)
    m0, m1 = _motor().get_2d_mesh_data(), _motor(**{KEY: R}).get_2d_mesh_data()
    assert area(m1) > area(m0) + 1e-6


def test_the_key_is_registered_everywhere_a_new_geometry_key_must_be():
    from motor_ai_sim import die_sheet, report
    from motor_ai_sim.geometry_validation import _NON_NEGATIVE_MM
    from motor_ai_sim.routes._validation import SCHEMA_FALLBACK
    assert GF.ABSENT_MEANS[KEY] == 0.0 and KEY in GF.POST_BASELINE_KEYS and KEY in GF.DEFAULT_OF
    assert die_sheet.DEFAULTS[KEY] == 0.0 and report._GEO_SIG_ABSENT_MEANS[KEY] == 0.0 and KEY in _NON_NEGATIVE_MM
    s = SCHEMA_FALLBACK[KEY]
    assert s["min"] == 0.0 and s["unit"] == "mm" and s["unset_ok"] is True


def test_the_default_value_does_not_move_the_fingerprint_of_any_stored_die():
    dies = Path(__file__).resolve().parents[1] / "config" / "dies"
    seen = 0
    for f in sorted(dies.glob("*/die.yaml")):
        import yaml
        geo = (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("geometry") or {}
        assert GF.canonical_geometry({**geo, KEY: 0.0}) == GF.canonical_geometry(geo), f.parent.name
        assert GF.canonical_geometry({**geo, KEY: 0.5}) != GF.canonical_geometry(geo), f.parent.name      # a real value is part of the machine
        seen += 1
    assert seen >= 1
