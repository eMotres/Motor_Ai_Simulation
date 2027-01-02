import { decodeFullTipMap, rasterWalk, rawFractionForTimedMotion, type DecodedFullTipMap, type FullPathSpec } from './processReplay';
import type { Trail } from './processTrail';
import {decodeTimedPolyline, type TimedPolyline} from './processPointCodec';

type Point = {x:number;y:number;z:number};
type PathPoint = Point & {kind?:string;tick?:number;time_tick?:number};
export type ClockOperation = {path:PathPoint[];kind?:string;feed_mm_min?:number;pitch_mm?:number;thread_pitch_mm?:number;rpm?:number;spindle_rpm?:number;cutting_minutes:number;total_minutes?:number|null;removed_cells?:number|null;time_start_tick?:number;time_end_tick?:number;motion_clock?:Array<[number,number]>;full_path_spec?:FullPathSpec;strategy_path?:TimedPolyline|null;strategy_id?:string;overhead_minutes?:number;tool?:{dimensions_mm?:Record<string,number|null>}};
export type ClockSegment = {a:Point;b:Point;start:number;end:number;tick0:number;tick1:number;rank0:number;rank1:number;rapid:boolean};
export type OperationClock = {seconds:number;segments:ClockSegment[];map?:DecodedFullTipMap;empty:boolean;at:(seconds:number)=>{tick:number;pose:Point|undefined;rapid:boolean;rank:number};trail:()=>Trail};
type Stock = {shape:number[]|null;origin_mm:number[]|null;pitch_mm:number|null;encoding:string};
const prepared=new WeakMap<object,OperationClock>();
const length=(a:Point,b:Point)=>Math.hypot(b.x-a.x,b.y-a.y,b.z-a.z);
const lerp=(a:number,b:number,t:number)=>a+(b-a)*t;
const positive=(v:unknown):number=>typeof v==='number'&&Number.isFinite(v)&&v>0?v:0;
export const operationFeed=(op:ClockOperation)=>positive(op.feed_mm_min)||(positive(op.pitch_mm)||positive(op.thread_pitch_mm))*(positive(op.rpm)||positive(op.spindle_rpm));

function timedFraction(op:ClockOperation,raw:number):number {
  const c=op.motion_clock;
  if(!c||c.length<2||c[0][0]!==0||c[0][1]!==0||c.at(-1)![0]!==1||c.at(-1)![1]!==1)return raw;
  for(let i=1;i<c.length;i++)if(!c[i].every(Number.isFinite)||c[i][0]<=c[i-1][0]||c[i][1]<=c[i-1][1])return raw;
  for(let i=1;i<c.length;i++)if(raw<=c[i][0])return lerp(c[i-1][1],c[i][1],(raw-c[i-1][0])/(c[i][0]-c[i-1][0]));
  return 1;
}

function makeClock(op:ClockOperation,segments:ClockSegment[],first:Point|undefined,empty=false,duration?:number):OperationClock {
  const seconds=duration??segments.at(-1)?.end??.5,startTick=op.time_start_tick??op.full_path_spec?.regeneration?.start_tick??0,endTick=op.time_end_tick??op.full_path_spec?.regeneration?.end_tick??startTick;
  return {seconds,segments,empty,at(time){
    if(time>=seconds-1e-9)return {tick:endTick,pose:segments.at(-1)?.b??first,rapid:empty,rank:segments.at(-1)?.rank1??0};
    if(!segments.length)return {tick:startTick-1,pose:first,rapid:true,rank:0};
    let lo=0,hi=segments.length;while(lo<hi){const m=(lo+hi)>>>1;if(segments[m].end<=time)lo=m+1;else hi=m;}
    const s=segments[Math.min(lo,segments.length-1)],f=Math.max(0,Math.min(1,(time-s.start)/(s.end-s.start)));
    return {tick:time<=0?startTick-1:lerp(s.tick0,s.tick1,f),pose:{x:lerp(s.a.x,s.b.x,f),y:lerp(s.a.y,s.b.y,f),z:lerp(s.a.z,s.b.z,f)},rapid:s.rapid,rank:lerp(s.rank0,s.rank1,f)};
  },trail(){
    const cut={positions:[] as number[],ends:[] as number[]},link={positions:[] as number[],ends:[] as number[]};
    for(const s of segments){const p=s.rapid?link:cut;p.positions.push(s.a.x,s.a.y,s.a.z,s.b.x,s.b.y,s.b.z);p.ends.push(s.end);}
    return {cut,link,recent:{positions:[],ends:[]},from:0,to:seconds};
  }};
}

