// node --test: a result the server did not store is announced from the X-Not-Recorded header (lib/apiAuth.ts) and shown by NotRecordedNotice.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const read = (p) => readFileSync(new URL(p, import.meta.url), 'utf8');

test('the fetch wrapper turns the header into one event, from API answers only', () => {
  const s = read('../apiAuth.ts');
  assert.match(s, /res\.headers\.get\('x-not-recorded'\)/);
  assert.match(s, /isApiUrl\(String\(res\.url \|\| url\)\)\) \{\s*window\.dispatchEvent\(new CustomEvent\('result-not-recorded'/);
});

test('the notice says what to do and who holds the motor, in both languages', () => {
  for (const [lang, take, held] of [['en', /take the motor first/i, /held by \{holder\}/], ['zh-CN', /领用/, /\{holder\}/]]) {
    const d = JSON.parse(read(`../../locales/${lang}/common.json`)).notRecorded;
    assert.match(d.take_required, take);
    assert.match(d.held_by, held);
  }
  assert.match(read('../../components/common/NotRecordedNotice.tsx'), /result-not-recorded/);
  assert.match(read('../../App.tsx'), /<NotRecordedNotice \/>/);
});
