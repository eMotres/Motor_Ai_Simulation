"""Identity refactor step 3: every hash, stamp and cache key of a machine goes through the ONE normaliser of optional
geometry keys (``motor_geometry.identity_view`` for a whole machine, ``identity_patch`` for an override), and the two
real gaps of today are closed (2026-12-09).

Pinned here:
* F11 - the field-snapshot key (``routes.simulation._geo_ov_for_key``) compared only override keys the live machine
  carries, so ``{magnet_flat: 1}`` over a sharp live machine was keyed as "the config machine" and the stale snapshot
  was served.  Every registered optional key is now compared on the RESOLVED machine.
* masses - the section / polar caches did not key ``magnet_flat``, ``magnet_pocket_clearance``, ``wire_bore_margin``,
  ``wire_omit``, ``k_end_by_turns``: two machines differing only in one of them shared a cached area / polar moment.
* duty stamps - ``family.duty_geometry_diff`` compared only keys BOTH sides carry; the registry keys are compared with
  absent = default.
* identity - for the stored public dies, the generic fixture and every spelling of today's keys, each hash / stamp /
  key equals what a VERBATIM copy of the step-2 function returns (the code is kept below; only docstrings dropped).
* a synthetic canonicalised registry entry: its off spellings hash like ABSENT at every site, its on value '0.5' like
  0.5 - the guarantee a new key (step 5) relies on.
Generic fixtures and the three public stored dies under config/dies only."""
import copy
import dataclasses
import glob
import importlib
import json
import os
import types
from pathlib import Path

import pytest
import yaml

from motor_ai_sim.geometry import motor_geometry as MG

REPO = Path(__file__).resolve().parents[1]

#: the generic flat-magnet-capable machine of tests/test_magnet_flat.py (whole: all 18 builder inputs)
G = dict(stator_diameter=12, motor_length=40, air_gap=0.1, sleeve_thickness=0, core_thickness=0.7, slot_height=1.842,
         tooth_width=1.0, tooth2_width=0.6, cut_width=1.2, stator_fillet_r=0.5, stator_fillet_r1=0.05,
         insulation_thickness=0.125, slot_hs=0.11, magnet_height=2.0, magnet_fill_up=0.608, magnet_fill_down=0.85,
         magnet_fill_radius=0.2, magnet_up_gap=0.1, magnet_down_height=2.0, magnet_lamination=0, rotor_hole=0.7,
         rotor_fill_r=0.0, rotor_house_height=0.258, shaft_height=0.5, num_seg=2, num_slots_per_segment=6,
         num_poles_per_segment=5, num_slots=12, num_poles=10, wire_spacing_y=0.05, wire_width=0.2, wire_height=0.8,
         num_wires_per_slot=2, wire_split=3, wire_spacing_x=0.03, wire_bore_margin=0.04)
SHARP = {k: v for k, v in G.items() if k not in ("wire_bore_margin", "sleeve_thickness")}   # no optional key at all

ZZZ = "zzz_test_key"
OFF_SPELLINGS = [None, "", 0, "0", "off", -1, 1e-6]


# --- verbatim copies of the step-2 functions (refactor/identity-2-merges), compiled in their own module's namespace ------

# ``OLD_SRC`` (at the end of this file): generated from ``git show refactor/identity-2-merges:<file>``, docstrings dropped.


def _old(module: str, name: str):
    """The step-2 function ``name`` of ``module``, compiled from its verbatim source in a copy of the module namespace
    taken NOW (so a monkeypatch made before the call is seen as the old code would see it)."""
    mod = importlib.import_module(module)
    ns = dict(vars(mod))
    exec(compile("from __future__ import annotations\n" + OLD_SRC[(module, name)], "<old %s.%s>" % (module, name), "exec"),
         ns)
    return ns[name]


def _stored_payloads():
    """The three public stored dies x their configurations, built as ``routes/family.py payload()`` builds them."""
    from motor_ai_sim.geo_fingerprint import ABSENT_MEANS
    out = []
    for dfile in sorted(glob.glob(str(REPO / "config" / "dies" / "*" / "die.yaml"))):
        die = yaml.safe_load(open(dfile, encoding="utf-8")) or {}
        for cf in sorted(glob.glob(os.path.join(os.path.dirname(dfile), "*.yaml"))):
            if cf.endswith("die.yaml"):
                continue
            c = yaml.safe_load(open(cf, encoding="utf-8")) or {}
            geo = dict(die.get("geometry") or {})
            geo.update({k: v for k, v in (c.get("geometry_overrides") or {}).items() if v is not None})
            for k, v in ABSENT_MEANS.items():
                if geo.get(k) is None:
                    geo[k] = v
            out.append((die, c, geo))
    assert len(out) == 3
    return out


def _spellings():
    """Whole machines with today's optional keys spelled every way they reach a hash (explicit default, absent, '0',
    None, a bool, a word, a number as a string, on)."""
    out = [G, SHARP]
    for k, vals in {"magnet_flat": [0, 0.0, "0", None, True, False, 1, "1"],
                    "magnet_pocket_clearance": [0.0, "0", None, 0.04, "0.04", True],
                    "sleeve_thickness": [0, "0", None, 0.2],
                    "wire_bore_margin": [None, "", 0, 0.042, "0.042", True],
                    "wire_omit": [0, None, 1, "1"],
                    "k_end_by_turns": [0, 1, True, None, ""],
                    "stator_outer_notches": [False, True, 0, "off", None]}.items():
        out.append({kk: vv for kk, vv in G.items() if kk != k})
        for v in vals:
            out.append({**G, k: v})
    out += [geo for _d, _c, geo in _stored_payloads()]
    return out


class _Live:
    def __init__(self, d):
        self._d = dict(d)

    def to_dict(self):
        return dict(self._d)


@pytest.fixture()
def live_geo(monkeypatch):
    """Point the live geometry object at a given dict (what ``get_current_geometry().to_dict()`` returns)."""
    from motor_ai_sim.services import geometry_service as GS

    def _set(d):
        monkeypatch.setattr(GS, "get_current_geometry", lambda *a, **k: _Live(d))
    return _set


def _read_zzz(g):
    raw = (g or {}).get(ZZZ)
    if raw is None or raw == "" or isinstance(raw, bool):
        return 0.0
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return 0.0
    return v if (v == v and v > 1e-4) else 0.0


@pytest.fixture()
def zzz(monkeypatch):
    """A synthetic canonicalised registry entry (absent = off; the shape a new key such as the rib-root fillet takes)."""
    entry = MG.OptionalKey(ZZZ, "die", 0.0, _read_zzz, canonicalise_off=True)
    monkeypatch.setattr(MG, "OPTIONAL_KEYS", MG.OPTIONAL_KEYS + (entry,))
    return entry


# ======================================================================================================================
# F11: the field-snapshot key sees an optional key the live machine lacks
# ======================================================================================================================

@pytest.mark.parametrize("ov", [{"magnet_flat": 1}, {"magnet_pocket_clearance": 0.04}, {"wire_bore_margin": 0.042},
                                {"sleeve_thickness": 0.2}, {"stator_outer_notches": False}])
def test_snapshot_key_refuses_an_optional_key_the_live_machine_lacks(live_geo, ov):
    from motor_ai_sim.routes.simulation import _geo_ov_for_key
    live_geo(SHARP)
    assert _geo_ov_for_key(ov) == tuple(sorted(ov.items()))           # not None: the stale snapshot is refused
    assert _geo_ov_for_key({**SHARP, **ov}) is not None                 # the same through a whole override


