// The sections of a 3-D field view: what the user sets, which half-spaces they take away, and which faces have to be cut.  Pure (tests, worker and viewer).
//
// A section either only SHOWS its surface or also CUTS the machine away on one side.  What is cut away is a union of groups; one group is the space
// where ALL its conditions hold (a plane: one condition, a sector: two half-spaces, a box: six).  The graphics card tests every pixel against the groups, so the
// surfaces, lines and arrows need no new triangles when a slider moves; only the section's own face is computed (fieldVolume.ts).

export type Vec = [number, number, number];
interface Base { id: string; on: boolean; cut: boolean }
export type SectionDef =
  | (Base & { kind: 'x' | 'y' | 'z'; pos: number; flip?: boolean })
  | (Base & { kind: 'free'; normal: Vec; pos: number; flip?: boolean })
  | (Base & { kind: 'cylinder'; pos: number; flip?: boolean; flat?: boolean })
  | (Base & { kind: 'sector'; from: number; to: number })
  | (Base & { kind: 'box'; min: Vec; max: Vec });
export type SectionKind = SectionDef['kind'];

/** One condition: n·p > d (plane), or r > d / r < d (cylinder about the motor axis, sign +1 / -1). */
export type Condition = { n: Vec; d: number } | { r: number; sign: 1 | -1 };
export interface ClipGroup { id: string; all: Condition[] }
/** A face to compute: the surface it lies on, and its place in the clip groups (`own` = the condition whose border it is, -1 = cuts nothing away). */
export interface SectionFace { id: string; index: number; surface: { n: Vec; d: number } | { r: number }; group: number; own: number }

export const unit = (v: Vec): Vec => { const h = Math.hypot(...v); return h > 1e-12 ? [v[0] / h, v[1] / h, v[2] / h] : [0, 0, 1]; };
const AXES: Record<'x' | 'y' | 'z', Vec> = { x: [1, 0, 0], y: [0, 1, 0], z: [0, 0, 1] };
export function planeOf(s: SectionDef): { n: Vec; d: number } | null {
  if (s.kind === 'x' || s.kind === 'y' || s.kind === 'z') return { n: AXES[s.kind], d: s.pos };
  if (s.kind === 'free') return { n: unit(s.normal), d: s.pos };
  return null;
}
const minus = (v: Vec): Vec => [-v[0] + 0, -v[1] + 0, -v[2] + 0];
const deg = Math.PI / 180;
/** Degrees from `from` to `to` the positive way round, 0 < span <= 360. */
export const spanOf = (from: number, to: number): number => { const s = (((to - from) % 360) + 360) % 360; return s === 0 ? 360 : s; };

/** The conditions of all sections that cut and the faces of all sections that are on. */
export function sectionPlan(list: readonly SectionDef[]): { groups: ClipGroup[]; faces: SectionFace[] } {
  const groups: ClipGroup[] = [], faces: SectionFace[] = [];
  for (const s of list) {
    if (!s.on) continue;
    const plane = planeOf(s);
    if (plane) {
      if (s.cut) { groups.push({ id: s.id, all: ['flip' in s && s.flip ? { n: minus(plane.n), d: -plane.d } : plane] }); faces.push({ id: s.id, index: 0, surface: plane, group: groups.length - 1, own: 0 }); }
      else faces.push({ id: s.id, index: 0, surface: plane, group: -1, own: -1 });
    } else if (s.kind === 'cylinder') {
      if (s.cut) { groups.push({ id: s.id, all: [{ r: s.pos, sign: s.flip ? -1 : 1 }] }); faces.push({ id: s.id, index: 0, surface: { r: s.pos }, group: groups.length - 1, own: 0 }); }
      else faces.push({ id: s.id, index: 0, surface: { r: s.pos }, group: -1, own: -1 });
    } else if (s.kind === 'sector') {
      const span = spanOf(s.from, s.to); if (span > 359.999) continue;
      const edge = (a: number): Vec => [-Math.sin(a * deg), Math.cos(a * deg), 0];
      // more than half a turn is two groups: one group is an intersection of half-spaces, and that is never wider than 180 degrees
      const cuts = span <= 180 ? [[s.from, s.from + span]] : [[s.from, s.from + span / 2], [s.from + span / 2, s.from + span]];
      cuts.forEach(([a, b], i) => {
        groups.push({ id: s.id, all: [{ n: edge(a), d: 0 }, { n: minus(edge(b)), d: 0 }] });
        const g = groups.length - 1;
        if (i === 0) faces.push({ id: s.id, index: 0, surface: { n: edge(a), d: 0 }, group: g, own: 0 });
        if (i === cuts.length - 1) faces.push({ id: s.id, index: 1, surface: { n: edge(b), d: 0 }, group: g, own: 1 });
      });
    } else if (s.kind === 'box') {
      const all: Condition[] = [];
      for (let k = 0; k < 3; k++) { const n: Vec = [0, 0, 0]; n[k] = 1; all.push({ n, d: Math.min(s.min[k], s.max[k]) }, { n: minus(n), d: -Math.max(s.min[k], s.max[k]) }); }
      groups.push({ id: s.id, all });
      all.forEach((c, i) => { if ('n' in c) faces.push({ id: s.id, index: i, surface: { n: c.n, d: c.d }, group: groups.length - 1, own: i }); });
    }
  }
  return { groups, faces };
}

