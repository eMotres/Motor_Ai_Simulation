import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import ts from 'typescript';

const require=createRequire(import.meta.url),previous=require.extensions['.ts'];
require.extensions['.ts']=(module,filename)=>module._compile(ts.transpileModule(readFileSync(filename,'utf8'),{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText,filename);
const {finishedPieces,pathTrail,rasterTrail}=require('./processTrail.ts');
if(previous)require.extensions['.ts']=previous;else delete require.extensions['.ts'];

// Two rows of four cells, zigzag; the third cell of the first row is above the part.
const row=[[0,0,0,true],[1,0,0,true],[2,0,5,false],[3,0,0,true],[3,1,0,true],[2,1,0,true],[1,1,0,true],[0,1,0,true]];
const walk={start:0,end:16,span:16,levelSize:8,rowSize:4,rowSpacing:2,primaryRows:2,pointAt:rank=>{const [x,y,z,cutting]=row[rank%8];return {x,y,z:z-Math.floor(rank/8),cutting};}};

test('the tip trajectory keeps every move and joins straight runs',()=>{
  const {cut,link}=rasterTrail(walk,0);
  assert.deepEqual(cut.ends,[1,4,7]);
  assert.deepEqual(cut.positions.slice(0,6),[0,0,0,1,0,0]);
  assert.deepEqual(cut.positions.slice(12,18),[3,1,0,0,1,0]);
  assert.deepEqual(link.ends,[2,3]);
});

test('only the depth level of the cutter is drawn',()=>{
  const trail=rasterTrail(walk,11);
  assert.equal(trail.from,8);
  assert.ok(trail.cut.positions.filter((_,i)=>i%3===2).every(z=>z===-1));
});

test('the line ends where the cutter is',()=>{
  const {cut}=rasterTrail(walk,0);
  assert.equal(finishedPieces(cut.ends,0),0);
  assert.equal(finishedPieces(cut.ends,4),2);
  assert.equal(finishedPieces(cut.ends,7),3);
});

test('drills and taps use their stored points',()=>{
  const {cut,link}=pathTrail([{x:0,y:0,z:9},{x:0,y:0,z:1,kind:'rapid'},{x:0,y:0,z:-5,kind:'cut'}],index=>index*10);
  assert.deepEqual([link.ends,cut.ends],[[10],[20]]);
});

test('rows of a dense pass fade, some rows stay',()=>{
  const dense={...walk,rowSpacing:1},{cut,recent}=rasterTrail(dense,0);
  assert.ok(cut.ends.every(end=>end<4));
  assert.ok(recent.ends.every(end=>end>=4));
});
