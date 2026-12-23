import test from 'node:test';
import assert from 'node:assert/strict';
import { applyRescaled, withoutHeld } from '../costRescale.ts';

const line = (part_id, oldPrice, newPrice) => ({ part_id, qty: { old: 1, new: 2 }, piece_price: oldPrice, currency: 'CNY', old: { unit_price: oldPrice }, new: { unit_price: newPrice } });

test('a row still holding the old line price takes the rescaled one; others stay', () => {
  const rows = [{ part_id: 'a', unit_price: 5, currency: 'CNY' }, { part_id: 'b', unit_price: 7, currency: 'CNY' }];
  assert.deepEqual(applyRescaled(rows, [line('a', 5, 10)]), [{ part_id: 'a', unit_price: 10, currency: 'CNY' }, rows[1]]);
});

test('a price typed in the same save wins over the rescale', () => {
  const rows = [{ part_id: 'a', unit_price: 12, currency: 'CNY' }];
  assert.deepEqual(applyRescaled(rows, [line('a', 5, 10)]), rows);
});

test('no rescale, an empty answer or a row without a price changes nothing', () => {
  const rows = [{ part_id: 'a', unit_price: null, currency: 'CNY' }];
  assert.deepEqual(applyRescaled(rows, undefined), rows);
  assert.deepEqual(applyRescaled(rows, []), rows);
  assert.deepEqual(applyRescaled(rows, [line('a', 5, 10)]), rows);
});

test('float noise in the old price still matches', () => {
  assert.equal(applyRescaled([{ part_id: 'a', unit_price: 0.1 + 0.2 }], [line('a', 0.3, 0.6)])[0].unit_price, 0.6);
});

test('a price a placed order holds is not sent back; the note is', () => {
  const rows = [{ part_id: 'a', unit_price: 5, currency: 'CNY', note: 'x', order_lock: { id: 'o', number: 'PO-1', status: 'ordered' } }, { part_id: 'b', unit_price: 7, currency: 'CNY', note: null }, { part_id: 'c', unit_price: 1, currency: 'EUR', note: null }];
  assert.deepEqual(withoutHeld(rows, ['c']), [{ part_id: 'a', note: 'x' }, rows[1], { part_id: 'c', note: null }]);
});
