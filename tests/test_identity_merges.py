"""Identity refactor step 2: every merge of one geometry dict over another decides "which optional keys survive" through ONE
function, ``geometry.motor_geometry.merge_machine`` (2026-12-09).

Pinned here, each through the real function or route the user hits:
* F12 - a partial delta that carries the six stator fields but not all 18 builder inputs (a sweep / optimiser candidate, a
  ``geo=`` override, the refine preliminary, a partial PUT) INHERITS the live wire_bore_margin and the other non-notch
  optional keys; the notch flag keeps its six-field rule.
* F9  - a whole-machine load (``PUT /api/geometry/load``, explicit ``whole=True``) drops the previous machine's values.
* F13 - the PUT validator judges the RESOLVED machine (what will be written), not ``{**live, **submitted}``.
* F15 - an explicit null of a registry key whose canonical off is ABSENT turns it off (no such key today: a synthetic entry).
* the old behaviour is kept byte for byte where it was right (verbatim copies of the step-1 code below).
Generic fixtures and the three public stored dies under config/dies only."""
import copy
import dataclasses
import math
import os
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from motor_ai_sim.api import app
from motor_ai_sim.geometry import motor_geometry as MG

REPO = Path(__file__).resolve().parents[1]
SIX = ("stator_diameter", "core_thickness", "slot_height", "tooth_width", "tooth2_width", "cut_width")
LIVE_EXTRA = {"wire_bore_margin": 0.05, "magnet_flat": 1, "stator_outer_notches": False}


def _cfg() -> Path:
    return Path(os.environ["MOTOR_AI_SIM_CONFIG"])


def _reset_live():
    from motor_ai_sim.config import clear_config_cache
    from motor_ai_sim.services import geometry_service as GS
    clear_config_cache()
    GS._geom_set(None)


@pytest.fixture()
def live():
    """The sandbox config with optional keys set; the live object is that block (as after a restart)."""
    p = _cfg()
    before = p.read_text(encoding="utf-8")

    def _set(extra):
        c = yaml.safe_load(before)
        c["geometry"].update(extra)
        p.write_text(yaml.safe_dump(c, sort_keys=False), encoding="utf-8")
        _reset_live()
        return {k: v for k, v in c["geometry"].items()}
    yield _set
    p.write_text(before, encoding="utf-8")
    _reset_live()


def _numeric(g):
    return {k: v for k, v in g.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}


def _disk_geo():
    return yaml.safe_load(_cfg().read_text(encoding="utf-8"))["geometry"]


def _six_delta(g):
    return {k: g[k] for k in SIX}


def _with_entry(monkeypatch, name, **changes):
    new = tuple(dataclasses.replace(e, **changes) if e.name == name else e for e in MG.OPTIONAL_KEYS)
    monkeypatch.setattr(MG, "OPTIONAL_KEYS", new)


# --- verbatim copies of the step-1 code (refactor/identity-1-registry), for the equality pins -----------------------------

def _old_merge_geo_override(base, override):
    from motor_ai_sim.geometry.motor_geometry import derived_geometry, merge_outer_notches
    base = base or {}
    g = dict(base)
    if override:
        g.update({k: v for k, v in override.items()})
        merge_outer_notches(g, override)

    def _seg_product(d, per_key):
        s = d.get("num_seg")
        k = d.get(per_key)
        if s and k:
            return int(round(float(s) * float(k)))
        return None

    P = _seg_product(base, "num_poles_per_segment") or base.get("num_poles")
    S = _seg_product(base, "num_slots_per_segment") or base.get("num_slots")
    if override:
        P = (override.get("num_poles") or _seg_product(override, "num_poles_per_segment") or P)
        S = (override.get("num_slots") or _seg_product(override, "num_slots_per_segment") or S)
    if P:
        g["num_poles"] = int(round(P))
    if S:
        g["num_slots"] = int(round(S))
    for k, v in derived_geometry(g).items():
        if k in g:
            g[k] = v
    return g


