// The machine's 3-D end-effect applied to a run summary - ONE function for every panel that draws the Configure tiles
// (the Electromagnetic tab's card and the stored point's panel), so the same run reads the same number in both.
//
// Flux-proportional numbers are rescaled by k_flux, the torque numbers (torque, rotor power, the densities, Kt, Km) by the MEASURED
// k_T when this machine has one, else by k_flux.  k_flux is the factor of the flux LINKED BY THE COILS when the server knows it for
// the sheet (`end3d.k_flux_applied` = 'k_link'), else the mean gap field inside the stack, which reads 1 to 4 % low (2026-12-24).  Losses are kept 2-D (conservative: the true efficiency sits at or above the
// shown one); ratios (ripple, koefs, saturation droop) are k-invariant and stay untouched.  KV = rpm/V rises as V falls.
// Pure: no React, no fetch.  Moved out of SummaryTable.tsx unchanged (owner 2026-09-30 for the factors, 2026-09-13 for the delta
// line values); the battery-charge block stays there because only that card has one.

/** The summary fields the correction reads and rewrites (every one optional: a field the run lacks is left as it is). */
export interface Apply3dFields {
  /** "fe_on_shaft_k3d_v1": the server already put the torque factor into the shaft-side numbers (lib/shaftConvention.ts) */
  shaft_convention?: string | null;
  /** set on the OUTPUT of apply3dToSummary (the factor it applied): a second call returns the summary unchanged */
  _apply3d_k?: number | null;
  /** ... and the factor its LOADED voltages took (loadedVoltageK) */
  _apply3d_kv?: number | null;
  rpm?: number | null;
  I_winding_rms_A?: number | null;
  gamma_deg?: number | null;
  R_phase_ohm?: number | null;
  Lq_chord_mH?: number | null;
  Lq_mH?: number | null;
  star_delta?: string | null;
  T_em_avg_Nm?: number | null;
  P_mech_W?: number | null;
  P_loss_total_W?: number | null;
  efficiency?: number | null;
  torque_per_mass_Nm_kg?: number | null;
  power_per_mass_W_kg?: number | null;
  torque_per_mass_full_Nm_kg?: number | null;
  power_per_mass_full_W_kg?: number | null;
  V_phase_peak_V?: number | null;
  V_phase_rms_V?: number | null;
  V_line_peak_V?: number | null;
  V_line_rms_V?: number | null;
  V_line_peak_solved_V?: number | null;
  V_line_rms_solved_V?: number | null;
  V1_LL_V?: number | null;
  KV_rpm_per_V_line?: number | null;
  KV_noload_rpm_per_V_line?: number | null;
  psi_pm_Wb?: number | null;
  Km_Nm_sqrtW?: number | null;
  Km_per_mass_Nm_sqrtW_kg?: number | null;
  Km_per_mass_full_Nm_sqrtW_kg?: number | null;
  /** the summary's own direction of power ('generator' = mechanical power comes IN; the server quotes its numbers positive) */
  op_mode?: string | null;
  end3d?: { k_flux?: number | null; k_T?: number | null; k_flux_applied?: string | null } | null;
}

/** Which 3-D factor the torque numbers carry: the measured k_T, the flux linked by the coils, or the mean gap field. */
export type TorqueBasis3d = '3-D' | '3-D link' | '3-D flux';

/** True when the applied flux factor is that of the flux linked by the coils (twin of end3d_factors.is_linked). */
export const isLinkedFlux = (e3: { k_flux_applied?: unknown } | null | undefined): boolean => e3?.k_flux_applied === 'k_link';

export interface Apply3dFactors {
  /** the flux factor (KV, ψ_PM, and the magnets' part of a loaded voltage: loadedVoltageK); null = the machine has no 3-D factor */
  k: number | null;
  /** the torque factor: the measured k_T, else the flux factor */
  kq: number | null;
  /** which of the two the torque numbers carry */
  basis: TorqueBasis3d;
}

export function apply3dFactors(summary: Apply3dFields): Apply3dFactors {
  const k = summary.end3d?.k_flux ?? null;
  const kTraw = summary.end3d?.k_T;
  const kTmeas = kTraw != null && kTraw > 0.5 && kTraw <= 1.2 ? kTraw : null;
  return { k, kq: kTmeas ?? k, basis: kTmeas != null ? '3-D' : isLinkedFlux(summary.end3d) ? '3-D link' : '3-D flux' };
}

const fin = (v: unknown): number | null => {
  if (v == null || typeof v === 'boolean') return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
};

/** The 3-D factor of the LOADED voltage of this run, from the flux factor `k` (twin of voltage_3d.load_factor, 2026-12-24): the
 *  ends of a short stack take flux from the magnets, nothing from the resistive drop and nothing from the field of the winding,
 *  so k_v = |V - j (1 - k) E| / |V| with E the magnets' no-load voltage at this speed.  1 > k_v > k for a loaded motor, k at no
 *  load, and k itself when the summary lacks a number it needs. */
