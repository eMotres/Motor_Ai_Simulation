# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""ISO 6336 gear rating (Parts 1, 2, 3, and 6 Palmgren-Miner life).

Scope and honesty rules (ISO 6336-1 cl. 1 + Astra design review):
- Validated geometric domain of ISO 6336-1:2019: normal pressure angle
  15..25 deg, helix angle <= 30 deg, transverse contact ratio 1.0..2.5,
  metallic wrought/hardened gears without interference or pointed teeth,
  rim backup ratio s_R > 0.5*h_t (external) and s_R > 1.75*m_n (internal).
- External tooth-root factors Y_F, Y_S use the exact ISO 6336-3 cl. 6.2
  30-degree tangent method for hob-cut external teeth.
- Internal gear tooth-root uses the rack approximation and is explicitly marked
  ``state="unsupported"`` (never passes) unless shaper-cutter parameters and
  verified cl. 6.2.5 tables are supplied.
- Simplifications ``Z_W=1``, ``Z_X=1``, or default misalignment ``f_ma`` mark
  affected ratings as ``state="estimated"`` with explicit ``flags``.
- ISO 6336-6 cycle counting counts mesh engagements in the carrier frame:
  ``N * |n_s - n_c|`` for sun, ``N * |n_r - n_c|`` for ring, ``|n_p - n_c|``
  for planets (with alternating bending factor ``Y_M = 0.7`` flagged).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple, Literal

from .common import DictResultMixin, ValidityState, worst_state, require_number, FieldValidationError
from .geometry import GearDimensions, GearSpec, PairGeometryResult
from .loads import MeshForces
from .lubrication import GearLubricant, LubricationConditionResult, evaluate_mesh_lubrication
from .materials import GearMaterial, get_gear_material


@dataclass
class ISO6336LoadFactors(DictResultMixin):
    """ISO 6336-1 dynamic, face, transverse, and mesh-stiffness factors."""

    c_prime_N_mm_um: float                # single-tooth stiffness c' [N/(mm*um)]
    c_gamma_alpha_N_mm_um: float          # mesh stiffness c_gamma_alpha [N/(mm*um)]
    c_gamma_beta_N_mm_um: float           # mesh stiffness c_gamma_beta [N/(mm*um)]
    K_A: float
    K_gamma: float
    K_v: float                            # Method B dynamic factor
    K_Hbeta: float                        # Method C face load factor (contact)
    K_Fbeta: float                        # Method C face load factor (bending)
    K_Halpha: float                       # Method B transverse load factor (contact)
    K_Falpha: float                       # Method B transverse load factor (bending)
    resonance_ratio_N: float
    f_pt_um: float
    f_pb_um: float
    f_ma_um: float
    state: ValidityState = "valid"
    applicability_evidence: Dict[str, Any] = field(default_factory=dict)
    missing_inputs: List[str] = field(default_factory=list)
    method: str = "ISO6336-1:2019 Method B/C"
    flags: List[str] = field(default_factory=list)
    # Absent in legacy v1 JSON means estimated; explicit supplied source is serialized.
    f_ma_source: Literal["estimated", "supplied"] = field(
        default="estimated", metadata={"omit_if_default": True})
    # Estimated values are available on fresh results, but omitted from legacy
    # v1 JSON for byte compatibility. Decoded old records have no retained value.
    f_sh_um: Optional[float] = field(default=None, metadata={
        "omit_if_default": True, "omit_if_flag": "simplified:placeholder_shaft_bending_f_sh"})
    f_sh_source: Literal["estimated", "supplied"] = field(
        default="estimated", metadata={"omit_if_default": True})

    def __post_init__(self):
        # An omitted v1 source may mean estimated only when its legacy evidence
        # agrees. Otherwise stripping a supplied source would silently relabel it.
        estimated = self.f_ma_source == "estimated"
        if (self.f_ma_source not in ("estimated", "supplied")
                or ("misalignment_f_ma_estimated_rigid_carrier_caveat" in self.flags) != estimated
                or ("f_ma_um_including_shaft_housing_deflection" in self.missing_inputs) != estimated):
            raise FieldValidationError("/f_ma_source", "f_ma_source contradicts misalignment estimate evidence")
        estimated_sh = self.f_sh_source == "estimated"
        if (self.f_sh_source not in ("estimated", "supplied")
                or ("simplified:placeholder_shaft_bending_f_sh" in self.flags) != estimated_sh):
            raise FieldValidationError("/f_sh_source", "f_sh_source contradicts shaft estimate evidence")
        if self.f_sh_um is not None:
            require_number("f_sh_um", self.f_sh_um, minimum=0.)
        elif not estimated_sh:
            raise FieldValidationError("/f_sh_um", "Supplied shaft misalignment requires f_sh_um")


@dataclass
class MemberRatingResult(DictResultMixin):
    """Contact (S_H) and tooth-root bending (S_F) safety factors for one gear."""

    member_name: str
    is_internal: bool
    is_planet_idler: bool
    # ISO 6336-2 pitting
    Z_H: float
    Z_E_sqrt_MPa: float
    Z_epsilon: float
    Z_beta: float
    Z_B_or_D: float
    Z_L: float
    Z_v: float
    Z_R: float
    Z_W: float
    Z_X: float
    Z_NT: float
    sigma_H0_MPa: float
    sigma_H_MPa: float
    sigma_HG_MPa: float
    S_H: float
    # ISO 6336-3 bending
    Y_F: float
    Y_S: float
    Y_beta: float
    Y_B: float
    Y_DT: float
    Y_ST: float
    Y_drelT: float
    Y_RrelT: float
    Y_X: float
    Y_NT: float
    Y_M_alternating: float
    sigma_F0_MPa: float
    sigma_F_MPa: float
    sigma_FG_MPa: float
    S_F: Optional[float]                  # None or marked unsupported if unrated
    # Overall states
    pitting_state: ValidityState
    bending_state: ValidityState
    pitting_passed: bool
    bending_passed: bool
    state: ValidityState = "estimated"
    applicability_evidence: Dict[str, Any] = field(default_factory=dict)
    missing_inputs: List[str] = field(default_factory=list)
    simplified_factors: List[str] = field(default_factory=list)
    method: str = "ISO6336-2/-3 Method B"
    flags: List[str] = field(default_factory=list)


@dataclass
class PairRatingResult(DictResultMixin):
    """Complete ISO 6336-1/-2/-3 + lubrication rating for a meshing gear pair.

    ``min_S_F`` is ``None`` when the pair is not completely root rated; duty
    summaries must inspect each member's ``S_F`` separately.
    """

    mesh_name: str
    load_factors: ISO6336LoadFactors
    lubrication: LubricationConditionResult
    gear1_rating: MemberRatingResult
    gear2_rating: MemberRatingResult
    min_S_H: float
    min_S_F: Optional[float]
    passed: bool
    state: ValidityState = "estimated"
    applicability_evidence: Dict[str, Any] = field(default_factory=dict)
    missing_inputs: List[str] = field(default_factory=list)
    method: str = "ISO6336-1/2/3"
    flags: List[str] = field(default_factory=list)


@dataclass
class MinerDamageResult(DictResultMixin):
    """Palmgren-Miner cumulative fatigue damage and predicted block life (ISO 6336-6)."""

    target_name: str
    mechanism: str                        # "bending_root" | "pitting_flank" | "generic_miner"
    total_block_hours: float
    total_cycles_in_block: float
    damage_D: Optional[float]
    predicted_life_hours: Optional[float]
    bin_damages: List[Optional[float]]
    target_id: str = ""
    state: ValidityState = "valid"
    applicability_evidence: Dict[str, Any] = field(default_factory=dict)
    missing_inputs: List[str] = field(default_factory=list)
    method: str = "ISO6336-6_PalmgrenMiner"
    flags: List[str] = field(default_factory=list)


