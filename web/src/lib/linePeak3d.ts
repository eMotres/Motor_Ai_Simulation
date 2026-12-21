/** THE line-to-line peak voltage a reader is shown: 3-D corrected exactly once (owner 2026-12-15; server
 *  `voltage_3d.py`).  The server sends it beside each duty as `v_ll_peak` ({v, basis, k}) in `GET /api/family/tree` and the
 *  project sim view.  Without it (an older payload) the stored result is read with the same rule: a result stamped with
 *  `end3d_k` was saved WITH that factor (ActiveFamilyStrip multiplies before saving), an unstamped one is the 2-D value. */

export type PeakBasis = '3d' | '2d';
export interface ShownPeak { v: number | null; basis: PeakBasis | null }

/** the open band of factors the server accepts (end3d_factors.FACTOR_BAND) */
const FACTOR_LO = 0.5, FACTOR_HI = 1.5;

const fin = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null);

export const stampOf = (result: { end3d_k?: number | null } | null | undefined): number | null => {
  const k = fin(result?.end3d_k);
  return k !== null && k > FACTOR_LO && k < FACTOR_HI ? k : null;
};

export interface PeakDuty {
  v_ll_peak?: { v?: number | null; basis?: string | null } | null;
  result?: { v_ll_peak_v?: number | null; end3d_k?: number | null } | null;
}

export function shownLinePeak(d: PeakDuty | null | undefined): ShownPeak {
  const served = d?.v_ll_peak;
  const sv = fin(served?.v);
  if (sv !== null) return { v: sv, basis: served?.basis === '2d' ? '2d' : '3d' };
  const rv = fin(d?.result?.v_ll_peak_v);
  if (rv === null) return { v: null, basis: null };
  return { v: rv, basis: stampOf(d?.result) !== null ? '3d' : '2d' };
}

/** The stored result split into its 2-D value and the factor already in it, for a summary that applies the factor itself
 *  (the Simulation card's 3-D toggle): `v2d` = stored / end3d_k when stamped, else the stored value with `k` null. */
export function stored2d(v: unknown, result: { end3d_k?: number | null } | null | undefined): { v2d: number | null; k: number | null } {
  const x = fin(typeof v === 'string' ? Number(v) : v);
  const k = stampOf(result);
  if (x === null) return { v2d: null, k };
  return { v2d: k !== null ? x / k : x, k };
}
