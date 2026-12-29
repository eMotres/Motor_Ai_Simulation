import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createBusyMark } from '../editorLifecycle.ts';

test('a job of a model that was left does not hold up the next one', () => {
  const busy = createBusyMark();
  const left = busy.take(1);
  assert.equal(busy.heldBy(1), true);
  assert.equal(busy.heldBy(2), false);
  const next = busy.take(2);
  assert.equal(busy.free(left), false);
  assert.equal(busy.heldBy(2), true);
  assert.equal(busy.free(next), true);
  assert.equal(busy.heldBy(2), false);
});
