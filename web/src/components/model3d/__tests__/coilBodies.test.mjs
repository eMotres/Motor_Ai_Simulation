import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import ts from 'typescript';

const { coilBodies, coilsDrawn, coilsHint } = await import('../coilBodies.ts');
const require = createRequire(import.meta.url);
const THREE = require('three');
const previousTsLoader = require.extensions['.ts'];
require.extensions['.ts'] = (module, filename) => module._compile(ts.transpileModule(readFileSync(filename, 'utf8'),
  { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } }).outputText, filename);
const { buildActiveScene, creasedNormals } = require('../../../modules/viewer3d/internal/activeScene.ts');
const { ModelViewer } = require('../../../modules/viewer3d/internal/modelViewer.ts');
if (previousTsLoader) require.extensions['.ts'] = previousTsLoader; else delete require.extensions['.ts'];

/** a closed box, eight vertices, outward faces */
const box = (x, y, z, cy = 0) => ({
  vertices: [[-x, cy - y, -z], [x, cy - y, -z], [x, cy + y, -z], [-x, cy + y, -z], [-x, cy - y, z], [x, cy - y, z], [x, cy + y, z], [-x, cy + y, z]],
  faces: [[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4], [2, 3, 7], [2, 7, 6], [1, 2, 6], [1, 6, 5], [0, 4, 7], [0, 7, 3]],
});
const answer = (kind = 'wound', reason = null, links = false) => ({
  stator_core: box(20, 20, 6), shaft: box(3, 3, 6),
  coil_0: { ...box(2, 3, 9, 14), edges: [[0, 4], [4, 4]] }, coil_1: { same_as: 'coil_0', rotation_deg: 90 }, coil_2: { same_as: 'coil_0', rotation_deg: 180 },
  _coils: { kind, reason, links_not_drawn: links, key: 'k' },
});
const partsOf = (data) => Object.entries(coilBodies(data)).map(([key, m]) => ({ key, family: key.startsWith('coil_') ? 'coils' : key, colour: '#c87533', opacity: 1, ...m }));

test('every coil is a part of its own over the one body the server sent', () => {
  const data = answer(), out = coilBodies(data);
  assert.deepEqual(Object.keys(out).sort(), ['coil_0', 'coil_1', 'coil_2', 'shaft', 'stator_core']);
  assert.equal(out.coil_2.vertices, data.coil_0.vertices);
  assert.ok(Math.abs(out.coil_1.instances[0].rotationZ - Math.PI / 2) < 1e-12);
  assert.equal(out.stator_core, data.stator_core, 'the other parts are passed on as they came');
  // from its inner side (y = 11) to beyond the outer corner of the core
  assert.ok(Math.abs(out.coil_0.explodeMm - (1.05 * Math.hypot(20, 20) - 11)) < 1e-9);
});

test('an answer without a coils entry, and the straight section, are drawn as before', () => {
  const old = { stator_core: box(20, 20, 6), coil_0: box(2, 3, 6, 14), coil_1: box(2, 3, 6, -14) };
  assert.equal(coilsDrawn(old), null);
  assert.equal(coilBodies(old).coil_1, old.coil_1);
  const straight = { ...old, _coils: { kind: 'straight', reason: 'not_buildable', links_not_drawn: false, key: 'k' } };
  assert.equal(coilBodies(straight).coil_0, old.coil_0);
  assert.ok(!('_coils' in coilBodies(straight)));
});

test('the hint names what is simplified and why, and is silent for the real coil', () => {
  const t = (key, v) => (v ? `${key}(${v.reason})` : key);
  assert.equal(coilsHint(null, t), undefined);
  assert.equal(coilsHint(answer(), t), undefined);
  assert.equal(coilsHint(answer('wound', null, true), t), 'coilLinks');
  assert.equal(coilsHint(answer('envelope', 'round_wire'), t), 'coilEnvelope(coilWhy.round_wire)');
  assert.equal(coilsHint(answer('straight', null), t), 'coilStraight(coilWhy.not_buildable)');
});

