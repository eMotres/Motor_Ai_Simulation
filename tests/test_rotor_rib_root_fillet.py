"""`rotor_rib_root_fillet_r` (identity refactor step 5, 2026-12-10): the rounding at the rib roots of the rotor, opt-in, a die (sheet) key.

The rib root is the corner at the INNER end of a magnet pocket, where the thin iron rib between two neighbouring pockets meets the hub ring.
Absent / any spelling of off = the sharp corners of every stored machine, bit for bit.  The key is ONE registry entry
(``geometry.motor_geometry.OPTIONAL_KEYS``, ``canonicalise_off``): its reader, its whole-load rule, its storage spelling and every
print come from that entry; nothing here tests a private normaliser.  Generic 12 mm die only (no closed-motor data).
"""
import re
from pathlib import Path

import pytest
import yaml
from shapely.ops import unary_union

from motor_ai_sim import geo_fingerprint as GF
from motor_ai_sim.cadquery_geometry import CadQueryMotor
from motor_ai_sim.geometry import motor_geometry as MG
from tests.test_magnet_flat import G

KEY = "rotor_rib_root_fillet_r"
R = 0.15
REPO = Path(__file__).resolve().parents[1]
#: every spelling of "off" the brief names, and more
OFF = (None, "", " ", 0, 0.0, "0", "0.0", "off", "false", "abc", -1, -1.0, 1e-6, 1e-4, False, True, float("nan"), float("inf"))


def _motor(**ov):
    m = CadQueryMotor()
    m.set_parameters({**G, **ov})
    return m


def _polys(**ov):
    return _motor(**ov).get_2d_polygons(rotor_angle_deg=0.0)


def _mags(P):
    return [x[0] if isinstance(x, tuple) else x for x in P["magnets"]]


def _union(polys):
    return unary_union(list(polys))


# ── the registry entry: ONE reader, ONE spelling of off ───────────────────────────────────────────────────────────────────────────────────────

def test_the_key_is_one_registry_entry():
    from motor_ai_sim import cadquery_geometry as cq
    e = MG._entry(KEY)
    assert e.scope == "die" and e.absent == 0.0 and e.canonicalise_off
    assert e.reset_on_whole_load and e.reset_on_whole_preset and e.reset_on_whole_builder
    assert MG.RIB_ROOT_FILLET == KEY
    for v in OFF:
        assert MG.optional_value(KEY, {KEY: v}) == 0.0, v
        assert cq._rib_root_fillet_r({KEY: v}) == 0.0, v                    # the builders call the registry reader
    assert MG.optional_value(KEY, {}) == 0.0 and MG.optional_value(KEY, None) == 0.0
    assert MG.optional_value(KEY, {KEY: "0.5"}) == MG.optional_value(KEY, {KEY: " 0.5 "}) == MG.optional_value(KEY, {KEY: 0.5}) == 0.5
    assert MG.optional_value(KEY, {KEY: 2}) == 2.0


def test_the_web_mirror_reads_the_fillet_as_python_does():
    """The same table as web/src/lib/__tests__/mergeMachine.test.mjs (``readRibRootFilletR``); the entry's flags are pinned by
    tests/test_identity_storage.py::test_ts_key_lists_match_the_python_registry."""
    for v in (None, "", " ", 0, "0", "0.0", "off", "false", "abc", -1, 1e-6, 1e-4, False, True, float("nan"), float("inf"), "inf", "nan"):
        assert MG.optional_value(KEY, {KEY: v}) == 0.0, v
    for v, want in ((0.5, 0.5), ("0.5", 0.5), (" 0.5 ", 0.5), ("1e0", 1.0), (2, 2.0)):
        assert MG.optional_value(KEY, {KEY: v}) == want, v
    ts = (REPO / "web" / "src" / "lib" / "mergeMachine.ts").read_text(encoding="utf-8")
    assert "export const RIB_ROOT_FILLET = '%s'" % KEY in ts and "absent: 0, read: readRibRootFilletR" in ts


