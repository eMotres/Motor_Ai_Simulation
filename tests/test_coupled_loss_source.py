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
        self.persistent_final_shift = False
        self.final_map = None                                 # winding in -> winding out of the last passes
        self.stop_after_em = False
        self.stop_after_final_thermal = False

    def check_cancelled(self, body):
        if self.stop_after_final_thermal and any(
                call[0] == "thermal" and call[2].get("n_angles") == 96
                for call in self.calls):
            from motor_ai_sim.routes.coupled import _LoopCancelled
            raise _LoopCancelled()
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
            bearing_c = ((float(kw["bearing_temp_c"] or bearing_c)
                          if self.persistent_final_shift else bearing_c)
                         + self.final_bearing_shift)
        if self.final and self.final_map is not None:
            return {"cooling": {"bearing_node": {"mode": "solved", "t_bearing_max_c": bearing_c}},
                    "components": {"winding": {"avg": self.final_map(float(kw["coil_temp_c"]))},
                                   "magnet": {"avg": 50.0}}}
        return {"cooling": {"bearing_node": {"mode": "solved",
                                               "t_bearing_max_c": bearing_c}},
                "components": {"winding": {"avg": (
                    float(kw["coil_temp_c"]) if self.final and self.persistent_final_shift
                    else 80.0) + (self.final_shift if self.final else 0.0)},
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
    source.persistent_final_shift = True
    with pytest.raises(HTTPException) as exc:
        run_with_source(source, body)
    assert exc.value.detail["error_code"] == "coupled_source_final_not_settled"
    assert [call[-1] for call in source.calls if call[0] == "em"] == [48, 96, 96]


def test_final_96_retries_same_current_and_adopts_second_input(monkeypatch):
    from motor_ai_sim.coupled_loss_source import run_with_source

    cp, body = _loop_fixture(monkeypatch)
    source = StubSource()
    source.final_shift = 3.0
    result = run_with_source(source, body)
    finals = [row for row in result["coupling"]["history"]
              if row.get("phase") == "final_96"]
    assert len(finals) == 2
    assert [row["T_coil_in"] for row in finals] == [80.0, 83.0]
    assert finals[0]["current_A_rms"] == finals[1]["current_A_rms"]
    assert result["coupling"]["coil_temp_c"] == 83.0
    assert result["coupling"]["residual_coil_K"] == 0.0
    assert source.latest_em["n_angles"] == 96


def _hot_magnets(x):
    """14 K cooler where the loop settled at 80, and the hotter the more is lost for good."""
    return 66.0 - 0.5 * (x - 80.0)


def test_final_96_finds_the_point_that_lies_below_the_loop(monkeypatch):
    """By hand: the last passes give 66 - (x - 80)/2.  From 80 they miss by -14 K, from 66 by +7 K; the line through
    both misses is zero at 66 + 14 * 7/21 = 70.667, and there 66 - (70.667 - 80)/2 = 70.667."""
    from motor_ai_sim.coupled_loss_source import run_with_source

    cp, body = _loop_fixture(monkeypatch)
    source = StubSource()
    source.final_map = _hot_magnets
    result = run_with_source(source, body)["coupling"]
    finals = [row for row in result["history"] if row.get("phase") == "final_96"]
    assert [row["T_coil_in"] for row in finals] == pytest.approx([80.0, 66.0, 70.0 + 2.0 / 3.0])
    assert result["coil_temp_c"] == pytest.approx(70.667, abs=0.006) and result["residual_coil_K"] < 1e-6
    assert cp._next_final_input({"coil": 66.0, "magnet": 50.0, "bearing": None}, {"coil": 73.0, "magnet": 53.0, "bearing": None},
                                ({"coil": 80.0, "magnet": 48.0, "bearing": None}, {"coil": 66.0, "magnet": 50.0, "bearing": None})
                                ) == {"coil": pytest.approx(70.667, abs=1e-3), "magnet": 53.0, "bearing": None}


def test_five_last_passes_that_only_come_nearer_are_refused(monkeypatch):
    """Every pass takes a fifth off the way to 40: -8, -6.4, -5.1, -4.1, -3.3 K, never below 1 K."""
    from motor_ai_sim.coupled_loss_source import run_with_source
    from fastapi import HTTPException

    cp, body = _loop_fixture(monkeypatch)
    source = StubSource()
    source.final_map = lambda x: x - 0.2 * (x - 40.0)
    with pytest.raises(HTTPException) as exc:
        run_with_source(source, body)
    assert exc.value.detail["error_code"] == "coupled_source_final_not_settled"
    assert [call[-1] for call in source.calls if call[0] == "em"] == [48] + [96] * cp.SOURCE_FINAL_ATTEMPTS


@pytest.mark.parametrize("spent, last_passes, code", [
    (1, 2, "coupled_source_final_not_settled"),          # passes to spare, and still only the two it always had
    (8, 1, "coupled_source_em_budget")])                 # eight behind it: one more, and the tenth is refused
def test_the_continuous_search_keeps_its_limit_of_nine_passes(monkeypatch, spent, last_passes, code):
    """The point with hot magnets, which needs three last passes at a given current."""
    from motor_ai_sim.coupled_loss_source import run_with_source
    from fastapi import HTTPException

    cp, body = _loop_fixture(monkeypatch)
    body["solve_to"] = "continuous"
    source, budgets = StubSource(), []
    source.final_map = _hot_magnets
    monkeypatch.setattr(cp, "_continuous_rating_for_loop", lambda *a, **kw: {
        "ok": True, "feasible": True, "I_cont_A_rms": 12.0,
        "limiting_part": "winding", "limits_c": {"winding": 80.0},
        "temperatures_c": {"winding": 80.0, "magnet": 50.0}, "winding_basis": "mean"})

    def verified(*a, **kw):
        budgets.append(cp._SOURCE_CONT_EM_BUDGET.get())
        budgets[0]["count"] = spent
        point = dict(body, I_phase_rms=12.0)
        em = source.solve_em(body=point, coil_temp_c=80.0, magnet_temp_c=50.0)
        field = source.solve_thermal(body=point, cooling={}, coil_temp_c=80.0, magnet_temp_c=50.0,
                                     rpm=1000.0, bearing_temp_c=90.0, em=em)
        return {"verified": True, "passes": 1, "miss_K": 0.0, "I_cont_A_rms": 12.0, "coil_temp_c": 80.0,
                "magnet_temp_c": 50.0, "em": em, "field": field, "readings_c": {"winding": 80.0},
                "limiting_part": "winding", "map_c": {"coil": 80.0, "magnet": 50.0}, "settled": True, "residual_K": {}}
    monkeypatch.setattr(cp, "_s1_verify", verified)
    with pytest.raises(HTTPException) as exc:
        run_with_source(source, body)
    assert exc.value.detail["error_code"] == code
    assert [call[-1] for call in source.calls if call[0] == "em"].count(96) == last_passes
    assert budgets[0]["count"] == spent + last_passes <= 9


def test_final_96_stop_before_retry(monkeypatch):
    from motor_ai_sim.coupled_loss_source import run_with_source
    from fastapi import HTTPException

    cp, body = _loop_fixture(monkeypatch)
    source = StubSource()
    source.final_shift = 3.0
    source.stop_after_final_thermal = True
    with pytest.raises(HTTPException) as exc:
        run_with_source(source, body)
    assert exc.value.status_code == 499
    assert [call[-1] for call in source.calls if call[0] == "em"] == [48, 96]


def test_shared_loop_rejects_final_bearing_feedback(monkeypatch):
    from motor_ai_sim.coupled_loss_source import run_with_source
    from fastapi import HTTPException

    cp, body = _loop_fixture(monkeypatch)
    source = StubSource()
    source.final_bearing_shift = 6.0
    source.persistent_final_shift = True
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


def test_continuous_final_96_refuses_tiny_limit_crossing(monkeypatch):
    from motor_ai_sim.coupled_loss_source import run_with_source
    from fastapi import HTTPException

    cp, body = _loop_fixture(monkeypatch)
    body["solve_to"] = "continuous"
    source = StubSource()
    source.final_shift = 0.0004
    monkeypatch.setattr(cp, "_continuous_rating_for_loop", lambda *a, **kw: {
        "ok": True, "feasible": True, "I_cont_A_rms": 12.0,
        "limiting_part": "winding", "limits_c": {"winding": 80.0},
        "temperatures_c": {"winding": 80.0, "magnet": 50.0},
        "winding_basis": "mean"})
    def verified(*args, **kwargs):
        point = dict(body, I_phase_rms=12.0)
        em = source.solve_em(body=point, coil_temp_c=80.0,
                             magnet_temp_c=50.0)
        field = source.solve_thermal(body=point, cooling={}, coil_temp_c=80.0,
                                     magnet_temp_c=50.0, rpm=1000.0,
                                     bearing_temp_c=90.0, em=em)
        return {"verified": True, "passes": 1, "miss_K": 0.0,
                "I_cont_A_rms": 12.0, "coil_temp_c": 80.0,
                "magnet_temp_c": 50.0, "em": em, "field": field,
                "readings_c": {"winding": 80.0},
                "limiting_part": "winding", "map_c": {
                    "coil": 80.0, "magnet": 50.0},
                "settled": True, "residual_K": {}}
    monkeypatch.setattr(cp, "_s1_verify", verified)
    with pytest.raises(HTTPException) as exc:
        run_with_source(source, body)
    assert exc.value.detail["error_code"] == "coupled_source_final_s1_limit"
    assert "over_K={'winding':" in exc.value.detail["error"]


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


def test_continuous_verification_starts_from_last_search_map(monkeypatch):
    from motor_ai_sim.coupled_loss_source import run_with_source
    from fastapi import HTTPException

    cp, body = _loop_fixture(monkeypatch)
    body["solve_to"] = "continuous"
    source = StubSource()
    seen = []
    monkeypatch.setattr(cp, "_continuous_rating_for_loop", lambda *a, **kw: {
        "ok": True, "feasible": True, "I_cont_A_rms": 12.0,
        "limiting_part": "winding", "limits_c": {"winding": 80.0},
        "temperatures_c": {"winding": 120.0, "magnet": 100.0},
        "verification_start": {"coil": 80.0, "magnet": 50.0,
                               "bearing": 90.0},
        "winding_basis": "mean"})
    def unverified(*args, **kwargs):
        seen.append(kwargs)
        return {"verified": False, "passes": 1, "miss_K": 5.0,
                "residual_K": {"magnet": 2.0}, "input_c": {
                    "coil": kwargs["coil_temp_c_guess"],
                    "magnet": kwargs["magnet_temp_c_guess"],
                    "bearing": kwargs["bearing_temp_c"]}}
    monkeypatch.setattr(cp, "_s1_verify", unverified)
    with pytest.raises(HTTPException) as exc:
        run_with_source(source, body)
    assert exc.value.detail["error_code"] == "coupled_source_s1_unverified"
    assert seen[0]["coil_temp_c_guess"] == 80.0
    assert seen[0]["magnet_temp_c_guess"] == 50.0
    assert seen[0]["bearing_temp_c"] == 90.0


def _baseline_run_from_diff(cp, function_name="_run"):
    """Rebuild one original 2-D function from its pinned revision's diff."""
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
    original_revision = "f032eb357e2698451940d4caf07b7db716da5969"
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
                if isinstance(n, ast.FunctionDef) and n.name == function_name)
    node.name = "_baseline_" + function_name.lstrip("_")
    namespace = cp.__dict__
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), "exec"),
         namespace)
    return namespace[node.name]


