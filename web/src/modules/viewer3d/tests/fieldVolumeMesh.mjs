// A ring sector of prisms with simple exact fields: iron (part 1), a magnet ring (part 2) and air (part 0).  Shared by the tests of the 3-D field view and its timing script.
import { pack } from '../internal/fieldVolumePack.ts';

export const RADII = { r0: 4, r1: 8, r2: 12, box: 16 }, HALF = 6, TOP = 10;
/** nr rings x na steps round the sector x nz slabs; two triangles per step.  sectorDeg 180 or 90 (antiperiodic), z >= 0 only. */
export function ringMesh({ nr = 12, na = 24, nz = 5, sectorDeg = 180 } = {}) {
  const a1 = (sectorDeg * Math.PI) / 180, V = (nr + 1) * (na + 1), T = 2 * nr * na, p2 = new Float64Array(2 * V), t2 = new Int32Array(3 * T), rad = new Float32Array(T);
  for (let i = 0; i <= nr; i++) for (let j = 0; j <= na; j++) {
    const r = RADII.r0 + ((RADII.box - RADII.r0) * i) / nr, a = (a1 * j) / na, v = i * (na + 1) + j; p2[v] = r * Math.cos(a); p2[V + v] = r * Math.sin(a);
  }
  let k = 0;
  for (let i = 0; i < nr; i++) for (let j = 0; j < na; j++) {
    const a = i * (na + 1) + j, b = a + 1, c = a + na + 1, d = c + 1, r = RADII.r0 + ((RADII.box - RADII.r0) * (i + 0.5)) / nr;
    for (const [x, y, z] of [[a, c, b], [b, c, d]]) { t2[k] = x; t2[T + k] = y; t2[2 * T + k] = z; rad[k] = r; k++; }
  }
  const z = Float64Array.from([...Array(nz + 1)].map((_, i) => (HALF * i) / nz).concat([HALF + 1, TOP])), S = z.length - 1, material = new Int16Array(S * T);
  for (let s = 0; s < S; s++) for (let j = 0; j < T; j++) material[s * T + j] = (z[s] + z[s + 1]) / 2 > HALF ? 0 : rad[j] < RADII.r1 ? 1 : rad[j] < RADII.r2 ? 2 : 0;
  const n = Math.round(360 / sectorDeg), copies = [];
  for (const mirror_z of [false, true]) for (let i = 0; i < n; i++) copies.push({ rot_deg: i * sectorDeg, mirror_z, sign: i % 2 ? -1 : 1 });
  const head = { kind: 'prism', regions: [{ id: 0, name: 'air', kind: 'air' }, { id: 1, name: 'rotor', kind: 'rotor' }, { id: 2, name: 'magnet_0', kind: 'magnet' }],
    symmetry: { sector_deg: sectorDeg, half_length: true, copies } };
  const arrays = { p2: { data: p2, shape: [2, V] }, t2: { data: t2, shape: [3, T] }, z: { data: z, shape: [S + 1] }, material: { data: material, shape: [S, T] } };
  return { head, arrays, buffer: () => pack(head, arrays), cells: S * T, V, T, S, z, p2, t2, material };
}
/** One number per cell corner from f(x, y, z). */
export function cornerField(m, f) {
  const out = new Float32Array(6 * m.cells);
  for (let s = 0; s < m.S; s++) for (let j = 0; j < m.T; j++) for (let c = 0; c < 6; c++) { const v = m.t2[(c % 3) * m.T + j]; out[6 * (s * m.T + j) + c] = f(m.p2[v], m.p2[m.V + v], m.z[s + (c > 2 ? 1 : 0)]); }
  return { comps: 1, location: 'corner', data: out };
}
export function uniform(m, b) { const d = new Float32Array(3 * m.cells); for (let k = 0; k < 3; k++) d.fill(b[k], k * m.cells, (k + 1) * m.cells); return { comps: 3, location: 'cell', data: d }; }
