"""The report prints the torque and the phase voltage of the other pages (results review, 2026-12-24).

* page 1 multiplied the 2-D average of a shaft-side motor by the 3-D factor and stood above the catalogue, the datasheet and the
  project table, which state the shaft torque;
* the phase voltage peak was the 2-D one without a word, 4 to 6 % above the project table;
* a power with the 3-D factor inside was called "Rotor power, 2-D";
* a saved torque that carries its factor was multiplied by it again when the duty has no run.
"""
from __future__ import annotations

import pytest

from motor_ai_sim import duty_headline as DH, report as R
from test_duty_headline import AIR, DRAG, K, LOSS, T, W, earlier, marked


def number(cell):
    return float(str(cell).split(" ")[0].replace(",", ""))


def head(em, d=None, role="motor", brg=None):
    return {r[0]: r[1:] for r in R.headline_rows(role, {"name": "rated", "rpm": 3000.0, **(d or {})}, em, brg)}


def test_a_shaft_side_motor_states_its_shaft_torque():
    rows = head(marked())
    shaft = (K * AIR - DRAG) / W
    assert number(rows["Torque at the rotor"][0]) == pytest.approx(shaft, abs=0.006)
    assert "shaft torque" in rows["Torque at the rotor"][1] and "core and rotor losses" in rows["Torque at the rotor"][1]
    assert R.run_torque(marked())["t"] == pytest.approx(DH.run_numbers(marked(), "motor")["torque_nm"])


def test_a_generator_and_an_earlier_run_state_the_field_torque_with_the_factor():
    assert number(head(marked("generator"), {"mode": "generator"}, "generator")["Torque at the rotor"][0]) == pytest.approx(K * T, abs=0.006)
    assert number(head(earlier(end3d={"k_flux": K}))["Torque at the rotor"][0]) == pytest.approx(K * T, abs=0.006)
    assert number(head(earlier())["Torque at the rotor"][0]) == pytest.approx(T, abs=0.006)


def test_the_power_is_called_2d_only_when_it_is():
    assert "Rotor power, 2-D" in head(earlier())
    rows = head(earlier(end3d={"k_flux": K}))
    assert "Rotor power, 2-D" not in rows and number(rows["Rotor power"][0]) == pytest.approx(K * AIR / 1000, abs=0.006)


def test_the_phase_voltage_carries_the_factor_of_the_line_voltage():
    em = earlier(V_phase_peak_V=60.0, V_line_peak_V=100.0, end3d={"k_flux": K, "V_line_peak_corrected_V": 100.0 * K})
    col = {"duty": "rated", "d": {"name": "rated", "rpm": 3000.0, "mode": "motor"}, "em": em, "result": {}, "res": {}}
    rows = {r[0]: r[1] for r in R.em_compare_rows([col], {})[1]}
    assert number(rows["Phase voltage, waveform peak × k_3d,V [V]"]) == pytest.approx(60.0 * K, abs=0.06)
    assert number(rows["Line voltage, waveform peak × k_3d,V [V]"]) == pytest.approx(100.0 * K, abs=0.06)
    assert R.phase_peak(earlier(V_phase_peak_V=60.0)) == 60.0 and R.phase_peak({}) is None


def test_a_saved_torque_without_a_run_is_not_corrected_twice():
    d = {"torque_nm": 9.5, "mode": "motor", "result": {"end3d_k": 0.95}}
    assert R.run_torque({}, d) == {"t": 9.5, "t_2d": None, "basis": DH.AS_STORED}
    assert R.duty_cycle_torques([{"duty": "a", "d": d, "em": {}}]) == {"a": 9.5}
    rows = {r[0]: r[1] for r in R.em_compare_rows([{"duty": "a", "d": {**d, "rpm": 3000.0}, "em": {}, "result": {}, "res": {}}], {})[1]}
    assert number(rows["Torque, 2-D [N·m]"]) == pytest.approx(10.0)
    assert head({}, d)["Torque at the rotor"] == ["9.5 N·m", "as it was saved with the duty: no stored run states it"]


def test_a_small_motor_keeps_its_digits():
    rows = head(earlier(t=0.02, loss=1.5, amps=2.0))
    assert rows["Rotor power, 2-D"][0] == "0.006283 kW" and rows["Torque at the rotor"][0] == "0.02 N·m"
    assert R._fmt_card(179.898, "N·m") == "179.9 N·m" and R._fmt_card(None, "kW") == "—"


def test_a_run_at_no_load_shows_its_zero_and_not_the_saved_torque():
    assert number(head(earlier(t=0.0, amps=0.0), {"torque_nm": 5.0})["Torque at the rotor"][0]) == 0.0
