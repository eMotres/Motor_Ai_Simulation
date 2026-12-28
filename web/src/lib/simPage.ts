/** What the Electromagnetic page says about a run (owner 2026-12-26).  Pure: `node --test` loads it. */
import type { EmTileSpec } from './emResultTiles.ts';

/** The steps an owner's final point needs (2026-11-17): below them the ripple reads 3-19 % low and is never called final. */
export const FINAL_STEPS = 96;

const num = (v: unknown): number | null => (v == null || v === '' || !Number.isFinite(Number(v)) ? null : Number(v));

/** Which of the two presets a finished run answers to, by the two numbers that define them for the reader; `null` = the run does not say. */
export function runPreset(steps: unknown, gapRows: unknown): 'optimization' | 'simulation' | 'custom' | null {
  const n = num(steps), g = num(gapRows);
  if (n == null) return null;
  if (n >= FINAL_STEPS && g === 2) return 'simulation';
  if (n === 48 && g === 1) return 'optimization';
  return g == null ? null : 'custom';
}

export const rippleNotFinal = (steps: unknown): boolean => { const n = num(steps); return n != null && n < FINAL_STEPS; };

/** "about 10 min" as a number and a unit; seconds below 90 s. */
export function roughTime(seconds: number): { n: number; unit: 's' | 'min' | 'h' } | null {
  if (!(seconds > 0) || !Number.isFinite(seconds)) return null;
  if (seconds < 90) return { n: Math.max(1, Math.round(seconds)), unit: 's' };
  if (seconds < 5400) return { n: Math.round(seconds / 60), unit: 'min' };
  return { n: Math.round(seconds / 360) / 10, unit: 'h' };
}

/** A Br loss worth a look at once stands in the head of the result (owner's limit: 2 %; shown from above half of it, or when the limit itself is broken). */
export const BR_LOSS_SHOWN_PCT = 1;
export const brLossInHead = (t: Pick<EmTileSpec, 'value' | 'level'>): 'warning' | 'error' | null =>
  t.level === 'bad' ? 'error' : typeof t.value === 'number' && t.value > BR_LOSS_SHOWN_PCT ? 'warning' : null;

const LOSS_IDS = { copperLoss: 'copper', ironLoss: 'iron', magnetLoss: 'magnets', shaftLoss: 'shaft', sleeveLoss: 'sleeve', bearings: 'bearings', windage: 'windage' } as const;
type LossKey = (typeof LOSS_IDS)[keyof typeof LOSS_IDS];

/** The bars of the loss card: the loss figures the run states, largest first; a term of 0 or an unknown one is left out. */
export function lossBars(tiles: EmTileSpec[]): { key: LossKey; w: number; tile: EmTileSpec }[] {
  return tiles.filter((t) => t.id in LOSS_IDS && t.value != null && t.value > 0)
    .map((tile) => ({ key: LOSS_IDS[tile.id as keyof typeof LOSS_IDS], w: tile.value as number, tile })).sort((a, b) => b.w - a.w);
}

/** When the run was made: the hour for a run of today, the date and the hour otherwise; nothing for an unreadable stamp. */
export function runTime(iso: string, locale: string, today: (time: string) => string, now: Date = new Date()): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const time = d.toLocaleTimeString(locale, { hour: '2-digit', minute: '2-digit', hour12: false });
  return d.toDateString() === now.toDateString() ? today(time)
    : `${d.toLocaleDateString(locale, { day: 'numeric', month: 'short', ...(d.getFullYear() === now.getFullYear() ? {} : { year: 'numeric' }) })} ${time}`;
}

/** The chart of the page: one at a time from a list (owner 2026-12-28); the last four only where the run has them. */
export const CHART_IDS = ['torque', 'currents', 'phaseV', 'lineV', 'losses', 'excitation', 'carrier', 'dcLink', 'dcVolt'] as const;
export type ChartId = (typeof CHART_IDS)[number];
