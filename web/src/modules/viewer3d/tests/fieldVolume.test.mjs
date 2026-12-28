// The 3-D field view on a mesh whose fields are known exactly: cuts, copies, surfaces, points, lines, maps.
import test from 'node:test';
import assert from 'node:assert/strict';
import { volumeFrom, FieldVolume } from '../internal/fieldVolume.ts';
import { pack, packedArrays } from '../internal/fieldVolumePack.ts';
import { clipUniforms, normalFrom, anglesOf, planeAxes, sectionPlan, visibleAt } from '../internal/fieldSections.ts';
import { arrowLength, arrowSites, arrowsOn, flatMap, tubes } from '../internal/fieldVolumeShapes.ts';
import { ringMesh, cornerField, uniform, HALF } from './fieldVolumeMesh.mjs';

const near = (a, b, tol, what = '') => assert.ok(Math.abs(a - b) <= tol, `${what} ${a} instead of ${b}`);
const solid = (r) => r !== 0, all = () => true;
const area = (s, only = () => true) => { let a = 0; for (let i = 0; i < s.tet.length; i++) { if (!only(s.reg[3 * i])) continue; const p = s.pos.subarray(9 * i, 9 * i + 9), u = [p[3] - p[0], p[4] - p[1], p[5] - p[2]], v = [p[6] - p[0], p[7] - p[1], p[8] - p[2]];
  a += Math.hypot(u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]) / 2; } return a; };

const M = ringMesh(), vol = volumeFrom(M.buffer());
vol.setField('B', uniform(M, [1, 0, 0]));                        // uniform across the shaft: antiperiodic over 180 degrees, even in z, so every copy must show the same vector
vol.setField('f', cornerField(M, (x, y, z) => x + 2 * y + 3 * z));

test('the file: what is packed comes back, and a foreign file is refused', () => {
  const { head, arrays } = packedArrays(pack({ a: 1 }, { x: { data: Float32Array.of(1, 2, 3), shape: [3] }, y: { data: Int16Array.of(-5), shape: [1] } }));
  assert.equal(head.a, 1); assert.deepEqual([...arrays.x.data], [1, 2, 3]); assert.deepEqual([...arrays.y.data], [-5]);
  assert.throws(() => packedArrays(new ArrayBuffer(64)), /not a 3-D field file/);
});

test('prisms become tetrahedra: volume kept, solid cells first, nodes split between the parts', () => {
  assert.equal(vol.nTet, 3 * M.cells);
  let v = 0; for (const s of [1, 2]) { const f = vol.cutPlane([0, 0, 1], 3, null, { use: (r) => r === s, smooth: true }); v += area(f) * 2 * HALF; }
  near(v, Math.PI * (144 - 16) * 2 * HALF, 0.02 * v, 'volume of the solid parts');
  for (let i = 0; i < vol.nTet; i++) assert.equal(vol.reg[i] !== 0, i < vol.nSolid);
  const owner = new Map(); for (let i = 0; i < vol.nTet; i++) for (let k = 0; k < 4; k++) { const n = vol.tet[4 * i + k]; if (!owner.has(n)) owner.set(n, vol.reg[i]); assert.equal(owner.get(n), vol.reg[i]); }
});

test('a cut through the whole machine: all four copies, the right area, exact values of a linear field', () => {
  const q = { field: 'f', part: 'value' };
  const zcut = vol.cutPlane([0, 0, 1], 2.3, q, { use: solid, smooth: true });
  near(area(zcut), Math.PI * (144 - 16), 3, 'section across the shaft');
  const x = vol.cutPlane([1, 0, 0], 0.5, q, { use: solid, smooth: true });
  near(area(x), 2 * 2 * HALF * (Math.sqrt(144 - 0.25) - Math.sqrt(16 - 0.25)), 0.6, 'section along the shaft');
  for (const s of [zcut, x]) for (let i = 0; i < s.val.length; i += 7) {
    const b = [0, 0, 0], ci = vol.toBase(s.pos[3 * i], s.pos[3 * i + 1], s.pos[3 * i + 2], b);
    if (ci !== s.copy[Math.floor(i / 3)]) continue;                                                       // a point exactly between two copies
    near(s.val[i], b[0] + 2 * b[1] + 3 * b[2], 2e-3, 'value on the cut');
  }
});

