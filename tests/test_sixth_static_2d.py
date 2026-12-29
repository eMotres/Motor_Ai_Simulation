"""Server checks for sixth images on the repository's small example motor."""


import pytest

from motor_ai_sim.material_context import set_request_materials
from motor_ai_sim.simulation import fem_solver_2d as solver
from motor_ai_sim.simulation.sixth_static_2d import SixthStaticRefused
from test_physics_regression import GEO_30MM, OVERRIDE, RPM, CONNECTION, K_END


def _static_settings():
    return dict(
        n_steps_per_period=48, n_periods=1.0, mesh_size_mm=1.4,
        min_size_mm=0.35, gap_layers=1.0, n_sectors=2,
        structured_gap=True, iron_template=True, geo_mesh=True,
        coil_temp_c=120.0, rotor_eddy=True, eddy=False, demag=False,
        I_phase_rms=3.0, drive="current", return_field=True,
        inc_ldq=True,
        geo_override=dict(GEO_30MM), rpm=RPM, connection=CONNECTION,
        end_winding_factor=K_END,
    )


def test_phase_expansion_rejects_scalar_torque():
    from motor_ai_sim.simulation.sixth_static_2d import expand_sixth
    with pytest.raises(TypeError, match="phase triplets"):
        expand_sixth([1.0] * 8)


@pytest.mark.parametrize("setting,reason", [
    ({"phases": 6}, "three-phase"),
    ({"pwm": True}, "PWM"),
    ({"drive": "voltage"}, "voltage"),
    ({"current_waveform": "block"}, "block"),
    ({"unbalanced_winding": True}, "unbalanced"),
    ({"transient_demagnetisation": True}, "transient"),
])
def test_unsupported_sources_have_clear_reason(setting, reason):
    from motor_ai_sim.simulation.sixth_static_2d import refusal_reasons
    assert any(reason in item for item in refusal_reasons(setting))


def test_refuses_eddy_without_solving_sixth(monkeypatch):
    # Refusal is at the wrapper boundary: no mesh or inner solve is entered.
    set_request_materials(OVERRIDE)
    state = {"main_requested": True}
    token = solver._SIXTH_STATIC_2D.set(state)
    try:
        def _must_not_enter(*args, **kwargs):
            raise AssertionError("invalid sixth-static eddy request reached solver")
        monkeypatch.setattr(solver, "_fem_transient_sliding_band_once", _must_not_enter)
        with pytest.raises(SixthStaticRefused, match="coupled eddy currents"):
            solver.fem_transient_sliding_band(
                n_steps_per_period=48, n_periods=1.0,
                geo_override=dict(GEO_30MM), rpm=RPM,
                connection=CONNECTION, I_phase_rms=3.0,
                rotor_eddy=True, eddy=True, n_sectors=2)
    finally:
        solver._SIXTH_STATIC_2D.reset(token)
        set_request_materials(None)
    assert state.get("refusal")
