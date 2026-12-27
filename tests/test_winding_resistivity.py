"""Synthetic winding material checks; these do not run a motor solve."""

import math
from types import SimpleNamespace

import pytest

from motor_ai_sim.materials import (
    ConductorMaterial, conductor_resistivity_coefficients,
    is_copper_conductor, winding_resistivity, winding_resistivity_stamp,
    winding_conductor_from_summary,
)
from motor_ai_sim.simulation.field_ops import copper_loss_W
from motor_ai_sim.simulation.losses import copper_ac_dims, proximity_loss_series


COPPER = ConductorMaterial(name="copper", sigma=58e6, thermal_alpha=0.00393)
ALUMINIUM = ConductorMaterial(name="Aluminium_1060", sigma=35.7e6, thermal_alpha=0.0039)


@pytest.mark.parametrize("temperature", (20.0, 95.0, 120.0))
def test_copper_legacy_resistivity_is_exact(temperature):
    assert winding_resistivity(COPPER, temperature) == (
        1.724e-8 * (1.0 + 0.00393 * (temperature - 20.0)))
    assert is_copper_conductor(ConductorMaterial(name="copper_OFHC", sigma=58e6))
    assert not is_copper_conductor(ConductorMaterial(
        name="Aluminium", description="copper replacement", sigma=37.7e6))


def test_aluminium_dc_resistance_and_ac_conductivity_follow_card():
    geo = {"num_wires_per_slot": 4, "wire_width": 2.0, "wire_height": 1.0}
    p = SimpleNamespace(num_slots=12, stack_length=0.03)
    copper = copper_loss_W(p, geo, 10.0, 2, coil_temp_c=20.0,
                           end_winding_factor=1.2, conductor_card=COPPER)
    aluminium = copper_loss_W(p, geo, 10.0, 2, coil_temp_c=20.0,
                              end_winding_factor=1.2, conductor_card=ALUMINIUM)
    ratio = (1.0 / ALUMINIUM.sigma) / 1.724e-8
    assert aluminium[0] / copper[0] == pytest.approx(ratio)
    assert aluminium[2] / copper[2] == pytest.approx(ratio)
    assert ratio == pytest.approx(1.62478, rel=1e-5)
    wire_area = 2.0 * 1e-3 * 1.0 * 1e-3
    current_density = 5.0 / wire_area
    volume = 12 * wire_area * 4 * 0.03
    assert copper[0] == 1.724e-8 * current_density * current_density * volume * 1.2
    from motor_ai_sim.simulation.fem_solver_2d import _step_voltage_series
    voltage_cu, _ = _step_voltage_series([0.0, 0.0], [10.0, 10.0], copper[2], [0.1, 0.1])
    voltage_al, _ = _step_voltage_series([0.0, 0.0], [10.0, 10.0], aluminium[2], [0.1, 0.1])
    assert voltage_al.tolist() == pytest.approx([10.0 * aluminium[2]] * 2)
    assert voltage_al[0] / voltage_cu[0] == pytest.approx(ratio)
    rho20, alpha = conductor_resistivity_coefficients(ALUMINIUM)
    sigma, radial, tangential = copper_ac_dims(geo, 95.0, 400.0,
                                                rho20, alpha, 4e-7 * math.pi,
                                                conductor_card=ALUMINIUM)
    assert sigma == pytest.approx(1.0 / winding_resistivity(ALUMINIUM, 95.0))
    assert radial > 0.0 and tangential > 0.0


