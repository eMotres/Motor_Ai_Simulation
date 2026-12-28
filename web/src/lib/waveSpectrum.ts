/** The harmonics of a stored waveform.  Pure: `node --test` loads it. */

/** THD counts the orders 2 to 25, the chart shows every resolved one. */
export const THD_MAX_ORDER = 25;
export interface Spectrum { rows: { order: number; amp: number; pct: number }[]; v1: number; thd: number; thdLL: number }

/** DFT over the stored window: N samples are `periods` electrical periods, so harmonic h lies in bin h * periods.  The magnitudes of the phases are averaged: a balanced
 *  machine has the same spectrum in each, so the mean only takes numerical asymmetry out.  `thdLL` leaves out the triplen orders, which cancel between two phases of a star.
 *  A sample that is not a number (edges of the central difference in older stored runs) counts as 0. */
export function waveSpectrum(phases: readonly (readonly number[] | null | undefined)[], periods: number | null | undefined): Spectrum | null {
  const N = phases[0]?.length ?? 0, P = Math.max(1, Math.round(periods || 1)), hMax = Math.floor(N / (2 * P)) - 1;
  if (!N || hMax < 1) return null;
  const all = phases.filter((a): a is readonly number[] => a?.length === N), amp: number[] = [];
  for (let h = 1; h <= hMax; h++) {
    const w = (2 * Math.PI * h * P) / N; let sum = 0;
    for (const v of all) {
      let re = 0, im = 0;
      for (let n = 0; n < N; n++) { const x = Number.isFinite(v[n]) ? v[n] : 0; re += x * Math.cos(w * n); im -= x * Math.sin(w * n); }
      sum += (2 / N) * Math.hypot(re, im);
    }
    amp.push(sum / all.length);
  }
  const v1 = amp[0], off = v1 <= 1e-9;
  const thd = (use: (h: number) => boolean): number => (off ? 0 : (100 * Math.sqrt(amp.reduce((s, a, i) => s + (i > 0 && i < THD_MAX_ORDER && use(i + 1) ? a * a : 0), 0))) / v1);
  return { rows: amp.map((a, i) => ({ order: i + 1, amp: a, pct: off ? 0 : (100 * a) / v1 })), v1, thd: thd(() => true), thdLL: thd((h) => h % 3 !== 0) };
}
