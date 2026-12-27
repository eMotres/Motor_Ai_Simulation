/** The speed diagram of the engine orders as plain numbers (SVG coordinates), without React: speed across, Hz up.  Pure, imported by node --test.
 *  Orders are rays (the ones switched off thin and dashed), every mode is a line (or a band from the soft to the stiff support), blocked speeds and
 *  speeds that depend on the support are shaded, working speeds are vertical lines in the colour of their state. */
import type { OrdersTable, SpeedState } from './types';

/** `wide` is drawn on a screen of about 480 px or more, `compact` on a phone: the picture is made narrower so that its type stays about 11 px. */
export const PLOTS = {
  wide: { width: 500, height: 300, left: 46, right: 98, top: 12, bottom: 34, font: 12 },
  compact: { width: 360, height: 300, left: 36, right: 90, top: 12, bottom: 34, font: 11 },
} as const;
export type PlotSize = keyof typeof PLOTS;
export const PLOT = PLOTS.wide;

export interface Ray { order: number; off: boolean; x1: number; y1: number; x2: number; y2: number; label: string; lx: number; ly: number }
export interface ModeLine { mode: number; y: number; ySoft: number | null; hz: number; hzSoft: number | null; label: string; lx: number; ly: number }
export interface Shade { state: Exclude<SpeedState, 'clear'>; x: number; width: number; from: number; to: number }
export interface Vertical { x: number; rpm: number; state: SpeedState }
export interface Tick { at: number; label: string }
export interface Box { x: number; y: number; width: number; height: number }
export interface PlotModel {
  size: PlotSize; frame: Box; yMax: number; font: number;
  rays: Ray[]; modes: ModeLine[]; shades: Shade[]; working: Vertical[]; xTicks: Tick[]; yTicks: Tick[];
}
export interface PlotText { ray: (order: number, off: boolean) => string; mode: (mode: number) => string }
const ENGLISH: PlotText = { ray: (n, off) => `order ${orderText(n)}${off ? ' (off)' : ''}`, mode: (k) => String(k) };

/** A speed in rpm as the tables show it: whole numbers, no thousands sign. */
export const rpmText = (v: number | null | undefined): string => (v === null || v === undefined || !Number.isFinite(v) ? '–' : String(Math.round(v)));
/** A clear range in whole rpm, rounded inward: 2173.5 ends at 2173, never at 2174.  null when no whole number is left. */
export function inside(from: number, to: number): [string, string] | null {
  const a = Math.ceil(from), b = Math.floor(to);
  return a <= b ? [String(a), String(b)] : null;
}
/** A range to keep away from in whole rpm, rounded outward. */
export const outside = (from: number, to: number): string => `${Math.floor(from)} – ${Math.ceil(to)}`;
/** A working speed as it was typed. */
export const speedText = (v: number): string => String(Number(v.toPrecision(7)));
/** An order as typed: 2, 4, 1.5. */
export const orderText = (n: number): string => String(Number(n.toPrecision(4)));

/** A number as the axes show it: whole numbers, no exponent. */
export const tickText = (v: number): string => String(Math.round(v));

/** The top of the Hz axis: 1.15 times the larger of the first mode (soft or stiff) and the highest order (also a switched-off one) at the highest speed;
 *  not the last mode. */
export function axisTop(table: Pick<OrdersTable, 'orders' | 'off' | 'rpm_max'>, hz: readonly number[], soft: readonly number[]): number {
  const first = Math.max(hz[0] ?? 0, soft[0] ?? 0), ray = Math.max(0, ...table.orders, ...(table.off ?? [])) * table.rpm_max / 60;
  return 1.15 * Math.max(first, ray);
}

/** Round steps for an axis from `lo` to `hi`, about `n` of them. */
export function niceTicks(lo: number, hi: number, n: number): number[] {
  const span = hi - lo;
  if (!(span > 0)) return [lo];
  const raw = span / n, e = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((q) => q * e).find((q) => q >= raw * (1 - 1e-9)) ?? 10 * e;
  const out: number[] = [];
  for (let v = Math.ceil(lo / step - 1e-9) * step; v <= hi + 1e-9; v += step) out.push(Number(v.toPrecision(10)));
  return out;
}