def _old_builder_optional(config_params, api_params):
    """The optional-key part of the step-1 ``CadQueryMotor._map_api_to_cadquery``."""
    from motor_ai_sim.geometry.motor_geometry import describes_whole_lamination, merge_outer_notches
    mapped = config_params.copy()
    for key, value in api_params.items():
        if value is not None:
            mapped[key] = value
    merge_outer_notches(mapped, api_params)
    if describes_whole_lamination(api_params):
        for _k in ('wire_bore_margin', 'wire_omit', 'k_end_by_turns', 'magnet_flat', 'magnet_pocket_clearance'):
            if api_params.get(_k) is None:
                mapped.pop(_k, None)
    return mapped


def _old_optional_die_value(key, geo):
    """``routes.family.optional_die_value`` as merged in #1137 (a second reader next to the registry)."""
    g = dict(geo or {})
    if key == "wire_bore_margin":
        from motor_ai_sim.winding import wire_bore_margin_mm
        return wire_bore_margin_mm(g)
    from motor_ai_sim import cadquery_geometry as _cq
    if key == "magnet_flat":
        return 1.0 if _cq._magnet_flat(g) else 0.0
    if key == "magnet_pocket_clearance":
        return float(_cq._pocket_clearance(g))
    if key == "sleeve_thickness":
        return float(_cq._sleeve_thickness(g))
    raise KeyError(key)


def _public_payloads():
    """The three public stored machines as ``routes.family.payload`` builds them (die + non-null overrides + ABSENT_MEANS)."""
    from motor_ai_sim.geo_fingerprint import ABSENT_MEANS
    out = []
    for ddir in sorted((REPO / "config" / "dies").iterdir()):
        die = yaml.safe_load((ddir / "die.yaml").read_text(encoding="utf-8")) or {}
        for cf in sorted(ddir.glob("*.yaml")):
            if cf.name == "die.yaml":
                continue
            c = yaml.safe_load(cf.read_text(encoding="utf-8")) or {}
            geo = dict(die.get("geometry") or {})
            geo.update({k: v for k, v in (c.get("geometry_overrides") or {}).items() if v is not None})
            for k, v in ABSENT_MEANS.items():
                if geo.get(k) is None:
                    geo[k] = v
            out.append(geo)
    assert len(out) == 3
    return out


def _bases(cfg_geo):
    return [{}, dict(cfg_geo), {**cfg_geo, "wire_bore_margin": 0.05}, {**cfg_geo, "stator_outer_notches": False},
            {**cfg_geo, "magnet_flat": 1}, {**cfg_geo, "magnet_pocket_clearance": 0.3},
            {**cfg_geo, "wire_bore_margin": 0.05, "stator_outer_notches": False, "magnet_flat": 1, "magnet_pocket_clearance": 0.3}]


# --- F12: a six-field partial delta inherits the margin ----------------------------------------------------------------------

def test_f12_merge_geo_override_six_field_delta_inherits(live):
    from motor_ai_sim.simulation.geometry_2d import merge_geo_override
    base = live(LIVE_EXTRA)
    got = merge_geo_override(base, _six_delta(base))
    assert got["wire_bore_margin"] == 0.05 and got["magnet_flat"] == 1
    assert "stator_outer_notches" not in got                                     # the notch keeps its six-field rule
    got = merge_geo_override(base, _six_delta(base), whole=False)                # a caller that KNOWS it is a candidate
    assert got["stator_outer_notches"] is False and got["wire_bore_margin"] == 0.05


