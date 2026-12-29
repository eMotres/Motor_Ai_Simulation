"""Stub checks for the source-only hot continuous entry path."""
from __future__ import annotations

import math
import os

import pytest


def _baseline_from_release(cp, function_name="_run"):
    """Compile the pinned pre-hot function without Git or a formula copy."""
    import ast
    import hashlib
    from pathlib import Path

    path_text = os.environ.get("COUPLED_RELEASE53_BASE")
    if not path_text:
        pytest.skip("COUPLED_RELEASE53_BASE names routes/coupled.py of release 53; not given")
    path = Path(path_text)
    raw = path.read_bytes()
    assert hashlib.sha256(raw).hexdigest().upper() == (
        "DF1C769A00AFE6675C8D939C499E892578B0A96F0A4BA0285A49CABD365CA419")
    tree = ast.parse(raw.decode("utf-8"), filename=str(path))
    node = next(n for n in tree.body
                if isinstance(n, ast.FunctionDef) and n.name == function_name)
    node.name = "_baseline_" + function_name.lstrip("_")
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), "exec"),
         cp.__dict__)
    return cp.__dict__[node.name]


def test_default_2d_loop_is_bit_exact_to_release53(monkeypatch):
    from motor_ai_sim.routes import coupled as cp
    from tests import test_coupled_loss_source as prior

    monkeypatch.setattr(prior, "_baseline_run_from_diff", _baseline_from_release)
    prior.test_default_2d_loop_is_bit_exact_to_pre_edit_loop(monkeypatch)


@pytest.mark.parametrize("drift", [0.0, 1.2])
def test_default_2d_s1_is_bit_exact_to_release53(monkeypatch, drift):
    from tests import test_coupled_loss_source as prior

    monkeypatch.setattr(prior, "_baseline_run_from_diff", _baseline_from_release)
    prior.test_default_2d_s1_helper_matches_pre_edit_loop(monkeypatch, drift)


class HeatSource:
    def __init__(self, *, zero_c=30.0, slope=0.0,
                 magnet_zero=30.0, magnet_gain=0.02,
                 loaded_iron=0.0, magnet_slope=0.0,
                 magnet_cross=0.0):
        self.zero_c = zero_c
        self.slope = slope
        self.magnet_zero = magnet_zero
        self.magnet_gain = magnet_gain
        self.loaded_iron = loaded_iron
        self.magnet_slope = magnet_slope
        self.magnet_cross = magnet_cross
        self.calls = []
        self.latest_em = None
        self.stop_after = None
        self.final = False

    def check_cancelled(self, body):
        if self.stop_after is not None and len(self.calls) >= self.stop_after:
            from motor_ai_sim.routes.coupled import _LoopCancelled
            raise _LoopCancelled()

    def solve_em(self, *, body, coil_temp_c, magnet_temp_c, inverter=None,
                 controller=None, fresh=False, ledger=False):
        from motor_ai_sim import thermal_duty_cycle as tdc
        current = float(body["I_phase_rms"])
        self.calls.append((current, coil_temp_c, magnet_temp_c))
        copper = current * current * tdc.cu_loss_ratio(coil_temp_c, 25.0, 0.0)
        self.latest_em = {"summary": {"I_phase_rms_A": current,
                                      "P_loss_total_W": 100.0 + copper,
                                      "T_em_avg_Nm": 1.0,
                                      "demag": {"loss_pct": 0.0}},
                          "losses_W": {"copper_dc_slot": copper,
                                       "stator_iron": (self.loaded_iron
                                                       if current > 20.0 else 0.0)},
                          "current_A_rms": current,
                          "n_angles": 96 if self.final else 48}
        return self.latest_em

    def scale_reference_map(self, reference, factor):
        return {**reference,
                "losses_W": {**reference["losses_W"],
                             "copper_dc_slot":
                             reference["losses_W"]["copper_dc_slot"] * factor}}

    def solve_thermal(self, *, body, cooling, coil_temp_c, magnet_temp_c,
                      rpm, bearing_temp_c, em):
        heat = (float(em["losses_W"]["copper_dc_slot"]) +
                float(em["losses_W"].get("stator_iron") or 0.0))
        coil = self.zero_c + 0.5 * heat + self.slope * (coil_temp_c - 25.0)
        magnet = (self.magnet_zero + self.magnet_gain * heat +
                  self.magnet_slope * (magnet_temp_c - 25.0) +
                  self.magnet_cross * (coil_temp_c - 25.0))
        return {"components": {"winding": {"avg": coil, "max": coil},
                               "magnet": {"avg": magnet, "max": magnet}}}

    def request_final_pass(self):
        self.final = True


