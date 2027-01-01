import * as THREE from 'three';
import type { MachiningProcessData, ProcessOperation } from './MachiningProcessViewer';

const number=(v:unknown)=>typeof v==='number'&&Number.isFinite(v)?v:0;
const record=(v:unknown):Record<string,unknown>=>v&&typeof v==='object'&&!Array.isArray(v)?v as Record<string,unknown>:{};
const metal=(color:string,roughness=.36)=>new THREE.MeshStandardMaterial({color,metalness:.68,roughness});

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

/** The machine above the cutter would hide a small part: the nearer to the spindle, the clearer. Cutter and collet stay solid. */
const SEE_THROUGH:Readonly<Record<string,number>>={nut:.5,holder:.24,spindle_nose:.13};
const seeThrough=(object:THREE.Object3D,opacity:number|undefined)=>{if(opacity===undefined||!(object instanceof THREE.Mesh))return;const material=object.material as THREE.MeshStandardMaterial;material.transparent=true;material.opacity=opacity;material.depthWrite=false;object.renderOrder=2;};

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
  const colletStart=Math.max(free,length);
  group.userData.shankDiameterUnavailable=shank<=0;
  group.userData.cuttingLengthUnavailable=cutting>0&&length<=0;
  const cylinder=(r:number,h:number,start:number,color:string)=>{if(r<=0||h<=0)return;const mesh=new THREE.Mesh(new THREE.CylinderGeometry(r,r,h,64),metal(color));mesh.rotation.x=Math.PI/2;mesh.position.z=start+h/2;group.add(mesh);};
  if(drill&&radius>0&&length>0){const angle=number(d.point_angle_deg);group.userData.drillPointUnavailable=angle<=0;if(angle>0){const point=Math.min(length,radius/Math.tan(angle*Math.PI/360));const tip=new THREE.Mesh(new THREE.ConeGeometry(radius*.995,point,64),metal('#a9aeb2'));tip.rotation.x=-Math.PI/2;tip.position.z=point/2;group.add(tip);cylinder(radius*.995,length-point,point,'#a9aeb2');}else cylinder(radius*.995,length,0,'#a9aeb2');}
  else if(corner>0&&corner<=radius&&length>corner){const bodyRadius=radius*.995,bodyCorner=Math.min(corner,bodyRadius),points:THREE.Vector2[]=[new THREE.Vector2(0,0),new THREE.Vector2(bodyRadius-bodyCorner,0)];for(let i=0;i<=12;i++){const a=-Math.PI/2+i*Math.PI/24;points.push(new THREE.Vector2(bodyRadius-bodyCorner+bodyCorner*Math.cos(a),bodyCorner+bodyCorner*Math.sin(a)));}points.push(new THREE.Vector2(bodyRadius,length),new THREE.Vector2(0,length));const mesh=new THREE.Mesh(new THREE.LatheGeometry(points,64),metal('#a5a9a4'));mesh.rotation.x=Math.PI/2;group.add(mesh);}
  else cylinder(radius*.995,length,0,'#a5a9a4');
  const neckEnd=neck>0&&reach>length?reach:length;
  if(neckEnd>length)cylinder(neck/2,neckEnd-length,length,'#aeb4b6');
  // The measured cut, neck (when supplied), and measured shank meet without
  // a gap. A missing cutting length starts the shank at the tip; its diameter
  // remains the catalogue shank diameter, never a guessed cutting diameter.
  const shankStart=Math.max(0,neckEnd),shankEnd=Math.max(colletStart,total,shankStart);
  cylinder(shank/2,shankEnd-shankStart,shankStart,'#c4c9cb');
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
  const add=(name:string,start:number,color:string)=>{const dd=dims(name),r=number(dd.outer_diameter)/2,sourceLength=number(dd.length),h=sourceLength>0?sourceLength:r>0?Math.max(3,Math.min(14,r*.75)):0;if(r>0&&sourceLength<=0)group.userData[`${name}DisplayExtentAssumed`]=true;cylinder(r,h,start,color);if(r>0&&h>0)seeThrough(group.children[group.children.length-1],SEE_THROUGH[name]);return h;};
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
  for(const fixture of setup.fixtures??[]){if(fixture.kind!=='box'||fixture.size_mm.length!==3||fixture.no_safe_grip)continue;
    if(fixture.soft_jaw_cutout){const geometry=softJawGeometry(fixture);if(!geometry){group.userData.softJawUnavailable=true;continue;}group.add(new THREE.Mesh(geometry,metal('#9ca7ac',.58)));continue;}
    const mesh=new THREE.Mesh(new THREE.BoxGeometry(...fixture.size_mm as [number,number,number]),metal('#879097',.5));
    mesh.position.fromArray(fixture.center_world_mm);
    if(fixture.frame?.length===3){const f=fixture.frame,m=new THREE.Matrix4().set(f[0][0],f[1][0],f[2][0],0,f[0][1],f[1][1],f[2][1],0,f[0][2],f[1][2],f[2][2],0,0,0,0,1);mesh.quaternion.setFromRotationMatrix(m);}
    group.add(mesh);
  }
  return group;
}

