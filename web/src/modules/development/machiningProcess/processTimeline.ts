/** Multiples of the real machine time: 1 shows the cutter at the calculated feed. */
export const PLAYBACK_SPEEDS:readonly number[]=[0.5,1,2,4,8];
export const playbackSpeed=(value:unknown)=>PLAYBACK_SPEEDS.find(s=>s===value)??1;
export const clockText=(seconds:number)=>`${Math.floor(Math.max(0,Math.round(seconds))/60)}:${String(Math.max(0,Math.round(seconds))%60).padStart(2,'0')}`;

export type TimedOperation = { setup_index:number; cutting_minutes:number; total_minutes?:number|null; removed_cells?:number|null; removed_volume_mm3?:number|null };

export function playableOperations<T extends TimedOperation>(operations:readonly T[]):T[] {
  return operations.filter(op=>!(op.cutting_minutes<0.02 && ((op.removed_cells===0&&(op.removed_volume_mm3==null||op.removed_volume_mm3===0))||(op.removed_cells==null&&op.removed_volume_mm3===0))));
}

/** One unit of the clock is one second of cutting; a change of setup takes one second of its own. */
export function processTimeline<T extends TimedOperation>(operations:readonly T[],clockSeconds?:(op:T)=>number|undefined) {
  const entries=clockSeconds?operations.filter(op=>clockSeconds(op)!==undefined||playableOperations([op]).length):playableOperations(operations);
  const turns:number[]=entries.map((op,i)=>i>0&&op.setup_index!==entries[i-1].setup_index?1:0);
  const durations:number[]=entries.map(op=>clockSeconds?.(op)??Math.max(.0001,op.total_minutes??op.cutting_minutes??.01)*60);
  const total=durations.reduce((a,b)=>a+b,0)+turns.reduce((a,b)=>a+b,0);
  const marks:number[]=[];let elapsed=0;
  for(let i=0;i<entries.length;i++){elapsed+=turns[i];marks.push(total?elapsed/total:0);elapsed+=durations[i];}
  function locate(fraction:number){
    const time=Math.max(0,Math.min(1,fraction))*total;let start=0;
    for(let i=0;i<entries.length;i++){
      const turnEnd=start+turns[i],end=turnEnd+durations[i];
      if(time+1e-8<end||i===entries.length-1)return {index:i,local:Math.max(0,Math.min(1,(time-turnEnd)/durations[i])),turn:turns[i]?Math.max(0,Math.min(1,(time-start)/turns[i])):1};
      start=end;
    }
    return {index:0,local:0,turn:1};
  }
  /** Cutting runs at the chosen multiple; a setup change always takes one second on the screen. */
  function advance(fraction:number,seconds:number,speed:number){
    let time=Math.max(0,Math.min(1,fraction))*total,left=seconds,start=0;
    for(let i=0;i<entries.length&&left>0;i++){
      const turnEnd=start+turns[i],end=turnEnd+durations[i];
      if(time<turnEnd){const step=Math.min(turnEnd-time,left);time+=step;left-=step;}
      if(left>0&&time>=turnEnd&&time<end){const step=Math.min(end-time,left*speed);time+=step;left-=step/speed;}
      start=end;
    }
    return total?Math.min(1,left>1e-9?1:time/total):1;
  }
  return {entries,durations,turns,total,marks,locate,advance};
}

/** Retained across an effect restart, so changing speed cannot restart the initial hold. */
export function playbackDelta(state:{last:number|null},now:number,initialHoldMs=0):number {
  if(state.last===null)state.last=now+initialHoldMs;
  const dt=Math.max(0,now-state.last)/1000;state.last=Math.max(state.last,now);return dt;
}
