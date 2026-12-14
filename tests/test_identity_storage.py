"""Identity refactor step 4: an optional geometry key's OFF is spelled ONE way on disk and on the wire, and the web merges a
machine the way the server does (2026-12-09).

Pinned here:
* storage - ``routes.family._save_yaml`` (die ``geometry``, ``duties[*].geometry``: off = ABSENT; ``geometry_overrides``:
  a patch over the die, off = null, a no-op over the die dropped), the presets store (``_put_preset``,
  ``save_motor_settings``), the Compare-row store (``saved_sims.append_sim`` and the optimiser's ``_auto_compare_point``)
  and the headless runner's motor_config (``optimize_headless._refresh_derived``) canonicalise a canonicalised key;
* the wire - ``routes._validation.parse_geo_override`` turns every off spelling of a canonicalised key into null and its
  numeric string into the number;
* the whole marker - ``PUT /api/geometry?whole=1`` drops the optional keys the body is silent on, as ``/load`` does;
* the web - ``web/src/lib/mergeMachine.ts`` mirrors the registry (key lists pinned here) and ``merge_machine``
  (cases pinned in ``web/src/lib/__tests__/fixtures/mergeMachineCases.json``, which the node test replays);
* identity - every key that exists today has ``canonicalise_off`` False, so all of the above write the bytes they wrote.
Generic fixtures only (a synthetic key ``zzz_test_key`` stands for a new canonicalised key)."""
import copy
import json
import os
import re
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from motor_ai_sim.geometry import motor_geometry as MG

REPO = Path(__file__).resolve().parents[1]
TS = REPO / "web" / "src" / "lib" / "mergeMachine.ts"
FIXTURE = REPO / "web" / "src" / "lib" / "__tests__" / "fixtures" / "mergeMachineCases.json"

#: the generic machine of tests/test_identity_hashes.py (whole: all 18 builder inputs)
G = dict(stator_diameter=12, motor_length=40, air_gap=0.1, sleeve_thickness=0, core_thickness=0.7, slot_height=1.842,
         tooth_width=1.0, tooth2_width=0.6, cut_width=1.2, stator_fillet_r=0.5, stator_fillet_r1=0.05,
         insulation_thickness=0.125, slot_hs=0.11, magnet_height=2.0, magnet_fill_up=0.608, magnet_fill_down=0.85,
         magnet_fill_radius=0.2, magnet_up_gap=0.1, magnet_down_height=2.0, magnet_lamination=0, rotor_hole=0.7,
         rotor_fill_r=0.0, rotor_house_height=0.258, shaft_height=0.5, num_seg=2, num_slots_per_segment=6,
         num_poles_per_segment=5, num_slots=12, num_poles=10, wire_spacing_y=0.05, wire_width=0.2, wire_height=0.8,
         num_wires_per_slot=2, wire_split=3, wire_spacing_x=0.03, wire_bore_margin=0.04)
SHARP = {k: v for k, v in G.items() if k not in ("wire_bore_margin", "sleeve_thickness")}
#: every spelling of today's optional keys a stored document can carry
TODAY = {**G, "magnet_flat": 0.0, "magnet_pocket_clearance": "0", "wire_omit": None, "k_end_by_turns": True,
         "stator_outer_notches": False, "wire_bore_margin": ""}

ZZZ = "zzz_test_key"
OFF_SPELLINGS = [None, "", 0, 0.0, "0", "off", "false", -1, 1e-6, False]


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
# family documents: _save_yaml
# ======================================================================================================================

@pytest.fixture()
def catalogue(tmp_path, monkeypatch):
    from motor_ai_sim.routes import family as F
    root = tmp_path / "dies"
    (root / "Generic Die 1").mkdir(parents=True)
    monkeypatch.setattr(F, "_DIES_DIR", root)
    monkeypatch.setenv(MG.FRESH_DERIVED_ENV, "0")
    return root / "Generic Die 1"


def _docs(geo_die, ov, duty_geo):
    die = {"name": "Generic Die 1", "geometry": dict(geo_die)}
    cfg = {"name": "C1", "die": "Generic Die 1", "geometry_overrides": dict(ov),
           "duties": [{"name": "peak", "mode": "motor", "geometry": dict(duty_geo)}, {"name": "no geometry"}]}
    return die, cfg