def test_the_die_comparators_carry_the_key_by_construction():
    from motor_ai_sim.routes import family as F
    assert F.OPTIONAL_DIE_KEYS == MG.registry_keys("die") and F.OPTIONAL_DIE_KEYS[-1] == KEY
    die = {**G, KEY: 0.5}
    assert F.optional_die_diffs(G, die) and F.optional_die_diffs(G, die)[0]["key"] == KEY
    for v in OFF:
        assert F.optional_die_diffs(G, {**G, KEY: v}) == [], v                # an off spelling is no difference
        assert F._machine_sig(G, {**G, KEY: v}) == F._machine_sig(G, G), v    # and signs as the machine without the key
    assert F._machine_sig(G, die) != F._machine_sig(G, G)


def test_canonical_optional_and_merge_machine_turn_every_off_spelling_into_absent():
    for v in OFF:
        assert KEY not in MG.identity_view({**G, KEY: v}), v
        assert KEY not in MG.merge_machine({**G, KEY: 0.5}, {KEY: v}), v
    assert MG.identity_view({**G, KEY: "0.5"})[KEY] == 0.5
    # a whole machine silent on the key has no fillet; a partial edit inherits it
    assert KEY not in MG.merge_machine({**G, KEY: 0.5}, dict(G))
    assert MG.merge_machine({**G, KEY: 0.5}, {"tooth_width": 1.1})[KEY] == 0.5
    for reset in ("load", "preset", "builder"):
        assert KEY not in MG.merge_machine({**G, KEY: 0.5}, dict(G), whole=True, reset=reset)


def test_the_live_object_never_carries_an_off_spelling():
    for v in OFF:
        assert KEY not in MG.MotorGeometryParams({**G, KEY: v}).to_dict(), v
    assert MG.MotorGeometryParams({**G, KEY: "0.5"}).to_dict()[KEY] == 0.5


# ── the builders (ported from the parked branch feat/rotor-rib-root-fillet, findings 1-8 of its reviews) ─────────────────────────────────────

def test_off_spellings_are_the_stored_builder_bit_for_bit():
    base = _polys()
    for v in (0, 0.0, None, "", "0", "off", -1.0, 1e-6, False):
        P = _polys(**{KEY: v})
        assert P["rotor"].wkt == base["rotor"].wkt, v
        assert [m.wkt for m in _mags(P)] == [m.wkt for m in _mags(base)], v


def test_the_fillet_adds_iron_in_the_pocket_corners_and_the_magnets_lose_exactly_that():
    base, P = _polys(), _polys(**{KEY: R})
    assert P["rotor"].is_valid and P["rotor"].geom_type == base["rotor"].geom_type
    gain = P["rotor"].area - base["rotor"].area
    lost = sum(m.area for m in _mags(base)) - sum(m.area for m in _mags(P))
    assert gain > 1e-6 and lost > 1e-6
    assert gain == pytest.approx(lost, rel=5e-3)
    assert P["rotor"].intersection(unary_union(_mags(P))).area < 1e-6
    n_poles = int(G["num_poles"])
    one_corner = (1 - 3.141592653589793 / 4) * R * R
    assert 0.3 * 2 * n_poles * one_corner < gain < 3.0 * 2 * n_poles * one_corner
    assert P["stator"].wkt == base["stator"].wkt and P["shaft"].wkt == base["shaft"].wkt


def test_a_larger_radius_adds_more_and_a_radius_without_room_keeps_a_valid_rotor():
    a, b = _polys(**{KEY: R}), _polys(**{KEY: 2 * R})
    assert b["rotor"].area > a["rotor"].area > _polys()["rotor"].area
    huge = _polys(**{KEY: 50.0})
    assert huge["rotor"].is_valid and not huge["rotor"].is_empty


