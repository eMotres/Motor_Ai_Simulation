export type ReplayPath = { path: ReadonlyArray<unknown> };

/** Invert the producer's motion-time LUT without changing the removal clock. */
export function rawFractionForTimedMotion(clock:ReadonlyArray<readonly [number,number]>|undefined, timedFraction:number):number {
  const timed=Math.max(0,Math.min(1,timedFraction));
  if(!clock||clock.length<2||clock.length>1024||clock[0][0]!==0||clock[0][1]!==0||clock[clock.length-1][0]!==1||clock[clock.length-1][1]!==1)return timed;
  for(let i=1;i<clock.length;i++){
    const [raw0,time0]=clock[i-1],[raw1,time1]=clock[i];
    if(![raw0,time0,raw1,time1].every(Number.isFinite)||raw1<=raw0||time1<=time0||raw1>1||time1>1)return timed;
  }
  for(let i=1;i<clock.length;i++){const [raw0,time0]=clock[i-1],[raw1,time1]=clock[i];if(timed<=time1)return raw0+(raw1-raw0)*(timed-time0)/(time1-time0);}
  return 1;
}

/** A removal tick is the end of its bin: the pose has visited every rank in that bin. */
export function rawPoseTickForTimedRemoval(clock:ReadonlyArray<readonly [number,number]>|undefined,start:number,end:number,cutoff:number):number {
  if(![start,end,cutoff].every(Number.isFinite)||end<=start)return cutoff+1;
  const timedFraction=Math.max(0,Math.min(1,(cutoff+1-start)/(end-start)));
  return start+rawFractionForTimedMotion(clock,timedFraction)*(end-start);
}

/** A known stock/part witness takes priority over an assumed fixture warning. */
export function componentContactColor(contacts:ReadonlyArray<{operation_id:string;component:string;against?:string;place?:string}>, operationId:string, component:string):string|undefined {
  const hits=contacts.filter(hit=>hit.operation_id===operationId&&hit.component.toLowerCase().includes(component.toLowerCase()));
  if(hits.some(hit=>/stock|part/i.test(hit.against??hit.place??'')))return '#ef4444';
  if(hits.some(hit=>/clamp|fixture/i.test(hit.against??hit.place??'')))return '#f59e0b';
  return undefined;
}

export type FullPathSpec = {
  regeneration?: { stage?: string; start_tick?: number; end_tick?: number };
  step_down_mm?: number|null; level_count?: number; order_span?: number;
  rough_level_heights_mm?:number[];
  safe_link_height_mm?: number; primary_rows?: number[]; cleanup_rows?: number[];
  tip_map?: { encoding?: string; data_base64?: string; shape?: number[]; frame3x3?: number[]|number[][]; frame?: number[]|number[][]; origin2?: number[]; origin_mm?: number[]; pitch_mm?: number; top_mm?: number; bottom_mm?: number };
};

export type DecodedFullTipMap = { values: Float32Array; rows:number; cols:number; frame:number[]; origin:number[]; pitch:number; top:number; bottom:number };

/** Decode the compressed safe-tip raster; callers keep the result per operation. */
export async function decodeFullTipMap(spec: FullPathSpec, maxBytes = 80_000_000): Promise<DecodedFullTipMap|undefined> {
  const m=spec.tip_map, shape=m?.shape;
  if (!m?.data_base64 || !shape || shape.length!==2 || !shape.every(Number.isSafeInteger) || shape[0]<1 || shape[1]<1) return undefined;
  const rows=shape[0],cols=shape[1], bytes=rows*cols*4;
  if (!Number.isSafeInteger(bytes)||bytes>maxBytes||m.encoding!=='zlib+float32le'||typeof DecompressionStream==='undefined') return undefined;
  const frameInput=m.frame3x3??m.frame, frame=Array.isArray(frameInput)&&frameInput.length===3&&frameInput.every(Array.isArray)
    ? (frameInput as number[][]).flat():frameInput as number[]|undefined, origin=m.origin2??m.origin_mm;
  if(!frame||frame.length!==9||!frame.every(Number.isFinite)||!origin||origin.length!==2||!origin.every(Number.isFinite)||
     !Number.isFinite(m.pitch_mm)||m.pitch_mm!<=0||!Number.isFinite(m.top_mm)||!Number.isFinite(m.bottom_mm)||m.bottom_mm!>m.top_mm!)return undefined;
  if(m.data_base64.length>Math.ceil(maxBytes*4/3)+1024)return undefined;
  const raw=atob(m.data_base64), input=new Uint8Array(raw.length); for(let i=0;i<raw.length;i++) input[i]=raw.charCodeAt(i);
  const reader=new Blob([input]).stream().pipeThrough(new DecompressionStream('deflate')).getReader();
  const output=new Uint8Array(bytes);let offset=0;
  try {while(true){const {done,value}=await reader.read();if(done)break;if(offset+value.byteLength>bytes){await reader.cancel();return undefined;}output.set(value,offset);offset+=value.byteLength;}}
  finally {reader.releaseLock();}
  if(offset!==bytes)return undefined;
  const values=new Float32Array(output.buffer);
  return {values,rows,cols,frame:[...frame],origin:[...origin],pitch:m.pitch_mm!,top:m.top_mm!,bottom:m.bottom_mm!};
}

