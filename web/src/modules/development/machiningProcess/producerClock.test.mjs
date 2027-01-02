import test from 'node:test';
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {readFileSync} from 'node:fs';
import {deflateSync} from 'node:zlib';
import ts from 'typescript';
const require=createRequire(import.meta.url),previous=require.extensions['.ts'];
require.extensions['.ts']=(m,p)=>m._compile(ts.transpileModule(readFileSync(p,'utf8'),{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText,p);
const {prepareOperationClocks,operationClock}=require('./processOperationClock.ts');
const {decodeTimedPolyline}=require('./processPointCodec.ts');
if(previous)require.extensions['.ts']=previous;else delete require.extensions['.ts'];
const stock={shape:[1,1,1],origin_mm:[0,0,0],pitch_mm:1,encoding:'uint16le'};
function encoded(){const data=Buffer.alloc(74);for(let i=0;i<2;i++){
 data.writeUInt8(0,i*37);data.writeUInt32LE(0,i*37+1);data.writeDoubleLE((i+1)*10,i*37+5);data.writeDoubleLE(0,i*37+13);data.writeDoubleLE(0,i*37+21);data.writeDoubleLE((i+1)*.1,i*37+29);
}return {encoding:'zlib+timed-polyline-v1',count:2,stride_bytes:37,start_mm:[0,0,0],frame:[[1,0,0],[0,1,0],[0,0,1]],total_minutes:.2,data_base64:deflateSync(data).toString('base64')};}
test('producer timestamps and allowances are the table clock, no raster recovery',async()=>{
 const op={path:[],strategy_id:'linear_x',strategy_path:encoded(),cutting_minutes:.2,total_minutes:.3,overhead_minutes:.1,time_start_tick:1,time_end_tick:100};
 await prepareOperationClocks([op],stock,new Uint16Array([65535]));const c=operationClock(op);
 assert.ok(Math.abs(c.seconds-op.total_minutes*60)<1e-10);assert.equal(c.at(3).pose.x,5);assert.equal(c.at(15).pose.x,20);assert.equal(c.at(18).tick,100);
});
test('zero work retains explicit allowance and completes at its end',async()=>{
 const op={path:[{x:0,y:0,z:5}],strategy_id:'spiral',strategy_path:null,cutting_minutes:0,total_minutes:.4,overhead_minutes:.4,time_start_tick:1,time_end_tick:100};
 await prepareOperationClocks([op],stock,new Uint16Array([65535]));const c=operationClock(op);assert.equal(c.seconds,24);assert.equal(c.at(24).tick,100);
});
test('timed decoder rejects invalid size and timestamps',async()=>{
 await assert.rejects(decodeTimedPolyline({...encoded(),count:500001}),/header/);
 await assert.rejects(decodeTimedPolyline({...encoded(),count:3}),/length/);
 await assert.rejects(decodeTimedPolyline({...encoded(),total_minutes:1}),/total/);
});