const holds = (c: Condition, p: Vec): number => ('n' in c ? c.n[0] * p[0] + c.n[1] * p[1] + c.n[2] * p[2] - c.d : c.sign * (Math.hypot(p[0], p[1]) - c.r));
/** Is this point of a body still there?  The same test as the shader's, for arrows, for lines and for the tests. */
export function visibleAt(groups: readonly ClipGroup[], p: Vec, group = -1, own = -1): boolean {
  for (let g = 0; g < groups.length; g++) {
    let m = Infinity;
    groups[g].all.forEach((c, i) => { if (g !== group || i !== own) m = Math.min(m, holds(c, p)); });
    if (g === group) { if (m < 0) return false; } else if (m > 0) return false;
  }
  return true;
}

export const MAX_CONDITIONS = 32;
/** The conditions as uniforms: vec4 (n, d) or (0, 0, sign, r) with kind 1, and the group of each. */
export function clipUniforms(groups: readonly ClipGroup[]): { count: number; plane: Float32Array; kind: Float32Array } {
  const plane = new Float32Array(4 * MAX_CONDITIONS), kind = new Float32Array(2 * MAX_CONDITIONS); let n = 0;
  groups.forEach((g, gi) => {
    if (n + g.all.length > MAX_CONDITIONS) return;
    for (const c of g.all) {
      if ('n' in c) { plane.set([c.n[0], c.n[1], c.n[2], c.d], 4 * n); kind[2 * n] = 0; } else { plane.set([0, 0, c.sign, c.r], 4 * n); kind[2 * n] = 1; }
      kind[2 * n + 1] = gi; n++;
    }
  });
  return { count: n, plane, kind };
}

/** Two directions in the plane, right-handed with the normal; for a cut along the shaft the second one is the shaft. */
export function planeAxes(n: Vec): [Vec, Vec] {
  const u0: Vec = Math.abs(n[2]) > 0.999 ? [1, 0, 0] : unit([-n[1], n[0], 0]);
  const v: Vec = [n[1] * u0[2] - n[2] * u0[1], n[2] * u0[0] - n[0] * u0[2], n[0] * u0[1] - n[1] * u0[0]];
  return [u0, v];
}
export function normalFrom(tilt: number, turn: number): Vec { return [Math.sin(tilt * deg) * Math.cos(turn * deg), Math.sin(tilt * deg) * Math.sin(turn * deg), Math.cos(tilt * deg)]; }
export function anglesOf(n: Vec): { tilt: number; turn: number } {
  const u = unit(n); return { tilt: Math.acos(Math.max(-1, Math.min(1, u[2]))) / deg, turn: Math.hypot(u[0], u[1]) < 1e-9 ? 0 : ((Math.atan2(u[1], u[0]) / deg) + 360) % 360 };
}
