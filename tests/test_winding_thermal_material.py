import pytest

from motor_ai_sim.routes.thermal import _cu_rho_ratio, _physics_identity, _same_machine
from motor_ai_sim.thermal_duty_cycle import cu_loss_ratio
from motor_ai_sim.propeller_s1 import resistance
from motor_ai_sim.materials import get_conductor, winding_resistivity_stamp


def test_aluminium_thermal_ratio_and_ac_split():
    ratio = (1.0 + 0.0039 * 100.0)
    assert _cu_rho_ratio(120.0, 20.0, "Aluminium_1060") == pytest.approx(ratio)
    assert cu_loss_ratio(120.0, 20.0, 0.25, "Aluminium_1060") == pytest.approx(0.75 * ratio + 0.25 / ratio)


def test_non_copper_map_identity_rejects_legacy_map():
    old = {"cfg_fingerprint": "same", "coil_placement": None, "geo_ov": None, "mat_ov": None}
    new = {**old, "winding_resistivity": "new-card-digest"}
    assert _physics_identity(old) != _physics_identity(new)
    assert not _same_machine(old, new)


def test_s1_resistance_uses_saved_non_copper_card():
    model = {"R_phase_ohm": 1.0, "R_temp_C": 20.0,
             **winding_resistivity_stamp(get_conductor("Aluminium_1060"))}
    assert resistance(model, 120.0) == pytest.approx(1.0 + 0.0039 * 100.0)


def test_s1_resistance_prefers_inline_card_snapshot():
    from motor_ai_sim.materials import ConductorMaterial
    model = {"R_phase_ohm": 1.0, "R_temp_C": 20.0,
             **winding_resistivity_stamp(ConductorMaterial(
                 name="Aluminium_1060", sigma=30e6, thermal_alpha=0.006))}
    assert resistance(model, 120.0) == pytest.approx(1.6)
