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
R = 0.15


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


def _union(polys):
    return unary_union(list(polys))


def test_finding_1_segmented_magnets_conserve_material_and_stay_disjoint_from_the_iron():
    ov = {"magnet_lamination_tan": 0.11}
    base, P = _polys(**ov), _polys(**{**ov, KEY: 0.5})
    gain = P["rotor"].area - base["rotor"].area
    lost = _union(_mags(base)).area - _union(_mags(P)).area
    assert gain > 1e-3 and lost == pytest.approx(gain, rel=0.02)                   # what the iron gains the magnets lose, nothing more (was 0.92 lost for 0.47 gained)
    assert P["rotor"].intersection(_union(_mags(P))).area < 1e-4
    air = _union(_mags(base)).union(base["rotor"]).difference(_union(_mags(P)).union(P["rotor"])).area
    assert air < 1e-3                                                                # no new air


def test_finding_2_the_original_iron_is_never_removed():
    for ov in ({"magnet_down_height": 0.2}, {}, {"magnet_fill_down": 0.85}, {"rotor_fill_r": 0.2}):
        base, P = _polys(**ov), _polys(**{**ov, KEY: 0.5})
        assert base["rotor"].difference(P["rotor"]).area < 1e-9, ov


def test_finding_3_the_mass_caches_see_the_radius():
    from motor_ai_sim import masses
    masses._AREA_CACHE.clear()
    a = masses.cad_areas_m2(dict(G))
    b = masses.cad_areas_m2({**G, KEY: 0.5})
    c = masses.cad_areas_m2({**G, KEY: 0.0})
    assert b["rotor"] > a["rotor"] and b["magnet"] < a["magnet"]
    assert c == a                                                                    # absent and 0 are one machine (one cache entry)
    assert masses._area_key(dict(G)) == masses._area_key({**G, KEY: 0.0}) == masses._area_key({**G, KEY: None}) == masses._area_key({**G, KEY: 1e-6})