def test_parity_baseline_skips_without_git(monkeypatch):
    from motor_ai_sim.routes import coupled as cp
    import shutil
    import subprocess

    monkeypatch.setattr(shutil, "which", lambda executable: None)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k:
                        pytest.fail("git must not run when unavailable"))
    with pytest.raises(pytest.skip.Exception, match="requires the git executable"):
        _baseline_run_from_diff(cp)


@pytest.mark.parametrize("drift", [0.0, 1.2])
def test_default_2d_s1_helper_matches_pre_edit_loop(monkeypatch, drift):
    from motor_ai_sim.routes import coupled as cp

    baseline = _baseline_run_from_diff(cp, "_s1_verify")
    def em(body, *, coil_temp_c, magnet_temp_c, **kwargs):
        return {"summary": {"I_phase_rms_A": float(body["I_phase_rms"]),
                            "T_em_avg_Nm": 1.0, "P_loss_total_W": 100.0}}
    def thermal(body, cooling, *, coil_temp_c, magnet_temp_c,
                bearing_temp_c, **kwargs):
        return {"cooling": {"bearing_node": {"mode": "solved",
                                               "t_bearing_max_c": 80.0}},
                "components": {"winding": {"avg": 80.0, "max": 80.0},
                               "magnet": {"avg": float(magnet_temp_c) + drift,
                                          "max": float(magnet_temp_c) + drift}}}
    monkeypatch.setattr(cp, "_em_run", em)
    monkeypatch.setattr(cp, "_thermal_solve", thermal)
    kwargs = dict(cooling={"ambient_temp": 25.0}, rpm=1000.0,
                  inverter=None, i_estimate=10.0, coil_temp_c_guess=80.0,
                  magnet_temp_c_guess=50.0, limiting_part="winding",
                  limit_c=81.0, max_passes=2, winding_mean=True,
                  bearing_temp_c=80.0, limits={"winding": 81.0})
    body = {"I_phase_rms": 10.0, "tol_k": 1.0}
    assert cp._s1_verify(body, **kwargs) == baseline(body, **kwargs)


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
                         ("em", 100.0, 50.0)]