test('the plane between the two halves is cut once', () => {
  const s = vol.cutPlane([0, 0, 1], 0, null, { use: solid, smooth: true });
  near(area(s), Math.PI * (144 - 16), 3);
  near(area(vol.cutPlane([0, 1, 0], 0, null, { use: solid, smooth: true })), 2 * 2 * HALF * 8, 0.2, 'the plane between the sectors');
});

test('last digits of the corners on the border of the solved sector do not make holes in a cut along it', () => {
  const N = ringMesh(); for (let v = 0; v < N.V; v++) if (Math.abs(N.p2[N.V + v]) < 1e-9) N.p2[N.V + v] = [3e-6, -3e-6, 0, 1e-6][v % 4];
  const noisy = volumeFrom(N.buffer()), full = (only) => area(noisy.cutPlane([0, 1, 0], 0, null, { use: all, smooth: true, air: true }), only);
  near(full(solid), 2 * 2 * HALF * 8, 0.2, 'solid'); near(full((r) => r === 0), 2 * (2 * HALF * 4 + 2 * 4 * 12), 0.3, 'air');
});

test('a tilted plane lies in its plane', () => {
  const n = normalFrom(35, 20), s = vol.cutPlane(n, 1.5, null, { use: solid, smooth: true });
  assert.ok(s.tet.length > 100);
  for (let i = 0; i < s.pos.length; i += 3) near(s.pos[i] * n[0] + s.pos[i + 1] * n[1] + s.pos[i + 2] * n[2], 1.5, 1e-4);
});

test('vectors turn with the copies: a uniform field reads the same everywhere', () => {
  for (const smooth of [true, false]) {
    for (const [part, want] of [['x', () => 1], ['y', () => 0], ['z', () => 0], ['mag', () => 1], ['r', (x, y) => x / Math.hypot(x, y)], ['t', (x, y) => -y / Math.hypot(x, y)]]) {
      const s = vol.cutPlane([0, 0, 1], -1.1, { field: 'B', part }, { use: solid, smooth });
      for (let i = 0; i < s.val.length; i += 5) near(s.val[i], want(s.pos[3 * i], s.pos[3 * i + 1]), smooth || part.length === 1 && 'xyz'.includes(part) ? 0.02 : 0.2, `B${part} smooth ${smooth}`);
    }
  }
  const j = ringMesh(), v = volumeFrom(j.buffer()); v.setField('J', uniform(j, [0, 0, 1]));           // a current along the shaft keeps its direction in the mirrored half, a field turns
  const s = v.cutPlane([0, 0, 1], -2, { field: 'J', part: 'z' }, { use: solid, smooth: true });
  for (let i = 0; i < s.val.length; i += 11) near(s.val[i], v.copies[s.copy[Math.floor(i / 3)]].sign, 1e-6);
  v.setField('B', uniform(j, [0, 0, 1]));
  const b = v.cutPlane([0, 0, 1], -2, { field: 'B', part: 'z' }, { use: solid, smooth: true });
  for (let i = 0; i < b.val.length; i += 11) near(b.val[i], -v.copies[b.copy[Math.floor(i / 3)]].sign, 1e-6);
});

