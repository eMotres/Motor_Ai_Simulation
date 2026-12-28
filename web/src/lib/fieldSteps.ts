// Bands with edges and colours of their own for a field map; the same in 2-D and in 3-D.

/** Bands with edges and colours of their own: a value has the same colour in every run and on every page, whatever else the picture holds. */
export interface FieldSteps { edges: readonly number[]; colours: readonly [number, number, number][] }
/** Remanence left, per cent (owner 2026-12-28: an undamaged magnet is pale, a damaged place strong in colour).  Dense near 100 %, where a real loss lives. */
export const DAMAGE: FieldSteps = {
  edges: [0, 50, 70, 80, 85, 90, 93, 95, 97, 98, 99, 100],
  colours: [[58, 0, 40], [106, 0, 48], [146, 0, 38], [182, 6, 28], [212, 30, 22], [232, 66, 20], [243, 104, 22], [250, 143, 34], [253, 183, 60], [254, 219, 118], [222, 226, 232]],
};
/** The band of a value; one outside the edges takes the nearest. */
export function stepOf(s: FieldSteps, v: number): number { let k = 0; while (k < s.colours.length - 1 && v >= s.edges[k + 1]) k++; return k; }
/** The band to start from: the one the lowest value falls in, but never fewer than the two top ones, so that an undamaged magnet looks undamaged. */
export const firstStep = (s: FieldSteps, lowest: number): number => Math.min(s.colours.length - 2, stepOf(s, lowest));
/** The same colours on ends that somebody typed. */
export const evenSteps = (s: FieldSteps, min: number, max: number): FieldSteps => ({ colours: s.colours, edges: s.colours.map((_, i) => min + ((max - min) * i) / s.colours.length).concat(max) });
/** For a magnet that is damaged all over, on ends of its own: the strong colours only, so that its best place never looks sound. */
export const DAMAGED_ALL_OVER: [number, number, number][] = Array.from({ length: 11 }, (_, i) => {
  const x = (i * 7) / 10, k = Math.min(6, Math.floor(x)), a = DAMAGE.colours[k], b = DAMAGE.colours[k + 1]; return [0, 1, 2].map((c) => a[c] + (b[c] - a[c]) * (x - k)) as [number, number, number];
});
