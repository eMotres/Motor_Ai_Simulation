import * as THREE from 'three';
import { insertCatalogue } from './processInsertCatalogue.ts';
import type { MachiningProcessData, ProcessOperation } from './MachiningProcessViewer';
const metal=(color:string)=>new THREE.MeshStandardMaterial({color,metalness:.7,roughness:.3});
const positive=(v:unknown)=>typeof v==='number'&&Number.isFinite(v)&&v>0?v:0;
export type InsertSpec={code:string;shape:string;includedAngleDeg:number;inscribedCircleMm:number;thicknessMm:number;noseRadiusMm:number};
export function parseTurningInsert(code:string|undefined,d:Record<string,unknown>={}):InsertSpec|null {
  const designation=(code??'').toUpperCase().replace(/\s+/g,'').match(/([CDVSTWR])[A-Z]{3}\d{6}/);
  if(!designation)return null;
  const angles:Record<string,number>={C:80,D:55,V:35,S:90,T:60,W:80,R:0};
  const ic=positive(d.inscribed_circle_mm),th=positive(d.thickness_mm??d.thickness);
  if(!ic||!th)return null;
  return {code:designation[0],shape:designation[1],includedAngleDeg:angles[designation[1]],inscribedCircleMm:ic,thicknessMm:th,noseRadiusMm:positive(d.nose_radius_mm??d.corner_radius)};
}
/** Catalogue inscribed circle, ISO included angle and circular nose arcs. The cutting nose touches the origin. */
export function createTurningInsert(spec:InsertSpec):THREE.Mesh|null {
  if(!['C','D','V','S'].includes(spec.shape))return null;
  const half=spec.includedAngleDeg*Math.PI/360,r=spec.inscribedCircleMm/2,a=r/Math.cos(half),b=r/Math.sin(half);
  const vertices=[new THREE.Vector2(0,0),new THREE.Vector2(-a,-b),new THREE.Vector2(0,-2*b),new THREE.Vector2(a,-b)];
  const shape=new THREE.Shape(),rounded=vertices.map((v,i)=>{
    const u=vertices[(i+3)%4].clone().sub(v).normalize(),w=vertices[(i+1)%4].clone().sub(v).normalize();
    const angle=Math.acos(THREE.MathUtils.clamp(u.dot(w),-1,1)),distance=spec.noseRadiusMm/Math.tan(angle/2);
    return {start:v.clone().addScaledVector(u,distance),end:v.clone().addScaledVector(w,distance),center:v.clone().addScaledVector(u.clone().add(w).normalize(),spec.noseRadiusMm/Math.sin(angle/2)),v};
  });
  shape.moveTo(rounded[0].start.x,rounded[0].start.y);
  for(const q of rounded){shape.lineTo(q.start.x,q.start.y);if(spec.noseRadiusMm>0)shape.absarc(q.center.x,q.center.y,spec.noseRadiusMm,Math.atan2(q.start.y-q.center.y,q.start.x-q.center.x),Math.atan2(q.end.y-q.center.y,q.end.x-q.center.x),false);else shape.lineTo(q.end.x,q.end.y);}shape.closePath();
  const mesh=new THREE.Mesh(new THREE.ExtrudeGeometry(shape,{depth:spec.thicknessMm,bevelEnabled:false,curveSegments:12}),metal('#d7c484'));
  mesh.position.z=-spec.thicknessMm;mesh.position.y=spec.noseRadiusMm*(1/Math.sin(half)-1);mesh.userData.insertSpec=spec;return mesh;
}
export function createLatheTool(op:ProcessOperation):THREE.Group {
  const group=new THREE.Group(),source=insertCatalogue[op.tool?.catalogue_id??''];
  const insert=(op.tool?.assembly?.insert??{}) as {code?:string;dimensions_mm?:Record<string,unknown>};
  const spec=parseTurningInsert(insert.code??source?.code??op.tool?.name,{...source,...insert.dimensions_mm});
  const mesh=spec?createTurningInsert(spec):null;
  group.userData.insertUnavailable=!mesh;
  if(!mesh)return group;
  group.add(mesh);
  const internal=!!op.turning_profile?.internal;
  const holder=internal?new THREE.Mesh(new THREE.CylinderGeometry(3,3,45,24),metal('#8e989e')):new THREE.Mesh(new THREE.BoxGeometry(12,50,12),metal('#8e989e'));
  if(internal){holder.rotation.z=Math.PI/2;holder.position.set(22,-3,-5);}else holder.position.set(0,-29,-6-(spec?.thicknessMm??0));
  group.add(holder);group.userData.holderAssumed=true;group.userData.internal=internal;return group;
}
export function latheOrientation(op:ProcessOperation):THREE.Quaternion {
  const axis=new THREE.Vector3().fromArray(op.turning_profile?.axis??op.axis_world??[0,0,1]).normalize();
  const seed=Math.abs(axis.x)<.85?new THREE.Vector3(1,0,0):new THREE.Vector3(0,1,0);
  const radial=seed.addScaledVector(axis,-seed.dot(axis)).normalize(),tangent=new THREE.Vector3().crossVectors(axis,radial);
  const basis=new THREE.Matrix4().makeBasis(radial,tangent,axis).transpose();
  const flip=op.turning_profile?.chucking_reversed??/2$/.test(op.setup_id??'');
  const display=new THREE.Matrix4().makeBasis(new THREE.Vector3(0,-1,0),new THREE.Vector3(0,0,flip?1:-1),new THREE.Vector3(flip?-1:1,0,0));
  return new THREE.Quaternion().setFromRotationMatrix(display.multiply(basis));
}
/** Legacy T1/T2 rows have null indices; preserve every milling operation unchanged. */
export function latheDisplayData<T extends MachiningProcessData>(data:T):T {
  if(!data.operations.some(op=>op.kind.startsWith('turning')))return data;
  const setups:MachiningProcessData['setups']=data.setups.map(setup=>{
    const fixtures=setup.fixtures?.map(f=>{
      if(!f.shape_assumption?.includes('cylindrical chuck envelope')||setup.stock_bbox_mm?.length!==2)return f;
      const axis=new THREE.Vector3().fromArray(setup.axis).normalize(),box=setup.stock_bbox_mm,points=[];
      for(const x of [0,1])for(const y of [0,1])for(const z of [0,1])points.push(new THREE.Vector3(box[x][0],box[y][1],box[z][2]));
      const low=Math.min(...points.map(p=>p.dot(axis))),middle=new THREE.Vector3().fromArray(box[0]).add(new THREE.Vector3().fromArray(box[1])).multiplyScalar(.5);
      middle.addScaledVector(axis,low-f.size_mm[2]/2-middle.dot(axis));
      return {...f,center_world_mm:middle.toArray(),shape_assumption:'lathe display chuck from declared chuck envelope'};
    });
    return {...setup,fixtures};
  }),ids=new Map<string,number>();
  const operations=data.operations.map(op=>{
    if(!op.kind.startsWith('turning'))return op;
    const id=op.setup_id??'T1';let index=ids.get(id);
    if(index===undefined){index=Math.max(-1,...setups.map(s=>s.index))+1;ids.set(id,index);setups.push({index,id,axis:op.turning_profile?.axis??[0,0,1],frame:[[1,0,0],[0,1,0],[0,0,1]],stock_bbox_mm:[],clamp_geometry_status:'assumed chuck; grip opposite cutting end'});}
    return {...op,setup_index:index};
  });
  return {...data,operations,setups};
}
/** Assumed chuck envelope; its jaw tips meet the source profile at the held end. */
export function createLatheChuck(data:MachiningProcessData,op:ProcessOperation,center:THREE.Vector3):THREE.Group {
  const group=new THREE.Group(),q=latheOrientation(op),origin=data.stock.origin_mm??[0,0,0],pitch=data.stock.pitch_mm??1,shape=data.stock.shape??[1,1,1];
  const profile=op.turning_profile,band=profile?.grip_axial_interval_mm,cut=profile?.cut_axial_interval_mm;
  if(band?.length===2&&band.every(Number.isFinite)&&band[1]>band[0]&&positive(profile?.held_radius_mm)&&profile?.axis_origin_mm?.length===3){
    const axis=new THREE.Vector3().fromArray(profile.axis??op.axis_world??[0,0,1]).normalize();
    const axisOrigin=new THREE.Vector3().fromArray(profile.axis_origin_mm);
    const displayed=(axial:number)=>axisOrigin.clone().addScaledVector(axis,axial).sub(center).applyQuaternion(q).add(center);
    group.position.copy(displayed(0));
    const a=displayed(band[0]).sub(group.position),b=displayed(band[1]).sub(group.position),mid=a.clone().add(b).multiplyScalar(.5);
    const jawLength=a.distanceTo(b),grip=profile.held_radius_mm!,jawDepth=8,jawWidth=Math.max(4,grip*.2);
    // The setup rotation makes the spindle axis horizontal. The chuck body is
    // outside the held end, opposite the declared cutting interval.
    const cutMid=cut?.length===2&&cut.every(Number.isFinite)?displayed((cut[0]+cut[1])/2).x:displayed((band[0]+band[1])/2+(profile.chucking_reversed?-1:1)).x;
    const outward=Math.sign(mid.x-cutMid)||-1,bodyLength=Math.max(8,Math.min(24,grip*.65));
    const far=outward<0?Math.min(a.x,b.x):Math.max(a.x,b.x);
    // The stock can continue behind an interior finished grip. Show a through
    // bore large enough for the declared stock envelope, without claiming
    // measured spindle or jaw clearance.
    const stockCorners:THREE.Vector3[]=[];for(const x of [0,1])for(const y of [0,1])for(const z of [0,1])stockCorners.push(new THREE.Vector3(origin[0]+x*shape[0]*pitch,origin[1]+y*shape[1]*pitch,origin[2]+z*shape[2]*pitch));
    const boreRadius=Math.max(grip,...stockCorners.map(p=>{const d=p.sub(axisOrigin),axial=d.dot(axis);return d.addScaledVector(axis,-axial).length();}))+1;
    const outerRadius=boreRadius+Math.max(4,grip*.4),ring=new THREE.Shape(),hole=new THREE.Path();
    ring.absarc(0,0,outerRadius,0,Math.PI*2,false);hole.absarc(0,0,boreRadius,0,Math.PI*2,true);ring.holes.push(hole);
    const bodyGeometry=new THREE.ExtrudeGeometry(ring,{depth:bodyLength,bevelEnabled:false,curveSegments:64});bodyGeometry.translate(0,0,-bodyLength/2);
    const body=new THREE.Mesh(bodyGeometry,metal('#8d969e'));
    body.rotation.y=Math.PI/2;body.position.set(far+outward*bodyLength/2,mid.y,mid.z);body.userData={assumedThroughBore:true,boreRadiusMm:boreRadius};group.add(body);
    for(let i=0;i<3;i++){const angle=i*2*Math.PI/3,jaw=new THREE.Mesh(new THREE.BoxGeometry(jawLength,jawDepth,jawWidth),metal('#c4cbd0'));
      jaw.position.copy(mid).add(new THREE.Vector3(0,(grip+jawDepth/2)*Math.cos(angle),(grip+jawDepth/2)*Math.sin(angle)));
      jaw.rotation.x=angle;group.add(jaw);}
    group.userData={assumed:true,jawCount:3,gripRadiusMm:grip,gripAxialIntervalMm:band};return group;
  }
  const corners:THREE.Vector3[]=[];for(const x of [0,1])for(const y of [0,1])for(const z of [0,1])corners.push(new THREE.Vector3(origin[0]+x*shape[0]*pitch,origin[1]+y*shape[1]*pitch,origin[2]+z*shape[2]*pitch).sub(center).applyQuaternion(q));
  const box=new THREE.Box3().setFromPoints(corners),extent=box.getSize(new THREE.Vector3());
  const axisPoint=new THREE.Vector3().fromArray(op.turning_profile?.axis_origin_mm??center.toArray()).sub(center).applyQuaternion(q);
  const radius=Math.max(extent.y,extent.z)/2,length=Math.max(8,Math.min(24,radius*.65));
  const body=new THREE.Mesh(new THREE.CylinderGeometry(radius+8,radius+8,length,64),metal('#8d969e'));body.rotation.z=Math.PI/2;body.position.x=-length/2;group.add(body);
  const first=op.path.reduce((best,p)=>!best||new THREE.Vector3(p.x,p.y,p.z).applyQuaternion(q).x<new THREE.Vector3(best.x,best.y,best.z).applyQuaternion(q).x?p:best,undefined as ProcessOperation['path'][number]|undefined),axis=new THREE.Vector3().fromArray(op.turning_profile?.axis??[0,0,1]).normalize();
  const offset=first?new THREE.Vector3(first.x,first.y,first.z).sub(new THREE.Vector3().fromArray(op.turning_profile?.axis_origin_mm??center.toArray())):null;
  const grip=offset?Math.min(radius,offset.addScaledVector(axis,-offset.dot(axis)).length()):radius;
  const overlap=Math.min(3,extent.x*.2),jawDepth=8,jawWidth=Math.max(4,radius*.2);
  for(let i=0;i<3;i++){const angle=i*2*Math.PI/3,jaw=new THREE.Mesh(new THREE.BoxGeometry(overlap+4,jawDepth,jawWidth),metal('#c4cbd0'));jaw.position.set((overlap-4)/2,(grip+jawDepth/2)*Math.cos(angle),(grip+jawDepth/2)*Math.sin(angle));jaw.rotation.x=angle;group.add(jaw);}
  group.position.copy(center).add(new THREE.Vector3(box.min.x,axisPoint.y,axisPoint.z));group.userData={assumed:true,jawCount:3,gripRadiusMm:grip};return group;
}

