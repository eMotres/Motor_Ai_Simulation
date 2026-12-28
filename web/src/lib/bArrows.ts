// The flux density as arrows over a 2-D field picture.  B = curl A of the solved vector potential, element by element, so the arrows stand in the air as well as
// in the material; nothing is solved for them.  Shared with the 3-D page: how dense the arrows stand.

export const DENSITIES = ['coarse', 'medium', 'fine'] as const;
export type Density = typeof DENSITIES[number];
export const ARROWS_PER_RADIUS: Readonly<Record<Density, number>> = { coarse: 8, medium: 13, fine: 22 };
/** The 2-D picture is a small card, and closer in the arrows stand closer by themselves. */
export const FLAT_ARROWS_PER_RADIUS: Readonly<Record<Density, number>> = { coarse: 5, medium: 8, fine: 13 };

export interface ArrowField { vertices: ReadonlyArray<readonly number[]>; triangles: ReadonlyArray<readonly number[]>; A_z_per_node?: ArrayLike<number> }
/** Flat triangles (x, y, z of every corner): the arrows and, a little larger, the edge under them.  `bx`, `by`: tesla, per arrow. */
export interface BArrows { fill: Float32Array; edge: Float32Array; at: Array<[number, number]>; bx: number[]; by: number[] }

/** B in one triangle from the vector potential of its corners [Wb/m, m] -> [T]. */
export function curlA(p: readonly (readonly number[])[], a: readonly number[]): [number, number] {
  const [[x1, y1], [x2, y2], [x3, y3]] = p, d = (x2 - x1) * (y3 - y1) - (x3 - x1) * (y2 - y1); if (!d) return [0, 0];
  const dx = (a[0] * (y2 - y3) + a[1] * (y3 - y1) + a[2] * (y1 - y2)) / d, dy = (a[0] * (x3 - x2) + a[1] * (x1 - x3) + a[2] * (x2 - x1)) / d;
  return [dy, -dx];
}
/** The air gap [inner, outer radius]: between what turns (`side` 1) and what stands (`side` 2), whichever of them is inside; null where they overlap or one is missing. */
export function gapOf(f: ArrowField, side: (tri: number) => 0 | 1 | 2): [number, number] | null {
  const lo = [Infinity, Infinity], hi = [0, 0];
  f.triangles.forEach((t, i) => { const s = side(i); if (!s) return; for (const n of t) { const r = Math.hypot(f.vertices[n][0], f.vertices[n][1]); if (r < lo[s - 1]) lo[s - 1] = r; if (r > hi[s - 1]) hi[s - 1] = r; } });
  if (!hi[0] || !hi[1]) return null; const slack = 1e-6 * Math.max(hi[0], hi[1]);
  return hi[0] <= lo[1] + slack ? [hi[0], lo[1]] : hi[1] <= lo[0] + slack ? [hi[1], lo[0]] : null;
}
/** Length over the step: the field in the air is a hundredth of the one in iron and must still show which way it points (as in the 3-D picture). */
const share = (b: number, top: number): number => 0.6 + 0.45 * Math.min(1, b / top) ** 0.4;

/** About one arrow per `step` [m] on an even grid, whatever the size of the elements, and one row round the air `gap`.  Where the two
 *  halves of the mesh meet, the middle of the gap may hold no element: the row takes the field a little further in or out then.  `box`: only what the picture shows
 *  [xmin, xmax, ymin, ymax, m].  `S`: metres to the units of the picture.
 *  null = the result holds no vector potential. */