def test_f12_builder_fed_the_raw_override_is_held_at_the_legacy_rule(live):
    """F12 is HELD (review of #1144): ``CadQueryMotor.set_parameters(<raw six-field override>)`` keeps the rule it always had - a patch that states the
    whole lamination is a whole machine and the previous machine's optional keys do not survive onto it - until the callers that know they edit
    PARTIALLY say so (``whole=False``).  The merged route (merge_geo_override first) keeps inheriting, as before."""
    from motor_ai_sim.cadquery_geometry import CadQueryMotor
    from motor_ai_sim.simulation.geometry_2d import merge_geo_override
    base = live(LIVE_EXTRA)
    delta = _six_delta(base)
    raw = CadQueryMotor()
    raw.set_parameters(delta)
    merged = CadQueryMotor()
    merged.set_parameters(merge_geo_override(base, delta))
    for k in ("wire_bore_margin", "magnet_flat"):
        assert not raw.parameters.get(k), k
        assert merged.parameters.get(k) == LIVE_EXTRA[k], k
    assert "stator_outer_notches" not in raw.parameters                          # six-field notch rule, unchanged


def test_f12_refine_preliminary_inherits(live, monkeypatch):
    from motor_ai_sim import geometry_validation as GV
    from motor_ai_sim.optimization import refine_proc as RP
    base = live(LIVE_EXTRA)
    seen = {}

    class _Stop(Exception):
        pass

    def _capture(geo, *a, **k):
        seen.update(geo)
        raise _Stop()
    monkeypatch.setattr(GV, "validate_geometry", _capture)
    with pytest.raises(_Stop):
        RP.run_one(_six_delta(base), current_a=10.0, steps=6, coil_temp_c=20.0)
    assert seen["wire_bore_margin"] == 0.05 and seen["magnet_flat"] == 1
    from motor_ai_sim.config import get_config
    from motor_ai_sim.simulation.geometry_2d import merge_geo_override
    assert seen == merge_geo_override(dict(get_config()["geometry"]), _six_delta(base))     # the machine the solver merges


def test_f12_update_current_geometry_six_field_partial_is_held_unless_marked_partial(live):
    from motor_ai_sim.services.geometry_service import get_current_geometry, update_current_geometry
    base = live(LIVE_EXTRA)
    get_current_geometry()
    legacy = update_current_geometry(**_six_delta(base)).to_dict()                # unmarked: the rule it always had (review of #1144)
    assert not legacy.get("wire_bore_margin") and legacy.get("magnet_flat") == 1          # the load reset keys are the ones it always reset (the margin)
    live(LIVE_EXTRA)
    get_current_geometry()
    marked = update_current_geometry(_whole=False, **_six_delta(base)).to_dict()  # a caller that KNOWS it edits partially
    assert marked.get("wire_bore_margin") == 0.05 and marked.get("magnet_flat") == 1


def test_f12_put_six_field_partial_is_held_at_the_legacy_rule_on_disk(live):
    base = live(LIVE_EXTRA)
    r = TestClient(app).put("/api/geometry", json=_six_delta(base))
    assert r.status_code == 200, r.text
    g = _disk_geo()
    assert not g.get("wire_bore_margin") and g.get("magnet_flat") == 1             # as on the base: a plain PUT of the six stator fields resets the margin
    assert "stator_outer_notches" not in g                                        # six-field notch rule, unchanged


def test_a_catalogue_load_without_a_winding_connection_does_not_inherit_the_previous_motors_keys(live):
    """review of #1144 (P1): the web's catalogue branch sends a plain PUT /api/geometry when the stored machine has no winding connection; a stored
    machine states the lamination and most - not always all 18 - builder inputs.  It must not inherit the previous motor's wire_bore_margin."""
    base = live(LIVE_EXTRA)
    body = {k: v for k, v in _numeric(base).items() if k not in ("wire_bore_margin", "magnet_flat")}
    dropped = [k for k in MG.WHOLE_MACHINE_KEYS if k not in MG._WHOLE_LAMINATION_KEYS and k in body][:3]
    assert len(dropped) == 3
    for k in dropped:
        body.pop(k)
    assert not MG.describes_whole_machine(body) and MG.describes_whole_lamination(body)           # 15 of the 18
    r = TestClient(app).put("/api/geometry", json=body)
    assert r.status_code == 200, r.text
    g = _disk_geo()
    assert not g.get("wire_bore_margin")