test('the cylinder: on the radius, the whole height, unrolled over 360 degrees', () => {
  const s = vol.cutCylinder(10, { field: 'B', part: 'r' }, { use: all, air: true, smooth: true });
  for (let i = 0; i < s.pos.length; i += 3) near(Math.hypot(s.pos[i], s.pos[i + 1]), 10, 1e-4);
  near(area(s, solid), 2 * Math.PI * 10 * 2 * HALF, 6);
  const m = flatMap(s, { r: 10 }, { width: 720, airId: 0 });
  assert.equal(m.u0, 0); near(m.du * m.w, 360, 1e-9); near(m.v0, -10, 1e-3); near(m.dv * m.h, 20, 1e-3);
  const row = Math.floor(m.h / 2); let holes = 0;
  for (let x = 0; x < m.w; x++) { const v = m.data[row * m.w + x]; if (Number.isNaN(v)) holes++; else near(v, Math.cos(((x + 0.5) * m.du * Math.PI) / 180), 0.03, `Br at ${x}`); }
  assert.ok(holes <= 2, `${holes} holes`);
  assert.equal(m.reg[row * m.w + 5], 2);
});

test('surfaces: closed for one copy, without the inner planes for the whole machine', () => {
  const one = vol.surfaceSoup(null, { use: solid, smooth: true, copies: [0], closed: true });
  const whole = vol.surfaceSoup(null, { use: (r) => r === 2, smooth: true, copies: [0, 1, 2, 3], closed: false });
  near(area(whole), 2 * Math.PI * (12 + 8) * 2 * HALF + 2 * Math.PI * (144 - 64), 12, 'outer, inner and end faces of the magnet ring');
  near(area(one, (r) => r === 2), (area(whole) / 4) + Math.PI * (144 - 64) / 2 + 2 * 4 * HALF, 4, 'one sector closed by its three inner planes');
  assert.ok(vol.outlineSegments({ use: solid, copies: [0, 1, 2, 3], closed: false }).length > 0);
  assert.ok(vol.sectionOutline({ use: solid, copies: [0, 1, 2, 3] }, { n: [0, 0, 1], d: 1 }).length > 0);
});

test('a point: value, part, and nothing outside', () => {
  const p = vol.probe({ field: 'B', part: 'r' }, true, -10, 0.01, -3);
  assert.equal(p.reg, 2); near(p.value, -1, 0.02);
  assert.equal(vol.probe({ field: 'B', part: 'r' }, true, 6, 0.01, 3).reg, 1);
  assert.equal(vol.probe({ field: 'B', part: 'mag' }, true, 100, 0, 0), null);
  for (let i = 0; i < vol.nTet; i += 37) { const c = [0, 0, 0]; for (let k = 0; k < 4; k++) for (let d = 0; d < 3; d++) c[d] += vol.pos[3 * vol.tet[4 * i + k] + d] / 4; assert.equal(vol.reg[vol.locate(...c)], vol.reg[i]); }
});

test('no value is no value: a part without the field has no colour and does not enter the range', () => {
  const m = ringMesh(), v = volumeFrom(m.buffer()), d = new Float32Array(m.cells).fill(NaN);
  for (let s = 0; s < m.S; s++) for (let j = 0; j < m.T; j++) if (m.arrays.material.data[s * m.T + j] === 2) d[s * m.T + j] = 5;
  v.setField('demag_margin', { comps: 1, location: 'cell', data: d });
  const s = v.cutPlane([0, 0, 1], 1, { field: 'demag_margin', part: 'value' }, { use: solid, smooth: true });
  for (let i = 0; i < s.val.length; i++) { if (s.reg[i] === 2) near(s.val[i], 5, 1e-4); else assert.ok(Number.isNaN(s.val[i])); }
  const r = v.range({ field: 'demag_margin', part: 'value' }, true, solid, true);
  near(r.min, 5, 1e-4); near(r.max, 5, 1e-4); assert.equal(r.maxReg, 2);
  assert.ok(Number.isNaN(v.range({ field: 'demag_margin', part: 'value' }, true, (x) => x === 1, true).max));
});

test('the range names the place of the largest value', () => {
  const r = vol.range({ field: 'f', part: 'value' }, true, solid, false);
  near(r.maxAt[0] + 2 * r.maxAt[1] + 3 * r.maxAt[2], r.max, 1e-3); assert.ok(r.lo > r.min && r.hi < r.max);
});

