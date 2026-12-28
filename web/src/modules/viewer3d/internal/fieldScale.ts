// The scales of a field picture: the types every field output carries (FieldScale, FieldProbeData), the five scale makers and the value -> 0..1 map.
// Moved out of components/simulation/fieldView.ts with the field map viewer (stage 4); fieldView.ts re-exports every name, so no host changed.

import { N_BANDS } from './fieldColour.ts';

// ── scale ─────────────────────────────────────────────────────────────────
export type Mapping = 'linear' | 'log' | 'rank' | 'edges' | 'power';

export interface FieldScale {
  vmin: number;
  vmax: number;
  unit: string;
  bands: number;
  mapping: Mapping;
  /** 'edges' mapping: the bands+1 fixed band edges, ascending, display units. */
  edges?: number[];
  /** Display-unit value at band edge k (0…bands) — what the legend prints. */
  edge: (k: number) => number;
  fmt: (v: number) => string;
  /** One line saying what the colours mean, printed under the view. */
  note: string;
  /** 'power' mapping: t = ((v - vmin) / (vmax - vmin)) ** gamma. */
  gamma?: number;
  /** Draw a smooth ramp (no bands); `bands` then only sets the legend ticks. */
  continuous?: boolean;
}

/** Per drawn triangle: centroid in DISPLAY mm and the value in DISPLAY units.
 *  Feeds the value-at-cursor readout the shared viewer prints in its header —
 *  the picture can be read as numbers, not only as colours (user 2026-09-06). */
export interface FieldProbeData {
  cx: Float32Array;
  cy: Float32Array;
  val: Float32Array;
  /** RAW class tag per drawn triangle (an EM domain id, a mechanical part id).
   *  Not the dense remap: the HOST owns the names, and it names its own tags.
   *  User 2026-09-06: "highlight the points of maximum deformations, stresses
   *  and fields" — a peak that does not say WHICH part it is in is half an answer. */
  cls?: Int32Array;
}

export const pctl = (arr: ArrayLike<number>, p: number): number => {
  if (!arr.length) return 0;
  const a = Float64Array.from(arr as any).sort();
  const i = Math.max(0, Math.min(a.length - 1,
    Math.floor((p / 100) * (a.length - 1))));
  return a[i];
};

export const fmt2 = (v: number) => v.toFixed(2);
export const fmt0 = (v: number) => v.toFixed(0);
/** Significant-figure-ish formatter: 2 decimals under 10, 1 under 100, none
 *  above.  Lived as a private `fmtMPa` inside the mechanical adapter until
 *  2026-09-06 — the user asked that the stress/strain views be drawn "the
 *  same way as B — one consistent style everywhere", and two copies of the number formatter is
 *  exactly how two views start printing the same value differently. */
export const fmtAuto = (v: number): string => {
  const a = Math.abs(v);
  return a >= 100 ? v.toFixed(0) : a >= 10 ? v.toFixed(1) : v.toFixed(2);
};
/** Numbers for a scale up to `top`: enough digits that its steps differ (0.08 T needs three, not two). */
export const fmtFor = (top: number) => (v: number): string => (Math.abs(top) >= 1 || !top ? fmtAuto(v) : v.toFixed(Math.min(6, 2 - Math.floor(Math.log10(Math.abs(top)) + 1e-9))));
export const fmtSI = (v: number) => {
  const a = Math.abs(v);
  return a >= 1e9 ? `${(v / 1e9).toFixed(1)}G`
       : a >= 1e6 ? `${(v / 1e6).toFixed(1)}M`
       : a >= 1e3 ? `${(v / 1e3).toFixed(0)}k`
       : v.toFixed(a < 10 ? 1 : 0);
};

/** The FLOOR of a colour scale: the field's own minimum, not zero.
 *
 *  User 2026-09-07: "why does the scale start from zero — it needs to be built from the minimum everywhere".
 *  A bar that starts at 0 for a field that lives between 1.5 and 8 spends a
 *  fifth of the palette on values nobody has; starting at the minimum gives the
 *  whole palette to the range that exists.  Non-finite values are skipped; an
 *  empty field floors at 0. */
export function floorOf(values: ArrayLike<number>): number {
  let m = Infinity;
  for (let i = 0; i < values.length; i++) {
    const v = values[i];
    if (Number.isFinite(v) && v < m) m = v;
  }
  return Number.isFinite(m) ? m : 0;
}