def _save(ddir, name, doc):
    from motor_ai_sim.routes import family as F
    F._save_yaml(ddir / name, copy.deepcopy(doc))
    return (ddir / name).read_bytes()


def test_save_yaml_writes_todays_documents_byte_for_byte(catalogue):
    """No key that exists today is canonicalised: the bytes are exactly yaml.safe_dump of the document."""
    die, cfg = _docs(TODAY, {"wire_parallel": None, "magnet_flat": "0", "motor_length": 12, "stator_outer_notches": False},
                     TODAY)
    for name, doc in (("die.yaml", die), ("C1.yaml", cfg)):
        assert _save(catalogue, name, doc) == yaml.safe_dump(doc, sort_keys=False, allow_unicode=True).encode()


@pytest.mark.parametrize("off", OFF_SPELLINGS)
def test_save_yaml_stores_a_whole_machines_off_as_absent(catalogue, zzz, off):
    die, cfg = _docs({**G, ZZZ: off}, {}, {**G, ZZZ: off})
    saved_die = yaml.safe_load(_save(catalogue, "die.yaml", die))
    assert ZZZ not in saved_die["geometry"]
    assert list(saved_die["geometry"]) == list(G)                      # nothing else moved, order kept
    saved_cfg = yaml.safe_load(_save(catalogue, "C1.yaml", cfg))
    assert ZZZ not in saved_cfg["duties"][0]["geometry"]


def test_save_yaml_stores_an_on_value_as_its_number(catalogue, zzz):
    die, cfg = _docs({**G, ZZZ: "0.5"}, {}, {**G, ZZZ: "0.5"})
    assert yaml.safe_load(_save(catalogue, "die.yaml", die))["geometry"][ZZZ] == 0.5
    assert yaml.safe_load(_save(catalogue, "C1.yaml", cfg))["duties"][0]["geometry"][ZZZ] == 0.5


@pytest.mark.parametrize("off", OFF_SPELLINGS)
def test_save_yaml_override_off_is_null_over_an_on_die_and_dropped_over_an_off_die(catalogue, zzz, off):
    _save(catalogue, "die.yaml", {"name": "Generic Die 1", "geometry": {**G, ZZZ: 0.5}})
    saved = yaml.safe_load(_save(catalogue, "C1.yaml", _docs(G, {ZZZ: off, "motor_length": 12}, G)[1]))
    assert saved["geometry_overrides"] == {ZZZ: None, "motor_length": 12}     # turns the die's key off
    _save(catalogue, "die.yaml", {"name": "Generic Die 1", "geometry": dict(G)})
    saved = yaml.safe_load(_save(catalogue, "C1.yaml", _docs(G, {ZZZ: off, "motor_length": 12}, G)[1]))
    assert saved["geometry_overrides"] == {"motor_length": 12}                # a no-op over the die is not stored


def test_save_yaml_override_on_value_is_its_number_and_a_no_op_is_dropped(catalogue, zzz):
    _save(catalogue, "die.yaml", {"name": "Generic Die 1", "geometry": dict(G)})
    assert yaml.safe_load(_save(catalogue, "C1.yaml", _docs(G, {ZZZ: "0.5"}, G)[1]))["geometry_overrides"] == {ZZZ: 0.5}
    _save(catalogue, "die.yaml", {"name": "Generic Die 1", "geometry": {**G, ZZZ: 0.5}})
    assert yaml.safe_load(_save(catalogue, "C1.yaml", _docs(G, {ZZZ: "0.5"}, G)[1]))["geometry_overrides"] == {}


# ======================================================================================================================
# the wire: parse_geo_override
# ======================================================================================================================

def _parse(d):
    from motor_ai_sim.routes._validation import parse_geo_override
    return parse_geo_override(json.dumps(d))


