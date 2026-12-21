import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
const C = await import('../confirmations.ts');

test('one status at a glance: green only when everybody agreed, red on any disagreement', () => {
  assert.equal(C.tone({ required: 3, seen: 3, agreed: 3, disagreed: 0, no_answer: 0 }), 'green');
  assert.equal(C.tone({ required: 3, seen: 1, agreed: 1, disagreed: 1, no_answer: 1 }), 'red');
  assert.equal(C.tone({ required: 3, seen: 2, agreed: 2, disagreed: 0, no_answer: 1 }), 'amber');
  assert.equal(C.tone({ required: 0, seen: 0, agreed: 0, disagreed: 0, no_answer: 0 }), 'none');
});

test('open items first; agreed last', () => {
  const it = (id, state) => ({ id, kind: 'change', rev: '1.1', state });
  assert.deepEqual(C.openFirst([it('a', 'agreed'), it('b', 'seen'), it('c', 'disagreed'), it('d', 'pending')]).map((x) => x.id), ['c', 'd', 'b', 'a']);
  assert.equal(C.openCount([it('a', 'agreed'), it('b', 'seen')]), 1);
});

test('the panel never answers a file it did not open, and shows a disagreement that became agreed', () => {
  const panel = readFileSync(new URL('../components/ToConfirmPanel.tsx', import.meta.url), 'utf8');
  assert.match(panel, /disabled=\{busy \|\| \(it\.kind === 'file' && it\.state === 'pending'\)\}/);
  assert.match(panel, /it\.was/);
});

test('admin: switch-on only after a dry run; the list badge only when the server sends counts', () => {
  const adm = readFileSync(new URL('../../../components/admin/sections/ConfirmSettings.tsx', import.meta.url), 'utf8');
  assert.match(adm, /disabled=\{busy \|\| dry === null\}[^>]*data-testid="confirm-on"/);
  const list = readFileSync(new URL('../components/ProductionListPage.tsx', import.meta.url), 'utf8');
  assert.match(list, /if \(!p\.confirm \|\| !p\.confirm\.required\) return null;/);
});
