// The strength page without a browser: the binary files, picking, forms -> set-up, a copied run on a newer file, numbers, the scene, links, texts.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import * as P from '../plain.ts';
import * as S from '../scene.ts';
import { readFields } from '../strf.ts';
import { strengthHref, strengthRoute, withoutStrength } from '../route.ts';

const here = path.dirname(fileURLToPath(import.meta.url));
const near = (a, b, e = 1e-6) => assert.ok(Math.abs(a - b) <= e, `${a} is not ${b}`);

/** A plate 60 x 60 x 6 with two through holes of 10 mm, the second written as two half cylinders, and a second body. */
function part() {
  const hole = (id, x, half = 0) => ({ id, body: 0, type: 'cylinder', hole: true, radius: 5, axis: [0, 0, 1], point: [x, 0, 0], area: half ? 94.25 : 188.5,
    centre: [x, half * 3.2, 3], box: [x - 5, half > 0 ? 0 : -5, 0, x + 5, half < 0 ? 0 : 5, 6],
    ends: [{ centre: [x, 0, 0], normal: [0, 0, -1], plane: 0 }, { centre: [x, 0, 6], normal: [0, 0, 1], plane: 1 }] });
  const faces = [
    { id: 0, body: 0, type: 'plane', normal: [0, 0, -1], area: 3443, centre: [0, 0, 0], box: [-30, -30, 0, 30, 30, 0] },
    { id: 1, body: 0, type: 'plane', normal: [0, 0, 1], area: 3443, centre: [0, 0, 6], box: [-30, -30, 6, 30, 30, 6] },
    hole(2, -15), hole(3, 15, 1), hole(4, 15, -1),
    { ...hole(5, 0), radius: 3, area: 113 },
    { id: 6, body: 1, type: 'plane', normal: [0, 0, 1], area: 100, centre: [0, 0, 20], box: [-5, -5, 20, 5, 5, 20] },
  ];
  return { bodies: [{ id: 0, name: 'Plate', volume: 20000, area: 9000, faces: [0, 6], centre: [0, 0, 3], box: [-30, -30, 0, 30, 30, 6] }, { id: 1, name: 'Post', volume: 1000, area: 600, faces: [6, 7], centre: [0, 0, 13], box: [-5, -5, 6, 5, 5, 20] }],
    faces, bodies_in_file: 2, box: [-30, -30, 0, 30, 30, 20], diagonal: 87.2, wall: 5, size: 6 };
}
const ALU = { name: 'Aluminium 6061', E: 69000, nu: 0.33, rho: 2700, yield_mpa: 276, alpha: 23.6e-6 };

test('the binary file of the server is read as written', () => {
  const head = Buffer.from(JSON.stringify({ arrays: [{ name: 'pos', type: 'f32', shape: [2, 3], at: 0 }, { name: 'tri', type: 'u32', shape: [1, 3], at: 24 }] }));
  const padded = Buffer.concat([head, Buffer.alloc((4 - (head.length % 4)) % 4, 32)]);
  const top = Buffer.alloc(16); top.write('STRF1', 0, 'latin1'); top.writeUInt32LE(padded.length, 8); top.writeUInt32LE(36, 12);
  const raw = Buffer.concat([top, padded, Buffer.from(new Float32Array([1, 2, 3, 4, 5, 6.5]).buffer), Buffer.from(new Uint32Array([0, 1, 1]).buffer)]);
  const f = readFields(raw.buffer.slice(raw.byteOffset, raw.byteOffset + raw.length));
  assert.deepEqual([...f.pos.data], [1, 2, 3, 4, 5, 6.5]);
  assert.deepEqual([...f.tri.data], [0, 1, 1]);
  assert.throws(() => readFields(new ArrayBuffer(40)), /not a field file/);
});

test('a click takes the whole hole, a second click puts it back; all equal finds the other hole', () => {
  const g = part();
  assert.deepEqual(P.togglePick(g, [], 3).sort(), [3, 4]);
  assert.deepEqual(P.togglePick(g, [2, 3, 4], 4), [2]);
  assert.equal(P.countHoles(g, [2, 3, 4]), 2);
  assert.deepEqual(P.equalFaces(g, [3]).sort(), [3, 4]);           // the same size of face only
  assert.deepEqual(P.equalFaces(g, [0]), [0]);                     // the other side looks the other way
  assert.deepEqual(P.holeSides(g, [2]), ['−Z', '+Z']);
});

