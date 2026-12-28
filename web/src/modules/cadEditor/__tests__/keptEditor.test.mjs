// The page the editor keeps in the browser must not refuse the chat for ever (found 2026-12-28).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { renewKeptEditor } from '../keptEditor.ts';

const E = '/cad-editor/0.75.0/', AT = `https://a.test${E}index.html`;
const browser = (rows) => {
  const all = new Map(Object.entries(rows));
  return { all, keys: async () => [...all.keys()], open: async (name) => ({
    keys: async () => [...all.get(name).keys()].map((url) => ({ url })), match: async (q) => all.get(name).get(q.url)?.clone(),
    put: async (q, r) => { all.get(name).set(q.url, r); } }) };
};
const page = (text, headers = {}) => new Response(text, { headers });
const NAME = `solidcraft-app ${E} 0.75.0-x`;

test('a kept page with the old refusal becomes the page of the server', async () => {
  const b = browser({ [NAME]: new Map([[AT, page('one', { 'x-frame-options': 'SAMEORIGIN' })]]) });
  assert.equal(await renewKeptEditor(E, b, async () => page('one', { 'content-security-policy': "frame-ancestors 'self'" })), 1);
  assert.equal(b.all.get(NAME).get(AT).headers.get('x-frame-options'), null);
  assert.equal(await renewKeptEditor(E, b, () => assert.fail('nothing left to ask for')), 0);
});

test('another build, another program and a dead network leave everything as it is', async () => {
  const old = () => new Map([[AT, page('one', { 'x-frame-options': 'SAMEORIGIN' })]]);
  assert.equal(await renewKeptEditor(E, browser({ [NAME]: old() }), async () => page('two')), 0);
  assert.equal(await renewKeptEditor(E, browser({ other: old() }), () => assert.fail('not ours')), 0);
  assert.equal(await renewKeptEditor(E, browser({ [NAME]: old() }), async () => { throw new Error('offline'); }), 0);
  assert.equal(await renewKeptEditor(E, undefined, () => assert.fail('no store')), 0);
});

test('the editor renews it before it gives the frame its address', () => {
  const part = readFileSync(new URL('../SolidCraftEditor.tsx', import.meta.url), 'utf8');
  assert.ok(part.indexOf('await renewKeptEditor(EDITOR)') > 0 && part.indexOf('await renewKeptEditor(EDITOR)') < part.indexOf('setFrameSrc(address.href)'));
});
