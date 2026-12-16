import { test } from 'node:test';
import assert from 'node:assert/strict';
import { submitLabel, unpricedTotal, waitingFirst, waitingOf } from '../supplierOrders.ts';

test('a line waits for him without a valid quote or with a price not submitted', () => {
  assert.equal(waitingOf({ unpriced: 1, pending: 2 }), 3);
  assert.equal(waitingOf({ unpriced: 0 }), 0);
  assert.equal(unpricedTotal([{ unpriced: 1, pending: 1 }, { unpriced: 0, pending: 2 }]), 4);
  assert.deepEqual(waitingFirst([{ id: 'a', unpriced: 0, pending: 0, placed_on: '2026-12-16' }, { id: 'b', unpriced: 0, pending: 1, placed_on: '2026-12-01' }]).map((o) => o.id), ['b', 'a']);
  assert.equal(submitLabel({}), 'submit');
  assert.equal(submitLabel({ submitted_at: '2026-12-16T10:00:00Z' }), 'submitAgain');
});

test('unpricedTotal adds the lines without a valid quote', () => {
  assert.equal(unpricedTotal([{ unpriced: 2 }, { unpriced: 0 }, { unpriced: 1 }]), 3);
  assert.equal(unpricedTotal([]), 0);
  assert.equal(unpricedTotal(null), 0);
  assert.equal(unpricedTotal([{ unpriced: -1 }]), 0);
});

test('waitingFirst puts the orders waiting for prices on top, newest first, without changing the list', () => {
  const list = [{ id: 'a', unpriced: 0, placed_on: '2026-12-16' }, { id: 'b', unpriced: 1, placed_on: '2026-12-01' }, { id: 'c', unpriced: 3, placed_on: '2026-12-10' }];
  assert.deepEqual(waitingFirst(list).map((o) => o.id), ['c', 'b', 'a']);
  assert.deepEqual(list.map((o) => o.id), ['a', 'b', 'c']);
});

test('rememberQuotesTab writes the key ProductionPage reads, and never throws without storage', async () => {
  const { productionTabKey, rememberQuotesTab } = await import('../supplierOrders.ts');
  const store = new Map();
  globalThis.window = { localStorage: { setItem: (k, v) => store.set(k, v) } };
  rememberQuotesTab('Die A', 'L1');
  assert.equal(store.get(productionTabKey('Die A', 'L1')), JSON.stringify('quotes'));
  assert.equal(productionTabKey('Die A', 'L1'), 'production.tab.v1:Die A|L1');
  globalThis.window = { localStorage: { setItem: () => { throw new Error('off'); } } };
  assert.doesNotThrow(() => rememberQuotesTab('Die A', 'L1'));
  delete globalThis.window;
});
