import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { noteDieSync, lastDieSyncNote } from '../dieSyncNote.ts';
import { saveRefusalOf, refusalShort, diffLine, SaveRefusedError } from '../saveRefusal.ts';

const NEW_DIE = {
  code: 'new_die_requires_explicit_save',
  message: "the live machine is another lamination than die 'D1' (...).  use 'Save as new die' (POST /api/family/save_as_new_die) ...",
  from_die: 'D1',
  diffs: ['slot_depth 12 → 13', 'yoke_height 8.5 → 9'],
};

test('a 409 new_die_requires_explicit_save names the die and lists "key: stored -> on screen"', () => {
  const r = saveRefusalOf(409, NEW_DIE);
  assert.equal(r.kind, 'newDie');
  assert.equal(r.die, 'D1');
  assert.deepEqual(r.diffs, ['slot_depth: 12 -> 13', 'yoke_height: 8.5 -> 9']);
  assert.equal(r.quiet, false);
  assert.ok(!/save as new die/i.test(refusalShort(r)), 'the strip line never offers a new die');
});

test('the error the strip throws carries the refusal and the reworded line', () => {
  const e = new SaveRefusedError(409, NEW_DIE);
  assert.ok(e instanceof Error && e.refusal.kind === 'newDie');
  assert.equal(e.message, 'not saved: another lamination than die D1');
});

test('the build-differs refusal lists its differences; any other refusal keeps its own message', () => {
  const b = saveRefusalOf(409, "the live machine's build differs from configuration 'C1' (slot_depth 12 → 13; wire 7 → 7.5) — a duty cannot carry its own geometry.");
  assert.equal(b.kind, 'build');
  assert.deepEqual(b.diffs, ['slot_depth: 12 -> 13', 'wire: 7 -> 7.5']);
  const o = saveRefusalOf(422, 'current_arms and rpm must be positive');
  assert.deepEqual([o.kind, o.message, o.diffs, o.quiet], ['other', 'current_arms and rpm must be positive', [], false]);
  assert.equal(saveRefusalOf(403, { code: 'take_required', message: 'take it' }).quiet, true);
  assert.equal(saveRefusalOf(500, undefined).message, 'HTTP 500');
});

test('a difference that does not parse is kept as it came', () => {
  assert.equal(diffLine('something odd'), 'something odd');
});

test('the strip opens the dialog on a refusal, keeps the "not saved" state and the dialog has EN and ZH texts', () => {
  const strip = readFileSync(new URL('../../components/common/ActiveFamilyStrip.tsx', import.meta.url), 'utf8');
  assert.match(strip, /throw new SaveRefusedError\(r\.status, dj\)/);
  assert.match(strip, /if \(e instanceof SaveRefusedError && !e\.refusal\.quiet\) setRefused\(e\.refusal\)/);
  assert.match(strip, /<SaveRefusedDialog refusal=\{refused\} onClose=\{\(\) => setRefused\(null\)\}/);
  assert.match(strip, /buildClash \|\| saveFailed \? `✗ \$\{tc\('modeStrip\.notSaved'/);
  for (const lang of ['en', 'zh-CN']) {
    const c = JSON.parse(readFileSync(new URL(`../../locales/${lang}/common.json`, import.meta.url), 'utf8'));
    assert.deepEqual(Object.keys(c.saveRefused).sort(), ['build', 'close', 'newDie', 'next', 'other', 'sheetButton', 'sheetDropped', 'sheetFailed', 'sheetLocked', 'sheetNo', 'sheetPlan', 'sheetShared', 'sync', 'title']);
    assert.ok(c.saveRefused.newDie.includes('{die}') && !/new die/i.test(c.saveRefused.next));
  }
});

test('the reason the die sheet did not follow the last edit rides on the refusal until a save the sheet followed clears it', () => {
  noteDieSync({ reason: 'foreign_machine', message: "the machine before this edit was not die 'D1' (differs in tooth_width)" });
  assert.match(lastDieSyncNote(), /differs in tooth_width/);
  assert.match(new SaveRefusedError(409, NEW_DIE).refusal.syncNote, /differs in tooth_width/);
  noteDieSync(null);
  assert.equal(new SaveRefusedError(409, NEW_DIE).refusal.syncNote, '');
});

test('the continuous-point save, the new point and the geometry store use the same dialog and note', () => {
  const read = (p) => readFileSync(new URL(p, import.meta.url), 'utf8');
  assert.match(read('../../components/simulation/SaveContinuousPointButton.tsx'), /saveRefusalOf\(r\.status, j\?\.detail\)[\s\S]*<SaveRefusedDialog/);
  const sw = read('../../components/simulation/SimPointSwitcher.tsx');
  assert.match(sw, /createDuty\(duty\.die, duty\.config, name, readOpMode\(\)\), undefined, true\)/);
  assert.match(sw, /<SaveRefusedDialog refusal=\{refused\}/);
  assert.match(read('../../stores/motorStore.ts'), /noteDieSync\(data\?\.die_sync_skipped\)/);
  assert.match(read('../../components/common/SaveRefusedDialog.tsx'), /refusal\.syncNote/);
});

test('the editor Save files a run result together with the stamp of the machine it was solved on (the server refuses another machine)', () => {
  const src = readFileSync(new URL('../../components/common/ActiveFamilyStrip.tsx', import.meta.url), 'utf8');
  const call = src.slice(src.indexOf('/api/family/duty_result'), src.indexOf('/api/family/duty_run'));
  assert.ok(/geo_sig:\s*s\._geoSig/.test(call), 'duty_result carries geo_sig');
});
