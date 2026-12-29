import test from 'node:test';
import assert from 'node:assert/strict';
import { otherEditorWindows, watchEditorWindows } from '../editorWindows.ts';

/** One browser: its locks and its channel, shared by the windows of the test. */
function browser() {
  const held = new Set(); const channels = new Set();
  return {
    locks: {
      request: async (name, _options, job) => { const lock = { name }; held.add(lock); try { return await job(lock); } finally { held.delete(lock); } },
      query: async () => ({ held: [...held] }),
    },
    channel: () => { const one = { onmessage: null, postMessage: (data) => { for (const other of channels) if (other !== one) other.onmessage?.({ data }); }, close: () => channels.delete(one) }; channels.add(one); return one; },
  };
}
const settle = () => new Promise((resolve) => setTimeout(resolve, 5));

test('a window hears of the editor of another window and of its end, never of its own', async () => {
  const b = browser(); const seen = { one: [], two: [] };
  const one = watchEditorWindows((n) => seen.one.push(n), { ...b, id: 'one' });
  const two = watchEditorWindows((n) => seen.two.push(n), { ...b, id: 'two' });
  one.running(true); one.running(true); await settle();
  assert.equal(seen.one.at(-1), 0);
  assert.equal(seen.two.at(-1), 1);
  two.running(true); await settle();
  assert.equal(seen.one.at(-1), 1);
  two.stop(); await settle(); await one.look();
  assert.equal(seen.one.at(-1), 0);
  one.stop();
});

test('without locks a window counts itself alone and nothing breaks', async () => {
  assert.equal(await otherEditorWindows('one', undefined), 0);
  assert.equal(await otherEditorWindows('one', { query: async () => { throw new Error('refused'); } }), 0);
  assert.equal(await otherEditorWindows('one', { query: async () => ({ held: [{ name: 'something else' }] }) }), 0);
});