def test_snapshot_key_whole_override_silent_on_the_notches_over_notches_off(live_geo):
    """Live notches OFF; a whole override silent on the flag builds a NOTCHED stator (the solver's merge rule)."""
    from motor_ai_sim.routes.simulation import _geo_ov_for_key
    from motor_ai_sim.simulation.geometry_2d import merge_geo_override
    live_geo({**SHARP, "stator_outer_notches": False})
    assert MG.stator_outer_notches(merge_geo_override({**SHARP, "stator_outer_notches": False}, dict(SHARP)))
    assert _geo_ov_for_key(dict(SHARP)) is not None


@pytest.mark.parametrize("ov", [dict(SHARP), {"magnet_flat": 0}, {"magnet_pocket_clearance": 0.0},
                                {"sleeve_thickness": 0}, {"wire_omit": 0}, {"k_end_by_turns": 0},
                                {"stator_outer_notches": True}, {"not_a_geometry_key": 3}, {**SHARP, "magnet_flat": 0}])
def test_snapshot_key_same_machine_is_none(live_geo, ov):
    from motor_ai_sim.routes.simulation import _geo_ov_for_key
    live_geo(SHARP)
    assert _geo_ov_for_key(ov) is None


def test_snapshot_key_unchanged_where_the_old_loop_decided(live_geo):
    """Every override the step-2 loop already judged keeps its answer (the tuple included)."""
    from motor_ai_sim.routes.simulation import _geo_ov_for_key
    old = _old("motor_ai_sim.routes.simulation", "_geo_ov_for_key")
    cases = 0
    for live in (G, SHARP, {**G, "magnet_flat": 1, "magnet_pocket_clearance": 0.04, "stator_outer_notches": False}):
        live_geo(live)
        ovs = [dict(live), {"magnet_height": 2.5}, {"air_gap": 0.1 + 1e-9}, {"air_gap": "0.1"}, {"air_gap": "x"},
               {"magnet_flat": 0}, {"magnet_flat": 1}, {k: live[k] for k in ("stator_diameter", "core_thickness")},
               {**live, "slot_height": 2.0}, {"wire_bore_margin": 0.05}, {"num_poles": 10, "foo": None}]
        for ov in ovs:
            o = old(ov)
            if o is not None:
                assert _geo_ov_for_key(ov) == o
                cases += 1
            elif not _new_optional_differs(live, ov):
                assert _geo_ov_for_key(ov) is None
                cases += 1
    assert cases >= 25


def _new_optional_differs(live, ov):
    """Does ``ov`` over ``live`` (the solver's merge rule) change a registered optional key as the builder reads it?"""
    resolved = MG.merge_machine(dict(live), ov, keep_none=True, reset=None)
    return any(MG.optional_value(e.name, resolved) != MG.optional_value(e.name, live) for e in MG.OPTIONAL_KEYS)


# ======================================================================================================================
# masses: the section and polar caches key every registered optional key by what the builder reads
# ======================================================================================================================

def _fresh_areas(geo):
    from motor_ai_sim import masses as M
    M._AREA_CACHE.clear()
    return M.cad_areas_m2(dict(geo))


@pytest.mark.parametrize("key,val", [("magnet_flat", 1), ("magnet_pocket_clearance", 0.025),
                                     ("wire_omit", 1), ("wire_bore_margin", 0.3)])
def test_areas_of_two_machines_differing_only_in_an_optional_key(key, val):
    from motor_ai_sim import masses as M
    base = {k: v for k, v in G.items() if k != key}
    other = {**base, key: val}
    want_base, want_other = _fresh_areas(base), _fresh_areas(other)
    assert want_base and want_other and want_base != want_other         # the key moves a section (precondition)
    M._AREA_CACHE.clear()
    assert M.cad_areas_m2(dict(base)) == want_base
    assert M.cad_areas_m2(dict(other)) == want_other                     # not the first machine's cached areas
    n = len(M._AREA_CACHE)
    assert M.cad_areas_m2(dict(other)) == want_other and len(M._AREA_CACHE) == n   # the same machine twice: one entry


def test_area_key_reads_each_optional_key_as_the_builder():
    from motor_ai_sim.masses import _area_key
    for k in ("magnet_flat", "magnet_pocket_clearance", "wire_bore_margin", "wire_omit", "k_end_by_turns"):
        base = {kk: vv for kk, vv in G.items() if kk != k}
        on = {"magnet_flat": 1, "magnet_pocket_clearance": 0.04, "wire_bore_margin": 0.042, "wire_omit": 1,
              "k_end_by_turns": 1}[k]
        assert _area_key(base) != _area_key({**base, k: on}), k
        dflt = {"wire_bore_margin": None}.get(k, 0)
        assert _area_key(base) == _area_key({**base, k: dflt}), k        # absent and its explicit default: one machine
    # a bool never aliases a number the reader reads otherwise: wire_bore_margin True = unset, 1.0 = 1 mm
    nm = {k: v for k, v in G.items() if k != "wire_bore_margin"}
    assert _area_key({**nm, "wire_bore_margin": True}) == _area_key(nm)
    assert _area_key({**nm, "wire_bore_margin": True}) != _area_key({**nm, "wire_bore_margin": 1.0})
    # an invalid mask does not raise (the builder then refuses the machine; the cache keeps it apart)
    assert _area_key({**G, "wire_omit": "garbage"}) != _area_key(G)


def test_absent_and_explicit_default_are_one_machine_in_areas():
    a = _fresh_areas(SHARP)
    b = _fresh_areas({**SHARP, "magnet_flat": 0, "magnet_pocket_clearance": 0.0, "wire_omit": 0, "k_end_by_turns": 0})
    assert a and a == b


def test_polar_cache_separates_a_flat_magnet():
    from motor_ai_sim import masses as M
    from motor_ai_sim.simulation.geometry_2d import params_from_config
    mats = {"rotor_core": "B15AHV950M", "magnet": "F45SH_120C", "shaft": "Aluminium_6061"}
    flat = {**SHARP, "magnet_flat": 1}

    def _fresh(geo):
        M._POLAR_CACHE.clear()
        return M.rotor_inertia_kg_m2(params_from_config(geo_override=geo), dict(geo), mats)["J_modelled"]
    want_sharp, want_flat = _fresh(SHARP), _fresh(flat)
    assert want_sharp != want_flat
    M._POLAR_CACHE.clear()
    M.rotor_inertia_kg_m2(params_from_config(geo_override=SHARP), dict(SHARP), mats)
    assert M.rotor_inertia_kg_m2(params_from_config(geo_override=flat), dict(flat), mats)["J_modelled"] == want_flat


def test_mass_values_unchanged_for_the_stored_dies():
    """compute_masses / cad_areas_m2 VALUES for the stored machines (an equality with the fresh build; the keys are
    in-memory only and may have changed shape)."""
    from motor_ai_sim import masses as M
    from motor_ai_sim.simulation.geometry_2d import params_from_config
    for _d, _c, geo in _stored_payloads():
        M._AREA_CACHE.clear()
        first = M.compute_masses(params_from_config(geo_override=geo), dict(geo))
        again = M.compute_masses(params_from_config(geo_override=geo), dict(geo))
        assert first["area_source"] == "CAD polygons" and first == again


# ======================================================================================================================
# duty stamps: the registry keys compared with absent = default
# ======================================================================================================================

def _stamp(geo):
    from motor_ai_sim.routes.presets import _geo_sig
    return {"name": "rated", "solved_on": {"_geoSig": _geo_sig(geo)}}


