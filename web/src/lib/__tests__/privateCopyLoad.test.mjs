// node --test - a private copy of a motor (My motors) is loaded whole or not at all.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { calls, loadModule, reset, sent, serve } from '../../stores/__tests__/motorStoreHarness.mjs';

const M = await loadModule('../../lib/compareApply.ts', '../../lib/machineLoadDeps.ts', '../motorStore.ts');
const PAYLOAD = {
  geometry: { stator_diameter: 60, num_slots: 12, stator_outer_notches: false, note: 'x' },
  winding: { phases: 3 }, materials: { magnet: 'N42SH', stator_core: '20SW1200', shaft: 'steel', air_gap: 'air', sleeve: null },
  sim: { current_a: 20, gamma_deg: 5, rpm: 3000, mode: 'generator', connection: '2S-2P', star_delta: 'delta' }, duty: { mesh: { 'sim.coilTemp': 95 } },
};
const load = () => M.loadCompareRow('copy', M.machineOfPayload(PAYLOAD), M.machineLoadDeps('My motors: copy'));
const start = (writer, put) => {
  reset();
  globalThis.__storeWriter = writer;
  M.useMotorStore.setState({ connectedToApi: true, geometry: { stator_diameter: 200, num_slots: 24, magnet_width: 9 }, pendingGeometryEdits: null });
  serve((m, p, body) => (m === 'PUT' ? put(body) : { json: {} }));
};
const sim = (k) => JSON.parse(localStorage.getItem(`sim.${k}`));

test('the payload is read whole: flag, winding, delta, every assignable material, temperature', () => {
  const m = M.machineOfPayload(PAYLOAD);
  assert.deepEqual(m.geometry, { stator_diameter: 60, num_slots: 12, stator_outer_notches: false });
  assert.deepEqual(m.winding, { connection: '2S-2P', phases: 3 });
  assert.deepEqual(m.materials, { magnet: 'N42SH', stator_core: '20SW1200', shaft: 'steel' });
  assert.deepEqual([m.starDelta, m.mode, m.current, m.gamma, m.rpm, m.coilTemp], ['delta', 'generator', 20, 5, 3000, 95]);
  assert.deepEqual(M.machineOfPayload({ ...PAYLOAD, winding: { phases: 6, set1_paths: '1,2' } }).winding,
    { connection: '2S-2P', phases: 6, set1_paths: '1,2', set_neutrals: 'isolated' });
});

test('a refused geometry stops the load: no material, no operating point', async () => {
  start(true, () => ({ status: 422, json: { detail: { hint: 'does not fit' } } }));
  const r = await load();
  assert.equal(r.ok, false);
  assert.match(r.error, /was not loaded/);
  assert.equal(calls.filter((c) => c.method === 'PATCH').length, 0);
  assert.equal(localStorage.getItem('sim.current'), null);
  assert.equal(localStorage.getItem('mat.assign.local'), null);
});

test('the owner\'s load goes to the server: die released, geometry with its winding, materials, operating point', async () => {
  start(true, () => ({ json: { stator_diameter: 60, num_slots: 12, geometry_validation: null } }));
  const r = await load();
  assert.deepEqual([r.ok, r.incomplete], [true, []]);
  const first = calls.filter((c) => c.method !== 'GET').map((c) => c.path);
  assert.deepEqual(first.slice(0, 2), ['/api/family/deactivate', '/api/geometry/load']);
  assert.equal(calls.find((c) => c.method === 'PUT').body.winding.connection, '2S-2P');
  assert.equal(sent('PATCH', '/api/materials').length, 3);
  assert.equal(sent('PATCH', '/api/simulation/config')[0].body.star_delta, 'delta');
});

test('an ordinary account gets it as its own copy, without the options of the motor before', async () => {
  start(false, () => assert.fail('nothing is written on the server'));
  assert.equal((await load()).ok, true);
  const g = M.useMotorStore.getState().geometry;
  assert.equal(g.stator_diameter, 60);
  assert.ok(!('magnet_width' in g));
  assert.equal(JSON.parse(localStorage.getItem('mat.assign.local')).magnet, 'N42SH');
  assert.deepEqual([sim('current'), sim('starDelta'), sim('connection')], [20, 'delta', '2S-2P']);
});

test('the page asks about unsaved work first and loads through this rule', () => {
  const src = readFileSync(new URL('../../components/catalog/MyMotorsPanel.tsx', import.meta.url), 'utf8');
  assert.ok(src.indexOf('await guardLoad(') > 0 && src.indexOf('await guardLoad(') < src.indexOf('/payload`'));
  assert.match(src, /loadCompareRow\(m\.name, machineOfPayload\(/);
});
