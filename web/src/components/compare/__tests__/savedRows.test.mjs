// node --test - an error answer of the row store is not an empty library (components/compare/savedRows.ts, ComparePanel.tsx).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { savedRowsOf } from '../savedRows.ts';

const answer = (status, body) => ({ ok: status < 400, status, json: async () => { if (body === undefined) throw new Error('no JSON'); return body; } });

test('rows come back as they are, an empty library too', async () => {
  assert.deepEqual(await savedRowsOf(answer(200, { sims: [{ id: 'a' }] })), [{ id: 'a' }]);
  assert.deepEqual(await savedRowsOf(answer(200, { sims: [] })), []);
});

test('an error answer says so, with or without a JSON body', async () => {
  await assert.rejects(savedRowsOf(answer(401, { detail: 'Sign in required.' })), /could not be read \(HTTP 401: Sign in required\.\)/);
  await assert.rejects(savedRowsOf(answer(500, { detail: 'x' })), /HTTP 500/);
  await assert.rejects(savedRowsOf(answer(502, undefined)), /HTTP 502/);
  await assert.rejects(savedRowsOf(answer(200, {})), /HTTP 200/, 'an answer without a list is not an empty list');
});

test('the page keeps its rows and ticks after a failed reload and does not call the library empty', () => {
  const src = readFileSync(new URL('../ComparePanel.tsx', import.meta.url), 'utf8').replace(/\r\n/g, '\n');
  const load = src.slice(src.indexOf('const load = useCallback('), src.indexOf("useEffect(() => { load(); }"));
  assert.match(load, /savedRowsOf<SavedSim>\(r\)/);
  assert.doesNotMatch(load, /sims \|\| \[\]/);
  assert.match(src, /!loading && !err && sims\.length === 0/);
});
