import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { machiningText } from '../machiningText.ts';
import { aggregateMachiningVerdicts, combineAdjacentOperations, completedVersion, estimateForDisplay, groupMachiningIssues, indexedDrillingTitle, machiningReasonKey, newestFinishedModel, nominal, notCheckedGroups, operationForRegion, operationMinutes, regionNames, sceneLegendItems, setupName, toggleOperationSelection, toolName, verdictInfo, visibleOperations, worst } from '../machiningLogic.ts';
import { BufferGeometry, EdgesGeometry, Float32BufferAttribute } from 'three';
import { startMachiningVerdictPoll } from '../machiningVerdictPoll.ts';

const en = JSON.parse(readFileSync(new URL('../../../locales/en/development.json',import.meta.url),'utf8')).machining;
const zh = JSON.parse(readFileSync(new URL('../../../locales/zh-CN/development.json',import.meta.url),'utf8')).machining;
const fallback = (key, vars) => (en[key.split('.')[1]] ?? key).replace(/\{(\w+)\}/g,(_,name)=>String(vars?.[name]??''));

test('machining text covers all four languages and interpolates a version',()=>{
  assert.equal(machiningText('en','beingChecked',{version:38},fallback),'Being checked, version 38');
  assert.match(zh.beingChecked,/\{version\}/);
  assert.match(machiningText('sl-SI','beingChecked',{version:38},fallback),/različica 38/);
  assert.match(machiningText('ru-RU','beingChecked',{version:38},fallback),/версия 38/);
  assert.equal(machiningText('sl-SI','legend',undefined,fallback),'Barve');
  assert.equal(machiningText('ru-RU','legend',undefined,fallback),'Цвета');
  assert.equal(machiningText('sl-SI','internalGroovingDimensions',{width:1.2,depth:.8},fallback),'Notranji obodni utor, širina 1.2 mm × globina 0.8 mm');
  assert.equal(machiningText('ru-RU','internalGroovingDimensions',{width:1.2,depth:.8},fallback),'Внутренняя кольцевая канавка, ширина 1.2 мм × глубина 0.8 мм');
  for (const key of Object.keys(en)) assert.ok(zh[key],`zh-CN missing ${key}`);
});

test('verdict, time and retention follow a finished result',()=>{
  assert.deepEqual(verdictInfo({verdict:'Look here: 4 places'}),{kind:'warning',count:4});
  assert.equal(verdictInfo({verdict:'unknown'}).kind,'unknown');
  assert.equal(verdictInfo({verdict:'Cannot be made: 3 places'}).kind,'error');
  assert.deepEqual(verdictInfo({verdict:'Cannot be made: 3 places',issue_count:5}),{kind:'error',count:3});
  assert.deepEqual(verdictInfo({verdict:'Gear: teeth are cut on a gear machine, not checked here',issue_count:15}),{kind:'neutral',count:0});
  assert.deepEqual(verdictInfo({verdict:'Could not be checked: calculation failed',issue_count:1}),{kind:'unchecked',count:0});
  assert.deepEqual(verdictInfo({verdict:'Needs a small cutter: D2'}),{kind:'small',count:0,tool:'D2'});
  assert.equal(worst({low:7,nominal:10,high:17}),'17.0');
  assert.equal(worst(null),'—');
  assert.equal(completedVersion({version:38,last_finished_version:37,state:'running'}),37);
  assert.equal(completedVersion({version:38,display_version:38,last_finished_version:37,state:'failed'}),38);
});

