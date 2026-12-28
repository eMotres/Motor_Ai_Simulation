import { test } from 'node:test';
import assert from 'node:assert/strict';
import { fmtFor, linScale } from '../fieldScale.ts';

test('the steps of a small scale do not read the same: 0 to 0.08 T has three digits after the point, 0 to 2 T keeps two', () => {
  const f = fmtFor(0.077), s = linScale(0, 0.077, 'T', '', f), t = Array.from({ length: 12 }, (_, k) => s.fmt(s.edge((k * s.bands) / 11)));
  assert.equal(new Set(t).size, 12); assert.equal(f(0.077), '0.0770'); assert.equal(fmtFor(2.03)(1.848), '1.85'); assert.equal(fmtFor(0)(0), '0.00');
});
