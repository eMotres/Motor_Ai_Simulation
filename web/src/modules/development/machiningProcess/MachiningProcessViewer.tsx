import { processMessage } from './processMessages';
﻿import { useEffect, useMemo, useRef, useState } from 'react';
import { Alert, Box, Button, FormControl, MenuItem, Paper, Select, Slider, Stack, Typography } from '@mui/material';
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { createRemovalSurfaceWorker, decodeRemovalPayload, decodeFullTipMap, fullRasterPosition, componentContactColor, operationSampleOffsets, pointAtRouteTick, type RemovalEncoding, type FullPathSpec, type DecodedFullTipMap } from './processReplay';
import { readView, writeView } from '../../../lib/viewMemory';

export type ProcessPoint = { x:number; y:number; z:number; kind?:string; time_tick?:number; tick?:number };
export type ProcessOperation = {
  id:string; index:number; name:string; stage:'rough'|'finish'|'other'; kind:string; setup_index:number; path_sample_start?:number;time_start_tick?:number;time_end_tick?:number;
  full_path_spec?:FullPathSpec;
  frame:number[][]|null; axis_world?:number[]|null; path:ProcessPoint[];
  turning_profile?:{axis?:number[];axis_origin_mm?:number[]};
  tool?:{name?:string;catalogue_id?:string;dimensions_mm?:Record<string,number|null>;assembly?:Record<string,unknown>;missing_dimensions?:string[]};
  cutting_minutes:number; total_minutes?:number|null; feed_mm_min?:number; unsupported_reason?:string;
};
export type MachiningProcessData = {
  schema_version:number; units:'mm'; is_nc_program:false; resolution_mm:number;
  calculation:{seconds:number;mesh_target?:{removed_target_voxels?:number};collision_report_limit_reached?:boolean;volume_check?:{checker_mm3:number|null;replay_mm3:number|null;relative_difference_pct:number|null;within_2_percent:boolean|null;target_cells_removed?:number|null;target_cells_removed_beyond_one_cell?:number|null;deep_target_gouge_mm3?:number|null}};
  operations:ProcessOperation[];
  setups:Array<{index:number;id:string;axis:number[];frame:number[][];stock_bbox_mm:number[][];clamp_geometry_status:string;fixtures?:Array<{kind:'box';frame:number[][];center_world_mm:number[];size_mm:number[];assumed:true}>}>;
  stock:{origin_mm:number[]|null;shape:number[]|null;pitch_mm:number|null;encoding:RemovalEncoding;removed_at_base64:string|null;valid?:boolean;reason?:string;stock_shape?:'box'|'round'};
  time_fields?:Array<{setup_index:number;shape:number[];origin_mm:number[];pitch_mm:number;encoding:RemovalEncoding;removed_at_base64:string}>;
  collisions:Array<{operation_id:string;component:string;place?:string;against?:string;point_mm?:number[];checker_agrees?:boolean;detail?:string;sample_index?:number;approximation_mm?:number}>;
  verdict:{checker_verdict:string;animation_collision_verdict:string;agrees:boolean|null;coverage:number;notes:string[]}; limits:string[];
};

const finite=(v:unknown):number=>typeof v==='number'&&Number.isFinite(v)?v:0;
const object=(value:unknown):Record<string,unknown>=>value&&typeof value==='object'&&!Array.isArray(value)?value as Record<string,unknown>:{};
const stageKey=(stage:string)=>stage==='rough'?'roughMilling':stage==='finish'?'finishMilling':'otherStage';
const decodeView=(v:unknown):{index:number;fraction:number}|null=>{if(!v||typeof v!=='object'||Array.isArray(v))return null;const p=v as {index?:unknown;fraction?:unknown};return Number.isInteger(p.index)&&typeof p.fraction==='number'&&Number.isFinite(p.fraction)?{index:Math.max(0,p.index as number),fraction:Math.max(0,Math.min(1,p.fraction))}:null;};
function disposeTree(root:THREE.Object3D){root.traverse(o=>{const m=o as THREE.Mesh;if(m.geometry)m.geometry.dispose();const mats=Array.isArray(m.material)?m.material:[m.material];mats.filter(Boolean).forEach(x=>x.dispose());});}
function frameQuaternion(frame:number[][]|null,axis:number[]|null|undefined):THREE.Quaternion {
  if(frame?.length===3){const f=frame;const m=new THREE.Matrix4().set(f[0][0],f[1][0],f[2][0],0,f[0][1],f[1][1],f[2][1],0,f[0][2],f[1][2],f[2][2],0,0,0,0,1);return new THREE.Quaternion().setFromRotationMatrix(m);}
  if(axis?.length===3){const direction=new THREE.Vector3(axis[0],axis[1],axis[2]).normalize();if(direction.lengthSq()>0)return new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0,0,1),direction);}
  return new THREE.Quaternion();
}

