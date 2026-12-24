/** The rotor's required safety factor and the colour of a factor on the page.
 *
 *  Owner 2026-10-25: rotor SF >= 3 (averaged).  `report.SF_ACCEPT` is the same
 *  number.  The table used to turn green at 1.5, so a rotor the report marks
 *  "not met" looked fine on the page. */
export const SF_ACCEPT = 3;

/** Red = the material's strength is reached, amber = below the required
 *  factor, green = the requirement is met. */
export function sfAccent(sf: number | null | undefined): string {
  if (sf === null || sf === undefined || !Number.isFinite(sf)) return 'var(--text-0)';
  if (sf < 1.0) return '#f87171';
  if (sf < SF_ACCEPT) return '#fbbf24';
  return '#4ade80';
}