def test_duty_diff_reports_a_flat_magnet_the_stamp_predates():
    from motor_ai_sim.routes import family as F
    die = {"geometry": {**SHARP, "magnet_flat": 1}}
    rows = F.duty_geometry_diff(die, {}, _stamp(SHARP))
    assert [(r["key"], r["scope"], r["live"], r["duty"]) for r in rows] == [("magnet_flat", "die", 1.0, 0.0)]


def test_duty_diff_reports_a_bore_margin_set_since():
    from motor_ai_sim.routes import family as F
    rows = F.duty_geometry_diff({"geometry": {**SHARP, "wire_bore_margin": 0.042}}, {}, _stamp(SHARP))
    assert [(r["key"], r["live"], r["duty"]) for r in rows] == [("wire_bore_margin", 0.042, None)]
    # and through a configuration override of a configuration key
    rows = F.duty_geometry_diff({"geometry": dict(SHARP)}, {"geometry_overrides": {"k_end_by_turns": 1}}, _stamp(SHARP))
    assert [(r["key"], r["scope"]) for r in rows] == [("k_end_by_turns", "winding")]


@pytest.mark.parametrize("extra", [{"magnet_flat": 0}, {"magnet_pocket_clearance": 0.0}, {"sleeve_thickness": 0},
                                   {"wire_omit": 0}, {"k_end_by_turns": 0}])
def test_duty_diff_absent_equals_explicit_default(extra):
    from motor_ai_sim.routes import family as F
    assert F.duty_geometry_diff({"geometry": {**SHARP, **extra}}, {}, _stamp(SHARP)) == []
    assert F.duty_geometry_diff({"geometry": dict(SHARP)}, {}, _stamp({**SHARP, **extra})) == []


def test_duty_diff_unchanged_where_no_registry_key_differs():
    from motor_ai_sim.routes import family as F
    old = _old("motor_ai_sim.routes.family", "duty_geometry_diff")
    stamps = [_stamp(G), _stamp({**G, "magnet_height": 2.5}), _stamp({**G, "motor_length": 30}),
              _stamp({**G, "wire_width": 0.3, "stator_outer_notches": False}), {"geometry": {**G, "num_wires_per_slot": 3}}]
    for die_geo in (G, {**G, "stator_outer_notches": False}):
        for cfg in ({}, {"geometry_overrides": {"motor_length": 41}}):
            for duty in stamps:
                assert F.duty_geometry_diff({"geometry": die_geo}, cfg, duty) == old({"geometry": die_geo}, cfg, duty)
    for _d, c, geo in _stored_payloads():
        for duty in c.get("duties") or []:
            assert F.duty_geometry_diff(_d, c, duty) == old(_d, c, duty)


# ======================================================================================================================
# identity: every hash / stamp / key of today's machines equals the step-2 value
# ======================================================================================================================

def test_writer_prints_identical():
    from motor_ai_sim.routes import simulation as S
    old = _old("motor_ai_sim.routes.simulation", "_geometry_fingerprint_impl")
    sp = _spellings()
    n = 0
    for i, g in enumerate(sp):
        other = sp[(i + 1) % len(sp)]
        for snap in ((g, g), (other, g), (None, g), (g, None)):
            for ov in (None, dict(g), {k: g[k] for k in ("stator_diameter", "magnet_height") if k in g},
                       {"magnet_flat": 1}, {"wire_bore_margin": None}):
                for canonical in (True, False):
                    assert S._geometry_fingerprint_impl(copy.deepcopy(ov), canonical, copy.deepcopy(snap)) == \
                        old(copy.deepcopy(ov), canonical, copy.deepcopy(snap))
                    n += 1
    assert n > 1000


def test_config_prints_identical(live_geo):
    from motor_ai_sim.routes import simulation as S, optimization as O
    live_geo(G)
    assert S._config_physics_fingerprint(with_request_materials=False) == \
        _old("motor_ai_sim.routes.simulation", "_config_physics_fingerprint")(with_request_materials=False)
    assert O._config_fingerprint() == _old("motor_ai_sim.routes.optimization", "_config_fingerprint")()
    assert O._config_fingerprint(("magnet_height",)) == \
        _old("motor_ai_sim.routes.optimization", "_config_fingerprint")(("magnet_height",))


def test_v2_sheet_stamps_and_cache_keys_identical():
    from motor_ai_sim import die_sheet as DS
    from motor_ai_sim.cad import store as CS
    from motor_ai_sim.routes import presets as P, static3d as S3
    from motor_ai_sim.simulation import fem_solver_2d as FS
    from motor_ai_sim.simulation.geometry_2d import geometry_fingerprint_v2
    from motor_ai_sim import cadquery_geometry as CQ
    pairs = [(geometry_fingerprint_v2, _old("motor_ai_sim.simulation.geometry_2d", "geometry_fingerprint_v2")),
             (DS.sheet_of, _old("motor_ai_sim.die_sheet", "sheet_of")),
             (CS.geo_sig, _old("motor_ai_sim.cad.store", "geo_sig")),
             (P._geo_sig, _old("motor_ai_sim.routes.presets", "_geo_sig")),
             (FS._geo_fingerprint, _old("motor_ai_sim.simulation.fem_solver_2d", "_geo_fingerprint")),
             (FS._daxis_geo_fingerprint, _old("motor_ai_sim.simulation.fem_solver_2d", "_daxis_geo_fingerprint")),
             (lambda g: S3._machine_fingerprint(g, {"magnet": "N42"}),
              lambda g: _old("motor_ai_sim.routes.static3d", "_machine_fingerprint")(g, {"magnet": "N42"})),
             (lambda g: CQ.CadQueryMotor.get_parameter_hash(types.SimpleNamespace(parameters=g)),
              lambda g: _old("motor_ai_sim.cadquery_geometry", "get_parameter_hash")(types.SimpleNamespace(parameters=g))),
             (lambda g: CQ._poly_cache_key(g, 7.5), lambda g: _old("motor_ai_sim.cadquery_geometry", "_poly_cache_key")(g, 7.5))]
    for g in _spellings():
        for new, old in pairs:
            try:
                o = old(copy.deepcopy(g))
            except Exception as e:                                       # noqa: BLE001 - must fail the same way
                with pytest.raises(type(e)):
                    new(copy.deepcopy(g))
                continue
            assert new(copy.deepcopy(g)) == o
        assert geometry_fingerprint_v2(g, {"m": 1}, {"connection": "4S"}) == \
            _old("motor_ai_sim.simulation.geometry_2d", "geometry_fingerprint_v2")(g, {"m": 1}, {"connection": "4S"})


def test_cad_parameter_hash_of_the_built_machine_identical():
    from motor_ai_sim.cadquery_geometry import CadQueryMotor
    old = _old("motor_ai_sim.cadquery_geometry", "get_parameter_hash")
    for g in [G, SHARP] + [geo for _d, _c, geo in _stored_payloads()]:
        m = CadQueryMotor()
        m.set_parameters(dict(g))
        assert m.get_parameter_hash() == old(m)


def test_build_signatures_identical():
    from motor_ai_sim.routes import family as F
    old = _old("motor_ai_sim.routes.family", "_build_sig_of")
    n = 0
    for die, c, _geo in _stored_payloads():
        for ov in (c.get("geometry_overrides"), {}, None, {"magnet_flat": 0}, {"magnet_flat": "0"},
                   {"wire_bore_margin": None}, {"k_end_by_turns": True}, {"sleeve_thickness": "0.2"}):
            cfg = dict(c, geometry_overrides=ov)
            for mats in (c.get("materials") or {}, {}, {"magnet": "N42"}):
                assert F._build_sig_of(die, cfg, mats) == old(die, cfg, mats)
                n += 1
        for g in _spellings():
            assert F._build_sig_of({"geometry": g}, c, {}) == old({"geometry": g}, c, {})
    assert n >= 72


