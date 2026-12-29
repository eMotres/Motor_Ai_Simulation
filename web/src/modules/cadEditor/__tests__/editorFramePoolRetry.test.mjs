import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createEditorFramePool } from '../editorFramePool.ts';

test('clean eviction preserves every dirty retained frame', async () => {
  const disposed = [];
  let confirmations = 0;
  const pool = createEditorFramePool({ limit: 3, confirmDirty: () => { confirmations += 1; return true; },
    dispose: (entry) => { disposed.push(entry.key); } });
  await pool.acquire('clean', 1);
  await pool.acquire('dirty', 2, true);
  await pool.acquire('clean2', 3);
  await pool.clearClean();
  assert.deepEqual(pool.entries().map((entry) => entry.key), ['dirty']);
  assert.deepEqual(disposed, ['clean', 'clean2']);
  assert.equal(confirmations, 0);
});
