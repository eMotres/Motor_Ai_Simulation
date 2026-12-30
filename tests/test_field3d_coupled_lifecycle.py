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


def test_route_bearing_is_final_map_reading_only(monkeypatch):
    from motor_ai_sim import mech_losses
    from motor_ai_sim.routes import field3d

    seen = []
    def read(field):
        seen.append(field)
        return (0.0, "shaft ends")
    monkeypatch.setattr(mech_losses, "bearing_temp_from_map", read)
    doc = {"solver": {"converged": True}, "inputs": {"bearing_temp_c": 82.0}}
    final = {"components": {"shaft_ends": {"avg": 0.0}}}
    thermal = {"field": final}
    answer = field3d._answer_with_settled_bearing(doc, thermal)
    assert answer["solver"]["settled"]["bearing_temp_c"] == 0.0
    assert seen == [final]
    assert doc == {"solver": {"converged": True}, "inputs": {"bearing_temp_c": 82.0}}
    assert thermal == {"field": final}
    assert field3d._answer_with_settled_bearing(doc, None) is doc


def _ring_field(inner_a=90.0, outer_a=65.0, *, second=True):
    ends = [{"end": "A", "card": "Synthetic Bearing A", "inner_ring_c": inner_a,
             "balls_c": 76.0, "outer_ring_c": outer_a, "holder_c": 55.0,
             "shaft_seat_mean_c": 88.0, "friction_W": 2.0}]
    if second:
        ends.append({"end": "B", "card": "Synthetic Bearing B", "inner_ring_c": 68.0,
                     "balls_c": 67.0, "outer_ring_c": 66.0, "holder_c": 60.0,
                     "shaft_seat_mean_c": 70.0, "friction_W": 1.0})
    return {"cooling": {"bearing_node": {"ends": ends}}}


def test_bearing_rings_reads_two_one_or_no_final_nodes_without_inventing_temperatures():
    from motor_ai_sim.field3d import coupled

    rows = coupled.bearing_rings(_ring_field())
    assert [row["end"] for row in rows] == ["A", "B"]
    assert rows[0] == {"end": "A", "card": "Synthetic Bearing A", "inner_ring_C": 90.0,
                       "balls_C": 76.0, "outer_ring_C": 65.0, "holder_C": 55.0,
                       "shaft_seat_C": 88.0, "difference_K": 25.0}
    assert [row["end"] for row in coupled.bearing_rings(_ring_field(second=False))] == ["A"]
    assert coupled.bearing_rings({}) == []
    assert coupled.bearing_rings({"cooling": {"bearing_node": {"ends": []}}}) == []
    field = _ring_field(second=False)
    field["cooling"]["bearing_node"]["ends"][0]["inner_ring_c"] = float("nan")
    assert coupled.bearing_rings(field) == []
    field["cooling"]["bearing_node"]["ends"][0]["inner_ring_c"] = True
    assert coupled.bearing_rings(field) == []
    field["cooling"]["bearing_node"]["ends"][0]["inner_ring_c"] = 1e308
    field["cooling"]["bearing_node"]["ends"][0]["outer_ring_c"] = -1e308
    assert coupled.bearing_rings(field) == []
    field["cooling"]["bearing_node"]["ends"][0]["inner_ring_c"] = 90.125
    field["cooling"]["bearing_node"]["ends"][0]["outer_ring_c"] = 65.0
    field["cooling"]["bearing_node"]["ends"][0]["balls_c"] = float("inf")
    assert coupled.bearing_rings(field)[0]["inner_ring_C"] == 90.125
    assert coupled.bearing_rings(field)[0]["balls_C"] is None


@pytest.mark.parametrize("difference, warned", [(20.0, False), (20.1, True)])
def test_final_map_rings_are_saved_in_both_docs_with_existing_warnings(difference, warned):
    from motor_ai_sim.field3d import coupled

    field = _ring_field(inner_a=85.0 + difference, outer_a=85.0, second=False)
    field["warnings"] = [{"code": "bearing_card_missing", "end": "B"},
                         {"code": "synthetic_final_warning"}]
    old = {"code": "synthetic_existing_warning"}
    stale = {"code": "bearing_rings_apart", "ends": ["B"], "difference_K": 30.0}
    thermal = {"warnings": [old, stale], "pass_log": [{"warnings": [{"code": "bearing_rings_apart"}]}]}
    doc = {"warnings": [old, stale], "thermal": {"warnings": [old, stale]}}
    coupled._save_bearing_rings(field, thermal, doc)
    assert thermal["bearing_rings"] == doc["thermal"]["bearing_rings"]
    assert json.loads(json.dumps(doc))["thermal"]["bearing_rings"] == thermal["bearing_rings"]
    assert thermal["pass_log"] == [{"warnings": [{"code": "bearing_rings_apart"}]}]
    for saved in (thermal, doc, doc["thermal"]):
        codes = [item["code"] for item in saved["warnings"]]
        assert codes.count("synthetic_existing_warning") == 1
        assert codes.count("synthetic_final_warning") == 1
        assert codes.count("bearing_card_missing") == 1
        assert codes.count("bearing_rings_apart") == int(warned)
        if warned:
            assert saved["warnings"][-1] == {"code": "bearing_rings_apart", "ends": ["A"],
                                              "difference_K": 20.1}
    coupled._save_bearing_rings({}, thermal, doc)
    assert "bearing_rings" not in thermal and "bearing_rings" not in doc["thermal"]
    assert all(w["code"] != "bearing_rings_apart" for w in doc["warnings"])


