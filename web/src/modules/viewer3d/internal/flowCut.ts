// The pictures of a flow result as plain arrays, and cuts through them in any direction.  No three.js here, so node tests it as it is.
//
// A result holds cross cuts of the air at several places along the shaft.  When they were made on one and the same mesh of the cross-section, the space between
// two of them is filled with prisms: corner by corner the value runs straight from one cut to the next.  Any plane through that stack is then a cut of the air.

export interface FlowPart {
  name: string;
  mode: 'triangles' | 'lines' | 'points';
  positions: Float32Array;
  index: Uint32Array | null;
  /** value name in lower case -> one number per point */
  fields: Record<string, Float32Array>;
}
export interface FlowRepeat { count: number; angle_deg: number }
/** Plane: the points with n·x = d; n has length 1. */
export interface CutPlane { n: readonly [number, number, number]; d: number }
export interface FlowStack { levels: FlowPart[]; z: number[]; index: Uint32Array; count: number }

const COMPONENTS: Record<string, number> = { SCALAR: 1, VEC2: 2, VEC3: 3, VEC4: 4 };

/** The parts of a binary glTF as the flow solver writes it: float positions, float values `_NAME`, 16- or 32-bit indices, one primitive per mesh. */
export function parseFlowGlb(buffer: ArrayBuffer): FlowPart[] {
  const view = new DataView(buffer);
  if (buffer.byteLength < 28 || view.getUint32(0, true) !== 0x46546c67 || view.getUint32(16, true) !== 0x4e4f534a) throw new Error('not a glb file');
  const n = view.getUint32(12, true), start = 28 + n;
  const doc = JSON.parse(new TextDecoder().decode(new Uint8Array(buffer, 20, n)));
  const read = (i: number): Float32Array | Uint32Array => {
    const a = doc.accessors[i], b = doc.bufferViews[a.bufferView], count = a.count * COMPONENTS[a.type], at = start + (b.byteOffset ?? 0) + (a.byteOffset ?? 0);
    if (a.componentType === 5126) return new Float32Array(buffer.slice(at, at + 4 * count));
    if (a.componentType === 5125) return new Uint32Array(buffer.slice(at, at + 4 * count));
    if (a.componentType === 5123) return Uint32Array.from(new Uint16Array(buffer.slice(at, at + 2 * count)));
    throw new Error(`component type ${a.componentType} is not read`);
  };
  return (doc.meshes as Array<{ name?: string; primitives: Array<{ mode?: number; indices?: number; attributes: Record<string, number> }> }>).flatMap((mesh, k) => mesh.primitives.map((p) => {
    const positions = read(p.attributes.POSITION) as Float32Array, fields: Record<string, Float32Array> = {};
    for (const [key, i] of Object.entries(p.attributes)) if (key.startsWith('_')) fields[key.slice(1).toLowerCase()] = read(i) as Float32Array;
    let index = p.indices === undefined ? null : read(p.indices) as Uint32Array;
    const mode = p.mode ?? 4;
    if (mode === 3) {                                        // a strip: the same as pairs
      const at = index ?? Uint32Array.from({ length: positions.length / 3 }, (_, i) => i), pairs = new Uint32Array(Math.max(0, at.length - 1) * 2);
      for (let i = 0; i + 1 < at.length; i += 1) { pairs[2 * i] = at[i]; pairs[2 * i + 1] = at[i + 1]; }
      index = pairs;
    }
    return { name: mesh.name ?? `part ${k + 1}`, mode: mode === 4 ? 'triangles' : mode === 0 ? 'points' : 'lines', positions, index, fields } as FlowPart;
  }));
}

