import test from 'node:test';
import assert from 'node:assert/strict';
import { createEditorFramePool } from '../editorFramePool.ts';

test('verified undo clears a retained frame dirty flag', async () => {
  const pool = createEditorFramePool({ limit: 2 });
  await pool.acquire('version', 'frame');
  pool.markDirty('version');
  assert.equal(pool.get('version').dirty, true);
  pool.setDirty('version', false);
  assert.equal(pool.get('version').dirty, false);
  assert.deepEqual(pool.dropKept(''), ['version']);
});
