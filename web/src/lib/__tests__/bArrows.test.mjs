import { test } from 'node:test';
import assert from 'node:assert/strict';
import { bArrows, curlA, gapOf } from '../bArrows.ts';

/** a square plate of `n` by `n` cells from -1 to 1 */
const plate = (n, A) => { const V = [], T = [], at = (i, j) => i * (n + 1) + j; for (let i = 0; i <= n; i++) for (let j = 0; j <= n; j++) V.push([-1 + (2 * i) / n, -1 + (2 * j) / n]);
  for (let i = 0; i < n; i++) for (let j = 0; j < n; j++) T.push([at(i, j), at(i + 1, j), at(i, j + 1)], [at(i + 1, j), at(i + 1, j + 1), at(i, j + 1)]); return { vertices: V, triangles: T, A_z_per_node: V.map(([x, y]) => A(x, y)) }; };

test('B is the curl of A: dA/dy to the right, minus dA/dx up, for both turning senses of a triangle', () => {
  for (const p of [[[0, 0], [1, 0], [0, 1]], [[0, 0], [0, 1], [1, 0]]]) { const b = curlA(p, p.map(([x, y]) => 0.3 * x + 0.7 * y)); assert.ok(Math.abs(b[0] - 0.7) < 1e-12 && Math.abs(b[1] + 0.3) < 1e-12); }
});
test('arrows stand on an even grid whatever the mesh, and point along the field', () => {
  const few = bArrows(plate(2, (x, y) => y), { step: 0.25, S: 1000 }), many = bArrows(plate(20, (x, y) => y), { step: 0.25, S: 1000 });
  assert.equal(few.at.length, many.at.length); assert.ok(few.at.length >= 49);
  assert.ok(few.bx.every((v) => Math.abs(v - 1) < 1e-9) && few.by.every((v) => Math.abs(v) < 1e-9)); assert.equal(few.fill.length, 27 * few.at.length);
  // the tip (last corner) lies to the right of the tail (first corner)
  assert.ok(few.fill[24] > few.fill[0] && Math.abs(few.fill[25] - (few.fill[1] + few.fill[4]) / 2) < 1e-3);
});
test('a row stands in the air gap, and a weak field still has a readable arrow', () => {
  const f = plate(40, (x, y) => (Math.hypot(x, y) < 0.5 ? 0.01 * y : y)), a = bArrows(f, { step: 0.2, S: 1, gap: [0.45, 0.55] });
  const on = a.at.filter(([x, y]) => Math.abs(Math.hypot(x, y) - 0.5) < 1e-9); assert.equal(on.length, 16);
  const len = a.at.map((_, i) => Math.hypot(a.fill[27 * i + 24] - (a.fill[27 * i] + a.fill[27 * i + 3]) / 2, a.fill[27 * i + 25] - (a.fill[27 * i + 1] + a.fill[27 * i + 4]) / 2)); assert.ok(Math.min(...len) > 0.5 * Math.max(...len));
});
test('no potential in the result, no arrows', () => { assert.equal(bArrows(plate(2, () => 0), { step: 0.2, S: 1 }), null); assert.equal(bArrows({ ...plate(2, () => 1), A_z_per_node: undefined }, { step: 0.2, S: 1 }), null); });
test('the gap lies between what turns and what stands, whichever is inside', () => {
  const f = { vertices: [[1, 0], [0, 1], [-1, 0], [2, 0], [0, 2], [-2, 0]], triangles: [[0, 1, 2], [3, 4, 5]] };
  assert.deepEqual(gapOf(f, (i) => (i ? 2 : 1)), [1, 2]); assert.deepEqual(gapOf(f, (i) => (i ? 1 : 2)), [1, 2]); assert.equal(gapOf(f, () => 1), null);
});
test('a gap without elements in its middle still has its row, and a part of the picture has only its own arrows', () => {
  const f = plate(80, (x, y) => y), cut = { ...f, triangles: f.triangles.filter((t) => { const r = t.reduce((s, n) => s + Math.hypot(...f.vertices[n]), 0) / 3; return r < 0.5 || r > 0.6; }) };
  const a = bArrows(cut, { step: 0.2, S: 1, gap: [0.4, 0.7] }); assert.ok(a.at.filter(([x, y]) => Math.abs(Math.hypot(x, y) - 0.55) < 1e-9).length >= 12);
  const p = bArrows(f, { step: 0.05, S: 1, box: [0, 0.4, 0, 0.4] }); assert.ok(p.at.length >= 64 && p.at.every(([x, y]) => x >= 0 && x <= 0.4 && y >= 0 && y <= 0.4));
});
