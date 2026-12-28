// The picture of the 3-D field view: which pieces are computed again, what goes into the machine and what becomes a flat map; and the block the server writes.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { airReach, buffersOf, NO_VALUE, PictureMaker } from '../internal/fieldVolumeJob.ts';
import { pack, packedArrays } from '../internal/fieldVolumePack.ts';
import { HALF, ringMesh } from './fieldVolumeMesh.mjs';

const M = ringMesh();
const block = (b) => { const d = new Float32Array(3 * M.cells); for (let k = 0; k < 3; k++) d.fill(b[k], k * M.cells, (k + 1) * M.cells); return pack({ comps: 3, location: 'cell' }, { data: { data: d, shape: [3, M.cells] } }); };
const make = () => { const p = new PictureMaker(); p.load(M.buffer(), null); p.field('B', block([1, 0, 0])); return p; };
const ASK = { quantity: { field: 'B', part: 'mag' }, smooth: true, whole: true, hidden: [], bodies: true, faces: true, air: false, arrows: false, lines: false, outline: false, sections: [], arrowStep: 2, lineCount: 8, lineRadius: 9 };
const Z = { id: 'z', kind: 'z', pos: 2, on: true, cut: false }, CYL = { id: 'c', kind: 'cylinder', pos: 8.3, on: true, cut: false, flat: true };