test('neutral gear headline keeps retained non-tooth findings visible',()=>{
  const groups = groupMachiningIssues([
    {id: 1, kind: 'gear_tooth', severity: 'gear'},
    {id: 2, kind: 'pin groove', feature_kind: 'pin_groove', diameter_mm: 2, closed_ends: true, severity: 'refuse', issue_group_key: 'pin'},
  ]);
  assert.equal(verdictInfo({verdict:'Gear: teeth are cut on a gear machine, not checked here'}).kind, 'neutral');
  assert.equal(groups.length, 2);
  assert.ok(groups.some((group) => group.feature_kind === 'pin_groove'));
  const page = readFileSync(new URL('../components/ProjectMachining.tsx', import.meta.url), 'utf8');
  assert.match(page, /setSelectedIssue\(group\.key\)/);
  assert.match(page, /names\.add\(`issue_\$\{issue\.id\}`\)/);
  assert.match(page, /estimated_operations_cost/);
  assert.match(page, /retainedIssues/);
  assert.match(page, /remainingMaterial/);
  assert.match(page, /sharpInsideCorner/);
  assert.match(page, /<Tooltip key=\{group\.key\} title=\{group\.issues/);
});

test('real place groups count places and preserve every marker',()=>{
  const groups = groupMachiningIssues([
    {id:3,kind:'sharp_concave_edge',issue_group_key:'closed_D2',place_id:'groove_a',feature_kind:'pin_groove',diameter_mm:2,closed_ends:true,severity:'refuse'},
    {id:8,kind:'sharp_concave_edge',issue_group_key:'closed_D2',place_id:'groove_a',feature_kind:'pin_groove',diameter_mm:2,closed_ends:true,severity:'refuse'},
    {id:12,kind:'sharp_concave_edge',issue_group_key:'closed_D2',place_id:'groove_b',feature_kind:'pin_groove',diameter_mm:2,closed_ends:true,severity:'refuse'},
  ]);
  assert.equal(groups.length,1);
  assert.equal(groups[0].count,2);
  assert.deepEqual(groups[0].issues.map((issue)=>issue.id),[3,8,12]);
});

test('model chip uses the worst part verdict, never green for gears or failed checks',()=>{
  const can={verdict:'Can be made'};
  const gear={verdict:'Gear: teeth are cut on a gear machine, not checked here'};
  const warning={verdict:'Look here: 2 places'};
  const hard={verdict:'Cannot be made: 1 place'};
  const failed={verdict:'Could not be checked: calculation failed'};
  assert.deepEqual(aggregateMachiningVerdicts([can,gear]),{verdict:'neutral',issues:0});
  assert.deepEqual(aggregateMachiningVerdicts([can,gear,warning]),{verdict:'warning',issues:2});
  assert.deepEqual(aggregateMachiningVerdicts([can,gear,warning,hard]),{verdict:'cannot',issues:3});
  assert.deepEqual(aggregateMachiningVerdicts([can,failed]),{verdict:'unchecked',issues:0});
  assert.deepEqual(aggregateMachiningVerdicts([can,{verdict:'Needs a small cutter: D2'}]),{verdict:'small',issues:0});
  assert.equal(aggregateMachiningVerdicts([{verdict:'unknown'}]).verdict,'warning');
});

test('one version polls at 60 seconds, pauses hidden and stops on every terminal response', async()=>{
  for (const final of [
    {state:'ready',parts:[{verdict:'Can be made'}]}, {state:'failed'},
    {state:'too_large'}, {state:'no_parts',parts:[]}, {state:'running',parts:[]},
  ]) {
    let time=0, hidden=false, listener=()=>{}, calls=0;
    const timers=new Map(); let id=0;
    const schedule=(fn,delay)=>{timers.set(++id,{fn,at:time+delay});return id;};
    const cancel=(handle)=>timers.delete(handle);
    const advance=async (ms)=>{time+=ms; for(const [key,item] of [...timers]) if(item.at<=time){timers.delete(key);item.fn();} await Promise.resolve(); await Promise.resolve();};
    const stop=startMachiningVerdictPoll(7,async()=>({version:7,...(++calls===1?{state:'waiting'}:final)}),()=>{},()=>!hidden,(fn)=>{listener=fn;return()=>{listener=()=>{};}},schedule,cancel,()=>time);
    await advance(0); assert.equal(calls,1);
    hidden=true;listener(); await advance(30000);
    hidden=false;listener(); await advance(0); assert.equal(calls,1,'visibility does not force an early repeat');
    await advance(30000); assert.equal(calls,2);
    hidden=true;listener(); hidden=false;listener(); await advance(120000);
    assert.equal(calls,2,'terminal state does not restart after visibility changes');
    stop();
  }
});

test('machining page keeps every part in one list and marks missing material',()=>{
  const page=readFileSync(new URL('../components/ProjectMachining.tsx',import.meta.url),'utf8');
  assert.match(page,/\(model\?\.parts \?\? \[\]\)\.map/);
  assert.match(page,/!p\.machined \? t\('machining\.notChecked'\)/);
  assert.match(page,/summary\?\.machined && model\?\.state !== 'no_parts' && recordKey ===/);
  assert.match(page,/summary\?\.machined, summary\?\.state\]/);
  assert.match(page,/m\.parts\.find\(\(p\) => p\.machined\)\?\.id \?\? m\.parts\[0\]\?\.id/);
  assert.match(page,/!summary\.material_given/);
  assert.match(page,/patch\.material !== undefined \? Boolean\(patch\.material\.trim\(\)\)/);
  assert.match(page,/model\.state === 'no_parts'/);
  assert.match(page,/estimateForDisplay\(visibleRecord\?\.estimate\)/);
  assert.match(page,/setInterval\(\(\) => void refresh\(\), 15000\)/);
  // A part without a material is not checked until one is given.
  assert.equal(en.materialNotGiven,'Material?');
  assert.match(page,/summary\.material_assumed \? 'machining\.materialAssumed'/);
  assert.match(en.materialAssumed,/aluminium/);
  assert.ok(zh.materialNotGiven);
});