test('a form becomes an entry, or names the fields that are wrong', () => {
  const g = part();
  const bolts = P.newForm('bolts', g, []);
  assert.deepEqual(P.toRow(bolts, [], g, 'Bolts 1').bad.sort(), ['faces', 'seat']);
  bolts.v.seat = '9';
  assert.deepEqual(P.toRow(bolts, [2], g, 'Bolts 1').bad, ['seat']);        // smaller than the hole
  bolts.v.seat = '16,5'; bolts.v.stiff = 'spring'; bolts.v.kx = '20'; bolts.v.ky = '20'; bolts.v.kz = '0'; bolts.v.end = '1';
  assert.deepEqual(P.toRow(bolts, [2, 3, 4], g, 'Bolts 1'), { into: 'supports', row: { kind: 'bolts', name: 'Bolts 1', faces: [2, 3, 4], k: [20000, 20000, 0], hold: 'seat', end: 1, seat_d: 16.5 } });
  assert.deepEqual(P.toRow(P.newForm('bolts', g, []), [0], g, 'x').bad.sort(), ['faces', 'seat']);      // a flat is no hole
  const force = P.newForm('force', g, []);
  assert.deepEqual(P.toRow(force, [1], g, 'Force 1').bad, ['x', 'y', 'z']);
  force.v.z = '-100'; force.v.case = 'down';
  assert.deepEqual(P.toRow(force, [1], g, 'Force 1'), { into: 'loads', row: { kind: 'force', name: 'Force 1', case: 'down', faces: [1], vector: [0, 0, -100] } });
  const mass = P.newForm('mass', g, [0, 1]);
  assert.equal(mass.v.z, '3');                                              // starts at the middle of the picked faces
  assert.deepEqual(P.toRow(mass, [0, 1], g, 'Mass 1').bad, ['kg']);
});

test('a draft is a set-up only when nothing is missing', () => {
  const g = part(), d = P.emptyDraft(g);
  assert.deepEqual(P.toSetup(d, g), { missing: 'material', what: 'Plate' });
  d.bodies = [ALU, ALU];
  assert.equal(P.toSetup(d, g).missing, 'support');
  d.supports = [{ kind: 'fixed', name: 'Wall', faces: [0] }];
  d.modes = '0';
  assert.equal(P.toSetup(d, g).missing, 'load');
  d.modes = '4'; d.power = '2.5'; d.size = '4,5';
  const { setup } = P.toSetup(d, g);
  assert.equal(setup.mesh.size, 4.5); assert.equal(setup.modes, 4); assert.equal(setup.power_w, 2500);
  assert.equal(P.toSetup({ ...d, modes: '2.5' }, g).missing, 'modes');
});

test('a copied run on a newer file keeps what was found and counts what was not', () => {
  const g = part();
  const setup = { bodies: [{ material: ALU }, { material: ALU }], supports: [{ kind: 'bolts', name: 'B', faces: [2, 3, 4], seat_d: 16 }], joints: [{ name: 'J', a: 0, b: 1, k: [0, 0, 0] }],
    loads: [{ kind: 'force', name: 'F', case: '', faces: [6], vector: [1, 0, 0] }, { kind: 'g', name: 'G', case: '', vector: [0, 0, -1] }], masses: [], modes: 6, mesh: { size: 5 }, power_w: 1000 };
  const m = { faces: { 2: { state: 'same', face: 2 }, 3: { state: 'changed', face: 3 }, 4: { state: 'lost', face: null }, 6: { state: 'lost', face: null } }, bodies: [0, null] };
  const r = P.fromRun('Run', setup, g, m);
  assert.deepEqual([r.changed, r.lost], [[], ['B', 'F']]);
  const half = P.fromRun('Run', setup, g, { ...m, faces: { ...m.faces, 4: { state: 'same', face: 4 }, 6: { state: 'same', face: 6 } } });
  assert.deepEqual([half.changed, half.lost], [['B'], []]);
  assert.deepEqual(r.draft.supports[0].faces, [2, 3]);
  assert.deepEqual(r.draft.loads.map((l) => l.name), ['G']);                // the force lost its face
  assert.deepEqual(r.draft.joints, []);
  assert.deepEqual(r.draft.bodies.map((b) => b?.name ?? null), ['Aluminium 6061', null]);
  assert.equal(r.draft.power, '1');
  assert.deepEqual(P.fromRun('Run', setup, g, null).draft.supports[0].faces, [2, 3, 4]);
});

test('materials: isotropic cards with modulus, Poisson ratio and density', () => {
  const list = P.usableMaterials({ conductor: { Aluminium_6061: { youngs_modulus_gpa: 69, poisson_ratio: 0.33, density: 2700, yield_strength_mpa: 276, cte_ppm_k: 23.6 }, no_modulus: { density: 8900 } },
    insulator: { fibre: { youngs_modulus_gpa: 160, youngs_modulus_transverse_gpa: 8, poisson_ratio: 0.3, density: 1600 } }, coolant: { water: { density: 1000 } } });
  assert.equal(list.length, 1);
  assert.equal(list[0].name, 'Aluminium 6061'); assert.equal(list[0].E, 69000); near(list[0].alpha, 23.6e-6, 1e-12);
});

