// node --test: the production page header (owner 2026-11-30): the lifecycle switch is behind a "..." menu with a confirmation, not beside the status chip,
// and the Orders tab returns to the list of orders.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const read = (p) => readFileSync(new URL(p, import.meta.url), 'utf8');
const page = read('../components/ProductionPage.tsx');

test('the production header has the menu, not the three-way switch', () => {
  assert.match(page, /<DisplayStateMenu\b/);
  assert.doesNotMatch(page, /<DisplayStateControl\b/);
});

test('the menu asks before it changes the state and says what the state does', () => {
  const c = read('../../../components/common/DisplayStateControl.tsx');
  assert.match(c, /export const DisplayStateMenu/);
  assert.match(c, /display-state-confirm-do/);
  const en = JSON.parse(read('../../../locales/en/common.json')).displayState;
  for (const s of ['active', 'parked', 'archived']) {
    assert.ok(en.confirmTitle[s] && en.confirmText[s] && en.confirmDo[s], s);
  }
  assert.match(en.confirmText.parked, /Nothing is changed or deleted/);
});

test('the Orders tab, clicked again or entered from another tab, shows the list; opening a created order still lands on it', () => {
  assert.match(page, /onReselect=\{\(v\) => \{ if \(v === 'orders'\) setOrderSel\(null\); \}\}/);
  assert.match(page, /const openTab = \(v: TabId\) => \{ if \(v !== 'orders' && ordersDirty\.current && !window\.confirm\(t\('orders\.unsavedLeave'\)\)\) return; if \(v === 'orders'\) setOrderSel\(null\); setTab\(v\); \};/);
  assert.match(page, /<SubTabs value=\{tab\} onChange=\{openTab\}/); assert.match(page, /<FactoryTabs [^\n]*onChange=\{\(v\) => openTab\(v as TabId\)\}/);
  assert.match(page, /onOpenOrder=\{\(id\) => \{ setOrderSel\(id\); setTab\('orders'\); \}\}/);          // not through the tab handler
  const sub = read('../../../components/common/SubTabs.tsx');
  assert.match(sub, /onReselect/);
  const orders = read('../components/OrdersPanel.tsx');
  assert.match(orders, /testId="orders-all"/);
});
