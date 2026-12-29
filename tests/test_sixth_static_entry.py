"""Request refusals and context isolation without a field solve."""
import inspect

import pytest

from motor_ai_sim.simulation.sixth_static_2d import SixthStaticRefused
from motor_ai_sim.simulation.sixth_static_entry import check_request, run_one


@pytest.mark.parametrize("sim", [
    {"drive": "voltage"}, {"drive": "pwm_voltage"},
    {"drive": "bldc_current"}, {"drive": "custom_current"},
    {"phases": 6}, {"six_phase": {"enabled": True}},
    {"pwm": True}, {"current_waveform": "block"},
    {"unbalanced_winding": True}, {"transient_demagnetisation": True},
    {"demag_transient": True}, {"tdm_demag": "full"},
])
def test_unsupported_request_refuses_before_solver(sim):
    with pytest.raises(SixthStaticRefused):
        check_request(sim, {"sampling_purpose": "optimization"})


def test_static_card_allowed_but_transient_demag_and_eddy_refused():
    check_request({"drive": "current", "eddy": False, "demag": False}, {})
    check_request({"demag": True}, {"demag": False})
    with pytest.raises(SixthStaticRefused, match="demag"):
        check_request({"demag": False}, {"demag": True})
    with pytest.raises(SixthStaticRefused, match="demag"):
        check_request({"demag": True}, {})
    with pytest.raises(SixthStaticRefused, match="eddy"):
        check_request({"drive": "current", "eddy": True}, {})
    with pytest.raises(SixthStaticRefused, match="optimisation"):
        check_request({}, {"sampling_purpose": "standard"})


def test_coupled_reaction_refuses_before_native_solver(monkeypatch):
    from motor_ai_sim import config
    from motor_ai_sim.optimization import refine_proc

    monkeypatch.setattr(config, "get_config", lambda: {
        "simulation": {"eddy": True},
        "geometry": {"num_slots": 12, "num_poles": 14},
    })

    def must_not_run(**settings):
        pytest.fail("unsupported eddy reaction reached native solver")

    must_not_run.__signature__ = inspect.signature(refine_proc.run_one)
    monkeypatch.setattr(refine_proc, "run_one", must_not_run)
    with pytest.raises(SixthStaticRefused, match="eddy"):
        run_one({}, 2, 9, 120)


def test_effective_transient_demag_refuses_before_native_solver(monkeypatch):
    from motor_ai_sim import config
    from motor_ai_sim.optimization import refine_proc

    monkeypatch.setattr(config, "get_config", lambda: {
        "simulation": {"eddy": False, "demag": False},
        "geometry": {"num_slots": 12, "num_poles": 14},
    })

    def must_not_run(**settings):
        pytest.fail("transient demagnetisation reached native solver")

    must_not_run.__signature__ = inspect.signature(refine_proc.run_one)
    monkeypatch.setattr(refine_proc, "run_one", must_not_run)
    with pytest.raises(SixthStaticRefused, match="demag"):
        run_one({}, 2, 9, 120, demag=True)