def iso1328_tolerances_um(*, m_n_mm: float, d_mm: float, b_mm: float, grade: int) -> Tuple[float, float, float]:
    """ISO 1328-1:2013 flank tolerances of one gear [um]: single pitch f_pT, profile form f_f_alpha_T, total helix F_beta_T.

    Class 5 values, times ``sqrt(2)`` per class; the accuracy grade of a gear is this flank tolerance class.
    Unrounded; explicit values can always override the estimate.
    """
    step = math.sqrt(2.0) ** (int(grade) - 5)
    root_d, root_b = math.sqrt(d_mm), math.sqrt(b_mm)
    f_pt = 0.001 * d_mm + 0.4 * m_n_mm + 5.0
    f_f_alpha = 0.55 * m_n_mm + 5.0
    f_beta = math.hypot(0.05 * root_d + 0.35 * root_b + 4.0, 0.07 * root_d + 0.45 * root_b + 4.0)  # slope, form
    return f_pt * step, f_f_alpha * step, f_beta * step


def _running_in_um(mat: GearMaterial, deviation_um: float, v_m_s: float, *, helix: bool = False) -> float:
    """Running-in allowance of one gear [um], ISO 6336-1: y_alpha of a pitch or profile deviation, y_beta of F_betax."""
    if mat.heat_treatment in ("case_carburised", "induction_hardened", "nitrided"):
        return min((0.15 if helix else 0.075) * deviation_um, 6.0 if helix else 3.0)
    share, limit = (320.0, 25600.0) if helix else (160.0, 12800.0)                    # through-hardened, normalised steel
    y = min(share / mat.sigma_Hlim_MPa, 1.0) * deviation_um
    if v_m_s > 5.0:
        y = min(y, limit / mat.sigma_Hlim_MPa * (1.0 if v_m_s <= 10.0 else 0.5))
    return y


def compute_mesh_stiffness_method_b(
    *,
    pair_geom: PairGeometryResult,
    E1_MPa: float = 206000.0,
    E2_MPa: float = 206000.0,
    solid_blank: bool = True,
    hf_stars: Tuple[float, float] = (1.25, 1.25),
    specific_load_N_mm: float = 100.0,
) -> Tuple[float, float, float]:
    """Compute (c_prime, c_gamma_alpha, c_gamma_beta) [N/(mm*um)] per ISO 6336-1 cl. 9.3.2.

    ``specific_load_N_mm`` is F_t K_A K_gamma / b: below 100 N/mm the contact is softer, c' ~ (load / 100)^0.25.
    """
    g1, g2 = sorted((pair_geom.gear1, pair_geom.gear2), key=lambda g: (g.is_internal, g.z))   # index 1 is the pinion
    beta = math.radians(abs(g1.beta_deg))
    bb = math.radians(abs(g1.beta_b_deg))
    cos_b = math.cos(beta)
    z_v1 = g1.z / max((math.cos(bb) ** 2) * cos_b, 1e-6)
    z_v2 = g2.z / max((math.cos(bb) ** 2) * cos_b, 1e-6)
    inv_zv2 = 0.0 if g2.is_internal else (1.0 / z_v2)

    q_prime = (
        0.04723
        + 0.15551 / z_v1
        + 0.25791 * inv_zv2
        - 0.00635 * g1.x
        - 0.11654 * g1.x / z_v1
        - 0.00193 * g2.x
        - 0.24188 * g2.x * inv_zv2
        + 0.00529 * (g1.x ** 2)
        + 0.00182 * (g2.x ** 2)
    )
    c_th = 1.0 / max(q_prime, 1e-6)
    c_m = 0.8
    c_r = 1.0 if solid_blank else 0.85
    c_b = (1.0 + 0.5 * (1.2 - 0.5 * sum(hf_stars))) * (1.0 - 0.02 * (20.0 - g1.alpha_n_deg))  # mean basic rack factor
    e_eff = 2.0 * E1_MPa * E2_MPa / (E1_MPa + E2_MPa)
    c_prime = c_th * c_m * c_r * c_b * cos_b * (e_eff / 206000.0) * min(specific_load_N_mm / 100.0, 1.0) ** 0.25
    c_gamma_alpha = c_prime * (0.75 * pair_geom.epsilon_alpha + 0.25)
    c_gamma_beta = 0.85 * c_gamma_alpha
    return c_prime, c_gamma_alpha, c_gamma_beta


