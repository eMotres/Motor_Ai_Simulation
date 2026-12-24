"""THE LIVE CONFIGURATION IS REPLACED, NEVER REWRITTEN IN PLACE (2026-12-24).

Every solver worker reads this one file.  Opened with "w" it is empty, and then
half a machine, for as long as the YAML takes; a solve that starts in that
moment reads it and nothing says so.
"""
from __future__ import annotations

import pytest
import yaml

from motor_ai_sim.api import WINDING_LOCK
from motor_ai_sim.config import DEFAULT_CONFIG_PATH as _CONFIG
from motor_ai_sim.routes import geometry as G
from tests.test_route_input_validation import (  # noqa: F401  (fixtures)
    _NEW_PARAM, _preserve_config, client)

_KNOB = {**_NEW_PARAM, "name": "test_write_knob"}


@pytest.fixture
def read_while_writing(monkeypatch):
    """What another process reads at the moment a YAML is written."""
    seen = []
    real = yaml.dump

    def _dump(*a, **kw):
        seen.append(yaml.safe_load(_CONFIG.read_text(encoding="utf-8")))
        return real(*a, **kw)
    monkeypatch.setattr(yaml, "dump", _dump)
    return seen


def _whole(docs) -> bool:
    return bool(docs) and all(
        isinstance(d, dict) and (d.get("geometry") or {}).get("tooth_width")
        and d.get("winding") for d in docs)


def test_a_geometry_save_never_shows_half_a_machine(client, read_while_writing):
    w = float(client.get("/api/geometry").json()["tooth_width"])
    r = client.put("/api/geometry", json={"tooth_width": w + 0.01})
    assert r.status_code == 200, r.text[:300]
    assert _whole(read_while_writing)
    doc = yaml.safe_load(_CONFIG.read_text(encoding="utf-8"))
    assert doc["geometry"]["tooth_width"] == pytest.approx(w + 0.01)
    assert not list(_CONFIG.parent.glob("*.tmp"))


def test_nor_do_the_two_parameter_routes(client, read_while_writing):
    assert client.post("/api/geometry/parameter",
                       json=dict(_KNOB)).status_code == 200
    assert _whole(read_while_writing)
    read_while_writing.clear()
    assert client.delete(
        "/api/geometry/parameter/test_write_knob").status_code == 200
    assert _whole(read_while_writing)


def test_a_file_that_cannot_be_replaced_is_still_saved(tmp_path, monkeypatch):
    p = tmp_path / "motor_config.yaml"
    p.write_text("geometry: {tooth_width: 1.0}\n", encoding="utf-8")

    def _busy(*_a, **_k):
        raise PermissionError("in use")
    monkeypatch.setattr(G.os, "replace", _busy)
    monkeypatch.setattr(G.time, "sleep", lambda _s: None)
    G._write_live_config(p, {"geometry": {"tooth_width": 2.0}})
    assert yaml.safe_load(p.read_text(encoding="utf-8")) == {
        "geometry": {"tooth_width": 2.0}}
    assert [f.name for f in tmp_path.iterdir()] == ["motor_config.yaml"]


def test_a_geometry_save_and_a_winding_change_take_turns(client, monkeypatch):
    """Both read the file, change their part and write the whole of it back."""
    held = []
    real = G._update_geometry

    def _spy(*a, **kw):
        held.append(WINDING_LOCK._is_owned())
        return real(*a, **kw)
    monkeypatch.setattr(G, "_update_geometry", _spy)
    w = float(client.get("/api/geometry").json()["tooth_width"])
    assert client.put("/api/geometry", json={"tooth_width": w}).status_code == 200
    assert held == [True]