export function bArrows(f: ArrowField, o: { step: number; S: number; gap?: readonly [number, number] | null; box?: readonly number[] | null; z?: number }): BArrows | null {
  const { vertices: V, triangles: T, A_z_per_node: A } = f, s = o.step; if (!A || A.length !== V.length || !T.length || !(s > 0)) return null;
  let some = false, R = 0; for (let i = 0; i < V.length; i++) { if (A[i]) some = true; const r = Math.hypot(V[i][0], V[i][1]); if (r > R) R = r; } if (!some) return null;
  const sites: Array<[number, number]> = [], b = o.box ?? [-R, R, -R, R], inBox = (x: number, y: number): boolean => x >= b[0] && x <= b[1] && y >= b[2] && y <= b[3];
  const mid = o.gap ? (o.gap[0] + o.gap[1]) / 2 : 0, ring = mid ? Math.max(12, Math.round((2 * Math.PI * mid) / s)) : 0;
  for (let i = Math.ceil(Math.max(b[0], -R) / s); i * s <= Math.min(b[1], R); i++) for (let j = Math.ceil(Math.max(b[2], -R) / s); j * s <= Math.min(b[3], R); j++) if (!(mid && Math.abs(Math.hypot(i * s, j * s) - mid) < 0.55 * s)) sites.push([i * s, j * s]);
  const grid = sites.length, tries = [0.5, 0.25, 0.75, 0.08, 0.92], stand: Array<[number, number]> = [];
  for (let k = 0; k < ring; k++) { const q = (2 * Math.PI * (k + 0.5)) / ring, c = Math.cos(q), e = Math.sin(q); if (!inBox(mid * c, mid * e)) continue; stand.push([mid * c, mid * e]);
    for (const h of tries) { const r = o.gap![0] + h * (o.gap![1] - o.gap![0]); sites.push([r * c, r * e]); } }
  const bins = new Map<string, number[]>(), cell = (v: number): number => Math.round(v / s);
  sites.forEach(([x, y], i) => { const k = `${cell(x)},${cell(y)}`, l = bins.get(k); if (l) l.push(i); else bins.set(k, [i]); });
  const got = new Map<number, [number, number]>();
  for (const t of T) {
    const p = [V[t[0]], V[t[1]], V[t[2]]], xs = p.map((q) => q[0]), ys = p.map((q) => q[1]), d = (xs[1] - xs[0]) * (ys[2] - ys[0]) - (xs[2] - xs[0]) * (ys[1] - ys[0]); if (!d) continue;
    for (let i = cell(Math.min(...xs)); i <= cell(Math.max(...xs)); i++) for (let j = cell(Math.min(...ys)); j <= cell(Math.max(...ys)); j++) for (const k of bins.get(`${i},${j}`) ?? []) {
      if (got.has(k)) continue; const [x, y] = sites[k];
      const u = ((x - xs[0]) * (ys[2] - ys[0]) - (xs[2] - xs[0]) * (y - ys[0])) / d, v = ((xs[1] - xs[0]) * (y - ys[0]) - (x - xs[0]) * (ys[1] - ys[0])) / d;
      if (u >= -1e-9 && v >= -1e-9 && u + v <= 1 + 1e-9) got.set(k, curlA(p, [A[t[0]], A[t[1]], A[t[2]]]));
    }
  }
  const found: Array<[[number, number], [number, number]]> = []; for (let k = 0; k < grid; k++) { const f1 = got.get(k); if (f1) found.push([sites[k], f1]); }
  stand.forEach((at, i) => { for (let h = 0; h < tries.length; h++) { const f1 = got.get(grid + i * tries.length + h); if (f1) { found.push([at, f1]); break; } } });
  const list = found.map(([at, f1]) => ({ at, b: f1, m: Math.hypot(f1[0], f1[1]) })), sizes = list.map((e) => e.m).sort((a, b) => a - b), top = sizes[Math.floor(0.98 * (sizes.length - 1))] ?? 0;
  const shown = list.filter((e) => top > 0 && e.m > 1e-4 * top), fill = new Float32Array(27 * shown.length), edge = new Float32Array(27 * shown.length), z = o.z ?? 0;
  const S = o.S, draw = (out: Float32Array, at: number, x: number, y: number, ux: number, uy: number, len: number, more: number, h: number): void => {
    // shaft (two triangles) and head (one), `more` wider all round
    const r = 0.065 * s + more, w = 0.23 * s + 1.7 * more, tail = -len / 2 - more, tip = len / 2 + 2.2 * more, neck = len / 2 - Math.min(0.55 * len, 0.48 * s) - more;
    const q = [[tail, r], [tail, -r], [neck, r], [neck, r], [tail, -r], [neck, -r], [neck, w], [neck, -w], [tip, 0]];
    q.forEach(([a, b], i) => { out[at + 3 * i] = (x + a * ux - b * uy) * S; out[at + 3 * i + 1] = (y + a * uy + b * ux) * S; out[at + 3 * i + 2] = h; });
  };
  shown.forEach((e, i) => { const l = s * share(e.m, top), ux = e.b[0] / e.m, uy = e.b[1] / e.m; draw(edge, 27 * i, e.at[0], e.at[1], ux, uy, l, 0.055 * s, z); draw(fill, 27 * i, e.at[0], e.at[1], ux, uy, l, 0, z + 0.1); });
  return { fill, edge, at: shown.map((e) => e.at), bx: shown.map((e) => e.b[0]), by: shown.map((e) => e.b[1]) };
}
