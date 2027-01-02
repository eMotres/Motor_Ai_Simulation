import { setupOrder, cutterLabel } from './processLabels';
import { latheDisplayData, latheOrientation, createLatheChuck } from './processLathe';
import { processMessage } from './processMessages';
import { strategyLabel } from './processStrategies';
import type { TimedPolyline } from './processPointCodec';
﻿import { useEffect, useMemo, useRef, useState } from 'react';
import { Alert, Box, Button, FormControl, IconButton, MenuItem, Select, Slider, Stack, ToggleButton, ToggleButtonGroup, Typography, useTheme } from '@mui/material';
import PauseIcon from '@mui/icons-material/Pause';
import PlayArrowIcon from '@mui/icons-material/PlayArrow';
import SkipNextIcon from '@mui/icons-material/SkipNext';
import SkipPreviousIcon from '@mui/icons-material/SkipPrevious';
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';
import { createRemovalSurfaceWorker, decodeRemovalPayload, decodeFullTipMap, fullRasterPosition, operationSampleOffsets, pointAtRouteTick, rasterRank, rasterWalk, rawPoseTickForTimedRemoval, type RemovalEncoding, type FullPathSpec, type DecodedFullTipMap } from './processReplay';
import { readView, writeView } from '../../../lib/viewMemory';
import { createFixtureGroup, createTable, createToolAssembly, frameCamera, blankBlock, placeTableForSetup, setupOrientation } from './processScene';
import { clockText, PLAYBACK_SPEEDS, playbackSpeed, playbackDelta, processTimeline } from './processTimeline';
import { operationClock, prepareOperationClocks } from './processOperationClock';
import { OPERATION_KEYS } from '../operationKeys';
import { volumeDifferencePct } from './processVolume';
import { finishedPieces, pathTrail, rasterTrail, type TrailPieces } from './processTrail';
import { correctAssumedViseSetups, reviewProcessContacts } from './processContactReview';

export type ProcessPoint = { x:number; y:number; z:number; kind?:string; time_tick?:number; tick?:number; axial_mm?:number; target_radius_mm?:number; pass_index?:number; pass_kind?:string };
export type ProcessOperation = {
  id:string; index:number; name:string; stage:'rough'|'finish'|'other'; kind:string; setup_id?:string|null; setup_index:number; path_sample_start?:number;time_start_tick?:number;time_end_tick?:number;
  full_path_spec?:FullPathSpec;
  strategy?:string;strategy_axis?:string|null;strategy_id?:string;strategy_path?:TimedPolyline|null;overhead_minutes?:number;
  motion_clock?:Array<[number,number]>;
  frame:number[][]|null; axis_world?:number[]|null; path:ProcessPoint[];
  turning_profile?:{axis?:number[];axis_origin_mm?:number[];clock?:string;internal?:boolean;chucking_reversed?:boolean; grip_axial_interval_mm?:number[]; cut_axial_interval_mm?:number[]; held_radius_mm?:number; grip_length_mm?:number};
  tool?:{name?:string;catalogue_id?:string;dimensions_mm?:Record<string,number|null>;assembly?:Record<string,unknown>;missing_dimensions?:string[]};
  cutting_minutes:number; total_minutes?:number|null; removed_cells?:number|null; removed_volume_mm3?:number|null; feed_mm_min?:number; unsupported_reason?:string;
};
export type MachiningProcessData = {
  schema_version:number; units:'mm'; is_nc_program:false; resolution_mm:number;
  calculation:{seconds:number;mesh_target?:{removed_target_voxels?:number};collision_report_limit_reached?:boolean;volume_check?:{checker_mm3:number|null;replay_mm3:number|null;relative_difference_pct:number|null;within_2_percent:boolean|null;target_cells_removed?:number|null;target_cells_removed_beyond_one_cell?:number|null;deep_target_gouge_mm3?:number|null;expected_mm3?:number|null;checker_selected_uncertain_skin_mm3?:number|null}};
  operations:ProcessOperation[];
  setups:Array<{index:number;id:string;axis:number[];frame:number[][];stock_bbox_mm:number[][];clamp_geometry_status:string;fixtures?:Array<{kind:'box';frame:number[][];center_world_mm:number[];size_mm:number[];assumed:true;shape_assumption?:string;local_bbox_mm?:number[][]|null;no_safe_grip?:boolean;soft_jaw_cutout?:{origin_local_xy_mm:number[];pitch_mm:number;shape_yx:number[];encoding:string;mask_base64:string;clearance_mm:number;frame:number[][]}|null}>}>;
  workholding?:{status:string;setup_1_id?:string;setup_2_id?:string;jaw_top_local_z_mm?:number|null;base_top_local_z_mm?:number|null;base_volume_mm3?:number|null;extra_minutes_estimate?:number|null;estimate_basis?:string;base_removed_in_setup_2_mm3?:number|null;route_minutes_unchanged?:boolean;assumed_stock_extension_mm?:number|null;assumed_support_depth_below_target_mm?:number|null};
  stock:{origin_mm:number[]|null;shape:number[]|null;pitch_mm:number|null;encoding:RemovalEncoding;removed_at_base64:string|null;valid?:boolean;reason?:string;stock_shape?:'box'|'round'};
  time_fields?:Array<{setup_index:number;shape:number[];origin_mm:number[];pitch_mm:number;encoding:RemovalEncoding;removed_at_base64:string}>;
  collisions:Array<{operation_id:string;component:string;place?:string;against?:string;point_mm?:number[];checker_agrees?:boolean;detail?:string;sample_index?:number;approximation_mm?:number}>;
  verdict:{checker_verdict:string;animation_collision_verdict:string;agrees:boolean|null;coverage:number;notes:string[]}; limits:string[];
};

