import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {createRequire} from 'node:module';
import ts from 'typescript';
const require=createRequire(import.meta.url),previous=require.extensions['.ts'];
require.extensions['.ts']=(module,filename)=>module._compile(ts.transpileModule(readFileSync(filename,'utf8'),{
  compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022},
}).outputText,filename);
const {setupOrder,cutterLabel}=require('./processLabels.ts');
const {machiningText}=require('../machiningText.ts');
if(previous)require.extensions['.ts']=previous;else delete require.extensions['.ts'];
test('setup ordinals follow first operation, preserving geometry IDs',()=>{
  assert.deepEqual(setupOrder([6,6,7,0,1,1]),[6,7,0,1]);
  assert.deepEqual(setupOrder(['T1','T1','T2','S1','S2']),['T1','T2','S1','S2']);
});
for(const language of ['en','zh-CN','sl','ru']){
  test(`missing turning cutter has a localized name in ${language}`,()=>{
    const catalog=JSON.parse(readFileSync(new URL(`../../../locales/${language==='zh-CN'?'zh-CN':'en'}/development.json`,import.meta.url),'utf8')).machining;
    const t=key=>machiningText(language,key.replace('machining.',''),{},full=>catalog[full.replace('machining.','')]);
    const label=cutterLabel('turning_rough',['-','—',null],t);
    assert.ok(label&&!label.includes('machining.')&&label!=='—');
    if(language!=='en')assert.notEqual(label,'Lathe tool');
    assert.equal(cutterLabel('turning_finish',['Insert CNMG'],t),'Insert CNMG');
    assert.equal(cutterLabel('milling',[],t),'—');
  });
}