test('field lines of a uniform field are straight', () => {
  const l = vol.fieldLines('B', { r: 10, count: 12, levels: [1] });
  assert.ok(l.start.length > 6);
  for (let i = 0; i + 1 < l.start.length; i++) { const a = 3 * l.start[i], b = 3 * (l.start[i + 1] - 1); near(l.pos[a + 1], l.pos[b + 1], 0.02); near(l.pos[a + 2], 1, 1e-3); assert.ok(l.pos[b] - l.pos[a] > 3, 'along +x'); }
  const t = tubes(l, 0.1); assert.equal(t.pos.length, 3 * t.val.length); assert.ok(t.val.length > 0);
});

test('a field line goes round once, not many times', () => {
  const m = ringMesh({ nr: 30, na: 60 }), v = volumeFrom(m.buffer());                                     // a screw about (0, 10), nothing beyond 5 mm of it: no line meets its start
  const near10 = (g) => cornerField(m, (x, y) => (Math.hypot(x, y - 10) < 5 ? g(x, y) : 0)).data, c = [near10((x, y) => 10 - y), near10((x) => x), near10(() => 0.3)], d = new Float32Array(3 * m.cells);
  for (const k of [0, 1, 2]) for (let i = 0; i < m.cells; i++) for (let j = 0; j < 6; j++) d[k * m.cells + i] += c[k][6 * i + j] / 6;
  v.setField('B', { comps: 3, location: 'cell', data: d });
  const l = v.fieldLines('B', { r: 10, count: 12, levels: [1], base: true });
  let round = 0;
  for (let i = 0; i + 1 < l.start.length; i++) {
    let turned = 0;
    for (let k = l.start[i] + 1; k < l.start[i + 1]; k++) { const p = Math.atan2(l.pos[3 * k - 2] - 10, l.pos[3 * k - 3]), q = Math.atan2(l.pos[3 * k + 1] - 10, l.pos[3 * k]); turned += Math.atan2(Math.sin(q - p), Math.cos(q - p)); }
    assert.ok(turned < 1.15 * 2 * Math.PI, `line ${i} turned ${turned}`); if (turned > 0.85 * 2 * Math.PI) round++;
  }
  assert.ok(round > 6, `${round} lines went round`);
});

test('sections: what is taken away and which faces are cut', () => {
  const on = { on: true, cut: true };
  const { groups, faces } = sectionPlan([{ id: 'a', kind: 'z', pos: 2, ...on }, { id: 'b', kind: 'sector', from: 270, to: 360, ...on }, { id: 'c', kind: 'x', pos: 0, on: true, cut: false }, { id: 'd', kind: 'y', pos: 0, on: false, cut: true }]);
  assert.equal(groups.length, 2); assert.deepEqual(faces.map((f) => f.id), ['a', 'b', 'b', 'c']);
  assert.equal(visibleAt(groups, [1, 1, 3]), false); assert.equal(visibleAt(groups, [1, 1, 1]), true); assert.equal(visibleAt(groups, [1, -1, 1]), false); assert.equal(visibleAt(groups, [-1, -1, 1]), true);
  const f = faces[1];                                                                                  // the face at 270 degrees: only the half that points to 270
  assert.equal(visibleAt(groups, [0, -5, 1], f.group, f.own), true); assert.equal(visibleAt(groups, [0, 5, 1], f.group, f.own), false); assert.equal(visibleAt(groups, [0, -5, 3], f.group, f.own), false);
  const wide = sectionPlan([{ id: 'w', kind: 'sector', from: 0, to: 270, ...on }]).groups;
  assert.equal(visibleAt(wide, [1, 1, 0]), false); assert.equal(visibleAt(wide, [-1, -1, 0]), false); assert.equal(visibleAt(wide, [1, -1, 0]), true);
  const box = sectionPlan([{ id: 'x', kind: 'box', min: [0, 0, 0], max: [5, 5, 5], ...on }]);
  assert.equal(box.faces.length, 6); assert.equal(visibleAt(box.groups, [1, 1, 1]), false); assert.equal(visibleAt(box.groups, [6, 1, 1]), true);
  const cyl = sectionPlan([{ id: 'r', kind: 'cylinder', pos: 10, ...on }]).groups;
  assert.equal(visibleAt(cyl, [11, 0, 0]), false); assert.equal(visibleAt(cyl, [9, 0, 0]), true);
  const u = clipUniforms([...groups, ...cyl]); assert.equal(u.count, 4); assert.deepEqual([...u.kind.subarray(0, 8)], [0, 0, 0, 1, 0, 1, 1, 2]);
});

