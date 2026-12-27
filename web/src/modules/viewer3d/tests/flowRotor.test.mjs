// The rotor that the picture of a flow result shows (internal/flowRotor.ts) has to stand where the stored air ends.  The motor is made up: 12 slots, 14 poles, calculated with 12 poles on a
// sixth of the circle, and stored after the rotor has turned.
import test from 'node:test';
import assert from 'node:assert/strict';

let R = null, F = null;
try { R = await import('../internal/flowRotor.ts'); F = await import('../internal/flowCut.ts'); } catch { /* old Node */ }
const t = R ? test : test.skip;
const RAD = Math.PI / 180, near = (a, b, eps, what = '') => assert.ok(Math.abs(a - b) <= eps, `${what} ${a} is not ${b}`);
const ROTOR = 20, FLOOR = 19.6, MID = 20.2, BORE = 20.4, MOUTH = 23;

/** Air between two radii over angles [deg] as the solver stores it: a mesh of its own, float32, two triangles a cell. */
function patch(angles, low, high, rows = 3) {
  const xyz = [], index = [], n = angles.length;
  for (let k = 0; k <= rows; k += 1) for (const a of angles) { const r = low + (high - low) * k / rows; xyz.push(r * Math.cos(a * RAD), r * Math.sin(a * RAD), 5); }
  for (let k = 0; k < rows; k += 1) for (let i = 0; i + 1 < n; i += 1) { const a = k * n + i, b = a + n; index.push(a, a + 1, b + 1, a, b + 1, b); }
  return { xyz, index };
}
/** Patches that share points where they touch, as one mesh does. */
function join(patches) {
  const seen = new Map(), xyz = [], index = [];
  for (const p of patches) { const at = []; for (let i = 0; i < p.xyz.length; i += 3) { const key = p.xyz.slice(i, i + 3).map((v) => v.toFixed(6)).join(); if (!seen.has(key)) { seen.set(key, xyz.length / 3); xyz.push(...p.xyz.slice(i, i + 3)); } at.push(seen.get(key)); } index.push(...p.index.map((i) => at[i])); }
  return { xyz, index };
}
const range = (a, b, n) => Array.from({ length: n + 1 }, (_, i) => a + (b - a) * i / n);
/** The stored cut: the air that turns with the rotor (recesses `wide` degrees wide, `poles` of them on `sector` degrees), turned by `turn`, and the air at the stator, which stays. */
function air({ sector, poles, wide, turn, stator = 0 }) {
  const pitch = sector / poles, moving = [], recesses = [];
  for (let k = 0; k < poles; k += 1) {
    const a = turn + k * pitch, b = a + (pitch - wide) / 2, c = b + wide, all = [...range(a, b, 5), ...range(b, c, 4).slice(1), ...range(c, a + pitch, 5).slice(1)];
    moving.push(patch(all, ROTOR, MID), patch(range(b, c, 4), FLOOR, ROTOR, 2)); recesses.push([b, c]);
  }
  const still = [patch(range(stator, stator + sector, 30), MID, BORE), patch(range(stator + sector / 4 - 2, stator + sector / 4 + 2, 4), BORE, MOUTH)];
  const a = join(moving), b = join(still), points = a.xyz.length / 3;
  return { recesses, cut: { name: 'middle', mode: 'triangles', positions: Float32Array.from([...a.xyz, ...b.xyz]), index: Uint32Array.from([...a.index, ...b.index.map((i) => i + points)]), fields: {} } };
}
const area = (p) => { let s = 0; for (let i = 0; i < p.length; i += 9) { const u = [p[i + 3] - p[i], p[i + 4] - p[i + 1], p[i + 5] - p[i + 2]], v = [p[i + 6] - p[i], p[i + 7] - p[i + 1], p[i + 8] - p[i + 2]]; s += 0.5 * Math.hypot(u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]); } return s; };
/** The angles that points fill, whole circle: runs of [from, to] in degrees between 0 and `period`. */
function runs(angles, period) {
  const a = [...new Set(angles.map((x) => +(((x % period) + period) % period).toFixed(3)))].sort((x, y) => x - y), out = [];
  for (const x of a) { const q = out[out.length - 1]; if (q && x - q[1] < 3) q[1] = x; else out.push([x, x]); }
  return out;
}