test('only what changed is computed again', () => {
  const p = make(), a = p.picture({ ...ASK, sections: [Z] });
  assert.deepEqual(Object.keys(a.pieces).sort(), [...a.slots].sort()); assert.ok(a.slots.includes('body') && a.slots.includes('face:z:0'));
  const again = p.picture({ ...ASK, sections: [Z] }); assert.deepEqual(Object.keys(again.pieces), []); assert.deepEqual([...again.slots].sort(), [...a.slots].sort());
  const moved = p.picture({ ...ASK, sections: [{ ...Z, pos: 3 }] }); assert.ok(moved.pieces['face:z:0'] && !moved.pieces.body);
  p.dropFields(); const bare = p.picture({ ...ASK, sections: [Z] });
  assert.ok(bare.pieces.body.val.every((v) => v === Math.fround(NO_VALUE)), 'values of the old rotor angle stay'); assert.equal(bare.range, null);
});
test('the mesh switch draws the borders of the solved prisms and not those of the tetrahedra they are cut into', () => {
  const z0 = { ...Z, pos: 2.5 }, p = make(), off = p.picture({ ...ASK, sections: [z0] }); assert.ok(!off.slots.some((s) => s === 'mesh' || s.startsWith('facemesh')));
  const a = p.picture({ ...ASK, sections: [z0], mesh: true }); assert.deepEqual(Object.keys(a.pieces).sort(), ['facemesh:z:0', 'mesh'], 'only the lines are new');
  const level = [...new Set(M.z)].filter((z) => z <= HALF), s = a.pieces.mesh.pos, seen = new Set();
  for (let i = 0; i < s.length; i += 6) {
    const up = Math.abs(s[i + 2] - s[i + 5]) > 1e-4, along = Math.hypot(s[i] - s[i + 3], s[i + 1] - s[i + 4]) > 1e-4; assert.ok(up !== along, 'an edge of a prism lies in a level or goes straight up');
    for (const z of [s[i + 2], s[i + 5]]) assert.ok(level.some((l) => Math.abs(Math.abs(z) - l) < 1e-4));
    const ends = [s.slice(i, i + 3), s.slice(i + 3, i + 6)].map((v) => [...v].map((x) => x.toFixed(3)).join()).sort().join('|'); seen.add(ends);
  }
  assert.ok(seen.size > 500 && s.length / 6 < 3 * seen.size, `${seen.size} different lines, ${s.length / 6} drawn`);
  // a plane across the shaft cuts every solid column once: what is drawn is the outline of every triangle, and nothing across it
  const f = a.pieces['facemesh:z:0'].pos, copies = 2; let drawn = 0, sides = 0;
  for (let i = 0; i < f.length; i += 6) drawn += Math.hypot(f[i] - f[i + 3], f[i + 1] - f[i + 4]);
  for (let j = 0; j < M.T; j++) { if (M.material[j] === 0) continue; const v = [0, 1, 2].map((k) => M.t2[k * M.T + j]); for (let k = 0; k < 3; k++) { const u = v[k], w = v[(k + 1) % 3]; sides += Math.hypot(M.p2[u] - M.p2[w], M.p2[M.V + u] - M.p2[M.V + w]); } }
  assert.ok(Math.abs(drawn / (copies * sides) - 1) < 1e-4, `${drawn} instead of ${copies * sides}`);
  for (let i = 2; i < f.length; i += 3) assert.ok(Math.abs(f[i] - 2.5) < 1e-5);
});
test('the losses of the mesh and of the strips are one picture on one scale', () => {
  const one = (v) => pack({ comps: 1, location: 'cell' }, { data: { data: new Float32Array(M.cells).fill(v), shape: [M.cells] } });
  const p = new PictureMaker(), ask = { ...ASK, quantity: { field: 'loss', part: 'value', coil: 'coil_p' } }; p.load(M.buffer(), M.buffer());
  p.field('loss', one(2)); const iron = p.picture(ask); assert.ok(Math.abs(iron.range.min - 2) < 1e-4 && Math.abs(iron.range.max - 2) < 1e-4); assert.ok(iron.pieces.coil.val.every((v) => v === Math.fround(NO_VALUE)));
  p.field('coil_p', one(50)); const both = p.picture(ask);
  assert.ok(Math.abs(both.range.min - 2) < 1e-4 && Math.abs(both.range.max - 50) < 1e-3); assert.ok(both.pieces.body.val.every((v) => Math.abs(v - 2) < 1e-4) && both.pieces.coil.val.every((v) => Math.abs(v - 50) < 1e-3));
  const q = new PictureMaker(); q.load(M.buffer(), M.buffer()); q.field('coil_p', one(50)); assert.ok(Math.abs(q.picture(ask).range.max - 50) < 1e-3, 'copper alone');
});
test('a mesh without a field shows its air on a section like a part, and beside a field that is not there yet it does not', () => {
  const p = new PictureMaker(); p.load(M.buffer(), null); const none = { ...ASK, quantity: { field: '', part: 'mag' }, sections: [{ ...Z, pos: 2.5 }], mesh: true };
  const size = (r) => { const a = p.picture(r); return [a.pieces['face:z:0'].reg.length, a.pieces['facemesh:z:0'].pos.length, a.range]; };
  const [f0, l0] = size(none), [f1, l1, range] = size({ ...none, air: true }); assert.ok(f1 > f0 && l1 > l0, 'faces and lines of the air'); assert.equal(range, null);
  assert.equal(size({ ...none, quantity: ASK.quantity, air: true })[0], f0);
});
test('an unrolled cylinder is a map and not a ring in the machine; its values are those of the field', () => {
  const a = make().picture({ ...ASK, quantity: { field: 'B', part: 'r' }, sections: [CYL] }), m = a.maps.c;
  assert.deepEqual(a.mapSlots, ['c']); assert.ok(!a.slots.some((s) => s.startsWith('face:c')));
  for (const u of [10, 95, 200, 330]) { const i = Math.floor((u - m.u0) / m.du), j = Math.floor(m.h / 2), v = m.data[j * m.w + i]; assert.ok(Math.abs(v - Math.cos((u * Math.PI) / 180)) < 0.02, `${u} degrees: ${v}`); }
  const drawn = make().picture({ ...ASK, sections: [{ ...CYL, flat: false }] }); assert.ok(drawn.slots.some((s) => s.startsWith('face:c'))); assert.deepEqual(drawn.mapSlots, []);
});
test('the air of a section and of a map ends a little beyond the machine', () => {
  const a = make().picture({ ...ASK, air: true, sections: [Z, CYL] }), lim = airReach({ r: 12, z0: -HALF, z1: HALF }), p = a.pieces['face:z:0'].pos; let far = 0;
  for (let i = 0; i < p.length; i += 3) far = Math.max(far, Math.hypot(p[i], p[i + 1]));
  assert.ok(far >= lim.r - 0.01 && far < 16, `air up to ${far}, limit ${lim.r}`); const m = a.maps.c; assert.ok(m.v0 >= -lim.z - Math.abs(m.dv) && m.v0 + m.h * m.dv <= lim.z + Math.abs(m.dv));
});
test('arrows on a coloured face are ink, and they stand on the section', () => {
  const a = make().picture({ ...ASK, arrows: true, sections: [Z] }).pieces.arrows, ink = Math.fround(NO_VALUE); let dark = 0, air = 0;
  for (let i = 0; i < a.val.length; i++) if (a.val[i] === ink) dark++; else { air++; assert.ok(a.reg[i] === 0 && Math.abs(a.val[i] - 1) < 1e-5, 'in the air the colour is the magnitude'); }
  assert.ok(dark > 0 && air > 0, 'arrows in the parts and, with Air off, in the air as well');
  // the air painted too: ink everywhere; another quantity on the screen: its scale is not the one of the arrows
  for (const more of [{ air: true }, { quantity: { field: 'B', part: 'z' } }]) assert.ok(make().picture({ ...ASK, ...more, arrows: true, sections: [Z] }).pieces.arrows.val.every((v) => v === ink));
  // without a section and with the air switched on they stand in the air too, coloured, and none of them outside the picture's reach
  const some = (more) => make().picture({ ...ASK, bodies: true, arrows: true, sections: [], ...more }).pieces.arrows, plain = some({ air: false }), full = some({ air: true });
  assert.ok(full.val.length > plain.val.length && full.val.slice(plain.val.length).some((v) => v !== ink)); assert.deepEqual(full.val.slice(0, plain.val.length), plain.val);
  const free = make().picture({ ...ASK, bodies: false, faces: false, arrows: true, sections: [] }).pieces.arrows; assert.ok(free.val.some((v) => Math.abs(v - 1) < 1e-5));
});
test('a plane exactly on the end face is not empty, and its arrows stand in the air in front of it', () => {
  const at = (pos) => make().picture({ ...ASK, arrows: true, sections: [{ ...Z, pos }] }).pieces;
  const area = (p) => { let s = 0; for (let i = 0; i < p.length; i += 9) s += Math.abs((p[i + 3] - p[i]) * (p[i + 7] - p[i + 1]) - (p[i + 6] - p[i]) * (p[i + 4] - p[i + 1])) / 2; return s; };
  const inside = area(at(HALF - 0.5)['face:z:0'].pos);
  for (const pos of [HALF, -HALF]) { const p = at(pos); assert.ok(Math.abs(area(p['face:z:0'].pos) / inside - 1) < 1e-3, `z ${pos}: the whole face, once`); assert.ok(p.arrows.pos.length > 0); }
  // a border inside the stack: one face, not two on top of each other
  assert.ok(Math.abs(area(at(HALF / 5)['face:z:0'].pos) / inside - 1) < 1e-3);
  assert.ok(Math.abs(area(at(0)['face:z:0'].pos) / inside - 1) < 1e-3, 'the middle, where the mirrored half begins');
  const front = at(HALF + 0.3); assert.ok(!front['face:z:0'] || front['face:z:0'].pos.length === 0); assert.ok(front.arrows.pos.length > 0, 'in front of the stack there is only air, and it has arrows');
});
test('hidden parts leave the picture; a buffer is handed over once', () => {
  const p = make(), all = p.picture(ASK), one = p.picture({ ...ASK, hidden: [2] }).pieces.body;
  assert.ok(one.reg.every((r) => r !== 2) && one.pos.length < all.pieces.body.pos.length); const b = buffersOf(all); assert.equal(new Set(b).size, b.length);
});
test('the block written by the server (field3d/pack.py) is read as it was meant', () => {
  // the same text stands in tests/test_field3d.py, where Python has to write exactly these bytes
  const py = fs.readFileSync(new URL('../../../../../tests/test_field3d.py', import.meta.url), 'utf8'), b64 = /BLOCK_B64 = "([^"]+)"/.exec(py)[1], raw = Buffer.from(b64, 'base64');
  const { head, arrays } = packedArrays(raw.buffer.slice(raw.byteOffset, raw.byteOffset + raw.length));
  assert.deepEqual([head.comps, head.name], [3, 'Б']); assert.deepEqual([...arrays.data.data], [1.5, -2.25, 0, 3, Math.fround(1e-3), -7]); assert.deepEqual(arrays.data.shape, [3, 2]);
  assert.deepEqual([...arrays.part.data], [-1, 2, 300]); assert.deepEqual([...arrays.t.data], [0, 70000]);
});
test('the steps of a logarithmic scale are told apart', async () => {
  const { fmtLog } = await import('../internal/fieldScale.ts');
  assert.deepEqual([0.07, 0.1, 0.142, 1.61, 3.05, 450].map(fmtLog), ['0.07', '0.1', '0.14', '1.6', '3', '450']);
});
