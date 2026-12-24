"""Independent reference checks of the gear module (review of 2026-12-24).

Every expected number is written out from the named rule or from plain statics in the test itself; nothing is read
back from the function under test. Published rule used where the ISO text is not public: ABS Rules, "Gears",
Part 4 Chapter 3 Section 1 Appendix 1 (rating of cylindrical gears, follows ISO 6336).
"""
import cmath
import math
from dataclasses import replace

import pytest

from motor_ai_sim.gears import (
    DutyBin, DutySpectrum, GearSpec, GearboxRequest, PlanetaryStageSpec, analyze_pair, compute_iso6336_load_factors,
    compute_mesh_forces, get_gear_lubricant, get_gear_material, rate_pair_iso6336,
)
from motor_ai_sim.gears import gearbox as gearbox_module


def spur(z, *, m=1.0, b=12.0, **kw):
    kw.setdefault("tooth_thickness_allowance_mm", 0.03)
    return GearSpec(z, m, b, **kw)


def planetary(**kw):
    return PlanetaryStageSpec("stage", spur(40), spur(20), spur(80, is_internal=True), stage_id="stage", **kw)


def life_of(result, target, mechanism):
    return next(r for r in result.gear_miner_lives if r.target_name == target and r.mechanism == mechanism)


# ------------------------------------------------------------------ planet flanks: ISO 6336-6, damage per physical flank

def inject_planet_flank_stress(monkeypatch, table):
    """Replace the planet's flank stress and lubricant factors of each mesh by table(mesh_name, F_t)."""
    real = gearbox_module.rate_pair_iso6336

    def fake(**kw):
        res = real(**kw)
        sigma, product = table(kw["mesh_name"], kw["mesh_forces"].F_t_N)
        planet = "gear2_rating" if kw["mesh_name"] == "sun_planet" else "gear1_rating"
        return replace(res, **{planet: replace(getattr(res, planet), sigma_H_MPa=sigma, Z_L=product, Z_v=1.0, Z_R=1.0)})

    monkeypatch.setattr(gearbox_module, "rate_pair_iso6336", fake)


def flank_life(bins):
    req = GearboxRequest([planetary()], operation="spectrum", spectrum=DutySpectrum(bins), request_id="r")
    return life_of(req.execute().result, "stage.planet", "pitting_flank")


def test_planet_flank_life_is_the_life_of_the_weaker_flank_not_of_the_higher_stress(monkeypatch):
    # Sun side 1500 MPa with a lubricant product 1.1, ring side 1400 MPa with 0.8: the ring side has the higher
    # stress relative to its own limit (1400/0.8 = 1750 against 1500/1.1 = 1364 MPa) and governs.
    inject_planet_flank_stress(monkeypatch, lambda mesh, ft: (1500.0, 1.1) if mesh == "sun_planet" else (1400.0, 0.8))
    steel = get_gear_material(spur(20).material_name)
    life = flank_life([DutyBin(4.0, 100.0, 1.0)])
    # carrier 100 rpm, ring fixed: a planet tooth meets each mate |n_ring - n_carrier| * z_ring / z_planet times a minute
    contacts_per_hour = 60.0 * 100.0 * 80 / 20
    weak, strong = (steel.cycles_for_contact_stress(s, allowable_factor=f) / contacts_per_hour
                    for s, f in ((1400.0, 0.8), (1500.0, 1.1)))
    assert strong > 100.0 * weak
    assert life.predicted_life_hours == pytest.approx(weak, rel=1e-9)


def test_planet_flank_damage_adds_up_on_one_flank_and_a_reversed_torque_swaps_the_flanks(monkeypatch):
    # Two one-hour bins. At the high torque the sun side is the worse one, at the low torque the ring side.
    def table(mesh, ft):
        high = ft > split[0]
        return (1700.0, 1.0) if (mesh == "sun_planet") == high else (1600.0, 1.0)

    split = [0.0]
    real = GearboxRequest([planetary()], input_speed_rpm=300.0, torque_Nm=4.0, torque_at="output").execute().result
    split[0] = 1.5 * real.stage_results[0].mesh_forces["sun_planet"].F_t_N
    inject_planet_flank_stress(monkeypatch, table)
    steel = get_gear_material(spur(20).material_name)
    n = 60.0 * 100.0 * 80 / 20
    d_hi, d_lo = (n / steel.cycles_for_contact_stress(s, allowable_factor=1.0) for s in (1700.0, 1600.0))
    same = flank_life([DutyBin(8.0, 100.0, 1.0), DutyBin(4.0, 100.0, 1.0)])
    assert same.damage_D == pytest.approx(d_hi + d_lo, rel=1e-9)              # one hard and one light bin on each flank
    turned = flank_life([DutyBin(8.0, 100.0, 1.0), DutyBin(-4.0, -100.0, 1.0)])
    assert turned.damage_D == pytest.approx(2.0 * d_hi, rel=1e-9)             # the reversed bin puts its hard mesh on the same flank


# ------------------------------------------------------------------ planet pin and bearing: plain statics in the carrier frame

def planet_load(sun_rpm, torque_out_Nm=4.0, **kw):
    req = GearboxRequest([planetary(**kw)], input_speed_rpm=sun_rpm, torque_Nm=torque_out_Nm, torque_at="output")
    stage = req.execute().result.stage_results[0]
    return stage, next(b for b in stage.bearing_loads if b.role == "planet")


def test_the_orbiting_planet_pulls_on_its_own_pin_and_bearing():
    # 40/20/80, m = 1 mm: orbit radius 30 mm; the planet blank is a solid steel disc of 20 mm x 12 mm.
    density = get_gear_material(spur(20).material_name).density_kg_m3
    mass = density * math.pi / 4.0 * 0.020 ** 2 * 0.012
    for sun_rpm in (9000.0, 18000.0):
        stage, load = planet_load(sun_rpm)
        omega = sun_rpm / 3.0 * math.pi / 30.0                       # ring fixed, ratio 1 + 80/40 = 3
        pull = mass * 0.030 * omega ** 2                              # Newton: 87 N at 3000 rpm of the carrier, four times that at 6000
        sp, pr = stage.mesh_forces["sun_planet"], stage.mesh_forces["planet_ring"]
        outward = sp.F_r_N - pr.F_r_N + pull                          # the sun pushes outward, the ring inward
        assert load.F_r_N == pytest.approx(math.hypot(sp.F_tw_N + pr.F_tw_N, outward), rel=1e-9)
        assert load.applicability_evidence["planet_centrifugal_force_N"] == pytest.approx(pull, rel=1e-9)
    assert load.applicability_evidence["worst_branch_pin_force_N"] == pytest.approx(load.F_r_N, rel=1e-9)   # K_gamma = 1 with three planets


def test_a_standing_carrier_has_no_mass_force():
    stage, load = planet_load(0.0)
    sp, pr = stage.mesh_forces["sun_planet"], stage.mesh_forces["planet_ring"]
    assert load.F_r_N == pytest.approx(math.hypot(sp.F_tw_N + pr.F_tw_N, sp.F_r_N - pr.F_r_N), rel=1e-9)