def test_render_hash_identical(live_geo):
    from motor_ai_sim.routes import simulation as S
    old = _old("motor_ai_sim.routes.simulation", "_current_geom_hash_and_params")
    sp = _spellings()
    for i, live in enumerate(sp[::3]):
        live_geo(live)
        for ov in (None, sp[i], {"magnet_flat": 1}, {"stator_outer_notches": False}, {"wire_bore_margin": 0.05},
                   {"wire_bore_margin": None}, {k: live[k] for k in ("stator_diameter",) if k in live}):
            geo = None if ov is None else json.dumps(ov)
            try:
                want = old(geo)
            except Exception as e:                                       # noqa: BLE001 - a 422 stays a 422
                with pytest.raises(type(e)):
                    S._current_geom_hash_and_params(geo)
                continue
            assert S._current_geom_hash_and_params(geo) == want


def test_eval_cache_key_identical():
    from motor_ai_sim.routes import optimization as O
    old = _old("motor_ai_sim.routes.optimization", "_eval_cache_key")
    args = dict(current_a=30.0, steps=48, coil_temp_c=120.0, n_periods=1.0, gamma_deg=0.0, mesh_size_mm=1.0,
                min_size_mm=0.5, n_sectors=1, pole_copy=None, torque_filter=False, cfg_fp="fp")
    for ov in ({}, {"magnet_height": 2.5}, {"magnet_flat": 1}, {"magnet_flat": True}, {"wire_bore_margin": "0.05"},
               {"stator_diameter": 12, "num_wires_per_slot": 3}, {"sleeve_thickness": 0}):
        for ex in ((), ("magnet_height",)):
            assert O._eval_cache_key(dict(ov), fp_excludes=ex, **args) == old(dict(ov), fp_excludes=ex, **args)


# ======================================================================================================================
# a canonicalised key (synthetic): off spellings hash like ABSENT everywhere, '0.5' like 0.5
# ======================================================================================================================

def _sites(live_geo):
    """Every hash site above as ``f(geometry or override) -> value``; ``kind`` 'whole' (the dict IS the machine) or
    'patch' (the dict is an override over the live machine G)."""
    from motor_ai_sim import die_sheet as DS, masses as M
    from motor_ai_sim.cad import store as CS
    from motor_ai_sim.cadquery_geometry import CadQueryMotor, _poly_cache_key
    from motor_ai_sim.routes import family as F, optimization as O, presets as P, simulation as S, static3d as S3
    from motor_ai_sim.simulation import fem_solver_2d as FS
    from motor_ai_sim.simulation.geometry_2d import geometry_fingerprint_v2
    live_geo(G)
    args = dict(current_a=30.0, steps=48, coil_temp_c=120.0, n_periods=1.0, gamma_deg=0.0, mesh_size_mm=1.0,
                min_size_mm=0.5, n_sectors=1, pole_copy=None, torque_filter=False, cfg_fp="fp")
    return {
        "legacy49": ("whole", lambda g: S._geometry_fingerprint_impl(None, False, (g, g))),
        "canonical": ("whole", lambda g: S._geometry_fingerprint_impl(None, True, (g, g))),
        "writer override": ("patch", lambda ov: S._geometry_fingerprint_impl(ov or None, False, (G, G))),
        "sheet": ("whole", DS.sheet_id),
        "v2": ("whole", geometry_fingerprint_v2),
        "build sig (die)": ("whole", lambda g: F._build_sig_of({"geometry": g}, {}, {})),
        "build sig (overrides)": ("patch", lambda ov: F._build_sig_of({"geometry": G}, {"geometry_overrides": ov}, {})),
        "cad parameter hash": ("whole", lambda g: CadQueryMotor.get_parameter_hash(types.SimpleNamespace(parameters=g))),
        "poly cache": ("whole", lambda g: _poly_cache_key(g, 0.0)),
        "render hash": ("patch", lambda ov: S._current_geom_hash_and_params(json.dumps(ov) if ov else None)[0]),
        "snapshot key": ("patch", lambda ov: S._geo_ov_for_key(ov)),
        "eval cache key": ("patch", lambda ov: O._eval_cache_key(dict(ov), **args)),
        "area key": ("whole", M._area_key),
        "warm seed print": ("whole", FS._geo_fingerprint),
        "d-axis print": ("whole", FS._daxis_geo_fingerprint),
        "static3d print": ("whole", lambda g: S3._machine_fingerprint(g, {})),
        "cad geo_sig": ("whole", CS.geo_sig),
        "_geoSig stamp": ("whole", P._geo_sig),
    }


#: ``geo=`` accepts only numbers (``parse_geo_override`` answers 422 on None / '' / a word): the request sites see these
NUMERIC_OFF = [0, "0", -1, 1e-6]
_REQUEST_SITES = ("render hash",)


def test_canonicalised_key_off_is_absent_on_is_one_value(zzz, live_geo):
    sites = _sites(live_geo)
    assert len(sites) == 18
    for name, (kind, f) in sites.items():
        absent = f(dict(G)) if kind == "whole" else f({})
        for off in (NUMERIC_OFF if name in _REQUEST_SITES else OFF_SPELLINGS):
            got = f({**G, ZZZ: off}) if kind == "whole" else f({ZZZ: off})
            assert got == absent, (name, off)
        on = [f({**G, ZZZ: v}) if kind == "whole" else f({ZZZ: v}) for v in (0.5, "0.5")]
        assert on[0] == on[1], name
        assert on[0] != absent, name


def test_canonicalised_key_explicit_off_over_an_on_machine_is_not_no_override(zzz, live_geo, monkeypatch):
    """An override that turns the key OFF over a machine that has it ON is a different machine from no override."""
    from motor_ai_sim.routes import family as F, optimization as O, simulation as S
    on_live = {**G, ZZZ: 0.5}
    live_geo(on_live)
    for off in OFF_SPELLINGS:
        assert S._geo_ov_for_key({ZZZ: off}) == ((ZZZ, None),)
        assert F._build_sig_of({"geometry": on_live}, {"geometry_overrides": {ZZZ: off}}, {}) != \
            F._build_sig_of({"geometry": on_live}, {}, {})
    for off in NUMERIC_OFF:
        h, pd = S._current_geom_hash_and_params(json.dumps({ZZZ: off}))
        assert ZZZ not in pd                                             # the render cache builds the machine it hashes
        assert h != S._current_geom_hash_and_params(None)[0]
        live_geo(G)
        assert h == S._current_geom_hash_and_params(None)[0]             # ... which is the machine without the key
        live_geo(on_live)
    # the eval cache: an off candidate over a live config with the key ON is not the empty candidate
    args = dict(current_a=30.0, steps=48, coil_temp_c=120.0, n_periods=1.0, gamma_deg=0.0, mesh_size_mm=1.0,
                min_size_mm=0.5, n_sectors=1, pole_copy=None, torque_filter=False, cfg_fp="fp")
    real = O.get_config
    monkeypatch.setattr(O, "get_config", lambda *a, **k: {**real(), "geometry": dict(on_live)})
    assert O._eval_cache_key({ZZZ: "0"}, **args) == O._eval_cache_key({ZZZ: None}, **args) != O._eval_cache_key({}, **args)
    assert O._eval_cache_key({ZZZ: "0.5"}, **args) == O._eval_cache_key({}, **args)    # no-op over the live value
    # ... but never for a key the config fingerprint was computed WITHOUT (a swept key: its value exists only in ``ov``)
    assert O._eval_cache_key({ZZZ: "0.5"}, fp_excludes=(ZZZ,), **args) != O._eval_cache_key({}, fp_excludes=(ZZZ,), **args)
    assert O._eval_cache_key({ZZZ: "0.5"}, fp_excludes=(ZZZ,), **args) == O._eval_cache_key({ZZZ: 0.5}, fp_excludes=(ZZZ,), **args)


