// node --test - a preset the user saved receives its own machine only (components/common/motorSettings.ts and the loads that call it).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { calls, loadModule, reset, sent, serve } from '../../../stores/__tests__/motorStoreHarness.mjs';

const M = await loadModule('../../components/common/motorSettings.ts');
const read = (p) => readFileSync(new URL(p, import.meta.url), 'utf8').replace(/\r\n/g, '\n');
const settle = () => new Promise((r) => { setTimeout(r, 1100); });      // the auto-save waits 0.9 s

const MINE = { id: 'mine_1', name: 'Mine 1' };
const CONTEXT = read('../../../lib/dutySettings.ts').match(/const CTX = '([^']+)'/)[1];
let machine;                                                            // what the server's config holds
const start = (active) => {
  reset();
  globalThis.__geoCopy = null;
  machine = { stator_diameter: 60 };
  serve((m, p, body, query) => {
    if (p === '/api/config') return { json: { geometry: query.geo ? JSON.parse(query.geo) : machine } };
    if (p === '/api/presets') return { json: { id: body.id ?? 'new_id' } };
    return { json: {} };
  });
  localStorage.setItem('motor.active', JSON.stringify(active));
};
const intoPresets = () => calls.filter((c) => c.method === 'POST' && c.path.startsWith('/api/presets'));

test('an edit of the saved motor still goes into it', async () => {
  start(MINE);
  M.syncActiveMotor();
  await settle();
  assert.deepEqual(sent('POST', '/api/presets/mine_1/settings')[0]?.body.geometry, { stator_diameter: 60 });
});

test('a load of another motor ends it: neither the edit that waits nor a later one writes the other machine into it', async () => {
  start(MINE);
  M.syncActiveMotor();                       // an edit less than 0.9 s before the load
  M.leaveSavedMotor().done();
  machine = { stator_diameter: 200 };
  M.syncActiveMotor();
  await settle();
  assert.equal(sent('POST', '/api/presets/mine_1/settings').length, 0);
  assert.equal(M.getActiveMotor()?.id, 'my_motor', 'the working preset takes over');
});

test('a load that did not happen keeps the saved motor; the working preset is never left', () => {
  start(MINE);
  M.leaveSavedMotor().back();
  assert.deepEqual(M.getActiveMotor(), MINE);
  start({ id: 'my_motor', name: 'My motor' });
  M.leaveSavedMotor().done();
  assert.equal(M.getActiveMotor().id, 'my_motor');
  assert.equal(intoPresets().length, 0);
});

test('with a catalogue point on screen a saved motor is not written, also when an older page left it active', async () => {
  start(MINE);
  machine = { stator_diameter: 201 };
  localStorage.setItem(CONTEXT, JSON.stringify({ die: 'D', config: 'C', duty: 'rated' }));
  M.syncActiveMotor();
  await settle();
  assert.equal(intoPresets().length, 0);
});

test('an account with its own copy saves the machine on its screen, not the one in the server\'s config', async () => {
  start(MINE);
  globalThis.__geoCopy = JSON.stringify({ stator_diameter: 85, stator_outer_notches: false });
  M.syncActiveMotor();
  await settle();
  assert.deepEqual(sent('POST', '/api/presets/mine_1/settings')[0].body.geometry, { stator_diameter: 85, stator_outer_notches: false });
  await M.createMotorFromCurrent('Copy');
  await M.overwriteActiveMotor();
  for (const c of sent('POST', '/api/presets')) assert.equal(c.body.geometry?.stator_diameter, 85);
  assert.equal(sent('POST', '/api/presets').length, 2);
  // the account whose machine IS the server's lets the server take its own
  start(MINE);
  await M.overwriteActiveMotor();
  assert.ok(!('geometry' in sent('POST', '/api/presets')[0].body));
});

test('an applied design names the motor it was made on as its source', async () => {
  const A = await loadModule('../../lib/appliedAutoSave.ts');
  const source = async () => { await A.autoSaveAppliedDesign({ mode: 'descent' }); const b = sent('POST', '/api/presets/from_applied').at(-1).body; return [b.source_id, b.source_name]; };
  start(MINE);
  assert.deepEqual(await source(), ['mine_1', 'Mine 1']);
  localStorage.setItem(CONTEXT, JSON.stringify({ die: 'D', config: 'C', duty: 'rated' }));
  assert.deepEqual(await source(), ['', 'D / C'], 'the server overwrites the preset with that id');
});

test('every load of another machine leaves the saved motor before its first write', () => {
  const duty = read('../../../lib/dutyApply.ts');
  assert.equal((duty.match(/const saved = leaveSavedMotor\(\);/g) ?? []).length, 2, 'the owner\'s load and the copy');
  assert.ok(duty.indexOf('leaveSavedMotor();') < duty.indexOf('await updateGeometryViaApi('));
  assert.match(read('../../../lib/dutyLocalApply.ts'), /leaveSavedMotor\(\)\.done\(\);/);
  assert.match(read('../../../lib/familyContext.ts'), /const saved = leaveSavedMotor\(\);/);
});