def seat_loads(ft1, fr1, fa1, r1, s1, ft2, fr2, fa2, r2, s2, spacing, mass_force=0.0):
    """Two bearings at -L/2 and +L/2, moments about each seat. fa1, fa2 are signed along the axis.

    The sun touches the planet at -r1 (radial) and pushes it outward, the ring touches at +r2 and pushes it inward;
    an axial force fa at the radial position rho turns the planet in the radial-axial plane with -rho * fa.
    """
    m_ft = ft1 * s1 + ft2 * s2
    m_fr = fr1 * s1 - fr2 * s2 - (-r1 * fa1 + r2 * fa2)
    ft, fr = ft1 + ft2, fr1 - fr2 + mass_force
    return [math.hypot(ft / 2 + end * m_ft / spacing, fr / 2 + end * m_fr / spacing) for end in (1.0, -1.0)]


def helical_planetary(beta=20.0, hand2=None, b2=16.0):
    """40/20/80 or, with hand2, a stepped planet 40/20 + 20/80 whose second gear has the hand hand2."""
    kw = dict(m=1.0, b=12.0)
    if hand2 is None:
        gears = (spur(40, beta_deg=beta, **kw), spur(20, beta_deg=-beta, **kw), spur(80, beta_deg=-beta, is_internal=True, **kw))
        extra = {}
    else:
        gears = (spur(40, beta_deg=beta, **kw), spur(20, beta_deg=-beta, **kw),
                 spur(80, beta_deg=hand2 * beta, is_internal=True, m=1.0, b=b2))
        extra = dict(planet2=spur(20, beta_deg=hand2 * beta, m=1.0, b=b2))
    return PlanetaryStageSpec("stage", *gears, stage_id="stage", n_bearings_per_planet=2, planet_bearing_spacing_mm=22.0, **extra)


@pytest.mark.parametrize("case", ["simple", "stepped_same_hand", "stepped_opposite_hands"])
def test_two_planet_bearings_carry_the_couple_of_the_helical_thrust_in_the_radial_plane(case):
    spec = helical_planetary(hand2={"simple": None, "stepped_same_hand": -1.0, "stepped_opposite_hands": 1.0}[case])
    result = GearboxRequest([spec], input_speed_rpm=600.0, torque_Nm=10.0, torque_at="output").execute().result
    stage = result.stage_results[0]
    load = next(b for b in stage.bearing_loads if b.role == "planet")
    sp, pr = stage.mesh_forces["sun_planet"], stage.mesh_forces["planet_ring"]
    r1, r2 = stage.pair_geometries["sun_planet"].d_w2_mm / 2, stage.pair_geometries["planet_ring"].d_w1_mm / 2
    assert sp.F_a_N == pytest.approx(sp.F_t_N * math.tan(math.radians(20.0)), rel=1e-9) and sp.F_a_N > 10.0
    # Same hand on the planet: the ring pushes against the sun's thrust. Opposite hands: the same way.
    ring_thrust = pr.F_a_N if case == "stepped_opposite_hands" else -pr.F_a_N
    s1, s2 = (0.0, 0.0) if case == "simple" else (-8.0, 6.0)        # 12 mm and 16 mm gears face to face, centred
    mass_force = load.applicability_evidence.get("planet_centrifugal_force_N", 0.0)
    both_senses = [seat_loads(sp.F_tw_N, sp.F_r_N, sense * sp.F_a_N, r1, s1, pr.F_tw_N, pr.F_r_N, sense * ring_thrust, r2, s2,
                              22.0, mass_force) for sense in (1.0, -1.0)]
    assert load.F_r_worst_branch_N == pytest.approx(max(max(seats) for seats in both_senses), rel=1e-9)
    assert load.F_r_N == pytest.approx(sum(sum(seats) for seats in both_senses) / 4, rel=1e-9)
    assert load.F_a_N == pytest.approx(abs(sp.F_a_N + ring_thrust), rel=1e-9, abs=1e-9)
    carrier = next(b for b in stage.bearing_loads if b.role == "output")
    assert carrier.F_a_N == pytest.approx(3 * abs(sp.F_a_N + ring_thrust), rel=1e-9, abs=1e-9)


# ------------------------------------------------------------------ helical pair: the axial force acts at the pitch circle

def beam(ft, fr, couple, a, span):
    """Two supports at 0 and span, tooth force at a, couple in the radial plane: (R_A, R_B, largest bending moment N mm)."""
    ra = (ft * (span - a) / span, (fr * (span - a) + couple) / span)          # moments about B
    rb = (ft * a / span, (fr * a - couple) / span)                            # moments about A
    ends = [0.0, a, span] if 0.0 <= a <= span else sorted((0.0, a, span))
    bending = 0.0
    for left, right in zip(ends, ends[1:]):
        for x in (left + 1e-9, right - 1e-9):
            m = [0.0, 0.0]
            for i, (r_a, force, r_b) in enumerate(((ra[0], ft, rb[0]), (ra[1], fr, rb[1]))):
                m[i] = (r_a * x if x > 0.0 else 0.0) + (r_b * (x - span) if x > span else 0.0) - (force * (x - a) if x > a else 0.0)
            if x > a:
                m[1] -= couple
            bending = max(bending, math.hypot(*m))
    return math.hypot(*ra), math.hypot(*rb), bending


@pytest.mark.parametrize("offset", [10.0, 20.0, 48.0])                        # off centre, in the middle, overhung
def test_helical_pair_bearings_and_shaft_carry_the_couple_of_the_axial_force(offset):
    from motor_ai_sim.gears import GearBearingSpec, PairStageSpec, ShaftSectionSpec
    card = GearBearingSpec("ball 15x32x9", d_mm=15.0, D_mm=32.0, B_mm=9.0, C_kn=5.85, C0_kn=2.85, Cu_kn=0.12)
    kw = dict(m=2.0, b=16.0)
    stage = PairStageSpec("pair", spur(20, beta_deg=25.0, **kw), spur(40, beta_deg=-25.0, **kw), stage_id="pair",
                          bearing_1a=card, bearing_1b=card, bearing_2a=card, bearing_2b=card,
                          shaft1_span_mm=40.0, shaft1_offset_mm=offset, shaft2_span_mm=40.0, shaft2_offset_mm=20.0,
                          shaft1_section=ShaftSectionSpec("shaft1", 15.0))
    req = GearboxRequest([stage], operation="spectrum", spectrum=DutySpectrum([DutyBin(40.0, 300.0, 100.0)]), request_id="r")
    result = req.execute().result
    point = result.bin_evaluations[0].stage_results[0]
    mesh, geom = point.mesh_forces["main_mesh"], point.pair_geometries["main_mesh"]
    loads = {b.role: b.F_r_N for b in point.bearing_loads}
    for shaft, d_w, a in (("input", geom.d_w1_mm, offset), ("output", geom.d_w2_mm, 20.0)):
        senses = [beam(mesh.F_tw_N, mesh.F_r_N, sign * mesh.F_a_N * d_w / 2, a, 40.0) for sign in (1.0, -1.0)]
        assert loads[shaft + "_A"] == pytest.approx(max(s[0] for s in senses), rel=1e-6)
        assert loads[shaft + "_B"] == pytest.approx(max(s[1] for s in senses), rel=1e-6)
        if shaft == "input":
            record = next(p for p in result.parts_summary.parts if p.part_name == "shaft1")
            assert record.stress_summary["sigma_ba_MPa"] == pytest.approx(
                max(s[2] for s in senses) / (math.pi * 15.0 ** 3 / 32.0), rel=1e-6)


