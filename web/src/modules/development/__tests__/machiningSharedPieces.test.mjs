import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { runInNewContext } from 'node:vm';
const base = process.env.MACHINING_INTEGRATION_TEST_ROOT
  ? new URL(process.env.MACHINING_INTEGRATION_TEST_ROOT)
  : new URL('../', import.meta.url);
const read = name => readFileSync(new URL(name, base), 'utf8');
const readLocale = language => process.env.MACHINING_INTEGRATION_TEST_ROOT
  ? read(`${language === 'zh-CN' ? 'zh' : language}-development.json`)
  : readFileSync(new URL(`../../locales/${language}/development.json`, base), 'utf8');
test('small shared cutter labels are present in all four real locales', () => {
  const en = JSON.parse(readLocale('en'));
  const zh = JSON.parse(readLocale('zh-CN'));
  assert.equal(en.machining.oneSmallCutterForBoth, 'one small cutter for both');
  assert.equal(zh.machining.oneSmallCutterForBoth, '一把小铣刀用于粗加工和精加工');
  assert.equal(en.machining.shared, 'shared');
  assert.equal(zh.machining.shared, '共用');
  const source = read('machiningText.ts');
  const values = ['sl', 'ru'].map(language => {
    const match = [...source.matchAll(new RegExp(`Object\\.assign\\(${language}, (\\{[^\\n]+\\})\\);`, 'g'))].find(([,object]) => object.includes('oneSmallCutterForBoth'));
    assert.ok(match, `${language} dictionary`);
    return runInNewContext(`(${match[1]})`).oneSmallCutterForBoth;
  });
  const russian = String.fromCodePoint(1086,1076,1085,1072,32,1084,1072,1083,1072,1103,32,1092,1088,1077,1079,1072,32,1076,1083,1103,32,1086,1073,1086,1080,1093,32,1101,1090,1072,1087,1086,1074);
  assert.deepEqual(values, ['en majhen rezkar za oboje', russian]);
  assert.doesNotMatch(source, /oneSmallCutterForBoth:'\?+/);
});
test('shared operation and count render from physical slots', () => {
  assert.match(read(process.env.MACHINING_INTEGRATION_TEST_ROOT ? 'MachineRouteTable.tsx' : 'components/MachineRouteTable.tsx'), /op\.small_shared_piece \? ` - \$\{t\('machining\.oneSmallCutterForBoth'\)\}`/);
  const component = read(process.env.MACHINING_INTEGRATION_TEST_ROOT ? 'ProjectMachining.tsx' : 'components/ProjectMachining.tsx');
  assert.match(component, /new Set\(displayedRoute\.operations\.flatMap/);
  assert.match(component, /t\('machining\.shared'\)/);
});