const BLANK_SHOWN_MS=1500;
const finite=(v:unknown):number=>typeof v==='number'&&Number.isFinite(v)?v:0;
const object=(value:unknown):Record<string,unknown>=>value&&typeof value==='object'&&!Array.isArray(value)?value as Record<string,unknown>:{};
const contactKey=(classification:string)=>({confirmed_physical:'contactConfirmed',assumed_fixture:'contactAssumedFixture',target_surface_grid:'contactTargetGrid',target_removal_unresolved:'contactTargetUnresolved',assumed_assembly:'contactAssumedAssembly',shank_geometry_unresolved:'contactShankUnresolved',shank_clearance_unresolved:'contactShankUnresolved',unresolved_material_contact:'contactMaterialUnresolved'} as Record<string,string>)[classification]??'contactUnknown';
function clipPathSegment(a:THREE.Vector3,b:THREE.Vector3,limit:number):[THREE.Vector3,THREE.Vector3]|undefined {let low=0,high=1;for(const axis of ['x','y','z'] as const){const start=a[axis],delta=b[axis]-start;if(Math.abs(delta)<1e-12){if(start< -limit||start>limit)return undefined;continue;}const t0=(-limit-start)/delta,t1=(limit-start)/delta;low=Math.max(low,Math.min(t0,t1));high=Math.min(high,Math.max(t0,t1));if(low>high)return undefined;}return [a.clone().lerp(b,low),a.clone().lerp(b,high)];}
const decodeView=(v:unknown):{fraction:number}|null=>{if(!v||typeof v!=='object'||Array.isArray(v))return null;const p=v as {version?:unknown;fraction?:unknown};return p.version===3&&typeof p.fraction==='number'&&Number.isFinite(p.fraction)?{fraction:Math.max(0,Math.min(1,p.fraction))}:null;};
type DrawnTrail = { cut:{line:THREE.LineSegments;ends:number[]}; recentCut:{line:THREE.LineSegments;ends:number[]}; link:{line:THREE.LineSegments;ends:number[]}; recent:number };
/** Shows only what the tip has already travelled; moves above the part disappear after a short while. */
function drawTrail(trail:DrawnTrail,clock:number){trail.cut.line.geometry.setDrawRange(0,finishedPieces(trail.cut.ends,clock)*2);for(const part of [trail.recentCut,trail.link]){const first=finishedPieces(part.ends,clock-trail.recent),last=finishedPieces(part.ends,clock);part.line.geometry.setDrawRange(first*2,(last-first)*2);}}
/** Height of the jaws' top along the spindle axis of a setup, in the coordinates of the tip maps. */
export function jawTopAlongSpindle(setup:MachiningProcessData['setups'][number]|undefined):number|undefined{if(!setup?.fixtures?.length)return undefined;const axis=new THREE.Vector3().fromArray(setup.axis).normalize();return Math.max(...setup.fixtures.map(f=>axis.dot(new THREE.Vector3().fromArray(f.center_world_mm))+f.frame.reduce((sum,row,i)=>sum+Math.abs(axis.dot(new THREE.Vector3().fromArray(row)))*f.size_mm[i]/2,0)));}
function disposeTree(root:THREE.Object3D){root.traverse(o=>{const m=o as THREE.Mesh;if(m.geometry)m.geometry.dispose();const mats=Array.isArray(m.material)?m.material:[m.material];mats.filter(Boolean).forEach(x=>x.dispose());});}

