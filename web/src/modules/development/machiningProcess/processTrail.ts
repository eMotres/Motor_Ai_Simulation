import type { RasterWalk } from './processReplay';

type Point = { x:number; y:number; z:number };
/** Straight pieces the cutter tip has to travel, in order. `ends[i]` is the clock value at which piece i is complete. */
export type TrailPieces = { positions:number[]; ends:number[] };
export type Trail = { cut:TrailPieces; recent:TrailPieces; link:TrailPieces; from:number; to:number };
/** Lines closer together than this merge into a solid colour, so only every n-th row stays visible. */
const CLEAR_SPACING_MM=2;

const pieces=():TrailPieces=>({positions:[],ends:[]});
const add=(target:TrailPieces,a:Point,b:Point,end:number)=>{target.positions.push(a.x,a.y,a.z,b.x,b.y,b.z);target.ends.push(end);};

/** Tip trajectory on the depth level that contains `rank`; straight runs are kept as one piece. */
export function rasterTrail(walk:RasterWalk,rank:number):Trail {
  const from=Math.floor(rank/walk.levelSize)*walk.levelSize,to=Math.min(walk.span,from+walk.levelSize);
  const cut=pieces(),recent=pieces(),link=pieces();
  const rows=Math.max(1,walk.primaryRows),spread=Math.floor(walk.levelSize/walk.rowSize)*walk.rowSpacing/rows;
  const every=Math.max(1,Math.round(CLEAR_SPACING_MM/Math.max(spread,1e-6)));
  const stays=(rankAt:number)=>{const visited=Math.floor((rankAt-from)/walk.rowSize);return visited<rows&&visited%every===0;};
  let begin=walk.pointAt(from),last=begin,step:Point|null=null,cutting=false;
  const close=(rankAt:number)=>{if(step)add(!cutting?link:stays(rankAt)?cut:recent,begin,last,rankAt);begin=last;step=null;};
  for(let at=from+1;at<to;at++){
    const next=walk.pointAt(at),move={x:next.x-last.x,y:next.y-last.y,z:next.z-last.z},both=last.cutting&&next.cutting;
    if(!step||both!==cutting||at%walk.rowSize===0||(at-1)%walk.rowSize===0||Math.abs(move.x-step.x)+Math.abs(move.y-step.y)+Math.abs(move.z-step.z)>1e-4)close(at-1);
    step=move;cutting=both;last=next;
  }
  close(to-1);
  return {cut,recent,link,from,to};
}

/** Stored points of an operation without a raster: drills, taps, turning. */
export function pathTrail(path:readonly (Point&{kind?:string})[],clockAt:(index:number)=>number):Trail {
  const cut=pieces(),link=pieces();
  for(let i=1;i<path.length;i++)add(path[i].kind==='rapid'?link:cut,path[i-1],path[i],clockAt(i));
  return {cut,recent:pieces(),link,from:-Infinity,to:Infinity};
}

/** Number of pieces finished at this clock value. */
export function finishedPieces(ends:readonly number[],clock:number):number {
  let low=0,high=ends.length;while(low<high){const mid=(low+high)>>>1;if(ends[mid]<=clock)low=mid+1;else high=mid;}return low;
}
