// node --test: the default of every "when it happened" date field is the user's local day (lib/today.ts).
import test from 'node:test';
import assert from 'node:assert/strict';
import { todayLocal } from '../today.ts';

test('the local calendar day, zero padded', () => {
  assert.equal(todayLocal(new Date(2026, 0, 5, 3, 0, 0)), '2026-01-05');
  assert.equal(todayLocal(new Date(2026, 10, 30, 23, 59, 59)), '2026-11-30');
  assert.equal(todayLocal(new Date(2026, 11, 31, 0, 0, 1)), '2026-12-31');
});

test('it is the local day, not the UTC day', () => {
  const d = new Date(2026, 5, 15, 1, 30, 0);                              // 01:30 local on the 15th: in UTC+8 the UTC day is still the 14th
  assert.equal(todayLocal(d), '2026-06-15');
  assert.match(todayLocal(), /^\d{4}-\d{2}-\d{2}$/);
});
