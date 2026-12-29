"""Regression coverage for duty bending summaries across every gear mesh.

The fixtures use invented, small gearboxes and intentionally exercise the
summary contract rather than any saved design data.
"""

import pytest

from motor_ai_sim.gears import Gearbox, GearboxRequest, PlanetaryStageSpec, PairStageSpec, DutyBin, DutySpectrum, GearSpec, analyze_pair
from motor_ai_sim.gears.presets import evaluate_against_preset, get_preset
from motor_ai_sim.gears import StaticStrengthLimits


def gear(z, **kwargs):
    return GearSpec(z=z, m_n_mm=1.0, b_mm=kwargs.pop("b_mm", 10.0),
                    tooth_thickness_allowance_mm=0.03, **kwargs)


def test_present_bending_value_below_limit_fails_even_with_unrated_tooth():
    result = evaluate_against_preset(
        get_preset("standard"), min_S_F_duty=1.2,
        S_F_duty_state="unsupported", S_F_duty_flags=["tooth_root_not_rated:invented.ring"],
    )
    item = next(i for i in result.checks if i.criterion == "S_F_duty")
    assert item.state == "failed"
    assert item.passed is False
    assert item.flags == ["tooth_root_not_rated:invented.ring"]


def test_planetary_duty_summary_uses_rated_tooth_from_ring_mesh():
    stage = PlanetaryStageSpec("invented", gear(40), gear(20), gear(80, is_internal=True),
                               stage_id="invented", planet_ring_f_ma_um=500.0,
                               sun_planet_f_ma_um=0.0)
    result = Gearbox([stage]).evaluate_spectrum(DutySpectrum([DutyBin(2.0, 100.0, 1.0)]))
    ratings = result.bin_evaluations[0].stage_results[0].pair_ratings
    assert ratings["planet_ring"].min_S_F is None
    ring_planet = ratings["planet_ring"].gear1_rating.S_F
    sun_mesh_values = [ratings["sun_planet"].gear1_rating.S_F,
                       ratings["sun_planet"].gear2_rating.S_F]
    assert ring_planet is not None
    assert all(value is not None and ring_planet < value for value in sun_mesh_values)
    item = next(i for i in result.preset_evaluation.checks if i.criterion == "S_F_duty")
    assert item.actual_value == pytest.approx(ring_planet)
    assert item.passed is False
    assert "tooth_root_not_rated:invented.ring" in item.flags


def test_last_bin_last_stage_can_own_minimum():
    stages = [PairStageSpec("first", gear(20), gear(40), stage_id="first"),
              PairStageSpec("second", gear(20, b_mm=3.0), gear(40, b_mm=3.0), stage_id="second")]
    spectrum = DutySpectrum([DutyBin(0.1, 100.0, 1.0), DutyBin(3.0, 100.0, 1.0)])
    result = Gearbox(stages).evaluate_spectrum(spectrum)
    values = [rating.S_F for ev in result.bin_evaluations for sr in ev.stage_results
              for pair in sr.pair_ratings.values()
              for rating in (pair.gear1_rating, pair.gear2_rating)]
    last_stage = result.bin_evaluations[1].stage_results[1].pair_ratings["main_mesh"]
    last_values = (last_stage.gear1_rating.S_F, last_stage.gear2_rating.S_F)
    first_values = [rating.S_F for sr in result.bin_evaluations[0].stage_results
                    for pair in sr.pair_ratings.values()
                    for rating in (pair.gear1_rating, pair.gear2_rating)]
    earlier_values = first_values + [rating.S_F
                    for pair in result.bin_evaluations[1].stage_results[0].pair_ratings.values()
                    for rating in (pair.gear1_rating, pair.gear2_rating)]
    assert min(last_values) < min(earlier_values)
    assert min(last_values) == pytest.approx(min(values))
    check = next(c for c in result.preset_evaluation.checks if c.criterion == "S_F_duty")
    assert check.actual_value == pytest.approx(min(values))
    assert not any(f.startswith("tooth_root_not_rated:") for f in check.flags)


def test_thin_rim_pair_keeps_rated_mate_and_names_missing_tooth():
    stage = PairStageSpec("thin", gear(20), gear(40, rim_thickness_mm=0.3), stage_id="thin")
    result = Gearbox([stage]).evaluate_spectrum(DutySpectrum([DutyBin(1.0, 100.0, 1.0)]))
    pair = result.bin_evaluations[0].stage_results[0].pair_ratings["main_mesh"]
    assert pair.min_S_F is None
    assert pair.gear2_rating.S_F is None
    assert pair.gear1_rating.S_F is not None
    check = next(c for c in result.preset_evaluation.checks if c.criterion == "S_F_duty")
    assert check.actual_value == pytest.approx(pair.gear1_rating.S_F)
    assert "tooth_root_not_rated:thin.gear2" in check.flags
    static = next(c for c in result.preset_evaluation.checks if c.criterion == "S_F_static")
    assert "tooth_root_not_rated:thin.gear2" in static.flags


