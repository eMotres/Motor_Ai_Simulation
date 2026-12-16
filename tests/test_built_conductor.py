"""The built conductor of a configuration (owner 2026-12-15, through the coordinator): computed with a rectangular conductor, built with
round wire of the same copper area.

Pinned: the marker is accepted only for a rectangular model and a round area within 1 %; the designation shown switches F -> R while the
model designation (what results are stamped with) stays F; the production specification shows the round diameter with the line
"computed with an equal-area rectangular conductor a x b mm"; build signatures and the geometry fingerprint do not move; a marker that no
longer matches the model is not applied; only an admin / engineer sets it, every change is a history row.  Synthetic data only."""
from __future__ import annotations

import copy
import math

import pytest
import yaml
from fastapi import HTTPException

from motor_ai_sim import built_conductor as BC
from motor_ai_sim import motor_designation as MD

GEO = {"num_slots": 12, "num_poles": 14, "stator_diameter": 80, "motor_length": 12, "wire_width": 0.4, "wire_height": 0.49,
       "num_wires_per_slot": 60, "air_gap": 0.5}
D_OK = round(math.sqrt(4 * 0.4 * 0.49 / math.pi), 2)          # 0.50 mm: +0.2 % copper area


def _docs(marker=None):
    die = {"geometry": dict(GEO)}
    cfg = {"winding": {"connection": "4S", "star_delta": "star", "n_parallel": 1}, "materials": {"slot": "copper"},
           "duties": [{"name": "rated", "rpm": 3000, "result": {"build_sig": "abc", "designation": "x"}}]}
    if marker is not None:
        cfg[BC.KEY] = marker
    return die, cfg


def test_check_allows_only_an_equal_area_round_wire():
    assert BC.check("round", D_OK, GEO) == {"shape": "round", "diameter_mm": D_OK}
    with pytest.raises(ValueError, match="copper area"):
        BC.check("round", 0.53, GEO)                                    # +12 %
    with pytest.raises(ValueError, match="already round"):
        BC.check("round", 0.5, {**GEO, "wire_width": 0.45, "wire_height": 0.45})
    with pytest.raises(ValueError, match="no modelled conductor"):
        BC.check("round", 0.5, {"num_slots": 12})
    with pytest.raises(ValueError, match="shape"):
        BC.check("hexagon", 0.5, GEO)


def test_designation_switches_f_to_r_and_the_model_name_stays():
    die, cfg = _docs()
    plain = MD.describe("CIANO14 80_12", die, cfg, library={})
    assert " " in plain["designation"] and "F4S" in plain["designation"] and "built" not in plain
    die, cfg = _docs({"shape": "round", "diameter_mm": D_OK})
    out = MD.describe("CIANO14 80_12", die, cfg, library={})
    assert out["designation"] == plain["designation"]                  # results keep the name they were computed for
    assert out["built"]["designation"] == plain["designation"].replace("F4S", "R4S")
    assert MD.display_designation(out) == out["built"]["designation"] and MD.display_designation(plain) == plain["designation"]
    assert "0.4 x 0.49 mm" in out["built"]["note"]["en"] and "Ø0.5 mm" in out["built"]["note"]["en"] and out["built"]["note"]["zh"]
    cat = MD.catalog_fields("CIANO14 80_12", die, cfg, library={})
    assert cat["designation"] == out["built"]["designation"] and cat["model_designation"] == plain["designation"] and cat["built_note"]


def test_a_marker_that_no_longer_matches_is_not_applied():
    die, cfg = _docs({"shape": "round", "diameter_mm": D_OK})
    die["geometry"]["wire_height"] = 0.6                               # the model changed after the marker was set
    out = MD.describe("CIANO14 80_12", die, cfg, library={})
    assert "built" not in out and "copper area" in out["built_invalid"]
    assert MD.describe("CIANO14 80_12", *_docs({"shape": None}), library={}).get("built") is None    # cleared