/** One operation's raster, checked once: the tip position for every rank of the producer's clock. */
export type RasterWalk = { start:number; end:number; span:number; levelSize:number; rowSize:number; rowSpacing:number; primaryRows:number; pointAt:(rank:number)=>{x:number;y:number;z:number;cutting:boolean} };
const rasterWalks=new WeakMap<DecodedFullTipMap,{spec:FullPathSpec;jawTop:number|undefined;walk:RasterWalk|undefined}>();
export function rasterWalk(spec: FullPathSpec, map: DecodedFullTipMap|undefined, jawTop?:number): RasterWalk|undefined {
  if(!map)return undefined;
  const known=rasterWalks.get(map);if(known&&known.spec===spec&&known.jawTop===jawTop)return known.walk;
  const walk=prepareRasterWalk(spec,map,jawTop);rasterWalks.set(map,{spec,jawTop,walk});return walk;
}
/** Cells around the part where the tip would go below the top of the jaws. Bores inside the part are not among them. */
export function cellsOverJaws(map:DecodedFullTipMap,jawTop:number):Uint8Array {
  const {rows,cols,values}=map,over=new Uint8Array(rows*cols),queue:number[]=[];
  const visit=(cell:number)=>{if(!over[cell]&&values[cell]<jawTop-.01){over[cell]=1;queue.push(cell);}};
  for(let c=0;c<cols;c++){visit(c);visit((rows-1)*cols+c);}
  for(let y=0;y<rows;y++){visit(y*cols);visit(y*cols+cols-1);}
  while(queue.length){const cell=queue.pop()!,c=cell%cols,y=(cell-c)/cols;if(c>0)visit(cell-1);if(c<cols-1)visit(cell+1);if(y>0)visit(cell-cols);if(y<rows-1)visit(cell+cols);}
  return over;
}
function prepareRasterWalk(spec: FullPathSpec, map: DecodedFullTipMap, jawTop?:number): RasterWalk|undefined {
  const safe=Number.isFinite(spec.safe_link_height_mm)?spec.safe_link_height_mm!:map.top;
  const regen=spec.regeneration??{}, start=Number(regen.start_tick), end=Number(regen.end_tick);
  if(!Number.isFinite(start)||!Number.isFinite(end)||end<=start)return undefined;
  const n=map.rows*map.cols, rough=spec.step_down_mm!=null || regen.stage==='rough';
  const levels=spec.level_count??1, orderSpan=spec.order_span??(rough?n:2*n);
  const explicitLevels=spec.rough_level_heights_mm;
  if(!Number.isSafeInteger(levels)||levels<1||!Number.isSafeInteger(orderSpan)||orderSpan!==(rough?n:2*n)||
     (rough&&(!explicitLevels&&(!Number.isFinite(spec.step_down_mm)||spec.step_down_mm!<=0)||!!explicitLevels&&(explicitLevels.length!==levels||!explicitLevels.every(Number.isFinite)))))return undefined;
  const span=rough?levels*orderSpan:orderSpan;
  if(!Number.isSafeInteger(span)||span<1)return undefined;
  const visit=[...(spec.primary_rows??[]),...(spec.cleanup_rows??[])];
  if(visit.length!==map.rows||new Set(visit).size!==map.rows||visit.some(row=>!Number.isInteger(row)||row<0||row>=map.rows))return undefined;
  const a=map.frame,nothingBelow=map.bottom-20;
  const over=jawTop!==undefined&&Number.isFinite(jawTop)?cellsOverJaws(map,jawTop):undefined;
  const finiteTip=(r:number,c:number)=>{const v=map.values[r*map.cols+c];return Number.isFinite(v)?v:map.top+1000;};
  const pointAt=(wanted:number)=>{
    const rank=Math.max(0,Math.min(span-1,Math.floor(wanted))),cell=rank%n;
    const visitIndex=Math.floor(cell/map.cols),row=visit[visitIndex],col=visitIndex%2?map.cols-1-cell%map.cols:cell%map.cols;
    const tip=map.values[row*map.cols+col];let cutting=Number.isFinite(tip),z=tip;
    if(rough){const level=Math.floor(rank/n),levelZ=explicitLevels?.[level]??map.top-level*spec.step_down_mm!;cutting=cutting&&tip<=levelZ+map.pitch/2;z=levelZ;}
    else if(rank<n){let lo=Infinity,hi=-Infinity;
      for(let y=Math.max(0,row-1);y<=Math.min(map.rows-1,row+1);y++)for(let x=Math.max(0,col-1);x<=Math.min(map.cols-1,col+1);x++){const v=finiteTip(y,x);lo=Math.min(lo,v);hi=Math.max(hi,v);}cutting=cutting&&hi-lo>map.pitch/2;
    }
    if(z<nothingBelow||over?.[row*map.cols+col]&&z<jawTop!-.01)cutting=false;
    if(!cutting)z=safe;
    const x=map.origin[0]+col*map.pitch,y=map.origin[1]+row*map.pitch;
    return {x:a[0]*x+a[3]*y+a[6]*z,y:a[1]*x+a[4]*y+a[7]*z,z:a[2]*x+a[5]*y+a[8]*z,cutting};
  };
  return {start,end,span,levelSize:n,rowSize:map.cols,rowSpacing:map.pitch,primaryRows:spec.primary_rows?.length??0,pointAt};
}
export function rasterRank(walk:RasterWalk,tick:number):number {
  return Math.max(0,Math.min(walk.span-1,Math.floor((Math.max(walk.start,Math.min(walk.end,tick))-walk.start)/(walk.end-walk.start)*walk.span)));
}

