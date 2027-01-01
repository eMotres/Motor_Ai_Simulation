export interface Interval { low?: number; nominal?: number; high?: number }
export interface PartVerdict { verdict?: string; issue_count?: number }
export function worst(v?: Interval | null): string { const n = v?.high ?? v?.nominal; return typeof n === 'number' && Number.isFinite(n) ? n.toFixed(1) : '—'; }
export function nominal(v?: Interval | null): string { const n = v?.nominal ?? v?.high ?? v?.low; return typeof n === 'number' && Number.isFinite(n) ? n.toFixed(1) : '—'; }
export function operationMinutes(v?: Interval | null): string { const n=v?.nominal ?? v?.high ?? v?.low; return typeof n === 'number' && n>0 && n<.05 ? '<0.1' : nominal(v); }
export type ToolBreakdown = { total: number; rough?: number; finish?: number };
export function toolBreakdown(total: unknown, rough: unknown, finish: unknown): ToolBreakdown | null {
  if (typeof total !== 'number' || !Number.isFinite(total)) return null;
  const result: ToolBreakdown = { total };
  if (typeof rough === 'number' && Number.isFinite(rough)) result.rough = rough;
  if (typeof finish === 'number' && Number.isFinite(finish)) result.finish = finish;
  return result;
}
export function routeToolBreakdown(route: { totals?: { tool_count?: number; rough_tool_count?: number; finish_tool_count?: number }; operations?: Array<{tool?: string|null; stage?: string; tool_slots?: string[]}> }): ToolBreakdown | null {
  const total = route.totals?.tool_count;
  if (typeof total !== 'number' || !Number.isFinite(total)) return null;
  const counts = toolBreakdown(total, route.totals?.rough_tool_count, route.totals?.finish_tool_count);
  if (counts?.rough !== undefined && counts.finish !== undefined) return counts;
  if (!route.operations?.length || route.operations.some(op => !['rough', 'finish', 'other'].includes(op.stage ?? ''))) return { total };
  const rough = new Set<string>(), finish = new Set<string>();
  for (const op of route.operations ?? []) {
    for (const slot of op.tool_slots ?? (op.tool ? [op.tool] : [])) {
      if (op.stage === 'rough') rough.add(slot);
      if (op.stage === 'finish') finish.add(slot);
    }
  }
  return { total, rough: rough.size, finish: finish.size };
}
export function estimateForDisplay(estimate?: {minutes?:Interval|null; estimated_operations_minutes?:Interval|null; owner_cost?:{total?:Interval|null}; estimated_operations_cost?:Interval|null; route_complete?:boolean; without_teeth?:boolean}) {
  const partial = estimate?.route_complete === false || estimate?.without_teeth === true;
  return {minutes: nominal(estimate?.minutes ?? estimate?.estimated_operations_minutes), cost: partial ? estimate?.estimated_operations_cost ?? estimate?.owner_cost?.total : estimate?.owner_cost?.total, partial};
}
export function visibleOperations<T extends {minutes?:Interval|null; included?:boolean; required?:boolean; time_source?:string; type?:string}>(route: ReadonlyArray<T>): T[] { return route.filter((op) => (op.time_source === 'unestimated' && (op.required || ['threading','drilling','gear_cutting','od_grooving','id_grooving'].includes(op.type ?? ''))) || (op.included !== false && (op.minutes?.nominal ?? op.minutes?.high ?? op.minutes?.low ?? 0) > 0)); }
export interface SceneColour {role:string; color:string; smallCutter?:boolean; severity?:string}
export function sceneLegendItems(items:ReadonlyArray<SceneColour>):Array<{key:string;color:string}> {
  const seen=new Set<string>(); const out:Array<{key:string;color:string}>=[];
  for(const item of items){
    const key=item.role==='part'?'partSurface':item.role==='region'?(item.smallCutter?'smallCutterRegion':'machinedRegion'):
      item.role==='remaining'?'problemRegion':item.role==='remaining_review'?'reviewRegion':item.role==='issue_marker'?
      (['refuse','blocked','owner_restriction'].includes(item.severity??'')?'problemRegion':['info','note'].includes(item.severity??'')?'otherMarker':'reviewRegion'):null;
    if(!key) continue;
    const unique=`${key}:${item.color}`;
    if(!seen.has(unique)){seen.add(unique);out.push({key,color:item.color});}
  }
  return out;
}
export function combineAdjacentOperations<T extends {id:string; title:string; type?:string; setup?:string; tool?:string; regions?:string[]; minutes?:Interval|null; depth_mm?:number|null; side_up?:number[]|null; included?:boolean; required?:boolean; time_source?:string; basis?:{holes?:number; width_mm?:number; depth_mm?:number; diameter_mm?:number; radius_mm?:number}}>(route: ReadonlyArray<T>): Array<T & {sourceIds:string[]; operationCount:number; holeCount:number}> {
  const out: Array<T & {sourceIds:string[]; operationCount:number; holeCount:number}> = [];
  for (const op of route) {
    const previous = out[out.length - 1];
    const same = previous && previous.type === op.type && previous.setup === op.setup && previous.tool === op.tool && previous.title === op.title &&
      previous.depth_mm === op.depth_mm && JSON.stringify(previous.side_up??null)===JSON.stringify(op.side_up??null) &&
      previous.basis?.width_mm===op.basis?.width_mm && previous.basis?.depth_mm===op.basis?.depth_mm &&
      previous.basis?.diameter_mm===op.basis?.diameter_mm && previous.basis?.radius_mm===op.basis?.radius_mm &&
      previous.included === op.included && previous.required === op.required && previous.time_source === op.time_source &&
      Boolean(previous.minutes)===Boolean(op.minutes);
    const holes=op.type==='drilling' ? Math.max(1,op.basis?.holes??1) : 0;
    if (!same) { out.push({ ...op, sourceIds: [op.id], operationCount:1, holeCount:holes }); continue; }
    previous.sourceIds.push(op.id); previous.operationCount++; previous.holeCount+=holes;
    previous.regions = [...(previous.regions ?? []), ...(op.regions ?? [])];
    if(previous.minutes && op.minutes) previous.minutes={
      low:previous.minutes.low!==undefined && op.minutes.low!==undefined?previous.minutes.low+op.minutes.low:undefined,
      nominal:previous.minutes.nominal!==undefined && op.minutes.nominal!==undefined?previous.minutes.nominal+op.minutes.nominal:undefined,
      high:previous.minutes.high!==undefined && op.minutes.high!==undefined?previous.minutes.high+op.minutes.high:undefined};
  }
  return out;
}
export function toolName(raw?: string, labels: {drill?:string; endMill?:string; turningTool?:string; countersink?:string; tap?:string; groovingBlade?:string; internalGroovingTool?:string; externalGroovingTool?:string} = {}): string {
  if (!raw) return '—';
  if (/, D[0-9]/.test(raw)) return raw;
  const size=raw.match(/(?:DRILL|END_MILL|MILL)[_ ]?(?:D)?(\d+(?:\.\d+)?)/i)?.[1];
  const bullnose=raw.match(/^D(\d+(?:\.\d+)?)_R(\d+(?:\.\d+)?)_BULL$/i);
  if (bullnose) return `${labels.endMill ?? 'End mill'} ${bullnose[1]} mm / R${bullnose[2]}`;
  const diameter=raw.match(/^D(\d+(?:\.\d+)?)(?:\/R(\d+(?:\.\d+)?))?$/i);
  if (diameter) return `${labels.endMill ?? 'End mill'} ${diameter[1]} mm${diameter[2] ? ` / R${diameter[2]}` : ''}`;
  if (/DRILL/i.test(raw)) return size ? `${labels.drill ?? 'Drill'} ${size} mm` : labels.drill ?? 'Drill';
  if (/END_MILL|MILL/i.test(raw)) return size ? `${labels.endMill ?? 'End mill'} ${size} mm` : labels.endMill ?? 'End mill';
  if (/TURN_OD|BORING_BAR|TURNING/i.test(raw)) return labels.turningTool ?? 'Turning tool';
  if (/^CSINK/i.test(raw)) return `${labels.countersink ?? 'Countersink'}${raw.match(/^CSINK(\d+)/i)?.[1] ? ` ${raw.match(/^CSINK(\d+)/i)?.[1]}°` : ''}`;
  if (/^TAP[_ ]/i.test(raw)) return `${labels.tap ?? 'Tap'} ${raw.replace(/^TAP[_ ]/i,'').replace(/_/g,' ')}`;
  if (/^OD_GROOVE_BLADE/i.test(raw)) return labels.groovingBlade ?? 'Grooving blade';
  if (/^INTERNAL_GROOVE_W_MATCH$/i.test(raw)) return labels.internalGroovingTool ?? 'Internal grooving tool';
  if (/^EXTERNAL_GROOVE_W_MATCH$/i.test(raw)) return labels.externalGroovingTool ?? 'External grooving tool';
  return raw.replace(/_/g,' ');
}
export function setupName(raw?:string, label='Setup'):string { const number=raw?.match(/^(?:S|T|SETUP[_ ]?)(\d+)$/i)?.[1]; return number ? `${label} ${number}` : raw?.replace(/_/g,' ') ?? '—'; }
export function newestFinishedModel<T extends {model_id:string;version:number;display_version?:number;last_finished_version?:number;state:string}>(models:ReadonlyArray<T>, id:string):T|undefined {
  return models.filter((m)=>m.model_id===id && completedVersion(m)!==undefined).sort((a,b)=>(completedVersion(b)??0)-(completedVersion(a)??0))[0] ?? models.find((m)=>m.model_id===id);
}
export function verdictInfo(part: PartVerdict): { kind: 'success'|'warning'|'error'|'unchecked'|'unknown'|'neutral'|'small'; count: number; tool?: string } {
  const raw = part.verdict ?? '';
  const statedCount = raw.match(/(\d+)\s+places?/i)?.[1];
  const count = statedCount === undefined ? part.issue_count ?? 0 : Number(statedCount);
  if (/^(could not be checked|calculation failed)/i.test(raw)) return {kind:'unchecked',count:0};
  if (/^gear: teeth are cut on a gear machine/i.test(raw)) return {kind:'neutral',count:0};
  if (/^(not|cannot)/i.test(raw)) return {kind:'error',count};
  if (/^needs/i.test(raw)) return {kind:'small',count,tool:/^needs a small cutter:/i.test(raw) ? raw.replace(/^needs a small cutter:\s*/i,'') : raw.match(/D\d+(?:\.\d+)?/i)?.[0]};
  if (/^(check|look|gear-cutting process review)/i.test(raw) || count) return {kind:'warning',count};
  if (/^(ready|can be made)/i.test(raw)) return {kind:'success',count:0};
  return {kind:'unknown',count};
}
export interface MachiningIssue {
  tool_requirement?: {diameter_mm:number;reach_mm:number};
  id: number; kind: string; severity?: string; issue_group_key?: string; place_id?: string;
  feature_kind?: string; diameter_mm?: number; closed_ends?: boolean;
  point_mm?: [number,number,number]; feature?: string; location?: string;
  explanation?: string; reason?: string; diagnosis?: string;
}
export function notCheckedGroups(issues:ReadonlyArray<MachiningIssue>):Array<{key:string;count:number}> {
  const counts=new Map<string,number>();
  for(const item of issues){
    const reason=(item.reason ?? '').toLowerCase();
    const key=item.kind==='design_hole_unmatched'?'notCheckedHole':item.kind==='thread_process_unresolved'?'notCheckedThread':reason.includes('reporting floor')?'notCheckedSmall':reason.includes('sample')?'notCheckedSample':'notCheckedGeometry';
    counts.set(key,(counts.get(key)??0)+1);
  }
  return [...counts].map(([key,count])=>({key,count}));
}
export interface IssueGroup { key: string; issues: MachiningIssue[]; count: number; severity: string; feature_kind?: string; diameter_mm?: number; closed_ends?: boolean; point_mm?: [number,number,number] }
export function groupMachiningIssues(issues: ReadonlyArray<MachiningIssue>): IssueGroup[] {
  const grouped = new Map<string, IssueGroup>();
  for (const issue of issues) {
    const key = issue.issue_group_key
      ? `${issue.issue_group_key}|${issue.feature_kind ?? issue.kind}|${issue.diameter_mm ?? ''}|${issue.closed_ends ?? ''}|${issue.severity ?? ''}`
      : `issue:${issue.id}`;
    let group = grouped.get(key);
    if (!group) {
      group = {key, issues: [], count: 0, severity: issue.severity ?? 'check', feature_kind: issue.feature_kind,
        diameter_mm: issue.diameter_mm, closed_ends: issue.closed_ends, point_mm: issue.point_mm};
      grouped.set(key, group);
    }
    group.issues.push(issue);
  }
  for (const group of grouped.values()) group.count = new Set(group.issues.map((issue) => issue.place_id ?? `issue:${issue.id}`)).size;
  return [...grouped.values()].sort((a,b) => {
    const rank = (severity:string) => ['refuse','blocked','owner_restriction'].includes(severity) ? 0 : severity === 'check' ? 1 : 2;
    return rank(a.severity)-rank(b.severity) || a.issues[0].id-b.issues[0].id;
  });
}
export function aggregateMachiningVerdicts(parts: ReadonlyArray<PartVerdict>): { verdict: 'cannot'|'warning'|'neutral'|'small'|'unchecked'|'can'; issues: number } {
  const info = parts.map(verdictInfo);
  const issues = info.reduce((sum, item) => sum + (item.kind === 'warning' || item.kind === 'error' ? Math.max(1, item.count) : 0), 0);
  if (info.some((item) => item.kind === 'error')) return {verdict:'cannot',issues};
  if (info.some((item) => item.kind === 'warning' || item.kind === 'unknown')) return {verdict:'warning',issues};
  if (info.some((item) => item.kind === 'unchecked')) return {verdict:'unchecked',issues};
  if (info.some((item) => item.kind === 'small')) return {verdict:'small',issues};
  if (info.some((item) => item.kind === 'neutral')) return {verdict:'neutral',issues};
  return {verdict:'can',issues};
}
export function completedVersion(model:{version:number;display_version?:number;last_finished_version?:number;state:string}):number|undefined { return model.display_version ?? model.last_finished_version ?? (model.state==='ready' ? model.version : undefined); }
export function regionNames(route:ReadonlyArray<{id:string;regions?:string[]}>,id:string|null):Set<string> { const ids = new Set((id ?? '').split(',').filter(Boolean)); return new Set(route.filter((op) => ids.has(op.id)).flatMap((op) => op.regions?.map((r)=>`region:${r}`) ?? [])); }
export function toggleOperationSelection(current:string|null,sourceIds:ReadonlyArray<string>):string|null { const joined=sourceIds.join(','); return joined===current?null:joined; }
export function operationForRegion(route:ReadonlyArray<{id:string;regions?:string[]}>,region:string):string|null {return route.find((op)=>op.regions?.includes(region))?.id??null;}
export function indexedDrillingTitle(op:{title:string;type?:string;included?:boolean;side_up?:number[]|null},stockVariant?:string,stockAxis?:number[]|null,label='4th-axis indexing / live tools'):string {
  if (stockVariant!=='round_turn_mill' || op.type!=='drilling' || op.included===false || /4th.axis|live tools/i.test(op.title)) return op.title;
  const unit=(values?:number[]|null):number[]|null=>{
    if (!Array.isArray(values) || values.length!==3 || !values.every((v)=>typeof v==='number' && Number.isFinite(v))) return null;
    const length=Math.hypot(...values);
    return length>1e-9 ? values.map((v)=>v/length) : null;
  };
  const side=unit(op.side_up), axis=unit(stockAxis===undefined?[0,0,1]:stockAxis);
  if (!side || !axis || Math.abs(side.reduce((sum,v,i)=>sum+v*axis[i],0))>=.05) return op.title;
  return `${op.title} — ${label}`;
}
export function machiningReasonKey(raw?: string, state?: string): string {
  if (state === 'too_large') return 'reasonTooLarge';
  const value = (raw ?? '').toLowerCase();
  if (value.includes('timeout') || value.includes('timed_out') || /exceeded \d+ seconds/.test(value)) return 'reasonTimeout';
  if (value.includes('memory') || value.includes('out of') || value.includes('oom') || value.includes('exceeded 4 gib')) return 'reasonMemory';
  if (value.includes('material')) return 'reasonMaterial';
  if (value.includes('no_selected_parts') || value.includes('no parts') || value.includes('no_parts') || value.includes('no machined components')) return 'reasonParts';
  if (value.includes('model source') || value.includes('step is not available')) return 'reasonSource';
  return 'unknownReason';
}


export type SmallCutterExplanation = { diameter_mm: number; kind: string; radius_mm?: number | null; z_mm: number; count: number };
export function smallCutterLines(rows: SmallCutterExplanation[], t: (key:string, vars?:Record<string,unknown>)=>string): string[] {
  return rows.map(row => t('machining.smallCutterPlace', {
    diameter:row.diameter_mm, count:row.count,
    place:t(`machining.smallPlace_${['bore','half_round_notch','inner_corner'].includes(row.kind)?row.kind:'recess'}${row.count===1?'_one':''}`),
    radius:row.radius_mm == null ? '' : `R${Number(row.radius_mm.toFixed(3))}, `,
    z:Number(row.z_mm.toFixed(3)),
  }));
}
