import * as THREE from 'three';
import type { MachiningProcessData, ProcessOperation } from './MachiningProcessViewer';

const number=(v:unknown)=>typeof v==='number'&&Number.isFinite(v)?v:0;
const record=(v:unknown):Record<string,unknown>=>v&&typeof v==='object'&&!Array.isArray(v)?v as Record<string,unknown>:{};
const metal=(color:string,roughness=.38)=>new THREE.MeshStandardMaterial({color,metalness:.72,roughness});

export function setupOrientation(frame:number[][]|null,axis?:number[]|null,turning=false):THREE.Quaternion {
  if(frame?.length===3&&frame.every(row=>row.length===3&&row.every(Number.isFinite))){
    const m=new THREE.Matrix4().set(frame[0][0],frame[1][0],frame[2][0],0,frame[0][1],frame[1][1],frame[2][1],0,frame[0][2],frame[1][2],frame[2][2],0,0,0,0,1);
    const q=new THREE.Quaternion().setFromRotationMatrix(m).invert();
    if(turning)q.premultiply(new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0,0,1),new THREE.Vector3(1,0,0)));
    return q;
  }
  const a=axis?.length===3?axis:[0,0,1];
  const direction=new THREE.Vector3(number(a[0]),number(a[1]),number(a[2]));
  if(direction.lengthSq()<1e-10)return new THREE.Quaternion();
  direction.normalize();
  const target=turning?new THREE.Vector3(1,0,0):new THREE.Vector3(0,0,1);
  return new THREE.Quaternion().setFromUnitVectors(direction,target);
}

export function createToolAssembly(op:ProcessOperation):THREE.Group {
  const group=new THREE.Group(),d=op.tool?.dimensions_mm??{};
  if(op.kind.startsWith('turning')){
    const insert=record(record(op.tool?.assembly).insert),id=record(insert.dimensions_mm);
    const length=number(id.length),width=number(id.width),thickness=number(id.thickness);
    if(length>0&&width>0&&thickness>0){const mesh=new THREE.Mesh(new THREE.BoxGeometry(length,width,thickness),metal('#8e989c',.3));mesh.rotation.z=Math.PI/4;group.add(mesh);}
    else group.userData.insertUnavailable=true;
    return group;
  }
  const cutting=number(d.cutting_diameter),length=number(d.cutting_length),shank=number(d.shank_diameter),total=number(d.total_length),free=number(d.free_length),neck=number(d.neck_diameter),reach=number(d.reach),corner=number(d.corner_radius);
  const radius=cutting/2,drill=/drill/i.test(`${op.kind} ${op.tool?.name??''}`);
  const cylinder=(r:number,h:number,start:number,color:string)=>{if(r<=0||h<=0)return;const mesh=new THREE.Mesh(new THREE.CylinderGeometry(r,r,h,64),metal(color));mesh.rotation.x=Math.PI/2;mesh.position.z=start+h/2;group.add(mesh);};
  if(drill&&radius>0&&length>0){const angle=number(d.point_angle_deg);group.userData.drillPointUnavailable=angle<=0;if(angle>0){const point=Math.min(length,radius/Math.tan(angle*Math.PI/360));const tip=new THREE.Mesh(new THREE.ConeGeometry(radius*.995,point,64),metal('#a9aeb2'));tip.rotation.x=-Math.PI/2;tip.position.z=point/2;group.add(tip);cylinder(radius*.995,length-point,point,'#a9aeb2');}else cylinder(radius*.995,length,0,'#a9aeb2');}
  else if(corner>0&&corner<=radius&&length>corner){const bodyRadius=radius*.995,bodyCorner=Math.min(corner,bodyRadius),points:THREE.Vector2[]=[new THREE.Vector2(0,0),new THREE.Vector2(bodyRadius-bodyCorner,0)];for(let i=0;i<=12;i++){const a=-Math.PI/2+i*Math.PI/24;points.push(new THREE.Vector2(bodyRadius-bodyCorner+bodyCorner*Math.cos(a),bodyCorner+bodyCorner*Math.sin(a)));}points.push(new THREE.Vector2(bodyRadius,length),new THREE.Vector2(0,length));const mesh=new THREE.Mesh(new THREE.LatheGeometry(points,64),metal('#a5a9a4'));mesh.rotation.x=Math.PI/2;group.add(mesh);}
  else cylinder(radius*.995,length,0,'#a5a9a4');
  if(neck>0&&reach>length)cylinder(neck/2,reach-length,length,'#aeb4b6');
  const shankStart=Math.max(length,reach);cylinder(shank/2,Math.max(0,total-shankStart),shankStart,'#c4c9cb');
  const flutes=Math.max(0,Math.min(16,Math.floor(number(d.flutes))));
  if(radius>0&&length>0){for(let f=0;f<flutes;f++){
    const positions:number[]=[],normals:number[]=[];
    const vertex=(angle:number,z:number)=>{const x=Math.cos(angle),y=Math.sin(angle);positions.push(x*radius*.999,y*radius*.999,z);normals.push(x,y,0);};
    for(let i=0;i<79;i++){const z0=length*i/79,z1=length*(i+1)/79,a0=f*2*Math.PI/flutes+z0/Math.max(radius,1)*.52,a1=f*2*Math.PI/flutes+z1/Math.max(radius,1)*.52,w=.06;
      vertex(a0-w,z0);vertex(a0+w,z0);vertex(a1+w,z1);vertex(a0-w,z0);vertex(a1+w,z1);vertex(a1-w,z1);
    }
    const geometry=new THREE.BufferGeometry();geometry.setAttribute('position',new THREE.Float32BufferAttribute(positions,3));geometry.setAttribute('normal',new THREE.Float32BufferAttribute(normals,3));
    const material=metal('#545d5c',.48);material.side=THREE.DoubleSide;material.polygonOffset=true;material.polygonOffsetFactor=-1;material.polygonOffsetUnits=-1;
    group.add(new THREE.Mesh(geometry,material));
  }}
  const assembly=record(op.tool?.assembly);
  const dims=(name:string)=>record(record(assembly[name]).dimensions_mm);
  const add=(name:string,start:number,color:string)=>{const dd=dims(name),r=number(dd.outer_diameter)/2,sourceLength=number(dd.length),h=sourceLength>0?sourceLength:r>0?Math.max(3,Math.min(14,r*.75)):0;if(r>0&&sourceLength<=0)group.userData[`${name}DisplayExtentAssumed`]=true;cylinder(r,h,start,color);return h;};
  const colletStart=Math.max(free,length);
  add('collet',colletStart,'#bec3bf');const nutLength=add('nut',colletStart,'#747d82');
  const holderStart=Math.max(colletStart+nutLength,colletStart+number(dims('holder').start_from_nut_mm));
  const holderLength=add('holder',holderStart,'#747f89');
  const nose=dims('spindle_nose'),noseStart=number(nose.start_from_tool_tip_mm),noseLength=number(nose.length);
  if(number(nose.outer_diameter)>0)add('spindle_nose',Math.max(noseStart,holderStart+holderLength),'#626d76');
  group.userData.spindleNoseAssumed=noseStart<=0||noseStart<holderStart+holderLength||noseLength<=0;
  return group;
}