t('the recesses of the drawn rotor stand where the recesses of the air stand: turned, and with another number of poles than the motor', () => {
  const { cut, recesses } = air({ sector: 60, poles: 2, wide: 9, turn: -64.75, stator: -120 }), rotor = R.calculatedRotor(cut, { count: 6, angle_deg: 60 });
  assert.equal(rotor.magnets, 12);                           // the motor has 14: its own rotor would not fit at any angle
  const { iron, magnets } = R.rotorBodies(rotor, { bore: 8, under: 14, z0: 0, z1: 12 }), face = [], floor = [];
  for (let i = 0; i < magnets.skin.positions.length; i += 3) { const [x, y] = magnets.skin.positions.slice(i, i + 2), r = Math.hypot(x, y); face.push(Math.atan2(y, x) / RAD); if (r > 19) floor.push(r); }
  const drawn = runs(face, 60), want = recesses.map(([a, b]) => [((a % 60) + 60) % 60, ((b % 60) + 60) % 60]).sort((a, b) => a[0] - b[0]);
  assert.equal(drawn.length, 2); drawn.forEach((q, i) => { near(q[0], want[i][0], 2e-3, 'from'); near(q[1], want[i][1], 2e-3, 'to'); });
  assert.equal(runs(face, 360).length, 12);
  floor.forEach((r) => near(r, FLOOR, 1e-5, 'floor'));
  // seven poles on half of the circle, as the application draws this motor, leave the recesses of the air at every angle
  for (let turn = 0; turn < 360 / 14; turn += 0.5) assert.ok(want.some(([a, b]) => { const m = ((((a + b) / 2 - turn) % (360 / 14)) + 360 / 14) % (360 / 14); return Math.min(m, 360 / 14 - m) > 1; }), `turned by ${turn}`);
  assert.ok(iron.skin.positions.length > 0);
});

t('air and rotor fill the circle together: no gap and no overlap, in a cut across the shaft and in one along it', () => {
  const { cut } = air({ sector: 60, poles: 2, wide: 9, turn: 55.25 }), rotor = R.calculatedRotor(cut, { count: 6, angle_deg: 60 }), { iron, magnets } = R.rotorBodies(rotor, { bore: 8, under: 14, z0: 0, z1: 12 });
  let moving = 0;                                            // the air inside of the middle of the gap
  const p = cut.positions, q = cut.index; for (let i = 0; i < q.length; i += 3) { const tri = [0, 1, 2].flatMap((k) => [...p.slice(3 * q[i + k], 3 * q[i + k] + 3)]); if (Math.max(...[0, 3, 6].map((k) => Math.hypot(tri[k], tri[k + 1]))) <= MID + 1e-4) moving += area(tri); }
  const across = { n: [0, 0, 1], d: 5 }, body = area(F.cutStack(iron.stack, R.BODY, across).positions) + area(F.cutStack(magnets.stack, R.BODY, across).positions);
  near(6 * moving + body, Math.PI * (MID ** 2 - 8 ** 2), 1.5, 'area');
  // planes through the shaft: y = 0 and x = 0 meet the seams of the sector, the third one meets a recess on both sides
  const along = (deg) => [iron, magnets].reduce((s, b) => s + area(F.cutStack(b.stack, R.BODY, { n: [-Math.sin(deg * RAD), Math.cos(deg * RAD), 0], d: 0 }).positions), 0);
  for (const deg of [0, 60, 90, 120]) near(along(deg), 2 * 12 * (ROTOR - 8), 0.05, `at ${deg}`);
  near(along(55.25 + 15), 2 * 12 * (FLOOR - 8), 0.05, 'through two magnets');
});

t('a closed motor stored as one cut and nothing else, its true poles, a recess over the edge of the sector', () => {
  const { cut, recesses } = air({ sector: 90, poles: 7, wide: 4.5, turn: 5 }), rotor = R.calculatedRotor(cut, { count: 4, angle_deg: 90 });
  assert.equal(rotor.magnets, 28); assert.ok(recesses.some(([a, b]) => a < 90 && b > 90 || a < 95 && b > 95));
  near(rotor.steps.reduce((s, x) => s + x.a1 - x.a0, 0), 90 * RAD, 1e-4, 'whole sector');
  near(rotor.steps.filter((s) => s.magnet).reduce((s, x) => s + x.a1 - x.a0, 0), 7 * 4.5 * RAD, 1e-4, 'magnets');
});

t('a smooth rotor has no magnets to show; a cut that does not close round the shaft gives no rotor', () => {
  const ring = patch(range(0, 60, 30), ROTOR, MID), smooth = { name: 'middle', mode: 'triangles', positions: Float32Array.from(ring.xyz), index: Uint32Array.from(ring.index), fields: {} };
  const rotor = R.calculatedRotor(smooth, { count: 6, angle_deg: 60 });
  assert.equal(rotor.magnets, 0); assert.equal(R.rotorBodies(rotor, { bore: 8, under: 14, z0: 0, z1: 1 }).magnets, null);
  assert.equal(R.calculatedRotor(smooth, { count: 4, angle_deg: 90 }), null);
  assert.equal(R.calculatedRotor({ ...smooth, mode: 'lines' }, null), null);
});