# --- F9: a whole load drops the previous machine's values ------------------------------------------------------------------

def _load_body(cfg_geo, drop=(), extra=None):
    g = {k: v for k, v in _numeric(cfg_geo).items() if k not in ("wire_bore_margin", "magnet_flat") and k not in drop}
    g.update(extra or {})
    conn = (yaml.safe_load(_cfg().read_text(encoding="utf-8")).get("winding") or {}).get("connection")
    return {"geometry": g, "winding": {"connection": conn} if conn else {}}


def test_f9_load_drops_the_previous_margin_and_notch(live):
    base = live(LIVE_EXTRA)
    client = TestClient(app)
    r = client.put("/api/geometry/load", json=_load_body(base, extra={"magnet_flat": 0}))      # /payload fills magnet_flat
    assert r.status_code == 200, r.text
    g = _disk_geo()
    assert "wire_bore_margin" not in g and "stator_outer_notches" not in g and g["magnet_flat"] == 0
    lv = client.get("/api/geometry").json()
    assert not lv.get("wire_bore_margin") and lv.get("stator_outer_notches", True) is not False and not lv.get("magnet_flat")


def test_f9_explicit_whole_load_does_not_need_the_completeness_guess(live):
    """a stored machine that does not restate every input (here cut_width) is still a whole load"""
    base = live(LIVE_EXTRA)
    r = TestClient(app).put("/api/geometry/load", json=_load_body(base, drop=("cut_width",), extra={"magnet_flat": 0}))
    assert r.status_code == 200, r.text
    g = _disk_geo()
    assert "wire_bore_margin" not in g and "stator_outer_notches" not in g


# --- F13: the validator judges the resolved machine --------------------------------------------------------------------------

def test_f13_load_is_validated_as_the_machine_that_is_written(live, monkeypatch):
    """A sleeve has to fit the air gap (a DERIVED rule).  With a registry that resets sleeve_thickness on a whole load, a whole
    machine with a narrow gap that is silent on the sleeve IS an unsleeved machine and must be accepted; the old validator
    merged the live sleeve in and refused it."""
    _with_entry(monkeypatch, "sleeve_thickness", reset_on_whole_load=True)
    base = live({"sleeve_thickness": 0.4, "air_gap": 0.65})
    r = TestClient(app).put("/api/geometry/load", json=_load_body(base, drop=("sleeve_thickness",), extra={"air_gap": 0.45}))
    assert r.status_code == 200, r.text
    g = _disk_geo()
    assert not g.get("sleeve_thickness") and g["air_gap"] == 0.45


def test_f13_partial_edit_is_still_validated_against_the_live_key(live, monkeypatch):
    _with_entry(monkeypatch, "sleeve_thickness", reset_on_whole_load=True)
    live({"sleeve_thickness": 0.4, "air_gap": 0.65})
    before = _cfg().read_text(encoding="utf-8")
    r = TestClient(app).put("/api/geometry", json={"air_gap": 0.45})
    assert r.status_code == 422, r.text
    assert _cfg().read_text(encoding="utf-8") == before


# --- F15: explicit null of a canonicalised key -------------------------------------------------------------------------------

def test_f15_merge_machine_and_put_turn_a_canonical_key_off(live, monkeypatch):
    _with_entry(monkeypatch, "magnet_pocket_clearance", canonicalise_off=True)
    base = live({"magnet_pocket_clearance": 0.3})
    assert "magnet_pocket_clearance" not in MG.merge_machine(base, {"magnet_pocket_clearance": None})
    assert MG.merge_machine(base, {"tooth_width": base["tooth_width"]})["magnet_pocket_clearance"] == 0.3
    client = TestClient(app)
    r = client.put("/api/geometry", json={"magnet_pocket_clearance": None})
    assert r.status_code == 200, r.text
    assert "magnet_pocket_clearance" not in _disk_geo()
    assert not client.get("/api/geometry").json().get("magnet_pocket_clearance")