def compute_iso6336_load_factors(
    *,
    pair_geom: PairGeometryResult,
    mesh_forces: MeshForces,
    gear1_spec: GearSpec,
    gear2_spec: GearSpec,
    n1_rel_rpm: float,
    K_A: float = 1.0,
    f_ma_um: Optional[float] = None,
    f_sh_um: Optional[float] = None,
    f_pt_um: Optional[float] = None,
    f_pb_um: Optional[float] = None,
    E1_MPa: float = 206000.0,
    E2_MPa: float = 206000.0,
    rho1_kg_m3: float = 7850.0,
    rho2_kg_m3: float = 7850.0,
) -> ISO6336LoadFactors:
    """Compute the existing estimated Method B/C load-factor model.

    f_ma_um replaces only the manufacturing/assembly misalignment estimate.
    f_sh_um replaces only the shaft/pin deflection misalignment contribution
    before multiplication by 1.33. The running-in allowance is still taken off;
    do not supply a total effective F_bx/F_by or double-count misalignment.
    None preserves the legacy estimate; zero is an explicit supplied value.
    """
    for name, val in (
        ("n1_rel_rpm", n1_rel_rpm),
        ("K_A", K_A),
        ("E1_MPa", E1_MPa),
        ("E2_MPa", E2_MPa),
        ("rho1_kg_m3", rho1_kg_m3),
        ("rho2_kg_m3", rho2_kg_m3),
    ):
        if not math.isfinite(float(val)):
            raise ValueError(f"{name} must be finite, got {val!r}")
    if K_A <= 0.0 or E1_MPa <= 0.0 or E2_MPa <= 0.0 or rho1_kg_m3 <= 0.0 or rho2_kg_m3 <= 0.0:
        raise ValueError("K_A, E1_MPa, E2_MPa, rho1_kg_m3, and rho2_kg_m3 must be > 0")
    if f_ma_um is not None:
        require_number("f_ma_um", f_ma_um, minimum=0.)
    if f_sh_um is not None:
        require_number("f_sh_um", f_sh_um, minimum=0.)
    for opt_name, opt_val in (("f_pt_um", f_pt_um), ("f_pb_um", f_pb_um)):
        if opt_val is not None and (not math.isfinite(float(opt_val)) or float(opt_val) < 0.0):
            raise ValueError(f"{opt_name} must be finite and >= 0, got {opt_val!r}")

    flags: List[str] = [
        *(["simplified:placeholder_shaft_bending_f_sh"] if f_sh_um is None else []),
        "simplified:solid_cylinder_mass",
    ]
    missing: List[str] = []
    g1, g2 = pair_geom.gear1, pair_geom.gear2
    b_eff = min(gear1_spec.b_mm, gear2_spec.b_mm)

    f_m_per_mm = max(K_A * mesh_forces.k_gamma * mesh_forces.F_t_N / max(b_eff, 1e-6), 1.0)
    c_prime, c_ga, c_gb = compute_mesh_stiffness_method_b(
        pair_geom=pair_geom, E1_MPa=E1_MPa, E2_MPa=E2_MPa,
        hf_stars=(gear1_spec.hf_star, gear2_spec.hf_star), specific_load_N_mm=f_m_per_mm,
    )

    # Reduced mass per unit face width [kg/mm] of solid cylinders (ISO 6336-1 cl. 6.4), J* = (pi/32) rho d^4, m* = J*/r_b^2.
    # A sun swings against all its planets at once: 1/m_red = p/m*_sun + 1/m*_planet. The ring is taken as fixed.
    r_b1_m = 0.5 * g1.d_b_mm * 1.0e-3
    r_b2_m = 0.5 * g2.d_b_mm * 1.0e-3
    j1_per_mm = (math.pi / 32.0) * rho1_kg_m3 * ((g1.d_mm * 1.0e-3) ** 4) * 1.0e-3
    j2_per_mm = (math.pi / 32.0) * rho2_kg_m3 * ((g2.d_mm * 1.0e-3) ** 4) * 1.0e-3
    m1_star = j1_per_mm / max(r_b1_m ** 2, 1e-12)
    m2_star = j2_per_mm / max(r_b2_m ** 2, 1e-12)
    m_red = m1_star if g2.is_internal else (m1_star * m2_star) / max(m1_star + mesh_forces.n_parallel_paths * m2_star, 1e-12)

    # Resonance speed n_E1 [rpm] (ISO 6336-1 cl. 6.4.3); c_gamma [N/(mm um)] = 1e6 N/m per mm of face width
    omega_n = math.sqrt((1.0e6 * c_ga) / max(m_red, 1e-9))
    n_e1 = (30.0 / math.pi) * omega_n / g1.z
    res_N = abs(float(n1_rel_rpm)) / max(n_e1, 1e-6)

    # ISO 6336-1: the larger deviation of the two gears counts; the base pitch deviation is f_pt cos(alpha_t).
    tolerances = [iso1328_tolerances_um(m_n_mm=g.m_n_mm, d_mm=g.d_mm, b_mm=spec.b_mm, grade=spec.accuracy_grade)
                  for g, spec in ((g1, gear1_spec), (g2, gear2_spec))]
    f_pt = float(f_pt_um) if f_pt_um is not None else max(t[0] for t in tolerances)
    f_pb = float(f_pb_um) if f_pb_um is not None else f_pt * math.cos(math.radians(g1.alpha_t_deg))
    if f_pt_um is None or f_pb_um is None:
        flags.append("iso1328_pitch_deviations_estimated_from_grade")
    if any(spec.accuracy_grade > 11 or g.d_mm < 5.0 or g.m_n_mm < 0.5 or spec.b_mm < 4.0  # scope of ISO 1328-1:2013
           for g, spec in ((g1, gear1_spec), (g2, gear2_spec))):
        flags.append("gear_outside_the_range_of_iso1328_1_tolerances")

    materials = [get_gear_material(spec.material_name) for spec in (gear1_spec, gear2_spec)]

    def running_in(deviation_um: float, **kw: bool) -> float:                         # mean allowance of the two steels
        return 0.5 * sum(_running_in_um(m, deviation_um, mesh_forces.pitch_line_velocity_m_s, **kw) for m in materials)

    # ISO 6336-1 cl. 6.5 Method B K_v
    f_pb_eff = f_pb - running_in(f_pb)
    f_f_alpha = max(t[1] for t in tolerances)
    b_p = c_prime * f_pb_eff / f_m_per_mm
    b_f = c_prime * (f_f_alpha - running_in(f_f_alpha)) / f_m_per_mm
    # Relief acts in B_k only: the smaller sum of tip relief and opposite root relief (2019 edition); a tip without a
    # design value has the relief it gets by running in. Teeth coarser than grade 6 gain nothing from relief.
    c_a = [(m.sigma_Hlim_MPa / 97.0 - 18.45) ** 2 / 18.0 + 1.5 for m in materials]
    reliefs = [(s.tip_relief_um, s.root_relief_um) for s in (gear1_spec, gear2_spec)]
    if any(tip or root for tip, root in reliefs):
        (tip1, root1), (tip2, root2) = reliefs
        c_a_eff = min((tip1 or c_a[0]) + root2, (tip2 or c_a[1]) + root1)
    else:
        c_a_eff = 0.5 * sum(c_a)
    fine = max(gear1_spec.accuracy_grade, gear2_spec.accuracy_grade) <= 6
    b_k = abs(1.0 - c_prime * c_a_eff / f_m_per_mm) if fine else 1.0
    # C_v coefficients (ISO 6336-1 cl. 6.5.3)
    eg = pair_geom.epsilon_gamma
    if eg <= 2.0:
        cv1, cv2, cv3, cv4, cv5, cv6 = 0.32, 0.34, 0.23, 0.90, 0.47, 0.47
    else:
        cv1, cv2, cv3 = 0.32, 0.57 / (eg - 0.3), 0.096 / (eg - 1.56)
        cv4, cv5, cv6 = (0.57 - 0.05 * eg) / (eg - 1.44), 0.47, 0.12 / (eg - 1.74)
    cv7 = 0.75 if eg <= 1.5 else 1.0 if eg > 2.5 else 0.125 * math.sin(math.pi * (eg - 2.0)) + 0.875

    c_v_k = cv1 * b_p + cv2 * b_f + cv3 * b_k
    # ISO 6336-1:2019 cl. 6.5.2 subcritical resonance limit N_S
    n_s = 0.85 if f_m_per_mm >= 100.0 else (0.5 + 0.35 * math.sqrt(max(f_m_per_mm, 0.0) / 100.0))
    k_res = 1.0 + cv1 * b_p + cv2 * b_f + cv4 * b_k
    if n_s < res_N <= 1.15:
        k_v = k_res
    else:
        k_v = 1.0 + c_v_k * res_N if res_N <= n_s else cv5 * b_p + cv6 * b_f + cv7
        if k_v > 2.0:                                                  # 2019 edition: at most 2 outside the resonance range
            k_v = 2.0
            flags.append("dynamic_factor_capped_at_2_outside_the_resonance_range")
        if 1.15 < res_N < 1.5:
            k_v += (k_res - k_v) * (1.5 - res_N) / (1.5 - 1.15)
    k_v = max(k_v, 1.0)

    # ISO 6336-1 cl. 7.5 Method C K_Hbeta / K_Fbeta
    if f_ma_um is None:
        # Gears without adjustment, crowning or end relief: f_ma = 1.0 F_beta of the coarser gear
        f_ma = max(t[2] for t in tolerances)
        flags.append("misalignment_f_ma_estimated_rigid_carrier_caveat")
        missing.append("f_ma_um_including_shaft_housing_deflection")
    else:
        f_ma = float(f_ma_um)
    if f_sh_um is None:
        # Pinion of a plain pair: 0.023 (b/d1)^2, of which 0.7 is twist and 0.3 bending. A sun is twisted by the torque
        # of all its planets, while their radial forces cancel: 0.7 p (b/d_sun)^2. Shaft overhang is not known here.
        slenderness = (b_eff / min(g1.d_mm, g2.d_mm)) ** 2
        if not g2.is_internal:
            slenderness = max(slenderness, 0.7 * mesh_forces.n_parallel_paths * (b_eff / g1.d_mm) ** 2)
        f_sh = max(0.023 * slenderness, 0.005) * f_m_per_mm * k_v
    else:
        f_sh = float(f_sh_um)
    f_bx = 1.33 * f_sh + f_ma
    f_by = f_bx - running_in(f_bx, helix=True)
    # Method C face load ratio: ratio_hb = (F_by * c_gamma_beta) / (2 * F_m / b);
    # for ratio_hb <= 1 full contact width gives peak/mean = 1 + ratio_hb, else partial contact gives 2*sqrt(ratio_hb).
    ratio_hb = (f_by * c_gb) / (2.0 * max(f_m_per_mm * k_v, 1.0))
    k_hbeta = (1.0 + ratio_hb) if ratio_hb <= 1.0 else (2.0 * math.sqrt(ratio_hb))
    if ratio_hb > 1.0:
        flags.append("contact_over_part_of_the_face_width")            # share 2 / K_Hbeta: more width adds little capacity

    h_tooth = (gear1_spec.ha_star + gear1_spec.hf_star) * g1.m_n_mm
    b_over_h = max(b_eff / max(h_tooth, 0.1), 3.0)  # ISO 6336-1 cl. 7.6 minimum b/h = 3
    n_f = (b_over_h ** 2) / (1.0 + b_over_h + b_over_h ** 2)
    k_fbeta = k_hbeta ** n_f

    # ISO 6336-1:2019 cl. 8.3 Method B K_Halpha / K_Falpha and upper bounds
    f_t_h = f_m_per_mm * k_v * k_hbeta
    ea = pair_geom.epsilon_alpha
    eb = pair_geom.epsilon_beta
    eg = pair_geom.epsilon_gamma
    if eg <= 2.0:
        k_alpha_raw = 0.5 * eg * (0.9 + 0.4 * (c_ga * f_pb_eff) / max(f_t_h, 1.0))
    else:
        k_alpha_raw = 0.9 + 0.4 * math.sqrt(2.0 * (eg - 1.0) / eg) * (c_ga * f_pb_eff) / max(f_t_h, 1.0)
    if eb <= 0.0:
        z_eps_sq = (4.0 - ea) / 3.0
    elif eb < 1.0:
        z_eps_sq = ((4.0 - ea) / 3.0) * (1.0 - eb) + eb / ea
    else:
        z_eps_sq = 1.0 / ea
    k_halpha_cap = eg / max(ea * z_eps_sq, 1.0e-9)
    k_falpha_cap = eg / max(0.25 * ea + 0.75, 1.0e-9)
    k_halpha = min(max(k_alpha_raw, 1.0), k_halpha_cap)
    k_falpha = min(max(k_alpha_raw, 1.0), k_falpha_cap)

    # Always "estimated": deviations from the accuracy grade and the mass of solid cylinders.
    state: ValidityState = "estimated"
    return ISO6336LoadFactors(
        c_prime_N_mm_um=c_prime,
        c_gamma_alpha_N_mm_um=c_ga,
        c_gamma_beta_N_mm_um=c_gb,
        K_A=float(K_A),
        K_gamma=float(mesh_forces.k_gamma),
        K_v=k_v,
        K_Hbeta=k_hbeta,
        K_Fbeta=k_fbeta,
        K_Halpha=k_halpha,
        K_Falpha=k_falpha,
        resonance_ratio_N=res_N,
        f_pt_um=f_pt,
        f_pb_um=f_pb,
        f_ma_um=f_ma,
        f_ma_source="estimated" if f_ma_um is None else "supplied",
        f_sh_um=f_sh,
        f_sh_source="estimated" if f_sh_um is None else "supplied",
        state=state,
        applicability_evidence={
            "iso_edition": "ISO 6336-1:2019",
            "n_E1_rpm": n_e1,
            "N_s": n_s,
            "m_red_kg_mm": m_red,
            "K_v_method": "Method B (ISO 6336-1:2019 cl. 6.5)",
            **({} if g2.is_internal or mesh_forces.n_parallel_paths == 1 else {"K_v_planets": (
                "All planets mesh in phase: the full exciting force acts on the sun."
                if g1.z % mesh_forces.n_parallel_paths == 0 else
                "The planets mesh one after the other (sun teeth not divisible by the number of planets): their exciting "
                "forces partly cancel, K_v is on the safe side. The resonance speed is the same.")}),
            "K_Hbeta_method": "Method C (ISO 6336-1:2019 cl. 7.5)",
            "K_alpha_method": "Method B (ISO 6336-1:2019 cl. 8.3)",
        },
        missing_inputs=missing,
        flags=flags,
    )


