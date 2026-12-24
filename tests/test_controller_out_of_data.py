"""A number that is not inside the card's own data says so, and says why.

The solve had one warning for every case, "each device carries more current
than the card's switching-energy curves cover", also when the current was well
inside and the bus or the gate resistance was not.  Other cases (gate voltage
without data, no gate-resistance law, energies of one temperature only, an
estimate instead of measured energies) said nothing the reader could see.
"""
from __future__ import annotations

import pytest

from motor_ai_sim.inverter.devices import get_device
from motor_ai_sim.inverter.losses import solve_controller


def _solve(device: str, **kw):
    req = dict(standalone=True, device=device, v_dc_V=800.0, i_phase_rms_A=100.0,
               f_elec_hz=500.0, f_carrier_hz=20000.0, modulation_index=0.9,
               power_factor=0.9, cooling={"mode": "liquid", "flow_lpm": 10.0, "t_in_c": 60.0})
    req.update(kw)
    return solve_controller(req)


def _said(res) -> str:
    return " | ".join(res["warnings"])


def test_a_bus_above_the_table_is_not_called_a_current():
    said = _said(_solve("IMCQ120R004M2H"))
    assert "the bus of 800 V is above the 750.4 V of the switching-energy table" in said
    assert "current" not in said and "A in one device" not in said


def test_a_current_above_the_table_is_named_with_both_numbers():
    said = _said(_solve("IMCQ120R004M2H", v_dc_V=700.0, i_phase_rms_A=230.0))
    assert "325 A in one device is above the 27" in said     # 230 A rms = 325 A peak
    assert "the bus of" not in said


def test_inside_the_data_nothing_is_said():
    said = _said(_solve("IMCQ120R004M2H", v_dc_V=700.0))
    assert "outside the data of the card" not in said


@pytest.mark.parametrize("extra, text", [
    ({"r_g_ext_ohm": 10.0}, "those at a gate resistance of"),
    ({"v_gs_off_V": 0.0}, "no switching energies at V_GS(off) 0 V, the -5 V ones are used"),
    ({"v_gs_on_V": 12.0}, "no on-state resistance at V_GS(on) 12 V, the 15 V one is used"),
])
def test_a_module_without_data_for_the_gate_drive_says_so(extra, text):
    base = dict(v_dc_V=750.0, f_carrier_hz=10000.0)
    assert "outside the data of the card" not in _said(_solve("FS03MR12A7MA2B", **base))
    assert text in _said(_solve("FS03MR12A7MA2B", **base, **extra))


def test_energies_of_one_test_point_are_named_as_such():
    said = _said(_solve("IMDQ75R004M2H", v_dc_V=470.0, switching_source="datasheet"))
    assert "published at 25 degC only" in said and "published at 262.4 A only" in said


def test_an_estimate_is_called_an_estimate():
    said = _said(_solve("IGC019S06S1", v_dc_V=22.0, i_phase_rms_A=30.0, f_carrier_hz=48000.0))
    assert "an estimate from gate charge and switching times (a lower bound)" in said


def test_the_igbt_module_names_the_bus_its_energies_were_measured_at():
    base = dict(i_phase_rms_A=300.0, f_carrier_hz=8000.0)
    assert "the 600 V ones, scaled to 800 V" in _said(_solve("2MBI800XNE120-50", **base))
    assert "outside the data" not in _said(_solve("2MBI800XNE120-50", v_dc_V=600.0, **base))
    assert "of the switching-energy figure, extrapolated" in _said(
        _solve("2MBI800XNE120-50", v_dc_V=600.0, r_g_ext_ohm=30.0, **base))


def test_the_note_quotes_the_law_that_was_used():
    e = get_device("IMCQ120R004M2H").e_switch(
        i_d_A=100.0, t_j_c=125.0, v_dc_V=700.0, source="datasheet")
    law = next(n for n in e["notes"] if n.startswith("bus scaling"))
    assert "^1.8" in law and "ASSUMPTION" not in law
