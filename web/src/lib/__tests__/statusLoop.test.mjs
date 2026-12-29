import test from 'node:test';
import assert from 'node:assert/strict';
import { statusDue } from '../statusLoop.ts';

const due = (since, more = {}) => statusDue({ hidden: false, focused: true, since, base: 3000, slow: 15000, ...more });

test('a window in front asks at every step, one beside it at every fifth, a hidden one never', () => {
  assert.equal(due(3000), true);
  assert.equal(due(2990), true);
  assert.equal(due(200), false);                          // focus and visibility arrive together: one question
  assert.equal(due(3000, { focused: false }), false);
  assert.equal(due(12000, { focused: false }), false);
  assert.equal(due(15000, { focused: false }), true);
  assert.equal(due(60000, { hidden: true }), false);
});