def test_the_mesh_builder_rounds_the_same_rotor():
    def area(mesh):
        v, t = mesh["rotor_core"]["vertices"], mesh["rotor_core"]["faces"]
        return sum(abs((v[b][0] - v[a][0]) * (v[c][1] - v[a][1]) - (v[c][0] - v[a][0]) * (v[b][1] - v[a][1])) / 2 for a, b, c in t)
    m0, m1 = _motor().get_2d_mesh_data(), _motor(**{KEY: R}).get_2d_mesh_data()
    assert area(m1) > area(m0) + 1e-6


def test_segmented_magnets_conserve_material_and_stay_disjoint_from_the_iron():
    ov = {"magnet_lamination_tan": 0.11}
    base, P = _polys(**ov), _polys(**{**ov, KEY: 0.5})
    gain = P["rotor"].area - base["rotor"].area
    lost = _union(_mags(base)).area - _union(_mags(P)).area
    assert gain > 1e-3 and lost == pytest.approx(gain, rel=0.02)
    assert P["rotor"].intersection(_union(_mags(P))).area < 1e-4
    air = _union(_mags(base)).union(base["rotor"]).difference(_union(_mags(P)).union(P["rotor"])).area
    assert air < 1e-3


def test_the_original_iron_is_never_removed():
    for ov in ({"magnet_down_height": 0.2}, {}, {"magnet_fill_down": 0.85}, {"rotor_fill_r": 0.2}):
        base, P = _polys(**ov), _polys(**{**ov, KEY: 0.5})
        assert base["rotor"].difference(P["rotor"]).area < 1e-9, ov


def test_a_larger_radius_is_clipped_not_switched_off():
    areas = [_polys(**{KEY: r})["rotor"].area for r in (0.15, 0.5, 1.0, 5.0)]
    assert areas[0] < areas[1] <= areas[2] + 1e-9 <= areas[3] + 2e-9, areas
    assert areas[2] > _polys()["rotor"].area + 1e-3


def test_both_builders_draw_the_same_partition():
    from shapely.geometry import Polygon

    def _mesh_polys(mesh, name):
        v, f = mesh[name]["vertices"], mesh[name]["faces"]
        return _union(Polygon([v[a][:2], v[b][:2], v[c][:2]]) for a, b, c in f)
    m = _motor(**{KEY: R})
    P, M = m.get_2d_polygons(rotor_angle_deg=0.0), m.get_2d_mesh_data()
    rot = _mesh_polys(M, "rotor_core")
    sd = P["rotor"].symmetric_difference(rot).area
    assert sd < 0.01 * (P["rotor"].area - _polys()["rotor"].area) + 1e-6 or sd < 1e-3


def test_a_pocket_clearance_is_never_consumed_and_the_pair_is_refused_by_name():
    from motor_ai_sim.geometry_validation import validate_parameter_values
    ov = {"magnet_pocket_clearance": 0.04, KEY: 0.2}
    errs = validate_parameter_values({**G, **ov})
    fields = {e.get("field") for e in errs if "magnet_pocket_clearance = 0" in str(e.get("message"))}
    assert fields == {KEY, "magnet_pocket_clearance"}, errs                    # either field can be the edit: named on both
    for v in ("0", 0, None, "off", False, -1):
        assert not [e for e in validate_parameter_values({**G, "magnet_pocket_clearance": 0.04, KEY: v})
                    if "magnet_pocket_clearance = 0" in str(e.get("message"))], v
    base, P = _polys(magnet_pocket_clearance=0.04), _polys(**ov)               # the builders keep the sharp rotor and the clearance
    assert P["rotor"].wkt == base["rotor"].wkt and [m.wkt for m in _mags(P)] == [m.wkt for m in _mags(base)]


def test_the_put_refuses_the_pair_with_the_clear_message():
    from motor_ai_sim.routes.geometry import check_geometry_submission
    out = check_geometry_submission({"magnet_pocket_clearance": 0.04}, base={**G, KEY: 0.5})
    msgs = [e["message"] for e in out.get("invalid geometry parameter value", [])]
    assert any("rotor_rib_root_fillet_r needs magnet_pocket_clearance = 0" in m for m in msgs), out
    out = check_geometry_submission({KEY: 0.5}, base={**G, "magnet_pocket_clearance": 0.04})
    assert any("rotor_rib_root_fillet_r needs" in e["message"] for e in out.get("invalid geometry parameter value", [])), out