/** The plane in which all triangles of a part lie, at any angle; null for the surface of a body, for lines and points. */
export function planeOfPart(p: FlowPart): CutPlane | null {
  if (p.mode !== 'triangles' || p.positions.length < 9) return null;
  const q = p.positions, at = (i: number): number => 3 * (p.index ? p.index[i] : i), count = p.index ? p.index.length : q.length / 3;
  let best = 0, n = [0, 0, 0], o = 0, reach = 0;
  for (let i = 0; i + 2 < count; i += 3) {                   // the plane of the largest triangle
    const a = at(i), b = at(i + 1), c = at(i + 2), u = [q[b] - q[a], q[b + 1] - q[a + 1], q[b + 2] - q[a + 2]], v = [q[c] - q[a], q[c + 1] - q[a + 1], q[c + 2] - q[a + 2]];
    const m = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]], l = Math.hypot(m[0], m[1], m[2]);
    if (l > best) { best = l; n = [m[0] / l, m[1] / l, m[2] / l]; o = a; }
  }
  if (!best) return null;
  for (let i = 0; i < q.length; i += 1) reach = Math.max(reach, Math.abs(q[i] - q[o + (i % 3)]));
  for (let i = 0; i < q.length; i += 3) if (Math.abs(n[0] * (q[i] - q[o]) + n[1] * (q[i + 1] - q[o + 1]) + n[2] * (q[i + 2] - q[o + 2])) > 1e-4 * reach) return null;
  return { n: [n[0], n[1], n[2]], d: n[0] * q[o] + n[1] * q[o + 1] + n[2] * q[o + 2] };
}
/** A stored cut and not the surface of a part. */
export const isFlat = (p: FlowPart): boolean => planeOfPart(p) !== null;
/** The same plane, its normal on the side from which `from` looks. */
export const facing = (p: CutPlane, from: readonly [number, number, number]): CutPlane => (p.n[0] * from[0] + p.n[1] * from[1] + p.n[2] * from[2] < 0 ? { n: [-p.n[0], -p.n[1], -p.n[2]], d: -p.d } : p);

/** The cuts among `parts` that stand on one common mesh of the cross-section, sorted along the shaft; null when there are not two of them. */
export function stackOf(parts: readonly FlowPart[]): FlowStack | null {
  const flat = parts.filter((p) => p.mode === 'triangles' && p.index && p.positions.length >= 9).map((p) => {
    let lo = Infinity, hi = -Infinity;
    for (let i = 2; i < p.positions.length; i += 3) { lo = Math.min(lo, p.positions[i]); hi = Math.max(hi, p.positions[i]); }
    return { p, z: (lo + hi) / 2, thick: hi - lo };
  }).filter((x) => x.thick < 1e-3).sort((a, b) => a.z - b.z);
  const same = (a: FlowPart, b: FlowPart): boolean => {
    if (a.positions.length !== b.positions.length || a.index!.length !== b.index!.length) return false;
    for (let i = 0; i < a.index!.length; i += 1) if (a.index![i] !== b.index![i]) return false;
    for (let i = 0; i < a.positions.length; i += 3) if (Math.abs(a.positions[i] - b.positions[i]) > 1e-3 || Math.abs(a.positions[i + 1] - b.positions[i + 1]) > 1e-3) return false;
    return true;
  };
  const kept = flat.filter((x, i) => same(flat[0].p, x.p) && (i === 0 || x.z - flat[i - 1].z > 1e-6));
  if (kept.length < 2 || kept.length !== flat.length) return null;
  return { levels: kept.map((x) => x.p), z: kept.map((x) => x.z), index: kept[0].p.index!, count: kept[0].p.positions.length / 3 };
}

const TETS = [[0, 1, 2, 3], [1, 2, 3, 4], [2, 3, 4, 5]] as const;      // a prism (0 1 2 below, 3 4 5 above) as three tetrahedra

