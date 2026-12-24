// node --test - the whole way of a person: a motor of his own is saved, a catalogue motor is loaded and edited, the saved one stays as it was.
// The real load (lib/dutyApply.ts), the real store and the real auto-save against a small server.
import test from 'node:test';
import assert from 'node:assert/strict';
import { calls, loadModule, reset, serve } from '../../../stores/__tests__/motorStoreHarness.mjs';

const M = await loadModule('../../components/common/motorSettings.ts', '../../lib/dutyApply.ts', '../motorStore.ts');
const settle = () => new Promise((r) => { setTimeout(r, 1100); });      // the auto-save waits 0.9 s

const MINE = { stator_diameter: 60, num_slots: 12, tooth_width: 4 };
const OTHER = { stator_diameter: 200, num_slots: 24, tooth_width: 9 };
let live;                                                               // the machine in the server's config
let presets;                                                            // what is stored under each private id
const start = (writer) => {
  reset();
  globalThis.__storeWriter = writer;
  globalThis.__geoCopy = writer ? null : JSON.stringify(MINE);
  live = { ...MINE };
  presets = { mine_1: { ...MINE } };
  serve((m, p, body, query) => {
    if (p === '/api/family/payload/D/C') return { json: { die: 'D', config: 'C', geometry: OTHER, winding: {}, materials: {}, sim: { current_a: 10, rpm: 1000 }, duty: {} } };
    if (m === 'PUT') { live = { ...live, ...(body.geometry ?? body) }; return { json: { ...live, geometry_validation: null } }; }
    if (p === '/api/config') return { json: { geometry: query.geo ? JSON.parse(query.geo) : live } };
    if (m === 'POST' && p === '/api/presets') { presets[body.id] = body.geometry ?? { ...live }; return { json: { id: body.id } }; }
    const own = p.match(/^\/api\/presets\/([^/]+)\/settings$/);
    if (own) { presets[own[1]] = { ...presets[own[1]], ...body.geometry }; return { json: {} }; }
    return { json: {} };
  });
  localStorage.setItem('motor.active', JSON.stringify({ id: 'mine_1', name: 'Mine 1' }));
  M.useMotorStore.setState({ connectedToApi: true, geometry: { ...MINE }, pendingGeometryEdits: null });
};

for (const [who, writer] of [['the owner of the server machine', true], ['an account on its own copy', false]]) {
  test(`${who}: the geometry of a loaded motor is not written into the saved one`, async () => {
    start(writer);
    await M.applyDutyEverywhere('D', 'C', 'rated', writer, {});
    if (!writer) globalThis.__geoCopy = JSON.stringify(M.useMotorStore.getState().geometry);
    assert.equal(M.useMotorStore.getState().geometry.stator_diameter, 200, 'the motor is loaded');
    M.syncActiveMotor();                                                // the first edit after the load
    await settle();
    assert.deepEqual(presets.mine_1, MINE);
    assert.ok(calls.some((c) => c.path === '/api/family/payload/D/C'));
  });
}
