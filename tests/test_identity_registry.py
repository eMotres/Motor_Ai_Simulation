"""The registry of optional geometry keys and ``merge_machine`` (identity refactor, step 1: a library, no caller changed).

Pins: every registry reader reads exactly what the builder reads; ``merge_machine`` reproduces today's merge for every input
today's code handles; ``canonical_optional`` / ``identity_view`` are the identity for every pre-registry key.  Generic fixtures
and the stored public dies under ``config/dies`` only."""
import copy
import math
from pathlib import Path

import pytest
import yaml

from motor_ai_sim.geometry import motor_geometry as mg
from motor_ai_sim.geometry.motor_geometry import (
    OPTIONAL_KEYS, STATOR_OUTER_NOTCHES, WHOLE_LOAD_ABSENT_KEYS, WHOLE_MACHINE_KEYS, WHOLE_PRESET_ABSENT_KEYS, OptionalKey,
    canonical_optional, describes_whole_lamination, describes_whole_machine, identity_view, merge_machine,
    merge_outer_notches, merge_whole_load_absent, optional_value, registry_keys)

_ABSENT = object()

SPELLINGS = [_ABSENT, None, "", 0, 0.0, "0", " 1 ", 1, True, False, 0.04, "0.04", -1, "abc", "inf", float("inf"),
             float("nan"), 1e-12, 3, "3"]


def _geo(key, spelling):
    return {} if spelling is _ABSENT else {key: spelling}


def _outcome(fn, g):
    try:
        return ("ok", fn(g))
    except Exception:  # the builder refuses (wire_omit): the registry reader must refuse too
        return ("raises",)


def _builder_readers():
    from motor_ai_sim import cadquery_geometry as cq, winding
    return {
        "magnet_flat": cq._magnet_flat,
        "magnet_pocket_clearance": cq._pocket_clearance,
        "sleeve_thickness": cq._sleeve_thickness,
        "wire_bore_margin": winding.wire_bore_margin_mm,
        "wire_omit": winding._wire_omit_int,
        "k_end_by_turns": winding.k_end_by_turns,
        STATOR_OUTER_NOTCHES: mg.stator_outer_notches,
        # the block magnet: cadquery_geometry._magnet_rect reads these through the registry itself
        "magnet_width": lambda g: (cq._magnet_rect(g) or (0.0,))[0],
        "magnet_chamfer": mg._read_magnet_chamfer,
        "pocket_corner_r": mg._read_pocket_corner_r,
        "pocket_follows_chamfer": lambda g: 1.0 if cq._rect_pocket_follows(g) else 0.0,
        # the heel (2026-12-15): cadquery_geometry._magnet_heel reads both through the registry, gated on magnet_width
        "magnet_heel": mg._read_magnet_heel,
        "magnet_chamfer_bottom": mg._read_magnet_chamfer_bottom,
        # the rib-root fillet (2026-12-09): the 2-D builders read cadquery_geometry._rib_root_fillet_r
        "rotor_rib_root_fillet_r": cq._rib_root_fillet_r,
    }


@pytest.mark.parametrize("key", [e.name for e in OPTIONAL_KEYS])
def test_registry_reader_equals_builder_reader(key):
    builder = _builder_readers()[key]
    for s in SPELLINGS:
        g = _geo(key, s)
        assert _outcome(lambda x: optional_value(key, x), g) == _outcome(builder, g), (key, s)
    assert optional_value(key, {}) == mg._entry(key).absent
    assert optional_value(key, None) == mg._entry(key).absent