# ------------------------------------------------------------------ alternating bending: only a tooth with two mates

def test_only_a_simple_planet_has_the_alternating_bending_factor():
    # The same 20-tooth planet twice: once between sun and ring, once as a stepped planet of two equal gears.
    # Same forces, same tooth; the stepped one is bent to one side only, so its root is stronger by 1 / 0.7
    # (ABS Gears 4-3-1 App. 1: 0.7 for idler gears, 1.0 for teeth loaded on one flank).
    def root_safety(stage):
        req = GearboxRequest([stage], input_speed_rpm=600.0, torque_Nm=10.0, torque_at="output")
        r = req.execute().result.stage_results[0].pair_ratings
        return r["sun_planet"].gear2_rating.S_F, r["planet_ring"].gear1_rating.S_F, r["sun_planet"].gear1_rating.S_F

    simple = root_safety(planetary())
    stepped = root_safety(planetary(planet2=spur(20)))
    assert stepped[0] / simple[0] == pytest.approx(1.0 / 0.7, rel=1e-3)
    assert stepped[1] / simple[1] == pytest.approx(1.0 / 0.7, rel=1e-3)
    assert stepped[2] / simple[2] == pytest.approx(1.0, rel=1e-3)             # the sun is the same in both


# ------------------------------------------------------------------ a duty that turns the torque round

@pytest.mark.parametrize("bins, reverses", [
    ([DutyBin(4.0, 100.0, 1.0), DutyBin(3.0, 100.0, 1.0)], False),
    ([DutyBin(4.0, 100.0, 1.0), DutyBin(-4.0, -100.0, 1.0)], True),           # driving in both directions of rotation
    ([DutyBin(4.0, 100.0, 1.0), DutyBin(-3.0, 100.0, 1.0)], True),            # driving and braking
    ([DutyBin(4.0, 100.0, 1.0), DutyBin(-3.0, 100.0, 0.0)], False),           # no time in the second bin
])
def test_a_reversing_duty_gives_no_root_life_where_alternating_bending_is_not_rated(bins, reverses):
    from motor_ai_sim.gears import PairStageSpec
    stages = {
        "pair": (PairStageSpec("stage", spur(20), spur(40), stage_id="stage"), ("gear1", "gear2"), ()),
        "simple": (planetary(), ("sun",), ("planet",)),
        "stepped": (planetary(planet2=spur(20)), ("sun", "planet1", "planet2"), ()),
    }
    for stage, bent_to_one_side, bent_to_both_sides in stages.values():
        result = GearboxRequest([stage], operation="spectrum", spectrum=DutySpectrum(bins), request_id="r").execute().result
        for role in bent_to_one_side:
            life = life_of(result, f"stage.{role}", "bending_root")
            assert ("root_life_does_not_cover_the_torque_reversal" in life.flags) == reverses
            assert ("torque_reversal_history" in life.missing_inputs) == reverses
            assert (life.state == "unsupported") == reverses and life.damage_D is not None
            assert not reverses or life.predicted_life_hours is None
        for role in bent_to_both_sides:
            life = life_of(result, f"stage.{role}", "bending_root")
            assert life.state == "estimated" and "torque_reversal_history" not in life.missing_inputs
        if reverses:
            assert result.min_gear_life_h is None and not result.preset_evaluation.all_passed


# ------------------------------------------------------------------ load factors: ISO 6336-1 with ISO 1328-1

def load_factors(gear1, gear2, *, torque=5.0, rpm=0.0, n_paths=1, **kw):
    pair = analyze_pair(gear1, gear2)
    forces = compute_mesh_forces(mesh_name="mesh", pair_geom=pair, total_torque_gear1_Nm=torque,
                                 gear1_rel_speed_rpm=rpm, n_parallel_paths=n_paths)
    return compute_iso6336_load_factors(pair_geom=pair, mesh_forces=forces, gear1_spec=gear1, gear2_spec=gear2,
                                        n1_rel_rpm=rpm, **kw), pair, forces


def test_pitch_deviation_is_the_published_iso_1328_1_example():
    # Published worked example of ISO 1328-1:2013 (class 5, m_n 3 mm, z 30, b 30 mm): f_pT 6.29 um.
    # https://www.appliedmechcalc.com/iso-1328-calculator.html
    gear = spur(30, m=3.0, b=30.0, accuracy_grade=5)
    lf, _, _ = load_factors(gear, gear)
    assert lf.f_pt_um == pytest.approx(6.29, abs=0.005)
    assert lf.f_pb_um == pytest.approx(6.29 * math.cos(math.radians(20.0)), abs=0.005)
    coarse, _, _ = load_factors(gear, replace(gear, accuracy_grade=8))            # the coarser gear counts, sqrt(2) per class
    assert coarse.f_pt_um == pytest.approx(6.29 * math.sqrt(2.0) ** 3, abs=0.015)


def test_pitch_deviation_belongs_to_the_larger_gear_and_the_base_pitch_to_the_transverse_plane():
    helical = lambda z, hand: spur(z, m=2.0, b=20.0, beta_deg=25.0, hand=hand, accuracy_grade=7)
    lf, pair, _ = load_factors(helical(20, "right"), helical(200, "left"))
    d2 = 2.0 * 200 / math.cos(math.radians(25.0))
    f_pt = (0.001 * d2 + 0.4 * 2.0 + 5.0) * 2.0
    alpha_t = math.atan(math.tan(math.radians(20.0)) / math.cos(math.radians(25.0)))
    assert lf.f_pt_um == pytest.approx(f_pt, rel=1e-9)
    assert lf.f_pb_um == pytest.approx(f_pt * math.cos(alpha_t), rel=1e-9)


@pytest.mark.parametrize("change", [dict(accuracy_grade=12), dict(b_mm=3.0), dict(z=12, m_n_mm=0.4)])
def test_a_gear_outside_the_tolerance_standard_is_said(change):
    name = "gear_outside_the_range_of_iso1328_1_tolerances"
    inside, _, _ = load_factors(spur(20), spur(40))
    outside, _, _ = load_factors(replace(spur(20), **change), replace(spur(40), m_n_mm=change.get("m_n_mm", 1.0)))
    assert name not in inside.flags and name in outside.flags


HARD, SOFT = "18CrNiMo7-6_case_carburised_MQ", "42CrMo4_through_hardened_MQ"


