/**
 * Voltages between the terminals from the three winding voltages of a run, the rule of the server's summary (routes/simulation.py):
 * star = the difference of two windings; delta = the winding IS the line, without the zero-sequence part, which drives the current
 * round the closed loop and never reaches the terminals.  The charts took differences in delta too and drew 1.73 times the voltage.
 */
const f = (x: unknown): number => (typeof x === 'number' && Number.isFinite(x) ? x : 0);

export function lineVoltages(a: unknown, b: unknown, c: unknown, delta: boolean): [number, number, number] {
  const A = f(a), B = f(b), C = f(c);
  if (!delta) return [A - B, B - C, C - A];
  const zero = (A + B + C) / 3;
  return [A - zero, B - zero, C - zero];
}

export const isDelta = (starDelta: unknown): boolean => String(starDelta ?? 'star').trim().toLowerCase().startsWith('d');