/** Position on the producer's full raster rank clock. Returns safe height on bad data. */
export function fullRasterPosition(spec: FullPathSpec, map: DecodedFullTipMap|undefined, tick:number, jawTop?:number): {x:number;y:number;z:number}|undefined {
  const walk=Number.isFinite(tick)?rasterWalk(spec,map,jawTop):undefined;if(!walk)return undefined;
  const {x,y,z}=walk.pointAt(rasterRank(walk,tick));
  return [x,y,z].every(Number.isFinite)?{x,y,z}:undefined;
}

/** Use route timestamps rather than the number of retained display points. */
export function pointAtRouteTick<T extends {x:number;y:number;z:number;tick?:number;time_tick?:number}>(path:readonly T[],tick:number,fraction:number):{x:number;y:number;z:number}|undefined {
  if (!path.length) return undefined;
  const stamp=(point:T)=>point.time_tick??point.tick;
  if (typeof stamp(path[0])!=='number') return path[Math.min(path.length-1,Math.floor(Math.max(0,fraction)*path.length))];
  let low=0,high=path.length;
  while(low<high){const mid=(low+high)>>>1;if((stamp(path[mid])??Infinity)<=tick)low=mid+1;else high=mid;}
  if(low===0)return path[0];
  const a=path[low-1],b=path[low];
  if(!b)return a;
  const start=stamp(a)!,end=stamp(b)!,weight=end>start?Math.max(0,Math.min(1,(tick-start)/(end-start))):0;
  return {x:a.x+(b.x-a.x)*weight,y:a.y+(b.y-a.y)*weight,z:a.z+(b.z-a.z)*weight};
}