/** Cylindrical workholding for mixed-route milling, in source world coordinates. */
export function createMillingChuck(setup:MachiningProcessData['setups'][number],fixture:NonNullable<MachiningProcessData['setups'][number]['fixtures']>[number]):THREE.Group {
  const group=new THREE.Group(),radius=Math.max(fixture.size_mm[0],fixture.size_mm[1])/2,length=fixture.size_mm[2];
  const body=new THREE.Mesh(new THREE.CylinderGeometry(radius,radius,length,48),metal('#8d969e'));body.rotation.x=Math.PI/2;group.add(body);
  const box=setup.stock_bbox_mm,grip=box?.length===2?Math.max(box[1][0]-box[0][0],box[1][1]-box[0][1])/2:radius*.8;
  for(let i=0;i<3;i++){const a=i*Math.PI*2/3,jaw=new THREE.Mesh(new THREE.BoxGeometry(6,5,3),metal('#c4cbd0'));jaw.position.set((grip+3)*Math.cos(a),(grip+3)*Math.sin(a),length/2);jaw.rotation.z=a;group.add(jaw);}
  group.position.fromArray(fixture.center_world_mm);group.quaternion.setFromUnitVectors(new THREE.Vector3(0,0,1),new THREE.Vector3().fromArray(setup.axis).normalize());return group;
}
