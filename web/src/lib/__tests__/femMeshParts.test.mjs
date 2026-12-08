import test from 'node:test';
import assert from 'node:assert/strict';
import { MESH_DOMAINS, femMeshParts, femMeshTree, linearToHex } from '../femMeshParts.ts';

// two triangles of the stator (1), one of the winding (2); metres
const payload = {
  n_vertices: 5, n_triangles: 3,
  vertices: [[0, 0], [0.001, 0], [0.001, 0.001], [0, 0.001], [0.002, 0]],
  triangles: [[0, 1, 2], [0, 2, 3], [1, 4, 2]],
  domain_per_tri: [1, 1, 2],
  extent: [0, 0.002, 0, 0.001],
  outlines: [{ domain: 1, loops: [[[0, 0], [0.001, 0], [0.001, 0.001]]] }],
};

test('one flat part per domain, vertices compacted per domain, in mm at z = 0', () => {
  const parts = femMeshParts(payload);
  assert.deepEqual(parts.map((p) => p.key), ['domain:1', 'domain:2']);
  const [stator, winding] = parts;
  assert.deepEqual(stator.vertices, [0, 0, 0, 1, 0, 0, 1, 1, 0, 0, 1, 0]);
  assert.deepEqual(stator.faces, [[0, 1, 2], [0, 2, 3]]);
  assert.deepEqual(winding.vertices, [1, 0, 0, 2, 0, 0, 1, 1, 0]);
  assert.deepEqual(winding.faces, [[0, 1, 2]]);
  assert.ok(parts.every((p) => p.flat && p.wire && p.family === 'mesh'));
});

test('the outlines ride on the part of their domain at z = 0.8, closed, in the domain\'s stroke colour', () => {
  const [stator, winding] = femMeshParts(payload);
  assert.equal(winding.outline, undefined);
  assert.equal(stator.outline.colour, MESH_DOMAINS[1].stroke);
  assert.deepEqual(stator.outline.positions, [0, 0, 0.8, 1, 0, 0.8, 1, 0, 0.8, 1, 1, 0.8, 1, 1, 0.8, 0, 0, 0.8]);
});

test('the domain colours are what the old viewer put on screen (linear RGB, sRGB-encoded) - pinned', () => {
  assert.equal(linearToHex([0, 0, 0]), '#000000');
  assert.equal(linearToHex([1, 1, 1]), '#ffffff');
  assert.equal(linearToHex(MESH_DOMAINS[1].rgb), '#9eaab8');
  assert.deepEqual(femMeshParts(payload).map((p) => p.colour), ['#9eaab8', linearToHex(MESH_DOMAINS[2].rgb)]);
  assert.equal(linearToHex(MESH_DOMAINS[0].rgb), linearToHex(MESH_DOMAINS[8].rgb));            // air and outer air: one substance, one colour
});

test('the tree has one row per domain, naming the part\'s scene node', () => {
  const parts = femMeshParts(payload);
  const rows = femMeshTree(parts, (n) => `<${n}>`);
  assert.deepEqual(rows.map((r) => [r.key, r.label, r.sceneNames]), [['domain:1', '<stator>', ['domain:1']], ['domain:2', '<winding>', ['domain:2']]]);
  assert.deepEqual(rows.map((r) => r.colour), parts.map((p) => p.colour));
});