@pytest.mark.parametrize("refuse", [False, True])
def test_entry_isolates_recording_and_restores_contexts(monkeypatch, refuse):
    from motor_ai_sim import config, run_recording
    from motor_ai_sim.optimization import refine_proc
    from motor_ai_sim.routes import simulation as route
    from motor_ai_sim.simulation import fem_solver_2d as solver

    original = refine_proc.run_one
    initial = (solver._SIXTH_STATIC_2D.get(), solver._NO_WARM_CACHE_CTX.get(),
               route._BACKGROUND_RUN.get(), run_recording.recording())
    monkeypatch.setattr(config, "get_config", lambda: {
        "simulation": {"eddy": False},
        "geometry": {"num_slots": 12, "num_poles": 14},
    })

    def fake(**settings):
        assert settings["steps"] == 48 and settings["n_periods"] == 1
        assert settings["rotor_eddy"] and not settings["demag"]
        assert settings["rpm"] == 1234 and settings["magnet_temp_c"] == 140
        assert not run_recording.recording()
        assert route._BACKGROUND_RUN.get()
        assert solver._NO_WARM_CACHE_CTX.get()
        state = solver._SIXTH_STATIC_2D.get()
        assert state["static_demag"] and not state["requested_coupled_eddy"]
        assert state["exact_repeated"] and state["image_correction"] is False
        assert not state.get("image_correction")
        if refuse:
            state["refusal"] = "no exact field image"
            raise RuntimeError("kernel wrapped the solver failure")
        return {"method": "sixth_static_2d", "T_em_Nm": 1,
                "inc_ldq": {"Ld_mH": 0.1, "Lq_mH": 0.2}}

    fake.__signature__ = inspect.signature(original)
    monkeypatch.setattr(refine_proc, "run_one", fake)
    if refuse:
        with pytest.raises(SixthStaticRefused, match="no exact field image"):
            run_one({}, 2, 108, 120, rpm=1234, magnet_temp_c=140)
    else:
        assert run_one({}, 2, 108, 120, rpm=1234, magnet_temp_c=140)["T_em_Nm"] == 1
    assert initial == (solver._SIXTH_STATIC_2D.get(), solver._NO_WARM_CACHE_CTX.get(),
                       route._BACKGROUND_RUN.get(), run_recording.recording())


def test_exact_image_refusal_reruns_whole_original_request(monkeypatch):
    from motor_ai_sim import config
    from motor_ai_sim.optimization import fast2d_policy, refine_proc
    from motor_ai_sim.routes import simulation as route
    from motor_ai_sim.simulation import fem_solver_2d as solver

    monkeypatch.setattr(config, "get_config", lambda: {
        "simulation": {"eddy": False},
        "geometry": {"num_slots": 12, "num_poles": 14},
    })
    original = refine_proc.run_one
    calls = []

    def failed_exact(**settings):
        state = solver._SIXTH_STATIC_2D.get()
        assert state["exact_repeated"] and state["image_correction"] is False
        assert settings["steps"] == 48 and settings["n_periods"] == 1.0
        state["refusal"] = "image 9 violates reduced residual"
        calls.append("exact")
        raise RuntimeError("candidate failed")

    failed_exact.__signature__ = inspect.signature(original)
    monkeypatch.setattr(refine_proc, "run_one", failed_exact)

    original_kwargs = {"rpm": 1234, "n_periods": 0.25, "mesh_size_mm": 3.0}
    prior_sixth_state = solver._SIXTH_STATIC_2D.get()
    prior_background = route._BACKGROUND_RUN.get()

    def full(*args, **kwargs):
        calls.append("full")
        assert args == ({"rotor_house_height": 1.2}, 2, 9, 120)
        assert kwargs == original_kwargs
        assert solver._SIXTH_STATIC_2D.get() is prior_sixth_state
        assert route._BACKGROUND_RUN.get() is prior_background
        return {"method": "sliding_band_p2", "frames_solved": 9}

    result = fast2d_policy.evaluate(
        full, {"rotor_house_height": 1.2}, 2, 9, 120,
        fast2d=True, **original_kwargs)
    assert calls == ["exact", "full"]
    assert result["method"] == "sliding_band_p2"
    assert result["frames_solved"] == 9
    assert result["fast2d_refusal"] == "image 9 violates reduced residual"


def test_unknown_non_neutral_geometry_refuses_before_native_solver(monkeypatch):
    from motor_ai_sim import config
    from motor_ai_sim.optimization import refine_proc

    monkeypatch.setattr(config, "get_config", lambda: {
        "simulation": {"eddy": False},
        "geometry": {"num_slots": 12, "num_poles": 14},
    })
    def must_not_run(**settings):
        pytest.fail("unknown CAD feature reached native solver")
    must_not_run.__signature__ = inspect.signature(refine_proc.run_one)
    monkeypatch.setattr(refine_proc, "run_one", must_not_run)
    with pytest.raises(SixthStaticRefused, match="future_rotor_shape=1.2"):
        run_one({"future_rotor_shape": 1.2}, 2, 48, 120)
