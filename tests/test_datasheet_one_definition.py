"""The motor card states each number by the definition of the catalogue (results review, 2026-12-24).

* bearings and windage are taken off once: the saved efficiency already contained them and the card took them off again;
* a generator's efficiency is output over input, not the motor's formula;
* torque and power are the catalogue's (a duty saved with the 3-D view off printed 2-D ones beside a 3-D voltage);
* the magnet temperature is the one the run was solved at, not the setting left in the panel;
* volt-amperes, power factor and torque per ampere stand on the voltage, the power and the torque printed on the same card;
* a friction nobody knows is missing, not zero.
"""
from __future__ import annotations

import io
import math

import pytest

from motor_ai_sim import duty_headline as DH, voltage_3d as V
from test_duty_headline import AIR, DRAG, E3, K, LOSS, T, W, X, duty, earlier, marked

DIE = {"geometry": {"stator_diameter": 200, "motor_length": 50, "num_slots": 24, "num_poles": 28, "rotor_outer_radius": 70.0, "air_gap": 1.0}}


@pytest.fixture(autouse=True)
def record(monkeypatch):
    monkeypatch.setattr(DH, "config_end3d", lambda die_doc, cfg_doc: dict(E3))
    monkeypatch.setattr(V, "config_k_flux", lambda die_doc, cfg_doc: K)


def card(*duties, **cfg):
    from openpyxl import load_workbook

    from motor_ai_sim.datasheet import build_datasheet
    doc = {"winding": {"star_delta": "star"}, "duties": list(duties), **cfg}
    wb = load_workbook(io.BytesIO(build_datasheet(die="D", cfg="C", die_doc=DIE, cfg_doc=doc)))
    return {str(r[0].value): [c.value for c in r[1:1 + len(duties)]] for r in wb["Motor card"].iter_rows() if r[0].value}, wb


BEARINGS = {"A": {"card": "test"}, "B": {"card": "test"}}


@pytest.fixture
def bearings(monkeypatch):
    """A machine with bearings whose analytic model answers 30 W + 10 W for a run that names none itself."""
    from motor_ai_sim import bearings as B
    monkeypatch.setattr(B, "has_bearings", lambda a: bool(a))
    monkeypatch.setattr(B, "machine_bearing_losses", lambda *a, **k: {"has_bearings": True, "P_bearings_W": 30.0, "P_windage_W": 10.0, "P_mech_extra_W": 40.0})
    return {"bearings": BEARINGS}


def test_friction_is_taken_off_once(bearings):
    rotor = K * AIR - DRAG
    rows, _ = card(duty(marked(), torque=rotor / W, power=(rotor - X) / 1000, eta=100 * (rotor - X) / (rotor + LOSS)), **bearings)
    assert rows["Electromagnetic efficiency (%)"][0] == pytest.approx(100 * rotor / (rotor + LOSS), abs=0.006)
    assert rows["Shaft efficiency (%)"][0] == pytest.approx(100 * (rotor - X) / (rotor + LOSS), abs=0.006)
    assert rows["Bearing loss (W)"][0] == pytest.approx(X - 1.0) and rows["Windage (W)"][0] == pytest.approx(1.0)
    assert rows["Total losses incl. mechanical (W)"][0] == pytest.approx(LOSS + X)


def test_a_run_without_friction_gets_the_model_once(bearings):
    rows, _ = card(duty(earlier(), torque=K * T, power=K * AIR / 1000, eta=100 * K * AIR / (K * AIR + LOSS), stamp=K), **bearings)
    assert rows["Electromagnetic efficiency (%)"][0] == pytest.approx(100 * K * AIR / (K * AIR + LOSS), abs=0.006)
    assert rows["Shaft efficiency (%)"][0] == pytest.approx(100 * (K * AIR - 40.0) / (K * AIR + LOSS), abs=0.006)
    assert rows["Bearing loss (W)"][0] == pytest.approx(30.0)


def test_a_generator_is_output_over_input(bearings):
    put_in = K * AIR + DRAG
    rows, _ = card(duty(marked("generator", friction=None), torque=T, power=put_in / 1000, eta=100 * put_in / (put_in + LOSS), mode="generator"),
                   role="generator", **bearings)
    assert rows["Electromagnetic efficiency (%)"][0] == pytest.approx(100 * (put_in - LOSS) / put_in, abs=0.006)
    assert rows["Shaft efficiency (%)"][0] == pytest.approx(100 * (put_in - LOSS) / (put_in + 40.0), abs=0.006)
    assert rows["Torque (N·m)"][0] == pytest.approx(K * T, abs=0.006)


