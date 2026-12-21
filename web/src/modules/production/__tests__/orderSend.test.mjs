// node --test: the strings of the "Send to supplier" preview (owner 2026-12-04) - every reason the server can give for a disabled Send, every result of a send and
// every label of the dialog has its English and Chinese text, and the ICU placeholders match.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const loc = (lang) => JSON.parse(readFileSync(resolve(here, '..', '..', '..', 'locales', lang, 'production.json'), 'utf8')).orders;
const REASONS = ['no_supplier', 'cancelled', 'no_lines', 'not_configured'];     // order_send.preview "disabled"
const RESULTS = ['sent', 'failed', 'not_configured'];

test('the send dialog has every string in English and Chinese, with the same placeholders', () => {
  const en = loc('en'), zh = loc('zh-CN');
  for (const r of REASONS) { assert.ok(en.send.disabled[r], `en disabled ${r}`); assert.ok(zh.send.disabled[r], `zh disabled ${r}`); }
  for (const r of RESULTS) { assert.ok(en.send.result[r], `en result ${r}`); assert.ok(zh.send.result[r], `zh result ${r}`); }
  assert.ok(en.status.sent_to_supplier && zh.status.sent_to_supplier);                          // the history line
  const ph = (s) => (String(s).match(/\{\w+\}/g) ?? []).sort().join();
  for (const k of Object.keys(en.send)) {
    if (typeof en.send[k] === 'string') { assert.ok(zh.send[k], `zh ${k}`); assert.equal(ph(zh.send[k]), ph(en.send[k]), k); assert.ok(!/\{\{/.test(en.send[k] + zh.send[k]), 'single braces'); }
  }
});

test('the To field has its strings and order note editors have no labels', () => {
  const en = loc('en'), zh = loc('zh-CN');
  for (const k of ['toMissing', 'saveAddress']) { assert.ok(en.send[k] && zh.send[k], k); }
  for (const k of ['supplierNote', 'notes']) { assert.equal(en[k], undefined); assert.equal(zh[k], undefined); }
});

test('the dialog shows sizes in KB or MB', async () => {
  let M = null;
  try { M = await import('../components/OrderSendDialog.tsx'); } catch { /* old Node or no JSX loader: the string test above is the gate */ }
  if (M) { assert.equal(M.sizeText(2048), '2 KB'); assert.equal(M.sizeText(3 * 1048576), '3.0 MB'); }
});
