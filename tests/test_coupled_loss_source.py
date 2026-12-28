"""The 3-D source enters the established loop without changing its 2-D seam."""
from __future__ import annotations

import pytest


class StubSource:
    def __init__(self):
        self.calls = []
        self.latest_em = None
        self.final = False
        self.final_shift = 0.0
        self.final_bearing_shift = 0.0
        self.stop_after_em = False

    def check_cancelled(self, body):
        if self.stop_after_em and any(call[0] == "em" for call in self.calls):
            from motor_ai_sim.routes.coupled import _LoopCancelled
            raise _LoopCancelled()
        self.calls.append(("cancel", body.get("run_id")))

    def solve_em(self, *, body, coil_temp_c, magnet_temp_c, inverter=None,
                 controller=None, fresh=False, ledger=False):
        self.calls.append(("em", coil_temp_c, magnet_temp_c,
                           bool(ledger), 96 if self.final else 48))
        self.latest_em = {"summary": {"T_em_avg_Nm": 1.0,
                                      "P_loss_total_W": 100.0,
                                      "I_phase_rms_A": float(body.get("I_phase_rms") or 0)},
                          "losses": {"copper_dc_slot": 100.0},
                          "n_angles": 96 if self.final else 48}
        return self.latest_em

    def solve_thermal(self, **kw):
        self.calls.append(("thermal", kw["coil_temp_c"], kw["em"]))
        bearing_c = (90.0 if kw["em"]["summary"].get(
            "I_phase_rms_A") == 12.0 else 80.0)
        if self.final:
            bearing_c += self.final_bearing_shift
        return {"cooling": {"bearing_node": {"mode": "solved",
                                               "t_bearing_max_c": bearing_c}},
                "components": {"winding": {"avg": 80.0 +
                                                   (self.final_shift if self.final else 0.0)},
                               "magnet": {"avg": 50.0}}}

    def request_final_pass(self):
        self.final = True


def test_default_em_arguments_match_the_existing_2d_path(monkeypatch):
    from motor_ai_sim.routes import coupled as cp
    from motor_ai_sim.routes import simulation

    seen = []
    def fake_transient(*, I_phase_rms, drive, fresh, coil_temp_c,
                       magnet_temp_c, eddy, rotor_eddy, field_snapshot,
                       ledger, restore, ledger_probe):
        seen.append({"I_phase_rms": I_phase_rms, "drive": drive,
                     "fresh": fresh, "coil_temp_c": coil_temp_c,
                     "magnet_temp_c": magnet_temp_c, "eddy": eddy,
                     "rotor_eddy": rotor_eddy,
                     "field_snapshot": field_snapshot, "ledger": ledger,
                     "restore": restore, "ledger_probe": ledger_probe})
        return {"summary": {"x": 1.0}}
    monkeypatch.setattr(simulation, "get_fem_transient", fake_transient)
    body = {"I_phase_rms": 7.25, "drive": "sine", "fresh": False}
    out = cp._em_run_in(body, coil_temp_c=81.125,
                        magnet_temp_c=42.5, ledger=True)
    assert out == {"summary": {"x": 1.0}}
    assert seen == [{**body, "coil_temp_c": 81.125,
                     "magnet_temp_c": 42.5, "eddy": True,
                     "rotor_eddy": True, "field_snapshot": True,
                     "ledger": True, "fresh": False, "restore": False,
                     "ledger_probe": False, "drive": "current"}]


def test_source_dispatch_keeps_2d_solver_and_store_unread(monkeypatch):
    from motor_ai_sim.coupled_loss_source import installed
    from motor_ai_sim.routes import coupled as cp
    from motor_ai_sim.routes import simulation, thermal

    source = StubSource()
    monkeypatch.setattr(simulation, "get_fem_transient",
                        lambda **kw: pytest.fail("2-D EM was called"))
    monkeypatch.setattr(thermal, "solve_thermal_field",
                        lambda **kw: pytest.fail("2-D lookup was called"))
    with installed(source):
        em = cp._em_run_in({"run_id": "stub"}, coil_temp_c=81,
                           magnet_temp_c=42, ledger=True)
        capture = {}
        cp._thermal_solve({}, {}, coil_temp_c=81, magnet_temp_c=42,
                          rpm=1000, capture=capture)
        assert capture["em"] is em
        assert cp._attach_coupling(em, {"converged": True}) is False
        assert cp._register_answer_pass("final", {}, em,
                                        coil_temp_c=81, magnet_temp_c=42)["registered"] is False
    assert source.calls[0] == ("cancel", "stub")
    assert source.calls[1] == ("em", 81.0, 42, True, 48)
    assert source.calls[2][0] == "thermal"