def test_duty_diff_canonicalised_key(zzz):
    from motor_ai_sim.routes import family as F
    for off in (0, "0", None, ""):
        assert F.duty_geometry_diff({"geometry": {**SHARP, ZZZ: off}}, {}, _stamp(SHARP)) == []
    rows = F.duty_geometry_diff({"geometry": {**SHARP, ZZZ: 0.5}}, {}, _stamp(SHARP))
    assert [(r["key"], r["live"], r["duty"]) for r in rows] == [(ZZZ, 0.5, 0.0)]


# ======================================================================================================================
# the coupled solved-on stamp is taken of the machine the solver builds
# ======================================================================================================================

def test_coupled_solved_on_stamp_follows_the_solver_merge(monkeypatch, zzz):
    from motor_ai_sim.routes import coupled as C, family as F
    import motor_ai_sim.config as CFG
    got = []
    monkeypatch.setattr(F, "note_duty_solved_build", lambda g, src: got.append(g) or True)
    monkeypatch.setattr(CFG, "get_config", lambda *a, **k: {"geometry": {**G, "stator_outer_notches": False, ZZZ: 0.5}})
    whole = {k: v for k, v in G.items()}
    C._note_solved_build({"geo": json.dumps({**whole, ZZZ: "0"})})
    assert ZZZ not in got[-1]                                           # an explicit off turns it off
    assert "stator_outer_notches" not in got[-1]                        # a whole override silent on the notches: notched,
    from motor_ai_sim.simulation.geometry_2d import merge_geo_override  # as the solver's merge builds it
    assert MG.stator_outer_notches(merge_geo_override({**G, "stator_outer_notches": False}, whole))
    C._note_solved_build({"geo": json.dumps({"magnet_height": 2.5})})
    assert got[-1]["magnet_height"] == 2.5 and got[-1]["stator_outer_notches"] is False and got[-1][ZZZ] == 0.5


# ======================================================================================================================
# the step-2 functions, verbatim (code and comments; docstrings dropped)
# ======================================================================================================================

