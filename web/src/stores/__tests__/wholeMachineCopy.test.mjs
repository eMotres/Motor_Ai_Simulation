// node --test - the machine an account keeps in its own copy after a load is the loaded one, without the options of the motor before it
// (lib/mergeMachine.ts, motorStore.updateGeometryViaApi, lib/dutyApply.ts).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { calls, loadStore, reset, sent, serve } from './motorStoreHarness.mjs';

const useMotorStore = await loadStore();
const read = (p) => readFileSync(new URL(p, import.meta.url), 'utf8').replace(/\r\n/g, '\n');

const LAMINATION = { stator_diameter: 80, core_thickness: 4, slot_height: 9, tooth_width: 5, tooth2_width: 4, cut_width: 1 };
const OPTIONS = { wire_bore_margin: 0.3, magnet_width: 11, magnet_chamfer: 0.5, pocket_corner_r: 0.4, pocket_follows_chamfer: 1,
  magnet_heel: 1.2, magnet_chamfer_bottom: 0.2, rotor_rib_root_fillet_r: 0.3, stator_outer_notches: false };
const load = async (params, opts) => {
  await useMotorStore.getState().updateGeometryViaApi(params, opts);
  return useMotorStore.getState().geometry;
};
const start = (geometry, writer) => {
  reset();
  globalThis.__storeWriter = writer;
  serve((m, p, body) => (m === 'PUT' ? { json: { ...(body.geometry ?? body), geometry_validation: null } } : { json: {} }));
  useMotorStore.setState({ connectedToApi: true, pendingGeometryEdits: null, geometry });
};

test('a load drops every option of the previous motor it does not name', async () => {
  start({ ...LAMINATION, ...OPTIONS, air_gap: 1.1, magnet_flat: 2 }, false);
  const g = await load({ ...LAMINATION, stator_diameter: 60, air_gap: 0.8 });
  for (const k of Object.keys(OPTIONS)) assert.ok(!(k in g), `${k} of the previous motor is still there`);
  assert.deepEqual([g.stator_diameter, g.air_gap, g.magnet_flat], [60, 0.8, 2]);
  assert.equal(calls.length, 0, 'nothing is written on the server');
});

test('an option the load names is taken, an empty one says nothing', async () => {
  start({ ...LAMINATION, magnet_width: 11, air_gap: 1.1 }, false);
  const g = await load({ ...LAMINATION, magnet_width: 7, stator_outer_notches: false, air_gap: null });
  assert.deepEqual([g.magnet_width, g.stator_outer_notches, g.air_gap], [7, false, 1.1]);
});

test('an edit of single fields keeps the options, a load that says so drops them without a whole lamination', async () => {
  start({ ...LAMINATION, ...OPTIONS }, false);
  assert.equal((await load({ tooth_width: 5.5, motor_length: 12 })).magnet_width, 11);
  const { cut_width, ...sparse } = LAMINATION;                          // a die that never stored one of the six
  const g = await load(sparse, { whole: true });
  assert.ok(!('magnet_width' in g) && !('stator_outer_notches' in g));
  assert.equal(g.cut_width, cut_width);
});

test('the server\'s own machine is not merged here: its answer is taken', async () => {
  start({ ...LAMINATION, ...OPTIONS }, true);
  const g = await load({ ...LAMINATION, tooth_width: 6 });
  assert.equal(sent('PUT', '/api/geometry').length, 1);
  assert.deepEqual([g.tooth_width, 'magnet_width' in g], [6, false]);
});

test('the keys are the ones the server resets', async () => {
  const M = await import('../../lib/mergeMachine.ts');
  const py = read('../../../../src/motor_ai_sim/geometry/motor_geometry.py');
  const constant = (name) => py.match(new RegExp(`^${name} = "([^"]+)"`, 'm'))[1];
  const registry = py.slice(py.indexOf('OPTIONAL_KEYS'), py.indexOf('_RESET_FLAGS ='));
  const reset_ = registry.split('OptionalKey(').slice(1).filter((e) => /reset_on_whole_load=True/.test(e))
    .map((e) => { const n = e.match(/^\s*("([^"]+)"|\w+)/); return n[2] ?? constant(n[1]); });
  assert.ok(reset_.length >= 8, 'the registry was not read');
  assert.deepEqual([...M.WHOLE_LOAD_ABSENT_KEYS].sort(), [...reset_, constant('STATOR_OUTER_NOTCHES')].sort());
  const six = [...py.match(/_WHOLE_LAMINATION_KEYS = \(([^)]+)\)/)[1].matchAll(/"([^"]+)"/g)].map((m) => m[1]);
  assert.deepEqual([...M.WHOLE_LAMINATION_KEYS], six);
});

test('the loads of the page say that they are loads', () => {
  assert.match(read('../../lib/dutyApply.ts'), /updateGeometryViaApi\(p\.geometry, \{ whole: true \}\)/);
  assert.match(read('../../components/compare/ComparePanel.tsx'), /\{ whole: true, \.\.\.\(winding \? \{ winding \} : \{\}\) \}/);
});
