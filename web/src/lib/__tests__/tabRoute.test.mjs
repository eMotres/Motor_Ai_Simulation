// node --test - /?tab=<page> opens that calculation page, whatever page was open last.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

let R = null;
try { R = await import('../tabRoute.ts'); } catch { /* old Node */ }
const t = R ? test : test.skip;

t('the two new pages and the others', () => {
  assert.equal(R.tabRoute('/', '?tab=flow'), 'flow');
  assert.equal(R.tabRoute('/', '?tab=static3d&x=1'), 'static3d');
  assert.equal(R.tabRoute('/', '?tab=Comparepoints'), 'comparePoints');
  assert.equal(R.tabRoute('/', '?tab=cad_editor'), 'admin');
  assert.equal(R.tabRoute('/', '?tab=CAD_EDITOR'), 'admin');
});
t('pages with a reader of their own, other addresses and nonsense are left alone', () => {
  for (const s of ['?tab=admin&section=users', '?tab=schemas', '?tab=gears', '?tab=flight', '?tab=configure&design=d-1', '?tab=mechanical&strength=hull/str-0123456789ab', '?tab=production', '?tab=nowhere', '?tab=', '', '?a=flow', `?tab=flow&x=${'a'.repeat(300)}`])
    assert.equal(R.tabRoute('/', s), null, s);
  assert.equal(R.tabRoute('/projects/hull/overview', '?tab=flow'), null);
});
t('the address is used up, the rest of it stays', () => {
  assert.equal(R.withoutTab('?tab=flow'), '/');
  assert.equal(R.withoutTab('?tab=flow&a=1'), '/?a=1');
});
t('every linked page exists in App, and every page of App is linked or has a reader of its own', () => {
  const app = readFileSync(new URL('../../App.tsx', import.meta.url), 'utf8');
  const ids = [...app.matchAll(/^ {4}\{ id: '([A-Za-z0-9]+)', label:/gm)].map((m) => m[1]);
  for (const id of R.LINKED_TABS) assert.ok(ids.includes(id), id);
  const own = ['schemas', 'gears', 'flight', 'compare', 'model3d', 'production', 'development', 'designer', 'admin'];
  assert.deepEqual(ids.filter((id) => !R.LINKED_TABS.includes(id) && !own.includes(id)), []);
});