def test_fixed_field_proximity_loss_uses_card_conductivity():
    import numpy as np
    geo = {"wire_width": 2.0, "wire_height": 1.0}
    mu0 = 4e-7 * math.pi
    rho_cu, alpha_cu = conductor_resistivity_coefficients(COPPER)
    rho_al, alpha_al = conductor_resistivity_coefficients(ALUMINIUM)
    sigma_cu, dr_cu, dt_cu = copper_ac_dims(
        geo, 20.0, 10.0, rho_cu, alpha_cu, mu0)
    sigma_al, dr_al, dt_al = copper_ac_dims(
        geo, 20.0, 10.0, rho_al, alpha_al, mu0,
        conductor_card=ALUMINIUM)
    assert (dr_cu, dt_cu) == (dr_al, dt_al)
    args = ([np.array([1.0]), np.array([2.0])],
            [np.array([0.0]), np.array([0.0])],
            np.array([0]), np.array([[1.0], [0.0]]), np.array([1e-6]))
    ddt = lambda field: np.ones_like(field) * 2.0
    _, loss_cu = proximity_loss_series(*args, sigma_cu, dr_cu, dt_cu,
                                        0.03, 2, ddt)
    _, loss_al = proximity_loss_series(*args, sigma_al, dr_al, dt_al,
                                        0.03, 2, ddt)
    assert loss_cu > 0.0
    assert loss_al / loss_cu == pytest.approx(sigma_al / sigma_cu)


def test_copper_variant_ignores_card_sigma_and_alpha():
    variant = ConductorMaterial(name="copper_OFHC", sigma=50e6,
                                thermal_alpha=0.005)
    for temp in (20.0, 95.0, 120.0):
        assert winding_resistivity(variant, temp) == winding_resistivity(COPPER, temp)
    assert winding_resistivity_stamp(variant) == {}


@pytest.mark.parametrize("sigma", (0.0, -1.0, float("nan"), float("inf")))
def test_invalid_conductivity_is_rejected(sigma):
    with pytest.raises(ValueError, match="positive sigma"):
        conductor_resistivity_coefficients(
            ConductorMaterial(name="Aluminium", sigma=sigma, thermal_alpha=0.00429))


def test_missing_card_fields_are_rejected():
    from motor_ai_sim.materials import _parse_conductor, material_from_dict
    with pytest.raises(ValueError, match="sigma"):
        _parse_conductor("Aluminium_1060", {"thermal_alpha": 0.0039})
    with pytest.raises(ValueError, match="sigma"):
        material_from_dict("conductor", "Aluminium_1060", {"thermal_alpha": 0.0039})
    with pytest.raises(ValueError, match="thermal_alpha"):
        conductor_resistivity_coefficients(
            ConductorMaterial(name="Aluminium_1060", sigma=35.7e6))


def test_only_noncopper_runs_get_a_material_stamp():
    assert winding_resistivity_stamp(COPPER) == {}
    stamp = winding_resistivity_stamp(ALUMINIUM)
    assert stamp["winding_resistivity_model"] == "winding-resistivity-card-v1"
    assert stamp["winding_sigma_s_per_m"] == ALUMINIUM.sigma
    assert stamp["winding_rho20_ohm_m"] == 1.0 / ALUMINIUM.sigma
    assert stamp["winding_alpha_per_k"] == ALUMINIUM.thermal_alpha
    assert len(stamp["winding_resistivity_fingerprint"]) == 16
    changed = ConductorMaterial(name="Aluminium_1060", sigma=35.0e6,
                                thermal_alpha=0.0039)
    assert winding_resistivity_stamp(changed) != stamp
    snapshot = winding_conductor_from_summary(stamp)
    assert snapshot.sigma == ALUMINIUM.sigma
    assert conductor_resistivity_coefficients(snapshot) == (
        stamp["winding_rho20_ohm_m"], stamp["winding_alpha_per_k"])


def test_coupled_record_keeps_saved_noncopper_card_snapshot():
    from motor_ai_sim.routes.coupled import _EM_FACE_KEYS
    stamp = winding_resistivity_stamp(ALUMINIUM)
    compact = {key: stamp[key] for key in _EM_FACE_KEYS if key in stamp}
    assert compact == stamp
    assert winding_resistivity_stamp(COPPER) == {}
