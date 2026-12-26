/** What the 3-D view draws: the bodies of a STEP with their faces to pick, and the fields of a run on them.  Pure, no three.js; the viewer module
 *  turns the parts into a scene. */
import type { ActiveMeshPart } from '../viewer3d';
import type { FieldArray } from './strf';
import type { Draft } from './plain';
import { COLOUR, middle } from './plain.ts';
import type { Geometry, Vec } from './types';

export const bodyKey = (b: number): string => `body_${b}`;
/** The colours of the bodies, light enough for the marks of supports and loads on them. */
const BODY = ['#aeb6c1', '#c9b99a', '#9fb8c9', '#b9c4a6', '#c7aeb6', '#a9bcb4', '#bdb3cc', '#c4bfae'];
export const bodyColour = (b: number): string => BODY[b % BODY.length];
const LINE = '#334155';

/** sRGB hex -> linear 0..1, what the renderer expects in vertex colours. */
export function linear(hex: string): Vec {
  const c = (i: number) => { const v = parseInt(hex.slice(i, i + 2), 16) / 255; return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; };
  return [c(1), c(3), c(5)];
}

export interface BodyMesh { body: number; pos: Float32Array; normal: Float32Array; face: Float32Array; edges: Float32Array }

/** The triangles of the CAD faces, body by body: three points per triangle, normals smooth inside a face, the edges of the faces as lines. */
export function bodyMeshes(surface: Record<string, FieldArray>, g: Geometry): BodyMesh[] {
  const pos = surface.pos.data, tri = surface.tri.data, face = surface.face.data;
  const nT = face.length, nV = pos.length / 3;
  // points of one face at the same place are one point (the seam of a cylinder)
  const same = new Uint32Array(nV).fill(0xffffffff);
  const perBody: number[][] = g.bodies.map(() => []);
  for (let t = 0; t < nT; t += 1) perBody[g.faces[face[t]].body]?.push(t);
  let from = 0;
  while (from < nT) {
    let to = from; while (to < nT && face[to] === face[from]) to += 1;
    const at = new Map<string, number>();
    for (let k = 3 * from; k < 3 * to; k += 1) {
      const v = tri[k];
      if (same[v] !== 0xffffffff) continue;
      const key = `${Math.round(pos[3 * v] * 1e4)},${Math.round(pos[3 * v + 1] * 1e4)},${Math.round(pos[3 * v + 2] * 1e4)}`;
      const first = at.get(key);
      if (first === undefined) { at.set(key, v); same[v] = v; } else same[v] = first;
    }
    from = to;
  }
  const normal = new Float32Array(pos.length);
  for (let t = 0; t < nT; t += 1) {
    const [a, b, c] = [3 * tri[3 * t], 3 * tri[3 * t + 1], 3 * tri[3 * t + 2]];
    const ux = pos[b] - pos[a], uy = pos[b + 1] - pos[a + 1], uz = pos[b + 2] - pos[a + 2], vx = pos[c] - pos[a], vy = pos[c + 1] - pos[a + 1], vz = pos[c + 2] - pos[a + 2];
    const n = [uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx];
    for (let k = 0; k < 3; k += 1) { const v = 3 * same[tri[3 * t + k]]; normal[v] += n[0]; normal[v + 1] += n[1]; normal[v + 2] += n[2]; }
  }
  return perBody.map((list, body) => {
    const p = new Float32Array(list.length * 9), n = new Float32Array(list.length * 9), f = new Float32Array(list.length * 3);
    const seen = new Map<number, number>();               // an edge met once lies on the border of its face
    list.forEach((t, i) => {
      for (let k = 0; k < 3; k += 1) {
        const v = tri[3 * t + k], s = same[v], o = 9 * i + 3 * k;
        const l = Math.hypot(normal[3 * s], normal[3 * s + 1], normal[3 * s + 2]) || 1;
        for (let q = 0; q < 3; q += 1) { p[o + q] = pos[3 * v + q]; n[o + q] = normal[3 * s + q] / l; }
        f[3 * i + k] = face[t];
        const w = same[tri[3 * t + (k + 1) % 3]];
        if (w === s) continue;
        const key = Math.min(s, w) * nV + Math.max(s, w);
        seen.set(key, (seen.get(key) ?? 0) + 1);
      }
    });
    const edges: number[] = [];
    for (const [key, count] of seen) {
      if (count !== 1) continue;
      const a = Math.floor(key / nV), b = key % nV;
      edges.push(pos[3 * a], pos[3 * a + 1], pos[3 * a + 2], pos[3 * b], pos[3 * b + 1], pos[3 * b + 2]);
    }
    return { body, pos: p, normal: n, face: f, edges: new Float32Array(edges) };
  });
}