/** Text positions (the baseline of each) that keep `gap` between neighbours: pushed apart from the first, then back into `[lo, hi]`. */
export function spread(ys: readonly number[], gap: number, lo: number, hi: number): number[] {
  const order = ys.map((_y, i) => i).sort((a, b) => ys[a] - ys[b]);
  const out = [...ys];
  let last = -Infinity;
  for (const i of order) { out[i] = Math.max(ys[i], last + gap); last = out[i]; }
  let next = Infinity;
  for (const i of [...order].reverse()) { out[i] = Math.min(out[i], next - gap, hi); next = out[i]; }
  return out.map((y) => Math.max(y, lo));
}

const width = (text: string, font: number): number => text.length * font * 0.58;
const overlap = (a: Box, b: Box, pad = 0): boolean => a.x < b.x + b.width + pad && b.x < a.x + a.width + pad && a.y < b.y + b.height + pad && b.y < a.y + a.height + pad;

/** `hz` = the frequencies of the stiff support, `soft` = those of the soft one (empty when there is no second computation). */
export function plotModel(table: OrdersTable, hz: readonly number[], soft: readonly number[], size: PlotSize = 'wide', text: PlotText = ENGLISH): PlotModel {
  const P = PLOTS[size], { left, right, top, bottom, font } = P;
  const frame: Box = { x: left, y: top, width: P.width - left - right, height: P.height - top - bottom };
  const lo = table.rpm_min, hi = table.rpm_max, yMax = axisTop(table, hz, soft);
  const X = (rpm: number) => frame.x + (rpm - lo) / (hi - lo) * frame.width;
  const Y = (f: number) => frame.y + frame.height - f / yMax * frame.height;
  const all = [...table.orders.map((n) => ({ n, off: false })), ...(table.off ?? []).map((n) => ({ n, off: true }))].sort((a, b) => a.n - b.n);
  const ends = spread(all.map(({ n }) => Y(n * hi / 60) + font * 0.35), font * 1.15, frame.y + font * 0.7, frame.y + frame.height);
  const rays: Ray[] = all.map(({ n, off }, i) => ({
    order: n, off, x1: X(lo), y1: Y(n * lo / 60), x2: X(hi), y2: Y(n * hi / 60), label: text.ray(n, off), lx: frame.x + frame.width + 5, ly: ends[i],
  }));
  const rayY = (r: Ray, x: number) => r.y1 + (r.y2 - r.y1) * (x - r.x1) / (r.x2 - r.x1);
  const placed: Box[] = [];
  const modes: ModeLine[] = [];
  // a mode that only the soft support has is one line
  [...hz, ...soft.slice(hz.length)].forEach((f, k) => {
    const g = k < hz.length ? soft[k] : undefined, high = g === undefined ? f : Math.max(f, g), low = g === undefined ? f : Math.min(f, g);
    if (low > yMax) return;
    const y = Y(Math.min(high, yMax)), ySoft = g === undefined || g === f ? null : Y(Math.min(low, yMax));
    const label = text.mode(k + 1), w = width(label, font), h = font;
    // above the line with a gap of 5; below the band when there is no room above; the first place along the line where no ray and no label is in the way
    const baseline = y - 5 - h >= frame.y ? y - 5 : (ySoft ?? y) + 5 + h;
    let best: Box | null = null;
    for (let x = frame.x + 4; x + w <= frame.x + frame.width - 4; x += 10) {
      const box: Box = { x, y: baseline - h, width: w, height: h };
      const hit = rays.some((r) => { const a = rayY(r, x), b = rayY(r, x + w); return Math.min(a, b) < box.y + box.height + 2 && Math.max(a, b) > box.y - 2; }) || placed.some((q) => overlap(box, q, 3));
      if (!hit) { best = box; break; }
    }
    best ??= { x: frame.x + 4, y: baseline - h, width: w, height: h };
    placed.push(best);
    modes.push({ mode: k + 1, y, ySoft, hz: f, hzSoft: g === undefined ? null : g, label, lx: best.x, ly: best.y + best.height });
  });
  return {
    size, frame, yMax, font, rays, modes,
    shades: table.bands.map((b) => ({ state: b.state, x: X(b.from), width: Math.max(X(b.to) - X(b.from), 1.5), from: b.from, to: b.to })),
    working: table.working.map((w) => ({ x: X(w.rpm), rpm: w.rpm, state: w.state })),
    xTicks: niceTicks(lo, hi, size === 'compact' ? 4 : 5).map((v) => ({ at: X(v), label: tickText(v) })),
    yTicks: niceTicks(0, yMax, 5).map((v) => ({ at: Y(v), label: tickText(v) })),
  };
}