def test_signatures_and_fingerprint_do_not_move():
    from motor_ai_sim.geo_fingerprint import canonical_geometry
    from motor_ai_sim.routes import family
    die, cfg = _docs()
    die2, cfg2 = _docs({"shape": "round", "diameter_mm": D_OK, "set_by": "eng@example.com", "history": [{"at": "x"}]})
    assert family._build_sigs(die, cfg) == family._build_sigs(die2, cfg2)
    assert family._build_sig(die, cfg) == family._build_sig(die2, cfg2)
    assert canonical_geometry(MD.geometry_of(die, cfg)) == canonical_geometry(MD.geometry_of(die2, cfg2))


def test_motor_spec_shows_the_round_wire_and_the_line():
    from motor_ai_sim.production import motor_spec
    die, cfg = _docs({"shape": "round", "diameter_mm": D_OK})
    table = motor_spec.build_table(die="D", config="C", die_doc=die, cfg_doc=cfg, mech_by_duty={})
    rows = {r["key"]: r for s in table["sections"] for r in s["rows"]}
    assert rows["wire_diameter_mm"]["value"] == D_OK and "wire_width_mm" not in rows and "wire_height_mm" not in rows
    assert rows["phase_section_mm2"]["value"] == pytest.approx(0.4 * 0.49, abs=0.005)    # the computed basis (shown to 2 decimals), unchanged
    notes = motor_spec.build_notes(table)
    assert notes[0]["en"].startswith("Built with round wire Ø0.5 mm; computed with an equal-area rectangular conductor 0.4 x 0.49 mm")
    plain = motor_spec.build_table(die="D", config="C", die_doc=_docs()[0], cfg_doc=_docs()[1], mech_by_duty={})
    assert {r["key"] for s in plain["sections"] for r in s["rows"]} >= {"wire_width_mm", "wire_height_mm"} and "built_note" not in plain


@pytest.fixture()
def catalog(tmp_path, monkeypatch):
    from motor_ai_sim.routes import family
    die, cfg = _docs()
    (tmp_path / "die.yaml").write_text(yaml.safe_dump(die), encoding="utf-8")
    (tmp_path / "C.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")
    monkeypatch.setattr(family, "_check_name", lambda v, what: v)
    monkeypatch.setattr(family, "_require_die_write", lambda *a, **k: None)
    monkeypatch.setattr(family, "_die_file", lambda d: tmp_path / "die.yaml")
    monkeypatch.setattr(family, "_cfg_file", lambda d, c: tmp_path / "C.yaml")
    monkeypatch.setattr(family, "_save_yaml", lambda p, d, history_note=None: p.write_text(yaml.safe_dump(d), encoding="utf-8"))
    return tmp_path, cfg


def test_route_sets_logs_refuses_and_clears(catalog):
    from motor_ai_sim.routes import family
    path, before = catalog
    eng = {"user": {"email": "eng@example.com", "role": "engineer"}, "is_admin": False}
    user = {"user": {"email": "u@example.com", "role": "user"}, "is_admin": False}
    req = family.BuiltConductorPatch
    with pytest.raises(HTTPException) as e:
        family.patch_config_built_conductor("D", "C", req(shape="round", diameter_mm=D_OK), user)
    assert e.value.status_code == 403
    with pytest.raises(HTTPException) as e:
        family.patch_config_built_conductor("D", "C", req(shape="round", diameter_mm=0.6), eng)
    assert e.value.status_code == 422 and "copper area" in e.value.detail["reason"]
    out = family.patch_config_built_conductor("D", "C", req(shape="round", diameter_mm=D_OK, reason="supplier stock"), eng)
    assert out["changed"] is True
    doc = yaml.safe_load((path / "C.yaml").read_text(encoding="utf-8"))
    assert doc[BC.KEY]["diameter_mm"] == D_OK and doc[BC.KEY]["history"][-1]["by"] == "eng@example.com"
    assert {k: v for k, v in doc.items() if k != BC.KEY} == before                   # results, duties, winding: byte for byte
    assert family.patch_config_built_conductor("D", "C", req(shape="round", diameter_mm=D_OK), eng)["changed"] is False
    family.patch_config_built_conductor("D", "C", req(shape=None), eng)
    doc = yaml.safe_load((path / "C.yaml").read_text(encoding="utf-8"))
    assert doc[BC.KEY]["shape"] is None and len(doc[BC.KEY]["history"]) == 2 and BC.read(doc, GEO) is None
