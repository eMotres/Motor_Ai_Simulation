"""Catalog mirror, stage 2 (docs/regions/DESIGN.md sections 3, 7, 12): the per-die extracts of the partial shared files
(EU side), and the US-side plan / apply / merge of the mirror job.

Nothing here touches a real server, the network or the owner's config: every store is under ``tmp_path``.
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest

from motor_ai_sim import motor_access as MA
from motor_ai_sim.regions import catalog_manifest as CM
from motor_ai_sim.regions import catalog_mirror as MI


def _w(p: Path, text: str = "x: 1\n") -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _j(p: Path, obj) -> None:
    _w(p, json.dumps(obj))


def _row(fp: str, **kw) -> dict:
    return {"thermal": {"kind": "thermal", "geometry_fingerprint": fp, "t_max": 90.0, **kw}}


def _field3d_row() -> dict:
    return {"kind": "coupled", "missing": ["bearing_card"], "equivalent": None,
            "numbers": {"torque_mean_Nm": 4.0, "loss_total_W": 30.0},
            "temperatures_C": {"winding_C": 80.0}, "temperatures": "settled",
            "cooling": {"outer": {"mode": "air", "air_speed_mps": 10.0}},
            "stored_cooling": {"outer": {"mode": "air", "air_speed_mps": 10.0}},
            "bearings": ["Synthetic Bearing A", "Synthetic Bearing B"],
            "point": {"current_A_rms": 10.0, "rpm": 600.0, "gamma_deg": 12.0, "mode": "motor"},
            "geometry": {"magnet_height": 3.0}, "materials": {"magnet": "Synthetic Magnet A"},
            "machine": "abcd1234", "solver": {"name": "synthetic", "version": "1.0", "positions": 96},
            "limits": {"magnet_lost_pct": 2.0},
            "marks": [{"key": "magnet_lost_pct", "value": 2.6, "limit": 2.0}],
            "adopted_utc": "2026-12-29T00:00:00Z"}


@pytest.fixture()
def eu(tmp_path, monkeypatch):
    """An EU shared tree: public die PUB (L1 inherits, L2 private), closed die PRIV, selected die SEL with one public cfg."""
    monkeypatch.setattr(MA, "_DIE_ACCESS_FILE", tmp_path / "die_access.json")
    MA._CFG_VIS_CACHE.clear()
    _j(tmp_path / "die_access.json", {
        "PUB": {"visibility": "public"},
        "SEL": {"visibility": "selected", "clients": ["buyer@example.com"]},
        "PRIV": {"visibility": "private"},
    })
    root = tmp_path / "eu_shared"
    _w(root / "dies/PUB/die.yaml", "name: PUB\n")
    _w(root / "dies/PUB/L1.yaml", "name: L1\n")
    _w(root / "dies/PUB/L2.yaml", "visibility: private\nname: L2\n")
    _w(root / "dies/PRIV/die.yaml", "name: PRIV\n")
    _w(root / "dies/PRIV/C1.yaml", "name: C1\n")
    _w(root / "dies/SEL/die.yaml", "name: SEL\n")
    _w(root / "dies/SEL/S1.yaml", "visibility: public\nname: S1\n")
    _w(root / "dies/SEL/S2.yaml", "name: S2\n")
    _w(root / "materials_library.yaml", "steel: {}\n")
    _j(root / ".duty_results.json", {
        "version": 1, "updated_at": "2026-11-09T00:00:00",
        "results": {
            "PUB": {"L1": {"d1": _row("fpPUB1")}, "L2": {"d1": _row("fpPUB2")}, "GHOST": {"d1": _row("fpGHOST")}},
            "PRIV": {"C1": {"d1": _row("fpPRIV")}},
            "SEL": {"S1": {"d1": _row("fpSEL1")}, "S2": {"d1": _row("fpSEL2")}},
            "NOSUCH": {"X": {"d1": _row("fpNOSUCH")}},
        },
        "history": {"PUB": {"L1": {"d1": {"thermal": [_row("fpOLD")["thermal"]]}}}, "PRIV": {"C1": {"d1": {"thermal": []}}}},
    })
    _j(root / "end_effect_passports.json", {
        "fpPUB1": {"k_flux": 0.95}, "fpSEL1": {"k_flux": 0.94}, "fpOLD": {"k_flux": 0.9},
        "fpPRIV": {"k_flux": 0.9}, "fpPUB2": {"k_flux": 0.9}, "fpOrphan": {"k_flux": 0.9},
    })
    return root


def _build(root):
    """Build as the EU server would: ITS die_access.json (one process plays both servers in these tests)."""
    saved = MA._DIE_ACCESS_FILE
    MA._DIE_ACCESS_FILE = root.parent / "die_access.json"
    MA._CFG_VIS_CACHE.clear()
    try:
        return CM.build_all(root, catalog_path=root.parent / "nocatalog.json")
    finally:
        MA._DIE_ACCESS_FILE = saved
        MA._CFG_VIS_CACHE.clear()


# ── EU: the extracts ─────────────────────────────────────────────────────────

def test_duty_rows_only_of_mirrored_configurations(eu):
    man, ext = _build(eu)
    duty = {d: v["duty"] for d, v in ext["dies"].items() if "duty" in v}
    assert set(duty) == {"PUB", "SEL"}
    assert set(duty["PUB"]["results"]) == {"L1"}                       # L2 is private, GHOST is unattributable
    assert set(duty["SEL"]["results"]) == {"S1"}                       # S2 inherits a non-open die
    assert set(duty["PUB"]["history"]) == {"L1"}
    text = json.dumps(ext)
    for closed in ("fpPRIV", "fpPUB2", "fpSEL2", "fpGHOST", "fpNOSUCH", "PRIV", "NOSUCH"):
        assert closed not in text
    c = ext["counts"]
    assert c["mirrored"] == 2 and c["unattributed"] == 1               # GHOST
    assert c["closed"] >= 4                                            # PUB/L2, PRIV/C1, SEL/S2, NOSUCH/X
    assert man["extracts"]["id"] == ext["id"] and man["extracts"]["counts"] == c


def test_field3d_extract_keeps_only_mirrored_configurations_and_counts_every_left_out_point(eu):
    _j(eu / "field3d_points.json", {
        "PUB": {"L1": {"rated": _field3d_row()}, "L2": {"first": _field3d_row(), "second": _field3d_row()},
                "GHOST": {"old": _field3d_row()}},
        "PRIV": {"C1": {"closed": _field3d_row()}},
        "SEL": {"S1": {"open": _field3d_row()}, "S2": {"closed": _field3d_row()}},
    })
    man, ext = _build(eu)
    assert ext["v"] == CM.EXTRACT_VERSION == 1 and ext["field3d"] is True
    assert set(ext["dies"]["PUB"]["field3d"]) == {"L1"}
    assert set(ext["dies"]["SEL"]["field3d"]) == {"S1"}
    assert ext["counts"]["field3d_mirrored"] == 2
    assert ext["counts"]["field3d_left_out"] == 5
    assert "PRIV" not in json.dumps(ext) and "GHOST" not in json.dumps(ext)
    assert man["extracts"]["id"] == ext["id"]
    # The capability flag is part of the hashed extract body.
    import hashlib
    body = {key: ext[key] for key in ("dies", "passports", "field3d")}
    assert ext["id"] == hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def test_field3d_extract_has_a_separate_shape_allow_list_and_safe_tokens(eu):
    row = _field3d_row()
    row.update(adopted_by="writer@example.invalid", note="private note", history=[{"note": "old note"}],
               inputs={"file": "/srv/secret/run.json"}, unknown_text="private text")
    row["numbers"]["path"] = "/srv/secret/run.json"
    row["geometry"]["file"] = "C:/secret/model.step"
    row["materials"]["rotor"] = "buyer@example.invalid"
    row["bearings"].append("/srv/secret/bearing.json")
    row["solver"]["release"] = "/srv/secret/release"
    row["cooling"]["comment"] = "private note"
    _j(eu / "field3d_points.json", {"PUB": {"L1": {"rated": row}}})
    _man, ext = _build(eu)
    got = ext["dies"]["PUB"]["field3d"]["L1"]["rated"]
    assert set(got) <= CM.FIELD3D_KEYS
    assert got["geometry"] == {"magnet_height": 3.0}
    assert got["numbers"] == {"torque_mean_Nm": 4.0, "loss_total_W": 30.0}
    assert got["materials"] == {"magnet": "Synthetic Magnet A"}
    assert got["bearings"] == ["Synthetic Bearing A", "Synthetic Bearing B"]
    assert got["solver"]["name"] == "synthetic" and "release" not in got["solver"]
    assert got["marks"] == [{"key": "magnet_lost_pct", "value": 2.6, "limit": 2.0}]
    assert got["stored_cooling"]["outer"]["air_speed_mps"] == 10.0
    assert ext["counts"]["scrubbed"] >= 7
    text = json.dumps(ext)
    for secret in ("@example.invalid", "/srv/secret", "C:/secret", "private note", "old note"):
        assert secret not in text


def test_field3d_scrubber_keeps_bearing_positions_and_ignores_malformed_missing(eu):
    row = _field3d_row()
    row["bearings"] = ["/srv/secret/card.json", "Synthetic Bearing B"]
    row["missing"] = [{"bad": "value"}, ["bearing_card"], "bearing_card"]
    row["kind"] = {"bad": "field"}
    _j(eu / "field3d_points.json", {"PUB": {"L1": {"rated": row}}})
    _man, ext = _build(eu)
    got = ext["dies"]["PUB"]["field3d"]["L1"]["rated"]
    assert got["bearings"] == [None, "Synthetic Bearing B"]
    assert got["missing"] == ["bearing_card"] and "kind" not in got


def test_field3d_extract_keeps_only_safe_bearing_ring_rows(eu):
    row = _field3d_row()
    row["bearing_rings"] = [
        {"end": "A", "card": "Synthetic Bearing A", "inner_ring_C": 90.0, "outer_ring_C": 65.0,
         "balls_C": 78.0, "holder_C": 75.0, "shaft_seat_C": 88.0, "difference_K": 25.0,
         "path": "/srv/secret/card.json", "comment": "private note"},
        {"end": "B", "card": "/srv/secret/card.json", "inner_ring_C": 72.0, "outer_ring_C": 70.0,
         "balls_C": None, "holder_C": float("inf"), "shaft_seat_C": 71.0, "difference_K": 2.0},
        {"end": "C", "card": "invalid", "inner_ring_C": 50.0},
        {"end": "A", "card": "duplicate", "inner_ring_C": 50.0},
    ]
    _j(eu / "field3d_points.json", {"PUB": {"L1": {"rated": row}}})
    _man, ext = _build(eu)
    got = ext["dies"]["PUB"]["field3d"]["L1"]["rated"]["bearing_rings"]
    assert got == [
        {"end": "A", "card": "Synthetic Bearing A", "inner_ring_C": 90.0, "outer_ring_C": 65.0,
         "balls_C": 78.0, "holder_C": 75.0, "shaft_seat_C": 88.0, "difference_K": 25.0},
        {"end": "B", "card": None, "inner_ring_C": 72.0, "outer_ring_C": 70.0,
         "balls_C": None, "shaft_seat_C": 71.0, "difference_K": 2.0},
    ]
    assert ext["counts"]["scrubbed"] >= 5
    assert "/srv/secret" not in json.dumps(ext) and "private note" not in json.dumps(ext)


def test_field3d_missing_or_unreadable_store_is_empty_and_counted(eu):
    _man, ext = _build(eu)
    assert ext["field3d"] is True and ext["counts"]["field3d_mirrored"] == 0
    assert ext["counts"]["field3d_left_out"] == 0
    _w(eu / "field3d_points.json", "{broken")
    man, ext = _build(eu)
    assert ext["counts"]["unreadable"] == 1 and man["skipped_unreadable"] >= 1
    assert all("field3d" not in value for value in ext["dies"].values())


def test_field3d_assumptions_copy_fixed_facts_only_and_filter_parts(eu):
    row = _field3d_row()
    row["assumed"] = [
        {"what": "sheet_resistivity", "value": 5.5e-7, "source": "private administrator note",
         "parts": ["stator", "rotor"]},
        {"what": "inside_air_film", "value": None, "source": "/srv/secret/note", "parts": ["end A"]},
        {"what": "unknown_fact", "value": 3.0, "unit": "secret"},
        {"what": "seat_resistance", "value": float("inf"), "parts": ["ok"]},
        {"what": "holder_geometry", "value": None, "parts": ["x" * 41, "safe"]},
    ]
    _j(eu / "field3d_points.json", {"PUB": {"L1": {"rated": row}}})
    _man, ext = _build(eu)
    got = ext["dies"]["PUB"]["field3d"]["L1"]["rated"]["assumed"]
    assert got == [
        {"what": "holder_geometry", "value": None, "unit": None, "parts": ["safe"]},
        {"what": "inside_air_film", "value": None, "unit": "W/(m2 K)", "parts": ["end A"]},
        {"what": "sheet_resistivity", "value": 5.5e-7, "unit": "Ohm m", "parts": ["rotor", "stator"]},
    ]
    assert "private administrator note" not in json.dumps(ext)
    assert "/srv/secret" not in json.dumps(ext)


def test_field3d_missing_allowlist_matches_point_results():
    from motor_ai_sim.field3d import point_results
    assert CM.FIELD3D_MISSING == point_results.KNOWN_MISSING
    assert CM.FIELD3D_ASSUMED_UNITS == point_results.KNOWN_ASSUMED


def test_field3d_assumptions_reject_malformed_values_and_canonicalize_units(eu):
    row = _field3d_row()
    row["assumed"] = [
        {"what": ["sheet_resistivity"], "value": 1.0},
        {"what": {"inside_air_film": True}, "value": 1.0},
        {"what": "inside_air_faces", "value": True, "unit": "wrong"},
        {"what": "sheet_resistivity", "value": float("nan"), "unit": "wrong"},
        {"what": "seat_resistance", "value": 1.0, "unit": "free text", "parts": ["x@y", "C:/secret", "a" * 40]},
        {"what": "inside_air_film", "value": 1.0, "unit": "bogus", "parts": ["a" * 41]},
    ]
    _j(eu / "field3d_points.json", {"PUB": {"L1": {"rated": row}}})
    _man, ext = _build(eu)
    got = ext["dies"]["PUB"]["field3d"]["L1"]["rated"]["assumed"]
    assert got == [
        {"what": "inside_air_film", "value": 1.0, "unit": "W/(m2 K)", "parts": []},
        {"what": "seat_resistance", "value": 1.0, "unit": "m2 K/W", "parts": ["aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"]},
    ]


def test_end_effect_entries_follow_the_fingerprints_of_mirrored_rows(eu):
    _man, ext = _build(eu)
    assert set(ext["passports"]) == {"fpPUB1", "fpSEL1", "fpOLD"}      # history rows count: they are mirrored rows
    assert ext["counts"]["passports_mirrored"] == 3 and ext["counts"]["passports_left_out"] == 3
    # a fingerprint named by a mirrored configuration's passport file is attributable too
    _j(eu / "passports/PUB/L1.json", {"end_effect": {"geometry_fingerprint": "fpOrphan"}})
    _j(eu / "passports/PRIV/C1.json", {"end_effect": {"geometry_fingerprint": "fpPRIV"}})
    _man, ext = _build(eu)
    assert "fpOrphan" in ext["passports"] and "fpPRIV" not in ext["passports"]


def test_die_access_only_public_and_never_with_clients(eu):
    _man, ext = _build(eu)
    assert ext["dies"]["PUB"]["access"] == {"visibility": "public", "clients": []}
    assert "access" not in ext["dies"]["SEL"]                          # selected: its client e-mails never cross
    assert "buyer@example.com" not in json.dumps(ext)
    assert "PRIV" not in ext["dies"]
    assert ext["counts"]["access"] == 1


def test_public_die_without_rows_still_gets_its_access_entry(eu):
    _j(eu / ".duty_results.json", {"version": 1, "results": {}, "history": {}})
    _man, ext = _build(eu)
    assert ext["dies"] == {"PUB": {"access": {"visibility": "public", "clients": []}}}


def test_unreadable_or_corrupt_store_is_counted_not_a_crash(eu):
    (eu / ".duty_results.json").write_text("{not json", encoding="utf-8")
    man, ext = _build(eu)
    assert all("duty" not in v for v in ext["dies"].values())
    assert ext["counts"]["unreadable"] == 1 and man["skipped_unreadable"] >= 1
    (eu / ".duty_results.json").write_text("[1, 2]", encoding="utf-8")   # valid JSON, wrong shape: unattributable
    _man, ext = _build(eu)
    assert ext["counts"]["unattributed"] >= 1 and all("duty" not in v for v in ext["dies"].values())


def test_unreadable_bak_files_are_skipped_not_fatal(eu, monkeypatch):
    """11-09: root-owned unreadable ``*.bak*`` files in a die folder crashed the build."""
    for name in ("L1.yaml.bak-20261030-liner", "die.yaml.bak", ".duty_results.json.bak"):
        _w(eu / "dies/PUB" / name, "old")
    _w(eu / "end_effect_passports.json.bak-20260924", "old")
    real_stat, real_is_file = Path.stat, Path.is_file

    def deny(self, *a, **k):
        if ".bak" in self.name:
            raise PermissionError(13, "Permission denied", str(self))
        return real_stat(self, *a, **k)

    monkeypatch.setattr(Path, "stat", deny)
    monkeypatch.setattr(Path, "is_file", lambda self: (_ for _ in ()).throw(PermissionError(13, "denied"))
                        if ".bak" in self.name else real_is_file(self))
    man, ext = _build(eu)
    assert not any(".bak" in k for k in man["files"])
    assert "dies/PUB/L1.yaml" in man["files"] and "PUB" in ext["dies"]


def test_the_manifest_that_leaves_eu_names_no_closed_die_or_file(eu):
    """B1: US stores the manifest on disk, so it carries counts and HMACs only - never a die / file name of a closed motor."""
    man, ext = _build(eu)
    assert {d["die"] for d in man["excluded_dies"]} == {"PRIV"}            # EU's own dry-run report still names them
    pub = CM.public_manifest(man, secret="k" * 40)
    blob = json.dumps({"m": pub, "e": ext})
    assert "PRIV" not in blob and "C1" not in blob
    for k in ("excluded_dies", "excluded_files", "skipped_unreadable_paths"):
        assert k not in pub
    assert pub["excluded_dies_count"] == 1 and pub["excluded_files_count"] >= 0
    assert pub["excluded_die_hmacs"] == [CM.die_hmac("PRIV", "k" * 40)] and "PRIV" not in pub["excluded_die_hmacs"][0]
    assert CM.die_hmac("PRIV", "k" * 40) != CM.die_hmac("PRIV", "j" * 40) and CM.die_hmac("PRIV", "") == ""
    assert set(pub["files"]) == set(man["files"])


def test_extracts_pass_only_allow_listed_text_and_plain_data(eu):
    """M8: strings cross only under allow-listed keys (and as short plain tokens); numbers / booleans / null / containers are
    data; free text, names, paths, who-did-it keys and passport admin notes never cross."""
    _j(eu / ".duty_results.json", {"results": {"PUB": {"L1": {"d1": {
        "thermal": {"kind": "thermal", "geometry_fingerprint": "fpPUB1", "t_max": 90.0, "mode": "steady",
                    "source": "C:/Users/x/run.json", "notes": ["see mail from boss@example.com"], "note": "admin remark",
                    "owner": "x@example.com", "reason": "free text a customer typed", "comment_x": "hello",
                    "nested": {"path": "/srv/motres/x", "keep": 1, "file_ref": "run_final.json", "label": "24 kHz",
                               "warning": "text under an unlisted key", "state": "ok", "flag": "a/b"},
                    "components": {"winding": {"avg": 1.5, "max": 2.0}, "bad key with spaces": {"avg": 3}},
                    "series": [1.0, 2.0, None, True]},
        "em_run": {"computed_at": "2026-11-09T10:00:00", "numbers": {"T_avg_Nm": 1.2}, "text": {"drive": "voltage", "x": "alice@example.com"}},
        "mystery_kind": {"x": 1}}}}}, "history": {}})
    _j(eu / "end_effect_passports.json", {"fpPUB1": {
        "k_flux": 0.95, "machine": "24s/28p OD 85", "fidelity": "quick (n_stack=4, 3-point L-sweep)",
        "note": "adopted by the owner", "source": "/srv/motres/run/stage_a.json", "mesh": {"h": 1, "path": "x"},
        "materials": {"stator": "M270-35A", "magnet": "mail me at a@b.com"}, "extra_key": 1}})
    _man, ext = _build(eu)
    row = ext["dies"]["PUB"]["duty"]["results"]["L1"]["d1"]
    assert set(row) == {"thermal", "em_run"}                               # an unknown kind is dropped
    t = row["thermal"]
    assert t["t_max"] == 90.0 and t["mode"] == "steady" and t["kind"] == "thermal" and t["series"] == [1.0, 2.0, None, True]
    assert t["nested"] == {"keep": 1, "state": "ok"}                       # text under unlisted keys and a/b (not a token) gone
    assert t["components"] == {"winding": {"avg": 1.5, "max": 2.0}, "bad key with spaces": {"avg": 3}}   # data-labelled numbers cross
    assert not ({"source", "notes", "note", "owner", "reason", "comment_x"} & set(t))
    assert row["em_run"]["text"] == {"drive": "voltage"} and row["em_run"]["numbers"] == {"T_avg_Nm": 1.2}
    assert ext["passports"]["fpPUB1"] == {"k_flux": 0.95, "machine": "24s/28p OD 85",
                                          "fidelity": "quick (n_stack=4, 3-point L-sweep)", "mesh": {"h": 1},
                                          "materials": {"stator": "M270-35A"}}
    blob = json.dumps(ext)
    for leak in ("boss@", "admin remark", "adopted by the owner", "run.json", "/srv/motres", "run_final.json", "alice@",
                 "customer typed", "a@b.com", "unlisted key", "24 kHz"):
        assert leak not in blob
    assert ext["counts"]["scrubbed"] >= 14 and ext["counts"]["unknown_kind"] == 1


def test_real_compact_rows_keep_their_numbers_and_lose_their_free_text():
    """The schema stays in step with the code that writes the rows: real ``duty_results`` compact output."""
    from motor_ai_sim import duty_results as DR
    row = DR.compact_em_run({"computed_at": "2026-11-09T10:00:00", "geo_fingerprint": "abc123", "rpm": 6000.0,
                             "summary": {"T_avg_Nm": 1.25, "P_in_W": 900.0, "label": "alice's run"}})
    counts: dict = {}
    out = CM.clean_cfg_rows({"d": {"em_run": row}}, counts)["d"]["em_run"]
    assert out["numbers"]["T_avg_Nm"] == 1.25 and out["numbers"]["rpm"] == 6000.0
    assert out["geometry_fingerprint"] == "abc123" and out["computed_at"] == "2026-11-09T10:00:00"
    pwm = DR.compact_pwm({"source": "C:/Users/x/pwm_case.json", "notes": ["hello bob@example.com"],
                          "cases": [{"label": "bob's case", "note": "text", "T_em_Nm": 1.1}]})
    out = CM.clean_cfg_rows({"d": {"pwm": pwm}}, counts)["d"]["pwm"]
    blob = json.dumps(out)
    assert "pwm_case" not in blob and "bob" not in blob and "hello" not in blob


# ── US: plan / apply / merge ─────────────────────────────────────────────────

@pytest.fixture()
def us(tmp_path, monkeypatch):
    root = tmp_path / "us_shared"
    root.mkdir()
    monkeypatch.setattr(MA, "_DIE_ACCESS_FILE", tmp_path / "us_die_access.json")
    state = tmp_path / "state.json"
    monkeypatch.setenv(MI.ENV_STATE, str(state))
    monkeypatch.setenv("MOTRES_PEER_HMAC_SECRET", "s" * 40)              # the HMAC of excluded die names (EU and US share it)
    return {"root": root, "state": state, "tmp": tmp_path, "mp": monkeypatch}


def _rsync(eu_root: Path, us_root: Path, plan: dict) -> None:
    """What ``rsync --files-from`` does: copy the listed files from the EU tree."""
    for rel in plan["fetch"]:
        dst = us_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(eu_root / rel, dst)


def _wire(man, ext):
    """What US receives: the PUBLIC manifest (no closed names) and the extracts, as JSON."""
    return json.loads(json.dumps(CM.public_manifest(man))), json.loads(json.dumps(ext))


def _round(eu_root, us_env, *, init=False, extracts=True, prune=False):
    man, ext = _wire(*_build(eu_root))
    st = MI.load_state()
    plan = MI.make_plan(man, us_env["root"], st, init=init, prune=prune)
    if plan["refuse"]:
        return man, ext, plan, None
    _rsync(eu_root, us_env["root"], plan)
    rep = MI.apply_plan(man, ext if extracts else None, plan, us_env["root"], st, prune_leftovers=plan["prune_files"],
                        prune_stores=plan["prune_stores"])
    return man, ext, plan, rep


def test_first_run_needs_init(eu, us):
    man, _ext = _build(eu)
    plan = MI.make_plan(man, us["root"], MI.load_state())
    assert plan["refuse"]["code"] == MI.EXIT_INIT and plan["fetch"] == []


def test_full_round_installs_files_and_merges_extracts(eu, us):
    man, ext, plan, rep = _round(eu, us, init=True)
    assert rep["bad"] == [] and rep["fetched_ok"] == len(man["files"])
    root = us["root"]
    assert (root / "dies/PUB/L1.yaml").is_file() and not (root / "dies/PRIV").exists()
    duty = json.loads((root / ".duty_results.json").read_text(encoding="utf-8"))
    assert set(duty["results"]) == {"PUB", "SEL"} and set(duty["results"]["PUB"]) == {"L1"}
    assert json.loads((root / "end_effect_passports.json").read_text(encoding="utf-8")).keys() == {"fpPUB1", "fpSEL1", "fpOLD"}
    assert MA.get_die_access("PUB") == {"visibility": "public", "clients": []}
    assert MA.get_die_access("SEL")["visibility"] == "private"          # US default, no client list
    # second round: in sync, nothing to fetch or delete
    _man2, _e2, plan2, _r2 = _round(eu, us)
    assert plan2["refuse"] is None and plan2["fetch"] == [] and plan2["delete"] == []


def test_local_edit_refuses_and_touches_nothing(eu, us):
    _round(eu, us, init=True)
    (us["root"] / "dies/PUB/L1.yaml").write_text("name: edited on US\n", encoding="utf-8")
    _w(eu / "materials_library.yaml", "steel: {new: 1}\n")               # EU moved on meanwhile
    _man, _ext, plan, rep = _round(eu, us)
    assert rep is None and plan["refuse"]["code"] == MI.EXIT_EDITS and plan["fetch"] == []
    assert plan["edits"] == [{"path": "dies/PUB/L1.yaml", "why": "changed on US"}]
    assert (us["root"] / "materials_library.yaml").read_text(encoding="utf-8") == "steel: {}\n"
    (us["root"] / "dies/PUB/L1.yaml").unlink()                          # a removed mirrored file is an edit too
    assert MI.make_plan(CM.build(eu, catalog_path=eu.parent / "n.json"), us["root"], MI.load_state())["edits"][0]["why"] \
        == "removed or unreadable on US"


def test_unmanaged_file_colliding_with_a_mirrored_path_is_refused(eu, us):
    _w(us["root"] / "dies/PUB/L1.yaml", "name: somebody else's\n")
    _man, _ext, plan, rep = _round(eu, us, init=False) if False else (None, None, None, None)
    man, _ = _build(eu)
    MI.save_state({"files": {}, "extracts": {}})                         # initialised, but this file is not the mirror's
    plan = MI.make_plan(man, us["root"], MI.load_state())
    assert plan["refuse"]["code"] == MI.EXIT_EDITS and plan["collisions"][0]["path"] == "dies/PUB/L1.yaml"


def test_die_that_stops_being_public_is_removed_everywhere_but_us_local_dies_stay(eu, us):
    _w(us["root"] / "dies/CUSTOMER/die.yaml", "name: lives on US\n")      # a closed motor of a US account: not the mirror's
    _j(us["root"] / ".duty_results.json", {"version": 1, "results": {"CUSTOMER": {"C": {"d": {}}}}, "history": {}})
    MA.set_die_access("CUSTOMER", visibility="selected", clients=["us.owner@example.com"])
    _round(eu, us, init=True)
    assert "CUSTOMER" in json.loads((us["root"] / ".duty_results.json").read_text(encoding="utf-8"))["results"]
    _j(eu.parent / "die_access.json", {})                                # EU: PUB is closed again
    (eu / "dies/PUB/L1.yaml").write_text("visibility: private\nname: L1\n", encoding="utf-8")
    _man, ext, plan, rep = _round(eu, us)
    assert "dies/PUB/die.yaml" in plan["delete"] and rep["bad"] == []
    root = us["root"]
    assert not (root / "dies/PUB").exists()                              # emptied directories are pruned
    duty = json.loads((root / ".duty_results.json").read_text(encoding="utf-8"))
    assert "PUB" not in duty["results"] and "PUB" not in duty["history"]
    assert "CUSTOMER" in duty["results"] and (root / "dies/CUSTOMER/die.yaml").is_file()
    assert MA.get_die_access("CUSTOMER")["clients"] == ["us.owner@example.com"]
    assert MA.get_die_access("PUB")["visibility"] == "private"
    assert "fpPUB1" not in json.loads((root / "end_effect_passports.json").read_text(encoding="utf-8"))


def test_unsafe_manifest_paths_are_dropped(us):
    man = {"root_id": "x", "files": {
        "../etc/passwd": {"sha256": "a" * 64, "bytes": 1}, "/abs/x.yaml": {"sha256": "a" * 64, "bytes": 1},
        "dies/../../x": {"sha256": "a" * 64, "bytes": 1}, "projects/p/project.json": {"sha256": "a" * 64, "bytes": 1},
        "dies\\x\\die.yaml": {"sha256": "a" * 64, "bytes": 1}, "dies/OK/die.yaml": {"sha256": "short", "bytes": 1},
        "materials_library.yaml": {"sha256": "b" * 64, "bytes": 3}}}
    files, dropped = MI.clean_manifest_files(man)
    assert list(files) == ["materials_library.yaml"] and dropped == 6


def test_corrupt_us_store_is_never_overwritten(eu, us):
    _w(us["root"] / ".duty_results.json", "{corrupt")
    man, ext = _build(eu)
    with pytest.raises(MI.MirrorError):
        MI.merge_extracts(json.loads(json.dumps(ext)), {}, us["root"])
    assert (us["root"] / ".duty_results.json").read_text(encoding="utf-8") == "{corrupt"


def test_wrong_fetch_is_reported_and_refetched_next_time(eu, us):
    man, ext = _build(eu)
    man, ext = json.loads(json.dumps(man)), json.loads(json.dumps(ext))
    st = MI.load_state()
    plan = MI.make_plan(man, us["root"], st, init=True)
    _rsync(eu, us["root"], plan)
    (us["root"] / "materials_library.yaml").write_text("EU changed it mid-sync\n", encoding="utf-8")
    rep = MI.apply_plan(man, ext, plan, us["root"], st)
    assert rep["bad"] == ["materials_library.yaml"]
    plan2 = MI.make_plan(man, us["root"], MI.load_state())                # not an "edit": the job wrote it itself
    assert plan2["refuse"] is None and plan2["fetch"] == ["materials_library.yaml"]


def test_leftovers_of_excluded_dies_are_found_by_hmac_listed_and_pruned_on_request(eu, us):
    root = us["root"]
    _w(root / "dies/PRIV/die.yaml", "name: hand copy from before the job existed\n")
    _w(root / "dies/PRIV/C1.yaml", "name: C1\n")
    _w(root / "passports/PRIV/C1.json", "{}")
    _w(root / "cad/PRIV/C1/manifest.json", "{}")
    _w(root / "dies/CUSTOMER/die.yaml", "name: lives on US\n")           # US-local: EU never heard of it
    man, _ext, plan, rep = _round(eu, us, init=True)
    assert "PRIV" not in json.dumps(man)                                   # US was told no name ...
    assert sorted(plan["leftovers"]) == ["cad/PRIV/C1/manifest.json", "dies/PRIV/C1.yaml", "dies/PRIV/die.yaml",
                                         "passports/PRIV/C1.json"]         # ... and still finds its own copy by HMAC
    assert (root / "dies/PRIV/die.yaml").exists()                          # listed, not deleted
    _man, _ext, plan, rep = _round(eu, us, prune=True)
    assert rep["leftovers_removed"] == 4 and rep["failed"] == []
    assert not (root / "dies/PRIV").exists() and not (root / "passports/PRIV").exists() and not (root / "cad/PRIV").exists()
    assert (root / "dies/CUSTOMER/die.yaml").is_file()


def test_init_removes_closed_dies_from_the_three_stores_but_keeps_us_local_dies(eu, us):
    """H4: a hand copy left rows of closed dies in the US stores; --init removes them, US-local dies stay."""
    root = us["root"]
    _w(root / "dies/PRIV/die.yaml", "name: PRIV\n")                       # hand copy of a closed die (HMAC-excluded)
    _w(root / "dies/CUSTOMER/die.yaml", "name: lives on US\n")           # a closed motor of a US account
    _j(root / ".duty_results.json", {"version": 1, "results": {
        "PRIV": {"C1": {"d": {"thermal": {"geometry_fingerprint": "fpPRIV"}}}},
        "CUSTOMER": {"X": {"d": {"thermal": {"geometry_fingerprint": "fpCUST"}}}},
        "STALE": {"Y": {"d": {"thermal": {"geometry_fingerprint": "fpSTALE"}}}}},          # no folder on US at all
        "history": {"PRIV": {"C1": {}}}})
    _j(root / "end_effect_passports.json", {"fpPRIV": {"k_flux": 0.9}, "fpCUST": {"k_flux": 0.9}, "fpSTALE": {"k_flux": 0.9},
                                              "fpOther": {"k_flux": 0.9}})
    _j(us["tmp"] / "us_die_access.json", {"PRIV": {"visibility": "public", "clients": []},
                                           "CUSTOMER": {"visibility": "selected", "clients": ["us.owner@example.com"]},
                                           "STALE": {"visibility": "public", "clients": []}})
    _round(eu, us, init=True)
    duty = json.loads((root / ".duty_results.json").read_text(encoding="utf-8"))
    assert set(duty["results"]) == {"PUB", "SEL", "CUSTOMER"} and "PRIV" not in duty["history"]
    assert set(json.loads((root / "end_effect_passports.json").read_text(encoding="utf-8"))) == \
        {"fpPUB1", "fpSEL1", "fpOLD", "fpCUST", "fpOther"}                 # only entries named by the removed rows go
    acc = json.loads((us["tmp"] / "us_die_access.json").read_text(encoding="utf-8"))
    assert set(acc) == {"PUB", "CUSTOMER", "STALE"}                         # PRIV (HMAC match) goes; STALE has no folder but no
    assert acc["CUSTOMER"]["clients"] == ["us.owner@example.com"]          # HMAC match either: die_access is never deleted for that
    assert (root / "dies/PRIV/die.yaml").exists()                          # files go only with --prune-leftovers


def test_a_failed_delete_is_reported_kept_in_the_state_and_retried(eu, us, monkeypatch):
    """B3: a de-published die whose file cannot be removed must not pass silently."""
    _round(eu, us, init=True)
    _j(eu.parent / "die_access.json", {})                                   # EU: PUB is closed again
    (eu / "dies/PUB/L1.yaml").write_text("visibility: private\nname: L1\n", encoding="utf-8")
    real_unlink = Path.unlink

    def deny(self, *a, **k):
        if self.name == "die.yaml":
            raise PermissionError(13, "Permission denied", str(self))
        return real_unlink(self, *a, **k)
    monkeypatch.setattr(Path, "unlink", deny)
    _man, _ext, plan, rep = _round(eu, us)
    assert rep["failed"] == ["dies/PUB/die.yaml"] and (us["root"] / "dies/PUB/die.yaml").exists()
    assert "dies/PUB/die.yaml" in MI.load_state()["files"]                  # still the mirror's: retried, not forgotten
    monkeypatch.setattr(Path, "unlink", real_unlink)
    _man, _ext, plan, rep = _round(eu, us)
    assert rep["failed"] == [] and not (us["root"] / "dies/PUB").exists()
    assert "dies/PUB/die.yaml" not in MI.load_state()["files"]


def test_corrupt_die_access_is_never_overwritten(eu, us):
    """H5."""
    (us["tmp"] / "us_die_access.json").write_text("{corrupt", encoding="utf-8")
    _man, ext = _wire(*_build(eu))
    with pytest.raises(MI.MirrorError):
        MI.merge_extracts(ext, {}, us["root"])
    assert (us["tmp"] / "us_die_access.json").read_text(encoding="utf-8") == "{corrupt"
    (us["tmp"] / "us_die_access.json").write_text("[1]", encoding="utf-8")        # valid JSON, wrong shape
    with pytest.raises(MI.MirrorError):
        MI.merge_extracts(ext, {}, us["root"])


def test_die_access_merge_holds_the_lock_the_api_writer_takes(eu, us):
    """H5: the mirror's read-modify-write of die_access.json excludes the API's writer (same lock object)."""
    import threading
    _man, ext = _wire(*_build(eu))
    done = threading.Event()
    with MA._DA_LOCK:                                                      # "the API" is writing right now
        th = threading.Thread(target=lambda: (MI.merge_extracts(ext, {}, us["root"]), done.set()), daemon=True)
        th.start()
        assert not done.wait(0.5)                                          # the merge waits for the writer ...
    assert done.wait(10)                                                   # ... and goes on when it is released
    th.join(5)
    assert MA.get_die_access("PUB")["visibility"] == "public"


def test_plan_command_refuses_outside_a_us_server(monkeypatch):
    for k in ("MOTRES_REGION", "MOTRES_PEER_URL", "MOTRES_PEER_HMAC_SECRET"):
        monkeypatch.delenv(k, raising=False)
    assert MI.main(["plan"]) == MI.EXIT_MODE


def test_leftovers_are_also_found_under_passports_and_cad_alone(eu, us):
    """H4: a closed die that exists only as passports/<die> or cad/<die> on US (no dies/<die>) is matched by its HMAC too."""
    root = us["root"]
    _w(root / "passports/PRIV/C1.json", "{}")
    _w(root / "cad/PRIV/C1/manifest.json", "{}")
    _w(root / "passports/OURS/X.json", "{}")                               # unknown to EU: US-local, never named
    _man, _ext, plan, _rep = _round(eu, us, init=True)
    assert sorted(plan["leftovers"]) == ["cad/PRIV/C1/manifest.json", "passports/PRIV/C1.json"]
    _man, _ext, plan, rep = _round(eu, us, prune=True)
    assert rep["leftovers_removed"] == 2 and not (root / "passports/PRIV").exists() and not (root / "cad/PRIV").exists()
    assert (root / "passports/OURS/X.json").is_file()


def test_a_listing_error_raises_and_never_reads_as_no_local_dies(eu, us, monkeypatch):
    """New medium: an unreadable dies/ folder used to list as [] and --init then deleted US-local dies from all three stores."""
    root = us["root"]
    _w(root / "dies/CUSTOMER/die.yaml", "name: lives on US\n")
    _j(root / ".duty_results.json", {"version": 1, "results": {"CUSTOMER": {"X": {"d": {"thermal": {"t": 1}}}}}, "history": {}})
    _j(root / "end_effect_passports.json", {"fpCUST": {"k_flux": 0.9}})
    _j(us["tmp"] / "us_die_access.json", {"CUSTOMER": {"visibility": "selected", "clients": ["us.owner@example.com"]}})
    stores = {n: (root / n).read_text(encoding="utf-8") for n in (".duty_results.json", "end_effect_passports.json")}
    acc_before = (us["tmp"] / "us_die_access.json").read_text(encoding="utf-8")
    real_iterdir = Path.iterdir

    def broken(self):
        if self.name == "dies":
            raise PermissionError(13, "Permission denied", str(self))
        return real_iterdir(self)
    man, ext = _wire(*_build(eu))                                           # EU builds first, with a working filesystem
    monkeypatch.setattr(Path, "iterdir", broken)
    with pytest.raises(MI.MirrorError):
        MI._die_dirs(root)
    with pytest.raises(MI.MirrorError):
        MI.make_plan(man, root, MI.load_state(), init=True)                # the plan stops instead of guessing
    with pytest.raises(MI.MirrorError):
        MI.merge_extracts(ext, {}, root, manifest=man)                     # so does the merge, before touching any store
    monkeypatch.setattr(Path, "iterdir", real_iterdir)
    assert {n: (root / n).read_text(encoding="utf-8") for n in stores} == stores
    assert (us["tmp"] / "us_die_access.json").read_text(encoding="utf-8") == acc_before
    assert MI._dir_names(root, "cad") == []                                # a folder that does not exist is simply empty


def test_a_merge_failure_after_deletions_keeps_the_state_and_the_next_run_goes_on(eu, us):
    """New medium: the state used to stay unsaved when the merge failed after files were deleted, so every later run
    refused with 'removed on US' (exit 2).  Now the file state is saved first and the failure is reported."""
    _round(eu, us, init=True)
    _j(eu.parent / "die_access.json", {})                                   # EU: PUB is closed again
    (eu / "dies/PUB/L1.yaml").write_text("visibility: private\nname: L1\n", encoding="utf-8")
    good = (us["tmp"] / "us_die_access.json").read_text(encoding="utf-8")
    (us["tmp"] / "us_die_access.json").write_text("{corrupt", encoding="utf-8")
    _man, _ext, plan, rep = _round(eu, us)
    assert not (us["root"] / "dies/PUB").exists()                           # the deletion happened
    assert rep["failed"] and rep["failed"][0].startswith("extracts:") and rep["extracts"].get("error")
    assert "dies/PUB/die.yaml" not in MI.load_state()["files"]              # ... and the state knows it
    assert (us["tmp"] / "us_die_access.json").read_text(encoding="utf-8") == "{corrupt"
    (us["tmp"] / "us_die_access.json").write_text(good, encoding="utf-8")   # somebody repairs the store
    _man, _ext, plan, rep = _round(eu, us)
    assert plan["refuse"] is None and rep["failed"] == []                    # no 'local edits' refusal, the merge now succeeds
    assert MA.get_die_access("PUB")["visibility"] == "private"


def test_safe_rel_rejects_control_characters():
    assert MI.safe_rel("dies/PUB/die.yaml") == "dies/PUB/die.yaml"
    for bad in ("dies/PUB/die.yaml\n", "dies/PUB\n/x.yaml", "dies/PUB/a\rb.yaml", "dies/PUB/a\tb.yaml", "dies/PUB/a\x7fb.yaml",
                "materials_library.yaml\n"):
        assert MI.safe_rel(bad) is None
    files, dropped = MI.clean_manifest_files({"files": {"dies/PUB/a\nb.yaml": {"sha256": "a" * 64, "bytes": 1}}})
    assert files == {} and dropped == 1


REAL_STYLE_DUTIES = ["peak 1x9 mm", "rated 120\u0421 wire 80C NdFeB", "\u043d\u043e\u043c\u0438\u043d\u0430\u043b 6000 \u043e\u0431/\u043c\u0438\u043d",
                     "cruise 85 \u00b0C coil", "S1 (continuous) 40\u00b0C"]


def test_real_style_duty_names_cross_and_only_bad_ones_are_counted(eu):
    """Names have spaces, Cyrillic letters and degree signs; they already cross in the mirrored configuration files.  Only a
    name that looks like an e-mail / path / file name, has control characters or is too long is refused (and counted)."""
    rows = {name: {"thermal": {"kind": "thermal", "geometry_fingerprint": "fpPUB1", "t_max": 90.0 + i,
                               "components": {"magnet \u0421": {"avg": 1.0}, "winding 120 \u00b0C": {"avg": 2.0}}}}
            for i, name in enumerate(REAL_STYLE_DUTIES)}
    bad = {"mail me@example.com": {"thermal": {"t_max": 1}}, "C:/Users/x/duty": {"thermal": {"t_max": 2}},
           "duty.json": {"thermal": {"t_max": 3}}, "x" * 121: {"thermal": {"t_max": 4}}, "line\nbreak": {"thermal": {"t_max": 5}}}
    _j(eu / ".duty_results.json", {"results": {"PUB": {"L1": {**rows, **bad}}}, "history": {}})
    _man, ext = _build(eu)
    got = ext["dies"]["PUB"]["duty"]["results"]["L1"]
    assert set(got) == set(REAL_STYLE_DUTIES)                              # none of the real-style names is lost
    for i, name in enumerate(REAL_STYLE_DUTIES):
        assert got[name]["thermal"]["t_max"] == 90.0 + i
        assert got[name]["thermal"]["components"] == {"magnet \u0421": {"avg": 1.0}, "winding 120 \u00b0C": {"avg": 2.0}}
    assert ext["counts"]["unattributed"] == 5 and ext["counts"]["mirrored"] == 1       # the five refused names are counted
    blob = json.dumps(ext, ensure_ascii=False)
    for leak in ("me@example.com", "C:/Users", "duty.json", "line\nbreak"):
        assert leak not in blob


def test_name_ok_rules():
    assert CM.name_ok("peak 1x9 mm") and CM.name_ok("rated 120\u0421 wire 80C NdFeB") and CM.name_ok("85 \u00b0C") and CM.name_ok("a" * 120)
    for bad in ("", "a" * 121, "x\ty", "x\x00y", "a@b.com", "/srv/motres/x", "C:\\Users\\x", "run.json", 5, None):
        assert not CM.name_ok(bad)


def test_the_linkage_of_the_coils_crosses_as_two_numbers():
    """The second server works out the same factor from ``link_end_length_mm`` alone; the check with its reasons stays on EU."""
    counts = {}
    entry = {"k_flux": 0.95, "k_link": 0.913, "link_end_length_mm": 4.2,
             "linkage": {"passed": False, "reason": "the ends touch at 12 mm", "rows_mm": [12, 24]}}
    assert CM.clean_passport(entry, counts) == {"k_flux": 0.95, "k_link": 0.913, "link_end_length_mm": 4.2}
    assert counts["scrubbed"] == 1
    assert CM.clean_passport({"k_link": "free text", "link_end_length_mm": "C:/x"}, {}) == {}