OLD_SRC = {
    ('motor_ai_sim.routes.simulation', '_current_geom_hash_and_params'): r'''
def _current_geom_hash_and_params(geo: Optional[str] = None):
    import hashlib, json
    ov = _parse_geo_override(geo)        # 422 on garbage — outside the catch-all
    try:
        from motor_ai_sim.services.geometry_service import get_current_geometry
        pd = get_current_geometry().to_dict()
        if ov:
            pd = {**pd, **ov}
        h = hashlib.md5(json.dumps(pd, sort_keys=True, default=str).encode()).hexdigest()[:12]
        return h, pd
    except Exception:
        return None, None
''',
    ('motor_ai_sim.routes.simulation', '_geo_ov_for_key'): r'''
def _geo_ov_for_key(geo_ov) -> object:
    if not geo_ov:
        return None
    try:
        try:
            from motor_ai_sim.services.geometry_service import (
                get_current_geometry as _gcg)
            _cfg_geo = dict(_gcg().to_dict() or {})
        except Exception:
            from motor_ai_sim.config import get_config as _gc
            _cfg_geo = dict((_gc().get("geometry", {})) or {})
        for _k, _v in geo_ov.items():
            if _k not in _cfg_geo:
                continue          # key the geometry model does not carry
            try:
                # Float round-trip noise: the frontend sends JSON doubles for
                # values the backend computed, so an exact compare fails on the
                # last bit of e.g. 8.899999999999999.
                if abs(float(_v) - float(_cfg_geo[_k])) > 1e-6:
                    return tuple(sorted(geo_ov.items()))
            except (TypeError, ValueError):
                if _v != _cfg_geo[_k]:
                    return tuple(sorted(geo_ov.items()))
        return None               # override == the live machine
    except Exception:
        return tuple(sorted(geo_ov.items()))
''',
    ('motor_ai_sim.routes.simulation', '_config_physics_fingerprint'): r'''
def _config_physics_fingerprint(*, with_request_materials: bool) -> str:
    try:
        import hashlib as _hl, json as _jl
        from motor_ai_sim.config import get_config as _gc
        from motor_ai_sim.material_context import get_request_materials as _grm
        _cfg = _gc() or {}
        _d = {"g": _cfg.get("geometry"), "w": _cfg.get("winding"),
              "m": _em_materials(_cfg.get("materials")), "mag": _cfg.get("magnet"),
              # Per-part accounting state: `excluded` changes the FIELD (the
              # part is solved as air), so two states of the same machine must
              # never share a cache entry.  `reference` changes only the
              # accounting, but it changes the summary, which is cached with
              # the solve — so it belongs in the same hash.
              "parts": _cfg.get("parts")}
        # The LIVE geometry object as well as the raw `geometry:` block.  They
        # are not the same thing: the YAML keeps whatever derived radii/pitches
        # were last written to it and only num_poles/num_slots/angle_* get
        # recomputed on save, so the block can sit internally inconsistent
        # (measured: stator_outer_radius 20 beside stator_diameter 30, while the
        # live object said 15) — and it is the LIVE object that every builder on
        # this path actually reads (`_current_geom_hash_and_params`,
        # `_geo_ov_for_key`, CadQueryMotor).  A key that fingerprints the raw
        # block alone is tracking a document, not the machine.
        try:
            from motor_ai_sim.services.geometry_service import (
                get_current_geometry as _gcg)
            _d["glive"] = _gcg().to_dict()
        except Exception:
            _d["glive"] = None
        if with_request_materials:
            # NORMALISED, not verbatim: an override that names exactly the
            # config's own materials and states is the same machine as no
            # override at all, and the two used to hash differently.  Measured
            # 2026-09-04: the field view's after-reload cache probe went out
            # before the page had its `mat=` ready, so it could never find the
            # picture the same page had solved with `mat=` nine minutes earlier.
            # `_mat_ov_for_key` keeps a genuinely different override distinct.
            _d["req_mat"] = _mat_ov_for_key(_grm())
        return _hl.md5(_jl.dumps(_d, sort_keys=True,
                                 default=str).encode()).hexdigest()[:16]
    except Exception:
        return "nofp"
''',
    ('motor_ai_sim.routes.simulation', '_geometry_fingerprint_impl'): r'''
def _geometry_fingerprint_impl(geo_override: Optional[dict] = None, canonical: bool = True,
                               snapshot: Optional[tuple] = None) -> str:
    try:
        import hashlib as _hl, json as _jl
        _GF = _geo_fp_module()
        _canon = _GF.canonical_geometry if canonical else (lambda g: g)
        _g, _glive = snapshot if snapshot is not None else _geometry_snapshot()
        _d = {"g": _canon(_g)}
        _d["glive"] = None if _glive is None else _canon(dict(_glive) if canonical else _glive)
        if geo_override:
            # Resolve the override into the machine it PRODUCES instead of
            # hashing the raw dict: a kernel run sends the on-screen machine
            # as an explicit `geo` payload, and the raw-dict hash gave the
            # SAME motor a different fingerprint than the no-override path —
            # so its Stage-A passport (keyed by the no-override print) was
            # never found (measured live: end3d null on every kernel run).
            # ov==live resolves to glive → identical hash to no-override,
            # keeping every already-issued fingerprint key valid; a genuine
            # candidate eval resolves to a different machine → different hash.
            try:
                from motor_ai_sim.simulation.geometry_2d import (
                    merge_geo_override as _mgo)
                if _d["glive"] is None:
                    raise ValueError("no live geometry to resolve against")
                _merged = _mgo(dict(_d["glive"]), dict(geo_override))
                _merged = _canon(_merged)
                # the OD-notch flag in its stored form (absent = on), as the
                # live object carries it: an explicit `true` is the same motor
                from motor_ai_sim.geometry.motor_geometry import (
                    canonical_outer_notches as _con)
                _con(_merged)
                # Dict equality, NOT serialized-text equality: the client
                # sends 13 where the live object holds 13.0 — Python calls
                # them equal, json.dumps does not, and the hash is of the
                # text (measured live: the same machine fingerprinted
                # aa4dd7… via override vs 147609… without).  When the
                # resolved machine IS the live one, hash the live dict
                # itself so the print is bit-identical to the no-override
                # path.
                if _merged != _d["glive"]:
                    _d["glive"] = _merged
            except Exception:
                _d["ov"] = dict(sorted(_canon(dict(geo_override)).items()))
        return _hl.md5(_jl.dumps(_d, sort_keys=True,
                                 default=str).encode()).hexdigest()[:16]
    except Exception:
        return "nofp"
''',
    ('motor_ai_sim.simulation.geometry_2d', 'geometry_fingerprint_v2'): r'''
def geometry_fingerprint_v2(geo, materials=None, winding=None) -> str:
    import hashlib as _hl
    import json as _jl
    payload = {"g": _fp2_clean(geo)}
    if materials:
        payload["m"] = _fp2_clean(materials)
    if winding:
        payload["w"] = _fp2_clean(winding)
    return _hl.md5(_jl.dumps(payload, sort_keys=True,
                             default=str).encode()).hexdigest()[:16]
''',
    ('motor_ai_sim.routes.family', '_build_sig_of'): r'''
def _build_sig_of(die_doc: dict, cfg_doc: dict, materials: dict) -> str:
    import hashlib
    import json as _json
    src = {
        "geo": die_doc.get("geometry") or {},
        "ov": cfg_doc.get("geometry_overrides") or {},
        "winding": cfg_doc.get("winding") or {},
        "materials": materials or {},
        # Per-part accounting states (included / reference / excluded).  A
        # frameless build that stops billing its shaft — or solves it as air —
        # is not the build its earlier duties were computed on: `excluded`
        # changes the FIELD and `reference` changes every N·m/kg, so a flip
        # must flag stored results as computed on an older build, exactly as
        # re-assigning the core steel does.  Absent (every part included) the
        # key is a missing dict, so pre-existing signatures are unchanged only
        # when the configuration carries no `parts:` block — which is every
        # configuration written before this feature.
        **({"parts": cfg_doc["parts"]} if cfg_doc.get("parts") else {}),
        # The configuration's own coil (bend radius / straight overhang, owner
        # 2026-11-02): it moves k_end, so R, copper loss and copper mass — a
        # result computed before the edit is on an older build.  Absent block =
        # the signature every configuration had before.
        **({"coil": cfg_doc["coil_overrides"]} if cfg_doc.get("coil_overrides") else {}),
    }
    return hashlib.sha1(
        _json.dumps(src, sort_keys=True, default=str).encode()).hexdigest()[:12]
''',
    ('motor_ai_sim.routes.family', 'duty_geometry_diff'): r'''
def duty_geometry_diff(die_doc: dict, cfg_doc: dict,
                       duty: Optional[dict]) -> List[Dict[str, Any]]:
    from motor_ai_sim.geometry.motor_geometry import is_compared_geometry_input
    saved = duty_saved_geometry(duty)
    if not saved:
        return []
    live = dict((die_doc or {}).get("geometry") or {})
    live.update({k: v for k, v in ((cfg_doc or {}).get("geometry_overrides") or {}).items()
                 if v is not None})
    die_keys = set((die_doc or {}).get("geometry") or {}) - set(FREE_GEO_KEYS)
    out: List[Dict[str, Any]] = []
    for k in sorted(set(saved) & set(live)):
        # slot/pole totals count as derived only when BOTH sides carry the
        # segment form (motor_geometry.count_is_derived)
        if not is_compared_geometry_input(k, saved, live):
            continue
        lv, sv = live.get(k), saved.get(k)
        if (not isinstance(lv, (int, float)) or isinstance(lv, bool)
                or not isinstance(sv, (int, float)) or isinstance(sv, bool)):
            continue
        if abs(float(lv) - float(sv)) <= 1e-6 * max(1.0, abs(float(lv))):
            continue
        if k in DIE_IDENTITY_KEYS:
            scope = "identity"
        elif k in WINDING_GEO_KEYS:
            scope = "winding"
        elif k == "motor_length":
            scope = "free"
        elif k in die_keys:
            scope = "die"
        else:
            continue
        out.append({"key": k, "scope": scope, "live": lv, "duty": sv})
    # The OD-notch FLAG (a bool, so the numeric loop above skips it).  Only a
    # stamp that SAYS something is compared: stamps carry it only when the
    # notches were off, and an older stamp's silence says nothing.
    from motor_ai_sim.geometry.motor_geometry import (STATOR_OUTER_NOTCHES,
                                                      stator_outer_notches)
    # A configuration key (FREE_GEO_KEYS): the configuration's own build, the
    # scope its other free keys but the stack length are reported under.
    if STATOR_OUTER_NOTCHES in saved:
        _sv, _lv = stator_outer_notches(saved), stator_outer_notches(live)
        if _sv != _lv:
            out.append({"key": STATOR_OUTER_NOTCHES, "scope": "winding",
                        "live": _lv, "duty": _sv})
    return out
''',
    ('motor_ai_sim.cadquery_geometry', 'get_parameter_hash'): r'''
def get_parameter_hash(self) -> str:
    param_str = json.dumps(self.parameters, sort_keys=True)
    return hashlib.sha256(param_str.encode()).hexdigest()[:16]
''',
    ('motor_ai_sim.cadquery_geometry', '_poly_cache_key'): r'''
def _poly_cache_key(parameters: Dict, rotor_angle_deg: float) -> str:
    blob = _json_poly.dumps(parameters, sort_keys=True, default=repr)
    h = _hashlib_poly.blake2b(blob.encode("utf-8"), digest_size=20)
    h.update(repr(float(rotor_angle_deg)).encode("ascii"))
    return h.hexdigest()
''',
    ('motor_ai_sim.simulation.fem_solver_2d', '_geo_fingerprint'): r'''
def _geo_fingerprint(geo: dict) -> str:
    try:
        import hashlib as _hl
        items = sorted((str(_k), float(_v)) for _k, _v in (geo or {}).items()
                       if isinstance(_v, (int, float, bool)))
        return _hl.sha1(";".join("%s=%.6g" % _it for _it in items)
                        .encode("utf-8")).hexdigest()[:16]
    except Exception:       # a diagnostic may never fail a run
        return ""
''',
    ('motor_ai_sim.simulation.fem_solver_2d', '_daxis_geo_fingerprint'): r'''
def _daxis_geo_fingerprint(geo) -> str:
    try:
        import hashlib as _hl, json as _jl
        # Only what can MOVE the d-axis.  θ* is a symmetry property of the
        # magnetic cross-section — poles, slots, magnet placement, tooth/yoke
        # shape.  The keys below are dimensions the field never sees in that
        # role: the stack length (2-D solve), the shaft wall (inside the yoke;
        # aluminium in every machine here), the carbon sleeve (μ = 1, sits in
        # the mechanical clearance — the magnetic gap is the iron-to-bore
        # distance), the liner thickness and the wire sizes (they place the
        # conductors inside the slot; the phase axis is the slot's).  Keying on
        # them re-calibrated the axis — 24 no-load frames — after the user
        # thickened the shaft wall ("why recalibrate it, when I only
        # increased the shaft thickness?", 2026-09-07).
        _g = {k: v for k, v in dict(geo or {}).items()
              if k not in _DAXIS_INERT_KEYS}
        return _hl.md5(_jl.dumps(_g, sort_keys=True,
                                 default=str).encode()).hexdigest()[:16]
    except Exception:
        return "nofp"
''',
    ('motor_ai_sim.routes.static3d', '_machine_fingerprint'): r'''
def _machine_fingerprint(geo: dict, materials: Dict[str, str]) -> str:
    payload = {"geo": dict(geo or {}), "mat": dict(sorted((materials or {}).items()))}
    # An EXCLUDED part is solved as air, so it is a different machine — it must
    # not share a fingerprint (nor a cached Stage-A k_flux) with the one that
    # still has the part.  Absent (every part included) the key is untouched,
    # so every already-issued fingerprint stays valid.
    try:
        from motor_ai_sim.part_states import resolve as _rs
        _ps = _rs()
        if _ps:
            payload["parts"] = dict(sorted(_ps.items()))
    except Exception:      # noqa: BLE001
        pass
    return hashlib.md5(
        json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()[:16]
''',
    ('motor_ai_sim.cad.store', 'geo_sig'): r'''
def geo_sig(geometry):
    return "|".join("%s:%s" % (k, _fmt_num(v)) for k, v in sorted((geometry or {}).items())
                    if isinstance(v, (int, float)) and not isinstance(v, bool))
''',
    ('motor_ai_sim.routes.presets', '_geo_sig'): r'''
def _geo_sig(geometry: dict) -> str:
    try:
        g = dict(geometry or {})
        items = {k: v for k, v in g.items()
                 if isinstance(v, (int, float)) and not isinstance(v, bool)}
        # The OD-notch FLAG is the one bool that is a different machine: it is
        # stamped as `stator_outer_notches:0` when OFF and not at all when on,
        # so every stamp of a notched machine is the string it always was.
        # Same rule in the browser (geoSig.ts).
        if g.get("stator_outer_notches") is False:
            items["stator_outer_notches"] = 0
        return "|".join(f"{k}:{_fmt_num(v)}" for k, v in sorted(items.items()))
    except Exception:
        return ""
''',
    ('motor_ai_sim.routes.optimization', '_eval_cache_key'): r'''
def _eval_cache_key(overrides: Dict[str, float], current_a: float, steps: int,
                    coil_temp_c: float, n_periods: float, gamma_deg: float,
                    mesh_size_mm: float, min_size_mm: float, n_sectors: int,
                    pole_copy, torque_filter: bool, cfg_fp: str,
                    gap_layers: Optional[float] = None, end_winding_factor: float = 0.0,
                    rotor_eddy: bool = False, hi_fidelity: bool = False,
                    structured_gap: bool = False, airgap_macro: bool = False,
                    iron_template: bool = True, geo_mesh: bool = True,
                    element_order: int = 2, demag: Optional[bool] = None,
                    pins: Optional[Dict[str, Any]] = None,
                    sampling_purpose: Literal["standard", "optimization", "cogging_quality"] =
                    "optimization",
                    fp_excludes: Tuple[str, ...] = ()) -> str:
    if sampling_purpose not in ("standard", "optimization", "cogging_quality"):
        raise ValueError("invalid sampling_purpose")
    payload = {
        # Key-format version.  Bumped when the MEANING of a component changes:
        # v2 = end_winding_factor is now honored by refine_proc (it used to be
        # zeroed, so every pre-v2 entry stored auto-k_end physics under whatever
        # ew the caller sent) and the fingerprint gained the mesh block.  The
        # bump orphans every pre-existing .scan_cache.jsonl entry at once —
        # cheaper than auditing which of them are poisoned.
        # v3 (2026-09-12): the SOLVER's default physics changed under an
        # unchanged config — a coil wound with k wires in hand is now solved as
        # the soldered-ends winding (kilowatts of copper on the Ø200), and a
        # delta machine's winding is driven at I_line/√3.  Every pre-v3 entry
        # for a multi-strand or delta machine carries the transposed / star
        # answer under a key that still matches its config, so the version is
        # the only honest way to retire them all.
        # v5 (2026-09-30): the reported torque is Coulomb virtual work by
        # default and a run whose Coulomb gap self-check fails is re-solved
        # with more gap layers per side — every v4 entry holds the hybrid
        # torque on the requested gap.
        # v6 (2026-09-30, owner): 1 gap layer per side by default and NO gap
        # refinement for optimization candidates — a v5 entry may hold a
        # candidate re-solved at more layers.
        # v7 (2026-10-30): ew = 0 (auto) is the BUILT COIL's k_end per
        # candidate (#507), not the semicircle — a v6 auto entry holds the
        # semicircle's end-turn copper, loss and mass.
        # v8 (2026-11-25, owner): the shaft-side convention
        # (motor_ai_sim.shaft_convention) - the core loss is a shaft load, the
        # sleeve loss is counted; a v7 entry holds the earlier efficiency,
        # power and torque per mass.  No conversion on read.
        "v": 8,
        "sampling_purpose": sampling_purpose,
        # Physics the CALLER pinned for the whole run (rpm / connection / demag
        # / eddy from a descent plan).  A pinned run solves the pinned values no
        # matter what the live config says, so the key must carry them — without
        # this, a mid-run Simulation-tab edit changed the fingerprint while the
        # solve kept the pinned physics, and the entry was stored as if computed
        # with the NEW settings.
        "pins": {k: pins[k] for k in sorted(pins)} if pins else None,
        # EFFECTIVE overrides only: an override equal to the live geometry's
        # own value changes nothing about the machine, so it must not change
        # the key either.  User 2026-09-06: "I added one more parameter (the
        # bridge thickness) — why didn't it show the previous measurements on the chart?" —
        # the new sweep named rotor_house_height at its base value on a third
        # of its points, and that extra name alone made every key miss the
        # previous sweep's entries for the same machines.
        # …but ONLY where the fingerprint itself carries the base value.  A
        # sweep's fingerprint EXCLUDES its swept keys (_config_fingerprint), so
        # a swept value equal to the base was in neither half of the key — two
        # scans of one machine at 17 and at 16 turns per slot, each on a config
        # whose base was its own count, shared every key and the second was
        # served the first's torque and voltage (server, 2026-10-30, M1-L220-R3:
        # six 1400 rpm points identical, 104.509 / 103.467 / 101.615 N·m and
        # 425.88 / 421.98 / 418.05 V at both 16 and 17 turns).
        "ov": {k: round(float(v), 6) for k, v in sorted(overrides.items())
               if k in fp_excludes or not _override_is_noop(k, v)},
        "I": round(float(current_a), 4), "steps": int(steps),
        "ct": round(float(coil_temp_c), 2), "np": round(float(n_periods), 5),
        "g": round(float(gamma_deg), 4), "ms": round(float(mesh_size_mm), 4),
        "mn": round(float(min_size_mm), 4), "ns": int(n_sectors),
        "pc": pole_copy, "tf": bool(torque_filter), "cfg": cfg_fp,
        "gl": round(_resolve_gap_layers(gap_layers)[0], 2), "ew": round(float(end_winding_factor), 3),
        "re": bool(rotor_eddy), "hf": bool(hi_fidelity),
        "sg": bool(structured_gap), "am": bool(airgap_macro), "it": bool(iron_template),
        "gm": bool(geo_mesh), "eo": int(element_order),
        # Demag de-rates Br, so a demag point and a full-strength point are
        # DIFFERENT physics and must not share a cache entry.  None means the
        # eval will fall back to the config, so the KEY has to resolve the same
        # way — otherwise a demag run is served full-strength cached points.
        "dm": bool(_effective_demag(demag)),
        # ── SEEDED vs COLD is deliberately NOT in this key ─────────────────
        # (user 2026-09-06, the "once per sweep" rule).  MEASURED on the
        # sandbox 30 mm 12s14p eddy+demag case at 60 A / 12 steps, a cold run
        # against one seeded from that run's own published state:
        #   T_avg   0.393847 -> 0.392254 N·m   (-0.40 %)
        #   Br kept   97.889 ->   97.829 %     (-0.06 pp)
        #   discarded frames 15 (12 pre-pass) -> 3 (0), 204 s -> 49 s
        # i.e. inside the 0.5 % the physics-regression suite calls "the same
        # answer", and in the physically right direction: the seeded point
        # continues a magnet the parent already ratcheted, which is what a
        # sweep IS.  Keying on it would also be self-defeating — the seed state
        # changes at every point, so no two evals would ever share a key and
        # the scan cache would stop existing.  What makes this honest instead
        # of hidden is that every stored result CARRIES `demag_seeded`,
        # `warm_seeded` and `demag_seed_from` (fem_solver_2d), so a cached
        # point says for itself whose state it continued.
    }
    # SLICED MAGNETS (2026-11-25): solved with sigma x factor in the field, no
    # longer full sigma + scaled watts, so an entry stored for a machine with
    # magnet_lamination > 0 before that change is other physics.  Only sliced
    # machines carry the tag; every other key is byte-identical.
    try:
        from motor_ai_sim.simulation.fem_solver_2d import (
            magnet_segmentation_cache_tag as _mseg_tag)
        _geo_eff = dict(get_config().get("geometry") or {})
        _geo_eff.update(overrides or {})
        _mseg = _mseg_tag(_geo_eff)
    except Exception:  # noqa: BLE001 — a key must never fail on a config hiccup
        _mseg = None
    if _mseg is not None:
        payload["mseg"] = _mseg
    _cr_run = _RUN_COIL_REL.get()
    if _cr_run is not None:                      # a run at another wire cell than the stored block never shares an entry with one at it
        payload["cr"] = round(float(_cr_run), 4)
    return hashlib.md5(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()
''',
    ('motor_ai_sim.routes.optimization', '_config_fingerprint'): r'''
def _config_fingerprint(exclude_geo_keys=()) -> str:
    try:
        cfg = get_config()
        # SEMANTIC, not raw.  The winding and simulation blocks used to be hashed
        # as they sit in the yaml, so ANY bookkeeping change — a new key written
        # by the panel, a value mirrored into a second block, a default made
        # explicit — re-fingerprinted the machine, the finished sweep on screen
        # was refused as "another motor's" and its points became cache misses
        # (user 2026-09-12: "my whole sweep disappeared somewhere", after
        # winding.star_delta appeared beside the simulation mirror).  What a
        # solve actually READS from these two blocks when the caller does not
        # pass it is a short list — the _effective_* resolvers in
        # routes/simulation.py are the authority — and only that list, resolved
        # to what the solve would use, is hashed.  Everything else in the blocks
        # (lastSolveCost, coupledAdopted, target kind, drive amplitudes the
        # sweep never uses, mirrors) is invisible here by construction.
        # ADD A KEY HERE when a new config field starts feeding the solve.
        from motor_ai_sim.routes.simulation import (
            _effective_rpm, _effective_winding, _effective_star_delta,
            _effective_bonding, _effective_daxis)
        _npar, _conn = _effective_winding(None, None)
        _dax = _effective_daxis(None)
        sim_res = {
            "rpm": round(float(_effective_rpm(None)), 3),
            "mode": str((cfg.get("simulation") or {}).get("mode") or "motor").strip().lower(),
            "daxis_deg": (None if _dax is None else round(float(_dax), 4)),
            "star_delta": _effective_star_delta(None),
            "strand_bonding": _effective_bonding(None) or "auto",
        }
        wind_res = {"connection": str(_conn or ""), "n_parallel": int(_npar or 1)}
        # SWEPT KEYS ARE NOT THE MACHINE.  A sweep over magnet_height sets
        # magnet_height on every point; the base value in the config is not
        # part of anything the sweep measured.  With it in the hash, "sweep
        # it, pick the best, type it in" re-fingerprinted the machine and
        # hid the very chart the value came from (user 2026-09-12 17:56).
        # The stamp, the machine-now check and the eval cache key all pass
        # the swept names here, so a point's key depends on ITS override
        # value and not on whatever base happens to be in the file.
        _geo_fp = dict(cfg.get("geometry") or {})
        for _k in (exclude_geo_keys or ()):
            _geo_fp.pop(str(_k), None)
        phys = {"geometry": _geo_fp, "winding": wind_res,
                "materials": cfg.get("materials"), "magnet": cfg.get("magnet"),
                "rotor": cfg.get("rotor"), "stator": cfg.get("stator"), "sim": sim_res,
                # refine_proc feeds mesh.outer_air_factor and mesh.component_mesh
                # into every solve — without this block a Mesh-tab edit (e.g. a
                # per-component size) left .scan_cache.jsonl valid and re-sweeps
                # served stale-mesh results instantly and silently.
                "mesh": cfg.get("mesh")}
        return hashlib.md5(json.dumps(phys, sort_keys=True, default=str).encode()).hexdigest()[:16]
    except Exception:  # noqa: BLE001
        return "nofp"
''',
    ('motor_ai_sim.masses', '_area_key'): r'''
def _area_key(geo: Dict[str, Any]) -> tuple:
    from motor_ai_sim.geometry.motor_geometry import stator_outer_notches
    out = []
    for k in _AREA_KEYS:
        if k == "stator_outer_notches":
            if stator_outer_notches(geo):
                continue
            out.append((k, False))
            continue
        out.append((k, _area_key_val(geo.get(k))))
    return tuple(out)
''',
    ('motor_ai_sim.die_sheet', 'sheet_of'): r'''
def sheet_of(geometry: Mapping[str, Any]) -> Dict[str, Any]:
    skip = _free_keys() | MOTOR_KEYS | DERIVED_KEYS | IGNORED_KEYS
    out = {k: _canon(v) for k, v in (geometry or {}).items() if k not in skip and v is not None}
    for k, d in DEFAULTS.items():
        if out.get(k) in (None, "", 0.0):
            out[k] = d
    return {k: v for k, v in out.items() if v is not None}
''',
}