def test_f15_existing_keys_keep_none_says_nothing(live):
    live({"magnet_pocket_clearance": 0.3})
    assert TestClient(app).put("/api/geometry", json={"magnet_pocket_clearance": None}).status_code == 200
    assert _disk_geo()["magnet_pocket_clearance"] == 0.3


# --- real partial / whole payloads of each inferring caller --------------------------------------------------------------------

@pytest.mark.parametrize("payload_index", [0, 1, 2])
def test_callers_inherit_partial_and_reset_whole(payload_index):
    """DESIGN.md 1.1 "Should": a stored machine (die + overrides, a payload) resets, a candidate inherits."""
    from motor_ai_sim.simulation.geometry_2d import merge_geo_override
    pay = _public_payloads()[payload_index]
    live_geo = {**pay, "tooth_width": pay["tooth_width"] * 1.01, **LIVE_EXTRA, "magnet_pocket_clearance": 0.3}
    assert MG.describes_whole_machine(pay)
    # sweep / optimiser candidates
    for cand in (_six_delta(pay), {**_six_delta(pay), "wire_height": pay["wire_height"]}, {"tooth_width": pay["tooth_width"], "air_gap": pay["air_gap"]}):
        for g in (merge_geo_override(live_geo, cand), MG.merge_machine(live_geo, cand, whole=False), MG.merge_machine(live_geo, cand, whole=False, reset="builder")):
            assert g["wire_bore_margin"] == 0.05 and g["magnet_flat"] == 1 and g["magnet_pocket_clearance"] == 0.3, cand
    # the unmarked merge keeps the legacy rule: a patch with the six stator fields is a whole lamination (F12 held, review of #1144)
    assert not MG.merge_machine(live_geo, _six_delta(pay)).get("wire_bore_margin")
    g = MG.merge_machine(live_geo, {"tooth_width": pay["tooth_width"], "air_gap": pay["air_gap"]})
    assert g["wire_bore_margin"] == 0.05 and g["magnet_flat"] == 1 and g["magnet_pocket_clearance"] == 0.3
    # the stored machine (die + overrides + ABSENT_MEANS fill) as a whole: callers that KNOW it
    g = merge_geo_override(live_geo, pay, whole=True)
    assert "wire_bore_margin" not in g and "stator_outer_notches" not in g and g["magnet_flat"] == pay["magnet_flat"]
    g = MG.merge_machine(live_geo, pay)                                            # /load, update_current_geometry: inferred whole
    assert "wire_bore_margin" not in g and "stator_outer_notches" not in g
    g = MG.merge_machine(live_geo, {k: v for k, v in pay.items() if k not in ("magnet_flat", "magnet_pocket_clearance")}, reset="builder")
    assert not {"wire_bore_margin", "magnet_flat", "magnet_pocket_clearance"} & set(g)
    # the geo= channel keeps what it always did for an inferred whole override (the margin rides along; the notch resets)
    g = merge_geo_override(live_geo, pay)
    assert g["wire_bore_margin"] == 0.05 and "stator_outer_notches" not in g