test('numbers: three figures, a round top of the scale, a round enlargement, how a mode moves', () => {
  assert.deepEqual([85.71, 0.24689, 1234.5, 0, null, 12.04].map((v) => P.fmt(v)), ['85.7', '0.247', '1 230', '0', '–', '12.0']);
  assert.deepEqual([89, 101, 0.31, 7.9].map(P.niceTop), [100, 120, 0.4, 8]);
  assert.equal(P.drawnTimes(0.25, 400), 50); assert.equal(P.drawnTimes(100, 400), 1); assert.equal(P.drawnTimes(0, 400), 1);
  assert.deepEqual(P.modeMoves([0.8, 0, 0, 0, 0.5, 0]), { key: 'tilts', axis: 'Y' });
  assert.deepEqual(P.modeMoves([0, 0, 0.9, 0, 0, 0]), { key: 'along', axis: 'Z' });
  assert.deepEqual(P.modeMoves([0, 0, 0, 0, 0, 0.7]), { key: 'turns', axis: 'Z' });
  assert.equal(P.modeMoves([0.01, 0, 0, 0, 0, 0.02]).key, 'local');
  assert.equal(P.pct(-0.0274), '−2.7 %');
  assert.deepEqual([10, -20000, 0.15, 1 / 3].map(P.typed), ['10', '-20000', '0.15', '0.333333']);
  const c = (safety, stress) => ({ safety, stress, nodal: 0 });
  assert.deepEqual([P.worstCase([]), P.worstCase([c(4, 9), c(2, 5), c(3, 99)]), P.worstCase([c(null, 9), c(null, 20)])], [0, 1, 1]);
});

test('the scene: faces to pick, edges between faces only, and fields with a movement', () => {
  const g = { ...part(), faces: [{ id: 0, body: 0 }, { id: 1, body: 0 }], bodies: [part().bodies[0]] };
  // two unit squares at a right angle, one per face, each of two triangles
  const pos = new Float32Array([0, 0, 0, 1, 0, 0, 1, 1, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 1, 0, 1, 0, 0, 1]);
  const tri = new Uint32Array([0, 1, 2, 0, 2, 3, 4, 5, 6, 4, 6, 7]);
  const surface = { pos: { data: pos, shape: [8, 3] }, tri: { data: tri, shape: [4, 3] }, face: { data: new Uint32Array([0, 0, 1, 1]), shape: [4] } };
  const [m] = S.bodyMeshes(surface, g);
  assert.equal(m.pos.length, 36); assert.deepEqual([...new Set(m.face)], [0, 1]);
  assert.equal(m.edges.length / 6, 8);                                      // four sides of each square, no diagonal
  near(m.normal[2], 1); near(Math.abs(m.normal[3 * 6 + 1]), 1);
  const parts = S.setupParts([m], g, new Map([[1, '#ff0000']]), { loads: [{ kind: 'g', name: 'G', case: '', vector: [0, 0, -1] }] });
  assert.equal(parts[0].key, 'body_0'); near(parts[0].vertexColours[3 * 6], 1); assert.equal(parts[1].noFit, true);
  // a field: the shared edge belongs to two faces, the four outer points carry a movement
  const shared = { pos: { data: new Float32Array([0, 0, 0, 1, 0, 0, 1, 1, 0, 1, 0, 1]), shape: [4, 3] }, tri: { data: new Uint32Array([0, 1, 2, 0, 1, 3]), shape: [2, 3] },
    face: { data: new Uint32Array([0, 1]), shape: [2] }, tri_body: { data: new Uint32Array([0, 0]), shape: [2] } };
  const f = S.fieldMesh(shared, 1);
  assert.deepEqual([...f.edges], [0, 1]);
  const move = new Float32Array([0, 0, 0, 0, 0, 2, 0, 0, 2, 0, 0, 2]);
  assert.deepEqual([...S.lengths(move)], [0, 2, 2, 2]);
  const still = S.fieldParts(f, { value: S.lengths(move), move, times: 10, swing: false, bands: 11 })[0];
  assert.equal(still.vertices[5], 20); assert.equal(still.motion, undefined);
  const swing = S.fieldParts(f, { value: S.lengths(move), move, times: 10, swing: true, bands: 11 })[0];
  assert.equal(swing.vertices[5], 0); assert.equal(swing.motion[5], 20);
});