@pytest.mark.parametrize("steel1, steel2, f_ma, rpm, y_beta", [
    (HARD, HARD, 20.0, 100.0, 0.15 * 20.0),
    (HARD, HARD, 100.0, 100.0, 6.0),
    (SOFT, SOFT, 20.0, 100.0, 320.0 / 730.0 * 20.0),
    (HARD, SOFT, 20.0, 100.0, 0.5 * (0.15 * 20.0 + 320.0 / 730.0 * 20.0)),
    (SOFT, SOFT, 100.0, 3000.0, 25600.0 / 730.0),                                       # 7.9 m/s
    (SOFT, SOFT, 100.0, 6000.0, 12800.0 / 730.0),                                       # 15.7 m/s
])
def test_the_running_in_of_a_misaligned_flank_depends_on_the_steel(steel1, steel2, f_ma, rpm, y_beta):
    # ABS Rules 4-3-1 Appendix 1 (follows ISO 6336-1): y_beta = 0.15 F_betax up to 6 um for hardened flanks,
    # 320 / sigma_Hlim F_betax for through-hardened steel with a limit above 5 m/s; the mean of both gears.
    lf, _, forces = load_factors(spur(25, m=2.0, material_name=steel1), spur(50, m=2.0, material_name=steel2),
                                 torque=20.0, rpm=rpm, f_ma_um=f_ma, f_sh_um=0.0)
    ratio = (f_ma - y_beta) * lf.c_gamma_beta_N_mm_um / (2.0 * lf.K_v * forces.F_t_N / 12.0)
    assert lf.K_Hbeta == pytest.approx(2.0 * math.sqrt(ratio) if ratio > 1.0 else 1.0 + ratio, rel=1e-9)


@pytest.mark.parametrize("steel, y_alpha", [(HARD, 0.075 * 20.0), (SOFT, 160.0 / 730.0 * 20.0)])
def test_the_running_in_of_the_pitch_deviation_depends_on_the_steel(steel, y_alpha):
    # Same rule, y_alpha = 0.075 f_pb up to 3 um for hardened flanks, 160 / sigma_Hlim f_pb for through-hardened steel.
    lf, pair, forces = load_factors(spur(25, m=2.0, material_name=steel), spur(50, m=2.0, material_name=steel),
                                    torque=60.0, f_ma_um=0.0, f_sh_um=0.0, f_pb_um=20.0)
    k = 0.5 * pair.epsilon_gamma * (0.9 + 0.4 * lf.c_gamma_alpha_N_mm_um * (20.0 - y_alpha) / (forces.F_t_N / 12.0))
    assert 1.0 < k < pair.epsilon_gamma / (0.25 * pair.epsilon_alpha + 0.75)
    assert lf.K_v == 1.0 and lf.K_Falpha == pytest.approx(k, rel=1e-9)


def k_v_terms(lf, w, *, grade, relief=None, m=1.0):
    """B_p, B_f and B_k of a case-hardened spur pair (ABS Rules 4-3-1 Appendix 1, follows ISO 6336-1 Method B)."""
    form = (0.55 * m + 5.0) * math.sqrt(2.0) ** (grade - 5)                             # ISO 1328-1:2013 profile form
    effective = lambda f: f - min(0.075 * f, 3.0)
    if relief is None:
        relief = (1500.0 / 97.0 - 18.45) ** 2 / 18.0 + 1.5                              # tip relief by running in
    c = lf.c_prime_N_mm_um / w
    return c * effective(lf.f_pb_um), c * effective(form), abs(1.0 - c * relief) if grade <= 6 else 1.0


@pytest.mark.parametrize("ratio, cv", [
    (0.3, lambda p, f, k, e: 1.0 + 0.3 * (0.32 * p + 0.34 * f + 0.23 * k)),
    (1.0, lambda p, f, k, e: 1.0 + 0.32 * p + 0.34 * f + 0.90 * k),
    (1.8, lambda p, f, k, e: 0.47 * p + 0.47 * f + 0.875 + 0.125 * math.sin(math.pi * (e - 2.0))),
])
@pytest.mark.parametrize("grade, reliefs, effective_relief", [
    (6, {}, None),
    (8, {}, None),
    (6, dict(tip1=6.0, tip2=6.0), 6.0),
    (6, dict(tip1=20.0), (1500.0 / 97.0 - 18.45) ** 2 / 18.0 + 1.5),                    # the relief of one tip does not help
    (6, dict(tip1=10.0, root1=5.0, tip2=4.0, root2=3.0), 9.0),                          # min(10 + 3, 4 + 5)
])
def test_dynamic_factor_of_method_b(ratio, cv, grade, reliefs, effective_relief):
    gears = [spur(z, b=12.0, accuracy_grade=grade, tip_relief_um=reliefs.get(f"tip{i}", 0.0),
                  root_relief_um=reliefs.get(f"root{i}", 0.0)) for i, z in ((1, 25), (2, 50))]
    slow, _, _ = load_factors(*gears, torque=30.0, rpm=1.0)
    lf, pair, forces = load_factors(*gears, torque=30.0, rpm=ratio * slow.applicability_evidence["n_E1_rpm"])
    assert 1.5 < pair.epsilon_gamma < 2.0 and forces.F_t_N / 12.0 > 100.0
    terms = k_v_terms(lf, forces.F_t_N / 12.0, grade=grade, relief=effective_relief)
    assert lf.K_v == pytest.approx(max(cv(*terms, pair.epsilon_gamma), 1.0), rel=1e-9)


def test_dynamic_factor_is_at_most_two_outside_the_resonance_range():
    # ISO 6336-1:2019, see H. Dinner, Gear Technology, June 2021, p. 56.
    gears = [spur(25, accuracy_grade=11), spur(50, accuracy_grade=11)]
    n_e1 = load_factors(*gears, torque=6.0, rpm=1.0)[0].applicability_evidence["n_E1_rpm"]
    factors = [load_factors(*gears, torque=6.0, rpm=n * n_e1)[0] for n in (0.55, 1.0, 1.15, 1.151, 1.5, 3.0, 0.01)]
    k_v = [lf.K_v for lf in factors]
    assert k_v[0] == k_v[4] == k_v[5] == 2.0
    assert k_v[1] == k_v[2] > 2.0 and k_v[3] == pytest.approx(k_v[2], rel=0.01)          # no step at the end of the range
    capped = ["dynamic_factor_capped_at_2_outside_the_resonance_range" in lf.flags for lf in factors]
    assert capped == [True, False, False, True, True, True, False]                       # the cap is always said


@pytest.mark.parametrize("planets", [1, 3, 4])
def test_resonance_speed_of_a_sun_is_that_of_the_sun_against_all_its_planets(planets):
    # Equations of motion on the line of action, planets in phase: m_s x_s'' = -p k (x_s - x_p), m_p x_p'' = -k (x_p - x_s).
    lf, pair, _ = load_factors(spur(20), spur(30), torque=6.0 * planets, n_paths=planets)
    w = lf.applicability_evidence["n_E1_rpm"] * math.pi / 30.0 * 20                       # tooth mesh frequency [rad/s]
    mass = lambda d: math.pi / 32.0 * 7850.0 * (d * 1e-3) ** 4 * 1e-3 / (0.5e-3 * d * math.cos(math.radians(20.0))) ** 2
    m_s, m_p, k = mass(20.0), mass(30.0), lf.c_gamma_alpha_N_mm_um * 1e6
    x_s, x_p = 1.0, -m_s / (planets * m_p)                                              # no net momentum
    assert m_s * w ** 2 * x_s == pytest.approx(planets * k * (x_s - x_p), rel=1e-9)
    assert m_p * w ** 2 * x_p == pytest.approx(k * (x_p - x_s), rel=1e-9)


