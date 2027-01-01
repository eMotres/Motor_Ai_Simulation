/** Order of the tool list: mills by diameter, then drills, taps and everything else. */
const GROUPS=[/square|long_reach|bull_nose|ball_nose|chamfer|mill/,/drill/,/tap|thread/,/./];
const group=(kind:string|undefined)=>{const index=GROUPS.findIndex(pattern=>pattern.test(kind??''));return index<0?GROUPS.length:index;};
export function sortedCutters<C extends {kind?:string;diameter_mm?:number;tool:string}>(cutters:readonly C[]):C[] {
  return [...cutters].sort((a,b)=>group(a.kind)-group(b.kind)||(a.diameter_mm??0)-(b.diameter_mm??0)||a.tool.localeCompare(b.tool));
}
