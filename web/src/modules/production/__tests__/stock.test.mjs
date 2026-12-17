import test from 'node:test';
import assert from 'node:assert/strict';
const K = await import('../stock.ts');

const it = (code, qty, extra = {}) => ({ key: code.toLowerCase(), code, mpn: '', description: `${code} part`, part_id: '', qty, sources: [{ order_id: 'shp_1', number: 'PO-2026-007', shop: 'DigiKey', status: 'received', qty, currency: 'USD' }], corrections: 0, location: '', ...extra });

test('search by code, MPN, description, location or the source order; hide empty items', () => {
  const items = [it('WM1234-ND', 6), it('M3-NUT', 0, { location: 'Shelf B3' })];
  assert.deepEqual(K.filterStock(items, '', true).map((x) => x.code), ['WM1234-ND']);
  assert.deepEqual(K.filterStock(items, 'shelf', false).map((x) => x.code), ['M3-NUT']);
  assert.deepEqual(K.filterStock(items, 'po-2026-007', false).length, 2);
});
