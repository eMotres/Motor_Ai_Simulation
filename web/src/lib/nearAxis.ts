/** The axis of a curve that only waves a little around its mean (torque over one period): from 0 the wave cannot be seen.  Round ticks just
 *  around the values; `digits` = the decimals the ticks need. */
export function nearAxis(values: readonly number[], count = 5): { domain: [number, number]; ticks: number[]; digits: number } | null {
  const v = values.filter(Number.isFinite);
  if (!v.length) return null;
  const lo = Math.min(...v), hi = Math.max(...v);
  // a flat line keeps some room: 1 % of its value, so that rounding noise is not drawn as a wave
  const span = Math.max(hi - lo, 0.01 * Math.max(Math.abs(lo), Math.abs(hi)), 1e-9);
  const raw = span / Math.max(1, count - 1), mag = 10 ** Math.floor(Math.log10(raw));
  const step = mag * ([1, 2, 5, 10].find((m) => m * mag >= raw * 0.999) ?? 10);
  const from = Math.floor(lo / step + 1e-9), to = Math.max(from + 1, Math.ceil(hi / step - 1e-9));
  const digits = Math.min(9, Math.max(0, -Math.floor(Math.log10(step) + 1e-9)));
  const ticks = Array.from({ length: to - from + 1 }, (_, i) => Number(((from + i) * step).toFixed(digits)));
  return { domain: [ticks[0], ticks[ticks.length - 1]], ticks, digits };
}