def test_registry_shape():
    names = registry_keys()
    assert len(names) == len(set(names))
    rect = {"magnet_width", "magnet_chamfer", "pocket_corner_r", "pocket_follows_chamfer", "magnet_heel", "magnet_chamfer_bottom",
            "rotor_rib_root_fillet_r"}   # the rib-root fillet (2026-12-09): also a new die key, off = absent
    assert set(names) == {"wire_bore_margin", "magnet_flat", "magnet_pocket_clearance", "sleeve_thickness", "wire_omit",
                          "k_end_by_turns", STATOR_OUTER_NOTCHES} | rect
    assert set(registry_keys("die")) == {"wire_bore_margin", "magnet_flat", "magnet_pocket_clearance", "sleeve_thickness"} | rect
    assert set(registry_keys("config")) == {"wire_omit", "k_end_by_turns"}
    assert registry_keys("flag") == (STATOR_OUTER_NOTCHES,)
    # every pre-registry key keeps its explicit spellings (stored identities include them)
    # (the block magnet's keys are new, 2026-12-14: no stored record carries them, so their off is stored as absent)
    assert {e.name for e in OPTIONAL_KEYS if e.canonicalise_off} == rect
    assert tuple(e.name for e in OPTIONAL_KEYS if e.reset_on_whole_load) == WHOLE_LOAD_ABSENT_KEYS
    assert {e.name for e in OPTIONAL_KEYS if e.reset_on_whole_preset} == set(WHOLE_PRESET_ABSENT_KEYS)
    with pytest.raises(KeyError):
        optional_value("tooth_width", {})


def test_registry_covers_every_known_optional_key():
    from motor_ai_sim.geo_fingerprint import POST_BASELINE_KEYS
    names = set(registry_keys())
    assert set(POST_BASELINE_KEYS) <= names
    assert STATOR_OUTER_NOTCHES in names
    try:
        from motor_ai_sim.routes.family import OPTIONAL_DIE_KEYS
    except ImportError:
        OPTIONAL_DIE_KEYS = ()
    assert set(OPTIONAL_DIE_KEYS) <= names


# --- describes_whole_machine -------------------------------------------------------------------------------------------

def _whole(**extra):
    g = {k: 1.0 for k in WHOLE_MACHINE_KEYS}
    g.update(num_seg=2, num_slots_per_segment=6, num_poles_per_segment=7, num_wires_per_slot=6)
    g.update(extra)
    return g


def test_describes_whole_machine_table():
    assert len(WHOLE_MACHINE_KEYS) == 18
    assert describes_whole_machine(_whole())
    assert describes_whole_machine(_whole(anything="x", magnet_flat=1))
    assert not describes_whole_machine(None) and not describes_whole_machine({})
    for k in WHOLE_MACHINE_KEYS:
        g = _whole()
        del g[k]
        assert not describes_whole_machine(g), k
        g[k] = None
        assert not describes_whole_machine(g), k
    six = {k: 1.0 for k in ("stator_diameter", "core_thickness", "slot_height", "tooth_width", "tooth2_width", "cut_width")}
    assert describes_whole_lamination(six) and not describes_whole_machine(six)


# --- merge_machine vs today's merge ------------------------------------------------------------------------------------

def _old_merge(base, patch):
    """Today's whole-load merge (routes/geometry.py PUT yaml block, the sandbox builders): plain update, then the notch and
    bore-margin rules with the six-field inference."""
    m = {**base, **patch}
    merge_outer_notches(m, patch)
    merge_whole_load_absent(m, patch)
    return m


def _stored_payloads():
    root = Path(__file__).resolve().parents[1] / "config" / "dies"
    from motor_ai_sim.geo_fingerprint import ABSENT_MEANS
    out = []
    for die in sorted(p for p in root.iterdir() if (p / "die.yaml").is_file()):
        d = yaml.safe_load((die / "die.yaml").read_text(encoding="utf-8")) or {}
        for cfg in sorted(die.glob("*.yaml")):
            if cfg.name == "die.yaml":
                continue
            c = yaml.safe_load(cfg.read_text(encoding="utf-8")) or {}
            geo = dict(d.get("geometry") or {})
            geo.update({k: v for k, v in (c.get("geometry_overrides") or {}).items() if v is not None})
            for k, v in ABSENT_MEANS.items():
                if geo.get(k) is None:
                    geo[k] = v
            out.append(geo)
    return out


_BASE_EXTRAS = [{}, {"wire_bore_margin": 0.05}, {STATOR_OUTER_NOTCHES: False}, {"magnet_flat": 1},
                {"wire_bore_margin": 0.0, STATOR_OUTER_NOTCHES: False, "magnet_flat": 1, "sleeve_thickness": 2.5}]


