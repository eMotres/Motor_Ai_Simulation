"""Dispatch, fallback and cache separation without a field solve."""
import sys
from types import ModuleType

import pytest

from motor_ai_sim.optimization import fast2d_policy as policy


def test_off_and_final_keep_the_original_call(monkeypatch):
    monkeypatch.delenv("OPT_FAST2D", raising=False)
    assert not policy.enabled()
    calls = []
    result = {"T_em_Nm": 1.23}

    def full(*args, **kwargs):
        calls.append((args, kwargs))
        return result

    assert policy.evaluate(full, {"slot_height": 3}, 20, 48, 120) is result
    monkeypatch.setenv("OPT_FAST2D", "1")
    assert policy.enabled()
    assert policy.evaluate(full, 2, fast2d=False) is result
    assert calls[-1] == ((2,), {})
    for purpose in ("standard", "cogging_quality"):
        assert not policy.enabled(purpose, True)
        assert policy.evaluate(full, 1, fast2d=True, sampling_purpose=purpose) is result
    assert calls[0] == (({"slot_height": 3}, 20, 48, 120), {})


def test_refusal_preserves_all_arguments(monkeypatch):
    module = ModuleType("motor_ai_sim.simulation.sixth_static_2d")

    class Refused(ValueError):
        pass

    calls = []

    def fast(*args, **kwargs):
        calls.append((args, kwargs))
        raise Refused("winding has no sixth symmetry")

    def full(*args, **kwargs):
        calls.append((args, kwargs))
        return {"T_em_Nm": 1.23}

    module.SixthStaticRefused = Refused
    module.run_one = fast
    monkeypatch.setitem(sys.modules, module.__name__, module)
    pins = dict(rpm=4000, mesh_size_mm=0.8, min_size_mm=0.2, gap_layers=1,
                magnet_temp_c=140, connection="2S-2P", rotor_eddy=True,
                demag=True, sampling_purpose="optimization")
    result = policy.evaluate(full, {}, 20, 48, 120, fast2d=True, **pins)
    assert calls == [(({}, 20, 48, 120), pins)] * 2
    assert result["fast2d_refusal"] == "winding has no sixth symmetry"
    assert "method" not in result


def test_unexpected_error_is_not_a_refusal(monkeypatch):
    module = ModuleType("motor_ai_sim.simulation.sixth_static_2d")
    module.SixthStaticRefused = ValueError

    def fast(*args, **kwargs):
        raise RuntimeError("factorisation failed")

    module.run_one = fast
    monkeypatch.setitem(sys.modules, module.__name__, module)
    with pytest.raises(RuntimeError, match="factorisation"):
        policy.evaluate(lambda: pytest.fail("unexpected fallback"), fast2d=True)


def test_cache_methods_are_separate_and_final_keys_ignore_switch(monkeypatch):
    from motor_ai_sim.routes import optimization as opt
    kw = dict(overrides={}, current_a=20, steps=48, coil_temp_c=120,
              n_periods=1, gamma_deg=0, mesh_size_mm=2, min_size_mm=0.3,
              n_sectors=2, pole_copy=True, torque_filter=False, cfg_fp="example")
    monkeypatch.delenv("OPT_FAST2D", raising=False)
    original = opt._eval_cache_key(**kw)
    final = opt._eval_cache_key(**kw, sampling_purpose="cogging_quality")
    assert policy.same_method({})
    assert not policy.same_method({"method": policy.METHOD})
    monkeypatch.setenv("OPT_FAST2D", "1")
    assert opt._eval_cache_key(**kw) != original
    assert opt._eval_cache_key(**kw, sampling_purpose="cogging_quality") == final
    assert not policy.same_method({})
    assert not policy.same_method({"method": policy.METHOD})
    assert policy.same_method({"method": policy.METHOD, "fast2d": {
        "discretisation": policy.DISCRETISATION},
        "fast2d_profile": {"profile": policy.PROFILE}})
    exact_key = opt._eval_cache_key(**kw)
    with monkeypatch.context() as version:
        version.setattr(policy, "DISCRETISATION", "older_experiment")
        assert opt._eval_cache_key(**kw) != exact_key
        assert opt._eval_cache_key(**kw, sampling_purpose="cogging_quality") == final
    monkeypatch.setenv("OPT_FAST2D", "0")
    assert opt._eval_cache_key(**kw) == original


