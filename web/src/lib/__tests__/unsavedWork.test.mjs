// node --test — what a load of another machine would lose (owner 2026-10-29): the pure half of
// lib/loadGuard.  Imports lib/unsavedWork.ts itself (Node >= 22.18 / 24; else skipped).
import test from 'node:test';
import assert from 'node:assert/strict';

let U = null;
try { U = await import('../unsavedWork.ts'); } catch { /* old Node */ }
const t = U ? test : test.skip;

// A tiny localStorage for the one key the module keeps.
const mem = new Map();
globalThis.localStorage = {
  getItem: (k) => (mem.has(k) ? mem.get(k) : null),
  setItem: (k, v) => { mem.set(k, String(v)); },
  removeItem: (k) => { mem.delete(k); },
};

t('nothing at stake asks nothing', () => {
  assert.equal(U.stakeIsEmpty({ jobs: [], unsavedRun: false, edits: null }), true);
  assert.equal(U.stakeIsEmpty({ jobs: [], unsavedRun: false, edits: { any: false } }), true);
});

t('a running job, an unsaved run or geometry edits each put something at stake', () => {
  const job = [{ run_id: 'r1', kind: 'optimizer.scan', state: 'running' }];
  assert.equal(U.stakeIsEmpty({ jobs: job, unsavedRun: false, edits: null }), false);
  assert.equal(U.stakeIsEmpty({ jobs: [], unsavedRun: true, edits: null }), false);
  assert.equal(U.stakeIsEmpty({ jobs: [], unsavedRun: false, edits: { any: true } }), false);
});

t('only running or queued jobs count; finished ones do not', () => {
  const rows = [
    { run_id: 'a', kind: 'optimizer.scan', state: 'running' },
    { run_id: 'b', kind: 'transient', state: 'queued' },
    { run_id: 'c', kind: 'transient', state: 'done' },
    { run_id: 'd', kind: 'coupled', state: 'interrupted' },
    { run_id: 'e', kind: 'optimizer.descent', state: 'cancelled' },
  ];
  assert.deepEqual(U.busyJobs(rows).map((j) => j.run_id), ['a', 'b']);
  assert.deepEqual(U.busyJobs(null), []);
});

t('the unsaved 14-turn geometry of the incident is a drift', () => {
  const saved = { stack_mm: 100, turns: 11, wire_height_mm: 0.5 };
  const live = { motor_length: 100, num_wires_per_slot: 14, wire_height: 0.5 };
  const d = U.buildDrift(saved, live);
  assert.equal(d.any, true);
  assert.deepEqual(d.turns, [11, 14]);
  assert.equal(d.stack, undefined);
  assert.equal(U.buildDrift(saved, { ...live, num_wires_per_slot: 11 }).any, false);
  // unknown on either side is not a drift (a machine that stores no build)
  assert.equal(U.buildDrift({}, live).any, false);
  assert.equal(U.buildDrift(saved, null).any, false);
});

t('a finished run stays unsaved until it is saved or the machine is loaded', () => {
  mem.clear();
  assert.equal(U.hasUnsavedRun(), false);
  U.noteFreshRun(1000);
  assert.equal(U.hasUnsavedRun(), true);
  U.markRunsSaved();
  assert.equal(U.hasUnsavedRun(), false);
});

t('blocked storage never breaks the question', () => {
  const keep = globalThis.localStorage;
  globalThis.localStorage = { getItem() { throw new Error('blocked'); }, setItem() { throw new Error('blocked'); }, removeItem() { throw new Error('blocked'); } };
  assert.doesNotThrow(() => { U.noteFreshRun(); U.markRunsSaved(); });
  assert.equal(U.hasUnsavedRun(), false);
  globalThis.localStorage = keep;
});

t('the tooltip names each thing at stake once', () => {
  const stake = {
    jobs: [{ run_id: 'a', kind: 'optimizer.scan', state: 'running' }, { run_id: 'b', kind: 'optimizer.scan', state: 'queued' }],
    unsavedRun: true,
    edits: { any: true, turns: [11, 14] },
  };
  const items = U.stakeItems(stake, 'rated', (w) => w);
  assert.deepEqual(items.map((i) => i.key), ['running', 'run', 'edits']);
  assert.equal(items[0].vars.what, 'sweep');
  assert.match(items[2].vars.what, /turns 11 → 14/);
});

t('every load of another machine asks first, a Compare row too, and the question names it', async () => {
  assert.equal(U.targetLabel({ die: 'Die 1', config: 'L40' }), 'Die 1 / L40');
  assert.equal(U.targetLabel({ die: 'Die 1 / L40 / rated, 24.12.', config: '' }), 'Die 1 / L40 / rated, 24.12.');
  const { readFileSync } = await import('node:fs');
  const read = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
  const cmp = read('../../components/compare/ComparePanel.tsx');
  const body = cmp.slice(cmp.indexOf('const applyPoint = async'), cmp.indexOf('const del = '));
  assert.ok(body.indexOf('guardLoad(') > 0 && body.indexOf('guardLoad(') < body.indexOf('loadCompareRow('),
    'the question comes before anything is released or written');
  assert.match(read('../../components/common/LoadGuardDialog.tsx'), /targetLabel\(ask\.target\)/);
});

t('a wire that the load itself fitted to the slot is nobody\'s edit (2026-12-26)', () => {
  const saved = { stack_mm: 12, wire_height_mm: 0.65, turns: 9 };
  const opened = { motor_length: 12, num_wires_per_slot: 9, wire_height: 0.525555 };
  mem.clear();
  assert.equal(U.editedBuild('D', 'L12', saved, opened).any, true, 'without the note: compared with the stored configuration');
  U.noteOpenedBuild('D', 'L12', opened);
  assert.equal(U.editedBuild('D', 'L12', saved, opened).any, false);
  assert.deepEqual(U.editedBuild('D', 'L12', saved, { ...opened, num_wires_per_slot: 10 }).turns, [9, 10], 'a real edit still asks');
  assert.equal(U.editedBuild('D', 'L12', saved, { ...opened, wire_height: 0.5 }).any, true);
  assert.equal(U.editedBuild('D', 'L20', saved, opened).any, true, 'the note is for the motor that was opened');
  assert.equal(U.editedBuild('D', 'L12', { ...saved, wire_height_mm: 0.525555 }, opened).any, false);
  mem.set('sim.openedBuild', '{broken'); assert.equal(U.editedBuild('D', 'L12', saved, opened).any, true);
  mem.set('sim.openedBuild', JSON.stringify({ die: 'D', config: 'L12', build: {} })); assert.equal(U.editedBuild('D', 'L12', saved, opened).any, true, 'an empty note proves nothing');
  mem.clear();
});
