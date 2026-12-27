// Reading the pictures of a flow result and cutting the air in any direction (internal/flowCut.ts).  The shapes are made up.
import test from 'node:test';
import assert from 'node:assert/strict';

let F = null;
try { F = await import('../internal/flowCut.ts'); } catch { /* old Node */ }
const t = F ? test : test.skip;
const near = (a, b, eps = 1e-6) => assert.ok(Math.abs(a - b) <= eps, `${a} is not ${b}`);

/** A binary glTF with one mesh per part. */
function glb(parts) {
  const chunks = [], accessors = [], bufferViews = [], meshes = []; let at = 0;
  const add = (array, componentType, type, count) => {
    const bytes = new Uint8Array(array.buffer, array.byteOffset, array.byteLength), pad = (4 - (bytes.length % 4)) % 4;
    bufferViews.push({ buffer: 0, byteOffset: at, byteLength: bytes.length }); accessors.push({ bufferView: bufferViews.length - 1, componentType, type, count });
    chunks.push(bytes, new Uint8Array(pad)); at += bytes.length + pad;
    return accessors.length - 1;
  };
  for (const p of parts) {
    const attributes = { POSITION: add(Float32Array.from(p.positions), 5126, 'VEC3', p.positions.length / 3) };
    for (const [k, v] of Object.entries(p.fields ?? {})) attributes[`_${k.toUpperCase()}`] = add(Float32Array.from(v), 5126, 'SCALAR', v.length);
    const indices = p.index ? add(p.short ? Uint16Array.from(p.index) : Uint32Array.from(p.index), p.short ? 5123 : 5125, 'SCALAR', p.index.length) : undefined;
    meshes.push({ name: p.name, primitives: [{ mode: p.mode ?? 4, attributes, ...(indices === undefined ? {} : { indices }) }] });
  }
  const text = new TextEncoder().encode(JSON.stringify({ asset: { version: '2.0' }, meshes, accessors, bufferViews, buffers: [{ byteLength: at }] })), pad = (4 - (text.length % 4)) % 4;
  const out = new Uint8Array(28 + text.length + pad + at), view = new DataView(out.buffer);
  view.setUint32(0, 0x46546c67, true); view.setUint32(4, 2, true); view.setUint32(8, out.length, true); view.setUint32(12, text.length + pad, true); view.setUint32(16, 0x4e4f534a, true);
  out.fill(32, 20, 20 + text.length + pad); out.set(text, 20); view.setUint32(20 + text.length + pad, at, true); view.setUint32(24 + text.length + pad, 0x004e4942, true);
  let o = 28 + text.length + pad; for (const c of chunks) { out.set(c, o); o += c.length; }
  return out.buffer;
}
// a square 10..14 x -2..2 of the cross-section on an n x n mesh; the value is a straight function of x, y and z
const value = (x, y, z) => 3 + 2 * x - y + 0.5 * z;
function level(z, n = 4, bend = 0) {
  const positions = [], v = [], index = [];
  for (let i = 0; i <= n; i += 1) for (let j = 0; j <= n; j += 1) { const x = 10 + (4 * i) / n + bend * i * j, y = -2 + (4 * j) / n; positions.push(x, y, z); v.push(value(x, y, z)); }
  for (let i = 0; i < n; i += 1) for (let j = 0; j < n; j += 1) { const a = i * (n + 1) + j, b = a + n + 1; index.push(a, b, b + 1, a, b + 1, a + 1); }
  return { name: `z${z}`, positions, fields: { speed: v }, index };
}
const area = (p) => { let s = 0; for (let i = 0; i < p.length; i += 9) { const u = [p[i + 3] - p[i], p[i + 4] - p[i + 1], p[i + 5] - p[i + 2]], v = [p[i + 6] - p[i], p[i + 7] - p[i + 1], p[i + 8] - p[i + 2]]; s += 0.5 * Math.hypot(u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]); } return s; };
const stack = () => F.stackOf(F.parseFlowGlb(glb([level(20), level(0), level(8)])));

t('a glb is read with its values, 16-bit indices and strips of lines', () => {
  const [a, b] = F.parseFlowGlb(glb([{ ...level(1, 2), short: true }, { name: 'way', mode: 3, positions: [0, 0, 0, 1, 0, 0, 2, 0, 0], fields: { temperature: [20, 30, 40] } }]));
  assert.equal(a.mode, 'triangles'); assert.equal(a.index.length, 24); near(a.fields.speed[0], value(10, -2, 1));
  assert.equal(b.mode, 'lines'); assert.deepEqual([...b.index], [0, 1, 1, 2]); assert.deepEqual([...b.fields.temperature], [20, 30, 40]);
  assert.throws(() => F.parseFlowGlb(new TextEncoder().encode('this is not a picture of anything at all').buffer), /not a glb/);
});

t('cuts on one mesh make a stack, sorted along the shaft; different meshes do not', () => {
  assert.deepEqual(stack().z, [0, 8, 20]);
  assert.equal(F.stackOf(F.parseFlowGlb(glb([level(0), level(8, 5)]))), null);
  assert.equal(F.stackOf(F.parseFlowGlb(glb([level(0), level(8, 4, 0.1)]))), null);
  assert.equal(F.stackOf(F.parseFlowGlb(glb([level(0)]))), null);
});

