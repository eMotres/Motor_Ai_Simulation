// node --test: the line peak a reader is shown, 3-D corrected exactly once (owner 2026-12-15; lib/linePeak3d.ts, server voltage_3d.py).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { shownLinePeak, stored2d } from '../linePeak3d.ts';
import { rowValues } from '../catalogByDie.ts';

test('the served value wins, with its basis', () => {
  assert.deepEqual(shownLinePeak({ v_ll_peak: { v: 92, basis: '3d' }, result: { v_ll_peak_v: 100 } }), { v: 92, basis: '3d' });
  assert.deepEqual(shownLinePeak({ v_ll_peak: { v: 100, basis: '2d' } }), { v: 100, basis: '2d' });
});

test('without the served value: a stamped result is 3-D as stored, an unstamped one 2-D', () => {
  assert.deepEqual(shownLinePeak({ result: { v_ll_peak_v: 90, end3d_k: 0.9 } }), { v: 90, basis: '3d' });
  assert.deepEqual(shownLinePeak({ result: { v_ll_peak_v: 100 } }), { v: 100, basis: '2d' });
  assert.deepEqual(shownLinePeak({ result: { v_ll_peak_v: 100, end3d_k: 3 } }), { v: 100, basis: '2d' });   // outside the band
  assert.deepEqual(shownLinePeak({}), { v: null, basis: null });
});

test('stored2d splits a stamped value into its 2-D value and the factor in it', () => {
  const s = stored2d(90, { end3d_k: 0.9 });
  assert.ok(Math.abs(s.v2d - 100) < 1e-9 && s.k === 0.9);
  assert.deepEqual(stored2d(100, {}), { v2d: 100, k: null });
  assert.deepEqual(stored2d(undefined, { end3d_k: 0.9 }), { v2d: null, k: 0.9 });
});

test('the catalog row shows the served peak and its basis when no battery is set', () => {
  const c = { name: 'C', configs: [] };
  const d = { name: 'plain', result: { v_ll_peak_v: 100 }, v_ll_peak: { v: 92, basis: '3d', k: 0.92 } };
  assert.deepEqual(rowValues(c, d).voltage, { kind: 'vll_peak', v: 92, basis: '3d' });
  assert.deepEqual(rowValues(c, { name: 'old', result: { v_ll_peak_v: 100 } }).voltage, { kind: 'vll_peak', v: 100, basis: '2d' });
});
