import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import ts from 'typescript';

const require=createRequire(import.meta.url),previous=require.extensions['.ts'];
require.extensions['.ts']=(module,filename)=>module._compile(ts.transpileModule(readFileSync(filename,'utf8'),{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText,filename);
const {createRemovalSurfaceWorker}=require('./processReplay.ts');
if(previous)require.extensions['.ts']=previous;else delete require.extensions['.ts'];

function start(){
  const sent=[];let fake;
  globalThis.Worker=class{constructor(){fake=this;}postMessage(message){sent.push(message);}terminate(){}};
  const shown=[],surface=createRemovalSurfaceWorker((_p,_n,tick)=>shown.push(tick));
  const answer=()=>{const m=sent.at(-1);fake.onmessage({data:{tick:m.cutoff,revision:m.revision,positions:new ArrayBuffer(0),normals:new ArrayBuffer(0),colors:new ArrayBuffer(0)}});};
  surface.initialize(new Uint16Array(1),[1,1,1],1,[0,0,0],0,65535,1);
  return {surface,shown,answer};
}

test('while playing, the block keeps changing although the clock has moved on',()=>{
  const {surface,shown,answer}=start();answer();
  for(let tick=10;tick<=50;tick+=10){surface.setCutoff(tick);surface.setCutoff(tick+5);answer();}
  assert.ok(shown.length>=5);
  assert.ok(shown.every((tick,i)=>i===0||tick>=shown[i-1]));
});

test('after a step back, the surface of the later moment is not shown',()=>{
  const {surface,shown,answer}=start();answer();
  surface.setCutoff(100);surface.setCutoff(20);answer();
  assert.ok(!shown.includes(100));
  answer();assert.equal(shown.at(-1),20);
});