def test_finding_4_the_default_changes_no_stored_hash():
    from motor_ai_sim import die_sheet
    from motor_ai_sim.routes import family
    assert KEY not in GF.ABSENT_MEANS and KEY not in family._ABSENT_MEANS            # nothing fills the key into a stored configuration: the legacy 49-key print is the one of the build before
    assert KEY in GF.POST_BASELINE_KEYS
    assert die_sheet.sheet_id({"stator_diameter": 12}) == "sheet:fcd2f6ac36e720b5"   # the value of the build before the key (reviewer's probe)
    dies = Path(__file__).resolve().parents[1] / "config" / "dies"
    seen = 0
    import yaml
    for f in sorted(dies.glob("*/die.yaml")):
        geo = (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("geometry") or {}
        for v in (0.0, None, "", 1e-6, -1.0):
            assert GF.canonical_geometry({**geo, KEY: v}) == GF.canonical_geometry(geo), (f.parent.name, v)
            assert die_sheet.sheet_id({**geo, KEY: v}) == die_sheet.sheet_id(geo), (f.parent.name, v)
        assert GF.canonical_geometry({**geo, KEY: 0.5}) != GF.canonical_geometry(geo)     # a real value is part of the machine
        assert die_sheet.sheet_id({**geo, KEY: 0.5}) != die_sheet.sheet_id(geo)
        seen += 1
    assert seen >= 1


def test_finding_5_a_pocket_clearance_is_never_consumed():
    from motor_ai_sim.geometry_validation import validate_parameter_values
    ov = {"magnet_pocket_clearance": 0.04, KEY: 0.2}
    errs = validate_parameter_values({**G, **ov})
    assert any(e.get("field") == KEY or e.get("key") == KEY for e in errs), errs      # the combination is refused by name
    base, P = _polys(magnet_pocket_clearance=0.04), _polys(**ov)                      # and the builders keep the sharp rotor and the clearance
    assert P["rotor"].wkt == base["rotor"].wkt and [m.wkt for m in _mags(P)] == [m.wkt for m in _mags(base)]


def test_finding_6_a_larger_radius_is_clipped_not_switched_off():
    areas = [_polys(**{KEY: r})["rotor"].area for r in (0.15, 0.5, 1.0, 5.0)]
    assert areas[0] < areas[1] <= areas[2] + 1e-9 <= areas[3] + 2e-9, areas        # a radius beyond the room the corner has is clipped to it, never refused
    assert areas[2] > _polys()["rotor"].area + 1e-3


def test_finding_7_both_builders_draw_the_same_partition():
    from shapely.geometry import Polygon

    def _mesh_polys(mesh, name):
        v, f = mesh[name]["vertices"], mesh[name]["faces"]
        return _union(Polygon([v[a][:2], v[b][:2], v[c][:2]]) for a, b, c in f)
    m = _motor(**{KEY: R})
    P, M = m.get_2d_polygons(rotor_angle_deg=0.0), m.get_2d_mesh_data()
    rot = _mesh_polys(M, "rotor_core")
    assert P["rotor"].symmetric_difference(rot).area < 0.01 * (P["rotor"].area - _polys()["rotor"].area) + 1e-6 or P["rotor"].symmetric_difference(rot).area < 1e-3
    gain = P["rotor"].area - _polys()["rotor"].area
    lost = sum(x.area for x in _mags(_polys())) - sum(x.area for x in _mags(P))
    assert gain == pytest.approx(lost, rel=5e-3)                                      # the conservation claim, at a radius the 0.05 mm weld does not eat


def test_finding_8_the_native_viewer_swaps_rotor_and_magnets_together():
    src = (Path(__file__).resolve().parents[1] / "src" / "motor_ai_sim" / "routes" / "geometry.py").read_text(encoding="utf-8")
    assert "rotor_rib_root_fillet_r" in src and "magnet_" in src[src.index("rotor_rib_root_fillet_r"):src.index("rotor_rib_root_fillet_r") + 2500]


def test_the_key_is_registered_where_a_new_geometry_key_must_be():
    from motor_ai_sim import report
    from motor_ai_sim.geometry_validation import _NON_NEGATIVE_MM
    from motor_ai_sim.routes._validation import SCHEMA_FALLBACK
    assert KEY in GF.DEFAULT_OF and KEY in GF.NON_POSITIVE_IS_DEFAULT and report._GEO_SIG_ABSENT_MEANS[KEY] == 0.0 and KEY in _NON_NEGATIVE_MM
    s = SCHEMA_FALLBACK[KEY]
    assert s["min"] == 0.0 and s["unit"] == "mm" and s["unset_ok"] is True


# ── the identity design (third review): ONE definition of "off", normalised where a geometry enters the system and where it is hashed ───────────────────────────────

OFF = (None, "", 0, 0.0, "0", "0.0", " ", "off", -1.0, 1e-6, "abc", False)


def test_finding_4_every_spelling_of_off_hashes_like_the_absent_key_in_both_prints():
    import yaml
    from motor_ai_sim.routes import simulation as S
    dies = Path(__file__).resolve().parents[1] / "config" / "dies"
    seen = 0
    for f in sorted(dies.glob("*/die.yaml")):
        geo = (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("geometry") or {}
        for canonical in (False, True):                                               # False = the WRITER's legacy print (WRITE_CANONICAL is off)
            ref = S._geometry_fingerprint_impl(None, canonical, (dict(geo), dict(geo)))
            for v in OFF:
                snap = ({**geo, KEY: v}, {**geo, KEY: v})
                assert S._geometry_fingerprint_impl(None, canonical, snap) == ref, (f.parent.name, canonical, v)
            on = S._geometry_fingerprint_impl(None, canonical, ({**geo, KEY: 0.5}, {**geo, KEY: 0.5}))
            assert on != ref
            assert S._geometry_fingerprint_impl(None, canonical, ({**geo, KEY: "0.5"}, {**geo, KEY: " 0.5 "})) == on        # finding 10 on the print
        seen += 1
    assert seen >= 1


def test_finding_9_loading_a_machine_without_the_key_drops_the_previous_machines_radius():
    from motor_ai_sim.services import geometry_service as GS
    previous = GS._geom_get()
    try:
        GS.update_current_geometry(**{**G, KEY: 0.5})
        live = GS.get_current_geometry().to_dict()
        assert live[KEY] == 0.5
        GS.update_current_geometry(**G)                                               # the whole-machine load of a stored machine that never had the key
        live = GS.get_current_geometry().to_dict()
        assert KEY not in live
        m = CadQueryMotor()
        m.set_parameters(dict(live))
        assert m.get_2d_polygons(rotor_angle_deg=0.0)["rotor"].wkt == _polys()["rotor"].wkt
        GS.update_current_geometry(**{**G, KEY: 0.5})
        GS.update_current_geometry(num_wires_per_slot=3)                              # a PARTIAL edit (a sweep candidate) inherits it like any key
        assert GS.get_current_geometry().to_dict()[KEY] == 0.5
        GS.update_current_geometry(**{**G, KEY: "0"})                                 # an explicit off is the absent key
        assert KEY not in GS.get_current_geometry().to_dict()
    finally:
        GS._geom_set(previous)


def test_finding_10_a_numeric_string_is_the_number_it_spells_everywhere():
    from motor_ai_sim import die_sheet
    assert _polys(**{KEY: "0.5"})["rotor"].wkt == _polys(**{KEY: 0.5})["rotor"].wkt
    assert die_sheet.sheet_id({**G, KEY: "0.5"}) == die_sheet.sheet_id({**G, KEY: 0.5}) != die_sheet.sheet_id(G)
    assert GF.canonical_geometry({**G, KEY: "0.5"}) == GF.canonical_geometry({**G, KEY: 0.5})
    for v in OFF:
        assert die_sheet.sheet_id({**G, KEY: v}) == die_sheet.sheet_id(G), v
        assert GF.canonical_geometry({**G, KEY: v}) == GF.canonical_geometry(G), v
    from motor_ai_sim import masses
    assert masses._area_key({**G, KEY: "0.5"}) == masses._area_key({**G, KEY: 0.5}) != masses._area_key(G)