/** Decode the worker's documented little-endian uint32 removal field. */
export function decodeRemovalField(encoded: string, expected: number): Uint32Array {
  if (!Number.isSafeInteger(expected) || expected < 0) throw new RangeError('Invalid voxel count');
  const raw = atob(encoded);
  if (raw.length !== expected * 4) throw new Error('Voxel field length does not match stock shape');
  const out = new Uint32Array(expected);
  for (let i = 0; i < expected; i++) {
    const j = i * 4;
    out[i] = (raw.charCodeAt(j) | (raw.charCodeAt(j + 1) << 8) | (raw.charCodeAt(j + 2) << 16) | (raw.charCodeAt(j + 3) << 24)) >>> 0;
  }
  return out;
}

/** Base64 raw or zlib-deflate uint32le field; DecompressionStream runs in the browser's worker-backed codec. */
export type RemovalEncoding = 'uint16le' | 'zlib+uint16le' | 'uint32le' | 'zlib+uint32le';

/** Build only exposed voxel faces at a selected global route tick, never a cube per cell. */
export function buildRemovalSurface(removal: Uint16Array|Uint32Array, shape: readonly number[], pitch: number, origin: readonly number[], cutoff: number, retained: number, firstTick: number): {positions:Float32Array;normals:Float32Array} {
  const dims=shape.map(Math.floor), count=dims[0]*dims[1]*dims[2];
  if (!Number.isSafeInteger(count) || count !== removal.length || origin.length !== 3 || !(pitch > 0)) throw new RangeError('Invalid removal surface dimensions');
  const positions:number[]=[],normals:number[]=[];
  // Greedy meshing merges adjacent coplanar faces on each voxel plane into rectangles.
  for(let axis=0;axis<3;axis++){
    const u=(axis+1)%3,v=(axis+2)%3,width=dims[u],height=dims[v],planeCount=dims[axis],mask=new Int8Array(width*height);
    for(let plane=0;plane<=planeCount;plane++){
      for(let j=0;j<height;j++)for(let i=0;i<width;i++){
        const low=axis===0?(plane-1)+dims[0]*(i+dims[1]*j):axis===1?j+dims[0]*((plane-1)+dims[1]*i):i+dims[0]*(j+dims[1]*(plane-1));
        const high=low+(axis===0?1:axis===1?dims[0]:dims[0]*dims[1]);
        const a=plane>0&&(removal[low]===retained||(removal[low]>=firstTick&&removal[low]>cutoff)),b=plane<planeCount&&(removal[high]===retained||(removal[high]>=firstTick&&removal[high]>cutoff));mask[i+width*j]=a===b?0:a?1:-1;
      }
      for(let j=0;j<height;j++)for(let i=0;i<width;){const sign=mask[i+width*j];if(!sign){i++;continue;}let run=1;while(i+run<width&&mask[i+run+width*j]===sign)run++;let rows=1,extend=true;while(j+rows<height&&extend){for(let k=0;k<run;k++)if(mask[i+k+width*(j+rows)]!==sign){extend=false;break;}if(extend)rows++;}for(let yy=0;yy<rows;yy++)for(let xx=0;xx<run;xx++)mask[i+xx+width*(j+yy)]=0;
        const p=[0,0,0],p1=[0,0,0],p2=[0,0,0],p3=[0,0,0];p[axis]=p1[axis]=p2[axis]=p3[axis]=plane;p[u]=p3[u]=i;p1[u]=p2[u]=i+run;p[v]=p1[v]=j;p2[v]=p3[v]=j+rows;
        const corners=sign>0?[p,p1,p2,p,p2,p3]:[p,p3,p2,p,p2,p1],normal=[0,0,0];normal[axis]=sign;
        for(const c of corners){positions.push(origin[0]+c[0]*pitch,origin[1]+c[1]*pitch,origin[2]+c[2]*pitch);normals.push(normal[0],normal[1],normal[2]);}i+=run;
      }
    }
  }
  return {positions:new Float32Array(positions),normals:new Float32Array(normals)};
}