def test_whole_preset_resets_the_preset_keys_partial_preset_inherits():
    import json
    seeds = json.loads((REPO / "config" / "motor_presets.json").read_text(encoding="utf-8"))
    pgeo = copy.deepcopy(next(iter(seeds.values()))["geometry"])
    for k in ("wire_bore_margin", "magnet_flat", "magnet_pocket_clearance", "wire_omit", "k_end_by_turns", "stator_outer_notches"):
        pgeo.pop(k, None)
    live_geo = {**pgeo, **LIVE_EXTRA, "magnet_pocket_clearance": 0.3, "wire_omit": 2, "k_end_by_turns": 1}
    g = MG.merge_machine(live_geo, pgeo, whole=MG.describes_whole_lamination(pgeo), keep_none=True, reset="preset")
    assert not {"wire_bore_margin", "magnet_flat", "magnet_pocket_clearance", "wire_omit", "k_end_by_turns", "stator_outer_notches"} & set(g)
    part = {"tooth_width": pgeo["tooth_width"]}
    g = MG.merge_machine(live_geo, part, whole=MG.describes_whole_lamination(part), keep_none=True, reset="preset")
    assert g["magnet_flat"] == 1 and g["wire_omit"] == 2 and g["stator_outer_notches"] is False


# --- equality with the old behaviour -------------------------------------------------------------------------------------------

def _inputs(pay):
    six = _six_delta(pay)
    return {"whole": pay, "whole+none": {**pay, "magnet_flat": None}, "six": six, "six+knobs": {**six, "wire_height": pay["wire_height"]},
            "knobs": {"tooth_width": pay["tooth_width"]}, "minus_knobs": {k: v for k, v in pay.items() if k not in ("air_gap", "motor_length")},
            "empty": {}, "none": None}


def test_merge_geo_override_default_is_byte_identical_to_step1():
    import json
    cfg_geo = _numeric(yaml.safe_load(_cfg().read_text(encoding="utf-8"))["geometry"])
    from motor_ai_sim.simulation.geometry_2d import merge_geo_override
    n = 0
    for pay in _public_payloads():
        for base in _bases(cfg_geo) + [dict(p) for p in _public_payloads()]:
            for name, ov in _inputs(pay).items():
                new, old = merge_geo_override(copy.deepcopy(base), copy.deepcopy(ov)), _old_merge_geo_override(copy.deepcopy(base), copy.deepcopy(ov))
                assert json.dumps(new, sort_keys=True, default=str) == json.dumps(old, sort_keys=True, default=str), name
                n += 1
    assert n == 3 * 10 * 8


def test_builder_optional_rule_identical_for_whole_inputs_and_inherits_for_six_field_partials():
    cfg_geo = _numeric(yaml.safe_load(_cfg().read_text(encoding="utf-8"))["geometry"])
    for pay in _public_payloads():
        for base in _bases(cfg_geo):
            for name, api in _inputs(pay).items():
                api = api or {}
                new = MG.merge_machine(base, api, keep_none=False, reset="builder")
                old = _old_builder_optional(base, api)
                if name in ("six", "six+knobs", "minus_knobs"):
                    # F12: six stator fields without all 18 inputs - the only difference allowed is that the base's
                    # builder keys are INHERITED (never a different value, never the notch)
                    assert {k: v for k, v in new.items() if k not in old} == {k: base[k] for k in new if k not in old}
                    assert set(old) <= set(new) and all(new[k] == old[k] for k in old)
                    assert set(new) - set(old) <= set(MG.reset_keys("builder"))
                else:
                    assert new == old, name


# --- one reader for the four optional die keys --------------------------------------------------------------------------------

SPELLINGS = [None, "", 0, 0.0, "0", " 1 ", 1, True, False, 0.04, "0.04", -1, "abc", "inf", float("inf"), float("nan"), 1e-12]


def _same(a, b):
    if a is None or b is None:
        return a is b
    return (math.isnan(a) and math.isnan(b)) or a == b


@pytest.mark.parametrize("key", ["magnet_flat", "magnet_pocket_clearance", "sleeve_thickness", "wire_bore_margin"])
def test_optional_die_value_is_the_registry_reader(key):
    from motor_ai_sim.routes import family as fam
    assert fam.OPTIONAL_DIE_KEYS == ("magnet_flat", "magnet_pocket_clearance", "sleeve_thickness", "wire_bore_margin",
                                     "magnet_width", "magnet_chamfer", "pocket_corner_r", "pocket_follows_chamfer",
                                     "magnet_heel", "magnet_chamfer_bottom", "rotor_rib_root_fillet_r")
    assert fam.OPTIONAL_DIE_KEYS == MG.registry_keys("die")
    cases = [{}] + [{key: v} for v in SPELLINGS]
    for g in cases:
        old, new = _old_optional_die_value(key, g), fam.optional_die_value(key, g)
        assert _same(old, new), (key, g, old, new)
    with pytest.raises(KeyError):
        fam.optional_die_value("tooth_width", {})


