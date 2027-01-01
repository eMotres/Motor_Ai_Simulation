/** Bounded, lossless zlib/float64 decoder for a timed local milling path. */
export type Motion = 'cut'|'rapid'|'plunge';
export type Primitive = {
  kind:'line'|'arc'|'helix'; motion:Motion; level:number;
  start_mm:[number,number,number]; end_mm:[number,number,number];
  center_xy_mm?:[number,number]; sweep_rad?:number;
  contact_radius_mm?:number; feed_factor?:number;
};
export type TimingRecord = {
  motion:Motion; level:number; length_mm:number; feed_mm_min:number;
  minutes:number; start_min:number; end_min:number;
};
export type TimedPrimitivePath = {
  schema_version:1; primitives:Primitive[];
  timing:{total_minutes:number; records:TimingRecord[]}; frame:number[][];
};
export type CompactPath = {
  schema_version:1; encoding:'zlib+path-records-v1'; count:number;
  stride_bytes:136; data_base64:string; frame:number[][];
  timing:{total_minutes:number};
};

const STRIDE=136,MAX_RECORDS=100_000,MAX_COMPRESSED=3_000_000;
const KINDS=['line','arc','helix'] as const;
const MOTIONS=['cut','rapid','plunge'] as const;
const finite=(value:unknown):value is number=>typeof value==='number'&&Number.isFinite(value);
const near=(a:number,b:number,tolerance=1e-9)=>Math.abs(a-b)<=Math.max(tolerance,Math.abs(b)*tolerance);

function validFrame(value:unknown):value is number[][] {
  if(!Array.isArray(value)||value.length!==3||value.some(row=>!Array.isArray(row)||row.length!==3||row.some(v=>!finite(v))))return false;
  for(let i=0;i<3;i++)for(let j=0;j<3;j++){
    let dot=0;for(let k=0;k<3;k++)dot+=value[i][k]*value[j][k];
    if(Math.abs(dot-(i===j?1:0))>1e-5)return false;
  }
  return true;
}

/** Decode once at process load; never call this from an animation frame loop. */
export async function decodeCompactPath(value:unknown):Promise<TimedPrimitivePath> {
  const source=value as Partial<CompactPath>|null;
  if(!source||source.schema_version!==1||source.encoding!=='zlib+path-records-v1'||
     !Number.isSafeInteger(source.count)||source.count!<1||source.count!>MAX_RECORDS||
     source.stride_bytes!==STRIDE||typeof source.data_base64!=='string'||
     source.data_base64.length>Math.ceil(MAX_COMPRESSED*4/3)+4||
     !validFrame(source.frame)||!finite(source.timing?.total_minutes)||source.timing!.total_minutes<0)
    throw new Error('Invalid compact path header');
  if(typeof DecompressionStream==='undefined')throw new Error('Deflate decoder unavailable');
  const count=source.count as number;
  let encoded:string;
  try {encoded=atob(source.data_base64);}catch {throw new Error('Invalid compact path base64');}
  if(encoded.length>MAX_COMPRESSED)throw new Error('Compact path compressed-size limit exceeded');
  const input=new Uint8Array(encoded.length);
  for(let i=0;i<encoded.length;i++)input[i]=encoded.charCodeAt(i);
  const expected=count*STRIDE,bytes=new Uint8Array(expected);
  const reader=new Blob([input]).stream().pipeThrough(new DecompressionStream('deflate')).getReader();
  let offset=0;
  try {
    while(true){
      const {done,value:chunk}=await reader.read();
      if(done)break;
      if(offset+chunk.byteLength>expected){await reader.cancel();throw new Error('Compact path expands beyond declared length');}
      bytes.set(chunk,offset);offset+=chunk.byteLength;
    }
  }finally{reader.releaseLock();}
  if(offset!==expected)throw new Error('Compact path decompressed length mismatch');
  const view=new DataView(bytes.buffer);
  const primitives:Primitive[]=[],records:TimingRecord[]=[];
  let elapsed=0,previousEnd:[number,number,number]|undefined;
  for(let i=0;i<count;i++){
    const base=i*STRIDE,kind=view.getUint8(base),motion=view.getUint8(base+1),flags=view.getUint8(base+2);
    if(kind>2||motion>2||(flags&~3)!==0||view.getUint8(base+3)!==0)throw new Error('Invalid compact path record header');
    const level=view.getUint32(base+4,true);
    const values=Array.from({length:16},(_,n)=>view.getFloat64(base+8+n*8,true));
    if(values.some(v=>!finite(v)))throw new Error('Nonfinite compact path value');
    const start=values.slice(0,3) as [number,number,number],end=values.slice(3,6) as [number,number,number];
    if(previousEnd&&Math.hypot(...start.map((v,k)=>v-previousEnd![k]))>1e-6)throw new Error('Disconnected compact path');
    const primitive:Primitive={kind:KINDS[kind],motion:MOTIONS[motion],level,start_mm:start,end_mm:end};
    let length=Math.hypot(...end.map((v,k)=>v-start[k]));
    if(kind!==0){
      const center=values.slice(6,8) as [number,number],sweep=values[8];
      const radius=Math.hypot(start[0]-center[0],start[1]-center[1]);
      const endRadius=Math.hypot(end[0]-center[0],end[1]-center[1]);
      const angle=Math.atan2(start[1]-center[1],start[0]-center[0])+sweep;
      if(radius<=0||Math.abs(sweep)<1e-12||Math.abs(endRadius-radius)>Math.max(1e-6,radius*1e-6)||
         Math.hypot(center[0]+radius*Math.cos(angle)-end[0],center[1]+radius*Math.sin(angle)-end[1])>Math.max(1e-5,radius*1e-5)||
         (kind===1&&Math.abs(end[2]-start[2])>1e-8))throw new Error('Invalid circular compact path geometry');
      primitive.center_xy_mm=center;primitive.sweep_rad=sweep;
      length=Math.hypot(radius*sweep,end[2]-start[2]);
    }else if(values[6]!==0||values[7]!==0||values[8]!==0)throw new Error('Line carries circular compact geometry');
    if(flags&1){if(kind===0||motion!==0||values[9]<=0)throw new Error('Invalid contact radius');primitive.contact_radius_mm=values[9];}
    else if(values[9]!==0)throw new Error('Unflagged contact radius');
    if(flags&2){if(kind!==0||motion!==0||values[10]<=0)throw new Error('Invalid feed factor');primitive.feed_factor=values[10];}
    else if(values[10]!==0)throw new Error('Unflagged feed factor');
    const [recordLength,feed,minutes,startMin,endMin]=values.slice(11);
    if(recordLength<0||feed<=0||minutes<0||startMin<0||endMin<startMin||
       !near(recordLength,length,1e-8)||!near(minutes,recordLength/feed)||
       !near(endMin-startMin,minutes)||!near(startMin,elapsed))throw new Error('Invalid compact path timing');
    primitives.push(primitive);
    records.push({motion:primitive.motion,level,length_mm:recordLength,feed_mm_min:feed,
      minutes,start_min:startMin,end_min:endMin});
    previousEnd=end;elapsed=endMin;
  }
  if(!near(elapsed,source.timing!.total_minutes))throw new Error('Compact path total duration mismatch');
  return {schema_version:1,primitives,timing:{total_minutes:source.timing!.total_minutes,records},frame:source.frame};
}
