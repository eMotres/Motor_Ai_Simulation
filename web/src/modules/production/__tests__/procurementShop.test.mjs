import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
const S = await import('../shopOrders.ts');
const here = { die: 'd', config: 'a' };
const order = { status: 'ordered', ordered_on: '2026-06-10', received_on: null, qty: 5 };

test('a shop order in words; number and shop only when the server gave them', () => {
  const t = (k, d) => ({ 'shopOrders.status.ordered': 'Ordered', 'shopOrders.status.received': 'Received', 'shopOrders.qty': 'Qty' })[k] ?? d;
  assert.equal(S.shopOrderText(t, { ...order, number: 'PO-1', shop: 'Shop' }), 'PO-1 · Shop · Ordered · Qty 5 · 2026-06-10');
  assert.equal(S.shopOrderText(t, { ...order, status: 'received', received_on: '2026-06-20' }), 'Received · Qty 5 · 2026-06-20');
});

test('the pieces allocated to this production follow the part of the line, the others stay', () => {
  const l = { ...S.emptyLine(), qty: 5, allocations: [{ ...here, part_id: '', qty: 3 }, { die: 'd', config: 'b', part_id: 'x', qty: 2 }] };
  assert.deepEqual(S.withPart(l, 'pt', here), { part_id: 'pt', allocations: [{ ...here, part_id: 'pt', qty: 3 }, { die: 'd', config: 'b', part_id: 'x', qty: 2 }] });
  assert.deepEqual(S.withPart(S.emptyLine(), 'pt', here), { part_id: 'pt' });
});

test('every procurement state has a text in both languages', () => {
  const types = readFileSync(new URL('../types.ts', import.meta.url), 'utf8');
  const states = [...types.match(/export type ProcurementStatus =([^;]*);/)[1].matchAll(/'(\w+)'/g)].map((m) => m[1]);
  assert.ok(states.includes('partly_ordered'));
  for (const lng of ['en', 'zh-CN']) {
    const p = JSON.parse(readFileSync(new URL(`../../../locales/${lng}/production.json`, import.meta.url), 'utf8')).procurement;
    for (const s of states) assert.ok(p.status[s] && p.statusValue[s], `${lng} ${s}`);
  }
});
