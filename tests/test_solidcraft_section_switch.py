"""Run-source isolation and administrator trial choices, using invented inputs."""
from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from motor_ai_sim import auth
from motor_ai_sim.cad import solidcraft_section as section
from motor_ai_sim.cad import solidcraft_section_switch as switch
from motor_ai_sim.routes import cad_editor


@pytest.fixture
def model(tmp_path):
    path = tmp_path / "v0001.sc"
    path.write_text('{"format":"synthetic"}', encoding="utf-8")
    return path


def test_default_never_calls_new_builder(monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("default tried the experimental builder")
    monkeypatch.setattr(section, "build_section", fail)
    assert switch.dispatch(SimpleNamespace(), 0) is None
    assert switch.cache_token() is None


def test_failure_is_fatal_even_if_reader_catches_it(model, monkeypatch):
    def fail(*args, **kwargs):
        raise ValueError("bad cut")
    monkeypatch.setattr(section, "build_section", fail)
    motor = SimpleNamespace(parameters={"tooth_width": 2.0})
    with pytest.raises(section.SectionError, match="run refused"):
        with switch.section_run(model, motor.parameters, {"schema": 1}):
            try:
                switch.dispatch(motor, 0)
            except section.SectionError:
                pass
    assert switch.current() is None


def test_model_and_parameters_are_pinned(model, monkeypatch):
    monkeypatch.setattr(section, "build_section", lambda *a, **k: {"stator": "stub"})
    motor = SimpleNamespace(parameters={"tooth_width": 2.0})
    with switch.section_run(model, motor.parameters, {"schema": 1}):
        assert switch.dispatch(motor, 0) == {"stator": "stub"}
        with pytest.raises(section.SectionError, match="cannot change"):
            with switch.section_run(model, {}, {}):
                pass
    with pytest.raises(section.SectionError, match="configuration changed"):
        with switch.section_run(model, motor.parameters, {}):
            motor.parameters["tooth_width"] = 3.0
            switch.dispatch(motor, 0)
    with pytest.raises(section.SectionError, match="model changed"):
        with switch.section_run(model, {}, {}):
            model.write_text("changed", encoding="utf-8")
            switch.dispatch(SimpleNamespace(parameters={}), 0)


def test_optimisation_is_not_accepted(model):
    with pytest.raises(section.SectionError, match="optimisation"):
        with switch.section_run(model, {}, {}, purpose="optimisation"):
            pass


def test_persisted_version_cannot_change(model):
    folder = model.parent
    (folder / "section-source.json").write_text(json.dumps({
        "source": "solidcraft", "version": model.name, "spec": {"schema": 1},
        "model_sha256": hashlib.sha256(model.read_bytes()).hexdigest()}), encoding="utf-8")
    with switch.selected_run(folder, {}, motor_id="synthetic"):
        assert switch.current().model == model.resolve()
    model.write_text("changed", encoding="utf-8")
    with pytest.raises(section.SectionError, match="changed"):
        with switch.selected_run(folder, {}, motor_id="synthetic"):
            pass


@pytest.fixture
def client(model, monkeypatch):
    folder = model.parent / "synthetic"
    folder.mkdir()
    (folder / "v0001.sc").write_bytes(model.read_bytes())
    (folder / "model.json").write_text(json.dumps({"id": "synthetic", "title": "Synthetic",
                                                   "die": "synthetic", "config": "short"}), encoding="utf-8")
    monkeypatch.setattr(cad_editor, "_models", lambda: model.parent)
    monkeypatch.setattr(auth, "_is_admin_caller", lambda authorization: (
        (True, {"uid": "admin", "role": "admin"}) if authorization == "Bearer admin" else
        (False, {"uid": "reader", "role": "user"}) if authorization == "Bearer reader" else (False, None)))
    app = FastAPI()
    app.include_router(cad_editor.router)
    return TestClient(app), folder


def test_switch_requires_admin_and_defaults_off(client):
    api, folder = client
    url = "/api/cad-editor/models/synthetic/section-source"
    for method in ("get", "put"):
        kwargs = {"json": {"source": "cadquery"}} if method == "put" else {}
        assert getattr(api, method)(url, **kwargs).status_code == 401
        assert getattr(api, method)(url, headers={"Authorization": "Bearer reader"}, **kwargs).status_code == 403
    headers = {"Authorization": "Bearer admin"}
    response = api.get(url, headers=headers)
    assert response.json() == {"source": "cadquery", "scope": "trial"}
    assert not (folder / "section-source.json").exists()
    response = api.put(url, headers=headers, json={"source": "solidcraft", "version": "v0001.sc", "spec": {"schema": 1}})
    assert response.status_code == 200 and response.json()["scope"] == "trial"
    assert api.put(url, headers=headers, json={"source": "solidcraft", "version": "../missing", "spec": {"schema": 1}}).status_code == 404
    assert api.put(url, headers=headers, json={"source": "solidcraft"}).status_code == 400