def test_the_native_viewer_swaps_rotor_and_magnets_together_and_reads_the_registry():
    src = (REPO / "src" / "motor_ai_sim" / "routes" / "geometry.py").read_text(encoding="utf-8")
    i = src.index("optional_value(RIB_ROOT_FILLET, params_dict)")
    assert "magnet_" in src[i:i + 2500]


def test_the_schema_is_0_to_5_mm_and_the_key_is_registered_where_a_new_geometry_key_must_be():
    from motor_ai_sim import mcp_tools
    from motor_ai_sim.geometry_validation import _NON_NEGATIVE_MM
    from motor_ai_sim.routes._validation import SCHEMA_FALLBACK, check_schema_bounds
    s = SCHEMA_FALLBACK[KEY]
    assert (s["min"], s["max"], s["unit"], s["unset_ok"]) == (0.0, 5.0, "mm", True)
    assert check_schema_bounds({KEY: 5.5}) and check_schema_bounds({KEY: -1}) and not check_schema_bounds({KEY: 1.5})
    assert KEY in _NON_NEGATIVE_MM and KEY in mcp_tools.GEOMETRY_DENYLIST
    assert KEY in GF.POST_BASELINE_KEYS and GF.DEFAULT_OF[KEY] is None
    assert KEY not in GF.ABSENT_MEANS                                          # nothing fills it into a stored configuration


# ── identity: every off spelling prints like the absent key, an on value moves every print ───────────────────────────────────────────────────

def _prints(geo):
    from motor_ai_sim import die_sheet, masses
    from motor_ai_sim.routes import family as F
    from motor_ai_sim.routes import simulation as S
    from motor_ai_sim.simulation.geometry_2d import geometry_fingerprint_v2
    die_doc = {"geometry": dict(geo)}
    return {
        "legacy49": S._geometry_fingerprint_impl(None, False, (dict(geo), dict(geo))),
        "canonical": S._geometry_fingerprint_impl(None, True, (dict(geo), dict(geo))),
        "sheet": die_sheet.sheet_id(geo),
        "v2": geometry_fingerprint_v2(dict(geo)),
        "build_sig": F._build_sig_of(die_doc, {}, {}),
        "area_key": masses._area_key(dict(geo)),
        "cad_hash": _cad_hash(geo),
    }


def _cad_hash(geo):
    m = CadQueryMotor()
    m.parameters = dict(geo)
    return m.get_parameter_hash()


def test_every_off_spelling_prints_like_the_absent_key_and_an_on_value_moves_every_print():
    ref = _prints(G)
    for v in OFF:
        assert _prints({**G, KEY: v}) == ref, v
    on = _prints({**G, KEY: 0.5})
    assert all(on[k] != ref[k] for k in ref), {k: on[k] == ref[k] for k in ref}
    assert _prints({**G, KEY: "0.5"}) == on                                    # a numeric string is the number it spells


def test_the_sheet_id_includes_the_key_only_when_set():
    from motor_ai_sim import die_sheet
    assert KEY not in die_sheet.sheet_of(G)
    assert die_sheet.sheet_of({**G, KEY: 0.5})[KEY] == 0.5
    assert die_sheet.sheet_id({**G, KEY: 0.5}) != die_sheet.sheet_id({**G, KEY: 0.7}) != die_sheet.sheet_id(G)
    assert die_sheet.sheet_id({"stator_diameter": 12}) == "sheet:fcd2f6ac36e720b5"   # the value of the build before the key


