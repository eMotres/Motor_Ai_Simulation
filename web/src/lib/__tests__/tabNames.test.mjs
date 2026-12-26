// node --test - every tab of the app bar has its name in English and Chinese, in the bar itself (common:tabs)
// and in the activity table of the Admin page (admin:activity.tabs).  A new tab without a name fails here.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const read = (p) => readFileSync(new URL(`../../${p}`, import.meta.url), 'utf8');
const app = read('App.tsx');
const ids = [...app.matchAll(/^ {4}\{ id: '(\w+)', label: '/gm)].map((m) => m[1]);

test('the registry of App.tsx is read', () => {
  assert.ok(ids.length >= 20, `only ${ids.length} tabs found`);
  for (const id of ['motors', 'flight', 'admin']) assert.ok(ids.includes(id), id);
});

for (const lng of ['en', 'zh-CN']) {
  const common = JSON.parse(read(`locales/${lng}/common.json`)).tabs;
  const activity = JSON.parse(read(`locales/${lng}/admin.json`)).activity.tabs;
  test(`every tab has a name in ${lng}`, () => {
    assert.deepEqual(ids.filter((id) => !common[id]), [], 'common.json tabs');
    assert.deepEqual(ids.filter((id) => !activity[id]), [], 'admin.json activity.tabs');
  });
}