@pytest.mark.parametrize("z_sun, planets", [(20, 3), (21, 3), (22, 4), (20, 4)])
def test_the_result_says_whether_the_planets_excite_the_sun_together(z_sun, planets):
    # Phase of planet i on the sun: 2 pi z_sun i / p. The first harmonics add up only if p divides z_sun.
    force = abs(sum(cmath.exp(2j * math.pi * z_sun * i / planets) for i in range(planets))) / planets
    note = load_factors(spur(z_sun), spur(30), torque=6.0 * planets, n_paths=planets)[0].applicability_evidence["K_v_planets"]
    assert note.startswith("All planets mesh in phase" if force > 0.5 else "The planets mesh one after the other")
    assert "K_v_planets" not in load_factors(spur(z_sun), spur(30))[0].applicability_evidence


@pytest.mark.parametrize("torque, hf1, alpha", [(30.0, 1.25, 20.0), (7.5, 1.25, 20.0), (0.75, 1.25, 20.0), (30.0, 1.5, 20.0),
                                                (30.0, 1.25, 17.5)])
def test_mesh_stiffness_has_the_basic_rack_and_the_low_load_factor(torque, hf1, alpha):
    # ABS Rules 4-3-1 Appendix 1: rack factor [1 + 0.5 (1.2 - h_fP/m)] [1 - 0.02 (20 - alpha)], mean of both gears;
    # c' ((F_t K_A / b) / 100)^0.25 below 100 N/mm: https://www.mitcalc.com/doc/gear1/help/en/gear_theory.htm
    lf, pair, forces = load_factors(spur(25, hf_star=hf1, alpha_n_deg=alpha), spur(50, alpha_n_deg=alpha), torque=torque)
    load = 2000.0 * torque / 25.0 / 12.0
    assert forces.F_t_N / 12.0 == pytest.approx(load)
    rack = 0.5 * sum(1.0 + 0.5 * (1.2 - hf) for hf in (hf1, 1.25)) * (1.0 - 0.02 * (20.0 - alpha))
    c = 0.8 * rack * min(load / 100.0, 1.0) ** 0.25 / (0.04723 + 0.15551 / 25.0 + 0.25791 / 50.0)
    assert lf.c_prime_N_mm_um == pytest.approx(c, rel=1e-9)
    assert lf.c_gamma_alpha_N_mm_um == pytest.approx(c * (0.75 * pair.epsilon_alpha + 0.25), rel=1e-9)
    assert lf.c_gamma_beta_N_mm_um == pytest.approx(0.85 * lf.c_gamma_alpha_N_mm_um, rel=1e-9)


def test_mesh_stiffness_does_not_depend_on_which_gear_is_named_first():
    (a, _, _), (b, _, _) = (load_factors(spur(25, x=0.3), spur(50), torque=30.0),
                            load_factors(spur(50), spur(25, x=0.3), torque=60.0))
    assert a.c_prime_N_mm_um == pytest.approx(b.c_prime_N_mm_um, rel=1e-12)


def test_misalignment_without_adjustment_is_the_helix_tolerance():
    # ABS Rules 4-3-1 Appendix 1 (follows ISO 6336-1): f_ma = 1.0 F_beta without adjustment, crowning or end relief.
    # F_beta of the published ISO 1328-1:2013 example (class 5, m_n 3 mm, z 30, b 30 mm): 9.57 um.
    gear = spur(30, m=3.0, b=30.0, accuracy_grade=5)
    lf, _, _ = load_factors(gear, gear, torque=100.0)
    assert lf.f_ma_um == pytest.approx(9.57, abs=0.005) and lf.f_ma_source == "estimated"


def pinion_deflection_um(b, d, load, meshes, slices=2000):
    """Flank deviation of a solid steel pinion by twist (torque of all meshes, taken off evenly along b, driven at one end)."""
    shear_modulus, polar = 206000.0 / (2.0 * 1.3), math.pi * d ** 4 / 32.0
    dx, angle = b / slices, 0.0
    for i in range(slices):
        angle += meshes * load * (b - (i + 0.5) * dx) * d / 2.0 / (shear_modulus * polar) * dx
    return 1000.0 * angle * d / 2.0


@pytest.mark.parametrize("planets", [3, 4])
def test_shaft_deflection_of_a_sun_is_its_twist_by_all_planets(planets):
    # The constant 0.023 um mm/N of ISO 6336-1 holds for (b/d)^2 of a pinion with one mesh: 0.7 twist + 0.3 bending.
    b, d = 14.0, 12.0
    lf, _, forces = load_factors(spur(12, x=0.4, b=b), spur(24, b=b), torque=4.0 * planets, n_paths=planets)
    load = forces.k_gamma * forces.F_t_N / b
    assert lf.f_sh_um == pytest.approx(0.7 * planets * 0.023 * (b / d) ** 2 * load, rel=1e-9)
    assert lf.f_sh_um == pytest.approx(pinion_deflection_um(b, d, load, planets), rel=0.01)


@pytest.mark.parametrize("z1, z2, b", [(20, 60, 20.0), (60, 20, 20.0), (40, 80, 10.0)])
def test_shaft_deflection_of_a_pair_is_that_of_the_smaller_gear(z1, z2, b):
    # ABS Rules 4-3-1 Appendix 1: f_sh0 = 0.023 (b/d1)^2, at least 0.005 um mm/N; f_sh = f_sh0 F_t K_A K_gamma K_v / b.
    lf, _, forces = load_factors(spur(z1, b=b), spur(z2, b=b), torque=0.5 * z1, rpm=1500.0)
    constant = max(0.023 * (b / min(z1, z2)) ** 2, 0.005)
    assert lf.K_v > 1.0 and lf.f_sh_um == pytest.approx(constant * forces.F_t_N / b * lf.K_v, rel=1e-9)


def test_flank_safety_hardly_grows_with_the_width_while_the_contact_covers_only_a_part():
    # K_Hbeta = 2 sqrt(F_betay c_gb / (2 F_m/b)) with c_gb ~ (F_m/b)^(1/4) below 100 N/mm. With the misalignment kept,
    # sigma_H^2 ~ (F/b) K_Hbeta ~ b^(-1 + 1/2 - 1/8): twice the width gives 2^(5/16) = 1.24 times the flank safety.
    def rating(b):
        gears = [spur(z, m=0.6, b=b, is_internal=z == 100, accuracy_grade=4) for z in (20, 40, 100)]      # K_Halpha = 1
        stage = PlanetaryStageSpec("stage", *gears, stage_id="stage", sun_planet_f_ma_um=10.0, sun_planet_f_sh_um=0.0)
        request = GearboxRequest([stage], input_speed_rpm=1.0, torque_Nm=40.0, torque_at="output")
        return request.execute().result.stage_results[0].pair_ratings["sun_planet"]
    narrow, wide = rating(8.0), rating(16.0)
    flag = "contact_over_part_of_the_face_width"
    assert flag in narrow.load_factors.flags and flag in wide.load_factors.flags
    assert narrow.load_factors.K_Halpha == wide.load_factors.K_Halpha == 1.0
    assert wide.gear1_rating.S_H / narrow.gear1_rating.S_H == pytest.approx(2.0 ** (5.0 / 16.0), rel=0.01)


# ------------------------------------------------------------------ tooth root: ISO 6336-3:2019