test('late response from an old version is discarded after cleanup', async()=>{
  let resolve;
  const pending=new Promise((done)=>{resolve=done;});
  const received=[];
  const stop=startMachiningVerdictPoll(7,()=>pending,(value)=>received.push(value),()=>true,()=>()=>{});
  stop(); resolve({version:7,state:'ready',parts:[{}]}); await pending; await Promise.resolve();
  assert.deepEqual(received,[]);
});

test('hidden opening, one outstanding request, pending parts and failures', async()=>{
  let hidden=true, listener=()=>{}, resolve, calls=0, due;
  const pending=new Promise((done)=>{resolve=done;});
  const stop=startMachiningVerdictPoll(8,()=>{calls++;return calls===1?pending:Promise.resolve({version:8,state:'running',parts:[{}]});},()=>{},()=>!hidden,(fn)=>{listener=fn;return()=>{};},(fn)=>{due=fn;return 1;},()=>{});
  assert.equal(calls,0);
  hidden=false;listener();listener();assert.equal(calls,1);
  resolve({version:8,state:'waiting'});await pending;await Promise.resolve();
  due();await Promise.resolve();await Promise.resolve();assert.equal(calls,2);
  assert.equal(typeof due,'function','pending with known nonempty parts schedules another check');
  stop();
  assert.equal(machiningReasonKey('Part calculation exceeded 180 seconds'),'reasonTimeout');
  assert.equal(machiningReasonKey('Part calculation exceeded 4 GiB'),'reasonMemory');
  assert.equal(machiningReasonKey('No machined components are selected'),'reasonParts');
  assert.equal(machiningReasonKey('Model source or STEP is not available'),'reasonSource');
  assert.equal(machiningReasonKey(undefined,'too_large'),'reasonTooLarge');
});

test('operation and region links work in both directions',()=>{
  const route=[{id:'O1',regions:['R1','R2']},{id:'O2',regions:['R3']}];
  assert.deepEqual([...regionNames(route,'O1')],['region:R1','region:R2']);
  assert.equal(operationForRegion(route,'R3'),'O2');
  assert.equal(operationForRegion(route,'missing'),null);
});

