// node --test - a link that names a motor: what is said about it, and the 3-D run it names.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

let L = null;
try { L = await import('../linkedMotor.ts'); } catch { /* old Node */ }
const t = L ? test : test.skip;

t('the run is given only to the list of its own motor, and once', () => {
  L.setLinkedRun('D', 'C', 'r1');
  assert.ok(L.hasLinkedRun());
  assert.equal(L.linkedRunOf('D', 'other'), null);
  assert.equal(L.linkedRunOf('', ''), null);
  assert.equal(L.linkedRunOf('D', 'C'), 'r1');
  L.dropLinkedRun(); assert.equal(L.linkedRunOf('D', 'C'), null);
  L.setLinkedRun('D', 'C', null); assert.equal(L.hasLinkedRun(), false);
});
t('every state is told to the dialog and has its words in both languages', () => {
  let n = 0; const stop = L.subscribeLinkedMotor(() => { n += 1; });
  L.setLinkedMotor('failed', { die: 'D', config: 'C' }, 'held\nsecond line'); assert.equal(L.linkedMotorState().reason, 'held');
  L.setLinkedMotor('idle'); assert.equal(L.linkedMotorState().die, ''); assert.equal(n, 2); stop();
  for (const lang of ['en', 'zh-CN']) {
    const w = JSON.parse(readFileSync(new URL(`../../locales/${lang}/common.json`, import.meta.url), 'utf8')).linkedMotor;
    for (const s of ['opening', 'unknown', 'failed']) assert.ok(w[s].includes('{motor}'), `${lang} ${s}`);
    assert.ok(w.bad && w.failed.includes('{reason}'));
  }
});
