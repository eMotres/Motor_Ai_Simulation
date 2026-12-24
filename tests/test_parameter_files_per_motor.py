"""A parameter file carries the names and the values of ITS OWN motor.

``config/fusion_param_map.yaml`` may rename a parameter for one die, divide its value by a scale, or say that the Fusion model
has no variable for it.  Two files got this wrong (2026-12-24):

* the FreeCAD bundle (sheet + parameters.csv, read back under OUR names) carried Fusion's scaled value and lacked the rows
  without a Fusion variable;
* the parameter download of a stored motor used the global names and ignored the motor's own block.
"""
from __future__ import annotations

import yaml

from motor_ai_sim import cad_params as CP
from motor_ai_sim import freecad_io as FC
from motor_ai_sim.config import get_config
from motor_ai_sim.routes import family
from motor_ai_sim.routes import fusion as F
from motor_ai_sim.routes import model3d as M

DIE, CFG = "Test 12_40", "L40"
DOC = {"map": {"wire_width": "wire_width", "wire_height": "wire_height", "magnet_height": "MagnetH"},
       "dies": {DIE: {"map": {"wire_width": "wire_height", "wire_height": "wire_width",
                              "wire_spacing_x": {"name": "wire_spacing_x", "scale": 0.6},
                              "num_wires_per_slot": {"const": 2}, "tooth2_width": {"ignore": True}}}}}


def _install(monkeypatch, tmp_path, loaded):
    f = tmp_path / "fusion_param_map.yaml"
    f.write_text(yaml.safe_dump(DOC), encoding="utf-8")
    monkeypatch.setattr(F, "_map_file", lambda: f)
    monkeypatch.setattr(F, "_coil_target", lambda: {"die": loaded[0], "config": loaded[1]})


def test_the_freecad_sheet_is_our_geometry_whatever_the_fusion_map_says(monkeypatch, tmp_path):
    geo = dict(get_config().get("geometry") or {})
    plain = FC.macro_rows(geo)
    _install(monkeypatch, tmp_path, (DIE, CFG))
    assert FC.macro_rows(geo) == plain
    rows = {name: value for name, value, _u, _d in plain}
    for key in ("wire_spacing_x", "num_wires_per_slot", "tooth2_width", "wire_width", "wire_height"):
        assert abs(rows[key] - float(geo[key])) < 1e-6, key


def test_the_freecad_sheet_describes_the_geometry_it_is_given():
    geo = dict(get_config().get("geometry") or {})
    geo["motor_length"] = float(geo["motor_length"]) + 7.0
    assert {r[0]: r[1] for r in FC.macro_rows(geo)}["motor_length"] == geo["motor_length"]


def test_a_stored_motor_is_written_with_its_own_fusion_names(monkeypatch, tmp_path):
    geo = dict(get_config().get("geometry") or {})
    root = tmp_path / "dies" / "d1"
    root.mkdir(parents=True)
    (root / "die.yaml").write_text(yaml.safe_dump({"name": DIE, "geometry": geo}), encoding="utf-8")
    (root / (CFG + ".yaml")).write_text(yaml.safe_dump({"name": CFG, "geometry_overrides": {"motor_length": 41.5}}), encoding="utf-8")
    monkeypatch.setattr(family, "_die_dir", lambda die: root)
    monkeypatch.setattr(CP, "read_built_params", lambda die, config: None)
    _install(monkeypatch, tmp_path, ("another die", "L10"))                       # what is loaded does not matter
    rows = {name: (value, note) for name, _u, value, note in M.full_param_rows(DIE, CFG)}
    assert rows["motor_length"][0] == 41.5
    assert abs(rows["wire_height"][0] - float(geo["wire_width"])) < 1e-9             # Fusion's wire_height is our wire_width
    assert rows["wire_height"][1].startswith("motor_ai_sim:wire_width ")
    assert abs(rows["wire_width"][0] - float(geo["wire_height"])) < 1e-9
    assert abs(rows["wire_spacing_x"][0] - float(geo["wire_spacing_x"]) / 0.6) < 1e-8
    assert "MagnetH" in rows and "magnet_height" not in rows
    assert "num_wires_per_slot" not in rows and "tooth2_width" not in rows
    # the names and values are what the Fusion import of this motor reads back
    _install(monkeypatch, tmp_path, (DIE, CFG))
    back = {s["name"]: (k, s["scale"]) for k, s in F._specs().items() if s.get("name")}
    for name, (value, _note) in rows.items():
        key, scale = back.get(name, (name, 1.0))
        want = 41.5 if key == "motor_length" else float(geo[key])
        assert abs(value * scale - want) < 1e-6, (name, key)
