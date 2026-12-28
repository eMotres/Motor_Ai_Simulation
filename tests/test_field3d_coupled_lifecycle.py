"""Stub the child process to check coupled run promotion and cancellation."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from motor_ai_sim.field3d import coupled_result, coupled_thermal, run_format, runner, settings


def _spec(mode="steady"):
    field = dict(settings.PRESETS["quick"], solve_type="coupled")
    field["coupled"] = {"solve_to": mode, "max_passes": 8, "tol_k": 2.0,
                        "damping": 0.5, "thermal_settings": {}}
    return {"settings": settings.validate(field), "motor_file": "example"}


def _result(work: Path, *, valid=True, mode="steady"):
    balance = {"losses_in_W": 100.0, "model_input_W": 100.0,
               "heat_out_W": 100.0 if valid else 90.0,
               "relative_error": 0.0 if valid else 0.1, "limit": 0.005}
    verdict = {"converged": True}
    losses = {key: 0.0 for key in coupled_thermal.ALL_TERMS}
    losses["copper_dc_slot"] = 100.0
    thermal = {"coupling": verdict, "field": {"components": {}},
               "retained_state": {"peak_bytes": 1000, "peak_kind": "bounded",
                                  "buffers": {"mesh": 400, "coils": 100}},
               "em_summary": {"nonlinear_converged": True}, "solve_to": mode,
               "temperatures_C": {"coil": 80.0}, "losses_W": losses,
               "heat_balance": balance, "balances": [balance] * 3, "passes": 3,
               "pass_log": [{"pass": 3, "angles": 96, "balance": balance}]}
    if mode == "continuous":
        thermal["continuous_rating"] = {"verified": True, "record_is_s1": True,
                                         "I_cont_A_rms": 42.0}
    (work / "thermal.json").write_text(json.dumps(thermal), encoding="utf-8")
    doc = {"solve_type": "coupled", "states": [{} for _ in range(96)],
           "series": {"torque_Nm": [0.0] * 96},
           "thermal": {"file": "thermal.json", "passes": 3, "heat_balance": balance}}
    (work / "run.json").write_text(json.dumps(doc), encoding="utf-8")
    return doc


@pytest.mark.parametrize("mode", ["steady", "continuous"])
def test_settings_keep_field_limit_and_nested_mode(mode):
    s = _spec(mode)["settings"]
    assert s["max_iter"] == settings.PRESETS["quick"]["max_iter"]
    assert s["coupled"]["solve_to"] == mode
    old = settings.validate(settings.PRESETS["quick"])
    assert "coupled" not in old
    assert old["solve_type"] == "period"
    assert settings.limits("coupled")["memory_gb"] <= 20.0
    assert settings.limits("coupled")["process_gb"] * (settings.side_by_side("coupled") + 1) <= 20.0


def test_coupled_settings_reject_silent_loop_changes():
    raw = dict(settings.PRESETS["quick"], solve_type="coupled",
               coupled={"max_passes": True, "tol_k": 2.0, "damping": 0.5,
                        "limits": {"magent_c": 120.0}})
    with pytest.raises(settings.SettingsError) as exc:
        settings.validate(raw)
    fields = {p["field"] for p in exc.value.problems}
    assert {"coupled.max_passes", "coupled.limits.magent_c"} <= fields


def test_balance_and_final_angles_are_required(tmp_path):
    doc = _result(tmp_path)
    assert coupled_result.validate(tmp_path, doc)["temperatures_C"]["coil"] == 80.0
    doc = _result(tmp_path, valid=False)
    with pytest.raises(ValueError, match="balance"):
        coupled_result.validate(tmp_path, doc)
    doc = _result(tmp_path)
    doc["states"].pop()
    with pytest.raises(ValueError, match="96"):
        coupled_result.validate(tmp_path, doc)
    with pytest.raises(run_format.FormatError, match="missing"):
        run_format.check_whole(tmp_path, {**_result(tmp_path), "status": "done", "files": {}})


@pytest.mark.parametrize("mode", ["steady", "continuous"])
def test_runner_promotes_only_complete_run(tmp_path, monkeypatch, mode):
    class Child:
        returncode = 0
        pid = 123
        def poll(self):
            return 0

    monkeypatch.setattr(runner, "_motor_file", lambda text, work: work / runner.MOTOR)
    monkeypatch.setattr(runner, "_env", lambda motor, kind, lim: {})
    monkeypatch.setattr(runner.Run, "open", lambda work: object())
    monkeypatch.setattr(runner.subprocess, "Popen", lambda *a, **k: Child())
    monkeypatch.setattr(runner, "_watch", lambda proc, work, progress, cancelled, lim, poll: (_result(work, mode=mode), 1.0)[1])
    folder = tmp_path / "complete"
    runner.run(folder, _spec(mode), lambda p: None, lambda: False)
    assert folder.is_dir() and not (tmp_path / "complete.part").exists()
    assert coupled_result.validate(folder, json.loads((folder / "run.json").read_text()))


def test_cancel_and_bad_balance_leave_no_result(tmp_path, monkeypatch):
    class Child:
        returncode = 0
        pid = 123
        def poll(self):
            return 0

    monkeypatch.setattr(runner, "_motor_file", lambda text, work: work / runner.MOTOR)
    monkeypatch.setattr(runner, "_env", lambda motor, kind, lim: {})
    monkeypatch.setattr(runner.Run, "open", lambda work: object())
    monkeypatch.setattr(runner.subprocess, "Popen", lambda *a, **k: Child())
    monkeypatch.setattr(runner, "_watch", lambda proc, work, progress, cancelled, lim, poll: (_result(work, valid=False), 1.0)[1])
    bad = tmp_path / "bad"
    with pytest.raises(runner.RunFailed, match="balance"):
        runner.run(bad, _spec(), lambda p: None, lambda: False)
    assert not bad.exists() and not (tmp_path / "bad.part").exists()
    monkeypatch.setattr(runner, "_watch", lambda proc, work, progress, cancelled, lim, poll: (_result(work), 1.0)[1])
    stopped = tmp_path / "stopped"
    calls = iter((False, True))
    with pytest.raises(runner.RunCancelled):
        runner.run(stopped, _spec(), lambda p: None, lambda: next(calls))
    assert not stopped.exists() and not (tmp_path / "stopped.part").exists()


def test_memory_override_cannot_raise_aggregate_cap(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(runner, "_motor_file", lambda text, work: work / runner.MOTOR)
    def environment(motor, kind, limits):
        seen.update(limits)
        return {}
    monkeypatch.setattr(runner, "_env", environment)
    class Child:
        returncode = 0
        pid = 123
        def poll(self):
            return 0
    monkeypatch.setattr(runner.subprocess, "Popen", lambda *a, **k: Child())
    monkeypatch.setattr(runner.Run, "open", lambda work: object())
    monkeypatch.setattr(runner, "_watch", lambda proc, work, progress, cancelled, lim, poll: (_result(work), 1.0)[1])
    runner.run(tmp_path / "capped", _spec(), lambda p: None, lambda: False,
               limits={"memory_gb": 100.0, "process_gb": 100.0})
    assert seen["memory_gb"] <= 20.0
    assert seen["process_gb"] * (settings.side_by_side("coupled") + 1) <= 20.0


def test_limit_snapshot_prefers_request_and_caps_magnet(monkeypatch):
    from motor_ai_sim import winding_limit, coupled_time_to_limit
    from motor_ai_sim.routes import field3d, motor_view
    monkeypatch.setattr(motor_view, "_motor", lambda die, config, auth:
                        (die, config, None, {"applications": ["robot"]}))
    monkeypatch.setattr(winding_limit, "for_solve", lambda body: 180.0)
    monkeypatch.setattr(winding_limit, "peak_for_solve", lambda body: 200.0)
    monkeypatch.setattr(coupled_time_to_limit, "magnet_card_limit", lambda grade: (120.0, "card"))
    inputs = {"die": "public-example", "config": "example"}
    materials = {"assignment": {"magnet": "F45SH"}}
    saved, problems = field3d._coupled_limits(None, inputs, materials, None, "continuous")
    assert not problems
    assert saved["winding_continuous_c"] == 180.0
    assert saved["winding_peak_c"] == 200.0
    assert saved["magnet_c"] == 120.0
    assert saved["application"] == "robot"
    asked, problems = field3d._coupled_limits({"winding_continuous_c": 150.0,
                                               "magnet_c": 140.0}, inputs, materials,
                                              None, "continuous")
    assert not problems
    assert asked["winding_continuous_c"] == 150.0
    assert asked["magnet_c"] == 120.0
    assert asked["origin"]["magnet_c"] == "magnet_card_clamp"
