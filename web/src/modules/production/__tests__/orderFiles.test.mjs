import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { canNote, fileStateChip, setLabelDates } from '../orderFiles.ts';

const row = (x = {}) => ({ part_id: 'p', position: 1, name: { en: 'Shaft', zh: '' }, kind: 'pdf', file_id: 'f', file: 'a.pdf', revision: '1.0', issued: null, confirmed: null, refused: null, ...x });
const at = { at: '2026-12-02T00:00:00Z', how: 'mail', by: 'x@example.com' };

test('issued does not make a file confirmed, and a refusal hides an older confirmation', () => {
  assert.equal(fileStateChip(row({ issued: at }), 'issued').label, 'issued');
  assert.equal(fileStateChip(row({ issued: at }), 'confirmed').label, 'notConfirmed');
  assert.equal(fileStateChip(row({ confirmed: at }), 'issued').label, 'notIssued');
  assert.equal(fileStateChip(row({ refused: at, confirmed: at }), 'confirmed').label, 'refused');
});

test('a person notes only what the application does not know', () => {
  assert.equal(canNote(row(), 'issued'), true);
  assert.equal(canNote(row({ issued: at }), 'issued'), false);
  assert.equal(canNote(row({ issued: { ...at, how: 'noted' } }), 'issued'), true);
  assert.equal(canNote(row({ refused: at }), 'confirmed'), false);
});

test('a file set is named by its days', () => {
  assert.equal(setLabelDates({ no: 1, from: '2026-12-01T10:00:00Z', until: '2026-12-05T10:00:00Z', revision: '1.1' }), '2026-12-01 - 2026-12-05');
  assert.equal(setLabelDates({ no: 1, from: null, until: '2026-12-05T10:00:00Z', revision: null }), '2026-12-05');
});

test('every text exists in both languages', () => {
  const read = (l) => JSON.parse(readFileSync(new URL(`../../../locales/${l}/production.json`, import.meta.url), 'utf8')).orders.files;
  const keys = (o, p = '') => Object.entries(o).flatMap(([k, v]) => (typeof v === 'object' ? keys(v, `${p}${k}.`) : [`${p}${k}`])).sort();
  assert.deepEqual(keys(read('en')), keys(read('zh-CN')));
  for (const h of ['mail', 'opened', 'announced', 'noted', 'acknowledged', 'agreed', 'disagreed', 'handed', 'answered']) assert.ok(read('en').how[h], h);
});