def hobbed_root(z_n, x, r_e, *, hf=1.25, rho=0.38, alpha=20.0, notch=False):
    """(Y_F, Y_S) of a hobbed spur tooth of module 1 loaded at radius r_e, from the geometry of the cut itself.
    With notch=True the notch parameter q_s, root chord over twice the fillet radius.

    The centre C of the hob tip radius runs at depth d under the rolling line, e beside the middle of the space. The
    fillet point lies on the line from the pitch point P through C. P is turned by psi from the middle of the tooth
    until the tangent of the fillet makes 30 degrees with the middle line.
    """
    a, r, normal = math.radians(alpha), z_n / 2.0, math.radians(60.0)
    d, e = hf - rho - x, math.pi / 4.0 - hf * math.tan(a) - (1.0 - math.sin(a)) * rho / math.cos(a)
    lo, hi = 0.0, normal
    for _ in range(60):
        psi = 0.5 * (lo + hi)
        lo, hi = (psi, hi) if e - r * (math.pi / z_n - psi) < d * math.tan(normal - psi) else (lo, psi)
    reach = d / math.cos(normal - psi) + rho                                            # from P to the fillet point
    chord, height = 2.0 * (r * math.sin(psi) - reach * math.sin(normal)), r * math.cos(psi) - reach * math.cos(normal)
    radius = rho + 2.0 * d ** 2 / (math.cos(normal - psi) * (z_n * math.cos(normal - psi) ** 2 + 2.0 * d))
    if notch:
        return chord / (2.0 * radius)
    a_e = math.acos(r * math.cos(a) / r_e)
    load_angle = a_e - ((math.pi / 2.0 + 2.0 * x * math.tan(a)) / z_n + math.tan(a) - a - math.tan(a_e) + a_e)
    arm = r * math.cos(a) / math.cos(load_angle) - height
    y_f = 6.0 * arm * math.cos(load_angle) / (chord ** 2 * math.cos(a))
    y_s = (1.2 + 0.13 * chord / arm) * (chord / (2.0 * radius)) ** (1.0 / (1.21 + 2.3 * arm / chord))
    return y_f, y_s


def virtual_tooth(gear, dim, pair):
    """Tooth number of the virtual spur gear, its contact ratio and the outer radius of single contact in modules."""
    cos2 = 1.0 - (math.sin(math.radians(gear.beta_deg)) * math.cos(math.radians(20.0))) ** 2                # cos^2 beta_b
    z_n, eps_n = gear.z / cos2 / math.cos(math.radians(gear.beta_deg)), pair.epsilon_alpha / cos2
    r_b = 0.5 * z_n * math.cos(math.radians(20.0))
    r_a = 0.5 * z_n + (dim.d_a_mm - dim.d_mm) / (2.0 * gear.m_n_mm)
    t = math.sqrt(r_a ** 2 - r_b ** 2) - (eps_n - 1.0) * math.pi * math.cos(math.radians(20.0))
    return z_n, eps_n, math.hypot(r_b, t)


def rated(gear1, gear2, *, torque=5.0, rpm=100.0, n_paths=1, **kw):
    pair = analyze_pair(gear1, gear2)
    forces = compute_mesh_forces(mesh_name="mesh", pair_geom=pair, total_torque_gear1_Nm=torque,
                                 gear1_rel_speed_rpm=rpm, n_parallel_paths=n_paths)
    kw.setdefault("lubricant", get_gear_lubricant("ISO_VG_220_mineral"))
    return rate_pair_iso6336(mesh_name="mesh", pair_geom=pair, gear1_spec=gear1, gear2_spec=gear2, mesh_forces=forces,
                             n1_rel_rpm=rpm, **kw), pair, forces


@pytest.mark.parametrize("beta, b, f_eps, y_beta", [
    (0.0, 14.0, lambda eb, en: 1.0, lambda eb: 1.0),
    (25.0, 6.0, lambda eb, en: math.sqrt(1.0 - eb + eb / en), lambda eb: (1.0 - eb * 25.0 / 120.0) / math.cos(math.radians(25.0)) ** 3),
    (25.0, 14.0, lambda eb, en: en ** -0.5, lambda eb: (1.0 - 25.0 / 120.0) / math.cos(math.radians(25.0)) ** 3),
])
def test_helical_root_is_loaded_at_the_outer_point_of_single_contact(beta, b, f_eps, y_beta):
    # Load point, f_epsilon and Y_beta of the 2019 edition: H. Dinner, Gear Technology, June 2021, pp. 58-60.
    gears = [GearSpec(z, 1.5, b, beta_deg=beta, x=x, tooth_thickness_allowance_mm=0.0) for z, x in ((16, 0.3215), (43, -0.2709))]
    res, pair, _ = rated(*gears, torque=13.4, allow_zero_backlash=True)
    assert (pair.epsilon_beta == 0.0) if beta == 0.0 else (pair.epsilon_beta < 1.0) == (b == 6.0)
    for gear, dim, member in zip(gears, (pair.gear1, pair.gear2), (res.gear1_rating, res.gear2_rating)):
        z_n, eps_n, r_e = virtual_tooth(gear, dim, pair)
        y_f, y_s = hobbed_root(z_n, gear.x, r_e)
        assert member.Y_F == pytest.approx(y_f * f_eps(pair.epsilon_beta, eps_n), rel=1e-6)
        assert member.Y_S == pytest.approx(y_s, rel=1e-6)
        assert member.Y_beta == pytest.approx(y_beta(pair.epsilon_beta), rel=1e-9)


@pytest.mark.parametrize("eps_beta, eps_alpha_n, share", [
    (0.0, 1.5, 1.0), (0.0, 2.1, 0.7), (0.1, 1.5, 0.9832), (0.5, 1.5, 0.9129), (0.9, 1.9, 0.7574), (0.5, 2.1, 0.6986),
    (1.0, 1.6, 0.7906), (1.5, 2.2, 0.6742),
])
def test_load_distribution_factor_is_the_published_table(eps_beta, eps_alpha_n, share):
    # Table of f_epsilon: H. Dinner, KISSsoft, "ISO 6336:2019, changes in root rating", 2020, p. 13.
    from motor_ai_sim.gears.rating_iso6336 import _load_distribution_factor
    assert _load_distribution_factor(eps_beta, eps_alpha_n) == pytest.approx(share, abs=6e-5)


@pytest.mark.parametrize("b, relief, f_zca", [
    (14.0, (0.0, 0.0), 1.2), (14.0, (4.0, 4.0), 1.07), (14.0, (4.0, 0.0), 1.2), (6.0, (0.0, 0.0), 1.2),
])
def test_helical_flank_without_modification_has_the_contact_factor_of_the_2019_edition(b, relief, f_zca):
    # f_ZCa 1.2 / 1.07 and its line over epsilon_beta: H. Dinner, Gear Technology, June 2021, table 5 and figure 2.
    gears = [GearSpec(z, 1.5, b, beta_deg=25.0, x=x, tooth_thickness_allowance_mm=0.03, tip_relief_um=ca)
             for z, x, ca in ((16, 0.3215, relief[0]), (43, -0.2709, relief[1]))]
    res, pair, _ = rated(*gears)
    # Spur value: curvature at the pitch point against the inner points of single contact B (pinion) and D (wheel).
    a_t = math.atan(math.tan(math.radians(20.0)) / math.cos(math.radians(25.0)))
    r_b1, r_b2 = (0.5 * z * 1.5 / math.cos(math.radians(25.0)) * math.cos(a_t) for z in (16, 43))
    a_wt, pitch = math.acos((r_b1 + r_b2) / pair.a_w_mm), 2.0 * math.pi * r_b1 / 16
    line = pair.a_w_mm * math.sin(a_wt)
    curvature = lambda rho1: rho1 * (line - rho1)
    at_b = math.sqrt((0.5 * pair.gear1.d_a_mm) ** 2 - r_b1 ** 2) - pitch
    at_d = line - math.sqrt((0.5 * pair.gear2.d_a_mm) ** 2 - r_b2 ** 2) + pitch
    overlap = min(b * math.sin(math.radians(25.0)) / (1.5 * math.pi), 1.0)
    for member, inner in ((res.gear1_rating, at_b), (res.gear2_rating, at_d)):
        spur_value = math.sqrt(curvature(r_b1 * math.tan(a_wt)) / curvature(inner))
        assert member.Z_B_or_D == pytest.approx(max(1.0, (1.0 - overlap) * spur_value + overlap * math.sqrt(f_zca)), rel=1e-6)