def test_source_scope_suppresses_legacy_filing_and_restores_context(monkeypatch):
    from motor_ai_sim import run_recording
    from motor_ai_sim import coupled_loss_source as seam
    from motor_ai_sim.routes import coupled

    source = StubSource()
    observed = []
    def loop(body, authorization):
        observed.append((seam.current() is source,
                         run_recording.suppressed(), body))
        return {"ok": True}
    monkeypatch.setattr(coupled, "_run", loop)
    original = {"run_id": "stub"}
    assert seam.run_with_source(source, original) == {"ok": True}
    assert observed == [(True, True, original)]
    assert seam.current() is None
    assert not run_recording.suppressed()


def test_source_scope_restores_context_after_stop(monkeypatch):
    from motor_ai_sim import run_recording
    from motor_ai_sim import coupled_loss_source as seam
    from motor_ai_sim.routes import coupled

    def stopped(body, authorization):
        raise RuntimeError("stopped")
    monkeypatch.setattr(coupled, "_run", stopped)
    with pytest.raises(RuntimeError, match="stopped"):
        seam.run_with_source(StubSource(), {})
    assert seam.current() is None
    assert not run_recording.suppressed()


def test_detail_text_handles_http_and_solver_errors():
    from fastapi import HTTPException
    from motor_ai_sim.routes.coupled import _detail_text

    assert _detail_text(HTTPException(422, detail={"error": "invalid point"})) == "invalid point"
    assert _detail_text(HTTPException(422, detail="invalid point")) == "invalid point"
    assert _detail_text(KeyError("ledger")) == "'ledger'"


def _loop_fixture(monkeypatch):
    from motor_ai_sim.routes import coupled as cp
    from tests.test_coupled import COOLING, EM_BODY

    monkeypatch.setattr(cp, "_preflight", lambda body, **kw: None)
    monkeypatch.setattr(cp, "_ttl_step", lambda *a, **kw: None)
    monkeypatch.setattr(cp, "_br_cold_start_c", lambda body: None)
    monkeypatch.setattr(cp, "_last_store_path",
                        lambda: pytest.fail("2-D last result changed"))
    body = {**EM_BODY, "thermal_settings": COOLING,
            "coil_temp_c": 80.0, "magnet_temp_c": 50.0,
            "max_iter": 3, "tol_k": 1.0, "mechanical": False,
            "cold_constants": False,
            "coupled_limits": {"winding_continuous_c": 80.0,
                               "winding_peak_c": 100.0,
                               "magnet_c": None, "application": None}}
    return cp, body


def test_shared_loop_settles_and_validates_final_96(monkeypatch):
    from motor_ai_sim.coupled_loss_source import run_with_source

    cp, body = _loop_fixture(monkeypatch)
    source = StubSource()
    result = run_with_source(source, body)
    assert result["coupling"]["converged"] is True
    assert result["coupling"]["history"][-1]["angles"] == 96
    assert [call[-1] for call in source.calls if call[0] == "em"] == [48, 96]
    assert result["coupling"]["coil_temp_c"] == 80.0


def test_shared_loop_rejects_unsettled_final_map(monkeypatch):
    from motor_ai_sim.coupled_loss_source import run_with_source
    from fastapi import HTTPException

    cp, body = _loop_fixture(monkeypatch)
    source = StubSource()
    source.final_shift = 3.0
    with pytest.raises(HTTPException) as exc:
        run_with_source(source, body)
    assert exc.value.detail["error_code"] == "coupled_source_final_not_settled"
    assert [call[-1] for call in source.calls if call[0] == "em"] == [48, 96]


def test_shared_loop_rejects_final_bearing_feedback(monkeypatch):
    from motor_ai_sim.coupled_loss_source import run_with_source
    from fastapi import HTTPException

    cp, body = _loop_fixture(monkeypatch)
    source = StubSource()
    source.final_bearing_shift = 6.0
    with pytest.raises(HTTPException) as exc:
        run_with_source(source, body)
    assert exc.value.detail["error_code"] == "coupled_source_final_not_settled"


@pytest.mark.parametrize("run_id", ["", "fixture-run"])
def test_shared_loop_stop_is_not_a_partial_result(monkeypatch, run_id):
    from motor_ai_sim.coupled_loss_source import run_with_source
    from motor_ai_sim.coupled_loss_source import current
    from motor_ai_sim import run_recording
    from fastapi import HTTPException

    cp, body = _loop_fixture(monkeypatch)
    body["run_id"] = run_id
    source = StubSource()
    source.stop_after_em = True
    with pytest.raises(HTTPException) as exc:
        run_with_source(source, body)
    assert exc.value.status_code == 499
    assert not source.final
    assert [call[0] for call in source.calls].count("em") == 1
    assert not any(call[0] == "thermal" for call in source.calls)
    assert current() is None
    assert not run_recording.suppressed()


