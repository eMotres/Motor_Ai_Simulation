import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { test } from 'node:test';

const promotedPaths = {
  'ProjectMachining.tsx': '../components/ProjectMachining.tsx',
  'MachineRouteTable.tsx': '../components/MachineRouteTable.tsx',
  'machineRoutes.ts': '../machineRoutes.ts',
  'machiningText.ts': '../machiningText.ts',
  'development.en.json': '../../../locales/en/development.json',
  'development.zh-CN.json': '../../../locales/zh-CN/development.json',
};
const read = name => {
  const scratch = new URL(name, import.meta.url);
  return readFileSync(existsSync(scratch) ? scratch : new URL(promotedPaths[name], import.meta.url), 'utf8');
};

test('model and route count physical slots rather than rough/finish categories', () => {
  const page = read('ProjectMachining.tsx');
  const table = read('MachineRouteTable.tsx');
  assert.match(page, /totals\.physical_piece_slots\?\.length/);
  assert.match(table, /totals\.physical_piece_slots\?\.length/);
  assert.doesNotMatch(page, /displayedToolBreakdown|sharedPieceCount/);
  assert.doesNotMatch(table, /oneSmallCutterForBoth/);
});

test('required missing placeholder is represented by +? without double counting', () => {
  const table = read('MachineRouteTable.tsx');
  const expression = table.match(/const knownPieceCount=\(route:MachineRoute\)=>([^;]+);/u)?.[1];
  assert.ok(expression, 'known piece count expression');
  const count = Function('route', `return ${expression};`);
  const route = { totals: { physical_piece_slots: ['A', 'B', 'required:drill:3'], tool_count: 3 }, unknown_tool_count: 1 };
  assert.equal(count(route), 2);
  assert.match(table, /knownPieceCount\(route\)\}\+\?/);
  const page = read('ProjectMachining.tsx');
  assert.match(page, /physical_piece_slots\?\.length[^\n]*unknown_tool_count/);
});

test('rough and finish expose distinct cutting data and stock meaning', () => {
  const table = read('MachineRouteTable.tsx');
  const types = read('machineRoutes.ts');
  for (const field of ['rpm', 'feed_mm_min', 'ap_mm', 'ae_mm', 'remaining_stock_after_mm', 'allowance_mm']) {
    assert.match(table, new RegExp(`op\\.${field}`));
    assert.match(types, new RegExp(`${field}\\?`));
  }
  assert.match(table, /op\.stage==='finish'\s*\?/);
  assert.match(table, /op\.cutting_data_assumed/);
  assert.match(table, /op\.allowance_source/);
});

test('English and Chinese give physical piece and stock labels', () => {
  for (const lang of ['en', 'zh-CN']) {
    const messages = JSON.parse(read(`development.${lang}.json`)).machining;
    for (const key of ['routeTools', 'machineHeadline', 'stockLeftAfter', 'finishCutThickness']) {
      assert.equal(typeof messages[key], 'string', `${lang}.${key}`);
    assert.ok(messages[key].length, `${lang}.${key}`);
    }
    assert.equal(messages.oneSmallCutterForBoth, undefined);
    assert.match(messages.routeTools, lang === 'en' ? /pieces/ : /实体刀具/);
    assert.match(messages.machineHeadline, lang === 'en' ? /pieces/ : /实体刀具/);
    assert.match(messages.stockLeftAfter, lang === 'en' ? /stock left/ : /剩余厚度/);
  }
});

test('Russian and Slovenian runtime dictionaries translate remaining and finish thickness', () => {
  const prelude = read('machiningText.ts').split('export function machiningText')[0]
    .replace(/const (sl|ru): Record<string,string> =/g, 'const $1 =');
  const { sl, ru } = Function(`${prelude}\nreturn {sl,ru};`)();
  assert.match(sl.stockLeftAfter, /debelina/);
  assert.match(sl.finishCutThickness, /debelina/);
  assert.match(sl.routeTools, /kosov/);
  assert.match(ru.stockLeftAfter, /толщина/);
  assert.match(ru.finishCutThickness, /толщина/);
  assert.match(ru.routeTools, /штук/);
});