class CardSource(HeatSource):
    def solve_em(self, *, body, coil_temp_c, magnet_temp_c, **kw):
        from fastapi import HTTPException
        if coil_temp_c > 80.0 or magnet_temp_c > 90.0:
            raise HTTPException(status_code=422, detail="unsafe EM input")
        return super().solve_em(body=body, coil_temp_c=coil_temp_c,
                                magnet_temp_c=magnet_temp_c, **kw)


def _recover(monkeypatch, source, requested, *, coil_in=25.0, magnet_in=25.0):
    from motor_ai_sim.routes import coupled as cp
    from motor_ai_sim import coupled_loss_source as seam

    monkeypatch.setattr(seam, "current", lambda: source)
    monkeypatch.setattr(cp, "_check_cancelled", lambda run_id: None)
    body = {"I_phase_rms": requested, "rpm": 1000.0,
            "coupled_limits": {"winding_continuous_c": 80.0,
                               "magnet_c": 90.0}}
    source.solve_em(body=body, coil_temp_c=coil_in, magnet_temp_c=magnet_in)
    first = source.solve_thermal(body=body, cooling={}, coil_temp_c=coil_in,
                                 magnet_temp_c=magnet_in, rpm=1000.0,
                                 bearing_temp_c=None, em=source.latest_em)
    result = cp._source_hot_recover(body, {"ambient_temp": 25.0},
                                    em=source.latest_em, field=first,
                                    coil_in=coil_in, magnet_in=magnet_in,
                                    bearing_in=None, rpm=1000.0,
                                    runaway_c=500.0, tol=1.0, run_id="")
    return result, source.calls


@pytest.mark.parametrize("asked_a", [0.0, 72.125, 150.0])
def test_hot_recovery_uses_real_safe_reference_within_budget(monkeypatch, asked_a):
    source = HeatSource()
    result, calls = _recover(monkeypatch, source, asked_a)
    assert result["state"]["miss_K"]["winding"] <= 0.0
    assert math.isfinite(result["body"]["I_phase_rms"])
    assert len(calls) <= 7
    assert all(c < 500.0 for _, c, _ in calls[1:])


def test_hot_recovery_low_high_zero_same_answer(monkeypatch):
    currents = []
    for asked_a in (0.0, 2.0, 72.125, 150.0):
        result, _ = _recover(monkeypatch, HeatSource(), asked_a)
        currents.append(result["body"]["I_phase_rms"])
    assert max(currents) / min(currents) < 1.01


class FaintTorqueSource(HeatSource):
    """Refuses a loaded pass whose current is too small for its torque check."""

    def __init__(self, least_a, **kw):
        super().__init__(**kw)
        self.least_a = least_a

    def solve_em(self, *, body, coil_temp_c, magnet_temp_c, **kw):
        from motor_ai_sim.field3d.coupled_thermal import CoupledSourceError
        got = super().solve_em(body=body, coil_temp_c=coil_temp_c,
                               magnet_temp_c=magnet_temp_c, **kw)
        if 0.0 < float(body["I_phase_rms"]) < self.least_a:
            raise CoupledSourceError("did not converge")
        return got


@pytest.mark.parametrize("asked_a, trials", [(150.0, [15.0]), (0.0, [1.0, 10.0])])
def test_trial_current_is_large_enough_for_the_torque_check(
        monkeypatch, asked_a, trials):
    source = FaintTorqueSource(5.0, loaded_iron=200.0)
    result, calls = _recover(monkeypatch, source, asked_a)
    loaded = [a for a, _, _ in calls[1:] if a > 0.0]
    assert loaded[:len(trials)] == pytest.approx(trials)
    assert result["state"]["miss_K"]["winding"] <= 0.0
    assert len(calls) <= 7