/** Replays the stored removal field and stored paths. It never synthesizes a path or a target shape. */
export default function MachiningProcessViewer({data,t,onClose,memoryKey}:{data:MachiningProcessData;t:(key:string,vars?:Record<string,unknown>)=>string;onClose:()=>void;memoryKey:string}) {
  const canvasHost=useRef<HTMLDivElement>(null), cutterRef=useRef<THREE.Group|null>(null), stockRef=useRef<THREE.Mesh|null>(null), stockPivotRef=useRef<THREE.Group|null>(null), fixtureGroups=useRef<Map<number,THREE.Group>>(new Map()), stockCutoff=useRef({value:-1}), requestSceneDraw=useRef<()=>void>(()=>{}), surfaceWorker=useRef<ReturnType<typeof createRemovalSurfaceWorker>|null>(null);
  const saved=useMemo(()=>readView(`machining.process.${memoryKey}`,decodeView),[memoryKey]);
  const [opIndex,setOpIndex]=useState(()=>Math.min(saved?.index??0,Math.max(0,data.operations.length-1))),[fraction,setFraction]=useState(()=>saved?.fraction??0),[playing,setPlaying]=useState(false),[speed,setSpeed]=useState(30);
  const op=data.operations[Math.min(opIndex,Math.max(0,data.operations.length-1))];
  const offsets=useMemo(()=>{const derived=operationSampleOffsets(data.operations);return data.operations.map((o,i)=>o.path_sample_start??derived[i]??0);},[data.operations]);
  const shape=Array.isArray(data.stock.shape)?data.stock.shape:[0,0,0];
  const voxelCount=shape.reduce((a,b)=>a*Math.max(0,Math.floor(b)),1);
  const [removal,setRemoval]=useState<Uint16Array|Uint32Array|null>(null),[renderedTick,setRenderedTick]=useState<number|null>(null);
  const [decodeFailed,setDecodeFailed]=useState(false);
  const [fullTipState,setFullTipState]=useState<{operation:ProcessOperation;map:DecodedFullTipMap}|null>(null);
  useEffect(()=>{let live=true;const spec=op?.full_path_spec;if(!op||!spec?.tip_map)return;void decodeFullTipMap(spec).then(map=>{if(live&&map)setFullTipState({operation:op,map});}).catch(()=>{});return()=>{live=false;};},[op]);
  const fullTipMap=fullTipState?.operation===op?fullTipState.map:undefined;
  useEffect(()=>{let live=true;setRemoval(null);setDecodeFailed(false);if(!data.stock.removed_at_base64||data.stock.valid===false)return;void decodeRemovalPayload(data.stock.removed_at_base64,voxelCount,data.stock.encoding).then(value=>{if(live)setRemoval(value);}).catch(()=>{if(live){setRemoval(new Uint32Array(0));setDecodeFailed(true);}});return()=>{live=false;};},[data.stock.removed_at_base64,data.stock.encoding,data.stock.valid,voxelCount]);
  const cutoff=typeof op?.time_start_tick==='number'&&typeof op?.time_end_tick==='number'
    ? Math.floor(op.time_start_tick+(op.time_end_tick-op.time_start_tick+1)*fraction)-1
    : (offsets[opIndex]??0)+Math.floor((op?.path.length??0)*fraction)-1;
  const selectOp=(i:number)=>{const next=Math.max(0,Math.min(data.operations.length-1,i));setOpIndex(next);setFraction(0);};
  useEffect(()=>{if(playing)return;const timer=window.setTimeout(()=>writeView(`machining.process.${memoryKey}`,{index:opIndex,fraction}),250);return()=>window.clearTimeout(timer);},[memoryKey,opIndex,fraction,playing]);

  useEffect(()=>{
    const host=canvasHost.current;
    if(!host||!removal||removal.length!==voxelCount||data.stock.valid===false||!data.stock.origin_mm||!data.stock.pitch_mm||shape.some(v=>!Number.isFinite(v)||v<=0))return;
    const scene=new THREE.Scene();scene.background=new THREE.Color('#111827');
    const camera=new THREE.PerspectiveCamera(42,1,.1,100000);
    const renderer=new THREE.WebGLRenderer({antialias:true,alpha:false,powerPreference:'low-power'});renderer.setPixelRatio(Math.min(window.devicePixelRatio||1,1.5));renderer.outputColorSpace=THREE.SRGBColorSpace;host.appendChild(renderer.domElement);
    const controls=new OrbitControls(camera,renderer.domElement);controls.enableDamping=false;
    scene.add(new THREE.HemisphereLight(0xffffff,0x29354a,2));const light=new THREE.DirectionalLight(0xffffff,2.4);light.position.set(-1,-2,3);scene.add(light);
    const [nx,ny,nz]=shape.map(Math.floor),pitch=data.stock.pitch_mm,origin=data.stock.origin_mm;
    const geometry=new THREE.BufferGeometry();
    const center=new THREE.Vector3(origin[0]+nx*pitch/2,origin[1]+ny*pitch/2,origin[2]+nz*pitch/2);const localOrigin=new THREE.Vector3(origin[0]-center.x,origin[1]-center.y,origin[2]-center.z);
    const material=new THREE.MeshStandardMaterial({color:'#aeb8c4',roughness:.72,metalness:.08});
    const stockPivot=new THREE.Group();stockPivotRef.current=stockPivot;stockPivot.position.copy(center);stockPivot.userData.center=center.toArray();scene.add(stockPivot);
    const stock=new THREE.Mesh(geometry,material);stock.frustumCulled=false;stockPivot.add(stock);stockRef.current=stock;
    setRenderedTick(null);const compact=data.stock.encoding.includes('uint16'),mesher=createRemovalSurfaceWorker((positions,normals,tick)=>{if(!stockRef.current)return;const next=new THREE.BufferGeometry();next.setAttribute('position',new THREE.BufferAttribute(positions,3));next.setAttribute('normal',new THREE.BufferAttribute(normals,3));stockRef.current.geometry.dispose();stockRef.current.geometry=next;setRenderedTick(tick);requestSceneDraw.current();});surfaceWorker.current=mesher;mesher.initialize(removal,[nx,ny,nz],pitch,[localOrigin.x,localOrigin.y,localOrigin.z],stockCutoff.current.value,compact?65535:0xffffffff,compact?1:0);
    fixtureGroups.current.clear();for(const setup of data.setups){const group=new THREE.Group();group.visible=setup.index===(data.operations[0]?.setup_index??0);fixtureGroups.current.set(setup.index,group);scene.add(group);for(const fixture of setup.fixtures??[]){if(fixture.kind!=='box'||fixture.size_mm.length!==3||fixture.center_world_mm.length!==3)continue;const box=new THREE.Mesh(new THREE.BoxGeometry(fixture.size_mm[0],fixture.size_mm[1],fixture.size_mm[2]),new THREE.MeshStandardMaterial({color:'#f59e0b',transparent:true,opacity:.26,depthWrite:false,wireframe:true}));box.position.set(...fixture.center_world_mm as [number,number,number]);box.quaternion.copy(frameQuaternion(fixture.frame,null));group.add(box);}}
    const lineRoot=new THREE.Group();scene.add(lineRoot);for(const operation of data.operations){if(operation.path.length<2)continue;const pathGeometry=new THREE.BufferGeometry();pathGeometry.setFromPoints(operation.path.map(p=>new THREE.Vector3(p.x,p.y,p.z)));lineRoot.add(new THREE.Line(pathGeometry,new THREE.LineBasicMaterial({color:operation.stage==='rough'?'#38bdf8':operation.stage==='finish'?'#a78bfa':'#94a3b8'})));}
    const cutter=new THREE.Group();cutterRef.current=cutter;scene.add(cutter);
    const bounds=new THREE.Box3().setFromCenterAndSize(center,new THREE.Vector3(nx*pitch,ny*pitch,nz*pitch));const size=bounds.getSize(new THREE.Vector3());controls.target.copy(center);camera.position.copy(center).add(new THREE.Vector3(Math.max(size.x,size.y,size.z)*1.25,-Math.max(size.x,size.y,size.z)*1.55,Math.max(size.x,size.y,size.z)*1.15));camera.near=Math.max(.01,Math.max(size.x,size.y,size.z)/10000);camera.far=Math.max(size.x,size.y,size.z)*30;camera.updateProjectionMatrix();
    let raf=0;const draw=()=>{raf=0;controls.update();renderer.render(scene,camera);};const requestDraw=()=>{if(!raf)raf=requestAnimationFrame(draw);};
    requestSceneDraw.current=requestDraw;controls.addEventListener('change',requestDraw);
    const resize=()=>{const w=Math.max(1,host.clientWidth),h=Math.max(1,host.clientHeight);renderer.setSize(w,h,false);camera.aspect=w/h;camera.updateProjectionMatrix();requestDraw();};const observer=new ResizeObserver(resize);observer.observe(host);resize();
    return()=>{surfaceWorker.current?.dispose();surfaceWorker.current=null;requestSceneDraw.current=()=>{};if(raf)cancelAnimationFrame(raf);controls.removeEventListener('change',requestDraw);observer.disconnect();controls.dispose();disposeTree(scene);renderer.dispose();renderer.domElement.remove();stockRef.current=null;cutterRef.current=null;stockPivotRef.current=null;fixtureGroups.current.clear();};
  },[data,removal,shape,voxelCount]);

  // Build measured cutter and holder solids only when the operation changes; progress updates only move them.
  useEffect(()=>{
    const cutter=cutterRef.current;if(!cutter||!op)return;
    while(cutter.children.length){const child=cutter.children[0];cutter.remove(child);disposeTree(child);}
    const d=op.tool?.dimensions_mm??{},cutting=finite(d.cutting_diameter),corner=finite(d.corner_radius),cutLength=finite(d.cutting_length),total=finite(d.total_length),shank=finite(d.shank_diameter),neck=finite(d.neck_diameter),free=finite(d.free_length),reach=finite(d.reach),flutes=Math.max(0,Math.min(16,Math.floor(finite(d.flutes))));
    const cylinder=(r:number,len:number,z:number,color:string)=>{if(r<=0||len<=0)return;const mesh=new THREE.Mesh(new THREE.CylinderGeometry(r,r,len,16),new THREE.MeshStandardMaterial({color,metalness:.75,roughness:.25}));mesh.rotation.x=Math.PI/2;mesh.position.z=z;cutter.add(mesh);};
    const radius=cutting/2;if(radius>0&&cutLength>0&&corner>0&&corner<=radius){const points:THREE.Vector2[]=[new THREE.Vector2(0,0),new THREE.Vector2(radius-corner,0)];for(let i=0;i<=8;i++){const a=-Math.PI/2+(Math.PI/2)*i/8;points.push(new THREE.Vector2(radius-corner+corner*Math.cos(a),corner+corner*Math.sin(a)));}points.push(new THREE.Vector2(radius,cutLength),new THREE.Vector2(0,cutLength));const mesh=new THREE.Mesh(new THREE.LatheGeometry(points,24),new THREE.MeshStandardMaterial({color:'#e6b422',metalness:.75,roughness:.25}));mesh.rotation.x=Math.PI/2;cutter.add(mesh);}else cylinder(radius,cutLength,cutLength/2,'#e6b422');
    const clamped=free>0?Math.min(free,total||free):cutLength,neckExtent=reach>0?Math.min(reach,clamped):0,neckLength=Math.max(0,neckExtent-cutLength);cylinder(neck/2,neckLength,cutLength+neckLength/2,'#d4a72c');const shankStart=Math.max(cutLength,neckExtent);cylinder(shank/2,Math.max(0,total-shankStart),shankStart+Math.max(0,total-shankStart)/2,'#cbd5e1');
    if(flutes>0&&cutting>0&&cutLength>0){for(let f=0;f<flutes;f++){const points:THREE.Vector3[]=[];for(let i=0;i<20;i++){const z=cutLength*i/19,angle=2*Math.PI*f/flutes+z/cutLength*Math.PI*1.6;points.push(new THREE.Vector3(Math.cos(angle)*radius*.96,Math.sin(angle)*radius*.96,z));}const g=new THREE.BufferGeometry().setFromPoints(points);cutter.add(new THREE.Line(g,new THREE.LineBasicMaterial({color:'#815c12'})));}}
    const assembly=object(op.tool?.assembly),dims=(name:string)=>object(object(assembly[name]).dimensions_mm);const component=(name:string,fromTip:number,color:string)=>{const componentDims=dims(name),r=finite(componentDims.outer_diameter),len=finite(componentDims.length);if(fromTip>0&&r>0&&len>0)cylinder(r/2,len,fromTip+len/2,componentContactColor(data.collisions,op.id,name)??color);};
    const freeLength=free||cutLength;component('collet',freeLength,'#7dd3fc');component('nut',freeLength,'#94a3b8');const holder=dims('holder');component('holder',freeLength+finite(holder.start_from_nut_mm),'#64748b');component('spindle_nose',finite(dims('spindle_nose').start_from_tool_tip_mm),'#475569');
  },[op,data.collisions,removal]);
  useEffect(()=>{
    stockCutoff.current.value=cutoff;
    surfaceWorker.current?.setCutoff(cutoff);
    if(stockRef.current){const stockMaterial=stockRef.current.material as THREE.MeshStandardMaterial;const collision=data.collisions.some(c=>c.operation_id===op?.id&&/stock|part/i.test(`${c.against??''} ${c.component}`));stockMaterial.color.set(collision?'#ef4444':'#aeb8c4');}
    fixtureGroups.current.forEach((group,index)=>{group.visible=index===(op?.setup_index??0);});
    if(cutterRef.current)cutterRef.current.visible=!!op?.path.length;
    if(cutterRef.current&&op?.path.length){const full=fullRasterPosition(op.full_path_spec??{},fullTipMap,cutoff+1);const p=full??pointAtRouteTick(op.path,cutoff+1,fraction);if(p){cutterRef.current.position.set(p.x,p.y,p.z);cutterRef.current.quaternion.copy(frameQuaternion(op.frame,op.axis_world));}}
    if(stockPivotRef.current){
      const pivot=stockPivotRef.current,center=new THREE.Vector3().fromArray(pivot.userData.center);
      if(op?.kind.startsWith('turning')){
        const values=op.turning_profile?.axis??op.axis_world??op.frame?.[2]??[0,0,1],axis=new THREE.Vector3().fromArray(values).normalize();
        const axisOrigin=op.turning_profile?.axis_origin_mm,axisPoint=axisOrigin?new THREE.Vector3().fromArray(axisOrigin):center.clone();
        axisPoint.addScaledVector(axis,center.clone().sub(axisPoint).dot(axis));
        pivot.position.copy(axisPoint);stockRef.current?.position.copy(center).sub(axisPoint);
        pivot.quaternion.setFromAxisAngle(axis,fraction*Math.PI*2);
      }else{pivot.position.copy(center);pivot.rotation.set(0,0,0);stockRef.current?.position.set(0,0,0);}
    }
    requestSceneDraw.current();
  },[cutoff,fraction,op,removal,fullTipMap]);
  const operationSeconds=(finite(op?.cutting_minutes)>0?finite(op?.cutting_minutes):finite(op?.total_minutes))*60;
  useEffect(()=>{if(!playing)return;let last=performance.now(),raf=0;const tick=(now:number)=>{const dt=(now-last)/1000;last=now;setFraction(v=>{const next=v+dt*speed/operationSeconds;if(next>=1){if(opIndex>=data.operations.length-1){setPlaying(false);return 1;}setOpIndex(opIndex+1);return 0;}return next;});raf=requestAnimationFrame(tick);};raf=requestAnimationFrame(tick);return()=>cancelAnimationFrame(raf);},[playing,speed,operationSeconds,opIndex,data.operations.length]);

  const volume=data.calculation.volume_check,volumeKnown=!!volume&&typeof volume.relative_difference_pct==='number'&&Number.isFinite(volume.relative_difference_pct),mismatch=volumeKnown&&(volume?.within_2_percent===false||Math.abs(volume?.relative_difference_pct??0)>=2);
  const targetCuts=finite(volume?.target_cells_removed??data.calculation.mesh_target?.removed_target_voxels),deepTargetCuts=finite(volume?.target_cells_removed_beyond_one_cell??targetCuts);
  const deepVolume=finite(volume?.deep_target_gouge_mm3);
  const componentLabel=(name:string)=>{const part=object(object(op?.tool?.assembly)[name]),d=object(part.dimensions_mm),outer=finite(d.outer_diameter),length=finite(d.length),offset=finite(d.start_from_nut_mm??d.start_from_tool_tip_mm),truncated=part.display_truncated===true?` · ${t('machining.truncated')}`:'';return `${t(`machining.component_${name}`)}: ${outer?`Ø${outer} mm`:''}${length?` × ${length} mm`:''}${d.start_from_nut_mm!==undefined||d.start_from_tool_tip_mm!==undefined?` @ ${offset} mm`:''}${outer||length?'':'—'}${truncated}`;};
  if(data.stock.valid===false)return <Paper sx={{p:1.25,mt:1,bgcolor:'var(--panel-2)'}}><Stack direction="row" justifyContent="space-between" alignItems="center"><Typography variant="h6">{t('machining.processTitle')}</Typography><Button onClick={onClose}>{t('machining.close')}</Button></Stack><Alert severity="info" sx={{mt:1}}>{t('machining.notNc')}</Alert><Alert severity="error" sx={{mt:1}}>{t('machining.stockUnavailable')}</Alert></Paper>;
  return <Paper sx={{p:1.25,mt:1,bgcolor:'var(--panel-2)'}}>
    <Stack direction="row" justifyContent="space-between" alignItems="center" gap={1}><Typography variant="h6">{t('machining.processTitle')}</Typography><Button onClick={onClose}>{t('machining.close')}</Button></Stack>
    <Typography sx={{my:.5}}>{t('machining.notNc')}</Typography>
    {(mismatch||deepTargetCuts>0||deepVolume>0)&&<Alert severity="error" sx={{my:.5}}>{t('machining.processNumericalFailure',{difference:volumeKnown?`${volume?.relative_difference_pct?.toFixed(2)}%`:'—',count:Math.floor(targetCuts)})}{deepVolume>0&&` ${t('machining.processDeepRemoval',{volume:deepVolume.toPrecision(3)})}`}</Alert>}
    <Box ref={canvasHost} data-testid="machining-process-scene" data-requested-tick={cutoff} data-rendered-tick={renderedTick??''} data-pose-ready={!op?.full_path_spec?.tip_map||!!fullTipMap} role="img" aria-label={t('machining.processTitle')} sx={{width:'100%',height:{xs:300,sm:430},touchAction:'none',overflow:'hidden'}} />
    <Stack direction="row" gap={.7} alignItems="center" flexWrap="wrap" sx={{mt:1}}>
      <Button onClick={()=>setPlaying(false)}>{t('machining.pause')}</Button><Button onClick={()=>setPlaying(true)} disabled={playing||operationSeconds<=0}>{t('machining.play')}</Button>
      <Button onClick={()=>selectOp(opIndex-1)} disabled={opIndex<=0}>{t('machining.previous')}</Button><Button onClick={()=>selectOp(opIndex+1)} disabled={opIndex>=data.operations.length-1}>{t('machining.next')}</Button>
      <FormControl size="small"><Select value={speed} onChange={e=>setSpeed(Number(e.target.value))} aria-label={t('machining.speed')}><MenuItem value={1}>1×</MenuItem><MenuItem value={10}>10×</MenuItem><MenuItem value={30}>30×</MenuItem><MenuItem value={60}>60×</MenuItem><MenuItem value={120}>120×</MenuItem></Select></FormControl>
      <Slider sx={{flex:'1 1 130px',minWidth:120}} min={0} max={1} step={.001} value={fraction} onChange={(_,v)=>{setPlaying(false);setFraction(v as number);}} aria-label={t('machining.progress')} />
      <FormControl size="small"><Select value={op?.setup_index??0} aria-label={t('machining.setup')} onChange={e=>{const target=data.operations.findIndex(o=>o.setup_index===Number(e.target.value));if(target>=0){setPlaying(false);selectOp(target);}}}>{data.setups.map(s=><MenuItem key={s.index} value={s.index}>{t('machining.setup')} {s.index+1}</MenuItem>)}</Select></FormControl>
    </Stack>
    {op&&<Typography sx={{my:.5}}>{op.name} · {t(`machining.${stageKey(op.stage)}`)} · {op.tool?.name??op.tool?.catalogue_id??t('machining.toolUnknown')} · {finite(op.cutting_minutes).toFixed(2)} {t('machining.minutes')}</Typography>}
    <Stack direction="row" gap={.5} flexWrap="wrap">{data.operations.map((item,i)=><Button key={item.id} data-operation-id={item.id} size="small" variant={i===opIndex?'contained':'outlined'} onClick={()=>{setPlaying(false);selectOp(i);}} sx={{textTransform:'none'}}>{item.name} · {t(`machining.${stageKey(item.stage)}`)} · {item.tool?.name??item.tool?.catalogue_id??'—'} · {finite(item.cutting_minutes).toFixed(1)} {t('machining.minutes')}</Button>)}</Stack>
    <Box component="details" sx={{mt:1}}><Box component="summary" sx={{cursor:'pointer'}}>{t('machining.processDetails')}</Box>
      {decodeFailed&&<Alert severity="error" sx={{my:.5}}>{t('machining.stockUnavailable')}</Alert>}
      {op&&!op.path.length&&<Alert severity="error" sx={{my:.5}}>{t('machining.operationPathUnavailable')}</Alert>}
      {data.limits.map((x,i)=><Alert severity="warning" key={`limit-${i}`} sx={{my:.5}}>{processMessage(x,t)}</Alert>)}
      {data.calculation.collision_report_limit_reached&&<Alert severity="warning" sx={{my:.5}}>{t('machining.collisionReportLimited')}</Alert>}
      {data.verdict.agrees===false&&<Alert severity="error" sx={{my:.5}}>{t('machining.collisionDisagreement')}</Alert>}
      {!data.verdict.agrees&&data.verdict.agrees!==false&&<Alert severity="warning" sx={{my:.5}}>{t('machining.collisionUnknown')}</Alert>}
      {!volumeKnown&&<Alert severity="warning" sx={{my:.5}}>{t('machining.volumeUnavailable')}</Alert>}
      {op?.tool?.missing_dimensions?.length&&<Alert severity="warning" sx={{my:.5}}>{t('machining.missingDimensions',{fields:op.tool.missing_dimensions.join(', ')})}</Alert>}
      {op?.tool?.assembly&&<><Alert severity="warning" sx={{my:.5}}>{t('machining.assemblyDimensions',{collet:componentLabel('collet'),nut:componentLabel('nut'),holder:componentLabel('holder'),nose:componentLabel('spindle_nose')})}</Alert><Typography>{t('machining.assemblyPositionNote')}</Typography>{Object.entries(op.tool.assembly).map(([name,value])=>{const part=object(value);return part.standard||part.source_url?<Typography key={name}>{t(`machining.component_${name}`)}: {String(part.standard??'')} {typeof part.source_url==='string'&&<a href={String(part.source_url)} target="_blank" rel="noreferrer">{t('machining.standardSource')}</a>}</Typography>:null;})}{finite(op.tool.dimensions_mm?.neck_diameter)>0&&finite(op.tool.dimensions_mm?.reach)<=0&&<Typography>{t('machining.neckLengthMissing')}</Typography>}</>}
      {(data.setups.find(s=>s.index===op?.setup_index)?.fixtures??[]).map((fixture,i)=><Alert severity="warning" key={`${op?.setup_index}-${i}`} sx={{mt:.5}}>{t('machining.fixtureCheck')}: {fixture.size_mm.map(v=>v.toFixed(2)).join(' × ')} mm</Alert>)}
      {data.collisions.map((c,i)=><Alert key={`${c.operation_id}-${i}`} severity={/clamp|fixture/i.test(`${c.against??''} ${c.place??''}`)?'warning':'error'} sx={{mt:.5}}>{c.operation_id}: {processMessage(c.component,t)}: {processMessage(c.place??c.against??'',t)}{c.point_mm?` (${c.point_mm.map(v=>v.toFixed(2)).join(', ')} mm)`:''}{c.detail?` — ${processMessage(c.detail,t)}`:''}</Alert>)}
    </Box>
  </Paper>;
}