@pytest.mark.parametrize("run_id", ["", "fixture-run"])
def test_source_cancel_check_runs_with_any_run_id(monkeypatch, run_id):
    from motor_ai_sim.coupled_loss_source import installed
    from motor_ai_sim.routes import coupled as cp

    monkeypatch.setattr(cp._JOBS, "is_cancelled", lambda _run_id: False)
    source = StubSource()
    source.stop_after_em = True
    source.calls.append(("em", 80.0, 50.0, False, 48))
    with installed(source):
        with pytest.raises(cp._LoopCancelled):
            cp._check_cancelled(run_id)


@pytest.mark.parametrize("settings, code", [
    (None, "coupled_source_cooling_missing"),
    ({"airSpeedSource": "propeller"}, "coupled_source_propeller_cooling"),
])
def test_source_requires_isolated_cooling(monkeypatch, settings, code):
    from motor_ai_sim.coupled_loss_source import run_with_source
    from fastapi import HTTPException

    cp, body = _loop_fixture(monkeypatch)
    if settings is None:
        body.pop("thermal_settings")
    else:
        body["thermal_settings"] = settings
    with pytest.raises(HTTPException) as exc:
        run_with_source(StubSource(), body)
    assert exc.value.detail["error_code"] == code


def test_continuous_mode_final_96_uses_verified_current(monkeypatch):
    from motor_ai_sim.coupled_loss_source import run_with_source

    cp, body = _loop_fixture(monkeypatch)
    source = StubSource()
    body["solve_to"] = "continuous"
    monkeypatch.setattr(cp, "_continuous_rating_for_loop", lambda *a, **kw: {
        "ok": True, "feasible": True, "I_cont_A_rms": 12.0,
        "limiting_part": "winding", "limits_c": {"winding": 80.0},
        "temperatures_c": {"winding": 80.0, "magnet": 50.0},
        "winding_basis": "mean"})

    def verified(*a, **kw):
        point = dict(body, I_phase_rms=12.0)
        em = source.solve_em(body=point, coil_temp_c=80.0,
                             magnet_temp_c=50.0)
        field = source.solve_thermal(body=point, cooling={}, coil_temp_c=80.0,
                                     magnet_temp_c=50.0, rpm=1000.0,
                                     bearing_temp_c=None, em=em)
        return {"verified": True, "passes": 1, "miss_K": 0.0,
                "I_cont_A_rms": 12.0, "coil_temp_c": 80.0,
                "magnet_temp_c": 50.0, "em": em, "field": field,
                "readings_c": {"winding": 80.0},
                "limiting_part": "winding", "map_c": {"coil": 80.0,
                "magnet": 50.0}, "settled": True, "residual_K": {}}
    monkeypatch.setattr(cp, "_s1_verify", verified)
    result = run_with_source(source, body)
    assert result["coupling"]["continuous_rating"]["verified"] is True
    assert result["coupling"]["continuous_rating"]["record_is_s1"] is True
    assert source.latest_em["summary"]["I_phase_rms_A"] == 12.0
    assert source.latest_em["n_angles"] == 96
    assert result["coupling"]["history"][-1]["bearing_temp_c"] == 90.0
    assert result["coupling"]["residual_bearing_K"] == 0.0


def test_continuous_mode_rejects_unverified_current(monkeypatch):
    from motor_ai_sim.coupled_loss_source import run_with_source
    from fastapi import HTTPException

    cp, body = _loop_fixture(monkeypatch)
    body["solve_to"] = "continuous"
    source = StubSource()
    monkeypatch.setattr(cp, "_continuous_rating_for_loop", lambda *a, **kw: {
        "ok": False, "feasible": False, "verified": False})
    with pytest.raises(HTTPException) as exc:
        run_with_source(source, body)
    assert exc.value.detail["error_code"] == "coupled_source_s1_unverified"
    assert not source.final