function append(segments:ClockSegment[],a:Point,b:Point,feed:number,rapid:boolean,tick0:number,tick1:number,rank0=0,rank1=0){
  const distance=length(a,b);if(distance<1e-10)return;
  const start=segments.at(-1)?.end??0,seconds=rapid?Math.max(.15,distance/5000*60):distance/feed*60;
  segments.push({a,b,start,end:start+seconds,tick0,tick1,rank0,rank1,rapid});
}

/** Small replacement boundary for future producer-supplied timed paths. */
export function operationClock(op:ClockOperation):OperationClock|undefined {return prepared.get(op);}

async function producerClock(op:ClockOperation):Promise<OperationClock> {
  const encoded=op.strategy_path,points=encoded?await decodeTimedPolyline(encoded):[];
  const world=(p:number[]):Point=>{const f=encoded!.frame;return {x:p[0]*f[0][0]+p[1]*f[1][0]+p[2]*f[2][0],y:p[0]*f[0][1]+p[1]*f[1][1]+p[2]*f[2][1],z:p[0]*f[0][2]+p[1]*f[1][2]+p[2]*f[2][2]};};
  const first=encoded?world(encoded.start_mm):op.path[0],lo=op.time_start_tick??0,hi=op.time_end_tick??lo+1,total=encoded?.total_minutes??0;
  let a=first,previous=0;const segments:ClockSegment[]=[];
  const tick=(minute:number)=>Math.min(hi-1,lo+Math.max(1,(hi-lo)*minute/Math.max(total,1e-12)));
  for(let i=0;i<points.length;i++){
    const p=points[i],b=world(p.xyz);
    if(a&&p.minute>previous)segments.push({a,b,start:previous*60,end:p.minute*60,tick0:tick(previous),tick1:tick(p.minute),rank0:i,rank1:i+1,rapid:p.motion===1});
    a=b;previous=p.minute;
  }
  const overhead=Math.max(0,op.overhead_minutes??0)*60;
  if(overhead>0&&a)segments.push({a,b:a,start:previous*60,end:previous*60+overhead,tick0:hi-1,tick1:hi-1,rank0:points.length,rank1:points.length,rapid:true});
  return makeClock(op,segments,first,!points.length,Math.max(.001,(total+(op.overhead_minutes??0))*60));
}

function storedClock(op:ClockOperation):OperationClock|undefined {
  if(op.removed_cells===0&&op.overhead_minutes===undefined)return makeClock(op,[],op.path[0],true);
  const feed=operationFeed(op);if(!feed||op.path.length<2)return undefined;
  const segments:ClockSegment[]=[];
  for(let i=1;i<op.path.length;i++){
    const a=op.path[i-1],b=op.path[i],rapid=b.kind==='rapid'||b.kind==='retract';
    const stamp=(p:PathPoint,j:number)=>{const lo=op.time_start_tick??0,hi=op.time_end_tick??1,raw=p.time_tick??p.tick??lerp(lo,hi,j/Math.max(1,op.path.length-1));return op.kind?.startsWith('turning')&&hi>lo?lo+timedFraction(op,(raw-lo)/(hi-lo))*(hi-lo):raw;};
    append(segments,a,b,feed,rapid,stamp(a,i-1),stamp(b,i),i-1,i);
  }
  // New producer-timed turning rows carry fixed allowances once, after motion.
  // Absent overhead keeps legacy stored files on their original distance clock.
  const overhead=Math.max(0,op.overhead_minutes??0)*60;
  if(overhead>0){
    const last=op.path.at(-1)!,start=segments.at(-1)?.end??0,tick=(op.time_end_tick??1)-1,rank=op.path.length-1;
    segments.push({a:last,b:last,start,end:start+overhead,tick0:tick,tick1:tick,rank0:rank,rank1:rank,rapid:true});
  }
  return makeClock(op,segments,op.path[0]);
}

/** Cooperative slices keep the initial stock frame interactive during preparation. */
async function drain<T>(work:Generator<void,T>,yieldControl:()=>Promise<void>,cancelled:()=>boolean):Promise<T>{
  let since=performance.now();
  while(true){if(cancelled())throw new Error('Clock preparation cancelled');const next=work.next();if(next.done)return next.value;
    if(performance.now()-since>=6){await yieldControl();since=performance.now();}}
}

