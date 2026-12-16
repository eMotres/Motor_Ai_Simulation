// The assistant's invoice step: every string the card and the widget use exists in EN and zh-CN, and the wiring keeps its rules.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const here = (p) => new URL(p, import.meta.url);
const loc = (lg) => JSON.parse(readFileSync(here(`../../../locales/${lg}/support.json`), 'utf8'));
const get = (o, path) => path.split('.').reduce((a, k) => (a == null ? a : a[k]), o);
const card = readFileSync(here('../InvoiceAssistCard.tsx'), 'utf8');
const widget = readFileSync(here('../SupportWidget.tsx'), 'utf8');

test('every invoice key used by the card and the widget exists in both languages', () => {
  const keys = new Set([...(card + widget).matchAll(/t\('(invoice\.[A-Za-z_.]+)'/g)].map((m) => m[1]));
  assert.ok(keys.size >= 12);
  for (const lg of ['en', 'zh-CN']) for (const k of keys) assert.equal(typeof get(loc(lg), k), 'string', `${lg}: ${k}`);
  // the dynamic reasons of the card
  for (const lg of ['en', 'zh-CN']) for (const r of ['review', 'ambiguous', 'qty_mismatch', 'no_qty', 'price_jump', 'currency_differs', 'no_match', 'unknown_part']) assert.equal(typeof get(loc(lg), `invoice.reason.${r}`), 'string');
});

test('the paperclip is offered only after the server accepted the price-editor check, and only on the Production tab', () => {
  assert.match(widget, /activeTab === 'production' \? placeProduction : null/);
  assert.match(widget, /productionApi\.invoices\([^)]*\)\.then\(\(\) => \{ if \(live\) setCanInvoice\(true\)/);
  assert.match(widget, /\{canInvoice && \(/);
});

test('the file goes only to the document upload and the assist call; a 403 explains who may', () => {
  assert.match(widget, /uploadDocument\(die, config, file, null, null, undefined, undefined, 'invoice'\)/);
  assert.match(widget, /assistInvoice\(die, config, doc\.id\)/);
  assert.match(widget, /e\.status === 403\) say\(t\('invoice\.noRight'\)\)/);
  assert.doesNotMatch(widget, /askAssistant\([^)]*file/);
});

test('a doubtful line is applied only by the person (confirm one line), and one button undoes the invoice', () => {
  assert.match(card, /confirmInvoice\(die, config, report\.proposal_id, \{ lines: \[\{ line_id: l\.line_id \}\] \}\)/);
  assert.match(card, /undoInvoice\(die, config, report\.proposal_id\)/);
  assert.match(card, /invoice\.paymentNote/);
});