export function createFixtureGroup(setup:MachiningProcessData['setups'][number]):THREE.Group {
  const group=new THREE.Group();
  for(const fixture of setup.fixtures??[]){if(fixture.kind!=='box'||fixture.size_mm.length!==3)continue;
    const mesh=new THREE.Mesh(new THREE.BoxGeometry(...fixture.size_mm as [number,number,number]),metal('#879097',.5));
    mesh.position.fromArray(fixture.center_world_mm);
    if(fixture.frame?.length===3){const f=fixture.frame,m=new THREE.Matrix4().set(f[0][0],f[1][0],f[2][0],0,f[0][1],f[1][1],f[2][1],0,f[0][2],f[1][2],f[2][2],0,0,0,0,1);mesh.quaternion.setFromRotationMatrix(m);}
    group.add(mesh);
  }
  return group;
}

export function createTable(origin:readonly number[],size:readonly number[]):THREE.Mesh {
  const width=Math.max(size[0]*1.7,30),depth=Math.max(size[1]*1.7,30),height=Math.max(3,Math.min(size[2]*.08,12));
  const mesh=new THREE.Mesh(new THREE.BoxGeometry(width,depth,height),metal('#68737a',.6));
  mesh.position.set(origin[0]+size[0]/2,origin[1]+size[1]/2,origin[2]-height/2-2);
  return mesh;
}

export function placeTableForSetup(table:THREE.Mesh,center:THREE.Vector3,size:THREE.Vector3,orientation:THREE.Quaternion,fixtures?:THREE.Object3D):void {
  const half=new THREE.Vector3(size.x/2,size.y/2,size.z/2);
  const m=new THREE.Matrix4().makeRotationFromQuaternion(orientation),e=m.elements;
  let lowest=center.z-(Math.abs(e[2])*half.x+Math.abs(e[6])*half.y+Math.abs(e[10])*half.z);
  if(fixtures){fixtures.updateWorldMatrix(true,true);const box=new THREE.Box3().setFromObject(fixtures);if(Number.isFinite(box.min.z))lowest=Math.min(lowest,box.min.z);}
  const height=(table.geometry as THREE.BoxGeometry).parameters.depth;
  table.position.set(center.x,center.y,lowest-height/2);
}

export function frameCamera(camera:THREE.PerspectiveCamera,target:THREE.Vector3,size:THREE.Vector3,viewingSetup=new THREE.Quaternion()):void {
  const span=Math.max(size.x,size.y,size.z,1),v=new THREE.Vector3(.85,-1.7,.56).normalize().applyQuaternion(viewingSetup);
  const focus=target.clone().add(new THREE.Vector3(0,0,span*.12));
  camera.fov=32;camera.up.set(0,0,1);camera.position.copy(focus).addScaledVector(v,span*3.2*(camera.aspect<1.6?1.12:1));camera.lookAt(focus);camera.userData.homeTarget=focus;
  camera.near=Math.max(.01,span/10000);camera.far=span*30;camera.updateProjectionMatrix();
}