test('the free plane: angles there and back, axes right-handed', () => {
  for (const [t, a] of [[0, 0], [30, 45], [90, 270], [120, 10]]) { const g = anglesOf(normalFrom(t, a)); near(g.tilt, t, 1e-6); if (t > 0) near(g.turn, a, 1e-6); }
  const n = normalFrom(40, 70), [u, v] = planeAxes(n), c = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]];
  for (let k = 0; k < 3; k++) near(c[k], n[k], 1e-9);
});

test('arrows sit on the section, point along the field and leave out what is cut away', () => {
  const plan = sectionPlan([{ id: 'z', kind: 'z', pos: 1, on: true, cut: true }, { id: 's', kind: 'sector', from: 270, to: 360, on: true, cut: true }]);
  const soup = vol.cutPlane([0, 0, 1], 1, null, { use: solid, smooth: true }), a = arrowsOn(vol, [{ soup, face: plan.faces[0] }], 'B', { step: 2, top: 1, groups: plan.groups });
  assert.ok(a.shown > 20 && a.shown < 200, `${a.shown}`); const per = a.pos.length / a.shown;
  for (let i = 0; i < a.shown; i++) { let x = 0, y = 0; for (let k = 0; k < per; k += 3) { x += a.pos[i * per + k]; y += a.pos[i * per + k + 1]; } assert.ok(!(x > 60 && y < -60), 'an arrow in the sector that is cut away'); }
  near(a.val[0], 1, 1e-6);
});

test('arrows stand on an even grid whatever the cells are, denser on demand, and in a row along the gap', () => {
  const air = vol.airId, face = { n: [0, 0, 1], d: 1 }, soup = vol.cutPlane(face.n, face.d, null, { use: () => true, smooth: true, air: true });
  const n = (step, more = {}) => arrowSites(soup, face, { step, airId: air, ...more }), a = n(4), b = n(2);
  assert.ok(Math.abs(b.length / a.length - 4) < 0.6, `${a.length} -> ${b.length}`); for (const e of a) near(e.p[2], 1, 1e-5);
  assert.equal(new Set(a.map((e) => e.p.map((x) => x.toFixed(3)).join())).size, a.length, 'one arrow in one place');
  const R = Math.max(...a.map((e) => Math.hypot(e.p[0], e.p[1]))) * 0.6, g = n(4, { gapR: R }), row = g.filter((e) => Math.abs(Math.hypot(e.p[0], e.p[1]) - R) < 1e-3);
  assert.ok(row.length >= Math.floor((2 * Math.PI * R) / 4) - 1, `${row.length} in the gap`);
  assert.ok(n(4, { within: { r: R, z: 99 } }).every((e) => vol.reg[e.tet] !== air || Math.hypot(e.p[0], e.p[1]) <= R + 1e-6));
  const round = arrowSites(vol.cutCylinder(R, null, { use: () => true, smooth: true, air: true }), { r: R }, { step: 4, airId: air }); assert.ok(round.length > 10); for (const e of round) near(Math.hypot(e.p[0], e.p[1]), R, 1e-3);
  assert.ok(arrowLength(0.01) > 0.4 && arrowLength(0.01) < arrowLength(0.1) && arrowLength(0.1) < arrowLength(1) && arrowLength(1) === arrowLength(3));
});