def _load_distribution_factor(epsilon_beta: float, epsilon_alpha_n: float) -> float:
    """f_epsilon, ISO 6336-3:2019 formulae (10) to (14): the load of the tooth that is rated at its outer point of single contact."""
    eb = min(max(epsilon_beta, 0.0), 1.0)
    if eb == 0.0:
        return 1.0 if epsilon_alpha_n < 2.0 else 0.7
    return math.sqrt((1.0 - eb) * (1.0 if epsilon_alpha_n < 2.0 else 0.5) + eb / epsilon_alpha_n)


def _external_yf_ys_method_b(
    gear_spec: GearSpec,
    gear_dim: GearDimensions,
    pair_geom: PairGeometryResult,
    *,
    is_gear1: bool,
) -> Tuple[float, float, float]:
    """Compute (Y_F, Y_S, q_s) for hob-cut external teeth via ISO 6336-3:2019 cl. 6.2 30-deg tangent, f_epsilon in Y_F."""
    an = math.radians(gear_spec.alpha_n_deg)
    bb = math.radians(abs(gear_dim.beta_b_deg))
    cos_b = math.cos(math.radians(abs(gear_spec.beta_deg)))
    zn = gear_spec.z / max((math.cos(bb) ** 2) * cos_b, 1e-6)

    hf_s = gear_spec.hf_star
    rho_fp = gear_spec.rho_fp_star
    # Thinning for backlash is a smaller profile shift x_E of the hob. The 2019 edition rates the root with it always.
    x = gear_spec.x - gear_spec.tooth_thickness_allowance_mm / (2.0 * gear_spec.m_n_mm * math.tan(an))

    # ISO 6336-3 eq. (19)-(22)
    e_val = 0.25 * math.pi - hf_s * math.tan(an) - (1.0 - math.sin(an)) * rho_fp / math.cos(an)
    g_val = rho_fp - hf_s + x
    h_val = (2.0 / zn) * (0.5 * math.pi - e_val) - math.pi / 3.0

    theta = math.pi / 6.0
    for _ in range(40):
        f = theta - (2.0 * g_val / zn) * math.tan(theta) + h_val
        df = 1.0 - (2.0 * g_val / zn) / max(math.cos(theta) ** 2, 1e-12)
        dth = f / df if abs(df) > 1e-12 else 0.0
        theta -= dth
        if abs(dth) < 1e-12:
            break

    s_fn_star = zn * math.sin(math.pi / 3.0 - theta) + math.sqrt(3.0) * (
        g_val / math.cos(theta) - rho_fp
    )
    y_g_star = 0.5 * zn * math.cos(math.pi / 3.0 - theta) + 0.5 * (
        g_val / math.cos(theta) - rho_fp
    )
    rho_f_star = rho_fp + 2.0 * (g_val ** 2) / (
        math.cos(theta) * max(zn * (math.cos(theta) ** 2) - 2.0 * g_val, 0.1)
    )

    # Outer point of single pair contact on virtual spur gear (ISO 6336-3 cl. 6.2.1)
    r_bn = 0.5 * zn * math.cos(an)
    r_an = 0.5 * zn + gear_spec.ha_star + gear_spec.x - (gear_dim.tip_shortening_k_mm / gear_spec.m_n_mm)
    t_an = math.sqrt(max(r_an ** 2 - r_bn ** 2, 1e-9))
    eps_an = pair_geom.epsilon_alpha / max(math.cos(bb) ** 2, 1e-6)
    p_bn = math.pi * math.cos(an)
    # Spur and helical gears alike; the oblique contact lines of a helical gear are in f_epsilon and Y_beta
    t_en = max(t_an - (eps_an - 1.0) * p_bn, 1e-6)
    r_en = math.hypot(r_bn, t_en)
    alpha_en = math.acos(min(1.0, r_bn / max(r_en, r_bn)))
    gamma_e = (0.5 * math.pi + 2.0 * x * math.tan(an)) / zn + (math.tan(an) - an) - (
        math.tan(alpha_en) - alpha_en
    )
    alpha_fen = alpha_en - gamma_e
    h_fe_star = max(r_bn / max(math.cos(alpha_fen), 1e-6) - y_g_star, 0.1)

    y_f = (6.0 * h_fe_star * math.cos(alpha_fen)) / max((s_fn_star ** 2) * math.cos(an), 1e-6)
    y_f *= _load_distribution_factor(pair_geom.epsilon_beta, eps_an)
    q_s = max(s_fn_star / max(2.0 * rho_f_star, 1e-6), 0.1)
    # ISO 6336-3 cl. 7.2: L_a = s_Fn / h_Fe (stress concentration factor Y_S)
    l_ratio = max(s_fn_star / max(h_fe_star, 1e-6), 0.1)
    y_s = (1.2 + 0.13 * l_ratio) * (q_s ** (1.0 / (1.21 + 2.3 / l_ratio)))
    return y_f, y_s, q_s


