import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const locale = (name) => JSON.parse(readFileSync(fileURLToPath(new URL(`../../../locales/${name}/gears.json`, import.meta.url)), 'utf8'));
const en = locale('en');
const zh = locale('zh-CN');
let view;
try { view = await import('../view.ts'); } catch (error) { if (process.features.typescript) throw error; }
const t = view ? test : test.skip;

const label = (language, flags, stageCount) => {
  const names = view.toothRootNotRatedNames(flags, stageCount, (role) => language.toothRole[role] ?? role);
  return names.length ? language.toothRootNotRated.replace('{roles}', names.join(', ')) : null;
};

t('the check label names distinct missing roots in EN and zh-CN', () => {
  const flags = ['other_flag', 'tooth_root_not_rated:stage:one.part.ring', 'tooth_root_not_rated:stage:one.part.ring', 'tooth_root_not_rated:stage:one.part.planet2'];
  assert.deepEqual(view.toothRootNotRated(flags[1]), { stage: 'stage:one.part', role: 'ring' });
  assert.equal(label(en, flags, 1), 'Not rated: planet2, ring');
  assert.equal(label(zh, flags, 1), '未评定：行星轮2, 齿圈');
  assert.equal(label(en, flags, 2), 'Not rated: stage:one.part: planet2, stage:one.part: ring');
  assert.equal(label(zh, flags, 2), '未评定：stage:one.part: 行星轮2, stage:one.part: 齿圈');
});

t('a check without tooth-root flags has no extra label', () => {
  assert.equal(label(en, ['other_flag', 'tooth_root_not_rated:invalid'], 2), null);
  assert.equal(label(zh, [], 1), null);
  assert.match(en.toothRootNotRatedTip, /smallest over rated teeth/);
  assert.match(zh.toothRootNotRatedTip, /最小值/);
});

t('the check cell wraps long stage names on narrow screens', () => {
  const source = readFileSync(fileURLToPath(new URL('../components/Results.tsx', import.meta.url)), 'utf8');
  assert.match(source, /overflowWrap: 'anywhere'/);
  assert.match(source, /maxWidth: \{ xs: 180, sm: 'none' \}/);
  const stage = 'stage:with.a.very.long.name.that.exceeds.the.mobile.viewport';
  assert.equal(label(en, [`tooth_root_not_rated:${stage}.ring`], 2), `Not rated: ${stage}: ring`);
});
