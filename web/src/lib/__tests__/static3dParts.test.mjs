import test from 'node:test';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import { build } from 'esbuild';

// Bundled as the page bundles it: the colours come from the viewer folder, which Node alone cannot load.
const built = await build({ entryPoints: [fileURLToPath(new URL('../static3dParts.ts', import.meta.url))], bundle: true, format: 'esm', write: false, logLevel: 'silent' });
const { partColor, sectorCopies, static3dParts, static3dTree } = await import(`data:text/javascript;base64,${Buffer.from(built.outputFiles[0].text).toString('base64')}`);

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
  const rows = static3dTree(parts, (id, v) => `<${id}${v ? JSON.stringify(v) : ''}>`);
  assert.deepEqual(rows.map((r) => r.label), ['<stator>', '<magnets>', '<air>', '<vectors>', '<grid>']);
  assert.deepEqual(rows[1].children.map((r) => r.label), ['<magnet{"n":2,"pole":"N"}>']);
  assert.equal(parts.find((p) => p.key === 'region:air').noFit, true);               // the air round the machine and the grid are drawn, never framed
  assert.equal(grid.noFit, true);
});

test('Fields with no solve draws the geometry: solids and conductors, no field colours', () => {
  const ring = (r) => Array.from({ length: 12 }, (_, i) => [r * Math.cos((i / 12) * 2 * Math.PI), r * Math.sin((i / 12) * 2 * Math.PI)]);
  const geom = {
    regions: [{ name: 'stator', kind: 'iron', polarity: null, centroid_mm: null, M_dir_deg: null, parts: [{ outer: ring(30), holes: [ring(20)] }] },
      { name: 'magnet_0', kind: 'magnet', polarity: 1, centroid_mm: [22, 0], M_dir_deg: 90, parts: [{ outer: ring(3).map(([x, y]) => [x + 22, y]), holes: [] }] }],
    coils: { sides: [{ index: 0, parts: [{ outer: ring(2).map(([x, y]) => [x + 25, y]), holes: [] }] }], end_turn_band_mm: 2 },
    extrusion: { z_lo_mm: -6, z_hi_mm: 6, modelled_z_lo_mm: 0, modelled_z_hi_mm: 6 },
    machine: { stator_od_mm: 60, rotor_od_mm: 40, stator_bore_mm: 41 },
  };
  const parts = static3dParts({ ...base, geom, surface: null, scale: null, showCoils: true, showMagnetArrows: true });
  assert.deepEqual(parts.map((p) => p.key), ['region:stator', 'region:magnet_0', 'coils', 'arrows']);
  assert.ok(parts.every((p) => p.vertices.length > 0 && !p.vertexColours && !p.band));
  assert.equal(parts.find((p) => p.key === 'coils').opacity, 0.95);                 // no mesh on screen: the copper is opaque as in the geometry view
});

test('the tree reads like the Materials tree: Stator core, Winding, Rotor core, Magnets > Magnet n N|S, Shaft, then what only this view draws', () => {
  const region = (name, kind, polarity = null) => ({ name, kind, polarity, positions: [0, 0, 0, 1, 0, 0, 0, 1, 0], indices: [0, 1, 2], values: null, values_node: null });
  const surfaces = { regions: ['shaft', 'magnet_0', 'magnet_1', 'rotor', 'stator', 'air'].map((n) => region(n, n.startsWith('magnet') ? 'magnet' : 'iron', n === 'magnet_1' ? -1 : 1)) };
  const parts = static3dParts({ ...base, surface: surfaces, showGrid: true });
  const rows = static3dTree(parts, (id, v) => (v ? `${id} ${v.n} ${v.pole}` : id));
  assert.deepEqual(rows.map((r) => r.label), ['stator', 'rotor', 'magnets', 'shaft', 'air', 'grid']);
  assert.deepEqual(rows[2].children.map((r) => r.label), ['magnet 1 N', 'magnet 2 S']);
  assert.deepEqual(rows[2].sceneNames, []);
  assert.ok(rows.every((r) => r.colour));
});