def _internal_rack_approx_yf_ys(gear_spec: GearSpec) -> Tuple[float, float, float]:
    """ISO 6336-3 cl. 6.3 rack approximation for internal gears (unverified/flagged)."""
    an = math.radians(gear_spec.alpha_n_deg)
    hf_s = gear_spec.hf_star
    rho_fp = gear_spec.rho_fp_star
    # Equivalent basic rack trapezoid chord and moment arm
    s_fn_star = 0.5 * math.pi + 2.0 * hf_s * math.tan(an)
    h_fe_star = gear_spec.ha_star + hf_s - 0.5 * rho_fp
    rho_f_star = max(rho_fp, 0.25)
    y_f = (6.0 * h_fe_star) / max((s_fn_star ** 2), 1e-6)
    q_s = s_fn_star / (2.0 * rho_f_star)
    l_ratio = max(s_fn_star / max(h_fe_star, 1e-6), 0.1)
    y_s = (1.2 + 0.13 * l_ratio) * (q_s ** (1.0 / (1.21 + 2.3 / l_ratio)))
    return y_f, y_s, q_s


# Slip-layer thickness [mm] of ISO 6336-3 over the yield strength [MPa]: structural and through-hardened steel
_SLIP_LAYER_MM = ((300.0, 0.0833), (400.0, 0.0445), (500.0, 0.0281), (600.0, 0.0194), (800.0, 0.0064), (1000.0, 0.0014))


def _slip_layer_mm(mat: GearMaterial) -> float:
    if mat.heat_treatment == "nitrided":
        return 0.1005
    if mat.heat_treatment in ("case_carburised", "induction_hardened"):
        return 0.0030
    strength = min(max(mat.yield_strength_MPa, 300.0), 1000.0)
    (s0, t0), (s1, t1) = next(pair for pair in zip(_SLIP_LAYER_MM, _SLIP_LAYER_MM[1:]) if strength <= pair[1][0])
    return t0 * (t1 / t0) ** ((strength - s0) / (s1 - s0))


def _bending_relative_factors(
    mat: GearMaterial,
    gear_spec: GearSpec,
    q_s: float,
) -> Tuple[float, float, float, float]:
    """Return (Y_B, Y_drelT, Y_RrelT, Y_X) per ISO 6336-3 cl. 9-12."""
    # Y_B (cl. 9): rim thickness factor
    h_t = (gear_spec.ha_star + gear_spec.hf_star) * gear_spec.m_n_mm
    if gear_spec.rim_thickness_mm is None:
        y_b = 1.0
    elif gear_spec.is_internal:
        y_b = max(1.15 * math.log(8.324 / max(gear_spec.rim_thickness_mm / gear_spec.m_n_mm, 1.75)), 1.0)
    else:
        m_b = gear_spec.rim_thickness_mm / max(h_t, 1e-6)
        if m_b >= 1.2:
            y_b = 1.0
        else:
            y_b = max(1.6 * math.log(2.242 / max(m_b, 0.5)), 1.0)

    # Y_drelT (cl. 10 Method B): slip layer and relative stress gradient 0.2 (1 + 2 q_s) against the test gear (q_sT = 2.5)
    ht_type = mat.heat_treatment
    slip = _slip_layer_mm(mat)
    y_drel_t = (1.0 + math.sqrt(0.2 * slip * (1.0 + 2.0 * q_s))) / (1.0 + math.sqrt(1.2 * slip))

    # Y_RrelT (cl. 11 Method B): surface roughness factor, 1 at the roughness of the test gear (10 um)
    rz = max(float(gear_spec.Rz_root_um), 0.1)
    if ht_type == "nitrided":
        y_rrel_t = 1.025 if rz < 1.0 else 4.299 - 3.256 * (rz + 1.0) ** 0.0058
    elif ht_type == "normalized":
        y_rrel_t = 1.070 if rz < 1.0 else 5.306 - 4.203 * (rz + 1.0) ** 0.01
    else:
        y_rrel_t = 1.120 if rz < 1.0 else max(1.674 - 0.529 * (rz + 1.0) ** 0.1, 0.70)

    # Y_X (cl. 12): size factor
    m_n = gear_spec.m_n_mm
    if m_n <= 5.0:
        y_x = 1.0
    elif ht_type in ("case_carburised", "induction_hardened", "nitrided"):
        y_x = max(1.05 - 0.01 * m_n, 0.80)
    else:
        y_x = max(1.03 - 0.006 * m_n, 0.85)

    return y_b, y_drel_t, y_rrel_t, y_x