def test_the_mass_caches_see_the_radius():
    from motor_ai_sim import masses
    masses._AREA_CACHE.clear()
    a = masses.cad_areas_m2(dict(G))
    b = masses.cad_areas_m2({**G, KEY: 0.5})
    c = masses.cad_areas_m2({**G, KEY: 0.0})
    assert b["rotor"] > a["rotor"] and b["magnet"] < a["magnet"]
    assert c == a
    # the in-memory key of a machine without the key is the tuple of the build before it (the key enters only when on)
    assert KEY not in dict(masses._area_key(dict(G))) and dict(masses._area_key({**G, KEY: 0.5}))[KEY] == 0.5


def test_loading_a_machine_without_the_key_drops_the_previous_machines_radius():
    from motor_ai_sim.services import geometry_service as GS
    previous = GS._geom_get()
    try:
        GS.update_current_geometry(**{**G, KEY: 0.5})
        assert GS.get_current_geometry().to_dict()[KEY] == 0.5
        GS.update_current_geometry(**G)                                       # the whole-machine load of a machine that never had the key
        live = GS.get_current_geometry().to_dict()
        assert KEY not in live
        m = CadQueryMotor()
        m.set_parameters(dict(live))
        assert m.get_2d_polygons(rotor_angle_deg=0.0)["rotor"].wkt == _polys()["rotor"].wkt
        GS.update_current_geometry(**{**G, KEY: 0.5})
        GS.update_current_geometry(num_wires_per_slot=3)                      # a PARTIAL edit inherits it like any key
        assert GS.get_current_geometry().to_dict()[KEY] == 0.5
        GS.update_current_geometry(**{**G, KEY: "0"})                         # an explicit off is the absent key
        assert KEY not in GS.get_current_geometry().to_dict()
    finally:
        GS._geom_set(previous)


def test_set_parameters_never_keeps_the_previous_radius():
    m = CadQueryMotor()
    m.set_parameters({**G, KEY: 0.5})
    assert m.parameters[KEY] == 0.5
    m.set_parameters(dict(G))                                                  # a whole machine silent on the key
    assert KEY not in m.parameters
    m.set_parameters({**G, KEY: 0.5})
    m.set_parameters({**G, KEY: "off"})                                        # an explicit off
    assert KEY not in m.parameters


# ── readers of geometry_overrides: the overrides are a PATCH over the die (a configuration turns the die's fillet off) ─────────────────────────

DIE, CFG = "Generic Fillet Die", "C1"


@pytest.fixture()
def dies(tmp_path, monkeypatch):
    from motor_ai_sim.routes import family as F
    root = tmp_path / "dies"
    (root / DIE).mkdir(parents=True)
    (root / DIE / "die.yaml").write_text(yaml.safe_dump({"name": DIE, "geometry": {**G, KEY: 0.5}}, sort_keys=False), encoding="utf-8")
    (root / DIE / f"{CFG}.yaml").write_text(yaml.safe_dump({
        "name": CFG, "die": DIE, "geometry_overrides": {"motor_length": 40, KEY: None, "wire_parallel": None},
        "winding": {"connection": "4S", "n_parallel": 1, "n_series": 4},
        "duties": [{"name": "peak", "mode": "motor", "geometry": dict(G)}]}, sort_keys=False), encoding="utf-8")
    monkeypatch.setattr(F, "_DIES_DIR", root)
    monkeypatch.setattr(F, "_require_die_access", lambda *a, **k: None)
    monkeypatch.setenv(MG.FRESH_DERIVED_ENV, "0")
    return root


def _docs(root):
    return (yaml.safe_load((root / DIE / "die.yaml").read_text(encoding="utf-8")),
            yaml.safe_load((root / DIE / f"{CFG}.yaml").read_text(encoding="utf-8")))


def test_payload_reads_an_off_override_as_off(dies):
    from motor_ai_sim.routes import family as F
    geo = F.payload(DIE, CFG)["geometry"]
    assert KEY not in geo and geo["motor_length"] == 40
    assert geo["wire_parallel"] == 1                                          # a null override of another key still says nothing


