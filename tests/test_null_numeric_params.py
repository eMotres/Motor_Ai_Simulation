"""A solver call whose body carries ``null`` for a numeric key with a default gets the default (2026-11-30: ``end_winding_factor: null`` in a coupled body was a 500)."""
from __future__ import annotations

import json

from motor_ai_sim.modules.solvers import _call_filtered


def _fn(a: float = 0.0, end_winding_factor: float = 0.0, magnet_temp_c=None, label: str = "x"):
    return {"a": a, "ewf": round(end_winding_factor, 3), "magnet": magnet_temp_c, "label": label}


def test_a_null_numeric_key_is_not_given():
    assert _call_filtered(_fn, {"a": 2.0, "end_winding_factor": None}) == {"a": 2.0, "ewf": 0.0, "magnet": None, "label": "x"}


def test_a_null_for_a_parameter_whose_default_is_none_stays_none_and_unknown_keys_are_ignored():
    assert _call_filtered(_fn, {"magnet_temp_c": None, "nonsense": None, "_private": 1})["magnet"] is None
    assert _call_filtered(_fn, {"end_winding_factor": 1.569})["ewf"] == 1.569           # a real value is untouched
    assert _call_filtered(_fn, {"label": None})["label"] == "x"                         # also for a string default


def test_the_coupled_em_call_and_the_real_transient_signature():
    import inspect
    from motor_ai_sim.routes import coupled as cp, simulation as sim
    assert cp._em_call(_fn, {"end_winding_factor": None, "a": 3.0})["ewf"] == 0.0           # through the coupled loop's own call
    params = inspect.signature(sim.get_fem_transient).parameters
    for k in ("end_winding_factor", "gamma_deg", "I_phase_rms", "n_periods", "stator_fillet_mm", "coil_temp_c", "v_phase_peak", "v_delta_deg"):
        assert params[k].default is not None and params[k].default is not inspect.Parameter.empty, k     # every numeric key of the round(...) block with a default falls back to it (mesh_size_mm / min_size_mm / outer_air_factor default to None and are resolved from the config before the key is built)