def rate_pair_iso6336(
    *,
    mesh_name: str,
    pair_geom: PairGeometryResult,
    gear1_spec: GearSpec,
    gear2_spec: GearSpec,
    mesh_forces: MeshForces,
    n1_rel_rpm: float,
    lubricant: GearLubricant,
    temp_C: float = 70.0,
    cycles_1: float = 5.0e7,
    cycles_2: float = 5.0e7,
    K_A: float = 1.0,
    f_ma_um: Optional[float] = None,
    f_sh_um: Optional[float] = None,
    gear1_is_planet_idler: bool = False,
    gear2_is_planet_idler: bool = False,
    shaper_cutter_z0: Optional[int] = None,
    min_S_H: float = 1.1,
    min_S_F: float = 1.5,
    allow_zero_backlash: bool = False,
) -> PairRatingResult:
    """Rate a meshing gear pair per ISO 6336-1/-2/-3 with lubricant factors."""
    for spec, dim in ((gear1_spec, pair_geom.gear1), (gear2_spec, pair_geom.gear2)):
        if spec.z != dim.z or spec.is_internal != dim.is_internal or not math.isclose(spec.m_n_mm, dim.m_n_mm, rel_tol=1e-12):
            raise ValueError("Rating specifications must match solved tooth counts, module and internal identity")
    gear1_spec = gear1_spec.with_x(pair_geom.gear1.x)
    gear2_spec = gear2_spec.with_x(pair_geom.gear2.x)
    mat1 = get_gear_material(gear1_spec.material_name)
    mat2 = get_gear_material(gear2_spec.material_name)
    g1, g2 = pair_geom.gear1, pair_geom.gear2
    b_eff = min(gear1_spec.b_mm, gear2_spec.b_mm)

    lf = compute_iso6336_load_factors(
        pair_geom=pair_geom,
        mesh_forces=mesh_forces,
        gear1_spec=gear1_spec,
        gear2_spec=gear2_spec,
        n1_rel_rpm=n1_rel_rpm,
        K_A=K_A,
        f_ma_um=f_ma_um,
        f_sh_um=f_sh_um,
        E1_MPa=mat1.E_MPa,
        E2_MPa=mat2.E_MPa,
        rho1_kg_m3=mat1.density_kg_m3,
        rho2_kg_m3=mat2.density_kg_m3,
    )

    lube_res = evaluate_mesh_lubrication(
        pair_geom=pair_geom,
        lubricant=lubricant,
        temp_C=temp_C,
        pitch_velocity_m_s=mesh_forces.pitch_line_velocity_m_s,
        F_n_N=mesh_forces.F_n_N,
        b_eff_mm=b_eff,
        sigma_Hlim_MPa=min(mat1.sigma_Hlim_MPa, mat2.sigma_Hlim_MPa),
        E1_MPa=mat1.E_MPa,
        nu1=mat1.nu,
        E2_MPa=mat2.E_MPa,
        nu2=mat2.nu,
        Ra1_um=gear1_spec.Ra_flank_um,
        Ra2_um=gear2_spec.Ra_flank_um,
        Rz1_um=gear1_spec.Rz_flank_um,
        Rz2_um=gear2_spec.Rz_flank_um,
    )

    # ISO 6336-1 domain checks & functional clearance check
    domain_flags: List[str] = []
    domain_missing: List[str] = []
    domain_unsupported = False
    if not pair_geom.valid_mesh:
        domain_unsupported = True
        domain_flags.append("invalid_mesh_geometry_outside_iso6336_domain")
    if not (15.0 <= gear1_spec.alpha_n_deg <= 25.0):
        domain_unsupported = True
        domain_flags.append("pressure_angle_outside_iso6336_1_domain_15_25_deg")
    if abs(gear1_spec.beta_deg) > 30.0:
        domain_unsupported = True
        domain_flags.append("helix_angle_above_iso6336_1_limit_30_deg")
    if not (1.0 <= pair_geom.epsilon_alpha <= 2.5):
        domain_unsupported = True
        domain_flags.append("contact_ratio_outside_iso6336_1_domain_1.0_2.5")
    zero_backlash_unsafe = (pair_geom.circumferential_backlash_mm <= 0.0) and (not allow_zero_backlash)
    if zero_backlash_unsafe:
        domain_flags.append("zero_operating_backlash_jamming_risk")
        domain_missing.append("positive_tooth_thickness_allowance_mm")

    # ISO 6336-2 common factors
    awt = math.radians(pair_geom.alpha_wt_deg)
    at = math.radians(g1.alpha_t_deg)
    bb = math.radians(abs(g1.beta_b_deg))
    beta = math.radians(abs(g1.beta_deg))

    z_h = math.sqrt((2.0 * math.cos(bb) * math.cos(awt)) / ((math.cos(at) ** 2) * math.sin(awt)))
    z_e = math.sqrt(1.0 / (math.pi * ((1.0 - mat1.nu ** 2) / mat1.E_MPa + (1.0 - mat2.nu ** 2) / mat2.E_MPa)))
    ea, eb = pair_geom.epsilon_alpha, pair_geom.epsilon_beta
    if eb <= 0.0:
        z_eps = math.sqrt((4.0 - ea) / 3.0)
    elif eb < 1.0:
        z_eps = math.sqrt(((4.0 - ea) / 3.0) * (1.0 - eb) + eb / ea)
    else:
        z_eps = math.sqrt(1.0 / ea)
    z_beta = 1.0 / math.sqrt(max(math.cos(beta), 1.0e-9))  # ISO 6336-2:2019 cl. 9

    # Single-pair tooth contact factors Z_B and Z_D (Method B, cl. 6.3): spur M1 and M2, linear in epsilon_beta up to
    # sqrt(f_ZCa) at full overlap. f_ZCa of the 2019 edition: 1.2 without flank modification, 1.07 with relief at both
    # ends of the path of contact; 1.0 needs a load distribution program and is not claimed here.
    t1_tan = math.sqrt(max((g1.d_a_mm / g1.d_b_mm) ** 2 - 1.0, 0.0))
    t2_tan = math.sqrt(max((g2.d_a_mm / g2.d_b_mm) ** 2 - 1.0, 0.0))
    if pair_geom.is_internal_mesh:
        d1_in = t1_tan - 2.0 * math.pi / g1.z
        d2_in = t2_tan + (ea - 1.0) * 2.0 * math.pi / g2.z
        m1 = math.tan(awt) / math.sqrt(max(d1_in * d2_in, 1e-6))
        m2 = 1.0
    else:
        d1_in = t1_tan - 2.0 * math.pi / g1.z
        d2_in = t2_tan - (ea - 1.0) * 2.0 * math.pi / g2.z
        m1 = math.tan(awt) / math.sqrt(max(d1_in * d2_in, 1e-6))
        d2_in_b = t2_tan - 2.0 * math.pi / g2.z
        d1_in_b = t1_tan - (ea - 1.0) * 2.0 * math.pi / g1.z
        m2 = math.tan(awt) / math.sqrt(max(d2_in_b * d1_in_b, 1e-6))
    relieved = all(a.tip_relief_um > 0.0 or b.root_relief_um > 0.0
                   for a, b in ((gear1_spec, gear2_spec), (gear2_spec, gear1_spec)))
    z_full, overlap = math.sqrt(1.07 if relieved else 1.2), min(eb, 1.0)
    z_b, z_d = (max(1.0, m + overlap * (z_full - m)) for m in (m1, m2))

    u = pair_geom.u_ratio
    u_term = ((u - 1.0) / u) if pair_geom.is_internal_mesh else ((u + 1.0) / u)
    # Note: worst-branch F_t for strength rating includes K_gamma inside mesh_forces.F_t_N * K_gamma!
    sigma_h0 = z_h * z_e * z_eps * z_beta * math.sqrt(
        (mesh_forces.F_t_N / (g1.d_mm * b_eff)) * u_term
    )
    k_h_tot = math.sqrt(lf.K_A * lf.K_gamma * lf.K_v * lf.K_Hbeta * lf.K_Halpha)
    sigma_h1 = z_b * sigma_h0 * k_h_tot
    sigma_h2 = z_d * sigma_h0 * k_h_tot

    beta_y = min(abs(gear1_spec.beta_deg), 30.0)                                       # ISO 6336-3:2019 formula (66)
    y_beta = (1.0 - min(eb, 1.0) * beta_y / 120.0) / math.cos(math.radians(beta_y)) ** 3
    epsilon_alphan = ea / (math.cos(bb) ** 2)

    def _rate_member(
        name: str,
        spec: GearSpec,
        dim: GearDimensions,
        mat: GearMaterial,
        z_bd: float,
        sigma_h: float,
        cycles: float,
        is_planet_idler: bool,
    ) -> MemberRatingResult:
        y_dt = 1.0
        if max(gear1_spec.accuracy_grade, gear2_spec.accuracy_grade) <= 4 and epsilon_alphan > 2.05:
            y_dt = 0.7 if epsilon_alphan > 2.5 else 2.366 - 0.666 * epsilon_alphan
        m_flags = list(domain_flags)
        m_missing: List[str] = list(lf.missing_inputs) + list(domain_missing)
        simpl: List[str] = ["Z_W=1.0", "Z_X=1.0"]
        m_flags.append("simplified:Z_W=1.0")
        m_flags.append("simplified:Z_X=1.0")
        if lf.missing_inputs:
            m_flags.append("simplified:estimated_misalignment_f_ma")

        z_w, z_x = 1.0, 1.0
        z_nt = mat.z_nt(cycles)
        sigma_hg = mat.sigma_Hlim_MPa * z_nt * lube_res.Z_L * lube_res.Z_v * lube_res.Z_R * z_w * z_x
        s_h = sigma_hg / max(sigma_h, 1e-9)

        h_t = (spec.ha_star + spec.hf_star) * spec.m_n_mm
        thin_rim_unsupported = False
        if spec.rim_thickness_mm is not None:
            if (not spec.is_internal and spec.rim_thickness_mm <= 0.5 * h_t) or (
                spec.is_internal and spec.rim_thickness_mm <= 1.75 * spec.m_n_mm
            ):
                thin_rim_unsupported = True
                m_flags.append("rim_thickness_below_iso6336_3_scope")
                m_missing.append("FEA_thin_rim_bending_verification")
            elif spec.bore_diameter_mm is not None and not spec.is_internal and spec.rim_thickness_mm < 1.2 * h_t:
                m_flags.append("bored_rim_thin_Y_B_applied")        # a BORED external gear whose wall under the root is under 1.2 x tooth height: the rim factor Y_B > 1 is in the rating, said

        if spec.is_internal:
            y_f, y_s, q_s = _internal_rack_approx_yf_ys(spec)
            simpl.append("internal_rack_approximation")
            m_flags.append("simplified:internal_rack_approximation")
            # Internal tooth-root bending per ISO 6336-3:2019 cl. 6.2.5 is not implemented;
            # providing shaper_cutter_z0 alone does not turn the rack approximation into a valid rating.
            if shaper_cutter_z0 is None:
                m_missing.extend(["shaper_cutter_z0", "shaper_cutter_x0"])
            m_missing.append("ISO6336-3:2019 cl.6.2.5 cutter tables")
            bend_state: ValidityState = "unsupported"
        else:
            y_f, y_s, q_s = _external_yf_ys_method_b(spec, dim, pair_geom, is_gear1=(name == "gear1" or not spec.is_internal))
            if epsilon_alphan >= 2.0:                                                      # f_epsilon <= 0.7071 in Y_F
                m_flags.append("root_load_shared_by_two_pairs_contact_ratio_above_2")
            bend_state = "unsupported" if (domain_unsupported or thin_rim_unsupported) else ("estimated" if m_missing else "valid")

        y_b, y_drel_t, y_rrel_t, y_x = _bending_relative_factors(mat, spec, q_s)
        y_st = 2.0
        y_nt = mat.y_nt(cycles)
        y_m = 0.7 if is_planet_idler else 1.0
        if is_planet_idler:
            m_flags.append("planet_alternating_root_bending_YM=0.7")

        sigma_f0 = (mesh_forces.F_t_N / (b_eff * spec.m_n_mm)) * y_f * y_s * y_beta * y_b * y_dt
        sigma_f = sigma_f0 * lf.K_A * lf.K_gamma * lf.K_v * lf.K_Fbeta * lf.K_Falpha
        sigma_fg = mat.sigma_Flim_MPa * y_st * y_nt * y_drel_t * y_rrel_t * y_x * y_m
        s_f = sigma_fg / max(sigma_f, 1e-9)

        if domain_unsupported or lube_res.state == "unsupported":
            pit_state: ValidityState = "unsupported"
            bend_state = "unsupported"
        elif zero_backlash_unsafe:
            pit_state = "failed"
            bend_state = "unsupported" if bend_state == "unsupported" else "failed"
        else:
            pit_state = "estimated"

        pit_passed = (pit_state not in ("unsupported", "failed")) and (s_h >= min_S_H)
        bend_passed = (bend_state not in ("unsupported", "failed")) and (s_f >= min_S_F)
        overall_state = worst_state([pit_state, bend_state])

        return MemberRatingResult(
            member_name=name,
            is_internal=spec.is_internal,
            is_planet_idler=is_planet_idler,
            Z_H=z_h,
            Z_E_sqrt_MPa=z_e,
            Z_epsilon=z_eps,
            Z_beta=z_beta,
            Z_B_or_D=z_bd,
            Z_L=lube_res.Z_L,
            Z_v=lube_res.Z_v,
            Z_R=lube_res.Z_R,
            Z_W=z_w,
            Z_X=z_x,
            Z_NT=z_nt,
            sigma_H0_MPa=sigma_h0,
            sigma_H_MPa=sigma_h,
            sigma_HG_MPa=sigma_hg,
            S_H=s_h,
            Y_F=y_f,
            Y_S=y_s,
            Y_beta=y_beta,
            Y_B=y_b,
            Y_DT=y_dt,
            Y_ST=y_st,
            Y_drelT=y_drel_t,
            Y_RrelT=y_rrel_t,
            Y_X=y_x,
            Y_NT=y_nt,
            Y_M_alternating=y_m,
            sigma_F0_MPa=sigma_f0,
            sigma_F_MPa=sigma_f,
            sigma_FG_MPa=sigma_fg,
            S_F=(None if bend_state == "unsupported" else s_f),
            pitting_state=pit_state,
            bending_state=bend_state,
            pitting_passed=pit_passed,
            bending_passed=bend_passed,
            state=overall_state,
            applicability_evidence={
                "life_cycles": cycles,
                "Y_DT_pair_accuracy_grade": max(gear1_spec.accuracy_grade, gear2_spec.accuracy_grade),
                "pitting_edition": "ISO 6336-2:2019 Method B (Z_beta = 1/sqrt(cos beta))",
                "Z_L_formula": lube_res.applicability_evidence.get(
                    "Z_L_formula", "ISO 6336-2:2019 (134 / nu_40)"
                ),
                "bending_edition": (
                    "ISO 6336-3:2019 internal rack approx (unsupported)"
                    if spec.is_internal
                    else "ISO 6336-3:2019 Method B"
                ),
                "cycles_evaluated": cycles,
            },
            missing_inputs=sorted(set(m_missing)),
            simplified_factors=simpl,
            flags=sorted(set(m_flags)),
        )

    r1 = _rate_member("gear1", gear1_spec, g1, mat1, z_b, sigma_h1, cycles_1, gear1_is_planet_idler)
    r2 = _rate_member("gear2", gear2_spec, g2, mat2, z_d, sigma_h2, cycles_2, gear2_is_planet_idler)

    min_sh = min(r1.S_H, r2.S_H)
    sfs = [v for v in (r1.S_F, r2.S_F) if v is not None]
    min_sf = min(sfs) if (r1.bending_state != "unsupported" and r2.bending_state != "unsupported" and sfs) else None

    overall_state = worst_state([r1.state, r2.state, lf.state, lube_res.state])
    passed = (
        r1.pitting_passed
        and r2.pitting_passed
        and r1.bending_passed
        and r2.bending_passed
        and overall_state not in ("unsupported", "failed")
    )

    all_flags = sorted(set(lf.flags + lube_res.flags + r1.flags + r2.flags))
    all_missing = sorted(set(lf.missing_inputs + lube_res.missing_inputs + r1.missing_inputs + r2.missing_inputs))

    return PairRatingResult(
        mesh_name=mesh_name,
        load_factors=lf,
        lubrication=lube_res,
        gear1_rating=r1,
        gear2_rating=r2,
        min_S_H=min_sh,
        min_S_F=min_sf,
        passed=passed,
        state=overall_state,
        applicability_evidence={
            "iso_edition": "ISO 6336-1/-2/-3:2019 Method B/C (Z_beta = 1/sqrt(cos beta))",
            "Z_L_formula": lube_res.applicability_evidence.get(
                "Z_L_formula", "ISO 6336-2:2019 (134 / nu_40)"
            ),
            "gear1_state": r1.state,
            "gear2_state": r2.state,
            "load_factors_state": lf.state,
        },
        missing_inputs=all_missing,
        flags=all_flags,
    )


