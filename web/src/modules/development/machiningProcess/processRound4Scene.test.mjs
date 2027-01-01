import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { readFileSync } from 'node:fs';
import ts from 'typescript';

const require=createRequire(import.meta.url),previous=require.extensions['.ts'];
require.extensions['.ts']=(module,filename)=>module._compile(ts.transpileModule(readFileSync(filename,'utf8'),{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText,filename);
const THREE=require('three'),{createToolAssembly,createTable,placeTableForSetup,createFixtureGroup}=require('./processScene.ts'),{rawFractionForTimedMotion,rawPoseTickForTimedRemoval,fullRasterPosition}=require('./processReplay.ts');
const {machiningText}=require('../machiningText.ts');
if(previous)require.extensions['.ts']=previous;else delete require.extensions['.ts'];

const op=(dimensions_mm)=>({kind:'drilling',tool:{name:'measured drill',dimensions_mm}});
const shankBounds=(group)=>{
  const shank=group.children.find(child=>child.material?.color?.getHexString()==='c4c9cb');
  assert.ok(shank,'measured shank must be visible');
  return new THREE.Box3().setFromObject(shank);
};

test('known drill shank joins the cutting body and reaches the measured collet',()=>{
  const group=createToolAssembly(op({cutting_diameter:2,cutting_length:12,shank_diameter:3,free_length:21,total_length:46}));
  const bounds=shankBounds(group);
  assert.ok(Math.abs(bounds.min.z-12)<1e-6);
  assert.ok(Math.abs(bounds.max.z-46)<1e-6);
});

test('missing cutting length uses measured shank from tip without guessing cutting geometry',()=>{
  const group=createToolAssembly(op({cutting_diameter:2,cutting_length:null,shank_diameter:3,free_length:21,total_length:46}));
  const bounds=shankBounds(group);
  assert.ok(Math.abs(bounds.min.z)<1e-6);
  assert.equal(group.userData.cuttingLengthUnavailable,true);
  const unknown=createToolAssembly(op({cutting_diameter:2,cutting_length:null,shank_diameter:null,free_length:21,total_length:46}));
  assert.equal(unknown.userData.shankDiameterUnavailable,true);
  assert.equal(unknown.children.some(child=>child.material?.color?.getHexString()==='c4c9cb'),false);
});

test('timed motion clock is inverted for pose without changing the removal fraction',()=>{
  const clock=[[0,0],[.2,.5],[1,1]];
  assert.equal(rawFractionForTimedMotion(clock,.5),.2);
  assert.ok(Math.abs(rawFractionForTimedMotion(clock,.75)-.6)<1e-12);
  assert.equal(rawFractionForTimedMotion(clock,0),0);
  assert.equal(rawFractionForTimedMotion(clock,1),1);
  assert.equal(rawFractionForTimedMotion([[0,0],[.5,.5],[.4,.8],[1,1]],.75),.75);
  assert.equal(rawPoseTickForTimedRemoval([[0,0],[1,1]],0,10,9),10);
  assert.equal(rawPoseTickForTimedRemoval([[0,0],[1,1]],0,10,0),1);
  assert.equal(rawPoseTickForTimedRemoval([[0,0],[1,1]],0,10,-1),0);
});

test('table stays just outside rotated stock and asymmetric jaw footprint',()=>{
  const table=createTable([0,0,0],[20,10,10]);
  const fixtures=new THREE.Group(),jaw=new THREE.Mesh(new THREE.BoxGeometry(28,4,8));jaw.position.set(6,0,-1);fixtures.add(jaw);
  placeTableForSetup(table,new THREE.Vector3(0,0,0),new THREE.Vector3(20,10,10),new THREE.Quaternion(),fixtures);
  const bounds=new THREE.Box3().setFromObject(table),jaws=new THREE.Box3().setFromObject(fixtures);
  assert.ok(bounds.min.x<jaws.min.x&&bounds.max.x>jaws.max.x);
  assert.ok(bounds.min.y<jaws.min.y&&bounds.max.y>jaws.max.y);
  assert.ok(Math.abs(bounds.max.z-Math.min(-5,jaws.min.z))<1e-6);
});

test('missing measured tool dimensions are stated in all four viewer locales',()=>{
  const en=JSON.parse(readFileSync(new URL('../../../locales/en/development.json',import.meta.url),'utf8'));
  const zh=JSON.parse(readFileSync(new URL('../../../locales/zh-CN/development.json',import.meta.url),'utf8'));
  for(const key of ['cuttingLengthUnavailable','shankDiameterUnavailable','workholdingBase','workholdingAssumedDimensions','workholdingEstimateUnavailable','workholdingNoSafeGrip','softJawsAssumed']){
    assert.ok(en.machining[key]);assert.ok(zh.machining[key]);
    for(const language of ['sl','ru'])assert.ok(machiningText(language,key,{},()=>''));
  }
  for(const language of [en.machining.workholdingAssumedDimensions,zh.machining.workholdingAssumedDimensions]){
    assert.match(language,/\{extension\}/);
    assert.match(language,/\{depth\}/);
  }
  for(const language of ['sl','ru']){
    const rendered=machiningText(language,'workholdingAssumedDimensions',{extension:'3.0',depth:'5.0'},()=>'' );
    assert.match(rendered,/3\.0/);
    assert.match(rendered,/5\.0/);
  }
});

test('packed zero-clearance soft-jaw cutout removes the sampled part column',()=>{
  const fixture={kind:'box',frame:[[1,0,0],[0,1,0],[0,0,1]],center_world_mm:[1.5,1.5,1],size_mm:[3,3,2],assumed:true,local_bbox_mm:[[0,0,0],[3,3,2]],soft_jaw_cutout:{origin_local_xy_mm:[0,0],pitch_mm:1,shape_yx:[3,3],encoding:'bitset+base64',mask_base64:Buffer.from([1<<4,0]).toString('base64'),clearance_mm:0,frame:[[1,0,0],[0,1,0],[0,0,1]]}};
  const group=createFixtureGroup({fixtures:[fixture]});
  assert.equal(group.children.length,1);
  const positions=group.children[0].geometry.getAttribute('position');
  assert.ok(positions.count>36,'the part-outline cutout adds cavity walls');
  for(let i=0;i<positions.count;i+=3){
    const points=[0,1,2].map(j=>[positions.getX(i+j),positions.getY(i+j),positions.getZ(i+j)]);
    if(points.every(p=>Math.abs(p[2]-2)<1e-8)){
      const x=points.reduce((s,p)=>s+p[0],0)/3,y=points.reduce((s,p)=>s+p[1],0)/3;
      assert.ok(x<=1||x>=2||y<=1||y>=2,'top triangles must leave the sampled contact pocket open');
    }
  }
  assert.equal(createFixtureGroup({fixtures:[{...fixture,no_safe_grip:true}]}).children.length,0);
  const aligned={...fixture,soft_jaw_cutout:{...fixture.soft_jaw_cutout,origin_local_xy_mm:[-.5,-.5],shape_yx:[4,4],mask_base64:Buffer.from([0,0]).toString('base64')}};
  const alignedBounds=new THREE.Box3().setFromObject(createFixtureGroup({fixtures:[aligned]}));
  assert.ok(Math.abs(alignedBounds.min.x)<1e-8&&Math.abs(alignedBounds.min.y)<1e-8);
  assert.ok(Math.abs(alignedBounds.max.x-3)<1e-8&&Math.abs(alignedBounds.max.y-3)<1e-8);
});

test('explicit first setup-two facing levels drive the same full-raster pose as the producer',()=>{
  const map={values:new Float32Array([0,0]),rows:2,cols:1,frame:[1,0,0,0,1,0,0,0,1],origin:[0,0],pitch:1,top:20,bottom:0};
  const spec={regeneration:{stage:'rough',start_tick:0,end_tick:100},step_down_mm:2,level_count:2,order_span:2,primary_rows:[0,1],cleanup_rows:[],rough_level_heights_mm:[20,10]};
  assert.equal(fullRasterPosition(spec,map,60).z,10);
  assert.equal(fullRasterPosition({...spec,rough_level_heights_mm:[20]},map,60),undefined);
});
