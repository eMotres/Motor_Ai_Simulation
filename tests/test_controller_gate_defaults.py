"""The gate drive a request does not state is the DEVICE's own.

One fixed 18 V / 0 V pair is right for CoolSiC only.  On a 10 V OptiMOS it
made the gate current of the charge-based switching estimate 1.8 times too
large, and on a 5 V GaN part it failed the gate-voltage limit as well.
"""
from __future__ import annotations

import pytest

from motor_ai_sim.inverter import devices as D
from motor_ai_sim.inverter import losses as lo


@pytest.mark.parametrize("part, on, off", [
    ("IMCQ120R004M2H", 18.0, 0.0),
    ("IMDQ75R004M2H", 18.0, 0.0),
    ("FS03MR12A7MA2B", 18.0, -5.0),       # characterised at -5 V only
    ("IQE050N08NM5SC", 10.0, 0.0),
    ("IQE018N06NM6SC", 10.0, 0.0),
    ("IGC019S06S1", 5.0, 0.0),
])
def test_the_card_names_its_own_gate_voltages(part, on, off):
    c = D.get_device(part)
    assert (c.v_gs_on_default_V, c.v_gs_off_default_V) == (on, off)


def _req(part, **kw):
    r = dict(standalone=True, n_inverters=1, device=part, devices_parallel=1,
             v_dc_V=44.0, i_phase_rms_A=20.0, f_elec_hz=500.0,
             f_carrier_hz=20_000.0, modulation_index=0.9, power_factor=0.9,
             dead_time_us=0.1, r_g_ext_ohm=5.1, switching_source="datasheet",
             cooling={"coolant": "water_glycol_50", "flow_lpm": 5.0, "t_in_c": 40.0})
    r.update(kw)
    return r


@pytest.mark.parametrize("part, own", [("IQE050N08NM5SC", 10.0),
                                       ("IGC019S06S1", 5.0)])
def test_a_blank_gate_voltage_solves_at_the_devices_own(part, own):
    blank = lo.solve_controller(_req(part))
    typed = lo.solve_controller(_req(part, v_gs_on_V=own, v_gs_off_V=0.0))
    assert blank["settings"]["v_gs_on_V"] == own
    assert blank["losses"]["switching_W"] == typed["losses"]["switching_W"] > 0.0
    gate = next(r for r in blank["limits"] if r["name"] == "Gate voltage")
    assert gate["verdict"] == "pass"


def test_a_typed_gate_voltage_is_kept():
    r = lo.solve_controller(_req("IQE050N08NM5SC", v_gs_on_V=12.0))
    assert r["settings"]["v_gs_on_V"] == 12.0


@pytest.mark.parametrize("part, tim", [
    ("IMCQ120R004M2H", lo.DEFAULT_TIM_K_W), ("IQE050N08NM5SC", lo.DEFAULT_TIM_K_W),
    ("IGC019S06S1", 1.763),                 # the pad on its 11 mm2 die
    ("FS03MR12A7MA2B", 0.0),                # the coolant wets its own pin fins
    ("2MBI800XNE120-50", 0.0167),           # the card's own R_th(c-s)
])
def test_the_catalogue_row_names_what_a_blank_field_is_solved_at(part, tim):
    """The page shows ``defaults`` in its empty boxes, so they must be the
    numbers the solve reports back when nothing was typed."""
    card = D.get_device(part)
    own = card.row()["defaults"]
    r = lo.solve_controller(dict(
        standalone=True, n_inverters=1, device=part, devices_parallel=1,
        v_dc_V=0.5 * card.v_dss_V, i_phase_rms_A=20.0, f_elec_hz=200.0,
        f_carrier_hz=8_000.0, modulation_index=0.9, power_factor=0.9,
        cooling={"coolant": "water_glycol_50", "flow_lpm": 10.0, "t_in_c": 40.0}))
    s = r["settings"]
    assert own == {k: s[k] for k in ("r_g_ext_ohm", "v_gs_on_V", "v_gs_off_V",
                                     "dead_time_us")} | {
        "r_tim_k_w": r["thermal"]["r_tim_k_w"]}
    assert own["r_tim_k_w"] == pytest.approx(tim)
    assert own["r_g_ext_ohm"] > 0.0


def test_an_igbt_module_does_not_take_the_silicon_carbide_gate_drive():
    d = D.get_device("2MBI800XNE120-50").row()["defaults"]
    assert (d["r_g_ext_ohm"], d["v_gs_on_V"], d["v_gs_off_V"],
            d["dead_time_us"]) == (0.5, 15.0, -15.0, 2.0)