def test_missing_static_allowable_does_not_name_a_rated_tooth():
    stage = PairStageSpec("pair", gear(20), gear(40), stage_id="pair")
    result = Gearbox([stage]).evaluate_spectrum(DutySpectrum([DutyBin(0.5, 100.0, 1.0)]))
    for criterion in ("S_F_duty", "S_F_static"):
        check = next(c for c in result.preset_evaluation.checks if c.criterion == criterion)
        assert not any(f.startswith("tooth_root_not_rated:") for f in check.flags)


def test_compound_planet_uses_stage_member_roles():
    stage = PlanetaryStageSpec("compound", gear(40), gear(20, rim_thickness_mm=0.3),
                               gear(85, is_internal=True), planet2=gear(25, rim_thickness_mm=0.3),
                               stage_id="compound", n_planets=5)
    result = Gearbox([stage]).evaluate_spectrum(DutySpectrum([DutyBin(0.5, 100.0, 1.0)]))
    check = next(c for c in result.preset_evaluation.checks if c.criterion == "S_F_duty")
    assert [f for f in check.flags if f.startswith("tooth_root_not_rated:")] == [
        "tooth_root_not_rated:compound.planet1",
        "tooth_root_not_rated:compound.planet2",
        "tooth_root_not_rated:compound.ring",
    ]


def test_unrated_tooth_flags_are_unique_and_sorted_across_bins_and_stages():
    stages = [PlanetaryStageSpec("zeta", gear(40), gear(20), gear(80, is_internal=True), stage_id="zeta"),
              PlanetaryStageSpec("alpha", gear(40), gear(20), gear(80, is_internal=True), stage_id="alpha")]
    result = Gearbox(stages).evaluate_spectrum(DutySpectrum([
        DutyBin(0.5, 100.0, 1.0), DutyBin(0.75, 120.0, 1.0)]))
    expected = ["tooth_root_not_rated:alpha.ring", "tooth_root_not_rated:zeta.ring"]
    for criterion in ("S_F_duty", "S_F_static"):
        check = next(c for c in result.preset_evaluation.checks if c.criterion == criterion)
        assert [f for f in check.flags if f.startswith("tooth_root_not_rated:")] == expected


def test_unrated_ring_below_and_above_limit():
    stage = PlanetaryStageSpec("planetary", gear(40), gear(20), gear(80, is_internal=True),
                               stage_id="planetary")
    low = Gearbox([stage]).evaluate_spectrum(DutySpectrum([DutyBin(400.0, 100.0, 1.0)]))
    high = Gearbox([stage]).evaluate_spectrum(DutySpectrum([DutyBin(0.01, 100.0, 1.0)]))
    for result, state in ((low, "failed"), (high, "unsupported")):
        check = next(c for c in result.preset_evaluation.checks if c.criterion == "S_F_duty")
        assert (check.actual_value < check.limit_value) == (state == "failed")
        assert check.state == state
        assert check.passed is False
        assert "tooth_root_not_rated:planetary.ring" in check.flags


@pytest.mark.parametrize("limits", [True, False])
def test_static_row_does_not_borrow_the_duty_gap(limits):
    # Outside the lubricant's temperature range the duty root rating is missing; the static check does not use the lubricant.
    allowable = {f"pair.{name}": StaticStrengthLimits("invented supplied allowable", 150.0, root_MPa=2000.0)
                 for name in ("gear1", "gear2")} if limits else {}
    stage = PairStageSpec("pair", gear(20), gear(40), stage_id="pair")
    result = GearboxRequest([stage], operation="spectrum", temp_C=150.0, lubricant="ISO_VG_220_mineral",
        spectrum=DutySpectrum([DutyBin(0.5, 100.0, 1.0)], static_strength_limits=allowable)).execute().result
    duty, static = (next(c for c in result.preset_evaluation.checks if c.criterion == name)
                    for name in ("S_F_duty", "S_F_static"))
    assert duty.actual_value is None
    assert "tooth_root_not_rated:pair.gear1" in duty.flags
    assert (static.actual_value is not None) == limits
    assert not any(f.startswith("tooth_root_not_rated:") for f in static.flags)