def miner_damage_from_cycles(
    *,
    target_name: str,
    bins: Sequence[Tuple[float, float]],    # (n_cycles_i, N_capacity_i)
    block_hours: float,
    mechanism: str = "generic_miner",
    upstream_states: Optional[Sequence[ValidityState]] = None,
    upstream_flags: Sequence[str] = (),
    upstream_missing: Sequence[str] = (),
) -> MinerDamageResult:
    """Pure Palmgren-Miner cumulative damage D = sum(n_i / N_i) and block life t_b / D."""
    if not bins:
        raise ValueError("Miner bins must be non-empty")
    if not math.isfinite(float(block_hours)) or float(block_hours) < 0.0:
        raise ValueError(f"block_hours must be finite and >= 0, got {block_hours!r}")
    damages: List[Optional[float]] = []
    capacity_missing = False
    tot_cycles = 0.0
    for n_i, cap_i in bins:
        if not math.isfinite(float(n_i)) or float(n_i) < 0.0:
            raise ValueError(f"Bin cycle count n_i must be finite and >= 0, got {n_i!r}")
        n_val = float(n_i)
        tot_cycles += n_val
        if cap_i is None:
            capacity_missing = True
            damages.append(None)
        elif cap_i == math.inf:
            damages.append(0.0)
        elif not math.isfinite(float(cap_i)) or float(cap_i) <= 0.0:
            raise ValueError(f"Capacity N_i must be > 0 or inf, got {cap_i}")
        else:
            damages.append(n_val / float(cap_i))

    # Use sorted math.fsum so cumulative Miner damage D is strictly invariant to bin permutation
    d_tot = math.fsum(sorted(d for d in damages if d is not None))
    t_b = math.fsum(sorted([float(block_hours)]))
    flags: List[str] = list(dict.fromkeys(upstream_flags))
    missing: List[str] = list(dict.fromkeys(upstream_missing))
    res_state: ValidityState = worst_state(list(upstream_states)) if upstream_states else "valid"

    if capacity_missing:
        res_state = worst_state([res_state, "unsupported"])
        flags.append("missing_fatigue_capacity")
        missing.append("fatigue_capacity_cycles")

    if res_state in ("unsupported", "failed"):
        life_h: Optional[float] = None
        if "upstream_rating_or_geometry_not_valid" not in flags:
            flags.append("upstream_rating_or_geometry_not_valid")
    elif d_tot <= 0.0:
        life_h = None
        flags.append("zero_fatigue_damage_under_miner_model")
    else:
        life_h = t_b / d_tot

    return MinerDamageResult(
        target_name=target_name,
        mechanism=mechanism,
        total_block_hours=t_b,
        total_cycles_in_block=tot_cycles,
        damage_D=None if capacity_missing else d_tot,
        predicted_life_hours=life_h,
        bin_damages=damages,
        state=res_state,
        applicability_evidence={"n_bins": len(bins), "block_hours": t_b},
        missing_inputs=missing,
        flags=flags,
    )


