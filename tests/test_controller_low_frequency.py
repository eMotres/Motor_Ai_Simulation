"""Near standstill one switch carries the peak current, not a share of a period.

The solve averages the loss over the electrical period.  Under a few hertz the
junction follows the current, so the average reads far too cold - and nothing
said so.
"""
from __future__ import annotations

import re

import pytest

from motor_ai_sim.inverter.losses import solve_controller


def _solve(device, f_el, **kw):
    r = dict(standalone=True, device=device, v_dc_V=800.0, i_phase_rms_A=150.0,
             f_elec_hz=f_el, f_carrier_hz=2000.0, modulation_index=0.05, power_factor=0.95,
             samples_per_carrier=8, dead_time_us=0.5,
             cooling={"mode": "liquid", "flow_lpm": 10.0, "t_in_c": 60.0})
    r.update(kw)
    return solve_controller(r)


def _line(o):
    return [w for w in o["warnings"] if "Held in the worst position" in w]


@pytest.mark.parametrize("device", ["IMCQ120R004M2H", "2MBI800XNE120-50"])
def test_the_peak_of_one_switch_is_named_below_ten_hertz(device):
    o = _solve(device, 5.0)
    assert len(_line(o)) == 1 and "for 100 ms at a time" in _line(o)[0]
    p, t = map(float, re.search(r"gives (\d+) W and reaches at least (\d+) degC", _line(o)[0]).groups())
    dev = o["bridges"][0]["legs"][0]
    avg = dev.get("p_igbt_per_device_W") or dev["p_device_W"]
    # conduction doubles (peak^2 against rms^2), switching goes with I_peak
    # against the half-wave mean I_peak / pi
    assert 1.7 * avg < p < 3.4 * avg
    assert t > o["thermal"]["t_j_max_c"] + 5.0
    assert _line(_solve(device, 50.0)) == []


def test_the_average_itself_does_not_move():
    a, b = _solve("IMCQ120R004M2H", 5.0), _solve("IMCQ120R004M2H", 50.0)
    assert a["losses"]["total_W"] == pytest.approx(b["losses"]["total_W"], rel=5e-3)
