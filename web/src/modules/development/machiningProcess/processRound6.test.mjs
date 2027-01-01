import test from 'node:test';
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {readFileSync} from 'node:fs';
import ts from 'typescript';
const require=createRequire(import.meta.url),previous=require.extensions['.ts'];
require.extensions['.ts']=(m,p)=>m._compile(ts.transpileModule(readFileSync(p,'utf8'),{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText,p);
const THREE=require('three'),{createLatheChuck,latheOrientation}=require('./processLathe.ts');
if(previous)require.extensions['.ts']=previous;else delete require.extensions['.ts'];

const close=(actual,expected)=>assert.ok(Math.abs(actual-expected)<1e-7,`${actual} != ${expected}`);
test('declared T1 and T2 jaws occupy exactly the transformed axial grip band',()=>{
  const center=new THREE.Vector3(41,-17,9),axis=new THREE.Vector3(2,-3,5).normalize(),axisOrigin=new THREE.Vector3(37,-16,11);
  const data={stock:{origin_mm:[30,-30,-10],shape:[40,40,120],pitch_mm:1}};
  for(const [setup_id,grip,cut] of [['T1',[0,18],[18,100]],['T2',[82,100],[0,82]]]){
    const op={setup_id,axis_world:axis.toArray(),path:[],turning_profile:{axis:axis.toArray(),axis_origin_mm:axisOrigin.toArray(),grip_axial_interval_mm:grip,cut_axial_interval_mm:cut,held_radius_mm:12}};
    const group=createLatheChuck(data,op,center),q=latheOrientation(op),jaws=group.children.slice(1);
    assert.equal(jaws.length,3);assert.equal(group.userData.gripRadiusMm,12);
    const axisDisplay=axisOrigin.clone().sub(center).applyQuaternion(q).add(center);close(group.position.distanceTo(axisDisplay),0);
    group.updateMatrixWorld(true);
    const mapped=grip.map(t=>axisOrigin.clone().addScaledVector(axis,t).sub(center).applyQuaternion(q).add(center));
    const bounds=new THREE.Box3().setFromObject(jaws[0]);
    close(bounds.min.x,Math.min(mapped[0].x,mapped[1].x));close(bounds.max.x,Math.max(mapped[0].x,mapped[1].x));
    for(const jaw of jaws){const box=new THREE.Box3().setFromObject(jaw);close(box.min.x,bounds.min.x);close(box.max.x,bounds.max.x);}
    const body=new THREE.Box3().setFromObject(group.children[0]),cutMid=axisOrigin.clone().addScaledVector(axis,(cut[0]+cut[1])/2).sub(center).applyQuaternion(q).add(center);
    assert.ok((body.getCenter(new THREE.Vector3()).x-bounds.getCenter(new THREE.Vector3()).x)*(cutMid.x-bounds.getCenter(new THREE.Vector3()).x)<0);
    const bodyMesh=group.children[0];assert.equal(bodyMesh.userData.assumedThroughBore,true);
    assert.equal(bodyMesh.geometry.parameters.shapes.holes.length,1);
    const stockCorners=[];for(const x of [30,70])for(const y of [-30,10])for(const z of [-10,110])stockCorners.push(new THREE.Vector3(x,y,z));
    const maxStockRadius=Math.max(...stockCorners.map(p=>{const d=p.sub(axisOrigin),a=d.dot(axis);return d.addScaledVector(axis,-a).length();}));
    assert.ok(bodyMesh.userData.boreRadiusMm>maxStockRadius);
    const before=jaws[0].getWorldPosition(new THREE.Vector3()).sub(axisDisplay),radiusBefore=Math.hypot(before.y,before.z);
    group.rotation.x=Math.PI/3;group.updateMatrixWorld(true);
    const after=jaws[0].getWorldPosition(new THREE.Vector3()).sub(axisDisplay);close(Math.hypot(after.y,after.z),radiusBefore);close(after.x,before.x);
  }
});
test('legacy chuck and milling-only display retain their old geometry',()=>{
  const data={stock:{origin_mm:[0,0,0],shape:[10,10,40],pitch_mm:1},operations:[{kind:'milling'}],setups:[]};
  const {latheDisplayData}=require('./processLathe.ts');assert.equal(latheDisplayData(data),data);
  const group=createLatheChuck(data,{setup_id:'T1',path:[],turning_profile:{axis:[0,0,1]}},new THREE.Vector3(5,5,20));
  assert.equal(group.children.length,4);assert.equal(group.userData.gripAxialIntervalMm,undefined);
});