def test_a_saved_result_without_its_run_keeps_its_own_number(bearings):
    bare = {"name": "old", "mode": "motor", "rpm": 3000, "torque_nm": 95.0, "power_kw": K * AIR / 1000}
    rows, _ = card({**bare, "result": {"efficiency_pct": 90.0, "loss_w": 3000.0}}, **bearings)
    assert rows["Electromagnetic efficiency (%)"][0] == 90.0
    assert rows["Shaft efficiency (%)"][0] == pytest.approx(90.0 * (1 - 40.0 / (K * AIR)), abs=0.006)
    rows, _ = card({**bare, "result": {"efficiency_pct": 90.0, "loss_w": 3000.0, "loss_mech_w": 25.0}}, **bearings)
    assert rows["Shaft efficiency (%)"][0] == 90.0                          # saved with its friction inside: not taken off again


def test_no_bearings_no_shaft_efficiency():
    rows, _ = card(duty(earlier(), torque=K * T, power=K * AIR / 1000, eta=97.0, stamp=K))
    assert "Shaft efficiency (%)" not in rows and rows["Efficiency (%)"][0] == pytest.approx(100 * K * AIR / (K * AIR + LOSS), abs=0.006)


def test_torque_power_and_the_electrical_rows_are_on_one_basis():
    s = earlier(V_phase_rms_V=140.0, Kt_Nm_per_Arms=T / 80.0, P_elec_in_solved_W=AIR + LOSS)
    rows, wb = card(duty(s, torque=T, power=AIR / 1000, eta=97.2), battery={"v_min": 280.0, "v_nom": 350.0, "v_max": 400.0})
    assert rows["Torque (N·m)"][0] == pytest.approx(K * T) and rows["Power (kW)"][0] == pytest.approx(K * AIR / 1000, abs=0.006)
    assert rows["Minimum bus voltage (V)"][0] == pytest.approx(300.0 * K, abs=0.06)
    assert rows["Torque per ampere at this load, T / I (N·m/A rms)"][0] == pytest.approx(K * T / 80.0, abs=1e-4)
    kva, p_el = 3 * 140.0 * K * 80.0 / 1000, K * AIR + LOSS
    assert rows["Apparent power (kVA)"][0] == pytest.approx(kva, abs=0.006)
    assert rows["Power factor"][0] == pytest.approx((AIR + LOSS) / (3 * 140.0 * 80.0), abs=0.0006)            # of the solve itself: never above 1
    assert rows["DC current at 350 V pack (A)"][0] == pytest.approx(p_el / 350.0, abs=0.06)


def test_the_magnet_temperature_is_the_one_of_the_solve():
    hot = duty(earlier(magnet_temp_used_c=87.7), torque=K * T, eta=97.0, stamp=K, mesh={"sim.magnetTempC": 150}, name="coupled")
    old = duty(earlier(), torque=K * T, eta=97.0, stamp=K, mesh={"sim.magnetTempC": 120}, name="plain")
    rows, _ = card(hot, old)
    names = rows["Duty"]
    assert dict(zip(names, rows["Magnet temperature (°C)"])) == {"coupled": 88, "plain": 120}


def test_columns_on_different_bases_say_so():
    rows, _ = card(duty(marked(), torque=1.0, name="a"), duty(earlier(), torque=T, name="b"))
    assert rows["Torque basis"][0] in ("shaft", "as saved") and rows["Torque basis"][1] == "electromagnetic"


def test_a_small_motor_keeps_its_digits():
    rows, _ = card(duty(earlier(t=0.02, loss=1.5, amps=2.0), torque=0.02, power=0.02 * W / 1000, eta=None, loss=1.5))
    assert rows["Power (kW)"][0] == pytest.approx(K * 0.02 * W / 1000, rel=5e-4) and rows["Torque (N·m)"][0] == pytest.approx(0.019)


def test_nothing_delivered_has_no_efficiency_on_the_card(bearings):
    rows, _ = card(duty(earlier(t=0.0, amps=0.0), torque=0.0, power=0.0, eta=0.0), **bearings)
    assert rows["Electromagnetic efficiency (%)"][0] in (None, "—", "-", "") and rows["Shaft efficiency (%)"][0] in (None, "—", "-", "")