def test_hot_recovery_no_load_requires_actual_boundary_proof(monkeypatch):
    from fastapi import HTTPException

    source = HeatSource(zero_c=100.0)
    with pytest.raises(HTTPException) as exc:
        _recover(monkeypatch, source, 72.125)
    assert exc.value.detail["error_code"] == "coupled_source_no_load_too_hot"
    zero = [row for row in source.calls if row[0] == 0.0]
    assert len(zero) >= 2
    assert zero[0][1] == 25.0
    assert exc.value.detail["over_by_k"] > 5.0
    assert exc.value.detail["temperature_c"] == exc.value.detail["samples"]["limits"]["output_c"]["judged"]["winding"]


@pytest.mark.parametrize("asked_a", [0.0, 2.0, 72.125, 150.0])
def test_actual_hot_no_load_magnet_proof_for_all_start_currents(monkeypatch, asked_a):
    from fastapi import HTTPException

    source = CardSource(zero_c=306.0, magnet_zero=359.0)
    with pytest.raises(HTTPException) as exc:
        _recover(monkeypatch, source, asked_a)
    detail = exc.value.detail
    assert detail["error_code"] == "coupled_source_no_load_too_hot"
    assert detail["part"] == "magnet"
    assert detail["temperature_c"] > detail["limit_c"]
    assert detail["current_A_rms"] == 0.0
    assert "magnet" in str(exc.value)
    assert len([row for row in source.calls if row[0] == 0.0]) <= 3


def test_zero_request_at_hot_input_still_samples_ambient(monkeypatch):
    from fastapi import HTTPException

    source = CardSource(zero_c=306.0, magnet_zero=359.0)
    with pytest.raises(HTTPException) as exc:
        _recover(monkeypatch, source, 0.0, coil_in=80.0, magnet_in=50.0)
    assert exc.value.detail["error_code"] == "coupled_source_no_load_too_hot"
    zero = [row for row in source.calls if row[0] == 0.0]
    assert zero[0][1:] == (80.0, 50.0)
    assert zero[1][1:] == (25.0, 25.0)


def test_falling_zero_heat_finds_safe_fixed_point(monkeypatch):
    source = HeatSource(zero_c=100.0, slope=-0.5)
    result, calls = _recover(monkeypatch, source, 72.125)
    assert result["recovery"]["no_load"]["coil"] < 80.0
    assert len([row for row in calls if row[0] == 0.0]) == 3
    assert all(25.0 <= coil <= 80.0 for current, coil, _ in calls
               if current == 0.0)


def test_steep_falling_magnet_heat_settles_without_unsafe_em_input(monkeypatch):
    source = CardSource(magnet_zero=300.0, magnet_gain=0.0,
                        magnet_slope=-4.0)
    result, calls = _recover(monkeypatch, source, 72.125)
    assert result["recovery"]["no_load"]["magnet"] < 90.0
    assert len([r for r in calls if r[0] == 0.0]) == 3
    assert all(c <= 80.0 and m <= 90.0 for _, c, m in calls)


def test_rising_zero_heat_is_judged_by_both_actual_maps(monkeypatch):
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        _recover(monkeypatch, HeatSource(zero_c=100.0, slope=0.3), 72.125)
    assert exc.value.detail["error_code"] == "coupled_source_no_load_too_hot"
    assert exc.value.detail["over_by_k"] > 5.0


def test_cooler_other_node_breaks_one_card_no_current_claim(monkeypatch):
    source = HeatSource(magnet_zero=100.0, magnet_gain=0.0,
                        magnet_slope=-0.5, magnet_cross=0.5)
    result, _ = _recover(monkeypatch, source, 72.125)
    assert result["recovery"]["no_load"]["miss_K"]["magnet"] <= 0.0
    assert len([r for r in source.calls if r[0] == 0.0]) == 5


def test_boundary_judgement_ignores_cross_map_ordering(monkeypatch):
    from fastapi import HTTPException

    source = HeatSource(magnet_zero=100.0, magnet_gain=0.0,
                        magnet_slope=-8.3 / 65.0, magnet_cross=0.06)
    with pytest.raises(HTTPException) as exc:
        _recover(monkeypatch, source, 72.125)
    assert exc.value.detail["error_code"] == "coupled_source_no_load_unverified"
    assert "ordering" not in exc.value.detail["reason"]