/** Extrude the sampled part-outline complement through a jaw's measured box. */
export function softJawGeometry(fixture:NonNullable<MachiningProcessData['setups'][number]['fixtures']>[number]):THREE.BufferGeometry|undefined {
  const cutout=fixture.soft_jaw_cutout,box=fixture.local_bbox_mm;
  if(!cutout||!box||box.length!==2||box.some(row=>row.length!==3||row.some(v=>!Number.isFinite(v)))||cutout.encoding!=='bitset+base64'||cutout.clearance_mm!==0)return undefined;
  const [ny,nx]=cutout.shape_yx,pitch=cutout.pitch_mm;
  if(!Number.isSafeInteger(nx)||!Number.isSafeInteger(ny)||nx<1||ny<1||nx*ny>2_000_000||!Number.isFinite(pitch)||pitch<=0||!cutout.origin_local_xy_mm?.every(Number.isFinite))return undefined;
  const frame=cutout.frame??setupFrame(fixture.frame);
  if(!frame||frame.length!==3||frame.some(row=>row.length!==3||row.some(v=>!Number.isFinite(v))))return undefined;
  let bytes:Uint8Array;
  try{const raw=atob(cutout.mask_base64);if(raw.length!==Math.ceil(nx*ny/8))return undefined;bytes=new Uint8Array(raw.length);for(let i=0;i<raw.length;i++)bytes[i]=raw.charCodeAt(i);}catch{return undefined;}
  const [x0,y0]=cutout.origin_local_xy_mm,z0=box[0][2],z1=box[1][2],xmax=box[1][0],ymax=box[1][1];
  if(z1<=z0||xmax<=x0||ymax<=y0)return undefined;
  const present=(x:number,y:number)=>x>=0&&x<nx&&y>=0&&y<ny&&(bytes[(y*nx+x)>>3]&(1<<((y*nx+x)&7)))===0;
  const xx=(i:number)=>Math.max(box[0][0],Math.min(xmax,x0+i*pitch)),yy=(j:number)=>Math.max(box[0][1],Math.min(ymax,y0+j*pitch));
  const positions:number[]=[],local=(x:number,y:number,z:number):[number,number,number]=>[frame[0][0]*x+frame[1][0]*y+frame[2][0]*z,frame[0][1]*x+frame[1][1]*y+frame[2][1]*z,frame[0][2]*x+frame[1][2]*y+frame[2][2]*z];
  const quad=(a:[number,number,number],b:[number,number,number],c:[number,number,number],d:[number,number,number])=>{for(const p of [a,b,c,a,c,d])positions.push(...local(...p));};
  const used=new Uint8Array(nx*ny);
  for(let y=0;y<ny;y++)for(let x=0;x<nx;x++){
    if(!present(x,y)||used[y*nx+x])continue;
    let width=1;while(x+width<nx&&present(x+width,y)&&!used[y*nx+x+width])width++;
    let height=1,extend=true;while(y+height<ny&&extend){for(let dx=0;dx<width;dx++)if(!present(x+dx,y+height)||used[(y+height)*nx+x+dx]){extend=false;break;}if(extend)height++;}
    for(let dy=0;dy<height;dy++)for(let dx=0;dx<width;dx++)used[(y+dy)*nx+x+dx]=1;
    const xa=xx(x),xb=xx(x+width),ya=yy(y),yb=yy(y+height);
    quad([xa,ya,z1],[xb,ya,z1],[xb,yb,z1],[xa,yb,z1]);
    quad([xa,yb,z0],[xb,yb,z0],[xb,ya,z0],[xa,ya,z0]);
  }
  for(let x=0;x<=nx;x++)for(let y=0;y<ny;){const left=present(x-1,y),right=present(x,y);if(left===right){y++;continue;}const start=y,sign=left?1:-1;while(y<ny&&present(x-1,y)!==present(x,y)&&(present(x-1,y)?1:-1)===sign)y++;const xp=xx(x),ya=yy(start),yb=yy(y);if(sign>0)quad([xp,ya,z0],[xp,yb,z0],[xp,yb,z1],[xp,ya,z1]);else quad([xp,ya,z1],[xp,yb,z1],[xp,yb,z0],[xp,ya,z0]);}
  for(let y=0;y<=ny;y++)for(let x=0;x<nx;){const lower=present(x,y-1),upper=present(x,y);if(lower===upper){x++;continue;}const start=x,sign=lower?1:-1;while(x<nx&&present(x,y-1)!==present(x,y)&&(present(x,y-1)?1:-1)===sign)x++;const yp=yy(y),xa=xx(start),xb=xx(x);if(sign>0)quad([xb,yp,z0],[xa,yp,z0],[xa,yp,z1],[xb,yp,z1]);else quad([xa,yp,z0],[xb,yp,z0],[xb,yp,z1],[xa,yp,z1]);}
  const geometry=new THREE.BufferGeometry();geometry.setAttribute('position',new THREE.Float32BufferAttribute(positions,3));geometry.computeVertexNormals();return geometry;
}