def test_parse_geo_override_is_unchanged_for_todays_keys():
    """Numeric strings and bools of today's keys pass as they are (they always did); a null is refused as before."""
    body = {"tooth_width": "1.1", "magnet_flat": True, "stator_outer_notches": False, "wire_bore_margin": "0.04",
            "num_seg": 2, "num_slots_per_segment": 6}
    assert _parse(body) == {**body, "num_slots": 12}
    from fastapi import HTTPException
    for bad in ({"magnet_flat": None}, {"wire_bore_margin": "off"}, {"tooth_width": float("inf")}):
        with pytest.raises(HTTPException):
            _parse(bad)


@pytest.mark.parametrize("off", OFF_SPELLINGS)
def test_parse_geo_override_spells_a_canonical_off_as_null(zzz, off):
    assert _parse({ZZZ: off, "tooth_width": 1.1}) == {ZZZ: None, "tooth_width": 1.1}


def test_parse_geo_override_a_canonical_on_string_is_its_number_and_garbage_is_refused(zzz):
    assert _parse({ZZZ: "0.5"}) == {ZZZ: 0.5}
    from fastapi import HTTPException
    for bad in ("abc", "inf", float("inf")):
        with pytest.raises(HTTPException):
            _parse({ZZZ: bad})


# ======================================================================================================================
# presets and Compare rows
# ======================================================================================================================

@pytest.fixture()
def presets(tmp_path, monkeypatch):
    from motor_ai_sim.routes import presets as P
    monkeypatch.setattr(P, "_PRESETS_PATH", tmp_path / "motor_presets.json", raising=False)
    monkeypatch.setattr(P, "_require_write_access", lambda *a, **k: None)
    monkeypatch.setattr(P, "_backfill_owners", lambda *a, **k: None)
    monkeypatch.setattr(P, "_upsert_catalog_entry", lambda *a, **k: None)
    return P


def _stored(P, pid):
    return json.loads(P._presets_path().read_text(encoding="utf-8"))[pid]


def test_put_preset_keeps_todays_geometry_and_stamp(presets):
    P = presets
    saved = P._put_preset("generic_preset_1", {"id": "generic_preset_1", "geometry": dict(TODAY)})
    assert saved["geometry"] == TODAY and list(saved["geometry"]) == list(TODAY)
    assert saved["geo_sig"] == P._geo_sig(TODAY)
    assert _stored(P, "generic_preset_1")["geometry"] == TODAY


@pytest.mark.parametrize("off", [None, "", 0, "0", "off"])
def test_preset_store_spells_off_as_absent(presets, zzz, off):
    P = presets
    saved = P._put_preset("generic_preset_1", {"id": "generic_preset_1", "geometry": {**G, ZZZ: off}})
    assert ZZZ not in _stored(P, "generic_preset_1")["geometry"]
    assert saved["geo_sig"] == P._geo_sig(G)
    P._put_preset("generic_preset_1", {"id": "generic_preset_1", "geometry": {**G, ZZZ: "0.5"}})
    assert _stored(P, "generic_preset_1")["geometry"][ZZZ] == 0.5
    P.save_motor_settings("generic_preset_1", P.SettingsPatch(geometry={ZZZ: off}), authorization=None)
    assert ZZZ not in _stored(P, "generic_preset_1")["geometry"]


@pytest.fixture()
def sims(tmp_path, monkeypatch):
    from motor_ai_sim.routes import saved_sims as S
    monkeypatch.setattr(S, "_STORE", tmp_path / "saved_simulations.json", raising=False)
    return S


def test_compare_row_store_keeps_todays_params(sims):
    params = {**TODAY, "rpm": 3000, "mat_magnet": "Generic Magnet"}
    e = sims.append_sim("local", "row", copy.deepcopy(params), {})
    assert e["params"] == params and list(e["params"]) == list(params)
    r = TestClient(_app()).post("/api/sims/saved", json={"name": "row", "params": params, "results": {}})
    assert r.status_code == 200, r.text
    assert r.json()["params"] == params


def _app():
    from motor_ai_sim.api import app
    return app


