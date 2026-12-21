import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
const S = await import('../shopOrders.ts');

test('the draft total is the purchase to the cent', () => {
  const lines = [{ ...S.emptyLine(), code: 'a', qty: 10, unit_price: '0.553' }, { ...S.emptyLine(), code: 'b', qty: 3, unit_price: '1,1' }];
  assert.equal(S.draftTotal(lines, [{ label: 'Shipping', amount: 12.5 }]), 21.33);
});

test('a draft is checked before it is sent', () => {
  assert.deepEqual(S.draftProblems({ shop: '', currency: 'USD', lines: [], fees: [] }), ['shopOrders.err.shop', 'shopOrders.err.lines']);
  assert.deepEqual(S.draftProblems({ shop: 'DigiKey', currency: 'USD', lines: [{ ...S.emptyLine(), qty: 0, unit_price: 'x' }], fees: [] }),
    ['shopOrders.err.lineName', 'shopOrders.err.qty', 'shopOrders.err.money']);
  assert.equal(S.isShopOrderId('shp_x1'), true);
  assert.equal(S.isShopOrderId('ord_x1'), false);
});

test('a shop order has no send, mail or supplier action on the page', () => {
  const dlg = readFileSync(new URL('../components/ShopOrderDialog.tsx', import.meta.url), 'utf8');
  assert.doesNotMatch(dlg, /sendOrder|placeOrder|supplier_note|mail/i);
});

test('allocation: an untouched line goes to its production; an edited one must add up', () => {
  const l = { ...S.emptyLine(), code: 'c', qty: 10, unit_price: 1 };
  assert.equal(S.allocationOk(l), true);
  assert.equal(S.allocationOk({ ...l, allocations: [{ die: 'd', config: 'a', qty: 3 }, { die: 'd', config: 'b', qty: 2 }], to_stock: 5 }), true);
  assert.equal(S.allocationOk({ ...l, allocations: [{ die: 'd', config: 'a', qty: 3 }], to_stock: 5 }), false);
  assert.deepEqual(S.draftProblems({ shop: 'X', currency: 'EUR', lines: [{ ...l, allocations: [], to_stock: 1 }], fees: [] }), ['shopOrders.err.allocation']);
  assert.deepEqual(S.landedByTarget([{ kind: 'production', die: 'd', config: 'a', qty: 4, goods_cents: 400, fee_cents: 40, landed_cents: 440, currency: 'USD' },
    { kind: 'stock', qty: 6, goods_cents: 600, fee_cents: 60, landed_cents: 660, currency: 'USD' }]),
    [{ target: 'd / a', qty: 4, amount: 4.4, currency: 'USD' }, { target: 'stock', qty: 6, amount: 6.6, currency: 'USD' }]);
});

test('the page uses the server rule: half up per line, an entered line total wins', () => {
  assert.equal(S.lineCents({ ...S.emptyLine(), qty: 1, unit_price: 0.125 }), 13);
  assert.equal(S.lineCents({ ...S.emptyLine(), qty: 1, unit_price: '1.005' }), 101);
  assert.equal(S.lineCents({ ...S.emptyLine(), qty: 100, unit_price: 0.02, line_total: '1.75' }), 175);
  const lines = [[7, '0.0123'], [13, '1.2345'], [3, '0.3335']].map(([qty, unit_price]) => ({ ...S.emptyLine(), code: 'x', qty, unit_price }));
  assert.equal(S.draftTotal(lines, [{ label: 'Shipping', amount: '4.99' }]), 22.13);
});