test('only radial drilling on round stock shows indexed tooling once',()=>{
  const radial={title:'Drill / ream DRILL2',type:'drilling',included:true,side_up:[3,0,0]};
  const label=en.indexedDrilling;
  assert.equal(indexedDrillingTitle(radial,'round_turn_mill',[0,0,2],label),`${radial.title} — ${label}`);
  assert.equal(indexedDrillingTitle(radial,'round_turn_mill',undefined,label),`${radial.title} — ${label}`);
  for (const op of [
    {...radial,side_up:[0,0,1]}, {...radial,side_up:[0,0,0]},
    {...radial,side_up:[Infinity,0,0]}, {...radial,included:false},
    {...radial,type:'milling'}, {...radial,title:'Drill with 4th-axis indexing'},
    {...radial,title:'Drill with live tools'},
  ]) assert.equal(indexedDrillingTitle(op,'round_turn_mill',[0,0,1],label),op.title);
  assert.equal(indexedDrillingTitle(radial,'box_mill',[0,0,1],label),radial.title);
  assert.equal(indexedDrillingTitle(radial,'round_turn_mill',[0,0,0],label),radial.title);
  assert.equal(indexedDrillingTitle(radial,'round_turn_mill',[NaN,0,1],label),radial.title);
  assert.ok(zh.indexedDrilling);
  assert.match(machiningText('sl-SI','indexedDrilling',undefined,fallback),/4\. osjo/);
  assert.match(machiningText('ru-RU','indexedDrilling',undefined,fallback),/4-й осью/);
});

test('nominal partial estimate and plain tool names',()=>{
  const partial={route_complete:false,minutes:null,estimated_operations_minutes:{low:40,nominal:56,high:91},estimated_operations_cost:{nominal:38,high:64},owner_cost:{total:null}};
  assert.deepEqual(estimateForDisplay(partial),{minutes:'56.0',cost:partial.estimated_operations_cost,partial:true});
  assert.equal(nominal({nominal:0,high:20}),'0.0');
  assert.equal(toolName('DRILL2'),'Drill 2 mm');
  assert.equal(toolName('END_MILL10'),'End mill 10 mm');
  assert.equal(toolName('D10'),'End mill 10 mm');
  assert.equal(toolName('D4_R1_BULL'),'End mill 4 mm / R1');
  assert.equal(toolName('CSINK90'),'Countersink 90°');
  assert.equal(toolName('TAP_M2'),'Tap M2');
  assert.equal(toolName('OD_GROOVE_BLADE_W0.6_REACH16_HOLDER_D12'),'Grooving blade');
  assert.equal(toolName('INTERNAL_GROOVE_W_MATCH',{internalGroovingTool:'内槽刀'}),'内槽刀');
  assert.equal(toolName('EXTERNAL_GROOVE_W_MATCH'),'External grooving tool');
  assert.equal(toolName('TURN_OD'),'Turning tool');
  assert.equal(toolName('BORING_BAR'),'Turning tool');
  assert.equal(setupName('S1'),'Setup 1');
  assert.equal(setupName('T1'),'Setup 1');
  assert.deepEqual(visibleOperations([{minutes:{nominal:0}},{minutes:{nominal:2.5}},{included:false,minutes:{nominal:3}}]).map((op)=>op.minutes.nominal),[2.5]);
  assert.deepEqual(visibleOperations([{included:false,type:'threading',time_source:'unestimated',minutes:null},{included:false,type:'turning',minutes:{nominal:0}},{required:true,included:false,type:'gear_cutting',time_source:'unestimated',minutes:null}]).map((op)=>op.type),['threading','gear_cutting']);
  assert.deepEqual(visibleOperations([{included:false,type:'id_grooving',time_source:'unestimated',minutes:null}]).map((op)=>op.type),['id_grooving']);
  assert.equal(operationMinutes({nominal:.03,high:.08}),'<0.1');
  assert.deepEqual(notCheckedGroups([{id:1,kind:'design_hole_unmatched'},{id:2,kind:'design_hole_unmatched'},{id:3,kind:'thread_process_unresolved'},{id:4,kind:'swept_residual',reason:'Below the declared 1 mm3 component reporting floor;'}]),[{key:'notCheckedHole',count:2},{key:'notCheckedThread',count:1},{key:'notCheckedSmall',count:1}]);
});

