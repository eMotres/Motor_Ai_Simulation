import { readFileSync, existsSync } from 'node:fs';
import { test } from 'node:test';
import assert from 'node:assert/strict';

const promotedPaths = {
  'ProjectMachining.tsx': '../components/ProjectMachining.tsx',
  'MachineRouteTable.tsx': '../components/MachineRouteTable.tsx',
  'machiningText.ts': '../machiningText.ts',
  'development.en.json': '../../../locales/en/development.json',
  'development.zh-CN.json': '../../../locales/zh-CN/development.json',
};
const read = name => {
  const scratch = new URL(name, import.meta.url);
  return readFileSync(existsSync(scratch) ? scratch : new URL(promotedPaths[name], import.meta.url), 'utf8');
};

test('four locale dictionaries show physical pieces and pass thickness', () => {
  const en = JSON.parse(read('development.en.json')).machining;
  const zh = JSON.parse(read('development.zh-CN.json')).machining;
  assert.equal(en.routeTools, '{count} pieces');
  assert.equal(zh.routeTools, '{count} 把实体刀具');
  assert.equal(en.stockLeftAfter, 'stock left after pass');
  assert.equal(zh.finishCutThickness, '精加工切削厚度');
  const prelude = read('machiningText.ts').split('export function machiningText')[0]
    .replace(/const (sl|ru): Record<string,string> =/g, 'const $1 =');
  const { sl, ru } = Function(`${prelude}\nreturn {sl,ru};`)();
  assert.match(sl.routeTools, /kosov/);
  assert.match(ru.routeTools, /штук/);
  assert.match(sl.stockLeftAfter, /debelina/);
  assert.match(ru.finishCutThickness, /толщина/);
});

test('headline and selector count physical piece slots', () => {
  const page = read('ProjectMachining.tsx');
  const table = read('MachineRouteTable.tsx');
  assert.match(page, /totals\.physical_piece_slots\?\.length/);
  assert.match(table, /totals\.physical_piece_slots\?\.length/);
  assert.doesNotMatch(page, /sharedPieceCount|displayedToolBreakdown/);
  assert.doesNotMatch(table, /oneSmallCutterForBoth/);
});
