import test from 'node:test';
import assert from 'node:assert/strict';
import { deflateSync } from 'node:zlib';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import ts from 'typescript';

const require=createRequire(import.meta.url),previous=require.extensions['.ts'];
require.extensions['.ts']=(module,filename)=>module._compile(ts.transpileModule(readFileSync(filename,'utf8'),{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText,filename);
const {decodeFullTipMap,fullRasterPosition,componentContactColor}=require('./processReplay.ts');
const walkFunctions=require('./processReplay.ts');
if(previous)require.extensions['.ts']=previous;else delete require.extensions['.ts'];

const encoded=(values,extra={})=>({encoding:'zlib+float32le',shape:[2,2],frame:[[0,1,0],[-1,0,0],[0,0,1]],origin_mm:[10,20],pitch_mm:1,top_mm:5,bottom_mm:0,data_base64:deflateSync(Buffer.from(new Float32Array(values).buffer)).toString('base64'),...extra});
const spec=(stage,values,extra={})=>({regeneration:{stage,start_tick:10,end_tick:110},primary_rows:[0],cleanup_rows:[1],safe_link_height_mm:9,step_down_mm:stage==='rough'?2:null,level_count:stage==='rough'?3:1,order_span:stage==='rough'?4:8,tip_map:encoded(values),...extra});

test('rough rank clock visits all levels and uses level Z with row zigzag and frame',async()=>{
  const s=spec('rough',[1,1,1,1]),map=await decodeFullTipMap(s);
  assert.deepEqual(fullRasterPosition(s,map,10),{x:-20,y:10,z:5});
  assert.deepEqual(fullRasterPosition(s,map,44),{x:-20,y:10,z:3});
  assert.deepEqual(fullRasterPosition(s,map,85),{x:-20,y:11,z:1});
});

test('rough inactive centre retracts to safe height',async()=>{
  const s=spec('rough',[4,4,4,4]),map=await decodeFullTipMap(s);
  assert.equal(fullRasterPosition(s,map,85).z,9);
});

test('rough centre admission matches the removal kernel half-pitch threshold',async()=>{
  const s=spec('rough',[1.4,1.4,1.4,1.4]),map=await decodeFullTipMap(s);
  assert.equal(fullRasterPosition(s,map,85).z,1);
});

test('primary rows precede cleanup and each visit reverses its columns',async()=>{
  const s=spec('rough',[0,0,0,0,0,0],{primary_rows:[0,2],cleanup_rows:[1],level_count:1,order_span:6,
    tip_map:encoded([0,0,0,0,0,0],{shape:[3,2],frame:[[1,0,0],[0,1,0],[0,0,1]],origin_mm:[0,0]})});
  const map=await decodeFullTipMap(s);
  assert.deepEqual(fullRasterPosition(s,map,44),{x:1,y:2,z:5});
  assert.deepEqual(fullRasterPosition(s,map,77),{x:0,y:1,z:5});
  assert.deepEqual(fullRasterPosition(s,map,110),{x:1,y:1,z:5});
  assert.deepEqual(fullRasterPosition(s,map,1000),fullRasterPosition(s,map,110));
});

test('finish contour first pass skips flat centres; floor pass visits them',async()=>{
  const s=spec('finish',[1,1,1,1]),map=await decodeFullTipMap(s);
  assert.equal(fullRasterPosition(s,map,10).z,9);
  assert.equal(fullRasterPosition(s,map,60).z,1);
  const edge=spec('finish',[1,3,1,1]),edgeMap=await decodeFullTipMap(edge);
  assert.equal(fullRasterPosition(edge,edgeMap,10).z,1);
});

test('malformed map metadata and oversized inflation are rejected',async()=>{
  assert.equal(await decodeFullTipMap(spec('rough',[1,1,1,1],{tip_map:encoded([1,1,1,1],{frame:[[1,0,0],[0,Infinity,0],[0,0,1]]})})),undefined);
  const oversized=spec('rough',[1,1,1,1],{tip_map:encoded([1,1,1,1],{data_base64:deflateSync(Buffer.alloc(1000)).toString('base64')})});
  assert.equal(await decodeFullTipMap(oversized),undefined);
  const s=spec('rough',[1,1,1,1]);assert.equal(fullRasterPosition(s,await decodeFullTipMap(s),NaN),undefined);
});

test('red assembly witnesses take priority over yellow fixtures regardless of order',()=>{
  const yellow={operation_id:'A',component:'holder',against:'clamp'},red={operation_id:'A',component:'holder',against:'part'};
  assert.equal(componentContactColor([yellow,red],'A','holder'),'#ef4444');
  assert.equal(componentContactColor([red,yellow],'A','holder'),'#ef4444');
  assert.equal(componentContactColor([yellow],'A','holder'),'#f59e0b');
  assert.equal(componentContactColor([red],'B','holder'),undefined);
  assert.equal(componentContactColor([red],'A','nut'),undefined);
});

test('the cutter never goes down into the jaws, a bore inside the part stays reachable',()=>{
  const {cellsOverJaws,rasterWalk}=walkFunctions;
  const size=5,values=new Float32Array(size*size).fill(4);for(let i=0;i<size;i++)for(const cell of [i,(size-1)*size+i,i*size,i*size+size-1])values[cell]=-1000;values[12]=-3;
  const map={values,rows:size,cols:size,frame:[1,0,0,0,1,0,0,0,1],origin:[0,0],pitch:1,top:5,bottom:-4};
  const over=cellsOverJaws(map,-2);assert.equal(over[0],1);assert.equal(over[12],0);
  const walk=rasterWalk({regeneration:{stage:'finish',start_tick:0,end_tick:50},primary_rows:[0,1,2,3,4],cleanup_rows:[],safe_link_height_mm:9,step_down_mm:null,order_span:50},map,-2);
  assert.equal(walk.pointAt(25).z,9);
  assert.equal(walk.pointAt(25+12).z,-3);
});