test('newest finished version is selected when the catalogue refreshes',()=>{
  const models=[{model_id:'A',version:38,state:'ready',display_version:38},{model_id:'A',version:39,state:'ready',display_version:39},{model_id:'B',version:5,state:'ready'}];
  assert.equal(newestFinishedModel(models,'A')?.version,39);
  const page=readFileSync(new URL('../components/ProjectMachining.tsx',import.meta.url),'utf8');
  assert.match(page,/window\.addEventListener\('focus', update\)/);
  assert.match(page,/document\.addEventListener\('visibilitychange', update\)/);
  assert.match(page,/recordKey === `\$\{model\?\.model_id\}:\$\{finishedVersion\}/);
});

test('only equal adjacent operations merge, retaining intervals, holes, IDs and region links',()=>{
  const first={id:'O1',type:'drilling',title:'Drill 5.2 mm',setup:'S1',tool:'DRILL5.2',depth_mm:8,side_up:[0,0,1],included:true,time_source:'assumed',basis:{holes:2},regions:['R1'],minutes:{low:.4,nominal:.6,high:1}};
  const second={...first,id:'O2',basis:{holes:4},regions:['R2'],minutes:{low:.8,nominal:1.2,high:2}};
  const other={...first,id:'O3',tool:'DRILL5.3',regions:['R3']};
  const rows=combineAdjacentOperations([first,second,other]);
  assert.equal(rows.length,2);
  assert.deepEqual(rows[0].sourceIds,['O1','O2']);
  assert.deepEqual(rows[0].regions,['R1','R2']);
  for(const [key,value] of Object.entries({low:1.2,nominal:1.8,high:3})) assert.ok(Math.abs(rows[0].minutes[key]-value)<1e-10,key);
  assert.equal(rows[0].holeCount,6);
  assert.deepEqual([...regionNames([first,second],toggleOperationSelection(null,rows[0].sourceIds))],['region:R1','region:R2']);
  assert.equal(toggleOperationSelection('O1,O2',rows[0].sourceIds),null);
  for(const changed of [{depth_mm:9},{side_up:[1,0,0]},{included:false},{time_source:'measured'},{type:'milling'},{setup:'S2'},{title:'Drill 5.3 mm'}])
    assert.equal(combineAdjacentOperations([first,{...second,...changed}]).length,2,JSON.stringify(changed));
  assert.equal(combineAdjacentOperations([{...first,basis:{holes:1,width_mm:1.04}},{...second,basis:{holes:1,width_mm:1.05}}]).length,2,'distinct measured widths do not merge despite rounded titles');
  assert.equal(combineAdjacentOperations([first,other,second]).length,3,'nonadjacent equal rows remain distinct');
});

test('legend follows actual scene roles and original surface outlines omit colour seams',()=>{
  assert.deepEqual(sceneLegendItems([{role:'edge_source',color:'#ffffff'},{role:'region',color:'#1f8cb0'},{role:'region',color:'#ff7d14',smallCutter:true},{role:'remaining_review',color:'#e68c14'}]),[
    {key:'machinedRegion',color:'#1f8cb0'},{key:'smallCutterRegion',color:'#ff7d14'},{key:'reviewRegion',color:'#e68c14'}]);
  const geometry=new BufferGeometry();
  geometry.setAttribute('position',new Float32BufferAttribute([0,0,0,1,0,0,1,1,0,0,1,0],3));
  geometry.setIndex([0,1,2,0,2,3]);
  assert.equal(new EdgesGeometry(geometry,25).getAttribute('position').count/2,4,'shared coplanar diagonal is not a part edge');
  const mesh=readFileSync(new URL('../../../../../src/motor_ai_sim/machining/planner/mesh_export.py',import.meta.url),'utf8');
  assert.match(mesh,/\('edge_source',triangles,/);
  const page=readFileSync(new URL('../components/ProjectMachining.tsx',import.meta.url),'utf8');
  assert.match(page,/mesh\.layers\.set\(1\)/);
  assert.match(page,/node\.userData\.ownEdges = true/);
});
