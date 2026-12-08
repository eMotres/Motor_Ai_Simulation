// node --test — the factory's revision banner (owner 2026-12-08): the OEM role only, Chinese with the English line under it.
import test from 'node:test';
import assert from 'node:assert/strict';

let F = null;
try { F = await import('../factoryAck.ts'); } catch { /* old Node */ }
const t = F ? test : test.skip;

t('only the factory (oem) role gets the banner and the tab counter', () => {
  assert.equal(F.factoryAckRole('oem'), true);
  for (const r of ['owner', 'engineer', 'admin', 'viewer', null, undefined]) assert.equal(F.factoryAckRole(r), false, String(r));
});

t('the banner text is Chinese with the English line under it, counts included', () => {
  const l = F.factoryAckLines(3);
  assert.equal(l.zh, '有 3 个已发布的修订版您尚未确认：请先阅读变更内容并确认，然后再生产。');
  assert.equal(l.en, '3 published revisions are not acknowledged by you: read what changed and acknowledge it before you build.');
  assert.match(F.factoryAckLines(1).en, /^1 published revision is not/);
});

t('the buttons carry both languages', () => {
  assert.deepEqual(F.FACTORY_ACK_LABELS.acknowledge, { zh: '已阅读并确认', en: 'Read and acknowledge' });
  assert.deepEqual(F.FACTORY_ACK_LABELS.seeChanges, { zh: '查看变更', en: 'See changes' });
});

t('a revision line shows its number and the Chinese one-line summary, English when there is no Chinese', () => {
  assert.deepEqual(F.factoryRevisionLine({ number: '1.21', summary: { en: 'New drawing', zh: '新图纸' } }), { number: '1.21', zh: '新图纸', en: 'New drawing' });
  assert.deepEqual(F.factoryRevisionLine({ number: '1.22', summary: { en: 'Label', zh: '' } }), { number: '1.22', zh: 'Label', en: 'Label' });
  assert.deepEqual(F.factoryRevisionLine({ number: '1.23' }), { number: '1.23', zh: '', en: '' });
});
