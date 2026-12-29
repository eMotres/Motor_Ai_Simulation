import test from 'node:test';
import assert from 'node:assert/strict';
import { LARGE_SOURCE_BYTES, needsPackedCopy, mayAutoReplace, newestOlderPacked, prefetchPackedTargets, resetPackedPrefetch, relatedProjectIds, prefetchAllowed } from '../packedOpening.ts';

const deferred = () => { let resolve; const promise = new Promise((done) => { resolve = done; }); return { promise, resolve }; };

test('large-source opt-in and automatic replacement guard', () => {
  assert.equal(needsPackedCopy(LARGE_SOURCE_BYTES + 1, false), true);
  assert.equal(needsPackedCopy(LARGE_SOURCE_BYTES, false), false);
  assert.equal(needsPackedCopy(LARGE_SOURCE_BYTES + 1, true), false);
  assert.equal(mayAutoReplace({ dirty: false, pending: false, typed: false, editing: false, busy: false, visible: true }), true);
  for (const blocked of ['dirty', 'pending', 'typed', 'editing', 'busy']) {
    assert.equal(mayAutoReplace({ dirty: false, pending: false, typed: false, editing: false, busy: false, visible: true, [blocked]: true }), false);
  }
  assert.equal(mayAutoReplace({ dirty: false, pending: false, typed: false, editing: false, busy: false, visible: false }), false);
});

test('older packed selection tries newest older first and skips absent copies', async () => {
  const asked = [];
  const got = await newestOlderPacked([{ number: 1 }, { number: 3 }, { number: 2 }, { number: 4 }], 4,
    async (row) => { asked.push(row.number); if (row.number === 3) throw new Error('HTTP 404'); return `v${row.number}`; },
    (error) => error.message === 'HTTP 404');
  assert.deepEqual(asked, [3, 2]);
  assert.equal(got.version.number, 2);
});

test('visible project family includes parents and descendants without loops or duplicates', () => {
  const rows = [
    { id: 'root', parent_project: null }, { id: 'middle', parent_project: 'root' },
    { id: 'selected', parent_project: 'middle' }, { id: 'child', parent_project: 'selected' },
    { id: 'grandchild', parent_project: 'child' }, { id: 'outside', parent_project: null },
  ];
  assert.deepEqual(relatedProjectIds(rows, 'selected'), ['selected', 'middle', 'root', 'child', 'grandchild']);
  assert.deepEqual(relatedProjectIds(rows.filter((row) => row.id !== 'middle'), 'selected'), ['selected', 'child', 'grandchild']);
  assert.deepEqual(relatedProjectIds([{ id: 'a', parent_project: 'b' }, { id: 'b', parent_project: 'a' }], 'a'), ['a', 'b']);
});

test('prefetch is disabled on phones, data saver and hidden pages', () => {
  const navigatorBefore = Object.getOwnPropertyDescriptor(globalThis, 'navigator');
  const documentBefore = Object.getOwnPropertyDescriptor(globalThis, 'document');
  const set = (name, value) => Object.defineProperty(globalThis, name, { configurable: true, value });
  try {
    set('document', { hidden: false });
    set('navigator', { userAgent: 'desktop', connection: { saveData: false, effectiveType: '4g' } });
    assert.equal(prefetchAllowed(), true);
    set('navigator', { userAgent: 'iPhone', connection: { saveData: false } });
    assert.equal(prefetchAllowed(), false);
    set('navigator', { userAgent: 'desktop', connection: { saveData: true } });
    assert.equal(prefetchAllowed(), false);
    set('document', { hidden: true });
    assert.equal(prefetchAllowed(), false);
  } finally {
    if (navigatorBefore) Object.defineProperty(globalThis, 'navigator', navigatorBefore); else delete globalThis.navigator;
    if (documentBefore) Object.defineProperty(globalThis, 'document', documentBefore); else delete globalThis.document;
  }
});

test('prefetch stays serial and reserves budget across navigation during download', async () => {
  resetPackedPrefetch();
  const download = deferred(), firstStarted = deferred();
  const calls = [], downloads = [];
  let live = true;
  const prepare = async (key, ask) => { calls.push(key); const ticket = await ask(); return { ticket, bytes: () => { downloads.push(key); if (key === 'first') firstStarted.resolve(); return key === 'first' ? download.promise : Promise.resolve(new Uint8Array(1)); } }; };
  const target = (key, size) => ({ key, ask: async () => ({ path: `/api/${key}`, packed_sha256: 'a'.repeat(64), packed_size: size }) });
  const first = prefetchPackedTargets([target('first', 100_000_000)], () => live, () => true, prepare);
  await firstStarted.promise;
  const second = prefetchPackedTargets([target('second', 60_000_000)], () => true, () => true, prepare);
  assert.deepEqual(calls, ['first']);
  live = false;
  download.resolve(new Uint8Array(1));
  await Promise.all([first, second]);
  assert.deepEqual(calls, ['first', 'second']); // second ticket is fresh, bytes over cap are skipped
  const later = await prefetchPackedTargets([target('third', 60_000_000)], () => true, () => true, prepare);
  assert.equal(later, undefined);
  assert.deepEqual(calls, ['first', 'second', 'third']);
  assert.deepEqual(downloads, ['first']);
});

test('account reset invalidates queued work without starting another download', async () => {
  resetPackedPrefetch();
  const download = deferred(), started = deferred();
  const calls = [];
  const prepare = async (key, ask) => { calls.push(key); return { ticket: await ask(), bytes: () => { started.resolve(); return download.promise; } }; };
  const item = (key) => ({ key, ask: async () => ({ path: `/api/${key}`, packed_sha256: 'a'.repeat(64), packed_size: 1 }) });
  const first = prefetchPackedTargets([item('old')], () => true, () => true, prepare);
  await started.promise;
  const queued = prefetchPackedTargets([item('queued')], () => true, () => true, prepare);
  resetPackedPrefetch();
  download.resolve(new Uint8Array(1));
  await Promise.all([first, queued]);
  assert.deepEqual(calls, ['old']);
});
