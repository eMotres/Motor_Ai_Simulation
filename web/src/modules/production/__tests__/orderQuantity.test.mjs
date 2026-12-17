import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
const Q = await import('../orderQuantity.ts');

test('a whole number from 0 is an order quantity; anything else is refused', () => {
  assert.equal(Q.parseOrderQuantity('3'), 3);
  assert.equal(Q.parseOrderQuantity(' 0 '), 0);
  for (const bad of ['', '-1', '2.5', '3a', '1e3', '1000001']) assert.equal(Q.parseOrderQuantity(bad), null, bad);
});

test('the page edits it only for editors and calls the order-quantity route', () => {
  const edit = readFileSync(new URL('../components/OrderQuantityEdit.tsx', import.meta.url), 'utf8');
  const page = readFileSync(new URL('../components/ProductionPage.tsx', import.meta.url), 'utf8');
  const api = readFileSync(new URL('../api.ts', import.meta.url), 'utf8');
  assert.match(api, /setOrderQuantity:[^\n]*'PATCH', `\$\{base\(die, config\)\}\/order-quantity`/);
  assert.match(edit, /canEdit &&/);
  assert.match(page, /<OrderQuantityEdit[^>]*canEdit=\{ctx\.canEdit\}/);
});
