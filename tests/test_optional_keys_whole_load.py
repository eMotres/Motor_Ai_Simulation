"""A whole-machine load must not inherit the PREVIOUS machine's optional keys (2026-12-09, found by the identity audit of #1132).

``wire_bore_margin`` (absent = the liner-thickness rule; `/payload` does not fill it) and ``stator_outer_notches`` (absent = on) are stored only when the
machine names them.  Loading a catalogue machine that does not name them used to keep the live machine's value: the ▶ load (``PUT /api/geometry/load``) kept
the margin, and the two sandbox builders (agent draft, motor test) kept both.  Generic fixtures only."""
import types
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from motor_ai_sim import workspace as W
from motor_ai_sim.api import app

WHOLE = dict(stator_diameter=80.0, core_thickness=3.0, slot_height=9.0, tooth_width=4.0, tooth2_width=4.5, cut_width=1.2, air_gap=0.6, magnet_height=4.0,
             rotor_house_height=2.0, shaft_height=3.0, num_seg=2, num_slots_per_segment=6, num_poles_per_segment=7, motor_length=12.0, num_wires_per_slot=6,
             wire_width=1.0, wire_height=0.5, insulation_thickness=0.1)


def _config_path() -> Path:
    import os
    return Path(os.environ["MOTOR_AI_SIM_CONFIG"])


@pytest.fixture()
def live_with_optional_keys():
    from motor_ai_sim.config import clear_config_cache
    p = _config_path()
    before = p.read_text(encoding="utf-8")
    c = yaml.safe_load(before)
    c["geometry"].update({"wire_bore_margin": 0.05, "stator_outer_notches": False})
    p.write_text(yaml.safe_dump(c, sort_keys=False), encoding="utf-8")
    clear_config_cache()
    yield p
    p.write_text(before, encoding="utf-8")
    clear_config_cache()


def _whole_body(extra=None):
    p = _config_path()
    c = yaml.safe_load(p.read_text(encoding="utf-8"))
    g = {k: v for k, v in c["geometry"].items() if isinstance(v, (int, float)) and not isinstance(v, bool) and k not in ("wire_bore_margin", "stator_outer_notches")}
    conn = (c.get("winding") or {}).get("connection")
    return {"geometry": {**g, **(extra or {})}, "winding": {"connection": conn} if conn else {}}


def test_the_catalogue_load_drops_a_bore_margin_the_machine_does_not_name(live_with_optional_keys):
    client = TestClient(app)
    r = client.put("/api/geometry/load", json=_whole_body())
    assert r.status_code == 200, r.text
    on_disk = yaml.safe_load(live_with_optional_keys.read_text(encoding="utf-8"))["geometry"]
    assert "wire_bore_margin" not in on_disk and "stator_outer_notches" not in on_disk       # the saved block is the loaded machine's
    live = client.get("/api/geometry").json()
    assert not live.get("wire_bore_margin") and live.get("stator_outer_notches", True) is not False        # and so is the live object


def test_a_load_that_names_the_margin_keeps_it_and_a_partial_edit_inherits_it(live_with_optional_keys):
    client = TestClient(app)
    assert client.put("/api/geometry/load", json=_whole_body({"wire_bore_margin": 0.07})).status_code == 200
    assert yaml.safe_load(live_with_optional_keys.read_text(encoding="utf-8"))["geometry"]["wire_bore_margin"] == 0.07
    assert client.put("/api/geometry", json={"wire_height": 0.6}).status_code == 200            # a partial edit (one knob) inherits it like any key
    assert yaml.safe_load(live_with_optional_keys.read_text(encoding="utf-8"))["geometry"]["wire_bore_margin"] == 0.07


def _template_with_live_keys(tmp_path, monkeypatch):
    tpl = tmp_path / "live_motor_config.yaml"
    tpl.write_text(yaml.safe_dump({"geometry": {"wire_bore_margin": 0.05, "stator_outer_notches": False, "motor_length": 99.0},
                                   "winding": {"connection": "4S"}, "simulation": {"rpm": 1000.0}}, sort_keys=False), encoding="utf-8")
    monkeypatch.setattr(W, "config_file", lambda *a, **k: tpl)
    return {"geometry": dict(WHOLE), "winding": {"connection": "4S", "n_coils_per_phase": 4}, "sim": {}, "materials": {}}


