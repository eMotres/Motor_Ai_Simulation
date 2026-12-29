// The opened part stands to the right of the parts list (owner 2026-12-29).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { bomBeside, BESIDE_FROM, MONEY_FROM } from '../bomBeside.ts';

const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');

test('beside the list from 1100 px on, below it in a narrow window and under the assembly graph', () => {
  assert.equal(bomBeside(BESIDE_FROM, true).beside, true);
  assert.equal(bomBeside(BESIDE_FROM - 1, true).beside, false);
  assert.equal(bomBeside(2000, false).beside, false);
});

test('the list keeps number, name, quantities and status, and the prices where there is room', () => {
  const kept = (w, cost) => { const h = bomBeside(w, true).hidden(cost); return Array.from({ length: cost ? 15 : 11 }, (_, i) => i + 1).filter((n) => !h.includes(n)); };
  assert.deepEqual(kept(MONEY_FROM, true), [1, 2, 4, 5, 6, 10, 11]);
  assert.deepEqual(kept(MONEY_FROM - 1, true), [1, 2, 4, 5, 6]);
  assert.deepEqual(kept(MONEY_FROM, false), [1, 2, 4, 5, 6]);
  assert.ok(bomBeside(BESIDE_FROM, true).listWidth < BESIDE_FROM / 2);
  assert.ok(bomBeside(MONEY_FROM, true).listWidth < MONEY_FROM / 2);
});

test('the numbers of the hidden columns still name the columns of the table', () => {
  const bom = src('../components/BomTable.tsx');
  const head = bom.slice(bom.indexOf('<TableHead>'), bom.indexOf('</TableHead>'));
  const at = ["cats ? 62 : 40", "col.title", "parts.kind'", "parts.qty'", "col.orderQty", 'colStatus', 'colOrdered', 'colDue', 'colReceived', 'bom.unitPrice', 'bom.lineTotal', 'bom.currency', 'bom.note', 'bom.material', 'categories.coating'].map((k) => head.indexOf(k));
  assert.ok(at.every((x, i) => x > 0 && (i === 0 || x > at[i - 1])), String(at));
  assert.equal((head.match(/<TableCell/g) ?? []).length, 15);
});
