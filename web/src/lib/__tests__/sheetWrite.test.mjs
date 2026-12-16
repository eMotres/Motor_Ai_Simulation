import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { sheetKeysOf, planSheetWrite, applySheetWrite, sheetWritable } from '../sheetWrite.ts';

const reply = (status, body) => ({ ok: status >= 200 && status < 300, status, json: async () => body });
const fakeFetch = (answers, seen = []) => async (url, init) => { seen.push({ url, body: JSON.parse(init.body) }); return answers.shift(); };

test('the keys come from the "key: stored -> on screen" lines; a line that is not numeric is not a key', () => {
  assert.deepEqual(sheetKeysOf(['tooth_width: 25 -> 26', 'rotor_hole: 0.8 -> 0.7', 'flag: a -> b', 'free text']), { tooth_width: 26, rotor_hole: 0.7 });
});

test('a dry run that the sheet takes gives the plan and a writable button', async () => {
  const seen = [];
  const plan = await planSheetWrite('D1', { tooth_width: 26 }, fakeFetch([reply(200, { changed: ['tooth_width'], before: { tooth_width: 25 }, after: { tooth_width: 26 }, configurations: { L150: {} } })], seen));
  assert.equal(seen[0].body.dry_run, true);
  assert.match(seen[0].url, /\/api\/family\/die\/D1\/geometry$/);
  assert.deepEqual(plan.lines, ['tooth_width: 25 -> 26']);
  assert.equal(sheetWritable(plan), true);
});

test('keys the sheet does not take are dropped and named, the rest is planned again', async () => {
  const seen = [];
  const plan = await planSheetWrite('D1', { tooth_width: 26, magnet_fill_down: 0.8 }, fakeFetch([
    reply(422, { detail: { message: 'keys a die\'s sheet edit does not take: magnet_fill_down', keys: [{ key: 'magnet_fill_down', reason: 'a motor key' }] } }),
    reply(200, { changed: ['tooth_width'], before: { tooth_width: 25 }, after: { tooth_width: 26 }, configurations: { L150: {} } }),
  ], seen));
  assert.deepEqual(plan.dropped, ['magnet_fill_down']);
  assert.deepEqual(seen[1].body.keys, { tooth_width: 26 });
  assert.equal(sheetWritable(plan), true);
});

test('a locked die, a shared die and a non-admin are never offered the button', async () => {
  const locked = await planSheetWrite('D1', { a: 1 }, fakeFetch([reply(409, { detail: "die 'D1' is locked: unlock it first to change its sheet" })]));
  assert.equal(locked.locked, true); assert.equal(sheetWritable(locked), false);
  const shared = await planSheetWrite('D1', { a: 1 }, fakeFetch([reply(200, { changed: ['a'], before: { a: 0 }, after: { a: 1 }, configurations: { L1: {}, L2: {} } })]));
  assert.deepEqual(shared.configs, ['L1', 'L2']); assert.equal(sheetWritable(shared), false);
  const admin = await planSheetWrite('D1', { a: 1 }, fakeFetch([reply(403, { detail: "only an admin may change a die's sheet" })]));
  assert.match(admin.refusal, /admin/); assert.equal(sheetWritable(admin), false);
});

test('the real write sends dry_run false and answers the reason on a refusal', async () => {
  const seen = [];
  const plan = { die: 'D1', keys: { tooth_width: 26 }, lines: ['x'], dropped: [], configs: ['L150'], locked: false, refusal: '' };
  assert.equal(await applySheetWrite(plan, fakeFetch([reply(200, { ok: true })], seen)), '');
  assert.equal(seen[0].body.dry_run, false);
  assert.match(await applySheetWrite(plan, fakeFetch([reply(422, { detail: { message: 'the new sheet does not fit' } })])), /does not fit/);
});

test('the dialog offers the button only to a caller that may write, and the strip repeats its Save after the write', () => {
  const dlg = readFileSync(new URL('../../components/common/SaveRefusedDialog.tsx', import.meta.url), 'utf8');
  assert.match(dlg, /refusal\.kind !== 'newDie' \|\| !refusal\.die \|\| !canWriteSheet/);
  assert.match(dlg, /sheetWritable\(plan\)/);
  const strip = readFileSync(new URL('../../components/common/ActiveFamilyStrip.tsx', import.meta.url), 'utf8');
  assert.match(strip, /canWriteSheet=\{!!ctx\?\.can_write && canWriteServer\(\)\}/);
  assert.match(strip, /onSheetWritten=\{\(\) => \{[^}]*void save\(\)/);
  for (const lang of ['en', 'zh-CN']) {
    const c = JSON.parse(readFileSync(new URL(`../../locales/${lang}/common.json`, import.meta.url), 'utf8'));
    for (const k of ['sheetPlan', 'sheetButton', 'sheetLocked', 'sheetShared', 'sheetNo', 'sheetDropped', 'sheetFailed']) assert.ok(c.saveRefused[k], `${lang} ${k}`);
  }
});