export function loadedVoltageK(s: Apply3dFields, k: number): number {
  const rpm = fin(s.rpm), kv0 = fin(s.KV_noload_rpm_per_V_line), psi = fin(s.psi_pm_Wb), vLL = fin(s.V1_LL_V);
  const amps = fin(s.I_winding_rms_A), gamma = fin(s.gamma_deg), ohm = fin(s.R_phase_ohm);
  const lq = fin(s.Lq_chord_mH) || fin(s.Lq_mH);
  if (!rpm || !kv0 || !psi || !vLL || rpm <= 0 || kv0 <= 0 || psi <= 0 || vLL <= 0) return k;
  if (amps == null || amps < 0 || (amps > 0 && (!lq || gamma == null))) return k;
  const root3 = String(s.star_delta ?? 'star').toLowerCase().startsWith('d') ? 1 : Math.sqrt(3);
  const v = vLL / root3, e = rpm / kv0 / root3, w = e / psi;
  const i = amps * Math.SQRT2, g = ((gamma ?? 0) * Math.PI) / 180;
  const vd = Math.abs(w * (lq ?? 0) * 1e-3 * i * Math.cos(g)) + (ohm ?? 0) * i * Math.abs(Math.sin(g));
  if (vd >= v) return k;
  return Math.hypot(vd, Math.sqrt(v * v - vd * vd) - (1 - k) * e) / v;
}

const mul = (v: number | null | undefined, f: number): number | null | undefined => (v != null ? v * f : v);

/** The marker of the shaft-side convention (src/motor_ai_sim/shaft_convention.py SHAFT_CONVENTION). */
export const SHAFT_CONVENTION = 'fe_on_shaft_k3d_v1';
/** True when the summary's shaft-side numbers already carry the torque factor and the core loss as a shaft load. */
export const isShaftConvention = (s: { shaft_convention?: string | null } | null | undefined): boolean =>
  !!s && s.shaft_convention === SHAFT_CONVENTION;

/** Efficiency on the scaled shaft power, the server's own arithmetic (simulation.py "WHICH WAY THE POWER FLOWS"): a MOTOR is
 *  P / (P + losses); a GENERATOR takes the mechanical power IN, so it is (P_in - losses) / P_in (0 when the input does not
 *  cover the losses).  The summary keeps its own value when the inputs are missing. */
function scaledEfficiency(summary: Apply3dFields, Pm: number | null | undefined): number | null | undefined {
  const L = summary.P_loss_total_W;
  if (Pm == null || Pm <= 0 || L == null || L <= 0) return summary.efficiency;
  if (summary.op_mode === 'generator') return Pm > Math.max(L, 1) ? (Pm - L) / Pm : 0;
  return Pm / (Pm + L);
}

/** The summary with the 3-D correction applied to its flux- and torque-proportional fields (the input when there is no factor). */
export function apply3dToSummary<T extends Apply3dFields>(summary: T): T {
  // idempotent: a summary this function already scaled is returned as it is (never 10 -> 9 -> 8.1 N*m)
  if (summary._apply3d_k != null) return summary;
  const { k, kq: kqRaw } = apply3dFactors(summary);
  if (k == null) return summary;
  const kq = kqRaw ?? k;
  const kv = loadedVoltageK(summary, k);
  const flux = {
    V_phase_peak_V: mul(summary.V_phase_peak_V, kv),
    V_phase_rms_V: mul(summary.V_phase_rms_V, kv),
    V_line_peak_V: mul(summary.V_line_peak_V, kv),
    V_line_rms_V: mul(summary.V_line_rms_V, kv),
    // the delta tiles read the SOLVER's line values - they move like every loaded voltage above
    V_line_peak_solved_V: mul(summary.V_line_peak_solved_V, kv),
    V_line_rms_solved_V: mul(summary.V_line_rms_solved_V, kv),
    V1_LL_V: mul(summary.V1_LL_V, kv),
    KV_rpm_per_V_line: summary.KV_rpm_per_V_line != null ? summary.KV_rpm_per_V_line / kv : summary.KV_rpm_per_V_line,
    KV_noload_rpm_per_V_line: summary.KV_noload_rpm_per_V_line != null
      ? summary.KV_noload_rpm_per_V_line / k : summary.KV_noload_rpm_per_V_line,
    psi_pm_Wb: mul(summary.psi_pm_Wb, k),
  };
  // THE SHAFT-SIDE CONVENTION (owner 2026-11-25): the server already applied the torque factor to the shaft power, the
  // efficiency, the per-mass figures, Kt and Km (field part only, the core loss on the shaft) - applying it again would
  // double it.  Only the 2-D field torque and the flux-proportional numbers are scaled here.
  if (isShaftConvention(summary)) {
    return { ...summary, T_em_avg_Nm: mul(summary.T_em_avg_Nm, kq), ...flux, _apply3d_k: k, _apply3d_kv: kv };
  }
  const Pm = summary.P_mech_W != null ? summary.P_mech_W * kq : summary.P_mech_W;
  return {
    ...summary,
    T_em_avg_Nm: mul(summary.T_em_avg_Nm, kq),
    P_mech_W: Pm,
    torque_per_mass_Nm_kg: mul(summary.torque_per_mass_Nm_kg, kq),
    power_per_mass_W_kg: mul(summary.power_per_mass_W_kg, kq),
    // the same torque factor on the per-mass figures over the FULL mass (the server's divisor, not ours)
    torque_per_mass_full_Nm_kg: mul(summary.torque_per_mass_full_Nm_kg, kq),
    power_per_mass_full_W_kg: mul(summary.power_per_mass_full_W_kg, kq),
    ...flux,
    // Km and Km/mass are NOT flux-scaled: they carry the torque factor, like the torque
    Km_Nm_sqrtW: mul(summary.Km_Nm_sqrtW, kq),
    Km_per_mass_Nm_sqrtW_kg: mul(summary.Km_per_mass_Nm_sqrtW_kg, kq),
    Km_per_mass_full_Nm_sqrtW_kg: mul(summary.Km_per_mass_full_Nm_sqrtW_kg, kq),
    efficiency: scaledEfficiency(summary, Pm),
    _apply3d_k: k, _apply3d_kv: kv,
  };
}