def test_the_agent_draft_sandbox_does_not_inherit_the_live_notches_or_bore_margin(tmp_path, monkeypatch):
    from motor_ai_sim import agent_designs as AD
    pay = _template_with_live_keys(tmp_path, monkeypatch)
    monkeypatch.setattr(AD, "_payload", lambda die, cfg, duty: pay)
    ws = types.SimpleNamespace(config_file=tmp_path / "sb" / "motor_config.yaml")
    d = {"id": "draft1", "base": {"die": "Generic Die 1", "config": "C1", "duty": "rated"},
         "params": {"stack_mm": 12, "speed_rpm": 3000, "current_a_rms": 30, "gamma_deg": 0}, "internal": {}}
    AD.build_sandbox_config(d, ws)
    g = yaml.safe_load(ws.config_file.read_text(encoding="utf-8"))["geometry"]
    assert "wire_bore_margin" not in g and "stator_outer_notches" not in g
    assert g["wire_height"] == WHOLE["wire_height"]                                              # the payload's machine


def test_the_motor_test_sandbox_does_not_inherit_the_live_notches_or_bore_margin(tmp_path, monkeypatch):
    from motor_ai_sim.motor_tests import compute as MC
    pay = _template_with_live_keys(tmp_path, monkeypatch)
    ws = types.SimpleNamespace(config_file=tmp_path / "sb2" / "motor_config.yaml")
    MC._config_doc(pay, {"current_arms": 30.0, "rpm": 3000.0, "gamma_deg": 0.0}, None, ws)
    g = yaml.safe_load(ws.config_file.read_text(encoding="utf-8"))["geometry"]
    assert "wire_bore_margin" not in g and "stator_outer_notches" not in g


def test_a_payload_that_names_the_keys_keeps_them_in_the_sandboxes(tmp_path, monkeypatch):
    from motor_ai_sim.motor_tests import compute as MC
    pay = _template_with_live_keys(tmp_path, monkeypatch)
    pay["geometry"].update({"wire_bore_margin": 0.02, "stator_outer_notches": False})
    ws = types.SimpleNamespace(config_file=tmp_path / "sb3" / "motor_config.yaml")
    MC._config_doc(pay, {"current_arms": 30.0, "rpm": 3000.0, "gamma_deg": 0.0}, None, ws)
    g = yaml.safe_load(ws.config_file.read_text(encoding="utf-8"))["geometry"]
    assert g["wire_bore_margin"] == 0.02 and g["stator_outer_notches"] is False


# ── a SPARSE die is still a whole machine for the explicit load (review of #1137, finding 1) ───────────────────────────────────

def _sparse_body():
    b = _whole_body()
    for k in ("tooth2_width", "cut_width", "wire_bore_margin"):       # a stored die that omits what a payload usually fills
        b["geometry"].pop(k, None)
    return b


def test_a_sparse_die_loaded_through_the_load_route_drops_the_previous_margin_and_notch_flag(live_with_optional_keys):
    client = TestClient(app)
    r = client.put("/api/geometry/load", json=_sparse_body())
    assert r.status_code == 200, r.text
    on_disk = yaml.safe_load(live_with_optional_keys.read_text(encoding="utf-8"))["geometry"]
    assert "wire_bore_margin" not in on_disk and "stator_outer_notches" not in on_disk
    live = client.get("/api/geometry").json()
    assert not live.get("wire_bore_margin") and live.get("stator_outer_notches", True) is not False


def test_a_partial_edit_through_the_plain_put_still_inherits_them_whatever_it_carries(live_with_optional_keys):
    client = TestClient(app)
    assert client.put("/api/geometry", json={"wire_height": 0.6, "air_gap": 0.7}).status_code == 200
    assert yaml.safe_load(live_with_optional_keys.read_text(encoding="utf-8"))["geometry"]["wire_bore_margin"] == 0.05


def test_the_sandboxes_treat_a_sparse_payload_as_whole(tmp_path, monkeypatch):
    from motor_ai_sim import agent_designs as AD
    pay = _template_with_live_keys(tmp_path, monkeypatch)
    for k in ("tooth2_width", "cut_width"):
        pay["geometry"].pop(k)
    monkeypatch.setattr(AD, "_payload", lambda die, cfg, duty: pay)
    ws = types.SimpleNamespace(config_file=tmp_path / "sbs" / "motor_config.yaml")
    AD.build_sandbox_config({"id": "d", "base": {"die": "Generic Die 1", "config": "C1", "duty": "rated"},
                             "params": {"stack_mm": 12, "speed_rpm": 3000, "current_a_rms": 30, "gamma_deg": 0}, "internal": {}}, ws)
    g = yaml.safe_load(ws.config_file.read_text(encoding="utf-8"))["geometry"]
    assert "wire_bore_margin" not in g and "stator_outer_notches" not in g