def test_merge_machine_equals_old_merge_on_stored_payloads():
    pays = _stored_payloads()
    assert len(pays) >= 3
    for i, pay in enumerate(pays):
        assert describes_whole_machine(pay)
        for j, other in enumerate(pays):
            for extra in _BASE_EXTRAS:
                base = {**other, **extra}
                b0, p0 = copy.deepcopy(base), copy.deepcopy(pay)
                got = merge_machine(base, pay, whole=None, keep_none=True)
                assert got == _old_merge(base, pay), (i, j, extra)
                assert base == b0 and pay == p0      # inputs not mutated
                assert identity_view(pay) == pay


def test_merge_machine_equals_old_merge_on_synthetic_dicts():
    patches = [
        _whole(),
        _whole(wire_bore_margin=0.02),
        _whole(wire_bore_margin=None),               # None present: old code keeps the key (it is "in" the override)
        _whole(**{STATOR_OUTER_NOTCHES: False}),
        _whole(**{STATOR_OUTER_NOTCHES: None, "magnet_flat": 0.0, "wire_omit": 3}),
        _whole(stray=None),
    ]
    for patch in patches:
        for extra in _BASE_EXTRAS:
            base = {**_whole(air_gap=0.5, other_key="b"), **extra}
            assert merge_machine(base, patch, keep_none=True) == _old_merge(base, patch), (patch, extra)


def test_partial_patch_inherits_every_optional_key():
    base = _whole(wire_bore_margin=0.05, magnet_flat=1, magnet_pocket_clearance=0.04, sleeve_thickness=2.5, wire_omit=3,
                  k_end_by_turns=1, **{STATOR_OUTER_NOTCHES: False})
    for patch in ({"tooth_width": 2.0}, {"tooth_width": 2.0, "air_gap": None}, {"magnet_height": 3.0, "num_seg": 4}):
        expect = {**base, **{k: v for k, v in patch.items() if v is not None}}
        assert merge_machine(base, patch) == expect
        assert merge_machine(base, patch, keep_none=True) == {**base, **patch}
    assert merge_machine(base, None) == base and merge_machine(base, {}) == base
    assert merge_machine(None, None) == {}


def test_six_field_delta_is_a_whole_lamination_unless_marked_partial():
    # F12 held (review of #1144): the legacy rule - six stator fields = a whole lamination - until a caller says whole=False
    base = _whole(wire_bore_margin=0.05, **{STATOR_OUTER_NOTCHES: False})
    six = {k: 2.0 for k in ("stator_diameter", "core_thickness", "slot_height", "tooth_width", "tooth2_width", "cut_width")}
    got = merge_machine(base, six)
    assert "wire_bore_margin" not in got and STATOR_OUTER_NOTCHES not in got
    marked = merge_machine(base, six, whole=False)
    assert marked["wire_bore_margin"] == 0.05 and marked[STATOR_OUTER_NOTCHES] is False


def test_whole_true_false_override_the_inference():
    base = _whole(wire_bore_margin=0.05, magnet_flat=1, **{STATOR_OUTER_NOTCHES: False})
    partial = {"tooth_width": 2.0}
    got = merge_machine(base, partial, whole=True)
    assert "wire_bore_margin" not in got and STATOR_OUTER_NOTCHES not in got
    assert got["magnet_flat"] == 1                  # not a whole-LOAD reset key
    full = _whole()
    got = merge_machine(base, full, whole=False)
    assert got["wire_bore_margin"] == 0.05 and got[STATOR_OUTER_NOTCHES] is False
    got = merge_machine(base, full)                 # inferred whole
    assert "wire_bore_margin" not in got and STATOR_OUTER_NOTCHES not in got
    # keep_none=False: a None in a whole patch is silence -> dropped; keep_none=True: it replaces
    assert "wire_bore_margin" not in merge_machine(base, _whole(wire_bore_margin=None))
    assert merge_machine(base, _whole(wire_bore_margin=None), keep_none=True)["wire_bore_margin"] is None
    # an explicit 0 is a legal margin, kept
    assert merge_machine(base, _whole(wire_bore_margin=0.0))["wire_bore_margin"] == 0.0