/** The cut of one copy of the stack, turned by `turnDeg` about the shaft: triangles (three points each) with the interpolated value at every point. */
export function cutStack(stack: FlowStack, field: string, plane: CutPlane, turnDeg = 0): { positions: Float32Array; values: Float32Array } {
  const a = turnDeg * Math.PI / 180, c = Math.cos(a), s = Math.sin(a);
  const nx = plane.n[0] * c + plane.n[1] * s, ny = -plane.n[0] * s + plane.n[1] * c, nz = plane.n[2];      // the plane seen from the copy that was not turned
  const { count, index, levels, z } = stack, xy = levels[0].positions, out: number[] = [], val: number[] = [];
  const side = new Float64Array(count * levels.length);
  for (let k = 0; k < levels.length; k += 1) for (let i = 0; i < count; i += 1) {
    const v = nx * xy[3 * i] + ny * xy[3 * i + 1] + nz * z[k] - plane.d;
    side[k * count + i] = Math.abs(v) < 1e-9 ? 1e-9 : v;     // a corner exactly on the plane counts as just above it: no hole and no double triangle
  }
  const node = new Int32Array(6), ids = new Int32Array(4);
  const push = (p: number, q: number): void => {             // the point of the edge p-q on the plane
    const f = side[p] / (side[p] - side[q]), pk = Math.floor(p / count), qk = Math.floor(q / count), pi = p - pk * count, qi = q - qk * count;
    const x = xy[3 * pi] + f * (xy[3 * qi] - xy[3 * pi]), y = xy[3 * pi + 1] + f * (xy[3 * qi + 1] - xy[3 * pi + 1]);
    out.push(c * x - s * y, s * x + c * y, z[pk] + f * (z[qk] - z[pk]));
    const vp = levels[pk].fields[field][pi], vq = levels[qk].fields[field][qi];
    val.push(vp + f * (vq - vp));
  };
  for (let k = 0; k + 1 < levels.length; k += 1) for (let t = 0; t < index.length; t += 3) {
    let up = 0;
    for (let j = 0; j < 3; j += 1) { node[j] = k * count + index[t + j]; node[j + 3] = node[j] + count; }
    for (let j = 0; j < 6; j += 1) if (side[node[j]] > 0) up += 1;
    if (up === 0 || up === 6) continue;
    for (const tet of TETS) {
      let hi = 0, lo = 3;                                    // corners above the plane first, corners below it last
      for (const j of tet) if (side[node[j]] > 0) ids[hi++] = node[j]; else ids[lo--] = node[j];
      if (hi === 0 || hi === 4) continue;
      if (hi === 1) { push(ids[0], ids[1]); push(ids[0], ids[2]); push(ids[0], ids[3]); }
      else if (hi === 3) { push(ids[3], ids[0]); push(ids[3], ids[1]); push(ids[3], ids[2]); }
      else {
        push(ids[0], ids[2]); push(ids[0], ids[3]); push(ids[1], ids[3]);
        push(ids[0], ids[2]); push(ids[1], ids[3]); push(ids[1], ids[2]);
      }
    }
  }
  return { positions: Float32Array.from(out), values: Float32Array.from(val) };
}

/** The normal of a plane given by two angles: `turn` about the shaft from +x, `tilt` out of the cross-section plane towards +z. */
export function normalOf(turnDeg: number, tiltDeg: number): [number, number, number] {
  const a = turnDeg * Math.PI / 180, b = tiltDeg * Math.PI / 180;
  return [Math.cos(b) * Math.cos(a), Math.cos(b) * Math.sin(a), Math.sin(b)];
}

/** The range that holds all but `rest` of the area at each end (of the points, for lines): a few hot edges must not push everything else into one colour. */
export function rangeMost(parts: readonly FlowPart[], field: string, rest = 0.02): [number, number] | null {
  const rows: [number, number][] = [];
  for (const { fields, index, mode, positions: p } of parts) {
    const v = fields[field];
    if (!v) continue;
    if (mode !== 'triangles') { for (const x of v) rows.push([x, 1e-9]); continue; }
    for (let t = 0, n = index ? index.length : v.length; t + 2 < n; t += 3) {
      const [a, b, c] = index ? [index[t], index[t + 1], index[t + 2]] : [t, t + 1, t + 2];
      const ux = p[3 * b] - p[3 * a], uy = p[3 * b + 1] - p[3 * a + 1], uz = p[3 * b + 2] - p[3 * a + 2], wx = p[3 * c] - p[3 * a], wy = p[3 * c + 1] - p[3 * a + 1], wz = p[3 * c + 2] - p[3 * a + 2];
      rows.push([(v[a] + v[b] + v[c]) / 3, Math.hypot(uy * wz - uz * wy, uz * wx - ux * wz, ux * wy - uy * wx)]);
    }
  }
  const all = rows.reduce((s, r) => s + r[1], 0);
  if (!(all > 0)) return null;
  rows.sort((x, y) => x[0] - y[0]);
  let sum = 0, lo = rows[0][0], hi = rows[rows.length - 1][0], found = false;
  for (const [x, w] of rows) { sum += w; if (!found && sum >= rest * all) { lo = x; found = true; } if (sum >= (1 - rest) * all) { hi = x; break; } }
  return hi > lo ? [lo, hi] : rangeOf(parts, field);
}

/** Every value of a field in the parts that hold it: smallest and largest. */
export function rangeOf(parts: readonly FlowPart[], field: string): [number, number] | null {
  let lo = Infinity, hi = -Infinity;
  for (const p of parts) for (const v of p.fields[field] ?? []) { if (v < lo) lo = v; if (v > hi) hi = v; }
  return lo <= hi ? [lo, hi] : null;
}