function* tickIndex(removal:Uint16Array|Uint32Array,maxTick:number,firstTick:number){
  const offsets=new Uint32Array(maxTick+2);
  for(let i=0;i<removal.length;i++){const t=removal[i];if(t>=firstTick&&t<=maxTick)offsets[t+1]++;if(i%65536===0)yield;}
  for(let i=1;i<offsets.length;i++)offsets[i]+=offsets[i-1];
  const cells=new Uint32Array(offsets.at(-1)!),cursor=offsets.slice();
  for(let i=0;i<removal.length;i++){const t=removal[i];if(t>=firstTick&&t<=maxTick)cells[cursor[t]++]=i;if(i%65536===0)yield;}
  return {offsets,cells};
}

function* millingClock(op:ClockOperation,map:DecodedFullTipMap,stock:Stock,index:{offsets:Uint32Array;cells:Uint32Array}):Generator<void,OperationClock|undefined>{
  // Use the producer raster. A display-only fixture clamp must not turn a
  // recorded nonzero operation into an apparently empty operation.
  const spec=op.full_path_spec!,walk=rasterWalk(spec,map),feed=operationFeed(op);
  const radius=positive(op.tool?.dimensions_mm?.cutting_diameter)/2;
  if(!walk||!feed||!radius)return undefined;
  const [nx,ny]=stock.shape!,origin=stock.origin_mm!,pitch=stock.pitch_mm!,a=map.frame,R=radius+map.pitch,R2=R*R;
  const active:number[]=[],{offsets,cells}=index,span=walk.end-walk.start;
  for(let tick=Math.max(0,Math.floor(walk.start));tick<walk.end;tick++){
    if(offsets[tick+1]===offsets[tick])continue;
    // Per-tick projected cells form an exact circular footprint query (disk
    // dilation), indexed in radius-sized buckets, independent of tip height.
    const buckets=new Map<number,number[]>(),seen=new Map<number,Set<number>>();
    let xmin=Infinity,xmax=-Infinity,ymin=Infinity,ymax=-Infinity;
    for(let i=offsets[tick];i<offsets[tick+1];i++){
      if(i%4096===0)yield;
      const cell=cells[i],x=origin[0]+(cell%nx+.5)*pitch,y=origin[1]+(Math.floor(cell/nx)%ny+.5)*pitch,z=origin[2]+(Math.floor(cell/(nx*ny))+.5)*pitch;
      const u=a[0]*x+a[1]*y+a[2]*z,v=a[3]*x+a[4]*y+a[5]*z,ys=seen.get(u);
      if(ys?.has(v))continue;if(ys)ys.add(v);else seen.set(u,new Set([v]));xmin=Math.min(xmin,u);xmax=Math.max(xmax,u);ymin=Math.min(ymin,v);ymax=Math.max(ymax,v);
      const bucket=Math.floor(u/R)+65536*Math.floor(v/R),values=buckets.get(bucket);if(values)values.push(u,v);else buckets.set(bucket,[u,v]);
    }
    const rawLo=rawFractionForTimedMotion(op.motion_clock,(tick-1-walk.start)/span),rawHi=rawFractionForTimedMotion(op.motion_clock,(tick-walk.start)/span);
    // Producer first ceils rank to a raw integer tick, then applies its LUT
    // and ceils again. Invert both quantizations, including endpoint clamps.
    const rawFirst=Math.floor(rawLo*span+1e-8)+1,rawLast=Math.floor(rawHi*span+1e-8);
    const low=rawFirst<=1?0:Math.floor((rawFirst-1)/span*walk.span+1e-8)+1;
    const high=tick===walk.end-1||rawLast>=span-1?walk.span-1:Math.min(walk.span-1,Math.floor(rawLast/span*walk.span+1e-8));
    for(let rank=low;rank<=high;rank++){
      if(rank%4096===0)yield;
      const p=walk.pointAt(rank);if(!p.cutting)continue;
      const u=a[0]*p.x+a[1]*p.y+a[2]*p.z,v=a[3]*p.x+a[4]*p.y+a[5]*p.z;
      if(u<xmin-R||u>xmax+R||v<ymin-R||v>ymax+R)continue;
      let hit=false;const bx=Math.floor(u/R),by=Math.floor(v/R);
      for(let y=by-1;y<=by+1&&!hit;y++)for(let x=bx-1;x<=bx+1&&!hit;x++){
        const values=buckets.get(x+65536*y);if(values)for(let k=0;k<values.length;k+=2)if((u-values[k])**2+(v-values[k+1])**2<=R2+1e-10){hit=true;break;}}
      if(hit&&active.at(-1)!==rank)active.push(rank);
    }
    yield;
  }
  if(!active.length)return offsets[walk.end]===offsets[walk.start]?makeClock(op,[],op.path[0]??walk.pointAt(0),true):undefined;
  const runs:Array<[number,number]>=[];let begin=active[0],last=begin;
  for(let i=1;i<active.length;i++){
    const next=active[i],sameRow=Math.floor(last/walk.rowSize)===Math.floor(next/walk.rowSize);
    let join=sameRow&&(next===last+1||(next-last-1)*map.pitch<2*radius-1e-9);
    if(join)for(let rank=last+1;rank<next;rank++)if(!walk.pointAt(rank).cutting){join=false;break;}
    if(join){last=next;continue;}runs.push([begin,last]);begin=last=next;
  }runs.push([begin,last]);
  const timedTick=(rank:number)=>{
    const rawTick=Math.max(1,Math.min(span-1,Math.ceil(rank/walk.span*span-1e-10)));
    return Math.min(walk.end-1,Math.ceil(walk.start+timedFraction(op,rawTick/span)*span-1e-10));
  };
  const segments:ClockSegment[]=[],safe=spec.safe_link_height_mm??map.top;
  const lift=(p:Point)=>{const h=a[6]*p.x+a[7]*p.y+a[8]*p.z,d=Math.max(0,safe-h);return {x:p.x+d*a[6],y:p.y+d*a[7],z:p.z+d*a[8]};};
  let previous:Point|undefined,previousTick=walk.start-1,previousRank=0;
  for(const [from,to] of runs){
    const first=walk.pointAt(from);
    if(previous){const up=lift(previous),over=lift(first);append(segments,previous,up,feed,true,previousTick,previousTick,previousRank,previousRank);append(segments,up,over,feed,true,previousTick,previousTick,previousRank,from);append(segments,over,first,feed,true,previousTick,previousTick,from,from);}
    else append(segments,lift(first),first,feed,true,walk.start-1,walk.start-1,from,from);
    for(let rank=from+1;rank<=to;rank++)append(segments,walk.pointAt(rank-1),walk.pointAt(rank),feed,false,timedTick(rank-1),timedTick(rank),rank-1,rank);
    previous=walk.pointAt(to);previousTick=timedTick(to);previousRank=to;
    yield;
  }
  const clock=makeClock(op,segments,walk.pointAt(active[0]));clock.map=map;return clock;
}