t('a cut across the shaft between two stored places: whole area, values between them', () => {
  const c = F.cutStack(stack(), 'speed', { n: [0, 0, 1], d: 5 });
  near(area(c.positions), 16, 1e-4);
  for (let i = 0; i < c.values.length; i += 1) { near(c.positions[3 * i + 2], 5, 1e-5); near(c.values[i], value(c.positions[3 * i], c.positions[3 * i + 1], 5), 1e-4); }
});

t('a cut along the shaft and an oblique one: every point on the plane, the straight field met exactly, no hole', () => {
  const along = F.cutStack(stack(), 'speed', { n: [1, 0, 0], d: 11.3 });
  near(area(along.positions), 4 * 20, 1e-3);
  const n = F.normalOf(20, 35), d = n[0] * 12 + n[2] * 9, slant = F.cutStack(stack(), 'speed', { n, d });
  assert.ok(slant.values.length > 30);
  for (const c of [along, slant]) for (let i = 0; i < c.values.length; i += 1) {
    const [x, y, z] = [c.positions[3 * i], c.positions[3 * i + 1], c.positions[3 * i + 2]];
    if (c === slant) near(n[0] * x + n[1] * y + n[2] * z, d, 1e-4); else near(x, 11.3, 1e-5);
    near(c.values[i], value(x, y, z), 1e-3);
  }
});

t('a plane through the points of the mesh gives neither holes nor double triangles', () => {
  near(area(F.cutStack(stack(), 'speed', { n: [1, 0, 0], d: 12 }).positions), 80, 1e-3);
  near(area(F.cutStack(stack(), 'speed', { n: [0, 0, 1], d: 8 }).positions), 16, 1e-3);
  assert.equal(F.cutStack(stack(), 'speed', { n: [1, 0, 0], d: 30 }).values.length, 0);
});

t('a repeated copy is cut where it stands after its turn', () => {
  const c = F.cutStack(stack(), 'speed', { n: [0, 1, 0], d: 12.5 }, 90);        // the square turned to y = 10..14
  near(area(c.positions), 80, 1e-3);
  for (let i = 0; i < c.values.length; i += 1) { const [x, y, z] = [c.positions[3 * i], c.positions[3 * i + 1], c.positions[3 * i + 2]]; near(y, 12.5, 1e-5); near(c.values[i], value(y, -x, z), 1e-3); }
});

t('the range of most of the area leaves out a small hot corner, and falls back to everything when there is nothing between', () => {
  const p = F.parseFlowGlb(glb([level(0, 20)]))[0]; p.fields.speed[0] = 1e6;
  const [lo, hi] = F.rangeMost([p], 'speed'), all = F.rangeOf([p], 'speed');
  assert.ok(hi < 40 && lo > 18 && lo < 25, `${lo} ${hi}`); assert.equal(all[1], 1e6);
  const even = { ...p, fields: { speed: p.fields.speed.map(() => 5) } }; assert.deepEqual(F.rangeMost([even], 'speed'), [5, 5]); assert.equal(F.rangeMost([], 'speed'), null);
});

t('range of a value over several parts', () => { assert.deepEqual(F.rangeOf([{ fields: { a: Float32Array.of(3, -1) } }, { fields: {} }, { fields: { a: Float32Array.of(7) } }], 'a'), [-1, 7]); assert.equal(F.rangeOf([], 'a'), null); });

t('a stored cut is known at any angle, the surface of a part is not one', () => {
  const at = (deg, bend = 0) => { const a = deg * Math.PI / 180, out = []; for (const [r, z] of [[10, 0], [50, 0], [50, 80], [10, 80]]) out.push(r * Math.cos(a), r * Math.sin(a) + (r === 50 && z === 80 ? bend : 0), z); return { name: 'cut', mode: 'triangles', positions: Float32Array.from(out), index: Uint32Array.from([0, 1, 2, 0, 2, 3]), fields: {} }; };
  for (const deg of [0, 17, 90, 133]) assert.equal(F.isFlat(at(deg)), true, `${deg} degrees`);
  assert.equal(F.isFlat(at(17, 0.5)), false);
  assert.equal(F.isFlat({ ...at(0), index: null }), true);
  for (const deg of [0, 17, 133]) for (const from of [[1, -1, 1], [-1, 1, 1]]) {       // the plane itself, seen from the camera's side
    const p = at(deg), { n, d } = F.facing(F.planeOfPart(p), from), q = p.positions;
    assert.ok(Math.abs(Math.hypot(...n) - 1) < 1e-6 && n[0] * from[0] + n[1] * from[1] + n[2] * from[2] >= 0);
    for (let i = 0; i < q.length; i += 3) assert.ok(Math.abs(n[0] * q[i] + n[1] * q[i + 1] + n[2] * q[i + 2] - d) < 1e-4);
  }
  assert.equal(F.planeOfPart(at(17, 0.5)), null);
  assert.equal(F.isFlat({ ...at(0), mode: 'lines' }), false);
  assert.equal(F.isFlat({ name: 'nothing', mode: 'triangles', positions: Float32Array.from([1, 1, 1, 1, 1, 1, 1, 1, 1]), index: null, fields: {} }), false);
});
