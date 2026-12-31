import { toolName, verdictInfo, combineAdjacentOperations } from '../machiningLogic.ts';
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const read = p => readFileSync(new URL(p, import.meta.url), 'utf8');
const en = JSON.parse(read('../../../locales/en/development.json')).machining;
const zh = JSON.parse(read('../../../locales/zh-CN/development.json')).machining;
test('tool editor has a complete Chinese translation mirror', () => {
  for (const [k,v] of Object.entries(en).filter(([k])=>k.startsWith('tool') || k==='gridResolution')) {
    assert.ok(zh[k], k);
    const vars = s => [...s.matchAll(/\{(\w+)\}/g)].map(m=>m[1]).sort();
    assert.deepEqual(vars(v), vars(zh[k]), k);
  }
});
test('editor uses remembered view and respects server edit and money rights', () => {
  const source = read('../components/MachiningTools.tsx');
  assert.match(source, /reply\?\.can_edit === true/);
  assert.match(source, /can_see_money/);
  assert.match(source, /readView/);
  assert.match(source, /writeView/);
  assert.doesNotMatch(source, /variant=["']caption|helperText=|FormHelperText/);
  assert.match(source, /requestId/);
});


test('real article and reach survive operation and verdict labels', () => {
  const tool='Mitsubishi C2MAD0200, D2, reach 6';
  assert.equal(toolName(tool),tool);
  assert.equal(verdictInfo({verdict:`Needs a small cutter: ${tool}`}).tool,tool);
  const rows=[{id:'one',title:'Finish',tool,minutes:{nominal:1}},
              {id:'two',title:'Finish',tool:'OSG 8556090, D4 R1, reach 11',minutes:{nominal:2}}];
  assert.equal(combineAdjacentOperations(rows).length,2);
});

test('machine and holder strings use ICU single-brace placeholders', () => {
  for(const key of ['toolStickout','toolRpmMinimum','toolDrillAccess','toolNoDrill']) {
    assert.doesNotMatch(en[key],/\{\{/);
    assert.doesNotMatch(zh[key],/\{\{/);
  }
});