# Published worked example: KISSsoft tutorial 8 "Verifying a cylindrical gear pair" (03/2017), report on pp. 14-22.
# 3.5 kW, 2500 rpm, m_n 1.5, 25 deg, 16/43 teeth, b 14/14.5 mm, x 0.3215/-0.2709, thickness allowance -0.067/-0.062 mm.

def published_pair(**kw):
    return [GearSpec(z, 1.5, b, beta_deg=25.0, x=x, rho_fp_star=0.3, tooth_thickness_allowance_mm=thinning, accuracy_grade=8, **kw)
            for z, b, x, thinning in ((16, 14.0, 0.3215, 0.067), (43, 14.5, -0.2709, 0.062))]


def test_root_of_the_published_pair_is_that_of_the_thinned_tooth():
    # x_E 0.2601/-0.3275; Y_F 1.38/1.68 without f_epsilon (2006 edition), Y_S 2.14/1.84, contact ratio 1.359.
    res, pair, _ = rated(*published_pair(), torque=13.4, rpm=2500.0)
    assert pair.epsilon_alpha == pytest.approx(1.359, abs=0.002)
    f_epsilon = math.sqrt(math.cos(math.radians(23.399)) ** 2 / 1.359)
    for gear, dim, member, x_e, y_f, y_s in zip(published_pair(), (pair.gear1, pair.gear2), (res.gear1_rating, res.gear2_rating),
                                                (0.2601, -0.3275), (1.38, 1.68), (2.14, 1.84)):
        assert member.Y_F / f_epsilon == pytest.approx(y_f, rel=0.01) and member.Y_S == pytest.approx(y_s, rel=0.01)
        z_n, _, r_e = virtual_tooth(gear, dim, pair)
        assert (member.Y_F / f_epsilon, member.Y_S) == pytest.approx(hobbed_root(z_n, x_e, r_e, rho=0.3), rel=2e-3)


def test_two_pairs_share_the_root_load_only_from_a_contact_ratio_of_two_and_the_result_says_so():
    flag = "root_load_shared_by_two_pairs_contact_ratio_above_2"
    for ha, above in ((1.0, False), (1.35, True)):
        res, pair, _ = rated(*(spur(z, ha_star=ha, hf_star=ha + 0.25, rho_fp_star=0.2) for z in (40, 80)))
        assert (pair.epsilon_alpha >= 2.0) == above
        for gear, dim, member in zip((spur(40), spur(80)), (pair.gear1, pair.gear2), (res.gear1_rating, res.gear2_rating)):
            z_n, _, r_e = virtual_tooth(gear, dim, pair)
            x_e = -0.03 / (2.0 * math.tan(math.radians(20.0)))
            y_f, y_s = hobbed_root(z_n, x_e, r_e, hf=ha + 0.25, rho=0.2)
            assert member.Y_F == pytest.approx(y_f * (0.7 if above else 1.0), rel=1e-6) and member.Y_S == pytest.approx(y_s, rel=1e-6)
            assert (flag in member.flags) == above


def test_notch_and_surface_factors_of_the_published_pair():
    # Report: Y_drelT 0.999/0.994 (q_s 2.426/1.930, case-hardened), Y_RrelT 0.957 at a root roughness of 20 um.
    res, _, _ = rated(*published_pair(Rz_root_um=20.0), torque=13.4, rpm=2500.0)
    for member, notch in ((res.gear1_rating, 0.999), (res.gear2_rating, 0.994)):
        assert (member.Y_drelT, member.Y_RrelT) == pytest.approx((notch, 0.957), abs=6e-4)


@pytest.mark.parametrize("steel, slip_layer", [
    ("18CrNiMo7-6_case_carburised_MQ", 0.0030), ("42CrMo4_nitrided_MQ", 0.1005), ("42CrMo4_induction_MQ", 0.0030),
    # yield strength 750 and 340 MPa; the published fit 13100 / R^2.1 - (max(600, R) - 600)^0.35 / 1600 is within 2 % of the table
    ("42CrMo4_through_hardened_MQ", 13100.0 / 750.0 ** 2.1 - 150.0 ** 0.35 / 1600.0), ("C45_normalized_ML", 13100.0 / 340.0 ** 2.1),
])
def test_notch_sensitivity_follows_the_slip_layer_of_the_steel(steel, slip_layer):
    # Slip layers and gradient 0.2 (1 + 2 q_s): MITcalc, "Gear theory", ISO 6336-3 part. The notch depends on the tooth only.
    gear = spur(40, material_name=steel)
    res, pair, _ = rated(gear, spur(80, material_name=steel))
    z_n, _, r_e = virtual_tooth(gear, pair.gear1, pair)
    q_s = hobbed_root(z_n, -0.03 / (2.0 * math.tan(math.radians(20.0))), r_e, notch=True)
    factor = (1.0 + math.sqrt(0.2 * slip_layer * (1.0 + 2.0 * q_s))) / (1.0 + math.sqrt(1.2 * slip_layer))
    assert res.gear1_rating.Y_drelT == pytest.approx(factor, rel=2e-3)


@pytest.mark.parametrize("steel, polished, at_4um, at_20um", [
    ("18CrNiMo7-6_case_carburised_MQ", 1.120, 1.0526, 0.9567), ("42CrMo4_through_hardened_MQ", 1.120, 1.0526, 0.9567),
    ("C45_normalized_ML", 1.070, 1.0348, 0.9731), ("42CrMo4_nitrided_MQ", 1.025, 1.0125, 0.9850),
])
def test_root_roughness_factor_of_each_steel_group(steel, polished, at_4um, at_20um):
    # 1.12 / 1.07 / 1.025 below 1 um and the three curves: ABS Rules 4-3-1-A1/23.25 (rounded), MITcalc "Gear theory".
    for roughness, value in ((0.8, polished), (4.0, at_4um), (20.0, at_20um)):
        res, _, _ = rated(*(spur(z, material_name=steel, Rz_root_um=roughness) for z in (40, 80)))
        assert res.gear1_rating.Y_RrelT == pytest.approx(value, abs=1e-4)


