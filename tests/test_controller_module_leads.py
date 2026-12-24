"""The leads of a SiC six-pack carry the leg current and cost their watts.

The datasheets print R_DS(on) of the chip and, separately, the module lead
resistance terminals - chip (0.64 mOhm per switch).  The IGBT modules counted
it; the SiC modules had it on the card and nowhere in the loss.
"""
from __future__ import annotations

import pytest

from motor_ai_sim.inverter import devices as D
from motor_ai_sim.inverter.coupling import fit_device_drop
from motor_ai_sim.inverter.losses import solve_controller


def _solve(part, **kw):
    r = dict(standalone=True, device=part, v_dc_V=750.0, i_phase_rms_A=400.0,
             f_elec_hz=500.0, f_carrier_hz=10_000.0, modulation_index=0.8,
             power_factor=0.9, dead_time_us=0.5,
             cooling={"coolant": "water_glycol_50", "flow_lpm": 10.0, "t_in_c": 60.0})
    r.update(kw)
    return solve_controller(r)


@pytest.mark.parametrize("part", ["FS01MR12A8MA2B", "FS03MR12A7MA2B"])
def test_the_leads_are_in_the_loss_and_not_in_the_junction(part):
    a, b = _solve(part), _solve(part, include_lead_resistance=False)
    want = 3 * 400.0 ** 2 * 0.64e-3                                   # 307 W
    assert a["losses"]["lead_W"] == pytest.approx(want, rel=1e-3)
    assert b["losses"]["lead_W"] == 0.0
    assert a["losses"]["total_W"] - b["losses"]["total_W"] == pytest.approx(want, rel=0.03)
    assert a["efficiency"]["inverter"] < b["efficiency"]["inverter"]
    # the coolant is a little warmer, the drop over R_th(j-f) is the chip's
    rise = lambda o: o["thermal"]["t_j_max_c"] - o["thermal"]["t_coolant_mean_c"]
    assert rise(a) == pytest.approx(rise(b), abs=0.5)
    # the parts add up to the total, per leg and for the bridge
    L = a["losses"]
    assert L["conduction_W"] + L["third_quadrant_W"] + L["switching_W"] == pytest.approx(
        L["total_W"], abs=0.3)
    br = a["bridges"][0]
    assert sum(g["p_leg_W"] + g["p_lead_W"] for g in br["legs"]) == pytest.approx(
        br["p_loss_W"], abs=0.5)


def test_the_coupled_drop_holds_the_leads_and_a_discrete_part_has_none():
    c = D.get_device("FS01MR12A8MA2B")
    d = fit_device_drop(c, t_j_c=125.0, n_parallel=1, i_leg_peak_A=400.0, v_gs_on_V=18.0)
    assert d.r_ds_ohm == pytest.approx(c.r_ds_on_ohm(125.0, 18.0) + 0.64e-3)
    assert D.get_device("IMCQ120R004M2H").r_lead_ohm == 0.0
    assert _solve("IMCQ120R004M2H", i_phase_rms_A=100.0)["losses"]["lead_W"] == 0.0
