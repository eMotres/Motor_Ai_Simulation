from motor_ai_sim.report import _r_phase_at
from motor_ai_sim.motor_tests.compare import resistance_compare
from motor_ai_sim.motor_tests.comparison import _resistance
from motor_ai_sim.materials import ConductorMaterial, winding_resistivity_stamp, winding_conductor_from_summary


def test_report_resistance_uses_aluminium_alpha():
    got = _r_phase_at(1.0, 20.0, 120.0, "Aluminium_1060")
    assert got == 1.0 * (1.0 + 0.0039 * 100.0)


def test_copper_report_resistance_keeps_historical_formula():
    got = _r_phase_at(1.0, 20.0, 120.0, "copper")
    assert got == 1.0 * (1.0 + 0.00393 * 100.0)


def test_bench_compare_uses_card_for_winding_only():
    out = resistance_compare([2.0], 120.0, r_phase_ohm=1.0, coil_temp_c=20.0,
                             winding_material="Aluminium_1060")
    assert out["winding_ohm"] == 2.0 * (1.0 + 0.0039 * 100.0)


def test_bench_group_passes_run_material_to_comparison():
    rec = {"resistance": {"temp_c": 120.0, "pairs": [{"pair": "AB", "value_mohm": 2000.0}]}}
    model = {"r_ref": {"duty": "rated", "r_phase_ohm": 1.0, "coil_temp_c": 20.0,
                        "winding_material": "Aluminium_1060"}}
    group = _resistance(rec, model)
    row = next(r for r in group["rows"] if r["key"] == "r_winding")
    assert row["model"] == 2000.0 * (1.0 + 0.0039 * 100.0)


def test_saved_inline_card_overrides_library_temperature_law():
    stamp = winding_resistivity_stamp(
        ConductorMaterial(name="Aluminium_1060", sigma=30e6, thermal_alpha=0.006))
    card = winding_conductor_from_summary(stamp, "Aluminium_1060")
    assert _r_phase_at(1.0, 20.0, 120.0, card) == 1.6
    model = {"r_ref": {"duty": "rated", "r_phase_ohm": 1.0, "coil_temp_c": 20.0, **stamp}}
    rec = {"resistance": {"temp_c": 120.0, "pairs": [{"pair": "AB", "value_mohm": 2000.0}]}}
    group = _resistance(rec, model)
    row = next(r for r in group["rows"] if r["key"] == "r_winding")
    assert row["model"] == 3200.0
