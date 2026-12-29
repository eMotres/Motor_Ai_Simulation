import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createEditorFramePool, frameKey, framePoolLimit, withFreshFrameAuthorization } from '../editorFramePool.ts';

const key = (modelId, version, packed_sha256) => frameKey({ modelId, version, packed_sha256 });

test('warm entries keep their insertion order and FIFO evicts the oldest', async () => {
  const disposed = [];
  const pool = createEditorFramePool({ limit: 3, dispose: (entry) => disposed.push(entry.value) });
  for (const id of ['a', 'b', 'c']) await pool.acquire(key(id, '1', id), id);
  await pool.acquire(key('a', '1', 'a'), 'replacement');
  await pool.acquire(key('d', '1', 'd'), 'd');
  assert.deepEqual(disposed, ['a']);
  assert.deepEqual(pool.entries().map((entry) => entry.value), ['b', 'c', 'd']);
});

test('dirty entry cannot be evicted until existing confirmation allows it', async () => {
  let allowed = false;
  const pool = createEditorFramePool({ limit: 1, confirmDirty: () => allowed });
  await pool.acquire(key('a', '1', 'x'), 'a');
  pool.markDirty(key('a', '1', 'x'));
  assert.equal(await pool.acquire(key('b', '1', 'y'), 'b'), null);
  assert.equal(pool.get(key('a', '1', 'x'))?.value, 'a');
  allowed = true;
  assert.equal((await pool.acquire(key('b', '1', 'y'), 'b'))?.value, 'b');
});

test('model, version and hash isolate entries; low memory and phone allow one', async () => {
  assert.notEqual(key('a', '1', 'x'), key('b', '1', 'x'));
  assert.notEqual(key('a', '1', 'x'), key('a', '2', 'x'));
  assert.notEqual(key('a', '1', 'x'), key('a', '1', 'y'));
  assert.equal(framePoolLimit({ phone: true }), 1);
  assert.equal(framePoolLimit({ deviceMemory: 4 }), 1);
  assert.equal(framePoolLimit({ deviceMemory: 8 }), 3);
});

test('a denied fresh opening never looks up or reuses a retained frame', async () => {
  const pool = createEditorFramePool();
  await pool.acquire(key('a', '1', 'x'), 'warm');
  let lookups = 0;
  const select = (ticket) => { lookups++; return pool.get(key(ticket.model, ticket.version, ticket.sha)); };
  await assert.rejects(withFreshFrameAuthorization(async () => { throw new Error('denied'); }, async (ticket) => { select(ticket); }), /denied/);
  assert.equal(lookups, 0);
  await withFreshFrameAuthorization(async () => ({ model: 'a', version: '1', sha: 'x' }), async (ticket) => {
    assert.equal(select(ticket)?.value, 'warm');
  });
  assert.equal(lookups, 1);
});

test('editor wires the fresh authorization gate, mode isolation, and dirty handoff', () => {
  const source = readFileSync(new URL('../SolidCraftEditor.tsx', import.meta.url), 'utf8');
  assert.match(source, /withFreshFrameAuthorization\(\(\) => page\.current\.load\(version\)/);
  assert.match(source, /next\.whole \? 'whole:' : 'own:'/);
  assert.match(source, /leaveActiveFrame\(\); unbind\(\); setDirty\(false\)/);
  assert.match(source, /packedTransport\.current\?\.\(\); packedTransport\.current = null; unbind\(\)/);
});

test('kept frames go, the shown one and one with unsaved changes stay', async () => {
  const disposed = [];
  const pool = createEditorFramePool({ limit: 3, dispose: (entry) => disposed.push(entry.value) });
  for (const id of ['kept', 'changed', 'shown']) await pool.acquire(id, id);
  pool.markDirty('changed');
  assert.deepEqual(pool.dropKept('shown'), ['kept']);
  assert.deepEqual(disposed, ['kept']);
  assert.deepEqual(pool.entries().map((entry) => entry.key), ['changed', 'shown']);
});

test('the limit is asked at every opening', async () => {
  let limit = 2;
  const pool = createEditorFramePool({ limit: () => limit });
  await pool.acquire('a', 'a'); await pool.acquire('b', 'b');
  assert.equal(pool.entries().length, 2);
  limit = 1;                                             // another window opened an editor
  await pool.acquire('c', 'c');
  assert.deepEqual(pool.entries().map((entry) => entry.key), ['c']);
});
