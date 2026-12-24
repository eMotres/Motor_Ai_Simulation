/**
 * What one percentage point of efficiency is worth on the baseline line of a run (optimiser objective "above baseline").
 *
 * F = [w_td (td - td_A) + w_eff (eff - eff_A)] / norm, efficiency as a fraction (routes/optimization.py): 0.01 of efficiency moves F as
 * much as 0.01 w_eff / w_td of torque per mass.  The cards showed the number of ONE motor (4.97 Nm/kg) for every motor.
 */
export function lineWeightText(line: { w_eff?: number | null; w_td?: number | null } | null | undefined): string | null {
  const e = Number(line?.w_eff ?? NaN), t = Number(line?.w_td ?? NaN);
  if (!Number.isFinite(e) || !Number.isFinite(t) || (e <= 0 && t <= 0)) return null;
  if (t <= 0) return 'on the line of this run only efficiency counts';
  if (e <= 0) return 'on the line of this run only torque per mass counts';
  const v = (0.01 * e) / t;
  return `on the line of this run 1 pp of efficiency counts as much as ${v >= 100 ? v.toFixed(0) : v.toPrecision(3)} Nm/kg`;
}
