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

/** Below which limit the lowest factor lies, and how much of the part does: the
 *  strength itself when it is reached anywhere, else the required factor.
 *  Null when nothing is below, or on an answer stored before it was counted. */
export function belowLimit<T extends { limit: number; elements: number }>(rows?: T[] | null): T | null {
  const hit = (rows ?? []).filter((r) => r.elements > 0);
  return hit.length ? hit.reduce((a, b) => (b.limit < a.limit ? b : a)) : null;
}

/** An area in mm2 with enough digits for a contact point and no more. */
export const areaText = (mm2: number) => (mm2 >= 100 ? mm2.toFixed(0) : mm2 >= 0.001 ? String(Number(mm2.toPrecision(2))) : '<0.001');