/** The set-up view: every body with its faces, coloured where something acts, and an arrow for every direction. */
export function setupParts(meshes: readonly BodyMesh[], g: Geometry, colours: ReadonlyMap<number, string>, d: Pick<Draft, 'loads'>): ActiveMeshPart[] {
  const cache = new Map<string, Vec>();
  const lin = (hex: string): Vec => { let c = cache.get(hex); if (!c) { c = linear(hex); cache.set(hex, c); } return c; };
  const parts: ActiveMeshPart[] = meshes.map((m) => {
    const colour = bodyColour(m.body), paint = new Float32Array(m.pos.length);
    for (let i = 0; i < m.face.length; i += 1) { const c = lin(colours.get(m.face[i]) ?? colour); paint[3 * i] = c[0]; paint[3 * i + 1] = c[1]; paint[3 * i + 2] = c[2]; }
    return { key: bodyKey(m.body), family: 'body', colour, vertices: m.pos, normals: m.normal, faceOf: m.face, vertexColours: paint, outline: { positions: m.edges, colour: LINE }, explode: 0 };
  });
  d.loads.forEach((l, i) => {
    if (!l.vector) return;
    const at = l.faces ? before(g, l.faces, l.vector, l.kind === 'force' ? 0.22 * g.diagonal : 0) : beside(g, l.vector);
    if (at) parts.push({ key: `arrow_${i}`, family: 'arrow', colour: COLOUR[l.kind], vertices: [], segments: { positions: arrow(at, l.vector, 0.22 * g.diagonal, l.kind === 'torque') }, noFit: true, explode: 0 });
  });
  return parts;
}

/** The middle of the loaded faces; a force that presses on a flat face is drawn outside the part, with its tip on the face. */
function before(g: Geometry, faces: readonly number[], v: Vec, length: number): Vec | null {
  const at = middle(g, faces), l = Math.hypot(...v) || 1;
  if (!at) return null;
  const push = faces.reduce((a, i) => { const f = g.faces[i]; return a + (f?.normal ? f.area * f.normal.reduce((b, x, k) => b + x * v[k], 0) : 0); }, 0);
  return push < 0 ? at.map((x, k) => x - (length * v[k]) / l) as Vec : at;
}

/** Where the arrow of a load on the whole part starts: outside the part, on the side it points to. */
function beside(g: Geometry, v: Vec): Vec {
  const l = Math.hypot(...v) || 1, half = [0, 1, 2].map((k) => (g.box[k + 3] - g.box[k]) / 2);
  const out = Math.min(...[0, 1, 2].map((k) => (Math.abs(v[k]) > 1e-9 * l ? (half[k] * l) / Math.abs(v[k]) : Infinity))) + 0.03 * g.diagonal;
  return [0, 1, 2].map((k) => (g.box[k] + g.box[k + 3]) / 2 + (out * v[k]) / l) as Vec;
}

/** An arrow as line segments, its tail at `at`; a torque gets two heads. */
export function arrow(at: Vec, v: Vec, length: number, double = false): number[] {
  const l = Math.hypot(...v) || 1, d = v.map((x) => x / l) as Vec;
  const help: Vec = Math.abs(d[2]) < 0.9 ? [0, 0, 1] : [1, 0, 0];
  const cross = (a: Vec, b: Vec): Vec => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
  const p0 = cross(d, help), pl = Math.hypot(...p0), p = p0.map((x) => x / pl) as Vec, q = cross(d, p);
  const point = (s: number, side = 0, up = 0): Vec => [0, 1, 2].map((k) => at[k] + length * (s * d[k] + side * p[k] + up * q[k])) as Vec;
  const out: number[] = [...point(0), ...point(1)];
  for (const tip of double ? [1, 0.88] : [1]) for (const [a, b] of [[0.05, 0], [-0.05, 0], [0, 0.05], [0, -0.05]]) out.push(...point(tip), ...point(tip - 0.13, a, b));
  return out;
}

// ── results ────────────────────────────────────────────────────────────────────────────────────────────────────

export interface FieldMesh { pos: Float32Array; tri: Uint32Array; body: Uint32Array; bodies: number; /** the edges between the CAD faces, pairs of points, and their body */ edges: Uint32Array; edgeBody: Uint32Array }

