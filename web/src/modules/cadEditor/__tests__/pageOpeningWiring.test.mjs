import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const project = readFileSync(new URL('../../../components/model3d/ProjectCadModels.tsx', import.meta.url), 'utf8');
const admin = readFileSync(new URL('../CadEditorPage.tsx', import.meta.url), 'utf8');

test('empty opening may retry its stored design; an already shown version only gets an Open offer', () => {
  assert.match(project, /const source = async \(n: number\)[\s\S]*?needsPackedCopy\(sourceSize\(n\), allowLargeSource\.current === `\$\{key\}:\$\{n\}`\)/);
  assert.match(project, /openStored\(waitingForPacked\.key, waitingForPacked\.target\)/);
  assert.match(project, /openWithoutCopy\([\s\S]{0,120}?\) openStored\(key, target\)/);
  assert.match(project, /if \(checking \|\| shown !== null \|\| document\.hidden\) return;/);
  assert.match(project, /shown === null && openWithoutCopy/);
  assert.match(project, /data-testid="cad-latest"/);
  assert.match(admin, /made\?\.packed_state === 'failed'/);
  assert.match(admin, /const source = async \(\)[\s\S]*?needsPackedCopy\(displayed\.size, allowLargeSource\.current === `\$\{id\}:\$\{displayed\.version\}`\)/);
  assert.match(admin, /allowLargeSource\.current = `\$\{preparingOpen\.id\}:\$\{preparingOpen\.target\}`/);
  assert.match(admin, /if \(!answer\.packed\) \{[\s\S]{0,140}?!openWithoutCopy/);
});

test('project idle prefetch checks permission, hierarchy, and fresh-ticket helper', () => {
  assert.match(project, /relatedProjectIds\(await developmentApi\.list\(\), prefetchRoot\.projectId\)/);
  assert.match(project, /if \(!access\.can_edit\) continue;/);
  assert.match(project, /prefetchPackedTargets\(targets, \(\) => live && !document\.hidden\)/);
  assert.match(project, /requestIdleCallback\(begin/);
});

test('packed preparation status wraps outside the toolbar and keeps both page actions', () => {
  for (const page of [project, admin]) {
    assert.match(page, /shown !== null[\s\S]*?(?:cad\.)?showingWhilePreparing[\s\S]*?target:[^,]+,[\s\S]*?seconds:[^,]+,[\s\S]*?shown:/);
    assert.match(page, /:\s*(?:t\('cad\.packedPreparing'|tr\('packedPreparingSeconds')/);
    assert.match(page, /openAnyway', \{ target:/);
  }
  const controls = project.slice(project.indexOf('const controls = <>'), project.indexOf('return <Box ref={place}'));
  assert.ok(!controls.includes('cad-packed-preparing'), 'the status is outside the portalled toolbar');
  const status = project.slice(project.indexOf('data-testid="cad-packed-preparing"'), project.indexOf('{offline && !error'));
  assert.match(status, /flexWrap: 'wrap'/);
  assert.match(status, /minWidth: 0/);
  assert.match(status, /maxWidth: '100%'/);
  assert.match(status, /whiteSpace: 'normal'/);
  assert.doesNotMatch(status, /whiteSpace: 'nowrap'/);
});

const preparationLocales = ['en', 'zh-CN'].flatMap((language) => {
  const read = (file) => JSON.parse(readFileSync(new URL(`../../../locales/${language}/${file}.json`, import.meta.url), 'utf8'));
  return [read('model3d').cad, read('admin').cadEditor].map((locale) => ({ language, locale }));
});
const render = (text, values) => text.replace(/\{(\w+)\}/g, (_, key) => String(values[key]));
const button = { en: 'Open version 25 now (slower)', 'zh-CN': '立即打开版本 25（较慢）' };

test('no shown version uses neutral wording in both pages and locales, including a pinned target', () => {
  const expected = { en: 'Version 25 is being prepared (4 s, usually about a minute).', 'zh-CN': '版本 25 正在准备（4 秒，通常约需一分钟）。' };
  for (const { language, locale } of preparationLocales) {
    assert.equal(render(locale.packedPreparing ?? locale.packedPreparingSeconds, { target: 25, seconds: 4 }), expected[language]);
    assert.equal(render(locale.openAnyway, { target: 25 }), button[language]);
  }
});

test('an older shown version names the saved target and current version in both pages and locales', () => {
  const expected = {
    en: 'New version 25 is saved and is being prepared (4 s, usually about a minute). You see version 24.',
    'zh-CN': '新版本 25 已保存，正在准备（4 秒，通常约需一分钟）。当前显示版本 24。',
  };
  for (const { language, locale } of preparationLocales) {
    assert.equal(render(locale.showingWhilePreparing, { target: 25, seconds: 4, shown: 24 }), expected[language]);
    assert.equal(render(locale.openAnyway, { target: 25 }), button[language]);
  }
});