const setupFrame=(frame:number[][]):number[][]|undefined=>frame?.length===3?frame:undefined;

export function createTable(origin:readonly number[],size:readonly number[]):THREE.Mesh {
  const width=Math.max(size[0]*1.12,12),depth=Math.max(size[1]*1.12,12),height=Math.max(3,Math.min(size[2]*.08,12));
  const mesh=new THREE.Mesh(new THREE.BoxGeometry(width,depth,height),new THREE.MeshStandardMaterial({color:'#5d6870',metalness:.34,roughness:.72}));
  mesh.position.set(origin[0]+size[0]/2,origin[1]+size[1]/2,origin[2]-height/2-2);
  return mesh;
}

export function placeTableForSetup(table:THREE.Mesh,center:THREE.Vector3,size:THREE.Vector3,orientation:THREE.Quaternion,fixtures?:THREE.Object3D):void {
  const half=new THREE.Vector3(size.x/2,size.y/2,size.z/2);
  const m=new THREE.Matrix4().makeRotationFromQuaternion(orientation),e=m.elements;
  const extent=new THREE.Vector3(Math.abs(e[0])*half.x+Math.abs(e[4])*half.y+Math.abs(e[8])*half.z,Math.abs(e[1])*half.x+Math.abs(e[5])*half.y+Math.abs(e[9])*half.z,Math.abs(e[2])*half.x+Math.abs(e[6])*half.y+Math.abs(e[10])*half.z);
  const bounds=new THREE.Box3(center.clone().sub(extent),center.clone().add(extent));
  if(fixtures){fixtures.updateWorldMatrix(true,true);const box=new THREE.Box3().setFromObject(fixtures);if(!box.isEmpty())bounds.union(box);}
  const height=(table.geometry as THREE.BoxGeometry).parameters.depth;
  const base=(table.geometry as THREE.BoxGeometry).parameters;
  table.scale.set(Math.max(12,bounds.max.x-bounds.min.x+4)/base.width,Math.max(12,bounds.max.y-bounds.min.y+4)/base.height,1);
  table.position.set((bounds.min.x+bounds.max.x)/2,(bounds.min.y+bounds.max.y)/2,bounds.min.z-height/2);
}

/** Cells [from, to) of the blank when it is a block, otherwise null: a round bar has empty corners and no box as outline. */
export function blankBlock(removal:ArrayLike<number>,shape:readonly number[],firstTick:number):{from:[number,number,number];to:[number,number,number]}|null {
  const [nx,ny,nz]=shape,from:[number,number,number]=[nx,ny,nz],to:[number,number,number]=[0,0,0];
  for(let z=0,i=0;z<nz;z++)for(let y=0;y<ny;y++)for(let x=0;x<nx;x++,i++)if(removal[i]>=firstTick){
    if(x<from[0])from[0]=x;if(x>=to[0])to[0]=x+1;if(y<from[1])from[1]=y;if(y>=to[1])to[1]=y+1;if(z<from[2])from[2]=z;if(z>=to[2])to[2]=z+1;
  }
  if(!(to[0]>from[0]))return null;
  const filled=[from[0],to[0]-1].every(x=>[from[1],to[1]-1].every(y=>[from[2],to[2]-1].every(z=>removal[x+nx*(y+ny*z)]>=firstTick)));
  return filled?{from,to}:null;
}

export function frameCamera(camera:THREE.PerspectiveCamera,target:THREE.Vector3,size:THREE.Vector3,viewingSetup=new THREE.Quaternion()):void {
  const span=Math.max(size.x,size.y,size.z,1),v=new THREE.Vector3(.85,-1.7,.56).normalize().applyQuaternion(viewingSetup);
  const focus=target.clone().add(new THREE.Vector3(0,0,span*.12));
  camera.fov=32;camera.up.set(0,0,1);camera.position.copy(focus).addScaledVector(v,span*3.2*(camera.aspect<1.6?1.12:1));camera.lookAt(focus);camera.userData.homeTarget=focus;
  camera.near=Math.max(.01,span/10000);camera.far=span*30;camera.updateProjectionMatrix();
}
