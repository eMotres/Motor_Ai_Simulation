import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import ts from 'typescript';

const require=createRequire(import.meta.url),previous=require.extensions['.ts'];
require.extensions['.ts']=(module,filename)=>module._compile(ts.transpileModule(readFileSync(filename,'utf8'),{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText,filename);
const {volumeDifferencePct}=require('./processVolume.ts');
if(previous)require.extensions['.ts']=previous;else delete require.extensions['.ts'];

test('a surface layer thinner than one grid cell is not a difference',()=>{
  const value=volumeDifferencePct({replay_mm3:2837.3,expected_mm3:2662.9,relative_difference_pct:6.55,checker_selected_uncertain_skin_mm3:169.5});
  assert.ok(value>0&&value<0.3);
});

test('material missing beyond that layer still counts',()=>{
  assert.ok(volumeDifferencePct({replay_mm3:2400,expected_mm3:2662.9,relative_difference_pct:9.87,checker_selected_uncertain_skin_mm3:100})>2);
});

test('without a stated layer the full difference is used, without a volume nothing is claimed',()=>{
  assert.equal(volumeDifferencePct({relative_difference_pct:-3}),3);
  assert.equal(volumeDifferencePct({relative_difference_pct:null}),null);
  assert.equal(volumeDifferencePct(undefined),null);
});
