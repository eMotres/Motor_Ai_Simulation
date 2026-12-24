"""A generated 3-D model is the simulated motor, or it says that it is not.

The template pre-check refuses a sleeve, but the build let through every other feature the template has no geometry for (two strips
per wire row, empty wire positions, a flat or a rectangular magnet, a stator without outer notches, a rib-root fillet): the STEP
showed another lamination, and the pull report still said "equal to the simulation".  A Fusion body inside a generated model keeps
the shape it was exported with whatever the store says now; that was compared nowhere.  Found 2026-12-24.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from motor_ai_sim.cad import build, rebuild_queue, store

ROOT = Path(__file__).resolve().parents[1]
GEO = {"stator_diameter": 60.0, "slot_height": 7.0, "core_thickness": 2.0, "tooth_width": 4.0, "motor_length": 10.0, "num_seg": 2,
       "num_slots_per_segment": 6, "wire_width": 2.5, "wire_height": 0.6, "num_wires_per_slot": 8, "magnet_height": 3.0}
OFF = {"wire_split": 1, "wire_omit": 0, "magnet_flat": 0, "magnet_width": 0.0, "rotor_rib_root_fillet_r": 0.0, "stator_outer_notches": True}
ON = [("wire_split", 2), ("wire_omit", 256), ("magnet_flat", 1), ("magnet_flat", True), ("magnet_width", 6.5), ("rotor_rib_root_fillet_r", 0.3),
      ("stator_outer_notches", False), ("stator_outer_notches", "off")]


@pytest.fixture()
def shop(tmp_path, monkeypatch):
    """A store with one motor and a reference profile of our own (the real ones are private data)."""
    ddir = tmp_path / "dies" / "Die X"
    ddir.mkdir(parents=True)
    ref = tmp_path / "reference.json"

    def prof(**fusion):
        rows = [{"name": k, "freecad_expression": "%g mm" % v if isinstance(v, float) else str(v), "unit": "mm" if isinstance(v, float) else ""}
                for k, v in GEO.items()] + [{"name": n, "freecad_expression": "%d mm" % v, "unit": "mm"}
                                              for n, v in (("bearing_d", 8), ("bearing_D", 16), ("bearing_B", 4))]
        ref.write_text(json.dumps({"profile": {"materials": {}, **({"fusion_parts": fusion} if fusion else {})}, "user_parameters": rows}),
                       encoding="utf-8")

    def save(**geo):
        (ddir / "die.yaml").write_text(yaml.safe_dump({"geometry": {**GEO, **OFF, **geo}}), encoding="utf-8")
        (ddir / "L10.yaml").write_text(yaml.safe_dump({"materials": {}, "winding": {}}), encoding="utf-8")
    prof()
    save()
    monkeypatch.setattr(store, "reference_for", lambda die: (str(ref), None))
    ran = []
    monkeypatch.setattr(build, "_fc", lambda script, *a, **k: ran.append(script) or (4, {"message": "stopped by the test"}))
    run = lambda: build.main(["build", "--die", "Die X", "--config", "L10", "--dies-dir", str(tmp_path / "dies"), "--out-root", str(tmp_path / "cad")])
    summary = lambda: store.make_profile(store.load_effective(str(tmp_path / "dies"), "Die X", "L10"), store.load_mapping())[1]["summary"]
    return dict(save=save, prof=prof, run=run, ran=ran, summary=summary)


@pytest.mark.parametrize("key,value", ON)
def test_a_feature_the_template_cannot_draw_refuses_the_build(shop, capsys, key, value):
    shop["save"](**{key: value})
    assert shop["run"]() == 3 and shop["ran"] == []                        # refused before FreeCAD starts, no file is written
    assert key in capsys.readouterr().out


def test_an_ordinary_motor_goes_to_freecad(shop):
    assert shop["summary"]()["not_drawn"] == []
    assert shop["run"]() == 4 and shop["ran"] == ["build_model.py"]


def test_the_public_motors_are_drawn():
    for die in sorted((ROOT / "config" / "dies").iterdir()):
        if (die / "die.yaml").is_file():
            geo = yaml.safe_load((die / "die.yaml").read_text(encoding="utf-8")).get("geometry") or {}
            assert store.features_not_drawn(geo) == [], die.name


def test_a_fusion_body_brings_its_own_features_but_must_have_the_motor_s_dimensions(shop, capsys):
    shop["prof"](files={"Core": "Core.step", "Coil": "Coil.step"}, ref_motor_length=10.0)
    shop["save"](wire_split=2)
    assert shop["summary"]()["not_drawn"] == [] and shop["summary"]()["fusion_bodies_differ"] == []
    shop["save"](magnet_flat=1)                                             # the magnet is still the template's
    assert shop["run"]() == 3
    shop["save"](tooth_width=4.2, num_wires_per_slot=6, magnet_height=3.1)
    got = shop["summary"]()["fusion_bodies_differ"]
    assert [(r["body"], r["name"], r["body_value"], r["motor_value"]) for r in got] == [
        ("Core", "tooth_width", 4.0, 4.2), ("Coil", "num_wires_per_slot", 8.0, 6.0), ("Coil", "tooth_width", 4.0, 4.2)]
    assert shop["run"]() == 4                                              # built all the same (Fusion is the design), with the warning
    assert "WARNING: Core is the Fusion body drawn with tooth_width = 4, the motor has 4.2" in capsys.readouterr().out


def test_the_status_says_so_and_a_rebuild_does_not_hide_it(tmp_path):
    rows = [{"body": "Coil", "name": "num_wires_per_slot", "body_value": 33.0, "motor_value": 21.0}]
    man = {"kind": "store", "cad_overrides_hash": "none", "checks": {"summary": {"fusion_bodies_differ": rows}}}
    from motor_ai_sim import cad_params as CP
    assert CP.body_differences(man) == rows and CP.body_differences(dict(man, kind="imported")) == [] and CP.body_differences(None) == []
    st = rebuild_queue.status(tmp_path, "d", "c", "none", manifest=man, changed=[], body_differences=rows)
    assert st["stale"] is True and st["state"] == "pending" and st["requested"] is False
    assert "Coil: num_wires_per_slot 33, the motor has 21" in st["message"] and st["body_differences"] == rows
    assert rebuild_queue.status(tmp_path, "d", "c", "none", manifest=man, changed=[])["state"] == "current"
