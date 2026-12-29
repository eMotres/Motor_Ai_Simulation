"""Run-source isolation and administrator trial choices, using invented inputs."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from motor_ai_sim import auth
from motor_ai_sim.cad import solidcraft_section as section
from motor_ai_sim.cad import solidcraft_section_switch as switch
from motor_ai_sim.routes import cad_editor


def _new_process(monkeypatch, folder):
    """What a fresh process of a trial with this folder starts from."""
    work = folder / "config"
    work.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv(switch.TRIAL_ENV, str(folder))
    monkeypatch.setattr("motor_ai_sim.workspace.root", lambda: work)
    monkeypatch.setattr(switch, "_SEEN", None)
    return work


@pytest.fixture(autouse=True)
def trial(tmp_path, monkeypatch):
    _new_process(monkeypatch, tmp_path / "trial")
    yield tmp_path / "trial"
    assert switch.current() is None


@pytest.fixture
def model(tmp_path):
    path = tmp_path / "v0001.sc"
    path.write_text('{"format":"synthetic"}', encoding="utf-8")
    return path


def test_default_never_calls_new_builder(monkeypatch, trial):
    monkeypatch.delenv(switch.TRIAL_ENV)
    def fail(*args, **kwargs):
        raise AssertionError("default tried the experimental builder")
    monkeypatch.setattr(section, "build_section", fail)
    assert switch.dispatch(SimpleNamespace(), 0) is None
    assert not (trial / switch.CLAIM).exists()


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


def test_model_and_parameters_are_pinned(model, monkeypatch, tmp_path):
    monkeypatch.setattr(section, "build_section", lambda *a, **k: {"stator": "stub"})
    motor = SimpleNamespace(parameters={"tooth_width": 2.0})
    with switch.section_run(model, motor.parameters, {"schema": 1}):
        assert switch.dispatch(motor, 0) == {"stator": "stub"}
        with pytest.raises(section.SectionError, match="cannot change"):
            with switch.section_run(model, {}, {}):
                pass
    _new_process(monkeypatch, tmp_path / "second")
    with pytest.raises(section.SectionError, match="configuration changed"):
        with switch.section_run(model, motor.parameters, {}):
            motor.parameters["tooth_width"] = 3.0
            switch.dispatch(motor, 0)
    _new_process(monkeypatch, tmp_path / "third")
    with pytest.raises(section.SectionError, match="model changed"):
        with switch.section_run(model, {}, {}):
            model.write_text("changed", encoding="utf-8")
            switch.dispatch(SimpleNamespace(parameters={}), 0)


def test_optimisation_is_not_accepted(model):
    with pytest.raises(section.SectionError, match="optimisation"):
        with switch.section_run(model, {}, {}, purpose="optimisation"):
            pass


def test_a_run_needs_a_trial_folder_of_its_own(model, monkeypatch, tmp_path):
    def refused(match):
        with pytest.raises(section.SectionError, match=match):
            with switch.section_run(model, {}, {}):
                pass
    monkeypatch.delenv(switch.TRIAL_ENV)
    refused("isolated trial")
    work = _new_process(monkeypatch, tmp_path / "used")
    (work / ".daxis_cache.json").write_text("{}", encoding="utf-8")
    refused("earlier calculation")
    _new_process(monkeypatch, tmp_path / "elsewhere")
    monkeypatch.setattr("motor_ai_sim.workspace.root", lambda: tmp_path)
    refused("keep its files")


def test_threads_of_a_pool_get_the_model(model, monkeypatch):
    monkeypatch.setattr(section, "build_section", lambda *a, **k: {"stator": "model"})
    motor = SimpleNamespace(parameters={})
    with ThreadPoolExecutor(2) as pool:
        pool.submit(int).result()                 # its first thread is older than the run
        with switch.section_run(model, {}, {}):
            read = [pool.submit(switch.dispatch, motor, angle) for angle in range(6)]
            assert [x.result() for x in read] == [{"stator": "model"}] * 6


def test_an_error_in_a_thread_ends_the_run(model, monkeypatch):
    def fail(*args, **kwargs):
        raise ValueError("bad cut")
    monkeypatch.setattr(section, "build_section", fail)
    with pytest.raises(section.SectionError, match="run refused.*bad cut"):
        with switch.section_run(model, {}, {}):
            with ThreadPoolExecutor(1) as pool:
                pool.submit(switch.dispatch, SimpleNamespace(parameters={}), 0).exception()


_READ = """
from motor_ai_sim.cad import solidcraft_section_switch as switch
try:
    print("today" if switch.dispatch(None, 0) is None else "model")
