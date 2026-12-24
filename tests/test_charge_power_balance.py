"""Charging: the shaft pays the iron and magnet loss, the pack does not.

The passport's torque is a field torque solved without eddy currents, so
torque times speed is the converted power.  The analytic charging model took
every loss off it, iron and magnets included; the field run and the reports
follow ``shaft_convention`` (generator: P = k*G + D, E = P - L), where those
losses are extra shaft power.
"""
from __future__ import annotations

import copy
import math

import pytest

from motor_ai_sim import shaft_convention as SC
from motor_ai_sim.charge_analytic import charge_at, charge_map

BATT = {"cells": 200, "v_nom": 750.0, "v_max": 860.0, "n_parallel": 3,
        "r_int_mohm": 0.37, "capacity_ah": 45.0, "i_charge_max_a": 810.0}

#: A 240 Nm, 4000 rpm generator with 800 W iron and 150 W magnet loss.
PP = {"I0_A": 200.0, "rpm0": 4000.0, "R0_ohm": 0.01, "T0_Nm": 240.0,
      "Vemf0_peak_V": 200.0, "L0_mm": 170.0,
      "current": {"I_A": [100.0, 200.0, 300.0], "T_Nm": [120.0, 240.0, 355.0]},
      "loss_grid": {"I_A": [100.0, 300.0], "rpm": [2000.0, 4000.0],
                    "Pfe_W": [[300.0, 800.0], [300.0, 800.0]],
                    "Pmag_W": [[40.0, 150.0], [40.0, 150.0]]}}


def test_the_charging_power_is_the_converted_power_less_the_copper():
    c = charge_at(PP, BATT, 200.0, 4000.0)
    gap = 240.0 * 2.0 * math.pi * 4000.0 / 60.0
    copper = 3.0 * 200.0 ** 2 * 0.01
    assert c["P_charge_W"] == pytest.approx(gap - copper, rel=1e-9)
    assert c["P_mech_W"] == pytest.approx(gap + 800.0 + 150.0, rel=1e-9)
    assert c["P_gap_W"] == pytest.approx(gap, rel=1e-9)
    assert c["eta_charge"] == pytest.approx((gap - copper) / (gap + 950.0), rel=1e-9)


def test_it_closes_like_the_shaft_convention_of_the_field_runs():
    c = charge_at(PP, BATT, 200.0, 4000.0)
    b = SC.balance(t_field_nm=-240.0, rpm=4000.0, k=None, d_w=950.0,
                   p_loss_w=1200.0 + 950.0)
    assert c["P_charge_W"] == pytest.approx(b["P_elec_W"], rel=1e-9)
    assert c["P_mech_W"] == pytest.approx(b["P_mech_W"], rel=1e-9)
    assert c["eta_charge"] == pytest.approx(b["efficiency"], rel=1e-9)


def test_more_iron_loss_costs_shaft_power_not_charging_power():
    hot = copy.deepcopy(PP)
    hot["loss_grid"]["Pfe_W"] = [[600.0, 1600.0], [600.0, 1600.0]]
    a, b = (charge_at(p, BATT, 200.0, 4000.0) for p in (PP, hot))
    assert b["P_charge_W"] == pytest.approx(a["P_charge_W"], rel=1e-12)
    assert b["P_mech_W"] == pytest.approx(a["P_mech_W"] + 800.0, rel=1e-9)
    assert b["eta_charge"] < a["eta_charge"]


def test_what_the_carrier_adds_does_come_off_the_pack():
    pwm = copy.deepcopy(PP)
    pwm["pwm"] = {"f_sw_ref_Hz": 16000.0, "f_sw_Hz": [16000.0],
                  "points": [{"f_sw_Hz": 16000.0, "I_A": 200.0, "rpm": 4000.0,
                              "dP_mag_W": 60.0, "dP_fe_W": 90.0, "dP_cu_ac_W": 30.0}]}
    a = charge_at(pwm, BATT, 200.0, 4000.0)
    b = charge_at(pwm, BATT, 200.0, 4000.0, pwm=True)
    assert b["P_charge_W"] == pytest.approx(a["P_charge_W"] - 180.0, rel=1e-9)
    assert b["P_mech_W"] == pytest.approx(a["P_mech_W"], rel=1e-12)


def test_an_idle_machine_still_charges_nothing_and_the_map_follows():
    c = charge_at(PP, BATT, 1e-6, 4000.0)
    assert abs(c["P_charge_W"]) < 1.0 and c["P_mech_W"] == pytest.approx(950.0, abs=1.0)
    rows = charge_map(PP, BATT, n=3)
    top = rows[-1]
    at = charge_at(PP, BATT, top["I_A"], top["rpm"])
    assert top["P_charge_W"] == pytest.approx(at["P_charge_W"], rel=1e-12)