@pytest.mark.parametrize("off", [None, "", 0, "0", "off"])
def test_compare_row_store_spells_off_as_absent(sims, zzz, off):
    e = sims.append_sim("local", "row", {**G, ZZZ: off, "rpm": 3000}, {})
    assert ZZZ not in e["params"]
    stored = json.loads(sims._store().read_text(encoding="utf-8"))["local"][0]["params"]
    assert ZZZ not in stored and stored["rpm"] == 3000
    r = TestClient(_app()).post("/api/sims/saved", json={"name": "row", "params": {**G, ZZZ: off}, "results": {}})
    assert r.status_code == 200, r.text
    assert ZZZ not in r.json()["params"]


def _auto_plan_result(overrides):
    plan = {"operating_point": {"current_a": 10.0, "gamma_deg": 0.0, "rpm": 3000, "connection": "2S"},
            "eval": {"coil_temp_c": 80, "end_winding_factor": 1.2, "steps_per_period": 48, "n_sectors": 1,
                     "mesh_size_mm": 1.0, "min_size_mm": 0.1, "element_order": 2},
            "objective": "generic", "ripple_max_pct": 5.0, "ripple_penalty_lambda": 0.0, "variables": [{"name": "tooth_width"}],
            "mode": "screen"}
    m = {"current_a": 10.0, "T_em_Nm": 1.0, "cogging_cycles_per_electrical_period": 6, "cogging_raw_samples_per_cycle": 8,
         "cogging_sampling_purpose": "final", "cogging_sampling_final_quality_sufficient": True}
    result = {"final_validation": {"status": "certified"}, "best": {"overrides": overrides, "metrics": m, "F": 0.1},
              "algorithm": "generic", "n_evals": 1}
    return plan, result


def test_auto_compare_point_signs_and_stores_the_canonical_machine(monkeypatch, sims, zzz):
    from motor_ai_sim.routes import optimization as O
    monkeypatch.setattr(O, "get_config", lambda *a, **k: {"geometry": {**G, ZZZ: 0.5}, "materials": {}, "simulation": {}})
    plan, result = _auto_plan_result({ZZZ: 0.0, "tooth_width": 1.1})
    row = O._auto_compare_point("local", "generic", plan, result)
    want = {**G, "tooth_width": 1.1}
    assert ZZZ not in row["params"]
    assert row["params"]["geo_sig"] == O._geo_signature(want)