/** Chunk-local greedy surfaces, indexed by removal tick for sparse seeking. */
export function createIncrementalRemovalSurface(removal: Uint16Array|Uint32Array, shape: readonly number[], pitch: number, origin: readonly number[], retained: number, firstTick: number, chunkSize = 32): {build(cutoff:number,freshStart?:number,freshEnd?:number): {positions:Float32Array;normals:Float32Array;colors:Float32Array}; clear():void} {
  if (!Number.isInteger(chunkSize) || chunkSize < 1) throw new RangeError('Invalid mesh chunk size');
  const dims=shape.map(Math.floor), count=dims[0]*dims[1]*dims[2];
  if (dims.length!==3 || dims.some(d=>!Number.isSafeInteger(d)||d<1) || !Number.isSafeInteger(count) || count !== removal.length || origin.length!==3 || !(pitch>0)) throw new RangeError('Invalid voxel field dimensions');
  const counts=dims.map(d=>Math.ceil(d/chunkSize)), chunkCount=counts[0]*counts[1]*counts[2];
  const chunkId=(x:number,y:number,z:number)=>x+counts[0]*(y+counts[1]*z);
  const bins=new Map<number, Set<number>>();
  for(let z=0;z<dims[2];z++)for(let y=0;y<dims[1];y++)for(let x=0;x<dims[0];x++){
    const value=removal[x+dims[0]*(y+dims[1]*z)];
    if(value===retained || value<firstTick) continue;
    const id=chunkId(Math.floor(x/chunkSize),Math.floor(y/chunkSize),Math.floor(z/chunkSize));
    let set=bins.get(value); if(!set){set=new Set<number>();bins.set(value,set);} set.add(id);
    // At a chunk start, the changing cell's lower plane belongs to the
    // preceding chunk. All other affected planes belong to this chunk.
    if(x>0 && x%chunkSize===0)set.add(chunkId(Math.floor(x/chunkSize)-1,Math.floor(y/chunkSize),Math.floor(z/chunkSize)));
    if(y>0 && y%chunkSize===0)set.add(chunkId(Math.floor(x/chunkSize),Math.floor(y/chunkSize)-1,Math.floor(z/chunkSize)));
    if(z>0 && z%chunkSize===0)set.add(chunkId(Math.floor(x/chunkSize),Math.floor(y/chunkSize),Math.floor(z/chunkSize)-1));
  }
  const ticks=[...bins.keys()].sort((a,b)=>a-b), chunks=new Array<{positions:Float32Array;normals:Float32Array;colors:Float32Array}>(chunkCount);
  const meshChunk=(id:number,cutoff:number,freshStart:number,freshEnd:number)=>{
    const cz=Math.floor(id/(counts[0]*counts[1])),cy=Math.floor(id/counts[0])%counts[1],cx=id%counts[0];
    const starts=[cx,cy,cz].map(v=>v*chunkSize),ends=starts.map((s,a)=>Math.min(s+chunkSize,dims[a]));
    const positions:number[]=[],normals:number[]=[],colors:number[]=[];
    for(let axis=0;axis<3;axis++){
      const u=(axis+1)%3,v=(axis+2)%3,width=ends[u]-starts[u],height=ends[v]-starts[v],mask=new Int8Array(width*height);
      // The lower cell owns an interior plane; plane zero belongs to the first chunk.
      for(let plane=starts[axis]===0?0:starts[axis]+1;plane<=ends[axis];plane++){
        for(let j=0;j<height;j++)for(let i=0;i<width;i++){
          const gu=starts[u]+i,gv=starts[v]+j;
          const low=axis===0?(plane-1)+dims[0]*(gu+dims[1]*gv):axis===1?gv+dims[0]*((plane-1)+dims[1]*gu):gu+dims[0]*(gv+dims[1]*(plane-1));
          const high=low+(axis===0?1:axis===1?dims[0]:dims[0]*dims[1]);
          const ta=plane>0?removal[low]:retained,tb=plane<dims[axis]?removal[high]:retained;
          const a=plane>0&&(ta===retained||(ta>=firstTick&&ta>cutoff)),b=plane<dims[axis]&&(tb===retained||(tb>=firstTick&&tb>cutoff));
          const removed=a?tb:ta,fresh=removed>=freshStart&&removed<=freshEnd&&removed<=cutoff;
          const raw=a?(plane>=dims[axis]||tb<firstTick):(plane<=0||ta<firstTick),shade=raw?3:fresh?2:1;
          mask[i+width*j]=a===b?0:a?shade:-shade;
        }
        for(let j=0;j<height;j++)for(let i=0;i<width;){
          const sign=mask[i+width*j];if(!sign){i++;continue;}
          let run=1;while(i+run<width&&mask[i+run+width*j]===sign)run++;
          let rows=1,extend=true;while(j+rows<height&&extend){for(let k=0;k<run;k++)if(mask[i+k+width*(j+rows)]!==sign){extend=false;break;}if(extend)rows++;}
          for(let yy=0;yy<rows;yy++)for(let xx=0;xx<run;xx++)mask[i+xx+width*(j+yy)]=0;
          const p=[0,0,0],p1=[0,0,0],p2=[0,0,0],p3=[0,0,0];p[axis]=p1[axis]=p2[axis]=p3[axis]=plane;
          p[u]=p3[u]=starts[u]+i;p1[u]=p2[u]=starts[u]+i+run;
          p[v]=p1[v]=starts[v]+j;p2[v]=p3[v]=starts[v]+j+rows;
          const corners=sign>0?[p,p1,p2,p,p2,p3]:[p,p3,p2,p,p2,p1],normal=[0,0,0];normal[axis]=sign>0?1:-1;
          for(const c of corners){positions.push(origin[0]+c[0]*pitch,origin[1]+c[1]*pitch,origin[2]+c[2]*pitch);normals.push(normal[0],normal[1],normal[2]);const kind=Math.abs(sign);/* raw skin of the blank, just cut, cut before */colors.push(kind===3?.84:kind===2?.76:1,kind===3?.66:kind===2?.86:1,kind===3?.42:1);}
          i+=run;
        }
      }
    }
    return {positions:new Float32Array(positions),normals:new Float32Array(normals),colors:new Float32Array(colors)};
  };
  const upper=(value:number)=>{let l=0,h=ticks.length;while(l<h){const m=(l+h)>>>1;if(ticks[m]<=value)l=m+1;else h=m;}return l;};
  let lastCutoff: number|undefined,lastFreshStart:number|undefined,lastFreshEnd:number|undefined,last:{positions:Float32Array;normals:Float32Array;colors:Float32Array}|undefined;
  return {build(cutoff,freshStart=Infinity,freshEnd=-Infinity){
    if(lastCutoff===cutoff&&lastFreshStart===freshStart&&lastFreshEnd===freshEnd&&last)return last;
    const dirty=new Set<number>();
    if(lastCutoff===undefined||lastFreshStart!==freshStart||lastFreshEnd!==freshEnd){for(let id=0;id<chunkCount;id++)dirty.add(id);}
    else for(let i=upper(Math.min(lastCutoff,cutoff));i<upper(Math.max(lastCutoff,cutoff));i++)for(const id of bins.get(ticks[i])!)dirty.add(id);
    for(const id of dirty)chunks[id]=meshChunk(id,cutoff,freshStart,freshEnd);
    let length=0;for(const chunk of chunks)length+=chunk.positions.length;
    const positions=new Float32Array(length),normals=new Float32Array(length),colors=new Float32Array(length);
    let offset=0;for(const chunk of chunks){positions.set(chunk.positions,offset);normals.set(chunk.normals,offset);colors.set(chunk.colors,offset);offset+=chunk.positions.length;}
    last={positions,normals,colors};lastCutoff=cutoff;lastFreshStart=freshStart;lastFreshEnd=freshEnd;return last;
  },clear(){chunks.fill(undefined as unknown as {positions:Float32Array;normals:Float32Array;colors:Float32Array});last=undefined;lastCutoff=undefined;}};
}