def test_dataset_retains_method_and_refusal():
    from motor_ai_sim.optimization.eval_log import build_meta
    result = dict(method=policy.METHOD, fast2d={"positions_solved": 8})
    meta = build_meta(status="ok", camp=None, res=result)
    assert meta["method"] == policy.METHOD
    assert meta["fast2d"] == result["fast2d"]


def test_campaign_choice_is_frozen_across_queued_worker(monkeypatch):
    from motor_ai_sim.routes import optimization as opt
    from motor_ai_sim.simulation.daxis_optimizer import geometric_optimizer_requested
    monkeypatch.setenv("OPT_FAST2D", "1")
    disabled = opt._bind_fast2d(lambda: (opt._campaign_fast2d(),
                                         geometric_optimizer_requested()), False)
    enabled = opt._bind_fast2d(lambda: opt._campaign_fast2d(), None)
    monkeypatch.setenv("OPT_FAST2D", "0")
    assert disabled() == (False, False)
    assert enabled() is True
    assert opt._campaign_fast2d() is False


def test_request_precedence_and_combined_cache_identity(monkeypatch):
    from motor_ai_sim.routes import optimization as opt
    monkeypatch.setenv("OPT_FAST2D", "1")
    for kind in (opt.RefineRequest, opt.ScanRequest, opt.DoeRequest,
                 opt.DescentRequest, opt.AutoOptRequest):
        assert "fast2d" in kind.model_fields
    request = opt.ScanRequest(fast2d=False,
                              run_settings=opt.RunSettingsIn(fast2d=True))
    assert opt._request_fast2d(request) is False
    kw = dict(overrides={}, current_a=20, steps=48, coil_temp_c=120,
              n_periods=1, gamma_deg=0, mesh_size_mm=2, min_size_mm=0.3,
              n_sectors=2, pole_copy=True, torque_filter=False, cfg_fp="example")
    ordinary = opt._eval_cache_key(**kw, fast2d=False)
    combined = opt._eval_cache_key(**kw, fast2d=True)
    final = opt._eval_cache_key(**kw, fast2d=True,
                                sampling_purpose="cogging_quality")
    assert ordinary != combined
    assert final == opt._eval_cache_key(**kw, fast2d=False,
                                        sampling_purpose="cogging_quality")
    with monkeypatch.context() as version:
        version.setattr(policy, "PROFILE", "older_combined_profile")
        assert opt._eval_cache_key(**kw, fast2d=True) != combined
        assert opt._eval_cache_key(**kw, fast2d=False) == ordinary


def test_exact_refusal_uses_ordinary_calibrated_axis_scope(monkeypatch):
    from motor_ai_sim.simulation.daxis_optimizer import geometric_optimizer_requested
    module = ModuleType("motor_ai_sim.simulation.sixth_static_2d")

    class Refused(ValueError):
        pass

    def fast(*args, **kwargs):
        assert geometric_optimizer_requested()
        raise Refused("exact mapping unavailable")

    def full(*args, **kwargs):
        assert not geometric_optimizer_requested()
        return {"daxis_source": "calibrated", "method": "sliding_band_p2"}

    module.SixthStaticRefused = Refused
    module.run_one = fast
    monkeypatch.setitem(sys.modules, module.__name__, module)
    result = policy.evaluate(full, fast2d=True)
    assert result["fast2d_refusal"] == "exact mapping unavailable"
    assert result["field_method"] == "sliding_band_p2"
    assert result["axis_method"] == "calibrated"
    assert result["fast2d_profile"]["profile"] == policy.PROFILE
    assert not geometric_optimizer_requested()
