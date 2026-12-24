// node --test - the saved optimisation runs of a motor: Open names the motor it is filed under and the run stays on screen.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { loadStore, reset, sent, serve } from './motorStoreHarness.mjs';

const useMotorStore = await loadStore();
const get = () => useMotorStore.getState();
const SAVED = { run_id: 'saved 1', running: false, points: [{ td: 1 }] };
const LAST = { run_id: 'last', running: false, points: [{ td: 2 }] };
const REF = { run_id: 'saved 1', die: 'D', config: 'C' };
let last;
/** The route as the server has it: die and config are required. */
const start = () => {
  reset();
  last = LAST;
  useMotorStore.setState({ connectedToApi: true, descentState: null, openedRun: null, appliedSave: { ok: true, name: 'x' }, descentRunning: false });
  serve((m, p, body, q) => (p === '/api/optimization/descent/progress' ? { json: last }
    : p === '/api/optimization/runs/saved%201' ? (q.die === 'D' && q.config === 'C' ? { json: { run_id: 'saved 1', state: SAVED } }
      : { status: 422, json: { detail: [{ msg: 'Field required' }] } })
    : { status: 404, json: { detail: `no saved optimisation run on ${q.die}/${q.config}` } }));
};

test('Open asks for the run with the motor it is filed under and shows it', async () => {
  start();
  await get().openSavedRun(REF);
  assert.deepEqual(sent('GET', '/api/optimization/runs/saved%201')[0].query, { die: 'D', config: 'C' });
  assert.deepEqual(get().descentState, SAVED);
  assert.equal(get().appliedSave, null, 'the line of an earlier apply belongs to another run');
});

test('the poll of the page does not replace an opened run; Close brings the last run back', async () => {
  start();
  await get().openSavedRun(REF);
  await get().loadLastDescent();
  assert.equal(get().descentState.run_id, 'saved 1');
  await get().closeSavedRun();
  assert.equal(get().descentState.run_id, 'last');
  assert.equal(get().openedRun, null);
});

test('a run that started takes the place of an opened one', async () => {
  start();
  await get().openSavedRun(REF);
  last = { ...LAST, running: true };
  await get().loadLastDescent();
  assert.equal(get().descentState.run_id, 'last');
  assert.equal(get().openedRun, null);
});

test('a run that cannot be opened leaves the page as it was and says the reason', async () => {
  start();
  await get().loadLastDescent();
  await assert.rejects(get().openSavedRun({ run_id: 'gone', die: 'D', config: 'C' }), /no saved optimisation run on D\/C/);
  assert.equal(get().descentState.run_id, 'last');
  assert.equal(get().openedRun, null);
});

test('the list opens a run through the store with both names, and a saved run is not filed as the last one in Compare', () => {
  const src = (f) => readFileSync(new URL(`../../components/sweep/${f}`, import.meta.url), 'utf8');
  assert.match(src('SavedRuns.tsx'), /openSavedRun\(\{ run_id: row\.run_id, die: list!\.die, config: list!\.config \}\)/);
  assert.match(src('AutoOptimizePanel.tsx'), /disabled=\{!certified \|\| !!openedRun\}/);
});
