"""Search physics stays explicit and the magnet screen never certifies safety."""
import sys
import inspect
from types import ModuleType

import pytest

from motor_ai_sim.optimization import fast2d_policy as policy
from motor_ai_sim.simulation.search_profile import (
    search_enabled, search_scope, static_card_screen,
)


def test_search_scope_restores_and_screen_keeps_hot_candidate():
    assert not search_enabled()
    with search_scope(True):
        assert search_enabled()
        magnets = [{"idx": [1, 2], "tag": 17, "knee_shown": -500_000}]
        screen = static_card_screen(magnets, [0, -490_000, -560_000], 145)
    assert not search_enabled()
    assert screen["positions_checked"] == 8
    assert screen["magnet_temp_c"] == 145
    assert screen["min_margin_Apm"] == -60_000
    assert screen["below_static_knee_count"] == 1
    assert screen["status"] == "needs_full_validation"
    assert screen["reject_candidate"] is False
    assert [row["element"] for row in screen["per_element"]] == [1, 2]


def test_explicit_search_marker_does_not_change_fallback_arguments(monkeypatch):
    module = ModuleType("motor_ai_sim.simulation.sixth_static_2d")

    class Refused(ValueError):
        pass

    seen = []

    def fast(*args, **kwargs):
        seen.append(("fast", search_enabled(), args, kwargs))
        raise Refused("no exact image")

    def full(*args, **kwargs):
        seen.append(("full", search_enabled(), args, kwargs))
        return {"method": "sliding_band_p2", "daxis_source": "calibrated"}

    module.SixthStaticRefused = Refused
    module.run_one = fast
    monkeypatch.setitem(sys.modules, module.__name__, module)
    result = policy.evaluate(full, {"slot_height": 3}, 20, fast2d=True,
                             search_profile=True, demag=True)
    assert [(row[0], row[1]) for row in seen] == [("fast", True), ("full", False)]
    assert all(row[2:] == (({"slot_height": 3}, 20), {"demag": True}) for row in seen)
    assert result["fast2d_refusal"] == "no exact image"
    assert result["fast2d_profile"]["search_profile"] == policy.SEARCH_PROFILE
    assert result["fast2d_profile"]["search_applied"] is False
    assert not search_enabled()


def test_off_path_ignores_search_marker(monkeypatch):
    monkeypatch.delenv("OPT_FAST2D", raising=False)
    value = {"method": "sliding_band_p2"}
    def full(*args, **kwargs):
        assert not search_enabled()
        assert args == (1,) and kwargs == {"demag": True}
        return value
    assert policy.evaluate(full, 1, fast2d=False, search_profile=True,
                           demag=True) is value


def test_real_optimization_flags_need_explicit_search_scope(monkeypatch):
    from motor_ai_sim import config
    from motor_ai_sim.optimization import refine_proc
    from motor_ai_sim.simulation import fem_solver_2d as solver
    from motor_ai_sim.simulation.sixth_static_2d import SixthStaticRefused
    from motor_ai_sim.simulation.sixth_static_entry import run_one

    monkeypatch.setattr(config, "get_config", lambda: {
        "simulation": {"eddy": True, "demag": True, "tdm_demag": "full"},
        "geometry": {"num_slots": 12, "num_poles": 14},
    })
    calls = []

    def fake(**settings):
        calls.append(settings)
        state = solver._SIXTH_STATIC_2D.get()
        assert state["static_screen"] and not state["static_demag"]
        assert settings["rotor_eddy"] and settings["demag"] is False
        return {"method": policy.METHOD,
                "inc_ldq": {"Ld_mH": 1, "Lq_mH": 2}}

    fake.__signature__ = inspect.signature(refine_proc.run_one)
    monkeypatch.setattr(refine_proc, "run_one", fake)
    with pytest.raises(SixthStaticRefused, match="demagnetisation"):
        run_one({}, 2, 48, 120)
    assert not calls
    with search_scope(True):
        result = run_one({}, 2, 48, 120)
    assert result["search_loss_model"]["magnet_shaft_sleeve"] == (
        "eddy_solver_2d.rotor_eddy_solver_bc")
    assert len(calls) == 1
    assert not search_enabled()


def test_native_entry_reduces_only_explicit_search_physics(monkeypatch):
    from motor_ai_sim.simulation import fem_solver_2d as solver

    monkeypatch.setattr(solver, "_solve_with_gap_refinement",
                        lambda kwargs, gap_refine: kwargs)
    common = dict(n_steps_per_period=48, n_periods=1.0, gamma_deg=0,
                  I_phase_rms=20, rotor_eddy=True, eddy=True, demag=True,
                  tdm_demag="full", sampling_purpose="optimization")
    token = solver._SIXTH_STATIC_2D.set({"static_screen": True})
    try:
        reduced = solver.em_transient_eval(**common)
    finally:
        solver._SIXTH_STATIC_2D.reset(token)
    assert reduced["eddy"] is False and reduced["demag"] is False
    assert reduced["rotor_eddy"] is True and reduced["inc_ldq"] is True
    assert reduced["tdm_demag"] is None
    with pytest.raises(Exception, match="transient demagnetisation"):
        token = solver._SIXTH_STATIC_2D.set({"static_screen": False})
        try:
            solver.em_transient_eval(**common)
        finally:
            solver._SIXTH_STATIC_2D.reset(token)
    assert solver.em_transient_eval(**common) == {
        **reduced, "eddy": True, "demag": True, "tdm_demag": "full",
        "inc_ldq": False}
