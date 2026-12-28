import test from 'node:test';
import assert from 'node:assert/strict';
import { holdUnsaved, mayLeave } from '../unsavedPage.ts';

function withWindow(run) {
  const previous = globalThis.window;
  const listeners = new Set();
  globalThis.window = {
    addEventListener(type, listener) { if (type === 'beforeunload') listeners.add(listener); },
    removeEventListener(type, listener) { if (type === 'beforeunload') listeners.delete(listener); },
  };
  try { run(listeners); }
  finally {
    mayLeave(() => true);
    if (previous === undefined) delete globalThis.window;
    else globalThis.window = previous;
  }
}

test('equal-text holders retain the unload guard when either holder releases', () => withWindow((listeners) => {
  const first = holdUnsaved('Synthetic question');
  const second = holdUnsaved('Synthetic question');
  assert.equal(listeners.size, 1);
  first();
  assert.equal(listeners.size, 1);
  assert.equal(mayLeave((message) => { assert.equal(message, 'Synthetic question'); return false; }), false);
  second();
  assert.equal(listeners.size, 0);

  const third = holdUnsaved('Synthetic question');
  const fourth = holdUnsaved('Synthetic question');
  fourth();
  assert.equal(listeners.size, 1);
  assert.equal(mayLeave((message) => { assert.equal(message, 'Synthetic question'); return false; }), false);
  third();
  assert.equal(listeners.size, 0);
}));

test('latest question wins; rejection retains claims and acceptance clears the questions, not the holders', () => withWindow((listeners) => {
  const old = holdUnsaved('Older synthetic question');
  const recent = holdUnsaved('Newer synthetic question');
  assert.equal(mayLeave((message) => { assert.equal(message, 'Newer synthetic question'); return false; }), false);
  assert.equal(listeners.size, 1);
  recent();
  assert.equal(mayLeave((message) => { assert.equal(message, 'Older synthetic question'); return false; }), false);
  const replacement = holdUnsaved('Replacement synthetic question');
  assert.equal(mayLeave((message) => { assert.equal(message, 'Replacement synthetic question'); return true; }), true);
  assert.equal(listeners.size, 1);                              // the browser's own question stays until the pages take their claims back
  assert.equal(mayLeave(() => { throw new Error('No question should remain'); }), true);
  const newClaim = holdUnsaved('After leave');
  old(); replacement();
  assert.equal(listeners.size, 1);
  assert.equal(mayLeave((message) => { assert.equal(message, 'After leave'); return false; }), false);
  newClaim();
  assert.equal(listeners.size, 0);
}));
