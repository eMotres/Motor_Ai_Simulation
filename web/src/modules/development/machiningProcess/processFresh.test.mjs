import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {createRequire} from 'node:module';
import ts from 'typescript';

const require=createRequire(import.meta.url),previous=require.extensions['.ts'];
require.extensions['.ts']=(module,filename)=>module._compile(ts.transpileModule(readFileSync(filename,'utf8'),{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText,filename);
const {createIncrementalRemovalSurface}=require('./processReplay.ts');
if(previous)require.extensions['.ts']=previous;else delete require.extensions['.ts'];

test('fresh face tint follows current operation and normals remain unit vectors',()=>{
  const removal=new Uint16Array([65535,2,65535,4]);
  const mesher=createIncrementalRemovalSurface(removal,[4,1,1],1,[0,0,0],65535,1,2);
  const first=mesher.build(2,2,3);
  assert.equal(first.positions.length,first.colors.length);
  assert.ok([...first.colors].some(x=>x<1));
  assert.ok([...first.normals].every(x=>x===-1||x===0||x===1));
  const later=mesher.build(4,4,5);
  assert.ok([...later.colors].some(x=>x<1));
  const old=mesher.build(4,8,9);
  // Cut before: plain metal. The untouched skin of the blank keeps its own colour.
  const tint=(surface,x)=>{for(let i=0;i<surface.positions.length;i+=3)if(surface.normals[i]!==0&&surface.positions[i]===x)return [...surface.colors.slice(i,i+3)].map(v=>+v.toFixed(2));return null;};
  assert.deepEqual(tint(old,1),[1,1,1]);
  assert.deepEqual(tint(old,0),[.84,.66,.42]);
});
