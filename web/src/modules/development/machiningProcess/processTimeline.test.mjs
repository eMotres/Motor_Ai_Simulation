import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {createRequire} from 'node:module';
import ts from 'typescript';

const require=createRequire(import.meta.url),previous=require.extensions['.ts'];
require.extensions['.ts']=(module,filename)=>module._compile(ts.transpileModule(readFileSync(filename,'utf8'),{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText,filename);
const {processTimeline}=require('./processTimeline.ts');
if(previous)require.extensions['.ts']=previous;else delete require.extensions['.ts'];

test('whole-process clock preserves operation boundaries and one-second setup turns',()=>{
  const operations=[
    {id:'A',setup_index:0,cutting_minutes:10,removed_cells:4},
    {id:'skip',setup_index:0,cutting_minutes:.01,removed_cells:0},
    {id:'B',setup_index:0,cutting_minutes:5,removed_cells:2},
    {id:'C',setup_index:1,cutting_minutes:5,removed_cells:3},
  ];
  const timeline=processTimeline(operations);
  assert.deepEqual(timeline.entries.map(o=>o.id),['A','B','C']);
  assert.ok(Math.abs(timeline.total-45)<1e-8);
  assert.equal(timeline.turns[2],1);
  assert.equal(timeline.locate(0).index,0);
  assert.equal(timeline.locate(timeline.marks[1]).index,1);
  assert.equal(timeline.locate(timeline.marks[2]).index,2);
  assert.equal(timeline.locate(1).index,2);
  assert.equal(timeline.locate(1).local,1);
  assert.ok(timeline.locate((timeline.marks[1]+timeline.marks[2])/2).index<2);
  const setupStart=timeline.marks[2]-1/timeline.total;
  assert.ok(Math.abs(timeline.locate(setupStart+.5/timeline.total).turn-.5)<1e-8);
});

test('missing removed volume does not hide a short operation',()=>{
  const timeline=processTimeline([{id:'unknown',setup_index:0,cutting_minutes:.01}]);
  assert.equal(timeline.entries.length,1);
});