export function linScale(vmin: number, vmax: number, unit: string, note: string,
                         fmt = fmt2, bands = N_BANDS): FieldScale {
  const span = (vmax - vmin) || 1e-12;
  return { vmin, vmax, unit, bands, mapping: 'linear', fmt, note,
           edge: (k) => vmin + span * (k / bands) };
}
/** Does the winding need a scale of its own?  When its largest value and that of the rest lie more than five times apart, one of the two would be a single colour. */
export function ownScale(r: { rest: { lo: number; hi: number }; coil: { lo: number; hi: number } } | null): boolean {
  if (!r) return false; const a = Math.max(Math.abs(r.rest.lo), Math.abs(r.rest.hi)), b = Math.max(Math.abs(r.coil.lo), Math.abs(r.coil.hi));
  return a > 0 && b > 0 && Math.max(a / b, b / a) > 5;
}
/** Two digits that count: on a logarithmic scale 0.07, 0.10 and 0.14 are three steps, not three times 0.1. */
export const fmtLog = (v: number): string => (Math.abs(v) >= 1000 ? fmtSI(v) : String(Number(v.toPrecision(2))));
export function logScale(vmin: number, vmax: number, unit: string, note: string,
                         fmt = fmtSI, bands = N_BANDS): FieldScale {
  const a = Math.log10(Math.max(vmin, 1e-30));
  const b = Math.log10(Math.max(vmax, vmin * 10));
  return { vmin, vmax, unit, bands, mapping: 'log', fmt, note,
           edge: (k) => Math.pow(10, a + (b - a) * (k / bands)) };
}
/** Power-law axis: t = ((v - vmin) / (vmax - vmin)) ** gamma, gamma < 1.  Sits
 *  between linear (hides everything weak) and log (hides everything strong):
 *  one monotone axis, so equal colour still means equal value everywhere. */
export function powScale(vmin: number, vmax: number, gamma: number, unit: string,
                         note: string, fmt = fmtSI, bands = 10): FieldScale {
  const span = (vmax - vmin) || 1e-12;
  return { vmin, vmax, unit, bands, mapping: 'power', gamma, fmt, note,
           edge: (k) => vmin + span * Math.pow(k / bands, 1 / gamma) };
}
export function rankScale(sorted: Float64Array, unit: string, note: string,
                          fmt = fmt0, bands = N_BANDS): FieldScale {
  const q = (f: number) => sorted.length
    ? sorted[Math.min(sorted.length - 1, Math.round(f * (sorted.length - 1)))]
    : 0;
  return { vmin: q(0), vmax: q(1), unit, bands, mapping: 'rank', fmt, note,
           edge: (k) => q(k / bands) };
}

/** Fixed, hand-placed band edges — for a quantity whose MEANING lives in a
 *  narrow part of its range (Br retention: everything that matters happens
 *  between 90 and 100 %).  Each band is one entry of `edges`, whatever its
 *  width, so a 1 %-wide band near the top gets the same colour step as a
 *  50 %-wide band at the bottom. */
export function edgesScale(edges: number[], unit: string, note: string,
                           fmt = fmt2): FieldScale {
  const bands = edges.length - 1;
  return { vmin: edges[0], vmax: edges[bands], unit, bands, mapping: 'edges',
           edges, fmt, note, edge: (k) => edges[Math.max(0, Math.min(bands, k))] };
}

/** value → 0..1 for the LUT, under this scale. */
export function normaliser(sc: FieldScale, sorted?: Float64Array): (v: number) => number {
  if (sc.mapping === 'edges' && sc.edges && sc.edges.length > 1) {
    const e = sc.edges, n = e.length - 1;
    return (v) => {
      if (v <= e[0]) return 0;
      if (v >= e[n]) return 1;
      let k = 0;
      while (k < n - 1 && v >= e[k + 1]) k++;
      const w = Math.max(e[k + 1] - e[k], 1e-12);
      return Math.max(0, Math.min(1, (k + (v - e[k]) / w) / n));
    };
  }
  if (sc.mapping === 'log') {
    const a = Math.log10(Math.max(sc.vmin, 1e-30));
    const b = Math.log10(Math.max(sc.vmax, sc.vmin * 10));
    const d = Math.max(b - a, 1e-9);
    return (v) => (v <= 0 ? 0 : Math.max(0, Math.min(1, (Math.log10(v) - a) / d)));
  }
  if (sc.mapping === 'power') {
    const g = sc.gamma ?? 0.5;
    const span = Math.max(sc.vmax - sc.vmin, 1e-12);
    return (v) => Math.pow(Math.max(0, Math.min(1, (v - sc.vmin) / span)), g);
  }
  if (sc.mapping === 'rank' && sorted && sorted.length > 1) {
    const n = sorted.length;
    return (v) => {
      let lo = 0, hi = n - 1;
      while (lo < hi) {                       // first index with sorted[i] >= v
        const mid = (lo + hi) >> 1;
        if (sorted[mid] < v) lo = mid + 1; else hi = mid;
      }
      return lo / (n - 1);
    };
  }
  const span = Math.max(sc.vmax - sc.vmin, 1e-12);
  return (v) => Math.max(0, Math.min(1, (v - sc.vmin) / span));
}
