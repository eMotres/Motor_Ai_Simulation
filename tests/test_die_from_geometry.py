"""POST /die_from_geometry: a die and ONE configuration created from an explicit sheet (coordinator 2026-12-14, the rect die).

Pinned: the live machine and the editor context are never touched; dry run writes nothing; the die stores the sent inputs plus
their derived keys and starts unlocked; the configuration takes winding / controller / role from the template, the sent
materials and ONLY the sent overrides (not the template's overrides, duties or runs); no project link, no ``derived_from``;
non-admin 403, existing die 409, derived / unknown / non-number / identity-missing keys 422, a die key sent as an override 422,
an L-name that contradicts the stack 422, a sheet that does not validate 422.  Throwaway catalog, no FEM.
"""
from __future__ import annotations

import pytest
import yaml
from fastapi import HTTPException

from motor_ai_sim.routes import family as fam

TPL_DIE, TPL_CFG, NEW = "TEST 200 flat", "L150", "TEST 200 rect"
# the Ø200 14-pole spoke rotor of tests/test_rect_magnet_chamfer.py, block magnet 13.2 x 37.5 mm with 1 x 45° chamfers
SHEET = dict(stator_diameter=200, slot_height=17.4, core_thickness=12, num_seg=2, num_slots_per_segment=6,
             num_poles_per_segment=7, air_gap=0.5, tooth_width=24.7, tooth2_width=11, cut_width=3, insulation_thickness=0.2,
             wire_width=11.0, wire_height=1.4, wire_spacing_x=0.1, wire_spacing_y=0.13, num_wires_per_slot=11, wire_split=1,
             slot_hs=0.2, magnet_height=38.5, rotor_house_height=4, shaft_height=5, magnet_fill_down=0.918,
             magnet_fill_up=0.424, magnet_fill_radius=1.5, magnet_up_gap=1, rotor_hole=0.65, magnet_down_height=13,
             magnet_lamination=5, stator_fillet_r=8, stator_fillet_r1=1.3, rotor_fill_r=0.6, wire_parallel=1,
             sleeve_thickness=0, magnet_width=13.2, magnet_chamfer=1.0, pocket_corner_r=0.5)
TPL_OV = {"motor_length": 150, "num_wires_per_slot": 7, "magnet_fill_down": 0.8}
WINDING = {"n_coils_per_phase": 2, "connection": "2P", "n_parallel": 2, "n_series": 1, "layers": 1, "star_delta": "delta",
           "phases": 3}
CONTROLLER = {"topology": "one_3ph", "devices_parallel": 1}
MATERIALS = {"magnet": "Ferrite_DM4045", "stator_core": "20SW1200", "rotor_core": "20SW1200", "shaft": "Steel_42CrMo4_QT",
             "slot": "Aluminium_1060", "slot_insulation": "Al2O3", "wire_insulation": "polyimide"}
ADMIN = {"is_admin": True, "user": {"email": "admin@example.com"}}
AUDIT: list = []


