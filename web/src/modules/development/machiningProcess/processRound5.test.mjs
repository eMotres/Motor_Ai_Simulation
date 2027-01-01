import test from 'node:test';
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {readFileSync} from 'node:fs';
import ts from 'typescript';
const require=createRequire(import.meta.url),previous=require.extensions['.ts'];
require.extensions['.ts']=(m,p)=>m._compile(ts.transpileModule(readFileSync(p,'utf8'),{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText,p);
const THREE=require('three'),lathe=require('./processLathe.ts'),{insertCatalogue}=require('./processInsertCatalogue.ts'),{processMessage}=require('./processMessages.ts');
if(previous)require.extensions['.ts']=previous;else delete require.extensions['.ts'];
test('insert dimensions are exact mirrors of selected catalogue rows, not size-code arithmetic',()=>{
 const catalogue=JSON.parse(readFileSync(new URL('../../../../../src/motor_ai_sim/machining/tool_catalogue.json',import.meta.url)));
 for(const [id,d] of Object.entries(insertCatalogue)){const r=catalogue.tools.find(row=>row.id===id);assert.ok(r);assert.equal(d.nose_radius_mm,r.corner_radius_mm);assert.ok(r.dimension_note.includes(String(d.inscribed_circle_mm)));const spec=lathe.parseTurningInsert(d.code,d);assert.equal(spec.includedAngleDeg,80);assert.equal(spec.inscribedCircleMm,6.35);assert.ok(lathe.createTurningInsert(spec).geometry.getAttribute('position').count>12);}
 assert.equal(lathe.parseTurningInsert('CCMT060204'),null);
});
test('chucking flip reverses horizontal axis while tool side stays in front',()=>{
 for(const [setup_id,sign] of [['T1',1],['T2',-1]]){const q=lathe.latheOrientation({setup_id,turning_profile:{axis:[0,0,1]}});assert.ok(new THREE.Vector3(0,0,1).applyQuaternion(q).distanceTo(new THREE.Vector3(sign,0,0))<1e-8);assert.ok(new THREE.Vector3(1,0,0).applyQuaternion(q).distanceTo(new THREE.Vector3(0,-1,0))<1e-8);}
});
test('legacy turning setup indices differ and milling records stay identical',()=>{
 const mill={kind:'milling',setup_index:0},data={setups:[{index:0}],operations:[{kind:'turning_rough',setup_id:'T1'},{kind:'turning_finish',setup_id:'T2'},mill]};const result=lathe.latheDisplayData(data);assert.notEqual(result.operations[0].setup_index,result.operations[1].setup_index);assert.equal(result.operations[2],mill);const milling={setups:[],operations:[mill]};assert.equal(lathe.latheDisplayData(milling),milling);
});
test('unknown comparison never says disagree; explicit false does',()=>{
 const message='Selected-route replay and checker differ by at least 2% or remove target cells; inspect Details.';
 assert.equal(processMessage(message,k=>k,null),'machining.processNotCompared');assert.equal(processMessage(message,k=>k,false),'machining.processComparisonFailure');
});

test('rounded catalogue nose touches the path origin and holder joins the insert',()=>{
 const [id,d]=Object.entries(insertCatalogue)[0],spec=lathe.parseTurningInsert(d.code,d),insert=lathe.createTurningInsert(spec);
 const bounds=new THREE.Box3().setFromObject(insert);assert.ok(Math.abs(bounds.max.y)<1e-6);assert.ok(Math.abs(bounds.max.z)<1e-6);assert.ok(Math.abs(bounds.min.z+spec.thicknessMm)<1e-6);
 const tool=lathe.createLatheTool({kind:'turning_rough',tool:{catalogue_id:id}});assert.equal(tool.children.length,2);assert.equal(tool.userData.holderAssumed,true);
 assert.equal(lathe.createLatheTool({kind:'turning_rough',tool:{}}).children.length,0);
});

test('a declared chuck stays behind the mixed-route stock after a setup flip',()=>{
 const fixture={kind:'box',size_mm:[75,75,4],center_world_mm:[0,0,-8],shape_assumption:'cylindrical chuck envelope'};
 const input={operations:[{kind:'turning_rough',setup_id:'T1'}],setups:[{index:0,axis:[0,0,1],stock_bbox_mm:[[-30,-30,-6],[30,30,6]],fixtures:[fixture]},{index:1,axis:[0,0,-1],stock_bbox_mm:[[-30,-30,-6],[30,30,6]],fixtures:[fixture]}]};
 const d=lathe.latheDisplayData(input);
 for(const setup of d.setups.slice(0,2)){const f=setup.fixtures[0],axis=new THREE.Vector3().fromArray(setup.axis);assert.ok(new THREE.Vector3().fromArray(f.center_world_mm).dot(axis)<-6);const g=lathe.createMillingChuck(setup,f);assert.equal(g.children.length,4);}
 assert.equal(fixture.center_world_mm[2],-8);
});
