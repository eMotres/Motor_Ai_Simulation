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