test('the winding: strips of their own, a value per strip', () => {
  const box = (x0) => [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [0, 0, 5], [1, 0, 5], [1, 1, 5], [0, 1, 5]].map(([x, y, z]) => [x + x0, y, z]);
  const K = 2, x = new Float32Array(24 * K); [box(2), box(4)].forEach((b, i) => b.forEach((p, c) => p.forEach((v, d) => { x[d * 8 * K + c * K + i] = v; })));
  const v = volumeFrom(pack({ kind: 'hex', regions: [{ id: 3, name: 'coil', kind: 'coil' }], symmetry: {} }, { x: { data: x, shape: [3, 8, K] }, cell_region: { data: Int16Array.of(3, 3), shape: [K] } }));
  assert.ok(v instanceof FieldVolume); v.setField('p_cu', { comps: 1, location: 'cell', data: Float32Array.of(7, 9) });
  const s = v.cutPlane([0, 0, 1], 2.5, { field: 'p_cu', part: 'value' }, { use: all, smooth: false }); near(area(s), 2, 1e-5);
  assert.deepEqual([...new Set(s.val)].sort(), [7, 9]);
  near(area(v.surfaceSoup(null, { use: all, smooth: true, copies: [0], closed: true })), 2 * (4 * 5 + 2), 1e-4);
});

/** Two pieces of one strip along z, as the solver writes them: no node shared, and which sides lie on the surface. */
function strip(copies = [{}]) {
  const piece = (z0, z1) => [z0, z1].flatMap((z) => [[2, 1, z], [3, 1, z], [3, 0, z], [2, 0, z]]), K = 2, x = new Float32Array(24 * K);
  [piece(0, 1), piece(1, 2)].forEach((b, i) => b.forEach((p, c) => p.forEach((v, d) => { x[d * 8 * K + c * K + i] = v; })));
  return volumeFrom(pack({ kind: 'hex', regions: [{ id: 64, name: 'coil_A', kind: 'coil', phase: 'A' }], symmetry: { sector_deg: 360 / copies.length, copies } },
    { x: { data: x, shape: [3, 8, K] }, cell_region: { data: Int16Array.of(64, 64), shape: [K] }, faces: { data: Uint8Array.of(0b111101, 0b111110), shape: [K] } }));
}
test('the pieces of a strip: only its outside is drawn, values run on from piece to piece, the cut is painted', () => {
  const v = strip(), o = { use: all, smooth: false, copies: [0], closed: true };
  near(area(v.surfaceSoup(null, o)), 4 * 2 + 2, 1e-5); assert.equal(v.nNodes, 12);
  v.setField('coil_J', { comps: 1, location: 'cell', data: Float32Array.of(2, 4) });
  const s = v.cutPlane([0, 0, 1], 0.5, { field: 'coil_J', part: 'value' }, { use: all, smooth: false }); near(area(s), 1, 1e-5); assert.deepEqual([...new Set(s.val)], [2]);
  const mid = v.cutPlane([0, 0, 1], 1 - 1e-4, { field: 'coil_J', part: 'value' }, { use: all, smooth: true }); for (const x of mid.val) assert.ok(x > 2.3 && x < 3.7, `${x}`);
});
test('a current along the wire turns round in every other sector, its size does not', () => {
  const v = strip([{ rot_deg: 0, sign: 1 }, { rot_deg: 180, sign: -1 }]); for (const f of ['coil_J', 'coil_J_eddy']) v.setField(f, { comps: 1, location: 'cell', data: Float32Array.of(-5, 7) });
  assert.deepEqual([...v.scalar({ field: 'coil_J', part: 'value' }, 1, false)].filter((_, i, a) => a.indexOf(a[i]) === i).sort(), [-7, 5]);
  for (const c of [0, 1]) assert.deepEqual([...new Set(v.scalar({ field: 'coil_J_eddy', part: 'mag' }, c, false))].sort(), [5, 7]);
  const r = v.range({ field: 'coil_J', part: 'value' }, false, all, true); assert.equal(r.min, -7); assert.equal(r.max, 7);
  v.setField('coil_p', { comps: 1, location: 'cell', data: Float32Array.of(1, 2) }); assert.deepEqual([...new Set(v.scalar({ field: 'coil_p', part: 'value' }, 1, false))].sort(), [1, 2]);
});