export function createRemovalSurfaceWorker(onSurface:(positions:Float32Array,normals:Float32Array,tick:number,colors:Float32Array,revision:number)=>void): {initialize(removal:Uint16Array|Uint32Array,shape:number[],pitch:number,origin:number[],cutoff:number,retained:number,firstTick:number):void;setCutoff(cutoff:number,freshStart?:number,freshEnd?:number):number;dispose():void} {
  const build=buildRemovalSurface.toString(), cache=createIncrementalRemovalSurface.toString();
  const source=`const buildRemovalSurface=${build};const createIncrementalRemovalSurface=${cache};let removal,shape,pitch,origin,retained,firstTick,mesher,busy=false,latest=-1,freshStart=Infinity,freshEnd=-Infinity,revision=0;onmessage=e=>{const d=e.data;if(d.type==='init'){removal=d.bits===16?new Uint16Array(d.buffer):new Uint32Array(d.buffer);shape=d.shape;pitch=d.pitch;origin=d.origin;retained=d.retained;firstTick=d.firstTick;mesher=createIncrementalRemovalSurface(removal,shape,pitch,origin,retained,firstTick);latest=d.cutoff;revision=d.revision;run();}else{latest=d.cutoff;freshStart=d.freshStart;freshEnd=d.freshEnd;revision=d.revision;if(removal&&!busy)run();}};function run(){if(busy||!mesher)return;busy=true;const tick=latest,rev=revision,s=mesher.build(tick,freshStart,freshEnd),positions=s.positions.slice(),normals=s.normals.slice(),colors=s.colors.slice();postMessage({tick,revision:rev,positions:positions.buffer,normals:normals.buffer,colors:colors.buffer},[positions.buffer,normals.buffer,colors.buffer]);busy=false;if(latest!==tick||revision!==rev)run();}`;
  const url=URL.createObjectURL(new Blob([source],{type:'text/javascript'})),worker=new Worker(url);
  let latest=-1,inFlight=false,revision=0,freshStart=Infinity,freshEnd=-Infinity;
  worker.onmessage=e=>{const tick=e.data?.tick;if(typeof tick!=='number')return;/* While playing, the clock is always ahead: an earlier surface is still right, a later one (after a step back) is not. */if(e.data.revision===revision||tick<=latest)onSurface(new Float32Array(e.data.positions),new Float32Array(e.data.normals),tick,new Float32Array(e.data.colors),revision);inFlight=false;if(e.data.revision!==revision){inFlight=true;worker.postMessage({type:'cutoff',cutoff:latest,freshStart,freshEnd,revision});}};
  return {initialize(removal,shape,pitch,origin,cutoff,retained,firstTick){latest=cutoff;inFlight=true;worker.postMessage({type:'init',buffer:removal.buffer,bits:removal instanceof Uint16Array?16:32,shape,pitch,origin,cutoff,retained,firstTick,revision},[removal.buffer]);},setCutoff(cutoff,start=Infinity,end=-Infinity){if(latest===cutoff&&freshStart===start&&freshEnd===end)return revision;latest=cutoff;freshStart=start;freshEnd=end;revision++;if(!inFlight){inFlight=true;worker.postMessage({type:'cutoff',cutoff,freshStart,freshEnd,revision});}return revision;},dispose(){worker.terminate();URL.revokeObjectURL(url);}};
}

