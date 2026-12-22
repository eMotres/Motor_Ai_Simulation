// The order's own prices, files and history stand directly under its table; the part card (with the drawings) and the sheet nesting come after them.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const source = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), '../components/OrdersPanel.tsx'), 'utf8');
const at = (id) => { const i = source.indexOf(`data-testid="${id}"`); assert.ok(i > 0, id); return i; };

test('Save prices, attachments, quotations and history come before the part card', () => {
  const order = [at('order-prices'), at('order-attach'), source.indexOf('<OrderQuotations '), at('order-history'), at('order-part-card'), at('order-extra-card'), at('order-nesting')];
  assert.deepEqual(order, [...order].sort((a, b) => a - b));
});

test('a changed price of a placed order says what is still missing', () => {
  assert.match(source, /helperText=\{priceReason\.trim\(\)\.length < 3 \? t\('orders\.priceReasonHint'\)/);
});
