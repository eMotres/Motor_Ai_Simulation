import test from 'node:test';
import assert from 'node:assert/strict';
import { partColor, sectorCopies, static3dParts, static3dTree } from '../static3dParts.ts';

const surface = {
  regions: [
    { name: 'stator', kind: 'iron', polarity: null, positions: [0, 0, 0, 1, 0, 0, 0, 1, 0, 1, 1, 0], indices: [0, 1, 2, 1, 3, 2], values: [0, 10], values_node: [0, 5, 5, 10] },
    { name: 'magnet_1', kind: 'magnet', polarity: 1, positions: [0, 0, 1, 1, 0, 1, 0, 1, 1], indices: [0, 1, 2], values: [4], values_node: null },
    { name: 'air', kind: 'air', polarity: null, positions: [0, 0, 2, 1, 0, 2, 0, 1, 2], indices: [0, 1, 2], values: [2], values_node: null },
  ],
};
const base = { geom: null, surface, scale: null, vectors: null, wireframe: false, showCoils: false, showEndTurns: false, showMagnetArrows: false,
  fullRing: false, mirrorZ: false, modelledHalfOnly: false, sectorDeg: 90, nSectors: 4, antiperiodic: true, radiusMm: 30, showGrid: false };

test('copies: the solved sector alone, the ring of sectors, and the mirrored half; an odd copy of an anti-periodic machine has the other sign', () => {
  assert.deepEqual(sectorCopies(base), [{ rotationZ: 0, mirrorZ: false, sign: 1 }]);
  const ring = sectorCopies({ ...base, fullRing: true, mirrorZ: true });
  assert.equal(ring.length, 8);
  assert.deepEqual(ring.map((c) => c.sign), [1, 1, -1, -1, 1, 1, -1, -1]);
  assert.deepEqual(ring.map((c) => c.mirrorZ), [false, true, false, true, false, true, false, true]);
  assert.ok(Math.abs(ring[2].rotationZ - Math.PI / 2) < 1e-12);
  assert.deepEqual(sectorCopies({ ...base, fullRing: true, antiperiodic: false }).map((c) => c.sign), [1, 1, 1, 1]);
});

test('coloured by part: one part per region, magnets reverse in an odd copy, air is translucent, nothing is copied into the payload', () => {
  const parts = static3dParts({ ...base, fullRing: true });
  assert.deepEqual(parts.map((p) => p.key), ['region:stator', 'region:magnet_1', 'region:air']);
  const magnet = parts[1];
  assert.deepEqual(magnet.instances.map((c) => c.colour), [partColor('magnet_1', 'magnet', 1), partColor('magnet_1', 'magnet', -1), partColor('magnet_1', 'magnet', 1), partColor('magnet_1', 'magnet', -1)]);
  assert.notEqual(partColor('magnet_1', 'magnet', 1), partColor('magnet_1', 'magnet', -1));
  assert.equal(parts[2].opacity, 0.25);
  assert.equal(magnet.vertices.length, 9);                                      // one geometry, however many copies
  assert.ok(parts.every((p) => p.emissive === 0.35));
});

test('a field: nodal regions are banded per pixel, element regions get one flat band colour per triangle (pinned)', () => {
  const parts = static3dParts({ ...base, scale: { vmin: 0, vmax: 10 } });
  const [stator, magnet] = parts;
  assert.deepEqual(stator.band.values, [0, 0.5, 0.5, 1]);                        // the normalised nodal values
  assert.equal(stator.band.bands, 11);
  assert.equal(stator.vertexColours, undefined);
  // element field of the magnet: value 4 of 0..10 -> t = 0.4 -> band 4 -> the legend swatch of band 4 (35, 255, 220)
  assert.equal(magnet.vertices.length, 9);
  assert.deepEqual(magnet.vertexColours.slice(0, 3).map((c) => Math.round(c * 255)), [35, 255, 220]);
  assert.equal(magnet.vertexColours.length, 9);
  // a value above the range lands in the top band, never a colour of its own
  const hot = static3dParts({ ...base, scale: { vmin: 0, vmax: 1 } })[1];
  assert.deepEqual(hot.vertexColours.slice(0, 3).map((c) => Math.round(c * 255)), [174, 0, 0]);
});

test('switches: wireframe, vectors and grid become parts or styles, and the tree names them', () => {
  const parts = static3dParts({ ...base, wireframe: true, showGrid: true, vectors: { points: [0, 0, 0], vectors: [0, 0, 2] }, scale: { vmin: 0, vmax: 2 } });
  assert.deepEqual(parts.slice(0, 3).map((p) => p.wire), [{ colour: '#e2e8f0', opacity: 0.22 }, { colour: '#e2e8f0', opacity: 0.22 }, { colour: '#e2e8f0', opacity: 0.22 }]);
  const keys = parts.map((p) => p.key);
  assert.deepEqual(keys.slice(-2), ['vectors', 'grid']);
  const vectors = parts.find((p) => p.key === 'vectors');
  assert.equal(vectors.segments.positions.length, 6);
  assert.deepEqual(vectors.segments.positions.slice(3), [0, 0, 1.5]);            // every arrow has the length 5 % of the radius (30 mm -> 1.5 mm)
  const grid = parts.find((p) => p.key === 'grid');
  assert.equal(grid.segments.positions.length / 3, grid.segments.colours.length / 3);
  assert.equal(grid.instances, undefined);                                       // the grid is not repeated with the sector
  const rows = static3dTree(parts, (k) => `<${k}>`);
  assert.deepEqual(rows.map((r) => r.label), ['stator', 'magnet_1', 'air', '<vectors>', '<grid>']);
});