except Exception as error:
    print("refused", error)
"""


def _child(**kwargs):
    return subprocess.run([sys.executable, "-c", _READ], capture_output=True, text=True, **kwargs).stdout


def test_a_child_process_is_refused_and_ends_the_run(model):
    with pytest.raises(section.SectionError, match="run refused.*another section source"):
        with switch.section_run(model, {}, {}):
            assert _child().startswith("refused")   # the reader hides it, the run does not


@pytest.mark.skipif(os.name == "nt", reason="fork")
def test_a_forked_pool_is_refused(model):
    import multiprocessing
    with pytest.raises(section.SectionError, match="run refused"):
        with switch.section_run(model, {}, {}):
            with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("fork")) as pool:
                assert isinstance(pool.submit(switch.dispatch, None, 0).exception(), section.SectionError)


def test_a_child_without_the_trial_variable_does_not_start(model):
    env = {k: v for k, v in os.environ.items() if k != switch.TRIAL_ENV}
    with pytest.raises(section.SectionError, match="run refused.*outside the section trial"):
        with switch.section_run(model, {}, {}):
            with pytest.raises(section.SectionError):
                _child(env=env)
    assert _child(env=env).strip() == "today"       # after the run nothing is held back


def test_two_sources_never_share_a_process_or_a_folder(model, monkeypatch, tmp_path):
    """Caches of polygons, masses, meshes and of the d axis know the parameters only."""
    monkeypatch.setattr(section, "build_section", lambda *a, **k: {"stator": "model"})
    motor = SimpleNamespace(parameters={})
    assert switch.dispatch(motor, 0) is None          # today's section, now perhaps in a cache
    with pytest.raises(section.SectionError, match="another section source"):
        with switch.section_run(model, {}, {}):
            pass
    _new_process(monkeypatch, tmp_path / "second")
    with switch.section_run(model, {}, {}):
        switch.dispatch(motor, 0)
    with switch.section_run(model, {}, {}):           # the same source again
        pass
    with pytest.raises(section.SectionError, match="another section source"):
        switch.dispatch(motor, 0)
    _new_process(monkeypatch, tmp_path / "third")
    monkeypatch.delenv(switch.TRIAL_ENV)
    assert switch.dispatch(motor, 0) is None          # read before the trial was declared
    monkeypatch.setenv(switch.TRIAL_ENV, str(tmp_path / "third"))
    with pytest.raises(section.SectionError, match="fresh process"):
        with switch.section_run(model, {}, {}):
            pass


def test_the_angle_cache_of_the_simulation_page_never_answers_for_a_model(model, monkeypatch):
    from motor_ai_sim import cadquery_geometry
    from motor_ai_sim.routes import simulation

    monkeypatch.setattr(simulation, "_current_geom_hash_and_params", lambda geo=None: ("same", None))
    monkeypatch.setattr(simulation, "_motor_geom_cache", {})
    monkeypatch.setattr(simulation, "_motor_geom_ghash", [None])
    monkeypatch.setattr(cadquery_geometry.CadQueryMotor, "_get_2d_polygons_built", lambda self, angle: {"stator": "today"})
    monkeypatch.setenv("SB_POLY_CACHE", "0")
    assert simulation._get_motor_geom(0.0) == {"stator": "today"}
    with pytest.raises(section.SectionError, match="another section source"):
        with switch.section_run(model, {}, {}):
            simulation._get_motor_geom(0.0)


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
