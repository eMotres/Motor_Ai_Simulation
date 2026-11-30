import test from 'node:test';
import assert from 'node:assert/strict';
import { partsInCategory, toggleCategory } from '../categoryPick.ts';

const info = (effective, extra = {}) => ({ effective, category: effective, proposed: effective, reason: null, source: 'manual', coating_proposed: null, ...extra });
const data = { categories: [], parts: { a: info('cnc'), b: info('cnc'), c: info('magnet'), d: info('cnc', { assembly: true }), e: info('other') } };
const ids = ['a', 'b', 'c', 'd', 'e'];

test('a category chip gives the orderable parts of that category and never an assembly', () => {
  assert.deepEqual(partsInCategory(data, ids, 'cnc'), ['a', 'b']);
  assert.deepEqual(partsInCategory(data, ids, 'magnet'), ['c']);
  assert.deepEqual(partsInCategory(data, ids, 'coil'), []);
});

test('a click ticks, the next click unticks, categories add up and hand ticks stay', () => {
  const one = toggleCategory(new Set(), data, ids, 'cnc');
  assert.deepEqual([...one].sort(), ['a', 'b']);
  const two = toggleCategory(one, data, ids, 'magnet');
  assert.deepEqual([...two].sort(), ['a', 'b', 'c']);
  assert.deepEqual([...toggleCategory(two, data, ids, 'cnc')].sort(), ['c']);                  // only cnc is unticked
  const hand = new Set(['e']);
  assert.deepEqual([...toggleCategory(hand, data, ids, 'cnc')].sort(), ['a', 'b', 'e']);
  assert.deepEqual([...toggleCategory(new Set(['a']), data, ids, 'cnc')].sort(), ['a', 'b']);   // partly ticked: ticks the rest
  assert.deepEqual([...toggleCategory(new Set(), data, ids, 'coil')], []);                      // an empty category does nothing
});

test('a part without category data is "other"', () => {
  assert.deepEqual(partsInCategory(null, ['x'], 'other'), ['x']);
});