def test_zero_refusal_counts_the_initial_actual_zero_pass(monkeypatch):
    from fastapi import HTTPException

    source = HeatSource(zero_c=100.0)
    original = source.solve_thermal
    def missing_magnet(**kw):
        field = original(**kw)
        del field["components"]["magnet"]
        return field
    source.solve_thermal = missing_magnet
    with pytest.raises(HTTPException) as exc:
        _recover(monkeypatch, source, 0.0)
    assert exc.value.detail["error_code"] == "coupled_source_no_load_unverified"
    assert exc.value.detail["zero_passes"] == sum(
        current == 0.0 for current, _, _ in source.calls)


def test_loaded_iron_probe_cannot_claim_no_load_impossibility(monkeypatch):
    source = HeatSource(loaded_iron=120.0)
    result, calls = _recover(monkeypatch, source, 72.125)
    assert result["recovery"]["no_load"] is not None
    assert sum(current == 0.0 for current, _, _ in calls) == 1
    assert result["state"]["miss_K"]["winding"] <= 0.0


def test_five_kelvin_excess_is_unverified_with_numbers(monkeypatch):
    from fastapi import HTTPException

    source = HeatSource(zero_c=85.0)
    with pytest.raises(HTTPException) as exc:
        _recover(monkeypatch, source, 72.125)
    detail = exc.value.detail
    assert detail["error_code"] == "coupled_source_no_load_unverified"
    assert detail["zero_passes"] <= 5
    assert "85.0" in detail["error"]
    assert "card misses" in detail["error"]
    assert all(25.0 <= c <= 80.0 for a, c, _ in source.calls if a == 0.0)


def test_zero_bearing_first_appears_in_thermal_output(monkeypatch):
    class BearingSource(HeatSource):
        def solve_thermal(self, **kw):
            field = super().solve_thermal(**kw)
            field["cooling"] = {"bearing_node": {"mode": "solved",
                                                  "t_bearing_max_c": 40.0}}
            return field
    result, calls = _recover(monkeypatch,
                             BearingSource(loaded_iron=120.0), 72.125)
    assert result["recovery"]["no_load"]["bearing"] == 40.0
    assert any(current == 0.0 for current, _, _ in calls)


def test_hot_recovery_missing_card_is_unverified_not_no_current(monkeypatch):
    from fastapi import HTTPException

    source = HeatSource(zero_c=100.0)
    original = source.solve_thermal
    def missing_magnet(**kw):
        field = original(**kw)
        del field["components"]["magnet"]
        return field
    source.solve_thermal = missing_magnet
    with pytest.raises(HTTPException) as exc:
        _recover(monkeypatch, source, 72.125)
    assert exc.value.detail["error_code"] == "coupled_source_no_load_unverified"


def test_hot_recovery_nonfinite_zero_output_is_unverified(monkeypatch):
    from fastapi import HTTPException

    source = HeatSource(zero_c=100.0)
    original = source.solve_thermal
    def nonfinite_magnet(**kw):
        field = original(**kw)
        field["components"]["magnet"]["avg"] = float("nan")
        field["components"]["magnet"]["max"] = float("nan")
        return field
    source.solve_thermal = nonfinite_magnet
    with pytest.raises(HTTPException) as exc:
        _recover(monkeypatch, source, 72.125)
    assert exc.value.detail["error_code"] == "coupled_source_no_load_unverified"


def test_hot_recovery_respects_magnet_card(monkeypatch):
    source = HeatSource(magnet_gain=2.0)
    result, _ = _recover(monkeypatch, source, 72.125)
    assert result["state"]["miss_K"]["magnet"] <= 0.0
    assert result["body"]["I_phase_rms"] < 6.0


