// node --test — the Discussion strings use the project's interpolation syntax ({name}, single braces) and the same placeholders in EN and ZH.
// A string with {{name}} is shown literally by this project's i18n setup (found on the real page 2026-12-03).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const load = (lang, file) => JSON.parse(readFileSync(new URL(`../../../locales/${lang}/${file}.json`, import.meta.url), 'utf8'));
const placeholders = (s) => [...String(s).matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();
const walk = (o, path = '') => Object.entries(o).flatMap(([k, v]) => (v && typeof v === 'object' ? walk(v, `${path}${k}.`) : [[`${path}${k}`, String(v)]]));

test('no production or common string uses double braces', () => {
  for (const file of ['production', 'common']) for (const lang of ['en', 'zh-CN']) {
    const bad = walk(load(lang, file)).filter(([, v]) => v.includes('{{'));
    assert.deepEqual(bad, [], `${lang}/${file}`);
  }
});

test('the Discussion counter strings carry their numbers and the ZH mirror the same placeholders', () => {
  const en = Object.fromEntries(walk(load('en', 'production').discussion)), zh = Object.fromEntries(walk(load('zh-CN', 'production').discussion));
  assert.deepEqual(placeholders(en.openOf), ['open', 'total']);
  assert.deepEqual(placeholders(en.openShort), ['count']);
  assert.deepEqual(placeholders(en.revision), ['rev']);
  for (const k of Object.keys(en)) assert.deepEqual(placeholders(zh[k] ?? ''), placeholders(en[k]), `discussion.${k}`);
  // what the page prints, with the project's replacement rule
  const fill = (s, vars) => s.replace(/\{(\w+)\}/g, (_, n) => String(vars[n]));
  assert.equal(fill(en.openOf, { open: 2, total: 6 }), 'Open 2 of 6');
  assert.equal(fill(en.openShort, { count: 3 }), '3 open');
  assert.ok(!/[{}]/.test(fill(zh.openOf, { open: 2, total: 6 })));
});
