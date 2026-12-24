"""The gate current of the charge estimate flows at the plateau voltage.

Q_gd and Q_gs2 are moved while the gate sits at the plateau, so the driver has
only (V_on - V_pl) or (V_pl - V_off) across the resistors.  The whole swing was
used: about twice the current, half the switching energy.
"""
from __future__ import annotations

import copy

import pytest

from motor_ai_sim.inverter import devices as dv

P = dict(i_d_A=30.0, t_j_c=100.0, v_dc_V=44.0, v_gs_off_V=0.0, v_gs_on_V=10.0, r_g_ext_ohm=1.6)


def test_the_plateau_sets_the_current_of_each_edge():
    c = dv.get_device("IQE050N08NM5SC")                  # V_pl 4.5 V, Q_sw 12.1 nC, R_G,int 0.62
    e = c.e_switch(source="datasheet", **P)
    for key, volts in (("e_on_J", 10.0 - 4.5), ("e_off_J", 4.5)):
        assert e[key] == pytest.approx(0.5 * 44.0 * 30.0 * 12.1e-9 / (volts / 2.22), rel=1e-6)
    assert "4.5 V plateau" in " ".join(e["notes"])


def test_it_comes_closer_to_the_vendor_model():
    for part in ("IQE050N08NM5SC", "IQE036N08NM6SC"):
        c = dv.get_device(part)
        q = {**P, "i_d_A": 60.0}
        a, s = c.e_switch(source="datasheet", **q), c.e_switch(source="spice", **q)
        ratio = (a["e_on_J"] + a["e_off_J"]) / (s["e_on_J"] + s["e_off_J"])
        assert 0.8 < ratio < 1.25                        # 0.48 and 0.59 before


def test_a_card_without_a_plateau_keeps_the_swing_and_says_so():
    doc = copy.deepcopy(dv.get_device("IQE050N08NM5SC").doc)
    doc["gate"].pop("v_plateau_V")
    e = dv.DeviceCard(doc)._e_switch_from_times_charges(**P)
    assert e["e_on_J"] == e["e_off_J"] == pytest.approx(0.5 * 44.0 * 30.0 * 12.1e-9 / (10.0 / 2.22))
    assert "whole gate swing" in " ".join(e["notes"])