def evaluate_gear_miner_spectrum(
    *,
    target_name: str,
    material: GearMaterial,
    bins: Sequence[Tuple[float, float, float]],  # (stress_MPa, cycles_per_min, duration_h)
    mechanism: str = "bending_root",              # "bending_root" | "pitting_flank"
    allowable_factor: float = 1.0,
    allowable_factors: Optional[Sequence[float]] = None,
    upstream_states: Optional[Sequence[ValidityState]] = None,
    upstream_flags: Sequence[str] = (),
    upstream_missing: Sequence[str] = (),
) -> MinerDamageResult:
    """Evaluate ISO 6336-6 Miner cumulative damage from stress/cycles-per-min/duration bins."""
    if not bins:
        raise ValueError("Spectrum bins must be non-empty")
    if allowable_factors is not None and len(allowable_factors) != len(bins):
        raise ValueError("allowable_factors length must match bins length")
    cycle_pairs: List[Tuple[float, Optional[float]]] = []
    out_of_range_bins = []
    durations: List[float] = []
    for idx, (stress_mpa, cpm, dt_h) in enumerate(bins):
        s_val = float(stress_mpa)
        cpm_val = float(cpm)
        dt_val = float(dt_h)
        if not (math.isfinite(s_val) and math.isfinite(cpm_val) and math.isfinite(dt_val)):
            raise ValueError(f"Spectrum bin {idx} contains non-finite values: {(stress_mpa, cpm, dt_h)!r}")
        if s_val < 0.0 or dt_val < 0.0:
            raise ValueError(f"Spectrum bin {idx} stress and duration must be >= 0, got {(stress_mpa, dt_h)!r}")
        fac = float(allowable_factors[idx]) if allowable_factors is not None else float(allowable_factor)
        if not math.isfinite(fac) or fac <= 0.0:
            raise ValueError(f"allowable_factor must be finite and > 0, got {fac!r}")
        n_i = 60.0 * abs(cpm_val) * dt_val
        durations.append(dt_val)
        if mechanism == "bending_root":
            cap = material.cycles_for_bending_stress(s_val, allowable_factor=fac)
        elif mechanism == "pitting_flank":
            cap = material.cycles_for_contact_stress(s_val, allowable_factor=fac)
        else:
            raise ValueError(f"Unknown mechanism {mechanism!r}")
        if cap is None: out_of_range_bins.append(idx)
        cycle_pairs.append((n_i, cap))
    tot_h = math.fsum(sorted(durations))

    res = miner_damage_from_cycles(
        target_name=target_name,
        bins=cycle_pairs,
        block_hours=tot_h,
        mechanism=mechanism,
        upstream_states=upstream_states,
        upstream_flags=upstream_flags,
        upstream_missing=upstream_missing,
    )
    if out_of_range_bins:
        res.flags.append("stress_above_static_plateau_outside_SN_domain")
        res.applicability_evidence["outside_SN_domain_bins"] = out_of_range_bins
    res.applicability_evidence["material"] = material.name
    res.applicability_evidence["allowable_factor"] = (
        "per_bin" if allowable_factors is not None else allowable_factor
    )
    return res