def test_source_budget_and_stop_do_not_dispatch_extra_em(monkeypatch, caplog):
    from fastapi import HTTPException
    from motor_ai_sim import coupled_loss_source as seam
    from motor_ai_sim.routes import coupled as cp

    source = HeatSource()
    monkeypatch.setattr(seam, "current", lambda: source)
    frozen = {"winding": 80.0, "magnet": 90.0}
    token = cp._SOURCE_CONT_EM_BUDGET.set({"count": 7, "final": False,
                                           "limits": frozen})
    try:
        with pytest.raises(HTTPException) as exc:
            cp._em_run_in({"I_phase_rms": 2.0}, coil_temp_c=25.0,
                          magnet_temp_c=25.0)
        assert exc.value.detail["error_code"] == "coupled_source_em_budget"
        assert exc.value.detail["used"] == 7
        assert exc.value.detail["current_A_rms"] == 2.0
        assert "{" not in str(exc.value)
        assert "source EM budget refusal" in caplog.text
        assert source.calls == []
        source.stop_after = 0
        with pytest.raises(cp._LoopCancelled):
            cp._em_run_in({"I_phase_rms": 2.0}, coil_temp_c=25.0,
                          magnet_temp_c=25.0)
        assert source.calls == []
        assert cp._SOURCE_CONT_EM_BUDGET.get()["count"] == 7
    finally:
        cp._SOURCE_CONT_EM_BUDGET.reset(token)
    source.stop_after = None
    final_token = cp._SOURCE_CONT_EM_BUDGET.set({"count": 9, "final": True,
                                                 "limits": frozen})
    try:
        with pytest.raises(HTTPException) as exc:
            cp._em_run_in({"I_phase_rms": 2.0}, coil_temp_c=25.0,
                          magnet_temp_c=25.0)
        assert exc.value.detail["error_code"] == "coupled_source_em_budget"
        assert cp._SOURCE_CONT_EM_BUDGET.get()["count"] == 9
    finally:
        cp._SOURCE_CONT_EM_BUDGET.reset(final_token)


def test_recovery_refusal_has_plain_error_numeric_detail_and_log(monkeypatch,
                                                                  caplog):
    from fastapi import HTTPException
    from motor_ai_sim.routes import coupled as cp

    source = HeatSource()
    monkeypatch.setattr(cp, "_source_hot_limits", lambda body: {})
    with pytest.raises(HTTPException) as exc:
        _recover(monkeypatch, source, 72.125)
    detail = exc.value.detail
    assert detail["error_code"] == "coupled_source_hot_no_limits"
    assert detail["current_A_rms"] == 72.125
    assert detail["limits_c"] == {}
    assert str(exc.value) == detail["error"]
    assert "{" not in str(exc.value)
    assert "source recovery refusal" in caplog.text


def test_recovery_detail_sanitizes_nested_nonfinite_values():
    from motor_ai_sim.routes import coupled as cp

    value = {"trial": [math.nan, {"heat": math.inf,
                                  "loss": -math.inf, "valid": 1.5}]}
    assert cp._source_recovery_safe(value) == {
        "trial": [None, {"heat": None, "loss": None, "valid": 1.5}]}


@pytest.mark.parametrize("coil,magnet", [
    (None, 25.0), (float("nan"), 25.0), (25.0, None),
    (25.0, float("inf")), (80.001, 25.0), (25.0, 90.001)])
def test_source_continuous_guard_refuses_bad_temperatures_before_em(
        monkeypatch, coil, magnet):
    from fastapi import HTTPException
    from motor_ai_sim import coupled_loss_source as seam
    from motor_ai_sim.routes import coupled as cp

    source = HeatSource()
    monkeypatch.setattr(seam, "current", lambda: source)
    budget = {"count": 0, "final": False,
              "limits": {"winding": 80.0, "magnet": 90.0}}
    token = cp._SOURCE_CONT_EM_BUDGET.set(budget)
    try:
        with pytest.raises(HTTPException) as exc:
            cp._em_run_in({"I_phase_rms": 2.0}, coil_temp_c=coil,
                          magnet_temp_c=magnet)
        assert exc.value.detail["error_code"] == "coupled_source_input_over_limit"
        assert source.calls == []
        assert budget["count"] == 0
        assert "nan" not in str(exc.value.detail).lower()
        assert "inf" not in str(exc.value.detail).lower()
    finally:
        cp._SOURCE_CONT_EM_BUDGET.reset(token)