export async function decodeRemovalPayload(encoded: string, expected: number, encoding: RemovalEncoding): Promise<Uint16Array|Uint32Array> {
  // Match the producer's bounded grid: 0.2 mm stock can exceed 20 million cells.
  if (!Number.isSafeInteger(expected) || expected < 0 || expected >= 60_000_000) throw new RangeError('Unsupported voxel field size');
  const width = encoding.endsWith('uint16le') ? 2 : 4;
  if (encoding === 'uint16le' || encoding === 'uint32le') {
    const raw = atob(encoded);
    if (raw.length !== expected * width) throw new Error('Voxel field length does not match stock shape');
    const out = width === 2 ? new Uint16Array(expected) : new Uint32Array(expected);
    for (let i = 0; i < expected; i++) {
      const j = i * width;
      out[i] = width === 2 ? raw.charCodeAt(j) | (raw.charCodeAt(j + 1) << 8) :
        (raw.charCodeAt(j) | (raw.charCodeAt(j + 1) << 8) | (raw.charCodeAt(j + 2) << 16) | (raw.charCodeAt(j + 3) << 24)) >>> 0;
    }
    return out;
  }
  if (typeof DecompressionStream === 'undefined') throw new Error('Browser does not support deflate process data');
  const raw = atob(encoded), bytes = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
  const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream('deflate'));
  const decompressed = await new Response(stream).arrayBuffer();
  if (decompressed.byteLength !== expected * width) throw new Error('Decompressed voxel field length does not match stock shape');
  const view = new DataView(decompressed), out:Uint16Array|Uint32Array = width === 2 ? new Uint16Array(expected) : new Uint32Array(expected);
  for (let i = 0; i < expected; i++) out[i] = width === 2 ? view.getUint16(i * 2, true) : view.getUint32(i * 4, true);
  return out;
}

/** Global sample offsets preserve the worker's earliest-removal indices. */
export function operationSampleOffsets(operations: ReadonlyArray<ReplayPath>): number[] {
  let offset = 0;
  return operations.map((operation) => {
    const start = offset;
    offset += operation.path.length;
    return start;
  });
}