/** Replays source paths and removal through one feed clock; safe rapid links are display-only. */
export type MachiningViewerController = { seek:(fraction:number)=>void; getState:()=>{fraction:number;operationId:string|null;requestedTick:number;renderedTick:number|null;poseReady:boolean;setupReady:boolean} };
export default function MachiningProcessViewer({data:sourceData,t,active=true,memoryKey,onControllerReady}:{data:MachiningProcessData;t:(key:string,vars?:Record<string,unknown>)=>string;/** False while the 3-D model is shown in the same window. */active?:boolean;memoryKey:string;onControllerReady?:(controller:MachiningViewerController)=>void}) {
  const data=useMemo(()=>latheDisplayData(sourceData),[sourceData]);
  const latheRef=useRef<THREE.Group|null>(null);
  const theme=useTheme();
  const canvasHost=useRef<HTMLDivElement>(null), cutterRef=useRef<THREE.Group|null>(null), stockRef=useRef<THREE.Mesh|null>(null), stockPivotRef=useRef<THREE.Group|null>(null), sceneRootRef=useRef<THREE.Group|null>(null), tableRef=useRef<THREE.Mesh|null>(null), markerRef=useRef<THREE.Mesh|null>(null), pathRootRef=useRef<THREE.Group|null>(null), trailRef=useRef<DrawnTrail|null>(null), fixtureGroups=useRef<Map<number,THREE.Group>>(new Map()), stockCutoff=useRef({value:-1}), surfaceRevision=useRef(0), requestSceneDraw=useRef<()=>void>(()=>{}), surfaceWorker=useRef<ReturnType<typeof createRemovalSurfaceWorker>|null>(null), homeRef=useRef<()=>void>(()=>{}), sceneRef=useRef<THREE.Scene|null>(null);
  const saved=useMemo(()=>readView(`machining.process.${memoryKey}`,decodeView),[memoryKey]);
  const [whole,setWhole]=useState(()=>saved?.fraction??0),[playing,setPlaying]=useState(false),[speed,setSpeed]=useState(()=>readView('machining.process.rate',playbackSpeed)??1),[showPath,setShowPath]=useState(()=>readView('machining.process.path',v=>v===true?true:null)??false);
  const [clockData,setClockData]=useState<typeof data|null>(null);
  const clocksReady=clockData===data;
  const legacyTimeline=useMemo(()=>processTimeline(data.operations),[data.operations]);
  const timeline=useMemo(()=>clocksReady?processTimeline(data.operations,op=>operationClock(op)?.seconds):legacyTimeline,[clocksReady,data.operations,legacyTimeline]);
  const position=timeline.locate(clocksReady?whole:0),opIndex=position.index,fraction=position.local;
  const op=timeline.entries[opIndex];
  const clock=clocksReady&&op?operationClock(op):undefined;
  const clockPose=clock?.at(fraction*clock.seconds);
  const reviewedContacts=useMemo(()=>reviewProcessContacts(data),[data]);
  const displaySetups=useMemo(()=>correctAssumedViseSetups(data.setups),[data.setups]);
  const activeSetup=displaySetups.find(setup=>setup.index===op?.setup_index);
  const noSafeGrip=!!activeSetup&&(activeSetup.clamp_geometry_status.includes('no safe grip')||!!activeSetup.fixtures?.some(fixture=>fixture.no_safe_grip));
  const offsets=useMemo(()=>{const derived=operationSampleOffsets(data.operations);return data.operations.map((o,i)=>o.path_sample_start??derived[i]??0);},[data.operations]);
  const shape=Array.isArray(data.stock.shape)?data.stock.shape:[0,0,0];
  const voxelCount=shape.reduce((a,b)=>a*Math.max(0,Math.floor(b)),1);
  const [removal,setRemoval]=useState<Uint16Array|Uint32Array|null>(null),[renderedTick,setRenderedTick]=useState<number|null>(null);
  const [decodeFailed,setDecodeFailed]=useState(false);
  const [fullTipState,setFullTipState]=useState<{operation:ProcessOperation;map:DecodedFullTipMap}|null>(null);
  useEffect(()=>{let live=true;const spec=op?.full_path_spec;if(!op||!spec?.tip_map)return;void decodeFullTipMap(spec).then(map=>{if(live&&map)setFullTipState({operation:op,map});}).catch(()=>{});return()=>{live=false;};},[op]);
  const fullTipMap=clock?.map??(fullTipState?.operation===op?fullTipState.map:undefined);
  useEffect(()=>{let live=true;setRemoval(null);setDecodeFailed(false);if(!data.stock.removed_at_base64||data.stock.valid===false)return;void decodeRemovalPayload(data.stock.removed_at_base64,voxelCount,data.stock.encoding).then(value=>{if(live)setRemoval(value);}).catch(()=>{if(live){setRemoval(new Uint32Array(0));setDecodeFailed(true);}});return()=>{live=false;};},[data.stock.removed_at_base64,data.stock.encoding,data.stock.valid,voxelCount]);
  useEffect(()=>{let live=true;setClockData(null);setPlaying(false);
    if(!removal){if(!data.stock.removed_at_base64)setClockData(data);return;}
    void prepareOperationClocks(data.operations,data.stock,removal,{cancelled:()=>!live}).catch(()=>{}).finally(()=>{if(live)setClockData(data);});
    return()=>{live=false;};
  },[data,removal]);
  useEffect(()=>{if(sceneRef.current){sceneRef.current.background=new THREE.Color(theme.palette.mode==='light'?'#f6f8f9':'#18232b');requestSceneDraw.current();}},[theme.palette.mode]);
  const cutoff=clockPose?Math.floor(clockPose.tick):typeof op?.time_start_tick==='number'&&typeof op?.time_end_tick==='number'
    ? Math.floor(op.time_start_tick+(op.time_end_tick-op.time_start_tick+1)*fraction)-1
    : (offsets[data.operations.indexOf(op)]??0)+Math.floor((op?.path.length??0)*fraction)-1;
  const rawTick=rawPoseTickForTimedRemoval(op?.motion_clock,op?.full_path_spec?.regeneration?.start_tick??(op?.turning_profile?.clock?op.time_start_tick:NaN)??NaN,op?.full_path_spec?.regeneration?.end_tick??(op?.turning_profile?.clock?op.time_end_tick:NaN)??NaN,cutoff);
  const jawTop=useMemo(()=>jawTopAlongSpindle(data.setups.find(s=>s.index===op?.setup_index)),[data.setups,op?.setup_index]);
  const walk=op?.full_path_spec?.tip_map?rasterWalk(op.full_path_spec,fullTipMap,jawTop):undefined;
  const pathStamped=!!op?.path.length&&typeof (op.path[0].time_tick??op.path[0].tick)==='number';
  const trailClock=clock?fraction*clock.seconds:walk?rasterRank(walk,rawTick):pathStamped?(op?.turning_profile?.clock?rawTick:cutoff+1):fraction*(op?.path.length??0);
  const trailLevel=walk&&!clock?Math.floor(trailClock/walk.levelSize):0;
  const visibleContact=reviewedContacts.find(c=>c.operation_id===op?.id&&c.displayColor==='red'&&c.point_mm?.length===3&&(c.tick===undefined||c.tick<=cutoff));
  const selectOp=(i:number)=>{setWhole(timeline.marks[Math.max(0,Math.min(timeline.entries.length-1,i))]??0);setPlaying(false);};
  const seekWhole=(value:number)=>{setWhole(Math.max(0,Math.min(1,value)));setPlaying(false);};
  useEffect(()=>{onControllerReady?.({seek:seekWhole,getState:()=>({fraction:whole,operationId:op?.id??null,requestedTick:cutoff,renderedTick,poseReady:clocksReady&&(!op?.full_path_spec?.tip_map||!!fullTipMap),setupReady:position.turn>=1})});},[onControllerReady,whole,op?.id,cutoff,renderedTick,fullTipMap,position.turn,clocksReady]);
  useEffect(()=>{if(playing)return;const timer=window.setTimeout(()=>writeView(`machining.process.${memoryKey}`,{version:3,fraction:whole}),250);return()=>window.clearTimeout(timer);},[memoryKey,whole,playing]);

  useEffect(()=>{
    const host=canvasHost.current;
    if(!host||!removal||removal.length!==voxelCount||data.stock.valid===false||!data.stock.origin_mm||!data.stock.pitch_mm||shape.some(v=>!Number.isFinite(v)||v<=0))return;
    const scene=new THREE.Scene();sceneRef.current=scene;scene.background=new THREE.Color(theme.palette.mode==='light'?'#f6f8f9':'#18232b');
    const camera=new THREE.PerspectiveCamera(42,1,.1,100000);camera.up.set(0,0,1);
    const renderer=new THREE.WebGLRenderer({antialias:true,alpha:false,powerPreference:'low-power'});renderer.setPixelRatio(Math.min(window.devicePixelRatio||1,1.5));renderer.outputColorSpace=THREE.SRGBColorSpace;renderer.toneMapping=THREE.ACESFilmicToneMapping;renderer.toneMappingExposure=.95;host.appendChild(renderer.domElement);
    const room=new RoomEnvironment(),pmrem=new THREE.PMREMGenerator(renderer),environment=pmrem.fromScene(room);
    scene.environment=environment.texture;pmrem.dispose();disposeTree(room);
    const controls=new OrbitControls(camera,renderer.domElement);controls.enableDamping=false;
    scene.add(new THREE.HemisphereLight(0xffffff,0x29354a,1));const light=new THREE.DirectionalLight(0xffffff,2.4);light.position.set(-1,-2,3);scene.add(light);
    const [nx,ny,nz]=shape.map(Math.floor),pitch=data.stock.pitch_mm,origin=data.stock.origin_mm;
    const geometry=new THREE.BufferGeometry();
    const center=new THREE.Vector3(origin[0]+nx*pitch/2,origin[1]+ny*pitch/2,origin[2]+nz*pitch/2);const localOrigin=new THREE.Vector3(origin[0]-center.x,origin[1]-center.y,origin[2]-center.z);
    const material=new THREE.MeshStandardMaterial({color:'#9fb0c2',roughness:.5,metalness:.55,vertexColors:true});
    const sceneRoot=new THREE.Group();sceneRootRef.current=sceneRoot;sceneRoot.position.copy(center);scene.add(sceneRoot);
    const stockPivot=new THREE.Group();stockPivotRef.current=stockPivot;stockPivot.userData.center=center.toArray();sceneRoot.add(stockPivot);
    const stock=new THREE.Mesh(geometry,material);stock.frustumCulled=false;stockPivot.add(stock);stockRef.current=stock;
    // The whole blank stays visible as an outline while the material goes.
    const blank=blankBlock(removal,[nx,ny,nz],data.stock.encoding.includes('uint16')?1:0);
    if(blank){const edge=blank.to.map((v,i)=>(v-blank.from[i])*pitch),box=new THREE.BoxGeometry(edge[0],edge[1],edge[2]),outline=new THREE.LineSegments(new THREE.EdgesGeometry(box),new THREE.LineBasicMaterial({color:'#8a5a1c',transparent:true,opacity:.8}));box.dispose();outline.name='blank-outline';outline.frustumCulled=false;outline.position.copy(localOrigin).add(new THREE.Vector3(...blank.from.map((v,i)=>v*pitch+edge[i]/2) as [number,number,number]));stockPivot.add(outline);}
    setRenderedTick(null);const compact=data.stock.encoding.includes('uint16'),mesher=createRemovalSurfaceWorker((positions,normals,tick,colors)=>{if(!stockRef.current)return;const next=new THREE.BufferGeometry();next.setAttribute('position',new THREE.BufferAttribute(positions,3));next.setAttribute('normal',new THREE.BufferAttribute(normals,3));next.setAttribute('color',new THREE.BufferAttribute(colors,3));stockRef.current.geometry.dispose();stockRef.current.geometry=next;setRenderedTick(tick);requestSceneDraw.current();});surfaceWorker.current=mesher;mesher.initialize(removal.slice(),[nx,ny,nz],pitch,[localOrigin.x,localOrigin.y,localOrigin.z],stockCutoff.current.value,compact?65535:0xffffffff,compact?1:0);
    fixtureGroups.current.clear();for(const setup of displaySetups){const group=createFixtureGroup(setup);group.position.copy(center).multiplyScalar(-1);group.visible=false;fixtureGroups.current.set(setup.index,group);sceneRoot.add(group);}
    const table=createTable(origin,[nx*pitch,ny*pitch,nz*pitch]);tableRef.current=table;scene.add(table);
    const marker=new THREE.Mesh(new THREE.SphereGeometry(Math.max(pitch*.55,.2),12,8),new THREE.MeshBasicMaterial({color:'#dc2626'}));marker.visible=false;markerRef.current=marker;scene.add(marker);
    const lineRoot=new THREE.Group();pathRootRef.current=lineRoot;sceneRoot.add(lineRoot);
    const cutter=new THREE.Group();cutterRef.current=cutter;scene.add(cutter);
    const size=new THREE.Vector3(nx*pitch,ny*pitch,nz*pitch);camera.aspect=Math.max(1,host.clientWidth)/Math.max(1,host.clientHeight);frameCamera(camera,center,size);controls.target.copy(camera.userData.homeTarget);homeRef.current=()=>{frameCamera(camera,center,size);controls.target.copy(camera.userData.homeTarget);controls.update();requestSceneDraw.current();};
    let raf=0;const draw=()=>{raf=0;controls.update();renderer.render(scene,camera);};const requestDraw=()=>{if(!raf)raf=requestAnimationFrame(draw);};
    requestSceneDraw.current=requestDraw;controls.addEventListener('change',requestDraw);
    let firstResize=true;const resize=()=>{const w=Math.max(1,host.clientWidth),h=Math.max(1,host.clientHeight);renderer.setSize(w,h,false);camera.aspect=w/h;if(firstResize){frameCamera(camera,center,size);controls.target.copy(camera.userData.homeTarget);firstResize=false;}camera.updateProjectionMatrix();requestDraw();};const observer=new ResizeObserver(resize);observer.observe(host);resize();
    return()=>{surfaceWorker.current?.dispose();surfaceWorker.current=null;requestSceneDraw.current=()=>{};if(raf)cancelAnimationFrame(raf);controls.removeEventListener('change',requestDraw);observer.disconnect();controls.dispose();disposeTree(scene);environment.dispose();renderer.dispose();renderer.domElement.remove();stockRef.current=null;cutterRef.current=null;stockPivotRef.current=null;tableRef.current=null;markerRef.current=null;pathRootRef.current=null;sceneRef.current=null;fixtureGroups.current.clear();};
  },[data,displaySetups,removal,voxelCount]);

  // Build measured cutter and holder solids only when the operation changes; progress updates only move them.
  useEffect(()=>{
    const cutter=cutterRef.current;if(!cutter||!op)return;
    while(cutter.children.length){const child=cutter.children[0];cutter.remove(child);disposeTree(child);}
    cutter.add(createToolAssembly(op));
    if(latheRef.current){sceneRef.current?.remove(latheRef.current);disposeTree(latheRef.current);latheRef.current=null;}
    if(op.kind.startsWith('turning')){const center=new THREE.Vector3().fromArray(stockPivotRef.current?.userData.center??[0,0,0]);const chuck=createLatheChuck(data,op,center);latheRef.current=chuck;sceneRef.current?.add(chuck);}
    requestSceneDraw.current();
  },[op,removal]);
  useEffect(()=>{
    const root=pathRootRef.current,center=stockPivotRef.current?.userData.center as number[]|undefined;
    if(!root||!center)return;
    while(root.children.length){const child=root.children[0];root.remove(child);disposeTree(child);}
    trailRef.current=null;
    if(!showPath||!op){requestSceneDraw.current();return;}
    const dims=shape.map(v=>v*(data.stock.pitch_mm??0)),limit=Math.max(...dims,1)*1.5,lift=(data.stock.pitch_mm??0)*.35;
    const stamps=op.path.map(point=>point.time_tick??point.tick);
    const trail=clock?clock.trail():walk?rasterTrail(walk,trailLevel*walk.levelSize):pathTrail(op.path,index=>stamps[index]??index);
    const spindle=(walk&&fullTipMap?fullTipMap.frame.slice(6,9):[0,0,0]).map(v=>v*lift);
    const local=(values:number[],i:number)=>new THREE.Vector3(values[i]-center[0]+spindle[0],values[i+1]-center[1]+spindle[1],values[i+2]-center[2]+spindle[2]);
    const lines=(pieces:TrailPieces,color:string,opacity:number)=>{const values:number[]=[],ends:number[]=[];for(let i=0;i<pieces.ends.length;i++){const segment=clipPathSegment(local(pieces.positions,i*6),local(pieces.positions,i*6+3),limit);if(segment){const [p,q]=segment;values.push(p.x,p.y,p.z,q.x,q.y,q.z);ends.push(pieces.ends[i]);}}const geometry=new THREE.BufferGeometry();geometry.setAttribute('position',new THREE.Float32BufferAttribute(values,3));geometry.setDrawRange(0,0);const line=new THREE.LineSegments(geometry,new THREE.LineBasicMaterial({color,transparent:true,opacity}));line.frustumCulled=false;root.add(line);return {line,ends};};
    trailRef.current={cut:lines(trail.cut,'#e0561f',.95),recentCut:lines(trail.recent,'#e0561f',.95),link:lines(trail.link,'#65747d',.45),recent:clock?3:walk?walk.rowSize*2:Infinity};
    drawTrail(trailRef.current,trailClock);
    requestSceneDraw.current();
  // The clock only moves the visible end of the line; it must not rebuild the line.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  },[showPath,op,shape,data.stock.pitch_mm,removal,walk,trailLevel,fullTipMap,clock]);
  useEffect(()=>{if(trailRef.current){drawTrail(trailRef.current,trailClock);requestSceneDraw.current();}},[trailClock]);
  useEffect(()=>{
    stockCutoff.current.value=cutoff;
    const revision=surfaceWorker.current?.setCutoff(cutoff,op?.time_start_tick,op?.time_end_tick);
    if(revision!==undefined&&revision!==surfaceRevision.current){surfaceRevision.current=revision;setRenderedTick(null);}
    if(stockRef.current){const stockMaterial=stockRef.current.material as THREE.MeshStandardMaterial;stockMaterial.color.set('#aeb8c4');}
    fixtureGroups.current.forEach((group,index)=>{group.visible=index===(op?.setup_index??0);});
    const turning=!!op?.kind.startsWith('turning');
    const setup=data.setups.find(s=>s.index===op?.setup_index);
    const target=turning&&op?latheOrientation(op):setupOrientation(setup?.frame??op?.frame??null,setup?.axis??op?.axis_world,turning);
    if(tableRef.current)tableRef.current.visible=!turning;
    if(latheRef.current){latheRef.current.visible=turning&&position.turn>=1;latheRef.current.rotation.x=fraction*Math.PI*24*(op?new THREE.Vector3().fromArray(op.turning_profile?.axis??[0,0,1]).applyQuaternion(target).x:1);}
    if(sceneRootRef.current){const prior=opIndex>0?timeline.entries[opIndex-1]:undefined;const previousSetup=data.setups.find(s=>s.index===prior?.setup_index);const previous=prior?.kind.startsWith('turning')?latheOrientation(prior):setupOrientation(previousSetup?.frame??prior?.frame??null,previousSetup?.axis??prior?.axis_world,false);sceneRootRef.current.quaternion.copy(previous).slerp(target,position.turn);const center=new THREE.Vector3().fromArray(stockPivotRef.current?.userData.center??[0,0,0]);if(tableRef.current)placeTableForSetup(tableRef.current,center,new THREE.Vector3(...shape.map(v=>v*(data.stock.pitch_mm??0)) as [number,number,number]),sceneRootRef.current.quaternion,fixtureGroups.current.get(op?.setup_index??-1));}
    const contact=reviewedContacts.find(c=>c.operation_id===op?.id&&c.displayColor==='red'&&c.point_mm?.length===3&&(c.tick===undefined||c.tick<=cutoff));
    if(markerRef.current){markerRef.current.visible=!!contact;if(contact?.point_mm){const center=new THREE.Vector3().fromArray(stockPivotRef.current?.userData.center??[0,0,0]);markerRef.current.position.fromArray(contact.point_mm).sub(center).applyQuaternion(target).add(center);}}
    if(cutterRef.current)cutterRef.current.visible=!!op?.path.length&&position.turn>=1;
    if(cutterRef.current&&op?.path.length){const regeneration=op.full_path_spec?.regeneration,rawTick=rawPoseTickForTimedRemoval(op.motion_clock,regeneration?.start_tick??NaN,regeneration?.end_tick??NaN,cutoff);const full=clockPose?.pose??fullRasterPosition(op.full_path_spec??{},fullTipMap,rawTick,jawTop);const p=full??pointAtRouteTick(op.path,op.turning_profile?.clock?rawPoseTickForTimedRemoval(op.motion_clock,op.time_start_tick??0,op.time_end_tick??1,cutoff):cutoff+1,fraction);if(p){const center=stockPivotRef.current?.userData.center as number[]|undefined;const pivot=new THREE.Vector3().fromArray(center??[0,0,0]);const translated=new THREE.Vector3(p.x,p.y,p.z).sub(pivot).applyQuaternion(target).add(pivot);cutterRef.current.position.copy(translated);cutterRef.current.quaternion.identity();if(!turning)cutterRef.current.rotation.z=fraction*Math.PI*24;}}
    if(stockPivotRef.current){
      const pivot=stockPivotRef.current,center=new THREE.Vector3().fromArray(pivot.userData.center);
      if(op?.kind.startsWith('turning')){
        const values=op.turning_profile?.axis??op.axis_world??op.frame?.[2]??[0,0,1],axis=new THREE.Vector3().fromArray(values).normalize();
        const axisOrigin=op.turning_profile?.axis_origin_mm,axisPoint=axisOrigin?new THREE.Vector3().fromArray(axisOrigin):center.clone();
        axisPoint.addScaledVector(axis,center.clone().sub(axisPoint).dot(axis));
        pivot.position.copy(axisPoint).sub(center);stockRef.current?.position.copy(center).sub(axisPoint);
        pivot.quaternion.setFromAxisAngle(axis,fraction*Math.PI*24);
      }else{pivot.position.set(0,0,0);pivot.rotation.set(0,0,0);stockRef.current?.position.set(0,0,0);}
    }
    requestSceneDraw.current();
  },[cutoff,fraction,op,removal,fullTipMap,jawTop,position.turn,opIndex,data.setups,data.stock.pitch_mm,shape,timeline.entries,reviewedContacts,clock]);
  useEffect(()=>{if(!active)setPlaying(false);},[active]);
  const atStart=useRef(true);atStart.current=whole<=0;
  const runningClock=useRef<{last:number|null}>({last:null});
  useEffect(()=>{if(!playing){runningClock.current.last=null;return;}/* The hold belongs to starting playback, not to speed changes. */if(runningClock.current.last===null)playbackDelta(runningClock.current,performance.now(),atStart.current?BLANK_SHOWN_MS:0);let raf=0;const tick=(now:number)=>{const dt=playbackDelta(runningClock.current,now);setWhole(v=>{const next=timeline.advance(v,dt,speed);if(next>=1){setPlaying(false);return 1;}return next;});raf=requestAnimationFrame(tick);};raf=requestAnimationFrame(tick);return()=>cancelAnimationFrame(raf);},[playing,speed,timeline]);

  const volume=data.calculation.volume_check,volumeDifference=volumeDifferencePct(volume),volumeKnown=volumeDifference!==null,mismatch=volumeDifference!==null&&volumeDifference>=2;
  const targetCuts=finite(volume?.target_cells_removed??data.calculation.mesh_target?.removed_target_voxels),deepTargetCuts=finite(volume?.target_cells_removed_beyond_one_cell??targetCuts);
  const deepVolume=finite(volume?.deep_target_gouge_mm3);
  const operationName=(item:ProcessOperation)=>{const key=OPERATION_KEYS[item.kind],name=t(`machining.${key??'operation'}`);const label=key==='turning'&&(item.stage==='rough'||item.stage==='finish')?`${name} (${t(`machining.${item.stage}`)})`:name;return item.strategy?`${label} — ${strategyLabel(item.strategy,t,item.strategy_axis)}`:label;};
  const componentLabel=(name:string)=>{const part=object(object(op?.tool?.assembly)[name]),d=object(part.dimensions_mm),outer=finite(d.outer_diameter),length=finite(d.length),offset=finite(d.start_from_nut_mm??d.start_from_tool_tip_mm),truncated=part.display_truncated===true?` · ${t('machining.truncated')}`:'';return `${t(`machining.component_${name}`)}: ${outer?`Ø${outer} mm`:''}${length?` × ${length} mm`:''}${d.start_from_nut_mm!==undefined||d.start_from_tool_tip_mm!==undefined?` @ ${offset} mm`:''}${outer||length?'':'—'}${truncated}`;};
  if(data.stock.valid===false)return <Box sx={{p:1.25}}><Alert severity="info">{t('machining.notNc')}</Alert><Alert severity="error" sx={{mt:1}}>{t('machining.stockUnavailable')}</Alert></Box>;
  return <Stack direction={{xs:'column',md:'row'}} sx={{height:'100%',minHeight:0}}>
   <Stack sx={{flex:'1 1 0',minWidth:0,minHeight:0}}>
    {(mismatch||deepTargetCuts>0||deepVolume>0)&&<Alert severity="error" sx={{my:.5}}>{t('machining.processNumericalFailure',{difference:volumeDifference!==null?`${volumeDifference.toFixed(2)}%`:'—',count:Math.floor(targetCuts)})}{deepVolume>0&&` ${t('machining.processDeepRemoval',{volume:deepVolume.toPrecision(3)})}`}</Alert>}
    <Box ref={canvasHost} data-testid="machining-process-scene" data-requested-tick={cutoff} data-rendered-tick={renderedTick??''} data-pose-ready={clocksReady&&(!op?.full_path_spec?.tip_map||!!fullTipMap)} data-clock-ready={clocksReady} data-setup-ready={position.turn>=1} role="img" aria-label={t('machining.processTitle')} sx={{width:'100%',flex:'1 1 0',minHeight:180,touchAction:'none',overflow:'hidden'}} />
    {visibleContact&&<Alert severity="error" sx={{my:.5}}>{t(`machining.${contactKey(visibleContact.classification)}`)}</Alert>}
    <Stack direction="row" gap={.7} alignItems="center" flexWrap="wrap" sx={{p:.75}}>
      <IconButton size="large" onClick={()=>selectOp(opIndex-1)} disabled={opIndex<=0} aria-label={t('machining.previous')} title={t('machining.previous')}><SkipPreviousIcon /></IconButton>
      <IconButton onClick={()=>{if(whole>=1)setWhole(0);setPlaying(v=>!v);}} disabled={!clocksReady||timeline.total<=0} aria-label={playing?t('machining.pause'):t('machining.play')} title={playing?t('machining.pause'):t('machining.play')} data-testid="machining-play" sx={{width:52,height:52,bgcolor:'primary.main',color:'primary.contrastText','&:hover':{bgcolor:'primary.dark'},'&.Mui-disabled':{bgcolor:'action.disabledBackground'}}}>{playing?<PauseIcon fontSize="large" />:<PlayArrowIcon fontSize="large" />}</IconButton>
      <IconButton size="large" onClick={()=>selectOp(opIndex+1)} disabled={opIndex>=timeline.entries.length-1} aria-label={t('machining.next')} title={t('machining.next')}><SkipNextIcon /></IconButton>
      <ToggleButtonGroup size="small" exclusive value={speed} onChange={(_,v)=>{if(v!==null){setSpeed(v as number);writeView('machining.process.rate',v);}}} aria-label={t('machining.speed')}>{PLAYBACK_SPEEDS.map(s=><ToggleButton key={s} value={s} sx={{px:.9,py:.3,textTransform:'none'}}>{s}×</ToggleButton>)}</ToggleButtonGroup>
      <Slider sx={{flex:'1 1 130px',minWidth:120}} min={0} max={1} step={.0001} value={whole} marks={timeline.marks.map(value=>({value}))} onChange={(_,v)=>seekWhole(v as number)} aria-label={t('machining.progress')} />
      <Typography variant="body2" data-testid="machining-clock" sx={{whiteSpace:'nowrap',fontVariantNumeric:'tabular-nums'}}>{clockText(whole*timeline.total)} / {clockText(timeline.total)}</Typography>
      <Button onClick={()=>{writeView('machining.process.path',!showPath);setShowPath(!showPath);}} variant={showPath?'contained':'text'}>{t('machining.path')}</Button><Button onClick={()=>homeRef.current()}>{t('machining.home')}</Button>
      <FormControl size="small"><Select value={op?.setup_index??0} aria-label={t('machining.setup')} onChange={e=>{const target=timeline.entries.findIndex(o=>o.setup_index===Number(e.target.value));if(target>=0)selectOp(target);}}>{setupOrder(timeline.entries.map(o=>o.setup_index)).map((index,ordinal)=><MenuItem key={index} value={index}>{t('machining.setup')} {ordinal+1}</MenuItem>)}</Select></FormControl>
    </Stack>
   </Stack>
   <Box data-testid="machining-operation-list" sx={{width:{xs:'100%',md:290},flexShrink:0,maxHeight:{xs:170,md:'none'},overflowY:'auto',p:1,borderLeft:{md:'1px solid var(--line-soft)'},borderTop:{xs:'1px solid var(--line-soft)',md:0}}}>
    <Stack gap={.3}>{timeline.entries.filter(item=>item.setup_index===op?.setup_index).map(item=>{const i=timeline.entries.indexOf(item);return <Button key={item.id} data-operation-id={item.id} title={cutterLabel(item.kind,[item.tool?.name,item.tool?.catalogue_id],t)} size="small" variant={i===opIndex?'contained':'text'} onClick={()=>selectOp(i)} sx={{textTransform:'none',justifyContent:'flex-start',textAlign:'left',maxWidth:'100%',minWidth:0,whiteSpace:'nowrap','& .MuiButton-startIcon':{margin:0}}}><Box component="span" sx={{flex:'none'}}>{item.index+1}. {operationName(item)} ·&nbsp;</Box><Box component="span" sx={{minWidth:0,flex:'1 1 auto',overflow:'hidden',textOverflow:'ellipsis',whiteSpace:'nowrap'}}>{cutterLabel(item.kind,[item.tool?.name,item.tool?.catalogue_id],t)}</Box><Box component="span" sx={{flex:'none',pl:.5}}>· {finite(item.total_minutes??item.cutting_minutes).toFixed(1)} {t('machining.minutes')}</Box></Button>;})}</Stack>
    <Box component="details" sx={{mt:1}}><Box component="summary" sx={{cursor:'pointer'}}>{t('machining.processDetails')}</Box>
      <Typography>{t('machining.notNc')}</Typography>
      {decodeFailed&&<Alert severity="error" sx={{my:.5}}>{t('machining.stockUnavailable')}</Alert>}
      {op?.kind.startsWith('turning')&&<Alert severity="warning">{t('machining.latheAssumptions')}</Alert>}
      {noSafeGrip&&<Alert severity="error" sx={{my:.5}}>{t('machining.workholdingNoSafeGrip')}</Alert>}
      {Number.isFinite(data.workholding?.base_volume_mm3)&&data.workholding!.base_volume_mm3!>0&&<Alert severity="warning" sx={{my:.5}}>{Number.isFinite(data.workholding?.extra_minutes_estimate)?t('machining.workholdingBase',{volume:data.workholding!.base_volume_mm3!.toFixed(1),minutes:data.workholding!.extra_minutes_estimate!.toFixed(1)}):t('machining.workholdingEstimateUnavailable',{volume:data.workholding!.base_volume_mm3!.toFixed(1)})}</Alert>}
      {Number.isFinite(data.workholding?.assumed_stock_extension_mm)&&Number.isFinite(data.workholding?.assumed_support_depth_below_target_mm)&&<Typography variant="body2" sx={{my:.5}}>{t('machining.workholdingAssumedDimensions',{extension:data.workholding!.assumed_stock_extension_mm!.toFixed(1),depth:data.workholding!.assumed_support_depth_below_target_mm!.toFixed(1)})}</Typography>}
      {!!activeSetup?.fixtures?.some(fixture=>fixture.soft_jaw_cutout&&!fixture.no_safe_grip)&&<Alert severity="warning" sx={{my:.5}}>{t('machining.softJawsAssumed')}</Alert>}
      {op&&!op.path.length&&<Alert severity="error" sx={{my:.5}}>{t('machining.operationPathUnavailable')}</Alert>}
      {data.limits.map((x,i)=><Alert severity="warning" key={`limit-${i}`} sx={{my:.5}}>{processMessage(x,t,data.verdict.agrees)}</Alert>)}
      {data.calculation.collision_report_limit_reached&&<Alert severity="warning" sx={{my:.5}}>{t('machining.collisionReportLimited')}</Alert>}
      {data.verdict.agrees===false&&<Alert severity="error" sx={{my:.5}}>{t('machining.collisionDisagreement')}</Alert>}
      {!data.verdict.agrees&&data.verdict.agrees!==false&&<Alert severity="warning" sx={{my:.5}}>{t('machining.collisionUnknown')}</Alert>}
      {!volumeKnown&&<Alert severity="warning" sx={{my:.5}}>{t('machining.volumeUnavailable')}</Alert>}
      {op?.tool?.missing_dimensions?.length&&<Alert severity="warning" sx={{my:.5}}>{t('machining.missingDimensions',{fields:op.tool.missing_dimensions.join(', ')})}</Alert>}
      {op&&!op.kind.startsWith('turning')&&finite(op.tool?.dimensions_mm?.cutting_diameter)>0&&finite(op.tool?.dimensions_mm?.cutting_length)<=0&&<Alert severity="warning" sx={{my:.5}}>{t('machining.cuttingLengthUnavailable')}</Alert>}
      {op&&!op.kind.startsWith('turning')&&finite(op.tool?.dimensions_mm?.shank_diameter)<=0&&<Alert severity="warning" sx={{my:.5}}>{t('machining.shankDiameterUnavailable')}</Alert>}
      {op&&/drill/i.test(`${op.kind} ${op.tool?.name??''}`)&&!finite(op.tool?.dimensions_mm?.point_angle_deg)&&<Alert severity="warning" sx={{my:.5}}>{t('machining.drillPointAssumed')}</Alert>}
      {op?.kind.startsWith('turning')&&!!cutterRef.current?.children[0]?.userData.insertUnavailable&&<Alert severity="warning" sx={{my:.5}}>{t('machining.insertUnavailable')}</Alert>}
      {op?.tool?.assembly&&<Alert severity="warning" sx={{my:.5}}>{t('machining.displayExtentAssumed')}</Alert>}
      {!!displaySetups.find(s=>s.index===op?.setup_index)?.fixtures?.length&&<Typography>{t('machining.clampsAssumed')}</Typography>}
      {op?.tool?.assembly&&<><Alert severity="warning" sx={{my:.5}}>{t('machining.assemblyDimensions',{collet:componentLabel('collet'),nut:componentLabel('nut'),holder:componentLabel('holder'),nose:componentLabel('spindle_nose')})}</Alert><Typography>{t('machining.assemblyPositionNote')}</Typography>{Object.entries(op.tool.assembly).map(([name,value])=>{const part=object(value);return part.standard||part.source_url?<Typography key={name}>{t(`machining.component_${name}`)}: {String(part.standard??'')} {typeof part.source_url==='string'&&<a href={String(part.source_url)} target="_blank" rel="noreferrer">{t('machining.standardSource')}</a>}</Typography>:null;})}{finite(op.tool.dimensions_mm?.neck_diameter)>0&&finite(op.tool.dimensions_mm?.reach)<=0&&<Typography>{t('machining.neckLengthMissing')}</Typography>}</>}
      {(data.setups.find(s=>s.index===op?.setup_index)?.fixtures??[]).map((fixture,i)=><Alert severity="warning" key={`${op?.setup_index}-${i}`} sx={{mt:.5}}>{t('machining.fixtureCheck')}: {fixture.size_mm.map(v=>v.toFixed(2)).join(' × ')} mm</Alert>)}
      {reviewedContacts.filter(c=>c.operation_id===op?.id).map((c,i)=><Alert key={`${c.operation_id}-${i}`} severity={c.displayColor==='red'?'error':'warning'} sx={{mt:.5}}>{c.operation_id}: {t(`machining.${contactKey(c.classification)}`)}</Alert>)}
    </Box>
   </Box>
  </Stack>;
}
