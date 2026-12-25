"""The workspace of a passport task (scripts/passport_full.py) names its machine when the configuration has bearings."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DIE = "TEST DIE"


@pytest.fixture
def job(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("passport_full_under_test", ROOT / "scripts" / "passport_full.py")
    pf = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pf)
    monkeypatch.setattr(pf, "DIE", DIE, raising=False)
    monkeypatch.setattr(pf, "SPEC", {"die": DIE, "inputs_subdir": "in", "machines": {
        "A": {"config": "with"}, "B": {"config": "without"}, "C": {"config": "empty"}}}, raising=False)
    src = tmp_path / "inputs" / "in"
    src.mkdir(parents=True)
    (src / "die.yaml").write_text("name: t\n")
    (src / "with.yaml").write_text("bearings: {de: X1, nde: X1, temp_c: 70}\n")
    (src / "without.yaml").write_text("duties: {}\n")
    (src / "empty.yaml").write_text("bearings: {}\n")
    for m in "ABC":
        (tmp_path / ("ws_" + m)).mkdir()
        (tmp_path / ("ws_" + m) / "motor_config.yaml").write_text("simulation: {}\n")
    return pf, tmp_path


@pytest.mark.parametrize("task", ["coupled", "cooling", "propanchor"])
def test_the_workspace_names_a_machine_that_has_bearings(job, task):
    pf, work = job
    ws = pf._task_ws(work, "A", task + "_machine_A", with_dies=True)
    assert json.loads((ws / ".family_context.json").read_text()) == {"die": DIE, "config": "with"}


def test_the_solver_finds_the_bearings_there(job, monkeypatch):
    pf, work = job
    ws = pf._task_ws(work, "A", "coupled_machine_A", with_dies=True)
    from motor_ai_sim import config, mech_losses as ml
    monkeypatch.setattr(config, "DEFAULT_CONFIG_PATH", ws / "motor_config.yaml")     # what MOTOR_AI_SIM_CONFIG sets when the task's process starts
    found, die, cfg = ml.machine_bearings()
    assert (die, cfg) == (DIE, "with")
    assert found["de"] == "X1"


@pytest.mark.parametrize("machine", ["B", "C"])
def test_a_machine_without_bearings_keeps_its_workspace_as_it_was(job, machine):
    pf, work = job
    ws = pf._task_ws(work, machine, "coupled_machine_" + machine, with_dies=True)
    assert sorted(p.relative_to(ws).as_posix() for p in ws.rglob("*") if p.is_file()) == sorted(
        ["motor_config.yaml"] + ["dies/%s/%s.yaml" % (DIE, n) for n in ("die", "with", "without", "empty")])


@pytest.mark.parametrize("task,dies", [("mech_machine_A", True), ("pwm_machine_A", False)])
def test_other_tasks_name_nothing(job, task, dies):
    pf, work = job
    assert not (pf._task_ws(work, "A", task, with_dies=dies) / ".family_context.json").exists()
