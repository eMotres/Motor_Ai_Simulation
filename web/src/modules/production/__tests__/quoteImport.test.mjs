import { test } from 'node:test';
import assert from 'node:assert/strict';
import { picked, startTicked } from '../quoteImport.ts';

const v = (p) => ({ breaks: [{ qty: 10, unit_price: p }], currency: 'CNY', lead_time_days: null, moq: null, tooling_nre: null, valid_until: null, note: '' });
const imp = { lines: [
  { part_id: 'a', values: v(1), flags: [], source_text: '' },
  { part_id: 'b', values: v(2), flags: ['review'], source_text: '' },
  { part_id: 'c', values: null, flags: ['unreadable'], source_text: '' },
] };

test('only clean, readable lines start ticked', () => {
  assert.deepEqual([...startTicked(imp)], ['a']);
  assert.deepEqual([...startTicked(null)], []);
});

test('his edit wins over the read value; unticked and unreadable lines are never sent', () => {
  const out = picked(imp, new Set(['a', 'b', 'c']), { b: v(9) });
  assert.deepEqual(Object.keys(out), ['a', 'b']);
  assert.equal(out.b.breaks[0].unit_price, 9);
  assert.deepEqual(picked(imp, new Set(), {}), {});
});