def test_duty_geometry_diff_reads_an_off_override_as_off(dies):
    from motor_ai_sim.routes import family as F
    die_doc, cfg_doc = _docs(dies)
    assert [x for x in F.duty_geometry_diff(die_doc, cfg_doc, cfg_doc["duties"][0]) if x["key"] == KEY] == []
    on = dict(cfg_doc, geometry_overrides={"motor_length": 40})               # no override: the die's fillet stands
    assert [x["key"] for x in F.duty_geometry_diff(die_doc, on, cfg_doc["duties"][0])] == [KEY]


def test_config_build_check_reads_an_off_override_as_off(dies):
    from motor_ai_sim.routes import family as F
    _, cfg_doc = _docs(dies)
    out = F._config_build_check(dies / DIE, dies / DIE, cfg_doc)
    assert [x for x in out["config_vs_target"] if KEY in str(x)], out          # the configuration is NOT the die: its fillet is off


def test_config_coil_view_reads_an_off_override_as_off(dies, monkeypatch):
    from motor_ai_sim.routes import family as F
    from motor_ai_sim.simulation import geometry_2d
    seen = {}

    def _stop(*a, geo_override=None, **k):
        seen["geo"] = dict(geo_override or {})
        raise RuntimeError("stop")
    monkeypatch.setattr(geometry_2d, "params_from_config", _stop)
    die_doc, cfg_doc = _docs(dies)
    F._config_coil_view(DIE, CFG, die_doc, cfg_doc)
    assert seen["geo"] and KEY not in seen["geo"]


def test_model_source_and_motor_spec_read_an_off_override_as_off(dies, monkeypatch):
    from motor_ai_sim import winding
    from motor_ai_sim.motor_tests import model_source
    from motor_ai_sim.production import motor_spec
    from motor_ai_sim.routes import simulation as S
    die_doc, cfg_doc = _docs(dies)
    seen = {}
    monkeypatch.setattr(S, "_geometry_fingerprint", lambda g: seen.setdefault("end3d", dict(g)) and "fp")
    monkeypatch.setattr(S, "_end3d_lookup", lambda fp, g: None)
    model_source.resolve_end3d(die_doc, cfg_doc)
    assert seen["end3d"] and KEY not in seen["end3d"]

    def _wp(g):
        seen["spec"] = dict(g)
        return 1
    monkeypatch.setattr(winding, "wire_parallel_from_geo", _wp)
    try:
        motor_spec.build_table(die=DIE, config=CFG, die_doc=die_doc, cfg_doc=cfg_doc)
    except Exception:                                                          # noqa: BLE001 - only the geometry it read matters here
        pass
    assert seen.get("spec") is not None and KEY not in seen["spec"]


def test_no_reader_of_geometry_overrides_drops_null_values_by_hand():
    """A null override of a key whose off is stored ABSENT turns the die's key OFF; a hand-written ``if v is not None`` filter
    reads it as "says nothing" (= the die's ON).  Every such reader goes through ``merge_machine(..., whole=False)``."""
    hits = []
    for f in (REPO / "src" / "motor_ai_sim").rglob("*.py"):
        lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
        for i, line in enumerate(lines):
            if "geometry_overrides" in line and re.search(r"is not None", " ".join(lines[i:i + 2])) \
                    and re.search(r"for k, v in", " ".join(lines[i:i + 2])):
                hits.append(f"{f.relative_to(REPO)}:{i + 1}")
    assert hits == [], hits


def test_the_key_is_not_an_optimizer_variable():
    from motor_ai_sim import optimizable_set as OS
    from motor_ai_sim.routes._validation import SCHEMA_FALLBACK
    assert SCHEMA_FALLBACK["rotor_rib_root_fillet_r"].get("optimizable") is False
    assert "rotor_rib_root_fillet_r" not in OS.universe(SCHEMA_FALLBACK)
    assert "rotor_rib_root_fillet_r" not in OS.describe([], SCHEMA_FALLBACK)["optimizable"]
    assert "magnet_pocket_clearance" in OS.universe(SCHEMA_FALLBACK)          # the rest of the set is untouched