def test_route_bearing_preserves_existing_settled_values(monkeypatch):
    from motor_ai_sim import mech_losses
    from motor_ai_sim.routes import field3d

    monkeypatch.setattr(mech_losses, "bearing_temp_from_map", lambda field: (43.25, "shaft ends"))
    settled = {"coil_temp_c": 81.0, "magnet_temp_c": 72.0}
    solver = {"settled": settled}
    doc = {"solver": solver}
    answer = field3d._answer_with_settled_bearing(doc, {"field": {"components": {}}})
    assert answer["solver"]["settled"] == {**settled, "bearing_temp_c": 43.25}
    assert answer["solver"] is not solver
    assert answer["solver"]["settled"] is not settled
    assert doc == {"solver": {"settled": {"coil_temp_c": 81.0, "magnet_temp_c": 72.0}}}


def test_route_bearing_without_final_field_is_unavailable():
    from motor_ai_sim.routes import field3d

    assert field3d._settled_bearing_c({}) is None
    assert field3d._answer_with_settled_bearing({"inputs": {"bearing_temp_c": 82.0}},
                                                  {})["solver"]["settled"]["bearing_temp_c"] is None


def test_one_exposes_final_bearing_without_mutating_saved_doc(monkeypatch, tmp_path):
    from fastapi import Response
    from motor_ai_sim.routes import field3d

    doc = {"solve_type": "coupled", "inputs": {"bearing_temp_c": 82.0},
           "solver": {"settled": {"coil_temp_c": 80.0}}, "states": []}
    thermal = {"field": {"components": {"shaft_ends": {"avg": 49.0}}}}
    class Run:
        id = "test-run"
        folder = tmp_path
        def __init__(self):
            self.doc = doc
        def has_coil(self):
            return False
    monkeypatch.setattr(field3d, "_run", lambda run_id: Run())
    monkeypatch.setattr(field3d.ST, "validate_coupled", lambda folder, saved: thermal)
    monkeypatch.setattr(field3d.ST, "link", lambda run: "test-link")
    monkeypatch.setattr(field3d.ST, "size", lambda run: 0)
    monkeypatch.setattr(field3d.C, "stored_2d", lambda *args: {})
    monkeypatch.setattr(field3d.C, "tables", lambda *args: {})
    monkeypatch.setattr(field3d, "_settled_bearing_c", lambda value: 49.0)
    response = Response()
    answer = field3d.one("test-run", response)
    assert answer["solver"]["settled"] == {"coil_temp_c": 80.0, "bearing_temp_c": 49.0}
    assert answer["thermal"] is thermal
    assert doc["solver"]["settled"] == {"coil_temp_c": 80.0}
    assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize("reading", [None, (None, ""), (True, "shaft"),
                                      (float("nan"), "shaft"), (float("inf"), "shaft")])
def test_route_bearing_missing_or_invalid_is_unavailable(monkeypatch, reading):
    from motor_ai_sim import mech_losses
    from motor_ai_sim.routes import field3d

    monkeypatch.setattr(mech_losses, "bearing_temp_from_map", lambda field: reading)
    answer = field3d._answer_with_settled_bearing(
        {"solver": {"settled": {"coil_temp_c": 80.0}}}, {"field": {}})
    assert answer["solver"]["settled"] == {"coil_temp_c": 80.0,
                                               "bearing_temp_c": None}


@pytest.mark.parametrize("error, expected", [
    (ValueError("thermal residual 3.2 K exceeds 2.0 K"),
     "thermal residual 3.2 K exceeds 2.0 K"),
    ("temperature 173 C exceeds limit 150 C",
     "temperature 173 C exceeds limit 150 C"),
    ({"error": "temperature 173 C exceeds limit 150 C",
      "error_code": "temperature_limit", "invalid_parameters": {"limit_c": 150}},
     "temperature 173 C exceeds limit 150 C"),
])
def test_child_error_reason_preserves_human_numbers(error, expected):
    from fastapi import HTTPException
    from motor_ai_sim.field3d import child

    exception = error if isinstance(error, BaseException) else HTTPException(422, detail=error)
    assert child._why(exception) == expected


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