@pytest.mark.parametrize("misaligned_mesh", ["sun_planet", "planet_ring"])
def test_contact_summary_still_uses_both_meshes(misaligned_mesh):
    inputs = {"sun_planet_f_ma_um": 500.0 if misaligned_mesh == "sun_planet" else 0.0,
              "planet_ring_f_ma_um": 500.0 if misaligned_mesh == "planet_ring" else 0.0}
    stage = PlanetaryStageSpec("contact", gear(40), gear(20), gear(80, is_internal=True),
                               stage_id="contact", **inputs)
    result = Gearbox([stage]).evaluate_spectrum(DutySpectrum([DutyBin(1.0, 100.0, 1.0)]))
    mesh_minima = {name: min(pair.gear1_rating.S_H, pair.gear2_rating.S_H)
                   for name, pair in result.bin_evaluations[0].stage_results[0].pair_ratings.items()}
    assert mesh_minima[misaligned_mesh] < mesh_minima[
        "planet_ring" if misaligned_mesh == "sun_planet" else "sun_planet"]
    check = next(c for c in result.preset_evaluation.checks if c.criterion == "S_H_duty")
    assert check.actual_value == pytest.approx(mesh_minima[misaligned_mesh])


@pytest.mark.parametrize("higher_stress_mesh,allowable_multiple,expected_state", [
    ("planet_ring", 3.0, "unsupported"),
    ("sun_planet", 3.0, "unsupported"),
    ("planet_ring", 0.5, "failed"),
])
def test_peak_planet_merges_both_mesh_states_and_keeps_rated_stress(
        higher_stress_mesh, allowable_multiple, expected_state):
    # A valid internal mesh above the ISO transverse-contact-ratio domain
    # leaves its planet root unrated at peak. The sun engagement remains rated.
    candidate = None
    for planet_teeth in (20, 50, 80):
        for ring_addendum in (1.25, 1.5, 1.75, 2.0):
            stage = PlanetaryStageSpec("peak", gear(40),
                gear(planet_teeth, hf_star=ring_addendum + 0.3),
                gear(40 + 2 * planet_teeth, is_internal=True, ha_star=ring_addendum),
                stage_id="peak", n_planets=2,
                planet_ring_f_ma_um=500.0 if higher_stress_mesh == "planet_ring" else 0.0,
                sun_planet_f_ma_um=500.0 if higher_stress_mesh == "sun_planet" else 0.0)
            try:
                sun_geom = analyze_pair(stage.sun, stage.planet)
                ring_geom = analyze_pair(stage.planet, stage.ring)
            except ValueError:
                continue
            if not (sun_geom.state == "valid" and ring_geom.state == "valid"
                    and 1.0 <= sun_geom.epsilon_alpha <= 2.5
                    and ring_geom.epsilon_alpha > 2.5):
                continue
            gearbox = Gearbox([stage])
            speed_in = 100.0 * gearbox.kinematics(1000.0).overall_ratio
            point = gearbox.evaluate_point(input_speed_rpm=speed_in, torque_Nm=1.0,
                                           torque_at="output", K_A=1.0)
            sr = point.stage_results[0]
            sun_stress = sr.pair_ratings["sun_planet"].gear2_rating.sigma_F_MPa
            ring_stress = sr.pair_ratings["planet_ring"].gear1_rating.sigma_F_MPa
            if (sr.kinematics.state != "failed" and
                    (ring_stress > sun_stress) == (higher_stress_mesh == "planet_ring")):
                candidate = (stage, sun_stress)
                break
        if candidate is not None:
            break
    assert candidate is not None, "no valid two-mesh peak merge case was reached"
    stage, sun_stress = candidate
    allowable = sun_stress * allowable_multiple
    spectrum = DutySpectrum([DutyBin(0.5, 100.0, 1.0)], peak_torque_out_Nm=1.0,
        peak_speed_out_rpm=100.0,
        static_strength_limits={"peak.planet": StaticStrengthLimits(
            "invented supplied allowable", 70.0, root_MPa=allowable)})
    result = GearboxRequest([stage], operation="spectrum", spectrum=spectrum).execute().result
    root = next(r for r in result.peak_member_ratings
                if r.target_id == "peak.planet" and r.mechanism == "bending_root")
    assert root.stress_peak_MPa == pytest.approx(sun_stress)
    assert root.static_safety == pytest.approx(allowable / sun_stress)
    assert root.static_state == expected_state
    assert root.static_passed is False
    static = next(c for c in result.preset_evaluation.checks if c.criterion == "S_F_static")
    assert "tooth_root_not_rated:peak.planet" in static.flags
