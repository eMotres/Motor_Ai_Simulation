import { test } from 'node:test';
import assert from 'node:assert/strict';
import { incomplete, totalText } from '../orderTotals.ts';

test('one amount per currency, largest first, nothing for an unpriced order', () => {
  assert.equal(totalText({ USD: 80, CNY: 1234.5 }), '1234.50 CNY · 80.00 USD');
  assert.equal(totalText({ CNY: 12 }), '12.00 CNY');
  assert.equal(totalText({}), '');
  assert.equal(totalText(undefined), '');
  assert.equal(totalText({ CNY: 0 }), '');
});

test('an order with unpriced lines is incomplete', () => {
  assert.equal(incomplete(3, 5), true);
  assert.equal(incomplete(5, 5), false);
  assert.equal(incomplete(undefined, 2), true);
});