def test_auto_compare_point_today_is_unchanged(monkeypatch, sims):
    from motor_ai_sim.routes import optimization as O
    monkeypatch.setattr(O, "get_config", lambda *a, **k: {"geometry": dict(TODAY), "materials": {}, "simulation": {}})
    plan, result = _auto_plan_result({"tooth_width": 1.1})
    row = O._auto_compare_point("local", "generic", plan, result)
    want = {k: v for k, v in TODAY.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
    want["tooth_width"] = 1.1
    assert {k: row["params"][k] for k in want} == want
    assert row["params"]["geo_sig"] == O._geo_signature(want)


# ======================================================================================================================
# motor_config writers
# ======================================================================================================================

def test_headless_runner_config_spells_off_as_absent(zzz):
    from motor_ai_sim import optimize_headless as H
    assert ZZZ not in H._refresh_derived({"geometry": {**SHARP, ZZZ: "0"}})["geometry"]
    assert H._refresh_derived({"geometry": {**SHARP, ZZZ: "0.5"}})["geometry"][ZZZ] == 0.5


def test_headless_runner_config_today_is_unchanged():
    from motor_ai_sim import optimize_headless as H
    g = {**SHARP, "magnet_flat": 0.0, "stator_outer_notches": False}
    assert H._refresh_derived({"geometry": dict(g)})["geometry"] == MG.refresh_derived_geometry(dict(g))


def _cfg() -> Path:
    return Path(os.environ["MOTOR_AI_SIM_CONFIG"])


@pytest.fixture()
def live():
    """The sandbox config with optional keys set; the live object is that block (as after a restart)."""
    from motor_ai_sim.config import clear_config_cache
    from motor_ai_sim.services import geometry_service as GS
    p = _cfg()
    before = p.read_text(encoding="utf-8")

    def _set(extra):
        c = yaml.safe_load(before)
        c["geometry"].update(extra)
        p.write_text(yaml.safe_dump(c, sort_keys=False), encoding="utf-8")
        clear_config_cache()
        GS._geom_set(None)
        return dict(c["geometry"])
    yield _set
    p.write_text(before, encoding="utf-8")
    clear_config_cache()
    GS._geom_set(None)


def _six(g):
    return {k: g[k] for k in ("stator_diameter", "core_thickness", "slot_height", "tooth_width", "tooth2_width", "cut_width")}


def test_put_whole_marker_drops_the_keys_the_body_is_silent_on(live):
    """A Compare row / private motor / resumed workspace is a whole machine: ``?whole=1`` applies the /load rule even when the body does not
    restate every builder input; ``?whole=0`` is a partial edit and inherits (F12); without the marker the legacy rule stays (the six stator
    fields = a whole lamination, held at #1144)."""
    base = live({"wire_bore_margin": 0.05, "stator_outer_notches": False})
    client = TestClient(_app())
    r = client.put("/api/geometry?whole=0", json=_six(base))
    assert r.status_code == 200, r.text
    g = yaml.safe_load(_cfg().read_text(encoding="utf-8"))["geometry"]
    assert g["wire_bore_margin"] == 0.05                                    # marked partial: inherits
    base = live({"wire_bore_margin": 0.05, "stator_outer_notches": False})
    r = client.put("/api/geometry", json=_six(base))
    assert r.status_code == 200, r.text
    assert "wire_bore_margin" not in yaml.safe_load(_cfg().read_text(encoding="utf-8"))["geometry"]      # unmarked: the legacy rule
    base = live({"wire_bore_margin": 0.05, "stator_outer_notches": False})
    r = client.put("/api/geometry?whole=1", json=_six(base))
    assert r.status_code == 200, r.text
    g = yaml.safe_load(_cfg().read_text(encoding="utf-8"))["geometry"]
    assert "wire_bore_margin" not in g and "stator_outer_notches" not in g
    assert not client.get("/api/geometry").json().get("wire_bore_margin")


def test_put_whole_zero_never_resets(live):
    base = live({"wire_bore_margin": 0.05})
    whole_body = {k: v for k, v in base.items() if k in MG.WHOLE_MACHINE_KEYS}
    assert MG.describes_whole_machine(whole_body)
    r = TestClient(_app()).put("/api/geometry?whole=0", json=whole_body)
    assert r.status_code == 200, r.text
    assert yaml.safe_load(_cfg().read_text(encoding="utf-8"))["geometry"]["wire_bore_margin"] == 0.05


# ======================================================================================================================
# the web mirror: web/src/lib/mergeMachine.ts
# ======================================================================================================================

def _ts_array(src, name):
    m = re.search(r"export const %s = \[(.*?)\]" % name, src, re.S)
    assert m, name
    return re.findall(r"'([a-z0-9_]+)'", m.group(1))


def test_ts_key_lists_match_the_python_registry():
    src = TS.read_text(encoding="utf-8")
    assert _ts_array(src, "WHOLE_MACHINE_KEYS") == list(MG.WHOLE_MACHINE_KEYS)
    assert _ts_array(src, "WHOLE_LAMINATION_KEYS") == list(MG._WHOLE_LAMINATION_KEYS)
    assert re.search(r"export const STATOR_OUTER_NOTCHES = '%s'" % MG.STATOR_OUTER_NOTCHES, src)
    block = re.search(r"export const OPTIONAL_KEYS: readonly OptionalKeyEntry\[\] = \[(.*?)\n\];", src, re.S).group(1)
    rows = []
    for m in re.finditer(r"\{ name: ('([a-z0-9_]+)'|STATOR_OUTER_NOTCHES), scope: '(\w+)', resetOnWholeLoad: (\w+), "
                         r"resetOnWholePreset: (\w+), resetOnWholeBuilder: (\w+), canonicaliseOff: (\w+)", block):
        name = m.group(2) or MG.STATOR_OUTER_NOTCHES
        rows.append((name, m.group(3)) + tuple(x == "true" for x in m.group(4, 5, 6, 7)))
    want = [(e.name, e.scope, e.reset_on_whole_load, e.reset_on_whole_preset, e.reset_on_whole_builder, e.canonicalise_off)
            for e in MG.OPTIONAL_KEYS]
    assert rows == want


#: a small whole machine for the merge cases (the 18 builder inputs only)
M = {k: G[k] for k in MG.WHOLE_MACHINE_KEYS}


def _machines():
    full = {**M, "magnet_flat": 1, "magnet_pocket_clearance": 0.3, "stator_outer_notches": False, "wire_omit": 2,
            "k_end_by_turns": 1, "wire_bore_margin": 0.05}
    return {
        "full": full, "sharp": dict(M), "empty": {},
        "whole": dict(M), "whole+margin": {**M, "wire_bore_margin": 0.02}, "whole-cut": {k: v for k, v in M.items() if k != "cut_width"},
        "six": _six(M), "knob": {"tooth_width": 1.1}, "nulls": {"tooth_width": None, "stator_outer_notches": None},
        "whole+null-notch": {**M, "stator_outer_notches": None}, "notch-on": {**_six(M), "stator_outer_notches": True},
        "notch-off": {"stator_outer_notches": False}, "flat-off": {**M, "magnet_flat": 0},
        "zzz-on": {**M, ZZZ: 0.5},
        **{"zzz%d" % i: {ZZZ: v, "tooth_width": 1.1}
           for i, v in enumerate([None, "", 0, "0", "off", -1, 1e-6, False, "0.5", 0.5, 0.7])},
        "whole+zzz-on": {**M, ZZZ: "0.7"},
    }


_OPTS = {"default": {}, "whole": {"whole": True}, "partial": {"whole": False},
         "geo_override": {"keep_none": True, "reset": None}, "preset": {"whole": True, "keep_none": True, "reset": "preset"},
         "builder": {"reset": "builder", "null_names_notch": True}}
_PATCHES = ("whole", "whole+margin", "whole-cut", "six", "knob", "empty", "nulls", "whole+null-notch", "notch-on", "notch-off",
            "flat-off")


def _cases():
    """Generic merge cases (base x patch x options): replayed by web/src/lib/__tests__/mergeMachine.test.mjs."""
    return [[b, p, o] for b in ("full", "sharp", "empty") for p in _PATCHES for o in _OPTS]


def _zzz_cases():
    out = []
    for b in ("zzz-on", "sharp"):
        out += [[b, "zzz%d" % i, o] for i in range(11) for o in ("default", "geo_override")]
        out += [[b, "whole", "default"], [b, "whole+zzz-on", "whole"]]
    return out


def _run(cases):
    """Each case with its answer, stored as the change against the plain spread ``{**base, **patch}`` (keys dropped, keys
    set to another value), so the fixture stays small and the node test rebuilds the exact dict."""
    mach = _machines()
    out = []
    for b, p, o in cases:
        got = MG.merge_machine(mach[b], mach[p], **_OPTS[o])
        naive = {**mach[b], **mach[p]}
        out.append([b, p, o, sorted(k for k in naive if k not in got),
                    {k: v for k, v in got.items() if k not in naive or naive[k] != v or type(naive[k]) is not type(v)}])
    return out


def test_merge_cases_fixture_is_what_python_merges(monkeypatch):
    """The node test replays this fixture through the TS ``mergeMachine``; it must be what ``merge_machine`` returns."""
    plain = _run(_cases())
    entry = MG.OptionalKey(ZZZ, "die", 0.0, _read_zzz, canonicalise_off=True)
    monkeypatch.setattr(MG, "OPTIONAL_KEYS", MG.OPTIONAL_KEYS + (entry,))
    synthetic = _run(_zzz_cases())
    doc = {"note": "generated by tests/test_identity_storage.py (MERGE_FIXTURE_WRITE=1 rewrites it); generic data only; "
                   "a case is [base, patch, options, keys dropped from {...base, ...patch}, keys set]",
           "machines": _machines(), "options": _OPTS, "plain": plain, "zzz": synthetic}
    text = json.dumps(doc, sort_keys=True, separators=(",", ":"))
    if os.environ.get("MERGE_FIXTURE_WRITE") == "1":
        FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        FIXTURE.write_text(text + "\n", encoding="utf-8")
    assert json.loads(text) == json.loads(FIXTURE.read_text(encoding="utf-8"))
