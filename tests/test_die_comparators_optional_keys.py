"""The "same machine as the die?" comparators see the OPTIONAL die keys on either side.

``magnet_flat``, ``magnet_pocket_clearance``, ``sleeve_thickness`` and ``wire_bore_margin`` are absent on many stored dies.
The comparators (``die_shape_diffs``, ``_die_level_diffs``, ``live_target_problems``, ``_is_foreign_save``, ``_machine_sig``,
``_live_matches_config`` and the shared-die guard of ``sync_active_die_geometry``) used to loop over the keys the DIE
carries, so adding such a key on the live machine (or dropping one the die carries) was invisible:

* an unlocked die shared by several configurations had its die.yaml rewritten under every sibling configuration;
* a duty save on a locked die filed a flat-magnet / clearance / bore-margin machine under a die that has none.

Pinned here: both directions are now a difference, reported by name; an explicit default and an absent key are NOT a
difference (absent = what the builder reads for it); ``wire_bore_margin`` 0 IS a difference against an absent key (the
reader ``winding.wire_bore_margin_mm`` keeps an explicit 0 as a legal value, absent = unset).  Throw-away catalogue under
the pytest tmp area, generic names only.
"""
from __future__ import annotations

import json

import pytest
import yaml
from fastapi import HTTPException

from motor_ai_sim.routes import family as fam
from motor_ai_sim.winding import wire_bore_margin_mm

DIE = "Generic Die 1"
CFG, CFG2 = "C1", "C2"
WIRE = {"wire_width": 4.0, "wire_spacing_x": 0.1, "insulation_thickness": 0.1,
        "wire_height": 0.5, "num_wires_per_slot": 12, "motor_length": 12}
GEO = dict({"stator_diameter": 80.0, "num_seg": 1, "num_slots_per_segment": 12,
            "num_poles_per_segment": 14, "core_thickness": 3.0, "slot_height": 9.0,
            "air_gap": 0.6, "magnet_height": 4.0, "rotor_house_height": 2.0,
            "magnet_down": 1.0, "tooth_width": 4.0, "slot_width": 4.4}, **WIRE)
MATS = {"magnet": "N52UH", "slot_insulation": "Nomex"}
#: a value that switches each optional key ON
ON = {"magnet_flat": 1, "magnet_pocket_clearance": 0.3, "sleeve_thickness": 0.2, "wire_bore_margin": 0.05}
#: the live machine as a catalogue load leaves it: the ABSENT_MEANS defaults filled in
LOADED = dict(GEO, **fam._ABSENT_MEANS)


def _cfg_doc(name):
    return {"name": name, "die": DIE, "role": "motor", "locked": False,
            "geometry_overrides": dict(WIRE), "winding": {"connection": "4S"}, "materials": dict(MATS),
            "duties": [{"name": "rated", "mode": "motor", "current_arms": 30.0, "rpm": 3000.0,
                        "gamma_deg": 0.0, "note": ""}]}


