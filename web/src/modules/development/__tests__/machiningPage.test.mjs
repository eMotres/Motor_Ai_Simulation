import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { machiningText } from '../machiningText.ts';
import { aggregateMachiningVerdicts, completedVersion, groupMachiningIssues, indexedDrillingTitle, machiningReasonKey, operationForRegion, regionNames, verdictInfo, worst } from '../machiningLogic.ts';
import { startMachiningVerdictPoll } from '../machiningVerdictPoll.ts';

const en = JSON.parse(readFileSync(new URL('../../../locales/en/development.json',import.meta.url),'utf8')).machining;
const zh = JSON.parse(readFileSync(new URL('../../../locales/zh-CN/development.json',import.meta.url),'utf8')).machining;
const fallback = (key, vars) => (en[key.split('.')[1]] ?? key).replace(/\{(\w+)\}/g,(_,name)=>String(vars?.[name]??''));

test('machining text covers all four languages and interpolates a version',()=>{
  assert.equal(machiningText('en','beingChecked',{version:38},fallback),'Being checked, version 38');
  assert.match(zh.beingChecked,/\{version\}/);
  assert.match(machiningText('sl-SI','beingChecked',{version:38},fallback),/različica 38/);
  assert.match(machiningText('ru-RU','beingChecked',{version:38},fallback),/версия 38/);
  for (const key of Object.keys(en)) assert.ok(zh[key],`zh-CN missing ${key}`);
});

test('verdict, time and retention follow a finished result',()=>{
  assert.deepEqual(verdictInfo({verdict:'Look here: 4 places'}),{kind:'warning',count:4});
  assert.equal(verdictInfo({verdict:'unknown'}).kind,'unknown');
  assert.equal(verdictInfo({verdict:'Cannot be made: 3 places'}).kind,'error');
  assert.deepEqual(verdictInfo({verdict:'Cannot be made: 3 places',issue_count:5}),{kind:'error',count:3});
  assert.deepEqual(verdictInfo({verdict:'Gear: teeth are cut on a gear machine, not checked here',issue_count:15}),{kind:'neutral',count:0});
  assert.deepEqual(verdictInfo({verdict:'Could not be checked: calculation failed',issue_count:1}),{kind:'unchecked',count:0});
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

test('machining page keeps the main list to selected parts and marks missing material',()=>{
  const page=readFileSync(new URL('../components/ProjectMachining.tsx',import.meta.url),'utf8');
  assert.match(page,/selectedParts\.map/);
  assert.match(page,/candidateParts\.map/);
  assert.match(page,/summary\?\.machined && model\?\.state !== 'no_parts' && recordKey ===/);
  assert.match(page,/summary\?\.machined, summary\?\.state\]/);
  assert.match(page,/m\.parts\.find\(\(p\) => p\.machined\)\?\.id \?\? m\.parts\[0\]\?\.id/);
  assert.match(page,/writeView\(`\$\{memory\(projectId\)\}\.candidates`, showCandidates\)/);
  assert.match(page,/!summary\.material_given/);
  assert.match(page,/patch\.material !== undefined \? Boolean\(patch\.material\.trim\(\)\)/);
  assert.match(page,/model\.state === 'no_parts'/);
  assert.match(page,/visibleRecord\.estimate\?\.route_complete === false/);
  assert.match(en.routeIncomplete,/total time and cost are unavailable/);
  assert.ok(zh.routeIncomplete);
  assert.match(machiningText('sl-SI','routeIncomplete',undefined,fallback),/skupni čas/);
  assert.match(machiningText('ru-RU','routeIncomplete',undefined,fallback),/общее время/);
  assert.match(page,/setInterval\(\(\) => void refresh\(\), 15000\)/);
  assert.match(en.materialNotGiven,/aluminium assumed/);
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