def test_source_continuous_guard_skips_part_without_card(monkeypatch):
    from motor_ai_sim import coupled_loss_source as seam
    from motor_ai_sim.routes import coupled as cp

    source = HeatSource()
    monkeypatch.setattr(seam, "current", lambda: source)
    token = cp._SOURCE_CONT_EM_BUDGET.set(
        {"count": 0, "final": False, "limits": {"winding": 80.0}})
    try:
        cp._source_cont_input_guard({"I_phase_rms": 2.0}, 25.0, 1000.0)
        assert source.calls == []
    finally:
        cp._SOURCE_CONT_EM_BUDGET.reset(token)


def test_source_guard_is_off_without_continuous_context(monkeypatch):
    from motor_ai_sim import coupled_loss_source as seam
    from motor_ai_sim.routes import coupled as cp
    from motor_ai_sim.routes import simulation

    assert cp._SOURCE_CONT_EM_BUDGET.get() is None
    cp._source_cont_input_guard({}, float("nan"), float("inf"))
    monkeypatch.setattr(seam, "current", lambda: None)
    monkeypatch.setattr(simulation, "get_fem_transient",
                        lambda **kw: {"summary": {"legacy": True}})
    assert cp._em_run_in({"I_phase_rms": 2.0}, coil_temp_c=81.0,
                         magnet_temp_c=91.0)["summary"]["legacy"] is True


def test_final_retry_cannot_dispatch_above_card(monkeypatch):
    from fastapi import HTTPException
    from motor_ai_sim import coupled_loss_source as seam
    from motor_ai_sim.routes import coupled as cp

    source = HeatSource()
    source.final = True
    monkeypatch.setattr(seam, "current", lambda: source)
    budget = {"count": 7, "final": True,
              "limits": {"winding": 80.0, "magnet": 90.0}}
    token = cp._SOURCE_CONT_EM_BUDGET.set(budget)
    try:
        with pytest.raises(HTTPException) as exc:
            cp._em_run_in({"I_phase_rms": 2.0}, coil_temp_c=80.01,
                          magnet_temp_c=25.0)
        assert exc.value.detail["error_code"] == "coupled_source_input_over_limit"
        assert source.calls == []
        assert budget["count"] == 7
    finally:
        cp._SOURCE_CONT_EM_BUDGET.reset(token)


@pytest.mark.parametrize("asked_a", [0.0, 2.0, 72.125])
def test_full_continuous_route_uses_recovered_real_pair(monkeypatch, asked_a):
    from motor_ai_sim import thermal_duty_cycle as tdc
    from motor_ai_sim.coupled_loss_source import run_with_source
    from motor_ai_sim.routes import coupled as cp
    from tests.test_coupled_loss_source import _loop_fixture

    _, body = _loop_fixture(monkeypatch)
    body.update(I_phase_rms=asked_a, solve_to="continuous", max_iter=3)
    source = HeatSource()
    expected = math.sqrt((79.99 - source.zero_c) /
                         (0.5 * tdc.cu_loss_ratio(79.99, 25.0, 0.0)))
    def rating(*args, **kw):
        # A network proposal uses only the accepted, real source pair.
        assert kw["coil_temp_c"] < 500.0
        return {"ok": True, "feasible": True, "I_cont_A_rms": expected,
                "limiting_part": "winding", "limits_c": {"winding": 80.0,
                                                        "magnet": 90.0},
                "temperatures_c": {"winding": 79.99, "magnet": 32.0},
                "verification_start": {"coil": 79.99, "magnet": 32.0},
                "winding_basis": "mean"}
    monkeypatch.setattr(cp, "_continuous_rating_for_loop", rating)
    result = run_with_source(source, body)
    coupling = result["coupling"]
    assert coupling["continuous_rating"]["verified"] is True
    assert coupling["continuous_rating"]["record_is_s1"] is True
    assert abs(coupling["continuous_rating"]["I_cont_A_rms"] - expected) < 0.01
    assert source.latest_em["n_angles"] == 96
    assert coupling["em_runs"] == len(source.calls)
    assert coupling["em_runs"] <= 9
    assert cp._SOURCE_CONT_EM_BUDGET.get() is None
    if asked_a in (0.0, 72.125):
        assert coupling["em_budget"]["final_reserved"] == 2
        assert coupling["hot_start_recovery"]["candidate_A_rms"] > 0.0