def _write(path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")


def _yaml(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _names(root):
    return {p.name for p in root.iterdir() if not p.name.startswith(".")}


def _mk_cat(tmp_path, monkeypatch, *, locked, die_geo=None, configs=(CFG, CFG2)):
    root = tmp_path / "dies"
    _write(root / DIE / "die.yaml", {"name": DIE, "locked": locked, "geometry": dict(die_geo or GEO)})
    for c in configs:
        _write(root / DIE / f"{c}.yaml", _cfg_doc(c))
    monkeypatch.setattr(fam, "_DIES_DIR", root)
    monkeypatch.setattr(fam, "_CTX_FILE", tmp_path / ".family_context.json")
    monkeypatch.setattr(fam, "_acting_account", lambda *_a, **_k: ("Generic User", "user@example.com"))
    monkeypatch.setattr(fam, "_autolink_new_config", lambda *_a, **_k: None)
    monkeypatch.setattr(fam, "_live_parts", lambda: {})
    monkeypatch.setattr(fam, "may_see_die", lambda *_a, **_k: True)
    from motor_ai_sim.routes import presets as _presets
    monkeypatch.setattr(_presets, "_gen_thumb_svg", lambda *_a, **_k: None)
    (tmp_path / ".family_context.json").write_text(
        json.dumps({"die": DIE, "config": CFG, "duty": "rated"}), encoding="utf-8")
    return root


def _live(monkeypatch, geo):
    live = {"geometry": dict(geo), "simulation": {"current_a": 31.0, "rpm": 3000.0, "gamma_deg": 1.0, "mode": "motor"},
            "winding": {"connection": "4S"}, "materials": dict(MATS)}
    monkeypatch.setattr(fam, "_live_cfg", lambda: live)


def _snap(root):
    return {p.name: p.read_bytes() for p in (root / DIE).glob("*.yaml")}


# ───────────────────────────── shared-die guard (sync_active_die_geometry) ─────────────────────────────

@pytest.mark.parametrize("key", sorted(ON))
def test_shared_die_guard_fires_when_the_live_machine_adds_an_optional_key(tmp_path, monkeypatch, key):
    cat = _mk_cat(tmp_path, monkeypatch, locked=False)
    before = _snap(cat)
    report: dict = {}
    out = fam.sync_active_die_geometry(dict(LOADED, **{key: ON[key]}), prev_geo=dict(LOADED), report=report)
    assert out is None
    assert report.get("reason") == "shared_die" and report.get("blocked")
    assert report.get("code") == fam.NEW_DIE_REQUIRES_EXPLICIT_SAVE
    assert any(w.startswith(key + " ") for w in report["diffs"]), report["diffs"]
    assert _snap(cat) == before                                    # die.yaml and both configurations byte-identical
    assert _names(cat) == {DIE}


@pytest.mark.parametrize("key", sorted(ON))
def test_shared_die_guard_fires_when_the_live_machine_drops_an_optional_key_the_die_carries(tmp_path, monkeypatch, key):
    die_geo = dict(GEO, **{key: ON[key]})
    cat = _mk_cat(tmp_path, monkeypatch, locked=False, die_geo=die_geo)
    before = _snap(cat)
    live = dict(LOADED)
    live.pop(key, None)                                            # the live machine does not name the key at all
    report: dict = {}
    out = fam.sync_active_die_geometry(live, prev_geo=dict(LOADED, **{key: ON[key]}), report=report)
    assert out is None and report.get("reason") == "shared_die" and report.get("blocked")
    assert any(w.startswith(key + " ") for w in report["diffs"]), report["diffs"]
    assert _snap(cat) == before


def test_shared_die_edit_moves_the_configuration_to_its_own_die_when_a_new_die_is_allowed(tmp_path, monkeypatch):
    cat = _mk_cat(tmp_path, monkeypatch, locked=False)
    before = _snap(cat)
    report: dict = {}
    new = fam.sync_active_die_geometry(dict(LOADED, magnet_flat=1), prev_geo=dict(LOADED), report=report,
                                       allow_new_die=True)
    assert new and new != DIE and report["reason"] == "shared_die" and report["created"]
    assert _snap(cat) == before                                    # the source die and the sibling are untouched
    assert _yaml(cat / new / "die.yaml")["geometry"]["magnet_flat"] == 1
    assert (cat / new / f"{CFG}.yaml").is_file()


@pytest.mark.parametrize("spelling", [{"magnet_flat": 0}, {"magnet_flat": 0.0}, {"magnet_pocket_clearance": 0.0},
                                      {"sleeve_thickness": 0}, {"wire_bore_margin": None}, {"wire_bore_margin": ""}])
def test_an_explicit_default_on_a_shared_die_is_not_another_lamination(tmp_path, monkeypatch, spelling):
    cat = _mk_cat(tmp_path, monkeypatch, locked=False)
    sibling = (cat / DIE / f"{CFG2}.yaml").read_bytes()
    report: dict = {}
    fam.sync_active_die_geometry(dict(GEO, **spelling), prev_geo=dict(GEO), report=report)
    assert not report.get("blocked") and "reason" not in report
    assert (cat / DIE / f"{CFG2}.yaml").read_bytes() == sibling
    assert _names(cat) == {DIE}


def test_control_a_die_key_change_on_a_shared_die_is_still_refused(tmp_path, monkeypatch):
    cat = _mk_cat(tmp_path, monkeypatch, locked=False)
    before = _snap(cat)
    report: dict = {}
    fam.sync_active_die_geometry(dict(LOADED, magnet_height=5.0), prev_geo=dict(LOADED), report=report)
    assert report.get("reason") == "shared_die" and _snap(cat) == before


def test_a_single_configuration_die_still_follows_the_edit(tmp_path, monkeypatch):
    cat = _mk_cat(tmp_path, monkeypatch, locked=False, configs=(CFG,))
    out = fam.sync_active_die_geometry(dict(LOADED, magnet_flat=1), prev_geo=dict(LOADED))
    assert out == DIE
    assert _yaml(cat / DIE / "die.yaml")["geometry"]["magnet_flat"] == 1


# ───────────────────────────── duty save on a locked die ─────────────────────────────

@pytest.mark.parametrize("key", sorted(ON))
def test_duty_save_refuses_a_live_optional_die_key_the_die_lacks(tmp_path, monkeypatch, key):
    cat = _mk_cat(tmp_path, monkeypatch, locked=True, configs=(CFG,))
    _live(monkeypatch, dict(LOADED, **{key: ON[key]}))
    before = _snap(cat)
    ltp = fam.live_target_problems(DIE, CFG)
    assert not ltp["ok"] and any(("die %s:" % key) in d for d in ltp["diffs"]), ltp
    spec = fam.DutySpec(name="rated", mode="motor", from_current=True)
    with pytest.raises(HTTPException) as e:                        # the editor's own Save (allow_move)
        fam.upsert_duty(fam.DutyCreate(die=DIE, config=CFG, duty=spec, allow_move=True), _w={})
    assert e.value.status_code == 409 and e.value.detail["code"] == "new_die_requires_explicit_save"
    with pytest.raises(HTTPException) as e2:                       # an explicit target (no allow_move)
        fam.upsert_duty(fam.DutyCreate(die=DIE, config=CFG, duty=spec), _w={})
    assert e2.value.status_code == 409 and e2.value.detail["code"] == "target_not_live"
    assert _snap(cat) == before and _names(cat) == {DIE}


def test_duty_save_on_the_die_itself_with_defaults_filled_still_saves(tmp_path, monkeypatch):
    cat = _mk_cat(tmp_path, monkeypatch, locked=True, configs=(CFG,))
    _live(monkeypatch, LOADED)
    assert fam.live_target_problems(DIE, CFG)["ok"]
    spec = fam.DutySpec(name="rated", mode="motor", from_current=True)
    fam.upsert_duty(fam.DutyCreate(die=DIE, config=CFG, duty=spec, allow_move=True), _w={})
    rated = next(x for x in _yaml(cat / DIE / f"{CFG}.yaml")["duties"] if x["name"] == "rated")
    assert rated["current_arms"] == 31.0


# ───────────────────────────── pure comparators ─────────────────────────────

@pytest.mark.parametrize("key", sorted(ON))
def test_every_comparator_sees_the_key_on_either_side(tmp_path, monkeypatch, key):
    _mk_cat(tmp_path, monkeypatch, locked=False)
    on = dict(LOADED, **{key: ON[key]})
    # live adds the key
    assert [d["key"] for d in fam.die_shape_diffs(GEO, on)] == [key]
    assert fam._is_foreign_save({"geometry": GEO}, on, {}) == [key]
    assert fam._machine_sig(GEO, on) != fam._machine_sig(GEO, LOADED)
    assert fam._live_matches_config(GEO, CFG, DIE, on) is False
    # the die carries it, the live machine does not
    die_on = dict(GEO, **{key: ON[key]})
    assert [d["key"] for d in fam.die_shape_diffs(die_on, GEO)] == [key]
    assert fam._is_foreign_save({"geometry": die_on}, dict(GEO), {}) == [key]
    assert fam._live_matches_config(die_on, CFG, DIE, dict(GEO)) is False
    # the same value on both sides is the same machine
    assert fam.die_shape_diffs(die_on, on) == [] and fam._is_foreign_save({"geometry": die_on}, on, {}) == []
    assert fam._live_matches_config(die_on, CFG, DIE, on) is True


def test_a_machine_with_every_optional_key_off_compares_and_signs_as_before(tmp_path, monkeypatch):
    _mk_cat(tmp_path, monkeypatch, locked=False)
    assert fam.die_shape_diffs(GEO, LOADED) == [] and fam.die_shape_diffs(GEO, GEO) == []
    assert fam._is_foreign_save({"geometry": GEO}, LOADED, {}) == []
    assert fam._live_matches_config(GEO, CFG, DIE, LOADED) is True
    # the signature of a machine without any optional key ON is the one the code before this change computed
    import hashlib
    from motor_ai_sim.geometry.motor_geometry import ALL_DERIVED_GEOMETRY_NAMES

    def _old_sig(die_geo, geo):                                    # the code before this change, verbatim in effect
        items = []
        for k in sorted(die_geo):
            v = geo.get(k)
            if k in fam.FREE_GEO_KEYS or k in ALL_DERIVED_GEOMETRY_NAMES or isinstance(v, bool) or not isinstance(v, (int, float)):
                continue
            items.append([k, round(float(v), 5)])
        return hashlib.sha1(json.dumps(items).encode()).hexdigest()[:20] if items else ""

    for die_geo in (GEO, LOADED, dict(GEO, magnet_flat=0)):
        for geo in (GEO, LOADED, dict(GEO, magnet_flat=1)):
            if geo.get("magnet_flat") == 1 and "magnet_flat" not in die_geo:
                continue                                           # the one case that now signs differently (the fix)
            assert fam._machine_sig(die_geo, geo) == _old_sig(die_geo, geo)


def test_die_level_diffs_names_the_key(tmp_path, monkeypatch):
    _mk_cat(tmp_path, monkeypatch, locked=True, configs=(CFG,))
    diffs, _ = fam._die_level_diffs(DIE, {}, dict(LOADED, magnet_flat=1))
    assert diffs == ["die magnet_flat: 0 → 1"]
    diffs, _ = fam._die_level_diffs(DIE, {}, dict(LOADED, wire_bore_margin=0.05))
    assert diffs == ["die wire_bore_margin: unset → 0.05"]
    assert fam._die_level_diffs(DIE, {}, LOADED)[0] == []


def test_matching_lamination_does_not_reuse_a_die_without_the_key(tmp_path, monkeypatch):
    root = _mk_cat(tmp_path, monkeypatch, locked=False)
    _write(root / "Generic Die 2" / "die.yaml", {"name": "Generic Die 2", "locked": False, "geometry": dict(GEO)})
    assert fam._matching_lamination(dict(LOADED), exclude=DIE) == "Generic Die 2"
    assert fam._matching_lamination(dict(LOADED, magnet_flat=1), exclude=DIE) is None


# ───────────────────────────── spelling table: explicit default vs absent ─────────────────────────────

@pytest.mark.parametrize("die_side,live_side,differs", [
    # absent == explicit default == unusable spelling
    ({}, {"magnet_flat": 0}, False),
    ({}, {"magnet_flat": 0.0}, False),
    ({}, {"magnet_flat": "0"}, False),
    ({}, {"magnet_flat": ""}, False),
    ({}, {"magnet_flat": None}, False),
    ({}, {"magnet_flat": False}, False),
    ({}, {"magnet_flat": "flat"}, False),              # unusable = off (cadquery_geometry._magnet_flat)
    ({"magnet_flat": 0}, {}, False),
    ({}, {"magnet_pocket_clearance": 0.0}, False),
    ({}, {"magnet_pocket_clearance": "  "}, False),
    ({}, {"magnet_pocket_clearance": -0.1}, False),     # <= 0 = no clearance
    ({"magnet_pocket_clearance": 0.0}, {}, False),
    ({}, {"sleeve_thickness": 0}, False),
    ({}, {"sleeve_thickness": None}, False),
    ({"sleeve_thickness": 0.0}, {"sleeve_thickness": ""}, False),
    ({}, {"wire_bore_margin": None}, False),
    ({}, {"wire_bore_margin": ""}, False),
    ({}, {"wire_bore_margin": -1}, False),              # negative = unset
    ({}, {"wire_bore_margin": False}, False),           # a bool is unset for the bore margin
    # numeric strings read as their number
    ({"magnet_flat": 1}, {"magnet_flat": "1"}, False),
    ({"magnet_pocket_clearance": 0.3}, {"magnet_pocket_clearance": "0.3"}, False),
    ({"sleeve_thickness": 0.2}, {"sleeve_thickness": "0.2"}, False),
    ({"wire_bore_margin": 0.05}, {"wire_bore_margin": "0.05"}, False),
    # on / set against absent: a difference
    ({}, {"magnet_flat": 1}, True),
    ({}, {"magnet_flat": "1"}, True),
    ({}, {"magnet_flat": True}, True),                  # the builder draws a flat magnet for True
    ({}, {"magnet_pocket_clearance": 0.03}, True),
    ({}, {"sleeve_thickness": 0.2}, True),
    ({}, {"wire_bore_margin": 0.0}, True),              # explicit 0 is a LEGAL value, not "unset"
    ({"wire_bore_margin": 0.0}, {"wire_bore_margin": None}, True),
    ({"wire_bore_margin": 0.05}, {"wire_bore_margin": 0.04}, True),
])
def test_spelling_table(die_side, live_side, differs):
    d, lv = dict(GEO, **die_side), dict(GEO, **live_side)
    got = fam.die_shape_diffs(d, lv)
    assert bool(got) is differs, got
    assert bool(fam._is_foreign_save({"geometry": d}, lv, {})) is differs


def test_wire_bore_margin_zero_is_a_value_for_its_own_reader():
    # the comparator's reading is the winding's reader: absent / None = unset, 0 = a margin of zero
    assert wire_bore_margin_mm({}) is None and wire_bore_margin_mm({"wire_bore_margin": None}) is None
    assert wire_bore_margin_mm({"wire_bore_margin": 0.0}) == 0.0
    # ... so the comparators read the same: 0 against an absent key is another machine, None / blank against absent is not
    assert [x["key"] for x in fam.die_shape_diffs(GEO, dict(GEO, wire_bore_margin=0))] == ["wire_bore_margin"]
    assert fam.die_shape_diffs(GEO, dict(GEO, wire_bore_margin=None)) == []


def test_configuration_keys_are_not_optional_die_keys():
    for k in ("wire_omit", "k_end_by_turns", "stator_outer_notches"):
        assert k in fam.FREE_GEO_KEYS and k not in getattr(fam, "OPTIONAL_DIE_KEYS", ())
    # switching the OD notches never makes another lamination
    assert fam.die_shape_diffs(GEO, dict(GEO, stator_outer_notches=False)) == []


# ── review of #1137: signature spellings, non-finite values ────────────────────────────────────────────────────────────────────

def _legacy_machine_sig(die_geo, geo):
    """the function of the first head of #1137 (numeric spellings only), verbatim"""
    import hashlib, json
    from motor_ai_sim.geometry.motor_geometry import ALL_DERIVED_GEOMETRY_NAMES
    if not geo:
        return ""
    items = []
    for k in sorted(die_geo or {}):
        v = geo.get(k)
        if k in fam.FREE_GEO_KEYS or k in ALL_DERIVED_GEOMETRY_NAMES or isinstance(v, bool) or not isinstance(v, (int, float)):
            continue
        items.append([k, round(float(v), 5)])
    signed = {it[0] for it in items}
    for k in fam.OPTIONAL_DIE_KEYS:
        if k in signed:
            continue
        ov = fam.optional_die_value(k, geo)
        if ov is not None and (k == "wire_bore_margin" or ov != 0.0):
            items.append([k, round(float(ov), 5)])
    return hashlib.sha1(json.dumps(items).encode()).hexdigest()[:20] if items else ""


BASE_DIE = {"stator_diameter": 80.0, "air_gap": 0.6, "magnet_height": 4.0, "magnet_flat": 0.0, "magnet_pocket_clearance": 0.0, "sleeve_thickness": 0.0}


@pytest.mark.parametrize("key,spellings", [("magnet_flat", [1, 1.0, True, "1", " 1 "]), ("magnet_pocket_clearance", [0.04, "0.04", " 0.04"]), ("sleeve_thickness", [0.2, "0.2"])])
def test_every_spelling_of_one_value_signs_alike(key, spellings):
    for die in (BASE_DIE, {k: v for k, v in BASE_DIE.items() if k != key}):               # the die carries the key, or it does not
        sigs = {fam._machine_sig(die, {**BASE_DIE, key: s}) for s in spellings}
        assert len(sigs) == 1, (key, die.keys(), sigs)


def test_a_value_the_builder_draws_as_on_signs_as_on():
    assert fam._machine_sig(BASE_DIE, {**BASE_DIE, "magnet_flat": 1e-12}) != fam._machine_sig(BASE_DIE, {**BASE_DIE, "magnet_flat": 0})
    assert fam._machine_sig(BASE_DIE, {**BASE_DIE, "magnet_flat": 1e-12}) == fam._machine_sig(BASE_DIE, {**BASE_DIE, "magnet_flat": 1})


def test_numeric_spellings_sign_exactly_as_the_first_head_did_so_a_recorded_signature_still_matches():
    cases = [(BASE_DIE, BASE_DIE), (BASE_DIE, {**BASE_DIE, "magnet_flat": 1}), (BASE_DIE, {**BASE_DIE, "magnet_pocket_clearance": 0.04, "sleeve_thickness": 0.2}),
             ({k: v for k, v in BASE_DIE.items() if k != "magnet_flat"}, {**BASE_DIE, "magnet_flat": 1}),
             ({k: v for k, v in BASE_DIE.items() if k != "magnet_flat"}, {k: v for k, v in BASE_DIE.items() if k != "magnet_flat"}),
             ({**BASE_DIE, "wire_bore_margin": 0.042}, {**BASE_DIE, "wire_bore_margin": 0.042}), ({**BASE_DIE, "wire_bore_margin": 0.042}, BASE_DIE)]
    for die, live in cases:
        assert fam._machine_sig(die, live) == _legacy_machine_sig(die, live), (die, live)


@pytest.mark.parametrize("key", ["magnet_pocket_clearance", "wire_bore_margin", "sleeve_thickness"])
def test_a_non_finite_value_is_a_difference_not_a_blind_spot(key):
    for bad in ("inf", float("inf"), "nan"):
        assert fam.optional_die_diffs({key: bad}, {key: 0.042}), (key, bad)
        assert fam.optional_die_diffs({key: 0.042}, {key: bad}), (key, bad)
    assert not fam.optional_die_diffs({key: float("inf")}, {key: float("inf")})            # the very same value is the same machine
    assert isinstance(fam._machine_sig({key: 0.1, "stator_diameter": 80.0}, {key: "inf", "stator_diameter": 80.0}), str)


@pytest.mark.parametrize("key", ["magnet_pocket_clearance", "wire_bore_margin", "sleeve_thickness", "magnet_flat"])
@pytest.mark.parametrize("bad", ["inf", "-inf", "nan", "Infinity"])
def test_a_non_finite_string_is_refused_at_the_geometry_put(key, bad):
    from fastapi.testclient import TestClient
    from motor_ai_sim.api import app
    r = TestClient(app).put("/api/geometry", json={key: bad})
    assert r.status_code in (400, 422), (key, bad, r.status_code, r.text[:200])