test('both languages have the words of every reason the server gives', () => {
  const server = readFileSync(new URL('../../../../../src/motor_ai_sim/coil_view.py', import.meta.url), 'utf8');
  const body = server.slice(server.indexOf('def _reason('), server.indexOf('def _outlines('));
  const codes = new Set([...body.matchAll(/"([a-z]+(?:_[a-z]+)+)"/g)].map((m) => m[1]).concat('round_wire'));
  assert.ok(codes.size >= 7, [...codes].join());
  for (const lang of ['en', 'zh-CN']) {
    const words = JSON.parse(readFileSync(fileURLToPath(new URL(`../../../locales/${lang}/geometry.json`, import.meta.url)), 'utf8')).activeTree;
    for (const c of codes) assert.ok(words.coilWhy[c], `${lang}: ${c}`);
    for (const k of ['coilLinks', 'coilEnvelope', 'coilStraight']) assert.ok(words[k], `${lang}: ${k}`);
  }
});

test('the scene: one geometry for all coils, each turned to its tooth, whole coils go outward', () => {
  const scene = buildActiveScene(partsOf(answer()), 'm');
  const meshes = [];
  scene.root.traverse((o) => { if (o.isMesh && o.name.startsWith('coil_')) meshes.push(o); });
  assert.equal(meshes.length, 3);
  assert.equal(new Set(meshes.map((m) => m.geometry)).size, 1);
  const centre = (m) => new THREE.Box3().setFromObject(m).getCenter(new THREE.Vector3());
  assert.ok(centre(meshes[1]).distanceTo(new THREE.Vector3(-14, 0, 0)) < 1e-4, 'coil 2 is a quarter turn counter-clockwise');
  const g = scene.groups.find((x) => x.name === 'coil:1');
  assert.ok(g.explodeMm > 14 && Math.abs(g.explodeDirection[0] + 1) < 1e-4);
  assert.equal(scene.groups.find((x) => x.name === 'shaft' || x.family === 'shaft').explodeMm, undefined);
  assert.deepEqual([scene.box.min[2], scene.box.max[2]], [-9, 9], 'the view frames the end turns, not the stack alone');
});

test('the viewer keeps the shared body once and draws the edges the part brought', async () => {
  const scene = buildActiveScene(partsOf(answer()), 'm');
  const viewer = Object.create(ModelViewer.prototype);
  Object.assign(viewer, { scene: new THREE.Scene(), root: null, groups: [], plane: new THREE.Plane(new THREE.Vector3(0, 0, -1), 0), marks: new THREE.Group(), picks: [],
    threadMeshes: [], threadMap: null, motorLength: 12, box: { min: [-1, -1, -1], max: [1, 1, 1] }, host: { clientWidth: 640, clientHeight: 480 },
    camera: new THREE.OrthographicCamera(-100, 100, 100, -100, 0.1, 5000), controls: { target: new THREE.Vector3(), update() {} }, onMeasure() {}, onCameraDirection() {}, onCameraUp() {}, onSelect() {} });
  viewer.setObject(scene.root, scene.groups);
  const coils = [];
  viewer.root.traverse((o) => { if (o.isMesh && o.name.startsWith('coil_')) coils.push(o); });
  assert.equal(new Set(coils.map((m) => m.geometry)).size, 1);
  assert.notEqual(coils[0].geometry, scene.root.getObjectByName('coil_0').geometry, 'the viewer owns its copy');
  const lines = coils[0].children.filter((c) => c.isLineSegments);
  assert.equal(lines.length, 1);
  assert.equal(lines[0].geometry.getAttribute('position').count, 12, 'two runs of four points are six lines, not the edges of the triangles');
  viewer.clear();
});

test('a bend is shaded round, an edge of 90 degrees stays sharp', () => {
  // two quads meeting at 10 degrees, and a third at 90 degrees to the first
  const a = 10 * Math.PI / 180, v = [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [1 + Math.cos(a), 0, Math.sin(a)], [1 + Math.cos(a), 1, Math.sin(a)], [0, 0, -1], [0, 1, -1]];
  const faces = [[0, 1, 2], [0, 2, 3], [1, 4, 5], [1, 5, 2], [0, 3, 7], [0, 7, 6]];
  const n = creasedNormals(faces.flat().flatMap((i) => v[i]), faces.flat(), 40);
  const at = (corner) => new THREE.Vector3(...n.slice(corner * 3, corner * 3 + 3));
  assert.ok(at(1).z < 0.9999 && at(1).z > 0.99, 'on the bend the normal lies between the two faces');
  assert.ok(at(0).distanceTo(new THREE.Vector3(0, 0, 1)) < 1e-6, 'at the sharp edge it is the face itself');
  assert.ok(Math.abs(at(12).z) < 1e-6);
});
