"""Is the DC link high enough, with the bridge's own loss, and on an empty pack?

The solve held the motor's own voltage against the linear limit of the link in
use, the NOMINAL battery.  Neither the voltage the bridge itself loses (dead
time, on-state) nor the lowest battery voltage was looked at, so nothing said
that a point fits the nominal pack and is out of reach at the end of the
discharge.
"""
from __future__ import annotations

import math

import numpy as np
import pytest

from motor_ai_sim.inverter import drive_source as ds
from motor_ai_sim.inverter import waveforms as wf
from motor_ai_sim.inverter.link_voltage import leg_need
from motor_ai_sim.inverter.losses import solve_controller

R, V_SD = 0.010, 4.0                     # one leg: 10 mOhm channel, 4 V diode
F_EL, F_SW, T_D = 500.0, 20000.0, 0.5e-6


def _drop(i, _d):
    s = 2.0 * T_D * F_SW
    return (1.0 - s) * R * i + s * V_SD


def _terminal_fundamental(v_dc, m, lag_deg, i_pk):
    """Peak and phase (against the current) of the leg voltage, in the time
    domain: gating, dead-time windows, diode and channel, nothing averaged."""
    st = wf.ModulatorSetup(f_elec_hz=F_EL, f_carrier_hz=F_SW, v_dc_V=v_dc,
                           modulation_index=m, samples_per_carrier=1000,
                           dead_time_s=T_D, modulation="sine")
    u = st.grid()
    i = i_pk * np.sin(2.0 * math.pi * u)
    v = wf.leg_terminal_voltage(st, u, wf.switch_states(st, u, lag_deg), i, r_ds_ohm=R,
                                v_sd=lambda a: np.full(a.shape, V_SD),
                                dead_samples=wf.dead_samples_for(st))
    z = 2.0 * np.mean(v * np.exp(-1j * (2.0 * math.pi * u - math.pi / 2.0)))
    return abs(z), math.degrees(math.atan2(z.imag, z.real))


@pytest.mark.parametrize("lag_deg", [0.0, 25.0, 60.0, 155.0])
def test_a_link_of_the_needed_height_gives_the_machine_its_voltage(lag_deg):
    v1, i_pk = 360.0, 280.0
    r = leg_need(v1_V=v1, v_dc_V=800.0, lag_deg=lag_deg, i_peak_A=i_pk,
                 dead_share=T_D * F_SW, m_limit=1.0, device_drop=_drop)
    need = r["v_dc_needed_V"]
    at = leg_need(v1_V=v1, v_dc_V=need, lag_deg=lag_deg, i_peak_A=i_pk,
                  dead_share=T_D * F_SW, m_limit=1.0, device_drop=_drop)
    assert at["m_needed"] == pytest.approx(1.0, abs=1e-3)
    ref = math.degrees(math.atan2(v1 * math.sin(math.radians(lag_deg)),
                                  v1 * math.cos(math.radians(lag_deg)) + at["v_lost_V"]))
    got, phase = _terminal_fundamental(need, 1.0, ref, i_pk)
    assert got == pytest.approx(v1, rel=4e-3)
    assert phase == pytest.approx(lag_deg, abs=0.5)
    # a motor needs more than twice its phase voltage, a generator less
    assert (need > 2.0 * v1) == (lag_deg < 90.0)


def _solve(device, **kw):
    req = dict(standalone=True, device=device, v_dc_V=800.0, i_phase_rms_A=150.0,
               f_elec_hz=500.0, f_carrier_hz=20000.0, modulation_index=0.98,
               power_factor=0.95, dead_time_us=0.5,
               cooling={"mode": "liquid", "flow_lpm": 10.0, "t_in_c": 60.0})
    req.update(kw)
    return solve_controller(req)


def _said(res):
    return " | ".join(res["warnings"])


def test_the_loss_of_the_bridge_counts_at_the_linear_limit():
    out = _solve("IMCQ120R004M2H")
    lv = out["link_voltage"]
    assert lv["v_lost_per_leg_V"] == pytest.approx(4.0 / math.pi * 0.01 * 800.0, rel=0.15)
    assert lv["v_dc_needed_V"] > 800.0 and lv["modulation_index_needed"] > 1.0
    assert "800 V link is too low once the bridge's own voltage loss is counted" in _said(out)
    assert 690.0 < lv["v_dc_needed_svpwm_V"] < 705.0
    fine = _solve("IMCQ120R004M2H", modulation_index=0.90)
    assert "too low once" not in _said(fine) and fine["link_voltage"]["v_dc_needed_V"] < 800.0