@pytest.mark.parametrize("rim, on_the_pinion, on_the_ring", [(1.8, 1.6 * math.log(2.242 * 2.25 / 1.8), 1.15 * math.log(8.324 / 1.8)),
                                                             (3.0, 1.0, 1.15 * math.log(8.324 / 3.0)), (3.6, 1.0, 1.0)])
def test_rim_factor_of_a_pinion_goes_by_the_tooth_height_and_that_of_a_ring_by_the_module(rim, on_the_pinion, on_the_ring):
    # ISO 6336-3 cl. 9, formulas as in MITcalc "Gear theory"; both reach 1 at their limit: s_R = 1.2 h_t, s_R = 3.5 m_n.
    res, _, _ = rated(spur(20, rim_thickness_mm=rim), spur(80, is_internal=True, rim_thickness_mm=rim))
    assert (res.gear1_rating.Y_B, res.gear2_rating.Y_B) == pytest.approx((on_the_pinion, on_the_ring), rel=1e-9)


# ------------------------------------------------------------------ a bearing that carries load but is not given is named

@pytest.mark.parametrize("given, not_given", [
    (("1b",), {"bearing_1a"}), (("1a",), {"bearing_1b"}), (("1a", "1b"), set()), (("1a", "1b", "2a"), {"bearing_2b"}), ((), set()),
])
def test_the_second_bearing_of_a_shaft_is_missing_when_only_one_is_given(given, not_given):
    from motor_ai_sim.gears import GearBearingSpec, PairStageSpec
    card = GearBearingSpec("ball 15x32x9", d_mm=15.0, D_mm=32.0, B_mm=9.0, C_kn=5.85, C0_kn=2.85, Cu_kn=0.12)
    stage = PairStageSpec("pair", spur(20, beta_deg=25.0), spur(40, beta_deg=-25.0), stage_id="pair", shaft1_span_mm=40.0,
                          shaft1_offset_mm=20.0, shaft2_span_mm=40.0, shaft2_offset_mm=20.0, **{f"bearing_{g}": card for g in given})
    result = GearboxRequest([stage], input_speed_rpm=300.0, torque_Nm=5.0).execute().result
    named = {m for m in result.missing_inputs if m.startswith("bearing_")}
    assert named == not_given
    assert ("bearing_load_without_a_rated_bearing" in result.flags) == bool(not_given)


def test_the_thrust_of_a_helical_sun_needs_an_input_bearing():
    from motor_ai_sim.gears import GearBearingSpec
    card = GearBearingSpec("ball 8x16x5", d_mm=8.0, D_mm=16.0, B_mm=5.0, C_kn=1.33, C0_kn=0.57, Cu_kn=0.024)
    for stage, named in ((replace(helical_planetary(), planet_bearing=card), {"input_bearing"}), (planetary(planet_bearing=card), set()),
                         (replace(helical_planetary(), input_bearing=card), {"planet_bearing"}), (helical_planetary(), set())):
        result = GearboxRequest([stage], input_speed_rpm=300.0, torque_Nm=5.0).execute().result
        assert {m for m in result.missing_inputs if m.endswith("_bearing")} == named
        assert ("bearing_load_without_a_rated_bearing" in result.flags) == bool(named)


# ------------------------------------------------------------------ bearings: roller curve, tapered rollers

def test_roller_life_factor_is_the_curve_of_iso_281():
    # ISO 281:2007 for radial roller bearings; the last exponent is c / e of the roller theory, (31/3) / (9/8).
    from motor_ai_sim.gears.bearings import iso281_a_iso
    for kappa, term in ((0.2, 1.5859 - 1.3993 / 0.2 ** 0.054381), (0.7, 1.5859 - 1.2348 / 0.7 ** 0.19087), (2.0, 1.5859 - 1.2348 / 2.0 ** 0.071739)):
        for load in (0.1, 0.5):
            value = iso281_a_iso(kappa=kappa, e_contamination=1.0, Cu_N=load, P_N=1.0, is_roller=True)
            assert value == pytest.approx(0.1 * (1.0 - term * load ** 0.4) ** (-(31.0 / 3.0) / (9.0 / 8.0)), rel=5e-4)


def test_tapered_roller_factors_are_those_of_the_published_bearing():
    # SKF catalogue, 30206: contact angle 14.04 deg, e = 0.37, Y = 1.6, Y0 = 0.9 (X = 0.4).
    from motor_ai_sim.gears import GearBearingSpec
    from motor_ai_sim.gears.bearings import equivalent_bearing_loads
    card = GearBearingSpec("30206", bearing_type="tapered_roller", d_mm=30.0, D_mm=62.0, B_mm=16.0, C_kn=50.0, C0_kn=44.0, contact_angle_deg=14.04)
    assert equivalent_bearing_loads(card, F_r_N=1000.0, F_a_N=369.0)[2:4] == (1.0, 0.0)
    p, p0, x, y = equivalent_bearing_loads(card, F_r_N=1000.0, F_a_N=2000.0)[:4]
    assert (x, y) == pytest.approx((0.4, 1.6), abs=0.005)
    assert p == pytest.approx(0.4 * 1000.0 + 1.6 * 2000.0, rel=2e-3)
    assert p0 == pytest.approx(0.5 * 1000.0 + 0.9 * 2000.0, rel=0.02)


# ------------------------------------------------------------------ shaft size factor, undercut, unsaid assumptions

@pytest.mark.parametrize("d, factor", [(5.0, 1.0), (7.5, 1.0), (33.54, 0.9), (150.0, 0.8), (300.0, 0.8)])
def test_size_factor_of_a_shaft_runs_from_one_at_7_5_mm_to_0_8_at_150_mm(d, factor):
    from motor_ai_sim.gears.parts import ShaftSectionSpec, _din743_screening_kf
    assert _din743_screening_kf(ShaftSectionSpec("shaft", d))[2] == pytest.approx(factor, abs=1e-3)


@pytest.mark.parametrize("rack, z_min", [({}, 17.10), (dict(hf_star=1.4, rho_fp_star=0.38), 19.66), (dict(ha_star=0.8), 17.10)])
def test_undercut_goes_by_the_depth_of_the_cutter_not_by_the_height_of_the_tooth(rack, z_min):
    # Straight flank of the rack: h_f - rho (1 - sin alpha) below the pitch line; z_min = 2 depth / sin^2 alpha.
    dim = analyze_pair(spur(18, **rack), spur(60)).gear1
    assert dim.z_min_undercut == pytest.approx(z_min, abs=0.01)
    assert dim.has_undercut == (z_min > 18.0)


def test_a_duty_without_temperature_says_which_one_was_taken():
    box = GearboxRequest([planetary()]).build_gearbox()
    duty = DutySpectrum([DutyBin(4.0, 100.0, 1000.0)])
    assert "temperature_not_given_70C_assumed" in box.evaluate_spectrum(duty).flags
    assert "temperature_not_given_70C_assumed" not in box.evaluate_spectrum(duty, temp_C=70.0).flags


def test_a_bore_that_does_not_fit_the_sun_is_said():
    root = analyze_pair(planetary().sun, planetary().planet).gear1.d_f_mm
    for bore, said in ((root - 2.0, False), (root + 1.0, True)):
        flags = GearboxRequest([planetary()], through_bore_mm=bore).execute().result.flags
        assert any(f.startswith("through_bore_does_not_fit_rated_solid:") and f.endswith(".sun") for f in flags) == said
