import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {createRequire} from 'node:module';
import ts from 'typescript';

const require=createRequire(import.meta.url),previous=require.extensions['.ts'];
require.extensions['.ts']=(module,filename)=>module._compile(ts.transpileModule(readFileSync(filename,'utf8'),{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText,filename);
const {processMessageKeys,processMessage}=require('./processMessages.ts');
const {machiningText}=require('../machiningText.ts');
if(previous)require.extensions['.ts']=previous;else delete require.extensions['.ts'];

test('producer diagnostic labels resolve in every page language and preserve unknown evidence',()=>{
  const en=JSON.parse(readFileSync(new URL('../../../locales/en/development.json',import.meta.url),'utf8')).machining;
  const zh=JSON.parse(readFileSync(new URL('../../../locales/zh-CN/development.json',import.meta.url),'utf8')).machining;
  for(const [message,key] of Object.entries(processMessageKeys)){
    for(const language of ['en','zh-CN','sl','ru']){
      const t=full=>language==='en'?en[full.slice(10)]:language==='zh-CN'?zh[full.slice(10)]:machiningText(language,full.slice(10),{},()=>undefined);
      const translated=processMessage(message,t);
      assert.equal(typeof translated,'string',`${language}/${key}`);
      assert.ok(translated.length>0);
      assert.ok(!translated.includes('\ufffd')&&!translated.includes('???'));
    }
  }
  assert.equal(processMessage('Unrecognized source evidence',()=>{throw Error('must retain source');}),'Unrecognized source evidence');
});
