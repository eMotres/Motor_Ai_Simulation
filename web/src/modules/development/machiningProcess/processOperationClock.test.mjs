import test from 'node:test';
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {readFileSync} from 'node:fs';
import {deflateSync} from 'node:zlib';
import ts from 'typescript';
const require=createRequire(import.meta.url),previous=require.extensions['.ts'];
require.extensions['.ts']=(m,p)=>m._compile(ts.transpileModule(readFileSync(p,'utf8'),{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText,p);
const {prepareOperationClocks,operationClock}=require('./processOperationClock.ts');
const {processTimeline,playbackSpeed,playbackDelta}=require('./processTimeline.ts');
if(previous)require.extensions['.ts']=previous;else delete require.extensions['.ts'];
const close=(a,b)=>assert.ok(Math.abs(a-b)<1e-7,`${a} != ${b}`);
const stock={shape:[8,3,1],origin_mm:[0,0,0],pitch_mm:1,encoding:'uint16le'};
function raster(){return {id:'mill',kind:'roughing',setup_index:0,feed_mm_min:120,cutting_minutes:1,removed_cells:4,time_start_tick:1,time_end_tick:25,path:[{x:0,y:0,z:4}],tool:{dimensions_mm:{cutting_diameter:2}},full_path_spec:{regeneration:{start_tick:1,end_tick:25,stage:'rough'},step_down_mm:1,level_count:1,order_span:24,primary_rows:[0,1,2],cleanup_rows:[],safe_link_height_mm:4,tip_map:{encoding:'zlib+float32le',data_base64:deflateSync(Buffer.from(new Float32Array(24).buffer)).toString('base64'),shape:[3,8],frame3x3:[1,0,0,0,1,0,0,0,1],origin2:[0,0],pitch_mm:1,top_mm:0,bottom_mm:0}}};}
test('active runs skip air, bridge only short same-row gaps, and move at feed',async()=>{
 const op=raster(),field=new Uint16Array(24).fill(65535);field[1]=2;field[2]=3;field[4]=5;field[5]=6;
 await prepareOperationClocks([op],stock,field);const c=operationClock(op);assert.ok(c);assert.ok(!c.empty);
 const cuts=c.segments.filter(s=>!s.rapid);assert.ok(cuts.length>0&&cuts.length<8);
 assert.ok(cuts.some(s=>s.a.x===2&&s.b.x===3),'one missing sample is bridged inside a two-mm cutter run');
 for(const s of cuts){assert.equal(s.a.y,0);assert.equal(s.b.y,0);const dt=s.end-s.start,p=c.at(s.start+dt*.25).pose,q=c.at(s.start+dt*.75).pose;close(Math.hypot(q.x-p.x,q.y-p.y,q.z-p.z)/(dt*.5)*60,120);}
 assert.ok(c.segments.filter(s=>s.rapid).every(s=>s.end-s.start>=.15-1e-9&&Math.hypot(s.b.x-s.a.x,s.b.y-s.a.y,s.b.z-s.a.z)/(s.end-s.start)*60<=5000+1e-7));
 assert.equal(c.at(0).tick,0);assert.equal(c.at(c.seconds).tick,25);
 assert.deepEqual(c.trail().cut.ends,cuts.map(s=>s.end));
});
test('zero-removal milling displays its tool for half a second and has no raster',async()=>{
 const op=raster();op.removed_cells=0;await prepareOperationClocks([op],stock,new Uint16Array(24).fill(65535));
 const c=operationClock(op);assert.equal(c.seconds,.5);assert.equal(c.empty,true);assert.equal(c.segments.length,0);assert.deepEqual(c.at(.2).pose,op.path[0]);assert.equal(c.at(.5).tick,25);
 const t=processTimeline([op],o=>operationClock(o)?.seconds);assert.equal(t.entries.length,1);assert.equal(t.total,.5);assert.equal(op.cutting_minutes,1);
});
test('turning, drill and tap use stored path distance and feed, with pitch times rpm fallback',async()=>{
 for(const kind of ['turning_finish','drilling','threading']){
  const op={kind,cutting_minutes:99,time_start_tick:1,time_end_tick:101,path:[{x:0,y:0,z:0,tick:1},{x:0,y:0,z:10,tick:101,kind:'cut'}],...(kind==='threading'?{pitch_mm:.5,rpm:120}:{feed_mm_min:60})};
  await prepareOperationClocks([op],stock,new Uint16Array(24).fill(65535));const c=operationClock(op);close(c.seconds,10);close(c.at(3).pose.z,3);close(c.at(4).pose.z,4);assert.equal(c.at(10).tick,101);assert.equal(op.cutting_minutes,99);
 }
});

test('new turning table and clock share feed entries, rapids and one final allowance',async()=>{
 const path=[[0,0,'cut'],[0,5,'cut'],[1,5,'retract'],[1,-5,'rapid'],[0,-5,'cut'],[0,0,'cut']].map(([x,z,kind],i)=>({x,y:0,z,kind,tick:1+i*20}));
 for(const removed_cells of [100,0]){
  const op={kind:'turning_rough',path,removed_cells,feed_mm_min:60,cutting_minutes:11/60,total_minutes:11.3/60+2.4,overhead_minutes:2.4,time_start_tick:1,time_end_tick:101};
  await prepareOperationClocks([op],stock,new Uint16Array(24).fill(65535));
  const c=operationClock(op);close(c.seconds,op.total_minutes*60);
  assert.equal(c.segments.filter(s=>s.a===s.b).length,1);
  close(c.at(5).pose.z,5);close(c.at(11.3+30).pose.z,0);
  assert.equal(c.at(11.3+30).tick,100);assert.equal(c.at(c.seconds).tick,101);
  const timeline=processTimeline([op,op],o=>operationClock(o)?.seconds);close(timeline.total,2*op.total_minutes*60);
 }
});
test('missing raster field dimensions or feed leaves the existing clock available',async()=>{
 const op=raster();await prepareOperationClocks([op],{...stock,shape:null},new Uint16Array());assert.equal(operationClock(op),undefined);
 const drill={kind:'drilling',cutting_minutes:2,path:[{x:0,y:0,z:0},{x:0,y:0,z:5}]};await prepareOperationClocks([drill],stock,new Uint16Array(24));assert.equal(operationClock(drill),undefined);
});
test('stored turning removal LUT follows the new distance clock, and transformed raster cells match their frame',async()=>{
 const turning={kind:'turning_finish',feed_mm_min:60,cutting_minutes:1,time_start_tick:1,time_end_tick:101,motion_clock:[[0,0],[.5,.75],[1,1]],path:[{x:0,y:0,z:0,tick:1},{x:0,y:0,z:5,tick:51},{x:0,y:0,z:10,tick:101}]};
 await prepareOperationClocks([turning],stock,new Uint16Array(24).fill(65535));const t=operationClock(turning);close(t.at(5).pose.z,5);close(t.at(5).tick,76);close(t.seconds,10);
 const op=raster();op.full_path_spec.tip_map.frame3x3=[-1,0,0,0,1,0,0,0,-1];op.full_path_spec.tip_map.origin2=[-7,0];
 const field=new Uint16Array(24).fill(65535);field[6]=2;field[5]=3;field[4]=4;
 await prepareOperationClocks([op],stock,field);const c=operationClock(op),cuts=c.segments.filter(s=>!s.rapid);assert.ok(cuts.length>0);assert.ok(cuts.every(s=>s.a.y===0&&s.b.y===0&&s.b.x<s.a.x));assert.equal(c.at(c.seconds).tick,25);
});
test('running clock changes speed immediately without restarting its hold or moving backwards',()=>{
 const timeline=processTimeline([{setup_index:0,cutting_minutes:1}]),state={last:null};let fraction=0;
 close(playbackDelta(state,1000,1500),0);close(playbackDelta(state,2000),0);
 fraction=timeline.advance(fraction,playbackDelta(state,3000),1);close(fraction*60,.5);
 // The UI effect restarts on speed changes; the same timestamp state survives.
 playbackDelta(state,3000,1500);
 fraction=timeline.advance(fraction,playbackDelta(state,3250),4);close(fraction*60,1.5);
 fraction=timeline.advance(fraction,playbackDelta(state,3750),.5);close(fraction*60,1.75);
 for(const old of [5,10,30,60,NaN,'4'])assert.equal(playbackSpeed(old),1);
 for(const valid of [.5,1,2,4,8])assert.equal(playbackSpeed(valid),valid);
});
