import { machiningReasonKey } from '../machiningLogic.ts';
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {chooseMachineRoute,operationTotals,toolFields,setupSide} from '../machineRoutes.ts';
const route=(id,time,feasible=true)=>({id,feasible,totals:{total_min:time,complete:true},operations:[]});
test('fastest feasible route is default; a valid saved choice wins',()=>{
 const routes=[route('lathe',1,false),route('mill',8),route('lathe_mill',4)];
 assert.equal(chooseMachineRoute(routes,null).id,'lathe_mill');
 assert.equal(chooseMachineRoute(routes,'mill').id,'mill');
 assert.equal(chooseMachineRoute(routes,'lathe').id,'lathe_mill');
 assert.equal(chooseMachineRoute(routes,'vanished').id,'lathe_mill');
 assert.equal(chooseMachineRoute([route('mill',3,false)],null),undefined);
});
test('missing or nonfinite totals cannot win',()=>{
 const routes=[route('mill',NaN),{...route('lathe',0),totals:{total_min:0,complete:false}},route('lathe_mill',4)];
 assert.equal(chooseMachineRoute(routes,null).id,'lathe_mill');
});
test('table totals sum cutting and other without changing unknown rows to zero time',()=>{
 assert.deepEqual(operationTotals([{cutting_min:2,other_min:.7,total_min:2.7},{cutting_min:3,other_min:.45,total_min:3.45}]),{cutting_min:5,other_min:1.15,total_min:6.15,complete:true});
 assert.equal(operationTotals([{cutting_min:null,other_min:null,total_min:null}]).complete,false);
});
test('editor exposes only fields appropriate to the kind',()=>{
 assert.ok(toolFields('bull_nose').includes('corner_radius_mm'));
 assert.ok(toolFields('long_reach').includes('neck_diameter_mm'));
 assert.ok(toolFields('tap').includes('hole_type'));
 assert.ok(toolFields('collet').includes('clamp_min_mm'));
 assert.ok(!toolFields('collet').includes('fz_mm'));
 assert.ok(!toolFields('drill').includes('groove_width_mm'));
 assert.ok(!toolFields('turning_holder').includes('teeth'));
 assert.equal(setupSide([0,0,-1]),'sideBottom');
});
test('route controls are remembered per part and new labels have a Chinese mirror',()=>{
 const read=p=>readFileSync(new URL(p,import.meta.url),'utf8');
 const page=read('../components/ProjectMachining.tsx');
 assert.match(page,/machining\.route\.\$\{projectId\}\.\$\{model\?\.model_id\}\.\$\{summary\?\.id\}/);
 assert.match(page,/writeView\(routeMemory,routeTag\+id\)/);
    // A pick made on an older result must not hide the replay of a new one.
    assert.match(page,/routeTag = `\$\{\(model\?\.result_sha256/);
    assert.match(page,/v\.startsWith\(routeTag\)/);
    assert.match(page,/data-testid="machining-show-replay-route"/);
 assert.match(page,/objectScene=\{routeScene\}/);
 const table=read('../components/MachineRouteTable.tsx');
 assert.match(table,/disabled=\{!route\.feasible\}/);
 assert.match(table,/routeReason_/);
 assert.match(table,/position:'sticky'/);
 const en=JSON.parse(read('../../../locales/en/development.json')).machining;
 const zh=JSON.parse(read('../../../locales/zh-CN/development.json')).machining;
 for(const [key,value] of Object.entries(en).filter(([k])=>/^(route|machineHeadline|machineSubtotal|drillFailure|setupDirection|toolMachine_)/.test(k))){
   assert.ok(zh[key],key);
   const vars=s=>[...s.matchAll(/\{(\w+)\}/g)].map(m=>m[1]).sort();
   assert.deepEqual(vars(value),vars(zh[key]),key);
 }
 assert.equal(en.toolSource,'Source');
 assert.match(read('../components/MachiningTools.tsx'),/scrollIntoView/);
});

test('worker deadline reason follows the configured five-minute budget',()=>{
 assert.equal(machiningReasonKey('Part calculation exceeded 300 seconds'),'reasonTimeout');
 assert.equal(machiningReasonKey('Part calculation exceeded 180 seconds'),'reasonTimeout');
});


test('route shows one setting allowance and no percentage alternative',()=>{
 const read=p=>readFileSync(new URL(p,import.meta.url),'utf8');
 const table=read('../components/MachineRouteTable.tsx');
 assert.doesNotMatch(table,/faster_with_more_tools|routeMoreTools/);
 assert.match(table,/tool_allowance_each_min/);
 for(const locale of ['en','zh-CN']) {
   const labels=JSON.parse(read(`../../../locales/${locale}/development.json`)).machining;
   assert.ok(labels.toolFlatBottom && labels.toolRequired);
   assert.equal(labels.routeMoreTools,undefined);
   assert.match(labels.routeAssumedLegend,/\{minutes\}/);
 }
});
