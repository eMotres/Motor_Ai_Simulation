"""One answer holds one capacitor current when two inverters interleave.

The ripple block shifted the second inverter's carrier, the DC-link block and
the report's "DC-link ripple current" did not.
"""
from __future__ import annotations

import pytest

from motor_ai_sim.inverter.losses import solve_controller


def _solve(deg, **kw):
    r = dict(standalone=True, n_inverters=2, set_shift_deg=30.0, device="IMCQ120R004M2H",
             v_dc_V=800.0, i_phase_rms_A=150.0, f_elec_hz=500.0, f_carrier_hz=20_000.0,
             modulation_index=0.6, power_factor=0.95, dead_time_us=0.0,
             ripple_l_d_uH=4000.0, ripple_l_xy_uH=4000.0, samples_per_carrier=80,
             cooling={"mode": "liquid", "flow_lpm": 10.0, "t_in_c": 60.0})
    if deg:
        r["carrier_interleave_deg"] = deg
    r.update(kw)
    return solve_controller(r)


@pytest.mark.parametrize("deg", [0.0, 90.0])
def test_the_link_and_the_ripple_block_agree(deg):
    o = _solve(deg)
    assert o["ripple"]["status"] == "computed"
    # 4 mH: the ripple current the link block leaves out is small here
    assert o["dc_link"]["i_cap_rms_A"] == pytest.approx(
        o["ripple"]["dc_link"]["i_cap_rms_A"], rel=0.03)


def test_interleaving_lowers_the_capacitor_current_and_no_loss():
    a, b = _solve(0.0), _solve(90.0)
    assert b["dc_link"]["i_cap_rms_A"] < 0.8 * a["dc_link"]["i_cap_rms_A"]
    assert a["losses"] == b["losses"]
