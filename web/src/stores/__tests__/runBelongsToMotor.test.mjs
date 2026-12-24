// node --test - a run of the optimiser is applied to the motor it was made on, and "Applied" is said of that run and that machine only.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { calls, loadModule, reset, sent, serve } from './motorStoreHarness.mjs';

const { useMotorStore, designApplied } = await loadModule('../motorStore.ts');
const get = () => useMotorStore.getState();
const CONTEXT = readFileSync(new URL('../../lib/dutySettings.ts', import.meta.url), 'utf8').match(/const CTX = '([^']+)'/)[1];
const best = { x: { tooth_width: 9.4 }, metrics: { current_a: 55, cogging_sampling_final_quality_sufficient: true } };
const run = { running: false, run_id: 'r1', final_validation_status: 'certified', apply_eligible: true, best };
const point = { sampling_quality: 'standard', overrides: { tooth_width: 7.1 }, current_a: 50 };
let answer;      // what the server says of the run at the moment of the Apply
const start = (state = {}) => {
  reset();
  globalThis.__storeWriter = true;
  answer = { ...run };
  useMotorStore.setState({ connectedToApi: true, descentState: run, openedRun: null, appliedDesign: null, appliedSave: null,
    pendingGeometryEdits: null, geometry: { stator_diameter: 80, tooth_width: 8 }, ...state });
  serve((m, p, body) => (p === '/api/optimization/descent/progress' ? { json: answer }
    : p === '/api/optimization/runs/r1' ? { json: { state: run, matches_loaded_machine: answer.matches_loaded_machine } }
    : p === '/api/optimization/descent/validate_point' ? { json: { res: { cogging_sampling_final_quality_sufficient: true, nonlinear_converged: true },
        point: { ...point, overrides: best.x, apply_eligible: true, recheck_target: body.target } } }
    : m === 'PUT' ? { json: { ...get().geometry, ...body, geometry_validation: null } }
    : { json: {} }));
};
const wrote = () => calls.filter((c) => c.method !== 'GET').length;
const onScreen = (die, config) => localStorage.setItem(CONTEXT, JSON.stringify({ die, config, duty: 'rated' }));

test('the server says that the machine is another one: nothing is written, by none of the three ways', async () => {
  for (const apply of [() => get().applyDescentBest(), () => get().applyDescentPoint(point), () => get().verifyAndApplyDescentPoint('best')]) {
    start();
    answer.matches_loaded_machine = false;
    const r = await apply();
    assert.equal(r.ok, false);
    assert.match(r.error, /not the one this run was made on/);
    assert.equal(wrote(), 0);
  }
});

test('a saved run is applied to the motor it is filed under only', async () => {
  start({ openedRun: { run_id: 'r1', die: 'D', config: 'C' } });
  onScreen('D', 'other');
  const r = await get().applyDescentBest();
  assert.match(r.error, /belongs to D \/ C/);
  assert.equal(wrote(), 0);
  onScreen('D', 'C');
  assert.equal((await get().applyDescentBest()).ok, true);
  assert.deepEqual(sent('PUT', '/api/geometry')[0].body, { tooth_width: 9.4 });
});

test('another run took the place of the one on screen: the picked point is not applied', async () => {
  start();
  answer = { ...run, run_id: 'r2' };
  assert.match((await get().applyDescentPoint(point)).error, /another run/);
  assert.equal(wrote(), 0);
});

test('a server that does not say it, and an account on its own copy, apply as before', async () => {
  start();
  assert.equal((await get().applyDescentBest()).ok, true);
  start();
  answer.matches_loaded_machine = false;
  globalThis.__storeWriter = false;
  assert.equal((await get().applyDescentBest()).ok, true);
});

test('"Applied" ends with another run, another motor or an edit, and a picked point is not the best design', async () => {
  start();
  assert.equal(designApplied(get()), false);
  await get().applyDescentBest();
  assert.equal(designApplied(get()), true);
  useMotorStore.setState({ geometry: { ...get().geometry, stator_diameter: 80.00000000001 } });
  assert.equal(designApplied(get()), true, 'the same machine, read back with a rounding');
  const g = get().geometry;
  useMotorStore.setState({ geometry: { ...g, stator_diameter: 200 } });
  assert.equal(designApplied(get()), false, 'another motor');
  useMotorStore.setState({ geometry: g, descentState: { ...run, run_id: 'r2' } });
  assert.equal(designApplied(get()), false, 'another run');
  start();
  await get().applyDescentPoint(point);
  assert.equal(designApplied(get()), false);
  start();
  await get().verifyAndApplyDescentPoint('best');
  assert.equal(designApplied(get()), true);
});

test('both cards take "Applied" from the store and drop the pick and the messages of another run', () => {
  const src = (f) => readFileSync(new URL(`../../components/sweep/${f}`, import.meta.url), 'utf8');
  for (const f of ['DescentPanel.tsx', 'AutoOptimizePanel.tsx']) assert.match(src(f), /const applied = useMotorStore\(designApplied\);/, f);
  assert.match(src('DescentPanel.tsx'), /useEffect\(\(\) => \{ setSelectedPt\(null\); setVerifyMsg\(null\); \}, \[shownRun\]\)/);
  assert.match(src('AutoOptimizePanel.tsx'), /useEffect\(\(\) => \{ setSavedPoint\(null\); setVerifyMsg\(null\); \}, \[st\.run_id\]\)/);
});
