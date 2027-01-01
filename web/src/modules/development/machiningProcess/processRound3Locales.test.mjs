import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {createRequire} from 'node:module';
import ts from 'typescript';

const require=createRequire(import.meta.url),previous=require.extensions['.ts'];
require.extensions['.ts']=(module,filename)=>module._compile(ts.transpileModule(readFileSync(filename,'utf8'),{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText,filename);
const {machiningText}=require('../machiningText.ts');
if(previous)require.extensions['.ts']=previous;else delete require.extensions['.ts'];

test('new process controls and assumption notes resolve in four languages',()=>{
  const keys=['home','path','progress','auto','clampsAssumed','drillPointAssumed','displayExtentAssumed','insertUnavailable','contactConfirmed','contactAssumedFixture','contactTargetGrid','contactTargetUnresolved','contactAssumedAssembly','contactShankUnresolved','contactMaterialUnresolved','contactUnknown'];
  for(const locale of ['en','zh-CN']){
    const values=JSON.parse(readFileSync(new URL(`../../../locales/${locale}/development.json`,import.meta.url),'utf8')).machining;
    for(const key of keys)assert.equal(typeof values[key],'string',`${locale}: ${key}`);
  }
  for(const language of ['sl','ru'])for(const key of keys)assert.ok(!machiningText(language,key,{},x=>`MISSING:${x}`).startsWith('MISSING:'),`${language}: ${key}`);
});
