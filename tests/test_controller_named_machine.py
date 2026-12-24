"""A request that names a configuration is solved on THAT motor.

The duty's current and power came from the named configuration, but slots,
poles, layers and parallel paths came from whatever motor the workspace had
loaded: a wrong frequency, coil map and coil current, and no word about it.
"""
from __future__ import annotations

import pytest

from motor_ai_sim import duty_results as dr
from motor_ai_sim.routes import controller as rc
from motor_ai_sim.routes import family as fam

DIE = {"geometry": {"num_seg": 4, "num_slots_per_segment": 6, "num_poles_per_segment": 7}}
CFG = {"winding": {"layers": 2, "n_parallel": 4}}


@pytest.fixture
def catalog(monkeypatch):
    monkeypatch.setattr("motor_ai_sim.config.get_config", lambda *a, **k: {
        "geometry": {"num_slots": 12, "num_poles": 10}, "winding": {"layers": 1, "n_parallel": 1}})
    monkeypatch.setattr(fam, "config_doc", lambda d, c: dict(CFG) if (d, c) == ("D", "C") else None)
    monkeypatch.setattr(fam, "_die_file", lambda d: d)
    monkeypatch.setattr(fam, "_load_yaml", lambda p, what: dict(DIE))
    monkeypatch.setattr(dr, "active_context", lambda: ("OTHER", "L10", "x"))
    monkeypatch.setattr(rc, "_DR", dr)


def test_slots_poles_layers_and_paths_are_the_named_motors(catalog):
    m = rc._live_machine({"die": "D", "config": "C"})
    v = m["values"]
    assert (v["num_slots"], v["num_poles"], v["single_layer"], v["winding_n_parallel"]) == (24, 28, False, 4)
    assert m["sources"]["num_poles"] == "D / C: geometry"


def test_the_frequency_follows_the_named_motors_poles(catalog, monkeypatch):
    monkeypatch.setattr(dr, "get", lambda d, c: {})
    monkeypatch.setattr(fam, "duty_entry", lambda d, c, u: {
        "rpm": 3000.0, "summary": {"I1_phase_rms_A": 40.0, "T_em_avg_Nm": 10.0, "star_delta": "star"}})
    out = rc._duty_defaults("D", "C", "x")
    assert out["f_elec_hz"] == pytest.approx(3000.0 / 60.0 * 14)


def test_the_request_still_wins_and_the_loaded_motor_keeps_its_live_values(catalog, monkeypatch):
    assert rc._live_machine({"die": "D", "config": "C", "num_poles": 20})["values"]["num_poles"] == 20
    monkeypatch.setattr(dr, "active_context", lambda: ("D", "C", "x"))
    assert rc._live_machine({"die": "D", "config": "C"})["values"]["num_poles"] == 10
    assert rc._live_machine({})["values"]["num_slots"] == 12


def test_an_unreadable_configuration_reads_as_before(catalog):
    m = rc._live_machine({"die": "D", "config": "gone"})
    assert m["values"]["num_poles"] == 10
    assert m["sources"]["num_poles"] == "the loaded machine's geometry"