def test_merge_machine_reset_modes_come_from_the_registry():
    rect = ("magnet_width", "magnet_chamfer", "pocket_corner_r", "pocket_follows_chamfer",
            "magnet_heel", "magnet_chamfer_bottom",
            "rotor_rib_root_fillet_r")      # the block magnet (2026-12-14) and the rib-root fillet: never filled, so every whole patch resets it
    assert MG.reset_keys("load") == MG.WHOLE_LOAD_ABSENT_KEYS == ("wire_bore_margin",) + rect
    assert set(MG.reset_keys("preset")) == set(MG.WHOLE_PRESET_ABSENT_KEYS) == {
        "wire_bore_margin", "magnet_flat", "magnet_pocket_clearance", "wire_omit", "k_end_by_turns", *rect}
    assert set(MG.reset_keys("builder")) == {"wire_bore_margin", "magnet_flat", "magnet_pocket_clearance", "wire_omit", "k_end_by_turns", *rect}
    assert MG.reset_keys(None) == ()
    with pytest.raises(ValueError):
        MG.reset_keys("bogus")


# ── review of #1144 (Astra): an explicit null names the notch flag at the mapper, says nothing at update_current_geometry ──────────────────────────────

def _whole_die_patch():
    from motor_ai_sim.geometry.motor_geometry import WHOLE_MACHINE_KEYS
    return {k: 1.0 for k in WHOLE_MACHINE_KEYS}


def test_the_mapper_keeps_the_base_notch_flag_for_a_whole_patch_with_an_explicit_null():
    from motor_ai_sim.geometry.motor_geometry import merge_machine
    base = {**_whole_die_patch(), "stator_outer_notches": False}
    patch = {**_whole_die_patch(), "stator_outer_notches": None}
    # the mapper's call: the RAW patch goes to the notch rule, so a null NAMES the flag and the base's survives (the old mapper's behaviour; on a77c1a31 the key was dropped = notches ON)
    assert merge_machine(base, patch, keep_none=False, reset="builder", null_names_notch=True)["stator_outer_notches"] is False
    # update_current_geometry / the PUT writer: the None-filtered patch, a whole lamination silent on the flag is notched (as before)
    assert "stator_outer_notches" not in merge_machine(base, patch, keep_none=False, reset="load")
    # merge_geo_override / the preset writer (keep_none=True): the null replaces the value, as the plain update always did
    assert merge_machine(base, patch, keep_none=True, reset=None)["stator_outer_notches"] is None
    # and without a null the whole lamination silent on the flag is notched at every site
    assert "stator_outer_notches" not in merge_machine(base, _whole_die_patch(), keep_none=False, reset="builder", null_names_notch=True)


def test_the_cad_mapper_itself_keeps_the_flag(monkeypatch):
    import copy
    from motor_ai_sim import config as CFG
    from motor_ai_sim.cadquery_geometry import CadQueryMotor
    base = {**_whole_die_patch(), "stator_outer_notches": False}

    class _P:
        def to_dict(self):
            return dict(base)
    monkeypatch.setattr(CFG, "get_geometry_params", lambda *a, **k: _P())
    m = CadQueryMotor.__new__(CadQueryMotor)
    m.parameters = {}
    mapped = m._map_api_to_cadquery(copy.deepcopy({**_whole_die_patch(), "stator_outer_notches": None}))
    assert mapped.get("stator_outer_notches") is False