def _write(path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")


def _yaml(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


@pytest.fixture
def cat(tmp_path, monkeypatch):
    root = tmp_path / "dies"
    tpl_geo = {k: v for k, v in SHEET.items() if k not in ("magnet_width", "magnet_chamfer", "pocket_corner_r")}
    _write(root / TPL_DIE / "die.yaml", {"name": TPL_DIE, "locked": True, "created": "2026-12-01", "daxis_deg": 12.5,
                                         "geometry": dict(tpl_geo, magnet_height=50, motor_length=155)})
    _write(root / TPL_DIE / f"{TPL_CFG}.yaml", {
        "name": TPL_CFG, "die": TPL_DIE, "role": "motor", "geometry_overrides": dict(TPL_OV), "winding": dict(WINDING),
        "materials": dict(MATERIALS, sleeve="M40X_UD_60"), "controller": dict(CONTROLLER),
        "duties": [{"name": "I514_9000", "result": {"T_em_avg_Nm": 80.0}, "runs": {"pwm": "runs/x.json"}}]})
    _write(root / TPL_DIE / "runs" / "x.json", {"t": 1})
    monkeypatch.setattr(fam, "_DIES_DIR", root)
    monkeypatch.setattr(fam, "_ws_layering", lambda: False)

    def _no_live(*_a, **_k):
        raise AssertionError("the live machine / editor context must not be touched")
    for f in ("_live_cfg", "_read_ctx", "_autolink_new_config"):
        monkeypatch.setattr(fam, f, _no_live)
    from motor_ai_sim import admin_audit
    AUDIT.clear()
    monkeypatch.setattr(admin_audit, "record", lambda *a, **k: AUDIT.append((a, k)))
    from motor_ai_sim.routes import presets as _presets
    monkeypatch.setattr(_presets, "_gen_thumb_svg", lambda *_a, **_k: "<svg rect/>")
    return root


def _body(sheet=None, cfg="L65", overrides=None, dry=False, **cfg_kw):
    return fam.DieFromGeometry(name=NEW, geometry=dict(SHEET if sheet is None else sheet), dry_run=dry, config={
        "name": cfg, "template": {"die": TPL_DIE, "config": TPL_CFG},
        "overrides": {"motor_length": 65} if overrides is None else overrides,
        "materials": MATERIALS, "winding": {"star_delta": "delta", "connection": "2P"}, **cfg_kw})


def _create(w=ADMIN, **kw):
    return fam.create_die_from_geometry(_body(**kw), _w=w)


def _tree(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def test_dry_run_writes_nothing_and_answers_both_documents(cat):
    before = _tree(cat)
    out = _create(dry=True)
    assert out["dry_run"] is True and out["ok"] is True and out["validation"] == []
    assert out["config_doc"]["geometry_overrides"] == {"motor_length": 65}
    assert _tree(cat) == before and AUDIT == []


def test_the_die_stores_the_sheet_and_its_derived_keys_unlocked(cat):
    out = _create()
    d = _yaml(cat / NEW / "die.yaml")
    assert out["ok"] and d["name"] == NEW and d["locked"] is False and d["daxis_deg"] == 12.5
    assert {k: d["geometry"][k] for k in SHEET} == SHEET
    assert d["geometry"]["num_slots"] == 12 and d["geometry"]["num_poles"] == 14 and "slot_width" in d["geometry"]
    assert "derived_from" not in d and d["created_from"]["template_die"] == TPL_DIE
    assert d["thumb_svg"] == "<svg rect/>"
    assert sorted(p.name for p in (cat / NEW).iterdir()) == ["L65.yaml", "die.yaml"]      # no runs, no other configuration


def test_the_configuration_takes_only_the_sent_overrides_and_no_duties(cat):
    _create()
    c = _yaml(cat / NEW / "L65.yaml")
    assert c["die"] == NEW and c["role"] == "motor"
    assert c["geometry_overrides"] == {"motor_length": 65}            # NOT the template's 150 / 7 turns / fill 0.8
    assert c["duties"] == [] and "runs" not in c
    assert c["materials"] == MATERIALS                                  # the sent block replaces the template's (no sleeve)
    assert c["winding"] == WINDING and c["controller"] == CONTROLLER
    assert "derived_from" not in c


def test_the_template_is_unchanged_and_the_write_is_audited(cat):
    before = {k: v for k, v in _tree(cat).items() if k.startswith(TPL_DIE)}
    _create()
    assert {k: v for k, v in _tree(cat).items() if k.startswith(TPL_DIE)} == before
    (actor, action, target), kw = AUDIT[0]
    assert (actor, action, target) == ("admin@example.com", "die.create_from_geometry", NEW)
    assert kw["details"]["template"] == f"{TPL_DIE}/{TPL_CFG}" and kw["details"]["overrides"] == {"motor_length": 65}


def test_refusals(cat):
    with pytest.raises(HTTPException) as e:
        _create(w={"is_admin": False})
    assert e.value.status_code == 403
    for sheet, key in ((dict(SHEET, num_slots=12), "num_slots"), (dict(SHEET, bogus_key=1.0), "bogus_key"),
                       (dict(SHEET, magnet_width="13.2"), "magnet_width"),
                       ({k: v for k, v in SHEET.items() if k != "num_seg"}, "num_seg")):
        with pytest.raises(HTTPException) as e:
            _create(sheet=sheet)
        assert e.value.status_code == 422 and [b["key"] for b in e.value.detail["geometry"]] == [key]
    with pytest.raises(HTTPException) as e:
        _create(overrides={"motor_length": 65, "magnet_height": 30})
    assert e.value.status_code == 422 and [b["key"] for b in e.value.detail["overrides"]] == ["magnet_height"]
    with pytest.raises(HTTPException) as e:
        _create(cfg="L150")
    assert e.value.status_code == 422 and "L65" in e.value.detail
    with pytest.raises(HTTPException) as e:
        _create(sheet=dict(SHEET, magnet_width=60.0))
    assert e.value.status_code == 422 and e.value.detail["validation"]
    assert not (cat / NEW).exists() and AUDIT == []
    _create()
    with pytest.raises(HTTPException) as e:
        _create()
    assert e.value.status_code == 409


def test_a_missing_template_is_404(cat):
    with pytest.raises(HTTPException) as e:
        fam.create_die_from_geometry(fam.DieFromGeometry(name=NEW, geometry=SHEET, config={
            "name": "L65", "template": {"die": TPL_DIE, "config": "L999"}, "overrides": {"motor_length": 65}}), _w=ADMIN)
    assert e.value.status_code == 404