test('what a result does not say by itself: joints that open, bonded bodies, a run from before the repair', () => {
  const pull = (a, b, pull_n, opens) => ({ a, b, area: 100, pull_n, press_n: 1, pull_mpa: 1, pull_area: .5, opens });
  assert.deepEqual(P.opened({ pulls: [pull(0, 1, 10, true), pull(1, 2, 99, false), pull(0, 2, 30, true)] }).map((q) => q.pull_n), [30, 10]);
  assert.deepEqual(P.opened(undefined), []); assert.deepEqual(P.opened({}), []);                  // a run from before has no such list
  assert.deepEqual(P.bondNames({ bonded: [[0, 1]] }, ['Plate', 'Post']), ['Plate / Post']);
  assert.deepEqual(P.bondNames({ bonded: [[0, 1], [0, 2], [0, 3], [1, 2], [2, 3]] }, ['A', 'B', 'C', 'D']), ['A / B', 'A / C', 'A / D', '+2']);
  assert.deepEqual(P.bondNames({}, []), []);
  assert.equal(P.computedBefore({ schema: 'structural-result-1' }), true); assert.equal(P.computedBefore({ schema: 'structural-result-2' }), false);
});

test('a link names one run of one project and nothing else', () => {
  const run = 'str-0123456789ab';
  assert.equal(strengthHref('p-1', run), `/?tab=mechanical&strength=p-1/${run}`);
  assert.deepEqual(strengthRoute(strengthHref('p-1', run)), { project: 'p-1', run });
  assert.deepEqual(strengthRoute(strengthHref('p-1', null)), { project: 'p-1', run: null });
  for (const bad of ['/?tab=mechanical', '/?tab=flight&strength=p-1', '/?tab=mechanical&strength=../x', '/?tab=mechanical&strength=p-1/other']) assert.equal(strengthRoute(bad), null, bad);
  assert.equal(withoutStrength('https://a.b/?tab=mechanical&strength=p-1&lang=en'), '/?lang=en');
});

test('a remembered view of another shape is dropped', () => {
  assert.equal(P.validView({ source: {} }), null);
  assert.deepEqual(P.validView({ project: 'a', source: { kind: 'other', id: 'x' }, run: 3 }), { project: 'a', source: null, run: null });
});

test('the page has no caption or helper lines, and every text key exists in English and Chinese', () => {
  const root = path.join(here, '..');
  const load = (l) => JSON.parse(readFileSync(path.join(root, '..', '..', 'locales', l, 'structural.json'), 'utf8'));
  const flat = (o, p = '') => Object.entries(o).flatMap(([k, v]) => (v && typeof v === 'object' ? flat(v, p ? `${p}.${k}` : k) : [[p ? `${p}.${k}` : k, v]]));
  const en = new Map(flat(load('en'))), zh = new Map(flat(load('zh-CN')));
  assert.deepEqual([...en.keys()], [...zh.keys()]);
  for (const [k, v] of zh) assert.ok(!/[A-Za-z]{5,}/.test(String(v).replace(/\{[^}]*\}/g, '').replace(/MOTRES/g, '')), `${k}: ${v}`);
  const used = new Set();
  for (const f of readdirSync(root).filter((n) => /\.tsx$/.test(n))) {
    const src = readFileSync(path.join(root, f), 'utf8');
    assert.ok(!/variant=["'{]+\s*['"]?caption|helperText\s*=|FormHelperText/.test(src), f);
    for (const m of src.matchAll(/\bt\('([^']+)'/g)) { used.add(m[1]); assert.ok(en.has(m[1]), `${f}: ${m[1]}`); }
    for (const m of src.matchAll(/\bt\(`([a-z_]+[._])\$\{/g)) assert.ok([...en.keys()].some((k) => k.startsWith(m[1])), `${f}: ${m[1]}`);
  }
  for (const kind of [...P.SUPPORT_KINDS, ...P.LOAD_KINDS, 'mass', 'joint']) assert.ok(en.has(`kind.${kind}`), kind);
});

test('a finished run without the lists of its fine mesh is damaged and shows no numbers', () => {
  const good = { fine: { cases: [], modes: [{ hz: 310 }] } };
  assert.equal(P.usableResult(good), good);
  for (const bad of [null, undefined, {}, { fine: null }, { fine: {} }, { fine: { cases: [] } }, { fine: { cases: null, modes: [] } }]) assert.equal(P.usableResult(bad), null);
  assert.equal(P.damagedRun({ status: 'done', result: good }), false);
  assert.equal(P.damagedRun({ status: 'done', result: { fine: null } }), true);
  assert.equal(P.damagedRun({ status: 'done', result: null }), true);
  assert.equal(P.damagedRun({ status: 'done' }), true, 'the result file is missing');
  assert.equal(P.damagedRun({ status: 'running', result: null }), false); assert.equal(P.damagedRun(null), false);
});
