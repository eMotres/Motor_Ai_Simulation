import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {toolBreakdown, routeToolBreakdown} from '../machiningLogic.ts';
import {machiningText} from '../machiningText.ts';
import {chooseMachineRoute} from '../machineRoutes.ts';

const read = p => readFileSync(new URL(p, import.meta.url), 'utf8');

test('model selected route is the default while explicit remembered choice still wins', () => {
  const routes = [
    {id: 'mill', feasible: true, totals: {complete: true, total_min: 10}},
    {id: 'lathe_mill', feasible: true, totals: {complete: true, total_min: 11}},
  ];
  assert.equal(chooseMachineRoute(routes, null, 'lathe_mill').id, 'lathe_mill');
  assert.equal(chooseMachineRoute(routes, 'mill', 'lathe_mill').id, 'mill');
  assert.equal(chooseMachineRoute(routes, null, 'gone').id, 'mill');
  assert.match(read('../components/ProjectMachining.tsx'), /rememberedRoute, visibleRecord\?\.selected_machine_route/);
});

test('tool breakdown keeps legacy rough and finish counts unknown', () => {
  assert.deepEqual(toolBreakdown(5, 2, 3), {total: 5, rough: 2, finish: 3});
  assert.deepEqual(toolBreakdown(5, undefined, undefined), {total: 5});
  assert.equal(toolBreakdown(undefined, 2, 3), null);
});

test('route table renders rough, finish, and other for missing stages', () => {
  const table = read('../components/MachineRouteTable.tsx');
  assert.match(table, /op\.stage==='rough'\|\|op\.stage==='finish'/);
  assert.match(table, /machining\.\$\{op\.stage==='rough'\|\|op\.stage==='finish' \? op\.stage : 'other'\}/);
});

test('legacy routes do not invent zero rough and finish counts', () => {
  assert.deepEqual(routeToolBreakdown({totals: {tool_count: 5}, operations: [{tool: 'cutter'}]}), {total: 5});
  assert.deepEqual(routeToolBreakdown({totals: {tool_count: 5}}), {total: 5});
  assert.equal(routeToolBreakdown({totals: {tool_count: NaN}}), null);
});

test('one cutter type at two stages means two physical pieces over all setups', () => {
  const operations = [
    {tool: 'same', stage: 'rough', tool_slots: ['same:rough']},
    {tool: 'same', stage: 'rough', tool_slots: ['same:rough']},
    {tool: 'same', stage: 'finish', tool_slots: ['same:finish']},
    {tool: 'drill', stage: 'other'},
  ];
  assert.deepEqual(routeToolBreakdown({totals: {tool_count: 3}, operations}), {total: 3, rough: 1, finish: 1});
  assert.deepEqual(routeToolBreakdown({totals: {tool_count: 5, rough_tool_count: 2, finish_tool_count: 3}}), {total: 5, rough: 2, finish: 3});
});

test('stage and common-list labels exist in all four existing page languages', () => {
  const keys = ['rough', 'finish', 'other', 'pieces', 'commonCutters'];
  for (const language of ['en', 'zh-CN']) {
    const dict = JSON.parse(read(`../../../locales/${language}/development.json`)).machining;
    for (const key of keys) assert.ok(dict[key], `${language}: ${key}`);
  }
  for (const language of ['sl', 'ru']) {
    for (const key of keys) {
      const value = machiningText(language, key, {}, () => 'MISSING');
      assert.notEqual(value, 'MISSING', `${language}: ${key}`);
      assert.doesNotMatch(value, /[\u00c3\u00c2\u00d0\u00d1]/, `${language}: ${key}`);
    }
  }
  assert.equal(machiningText('sl', 'finish', {}, () => 'MISSING'), 'končno');
  assert.equal(machiningText('ru', 'rough', {}, () => 'MISSING'), 'черновая');
});