def test_the_empty_battery_is_judged_and_named():
    base = dict(modulation_index=0.90)
    low = _solve("IMCQ120R004M2H", _pack_v_min_V=640.0, **base)
    assert low["link_voltage"]["reached_on_empty_pack"] is False
    assert "EMPTY BATTERY: at 640 V" in _said(low)
    ok = _solve("IMCQ120R004M2H", _pack_v_min_V=760.0, **base)
    assert ok["link_voltage"]["reached_on_empty_pack"] is True
    assert "EMPTY BATTERY" not in _said(ok)
    none = _solve("IMCQ120R004M2H", **base)
    assert none["link_voltage"]["reached_on_empty_pack"] is None
    # the check changes no loss
    assert low["losses"] == ok["losses"] == none["losses"]


def test_an_igbt_module_loses_far_more_and_is_judged_the_same_way():
    out = _solve("2MBI800XNE120-50", f_carrier_hz=8000.0, i_phase_rms_A=300.0,
                 modulation_index=0.95, dead_time_us=3.0, _pack_v_min_V=790.0)
    lv = out["link_voltage"]
    assert 24.0 < lv["v_lost_per_leg_V"] < 28.0             # 24.4 V dead time + V_CE / V_F
    assert lv["v_dc_needed_V"] > 800.0 and lv["reached_on_empty_pack"] is False


def test_an_h_bridge_keeps_its_own_limit():
    out = solve_controller(dict(
        num_slots=12, num_poles=10, single_layer=True, star_delta="star",
        topology="h_bridge", device="IMCQ120R004M2H", v_dc_V=800.0,
        i_phase_rms_A=150.0, f_elec_hz=500.0, f_carrier_hz=20000.0, dead_time_us=0.5,
        modulation_index=1.2, p_ac_W=3 * 150.0 * 1.2 * 400.0 / math.sqrt(2) * 0.95,
        cooling={"mode": "liquid", "flow_lpm": 10.0, "t_in_c": 60.0}))
    lv = out["link_voltage"]
    assert lv["v_dc_needed_svpwm_V"] is None and lv["modulation_limit"] == 1.0
    assert lv["v_dc_needed_V"] < 800.0


@pytest.mark.parametrize("batt, link, want", [
    ({"v_min": 640.0, "v_nom": 750.0, "v_max": 860.0}, 750.0, 640.0),
    ({"v_min": 640.0, "v_nom": 750.0, "v_max": 860.0}, 900.0, None),    # another supply
    ({"v_min": 640.0, "v_nom": 750.0, "v_max": 860.0}, 600.0, None),
    ({"v_nom": 750.0}, 750.0, None),
    (None, 750.0, None),
])
def test_only_the_pack_that_feeds_the_link_is_asked(batt, link, want):
    assert ds.empty_pack_v({"battery": batt}, link) == want


def test_the_route_hands_the_empty_pack_over_and_keys_the_answer_by_it(monkeypatch):
    from motor_ai_sim import duty_results as dr
    from motor_ai_sim.routes import controller as rc
    from motor_ai_sim.routes import family as fam
    doc = {"battery": {"v_min": 640.0, "v_nom": 750.0, "v_max": 860.0}}
    monkeypatch.setattr(rc, "_DR", dr)
    monkeypatch.setattr(dr, "get", lambda die, cfg: {})
    monkeypatch.setattr(fam, "config_doc", lambda die, cfg: dict(doc))
    monkeypatch.setattr(fam, "duty_entry", lambda die, cfg, duty: {})
    ask = {"die": "D", "config": "C", "duty": "x", "device": "IMCQ120R004M2H",
           "i_phase_rms_A": 100.0, "p_ac_W": 5e4, "f_elec_hz": 500.0, "power_factor": 0.9,
           "num_slots": 12, "num_poles": 10}
    a, _ = rc._build_request(dict(ask), None)
    assert a["v_dc_V"] == 750.0 and a["_pack_v_min_V"] == 640.0
    doc["battery"]["v_min"] = 600.0
    b, _ = rc._build_request(dict(ask), None)
    assert rc._history_key(a) != rc._history_key(b)
