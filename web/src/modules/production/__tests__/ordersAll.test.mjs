import test from 'node:test';
import assert from 'node:assert/strict';
const O = await import('../ordersAll.ts');

const r = (number, extra = {}) => ({ id: number, number, die: 'Thrust Stand', config: 'Stand rev1', project: null, supplier: 'Generic Machining',
  status: 'ordered', created_at: '2026-12-10T00:00:00Z', lines: 2, pieces: 10, ...extra });

test('filters by state, supplier, production, year and number; newest first by default', () => {
  const rows = [r('PO-2026-001'), r('PO-2026-002', { status: 'draft', created_at: '2026-12-15T00:00:00Z' }),
    r('PO-2025-009', { config: 'U100 voltage meter', supplier: 'Other', created_at: '2025-03-01T00:00:00Z' })];
  assert.deepEqual(O.filterOrders(rows, O.EMPTY_FILTER).map((x) => x.number), ['PO-2026-002', 'PO-2026-001', 'PO-2025-009']);
  assert.deepEqual(O.filterOrders(rows, { ...O.EMPTY_FILTER, status: 'ordered', year: '2026' }).map((x) => x.number), ['PO-2026-001']);
  assert.deepEqual(O.filterOrders(rows, { ...O.EMPTY_FILTER, production: 'Thrust Stand / U100 voltage meter' }).map((x) => x.number), ['PO-2025-009']);
  assert.deepEqual(O.filterOrders(rows, { ...O.EMPTY_FILTER, q: '-002' }).map((x) => x.number), ['PO-2026-002']);
  assert.deepEqual(O.choices(rows).year, ['2026', '2025']);
});

test('money: per currency, never summed across; no money column when no row carries totals', () => {
  const rows = [r('A', { totals: { EUR: 10.1, USD: 5 } }), r('B', { totals: { EUR: 0.2 } }), r('C')];
  assert.deepEqual(O.totalsByCurrency(rows), [{ currency: 'EUR', amount: 10.3 }, { currency: 'USD', amount: 5 }]);
  assert.equal(O.showsMoney(rows), true);
  assert.equal(O.showsMoney([r('C')]), false);
});