/** The surface of a run, with the lines between its CAD faces found once. */
export function fieldMesh(fields: Record<string, FieldArray>, bodies: number): FieldMesh {
  const pos = fields.pos.data as Float32Array, tri = fields.tri.data as Uint32Array, face = fields.face.data, body = fields.tri_body.data as Uint32Array;
  const nT = body.length;
  let size = 16; while (size < 4 * nT) size *= 2;
  const mask = size - 1, ka = new Uint32Array(size), kb = new Uint32Array(size), kf = new Uint32Array(size);
  const list: number[] = [], of: number[] = [];
  for (let t = 0; t < nT; t += 1) for (let k = 0; k < 3; k += 1) {
    const x = tri[3 * t + k], y = tri[3 * t + (k + 1) % 3], a = Math.min(x, y), b = Math.max(x, y);
    let s = (Math.imul(a + 1, 73856093) ^ Math.imul(b + 1, 19349663)) & mask;
    while (kf[s] && (ka[s] !== a || kb[s] !== b)) s = (s + 1) & mask;
    if (!kf[s]) { ka[s] = a; kb[s] = b; kf[s] = face[t] + 1; } else if (kf[s] !== face[t] + 1) { list.push(a, b); of.push(body[t]); }
  }
  return { pos, tri, body, bodies, edges: new Uint32Array(list), edgeBody: new Uint32Array(of) };
}

export interface FieldView {
  /** 0..1 per point of the surface */ value: Float32Array;
  /** the drawn movement of every point: added to the place, or swung when `swing` */ move: Float32Array | null; times: number; swing: boolean; bands: number;
  /** bodies without a value (no yield strength on the card) */ blank?: ReadonlySet<number>;
}

/** The bodies with a field on them.  A swinging mode shows the lines of the part at rest behind it. */
export function fieldParts(m: FieldMesh, v: FieldView): ActiveMeshPart[] {
  const count = new Uint32Array(m.bodies), lines = new Uint32Array(m.bodies);
  for (const b of m.body) count[b] += 1;
  for (const b of m.edgeBody) lines[b] += 1;
  const P = Array.from(count, (n) => new Float32Array(9 * n)), V = Array.from(count, (n) => new Float32Array(3 * n));
  const M = v.swing && v.move ? Array.from(count, (n) => new Float32Array(9 * n)) : null;
  const L = Array.from(lines, (n) => new Float32Array(6 * n));
  const at = new Uint32Array(m.bodies), al = new Uint32Array(m.bodies);
  const still = v.swing || !v.move ? 0 : v.times;
  for (let t = 0; t < m.body.length; t += 1) {
    const b = m.body[t], o = 3 * at[b]; at[b] += 1;
    for (let k = 0; k < 3; k += 1) {
      const n = m.tri[3 * t + k];
      V[b][o + k] = v.value[n];
      for (let q = 0; q < 3; q += 1) {
        P[b][3 * (o + k) + q] = m.pos[3 * n + q] + (still ? still * v.move![3 * n + q] : 0);
        if (M) M[b][3 * (o + k) + q] = v.times * v.move![3 * n + q];
      }
    }
  }
  for (let e = 0; e < m.edgeBody.length; e += 1) {
    const b = m.edgeBody[e], o = 6 * al[b]; al[b] += 1;
    for (let k = 0; k < 2; k += 1) { const n = m.edges[2 * e + k]; for (let q = 0; q < 3; q += 1) L[b][o + 3 * k + q] = m.pos[3 * n + q] + (still ? still * v.move![3 * n + q] : 0); }
  }
  return P.flatMap((vertices, b) => (vertices.length ? [{
    key: bodyKey(b), family: 'body', colour: bodyColour(b), vertices, outline: { positions: L[b], colour: M ? '#94a3b8' : LINE }, explode: 0.35,
    ...(v.blank?.has(b) ? {} : { band: { values: V[b], bands: v.bands, iso: 0, cut: true }, ...(M ? { motion: M[b] } : {}) }),
  } satisfies ActiveMeshPart] : []));
}

/** The length of every movement vector. */
export function lengths(u: Float32Array): Float32Array {
  const out = new Float32Array(u.length / 3);
  for (let i = 0; i < out.length; i += 1) out[i] = Math.hypot(u[3 * i], u[3 * i + 1], u[3 * i + 2]);
  return out;
}