def _baseline_run_from_diff(cp):
    """Rebuild the original 2-D loop from its pinned revision's diff."""
    import ast
    import re
    import shutil
    import subprocess
    from pathlib import Path

    path = Path(cp.__file__).resolve()
    repo = path.parents[3]
    relative = path.relative_to(repo).as_posix()
    if shutil.which("git") is None:
        pytest.skip("parity baseline requires the git executable")
    original_revision = "a96511cb9db247cea3d086005cb6b3f8a5bd73fa"
    try:
        proc = subprocess.run(["git", "diff", original_revision, "--", relative],
                              cwd=repo, capture_output=True, text=True)
    except OSError:
        pytest.skip("parity baseline cannot launch the git executable")
    if proc.returncode:
        pytest.skip("parity baseline requires git worktree metadata and the original revision")
    if not proc.stdout.strip():
        pytest.skip("parity baseline has no diff from the original 2-D loop")
    current = path.read_text(encoding="utf-8").splitlines(keepends=True)
    diff = proc.stdout.splitlines(keepends=True)
    original, cursor, index = [], 0, 0
    while index < len(diff):
        head = re.match(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@", diff[index])
        if head is None:
            index += 1
            continue
        start = int(head.group(1)) - 1
        original.extend(current[cursor:start])
        index += 1
        expected, old = [], []
        while index < len(diff) and not diff[index].startswith("@@ "):
            line = diff[index]
            if line.startswith(" "):
                expected.append(line[1:]); old.append(line[1:])
            elif line.startswith("+"):
                expected.append(line[1:])
            elif line.startswith("-"):
                old.append(line[1:])
            index += 1
        assert current[start:start + len(expected)] == expected
        original.extend(old)
        cursor = start + len(expected)
    original.extend(current[cursor:])
    tree = ast.parse("".join(original))
    node = next(n for n in tree.body
                if isinstance(n, ast.FunctionDef) and n.name == "_run")
    node.name = "_baseline_run"
    namespace = cp.__dict__
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), "exec"),
         namespace)
    return namespace["_baseline_run"]


def test_parity_baseline_skips_without_git(monkeypatch):
    from motor_ai_sim.routes import coupled as cp
    import shutil
    import subprocess

    monkeypatch.setattr(shutil, "which", lambda executable: None)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k:
                        pytest.fail("git must not run when unavailable"))
    with pytest.raises(pytest.skip.Exception, match="requires the git executable"):
        _baseline_run_from_diff(cp)


def test_default_2d_loop_is_bit_exact_to_pre_edit_loop(monkeypatch):
    """Compare all default output numbers and pass calls with the old loop."""
    from motor_ai_sim.routes import coupled as cp
    from tests.test_coupled import COOLING, EM_BODY

    baseline = _baseline_run_from_diff(cp)
    calls = []
    monkeypatch.setattr(cp, "_preflight", lambda *a, **kw: None)
    monkeypatch.setattr(cp, "_cycle_inputs", lambda *a, **kw: None)
    monkeypatch.setattr(cp, "_ttl_step", lambda *a, **kw: None)
    monkeypatch.setattr(cp, "_br_cold_start_c", lambda *a, **kw: None)
    monkeypatch.setattr(cp, "_magnet_over_limit_block", lambda *a, **kw: {})
    monkeypatch.setattr(cp, "_coupled_history_key", lambda *a, **kw: "fixture")
    monkeypatch.setattr(cp, "_sine_state_key", lambda *a, **kw: "fixture")
    monkeypatch.setattr(cp, "_remember_last", lambda *a, **kw: None)
    monkeypatch.setattr(cp, "_register_answer_pass", lambda *a, **kw: {})
    monkeypatch.setattr(cp, "_attach_coupling", lambda *a, **kw: False)
    monkeypatch.setattr(cp, "_note_solved_build", lambda *a, **kw: False)
    monkeypatch.setattr(cp, "_name_older_saved_run", lambda *a, **kw: None)
    monkeypatch.setattr(cp.time, "time", lambda: 1000.0)

    class EmptyHistory:
        def get(self, key): return None
        def put(self, *a, **kw): return None
    monkeypatch.setattr(cp, "_COUPLED_HISTORY", EmptyHistory())
    monkeypatch.setattr(cp, "_SINE_STATE_HISTORY", EmptyHistory())

    def em(body, *, coil_temp_c, magnet_temp_c, **kw):
        calls.append(("em", coil_temp_c, magnet_temp_c))
        return {"summary": {"P_loss_total_W": 100.0,
                            "T_em_avg_Nm": 1.0, "rpm": 1000.0,
                            "I_phase_rms_A": 20.0},
                "computed_at": "fixture"}

    def thermal(body, cooling, *, coil_temp_c, magnet_temp_c, rpm, **kw):
        calls.append(("thermal", coil_temp_c, magnet_temp_c))
        return {"components": {"winding": {"avg": 100.0, "max": 101.0},
                               "magnet": {"avg": 50.0, "max": 51.0}}}
    monkeypatch.setattr(cp, "_em_run", em)
    monkeypatch.setattr(cp, "_thermal_solve", thermal)
    body = {**EM_BODY, "rpm": 1000.0, "thermal_settings": COOLING,
            "coil_temp_c": 80.0, "magnet_temp_c": 50.0,
            "max_iter": 2, "tol_k": 0.01, "cold_constants": False,
            "mechanical": False}
    old = baseline(dict(body))
    old_calls = list(calls)
    calls.clear()
    new = cp._run(dict(body))
    assert new == old
    assert calls == old_calls
    assert calls[:3] == [("em", 80.0, 50.0),
                         ("thermal", 80.0, 50.0),
                         ("em", 90.0, 50.0)]
