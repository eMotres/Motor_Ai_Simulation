/** Multiples of the normal playback, which shows the whole process in about 45 seconds. */
export const PLAYBACK_SPEEDS:readonly number[]=[0.5,1,2,4,8,16];

export type TimedOperation = { setup_index:number; cutting_minutes:number; total_minutes?:number|null; removed_cells?:number|null; removed_volume_mm3?:number|null };

export function playableOperations<T extends TimedOperation>(operations:readonly T[]):T[] {
  return operations.filter(op=>!(op.cutting_minutes<0.02 && ((op.removed_cells===0&&(op.removed_volume_mm3==null||op.removed_volume_mm3===0))||(op.removed_cells==null&&op.removed_volume_mm3===0))));
}

export function processTimeline<T extends TimedOperation>(operations:readonly T[],speed:number|'auto'='auto') {
  const entries=playableOperations(operations);
  const turns:number[]=entries.map((op,i)=>i>0&&op.setup_index!==entries[i-1].setup_index?1:0);
  const raw:number[]=entries.map(op=>Math.max(0.01,op.cutting_minutes||op.total_minutes||0.01)*60);
  const factor=speed==='auto'?raw.reduce((a,b)=>a+b,0)/Math.max(1,45-turns.reduce((a,b)=>a+b,0)):speed;
  const durations=raw.map(seconds=>seconds/Math.max(.001,factor));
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
  return {entries,durations,turns,total,marks,locate};
}
