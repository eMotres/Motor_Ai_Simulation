/** Bounded producer-timed polyline; local millimetres and cumulative minutes. */
export type TimedPolyline = {encoding:'zlib+timed-polyline-v1'|'zlib+delta-points-v1';count:number;stride_bytes:37|24;
  start_mm:number[];frame:number[][];total_minutes:number;data_base64:string};
export type TimedPoint = {xyz:number[];minute:number;motion:number;level:number};
export async function decodeTimedPolyline(value:TimedPolyline):Promise<TimedPoint[]> {
  const v=value,finite=(x:unknown)=>typeof x==='number'&&Number.isFinite(x);
  const delta=v.encoding==='zlib+delta-points-v1',stride=delta?24:37;
  if((!delta&&v.encoding!=='zlib+timed-polyline-v1')||!Number.isSafeInteger(v.count)||v.count<1||v.count>500_000||
     v.stride_bytes!==stride||!finite(v.total_minutes)||v.total_minutes<0||
     !Array.isArray(v.start_mm)||v.start_mm.length!==3||!v.start_mm.every(finite)||
     !Array.isArray(v.frame)||v.frame.length!==3||v.frame.some(r=>r.length!==3||!r.every(finite))||
     typeof v.data_base64!=='string'||v.data_base64.length>4_000_004)throw new Error('Invalid timed polyline header');
  for(let i=0;i<3;i++)for(let j=0;j<3;j++)if(Math.abs(v.frame[i].reduce((s,x,k)=>s+x*v.frame[j][k],0)-(i===j?1:0))>1e-5)throw new Error('Invalid timed polyline frame');
  const text=atob(v.data_base64),input=Uint8Array.from(text,c=>c.charCodeAt(0)),expected=v.count*stride;
  const bytes=new Uint8Array(expected),reader=new Blob([input]).stream().pipeThrough(new DecompressionStream('deflate')).getReader();
  let offset=0;
  try {while(true){const {done,value:chunk}=await reader.read();if(done)break;
    if(offset+chunk.length>expected){await reader.cancel();throw new Error('Timed polyline expands beyond declared length');}
    bytes.set(chunk,offset);offset+=chunk.length;
  }}finally{reader.releaseLock();}
  if(offset!==expected)throw new Error('Timed polyline length mismatch');
  const data=new DataView(bytes.buffer),points:TimedPoint[]=[];let previous=0,milliseconds=0,position=v.start_mm.map(x=>Math.round(x*100));
  for(let i=0;i<v.count;i++){
    const at=i*stride,motion=delta?data.getInt32(at+16,true):data.getUint8(at),level=delta?data.getInt32(at+20,true):data.getUint32(at+1,true);
    if(delta){position=position.map((x,k)=>x+data.getInt32(at+k*4,true));milliseconds+=data.getInt32(at+12,true);}
    const xyz=delta?position.map(x=>x/100):[0,1,2].map(k=>data.getFloat64(at+5+k*8,true)),minute=delta?milliseconds/60000:data.getFloat64(at+29,true);
    if(motion<0||motion>2||level<0||!xyz.every(finite)||!finite(minute)||minute<previous)throw new Error('Invalid timed point');
    points.push({xyz,minute,motion,level});previous=minute;
  }
  if(Math.abs(previous-v.total_minutes)>1e-8)throw new Error('Timed polyline total mismatch');
  return points;
}