def test_force_on_the_existing_helpers_is_additive():
    base = {"wire_bore_margin": 0.05, STATOR_OUTER_NOTCHES: False}
    assert merge_outer_notches(dict(base), {"x": 1}) == base
    assert merge_outer_notches(dict(base), {"x": 1}, force=True) == {"wire_bore_margin": 0.05}
    assert merge_whole_load_absent(dict(base), {"x": 1}) == base
    assert merge_whole_load_absent(dict(base), {"x": 1}, force=True) == {STATOR_OUTER_NOTCHES: False}
    assert merge_outer_notches(dict(base), None, force=True) == base


# --- canonical form ----------------------------------------------------------------------------------------------------

def test_canonical_is_identity_for_every_existing_key_and_spelling():
    for e in OPTIONAL_KEYS:
        if e.canonicalise_off:
            continue                  # the block magnet's NEW keys: see test_new_keys_store_off_as_absent
        for s in SPELLINGS:
            if s is _ABSENT:
                continue
            g = {e.name: s, "tooth_width": 2.0}
            snap = dict(g)
            view = identity_view(g)
            assert g == snap and _same(view, snap), (e.name, s)
            assert canonical_optional(g) is g and _same(g, snap), (e.name, s)
    for pay in _stored_payloads():
        assert identity_view(pay) == pay
    assert identity_view(None) == {}


def test_new_keys_store_off_as_absent():
    for e in OPTIONAL_KEYS:
        if not e.canonicalise_off:
            continue
        for s in SPELLINGS:
            if s is _ABSENT:
                continue
            view = identity_view({e.name: s, "tooth_width": 2.0})
            if e.is_off({e.name: s}):
                assert view == {"tooth_width": 2.0}, (e.name, s)
            else:
                assert view == {e.name: e.read({e.name: s}), "tooth_width": 2.0}, (e.name, s)


def _same(a, b):
    # NaN != NaN: compare spellings by repr where needed
    return a.keys() == b.keys() and all(a[k] == b[k] or (repr(a[k]) == repr(b[k])) for k in a)


def _read_fillet(g):
    raw = (g or {}).get("test_fillet_r")
    if raw is None or raw == "" or isinstance(raw, bool):
        return 0.0
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return 0.0
    return v if (math.isfinite(v) and v > 1e-4) else 0.0


@pytest.fixture
def with_new_key(monkeypatch):
    entry = OptionalKey("test_fillet_r", "die", 0.0, _read_fillet, reset_on_whole_load=True, canonicalise_off=True)
    monkeypatch.setattr(mg, "OPTIONAL_KEYS", mg.OPTIONAL_KEYS + (entry,))
    return entry


def test_new_canonicalised_key_is_one_entry(with_new_key):
    assert "test_fillet_r" in registry_keys("die")
    for off in (None, "", 0, 0.0, "0", "off", -1, 1e-6, False, True, float("nan")):
        assert identity_view({"test_fillet_r": off, "a": 1}) == {"a": 1}, off
    assert identity_view({"test_fillet_r": "0.5"}) == {"test_fillet_r": 0.5}
    g = {"test_fillet_r": " 0.5 ", "magnet_flat": 0.0}
    assert canonical_optional(g) is g and g == {"test_fillet_r": 0.5, "magnet_flat": 0.0}
    # merge: explicit off (None included) turns it off; a partial edit inherits it; a whole machine silent on it drops it
    base = _whole(test_fillet_r=0.5)
    assert "test_fillet_r" not in merge_machine(base, {"test_fillet_r": None})
    assert "test_fillet_r" not in merge_machine(base, {"test_fillet_r": "0"})
    assert merge_machine(base, {"tooth_width": 2.0})["test_fillet_r"] == 0.5
    assert "test_fillet_r" not in merge_machine(base, _whole())
    assert merge_machine(base, _whole(test_fillet_r="0.7"))["test_fillet_r"] == 0.7
    assert merge_machine(base, _whole(), whole=False)["test_fillet_r"] == 0.5
    # the existing keys are still untouched by the canonical form
    assert identity_view({"magnet_flat": 0.0, "wire_bore_margin": "", STATOR_OUTER_NOTCHES: True}) == {
        "magnet_flat": 0.0, "wire_bore_margin": "", STATOR_OUTER_NOTCHES: True}
