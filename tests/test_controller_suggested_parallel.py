"""The device table's per-switch current is the solve's, parallel paths included.

On a winding with parallel paths a bridge per coil (or per half of the paths)
carries only its share of the phase current; the table asked for two to four
times the devices the solve then loaded.
"""
from __future__ import annotations

import pytest

from motor_ai_sim.inverter.losses import solve_controller
from motor_ai_sim.routes import controller as rc


@pytest.mark.parametrize("topology", ["one_3ph", "two_3ph", "h_bridge"])
@pytest.mark.parametrize("paths", [1, 4])
@pytest.mark.parametrize("sd", ["star", "delta"])
def test_the_table_and_the_solve_name_one_current(monkeypatch, topology, paths, sd):
    machine = {"num_slots": 24, "num_poles": 20, "single_layer": True, "winding_n_parallel": paths}
    monkeypatch.setattr(rc, "_duty_defaults", lambda *a: {
        "i_phase_rms_A": 120.0, "star_delta": sd, "die": "D", "config": "C", "duty": "x"})
    monkeypatch.setattr(rc, "_live_machine", lambda body: {"values": dict(machine)})
    got, _ = rc._switch_current_for(topology, "D", "C", "x")
    out = solve_controller(dict(
        machine, star_delta=sd, topology=topology, device="IMCQ120R004M2H", v_dc_V=800.0,
        i_phase_rms_A=120.0, p_ac_W=60_000.0, f_elec_hz=1000.0, f_carrier_hz=10_000.0,
        power_factor=0.95, dead_time_us=0.0,
        cooling={"mode": "liquid", "flow_lpm": 10.0, "t_in_c": 60.0}))
    assert got == pytest.approx(out["point"]["i_switch_rms_max_A"], rel=0.02)