export function yieldClockPreparation():Promise<void>{return new Promise(resolve=>{const channel=new MessageChannel();channel.port1.onmessage=()=>{channel.port1.close();channel.port2.close();resolve();};channel.port2.postMessage(null);});}
export async function prepareOperationClocks(operations:ClockOperation[],stock:Stock,removal:Uint16Array|Uint32Array,options:{yieldControl?:()=>Promise<void>;cancelled?:()=>boolean}={}):Promise<void>{
  const yieldControl=options.yieldControl??yieldClockPreparation,cancelled=options.cancelled??(()=>false);
  for(const op of operations)prepared.delete(op);
  const maxTick=Math.max(...operations.map(op=>op.time_end_tick??op.full_path_spec?.regeneration?.end_tick??0));
  if(!stock.shape||!stock.origin_mm||!stock.pitch_mm||removal.length!==stock.shape.reduce((a,b)=>a*b,1)||maxTick>1_000_000||maxTick<1)return;
  await yieldControl();
  const index=await drain(tickIndex(removal,maxTick,stock.encoding.includes('uint16')?1:0),yieldControl,cancelled);
  const clocks=new Map<ClockOperation,OperationClock>();
  for(const op of operations){
    let clock:OperationClock|undefined;
    if(op.strategy_id)clock=await producerClock(op);
    else if(op.full_path_spec?.tip_map){const map=await decodeFullTipMap(op.full_path_spec);if(map)clock=await drain(millingClock(op,map,stock,index),yieldControl,cancelled);}
    else clock=storedClock(op);
    if(clock)clocks.set(op,clock);
  }
  if(!cancelled())for(const [op,clock] of clocks)prepared.set(op,clock);
}
