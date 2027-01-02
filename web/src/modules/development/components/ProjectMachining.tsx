import MachineRouteTable, { MachineRouteSelector } from './MachineRouteTable';
import { chooseMachineRoute, type MachineRoute } from '../machineRoutes';
import MachiningTools from './MachiningTools';
import MachiningCutterList, { type CommonCutter } from './MachiningCutterList';
import { lazy, Suspense, useEffect, useMemo, useRef, useState } from 'react';
import { Alert, Box, Button, Checkbox, Chip, CircularProgress, IconButton, MenuItem, Paper, Select, Stack, TextField, ToggleButton, ToggleButtonGroup, Tooltip, Typography } from '@mui/material';
import FullscreenIcon from '@mui/icons-material/Fullscreen';
import FullscreenExitIcon from '@mui/icons-material/FullscreenExit';
import { Box3, Group, MeshBasicMaterial, type Mesh, type Object3D } from 'three';
import { makeGltfLoader, type ObjectSceneAdapter, type PartGroup } from '../../viewer3d';
import { ModelCanvas, type ModelCanvasHandle } from '../../viewer3d';
import { developmentApi } from '../api';
import { readView, writeView } from '../../../lib/viewMemory';
import { openingCadModel } from '../../../components/model3d/cadViewState';
import { machiningText } from '../machiningText';
import type { MachiningProcessData } from '../machiningProcess/MachiningProcessViewer';
const MachiningProcessViewer = lazy(() => import('../machiningProcess/MachiningProcessViewer'));
import { completedVersion, estimateForDisplay, groupMachiningIssues, machiningReasonKey, newestFinishedModel, nominal, notCheckedGroups, operationForRegion, regionNames, sceneLegendItems, smallCutterLines, verdictInfo, type Interval, type MachiningIssue, type IssueGroup, type SceneColour } from '../machiningLogic';

export interface MachiningPartSummary {
  id: string; name: string; machined: boolean; material?: string; material_given?: boolean; material_known?: boolean; material_assumed?: string; verdict?: string; issue_count?: number; state?: string; error?: string;
}
export interface MachiningModel {
  model_id: string; title: string; version: number; state: string; parts: MachiningPartSummary[];
  display_version?: number; last_finished_version?: number; result_sha256?: string; error?: string; reason?: string;
  common_cutters?: CommonCutter[];
}
export interface MachiningPartRecord {
  process?: { available?: boolean; pending?: boolean; schema_version?: number; bytes?: number; sha256?: string; file?: string; reason?: string; route_id?: string };
  machine_routes?: MachineRoute[];
  selected_machine_route?: string;
  setup_notes?: Array<{reason:string;direction?:number[]}>;
  resolution?: { reach_grid_mm: number };
  tool_notes?: Array<{code:string;diameter_mm:number;face:number;tip_extension_mm?:number;failures?:Array<{reason:string;tool:string;setup:string;needed_mm?:number;available_mm?:number;nut_diameter_mm?:number;shank_mm?:number;face?:number;point_angle_deg?:number;tip_extension_mm?:number}>}>;
  id?: string; name?: string; verdict?: string;
  small_cutter_explanations?: import('../machiningLogic').SmallCutterExplanation[];
  selected_stock_variant?: string; stock?: { axis?: number[] };
  estimate?: { minutes?: Interval | null; estimated_operations_minutes?: Interval | null; estimated_operations_cost?: Interval | null; without_teeth?: boolean; route_complete?: boolean; setup_count?: number; tool_count?: number; rough_tool_count?: number; finish_tool_count?: number; owner_cost?: { total?: Interval | null; currency?: string } };
  route?: Array<{ id: string; title: string; type?: string; setup?: string; side_up?: number[] | null; depth_mm?:number|null; tool?: string; included?: boolean; required?: boolean; time_source?: string; basis?:{holes?:number; width_mm?:number; depth_mm?:number; needed_stickout_mm?:number; collet_size?:string; needs_slim_nut?:boolean;tool_to_be_chosen?:boolean}; regions?: string[]; minutes?: Interval | null }>;
  regions?: Array<{ id: string; mesh_node?: string; route_operations?: string[] }>;
  issues?: MachiningIssue[];
  not_checked?: MachiningIssue[];
  not_counted?: Array<{ kind: string; count: number; diameter_mm?: number }>;
  gear_scope?: { kind: string; tooth_count: number; scope: string };
}
type List = { models: MachiningModel[]; can_edit?: boolean };
const verdict = (raw: string | undefined, count: number, t: (key: string, vars?: Record<string, unknown>) => string) => {
  const info = verdictInfo({ verdict: raw, issue_count: count || undefined });
  if (info.kind === 'unchecked') return t('machining.couldNotCheck', { reason: plainReason(raw, t) });
  if (info.kind === 'error') return t('machining.cannot', { count: info.count });
  if (info.kind === 'neutral') return t('machining.gearNeutral');
  if (info.kind === 'small') return t('machining.smallCutter', { tool: info.tool ?? '' });
  if (info.kind === 'warning') return t('machining.lookHere', { count: info.count });
  if (info.kind === 'success') return t('machining.canBeMade');
  return t('machining.noResult');
};
const tone = (raw?: string): 'success'|'warning'|'error'|'default' => {
  const kind = verdictInfo({ verdict: raw }).kind;
  return kind === 'unknown' || kind === 'unchecked' || kind === 'neutral' || kind === 'small' ? 'default' : kind;
};
const issueLabel = (group: IssueGroup, t: (key:string, vars?:Record<string,unknown>)=>string): string => {
  const vars = {count:group.count, diameter:group.diameter_mm};
  if (group.feature_kind === 'pin_groove' && group.closed_ends && group.diameter_mm != null) return t('machining.pinGrooveClosed', vars);
  if (group.feature_kind === 'peripheral_rectangular_slot') return t('machining.rectangularSlot', vars);
  if (group.feature_kind === 'planar_recess') return t('machining.planarRecess', vars);
  const first = group.issues[0];
  if(first.tool_requirement) return t('machining.toolRequired',{diameter:first.tool_requirement.diameter_mm,reach:first.tool_requirement.reach_mm});
  const kindLabels: Record<string,string> = { resolution_limit:'resolutionLimit', swept_residual:'remainingMaterial', sharp_concave_edge:'sharpInsideCorner', annular_process_review:'annularReview', turning_process_review:'turningReview', thread_process:'threadProcessOperation', catalogue_reach:'toolToChoose', setup_review:'setupReview', catalogue_drill_missing:'toolToChoose', drilled_residual:'drill' };
  const label = first.feature ? plainName(first.feature, first.feature) : (kindLabels[first.kind] ? t(`machining.${kindLabels[first.kind]}`) : first.kind.replace(/_/g, ' '));
  return `${label}${group.count > 1 ? ` × ${group.count}` : ''}`;
};
const plainName = (value: string | undefined, fallback: string): string => (value || fallback).replace(/_/g, ' ');
const omittedName = (kind:string,t:(key:string,vars?:Record<string,unknown>)=>string):string => {
  const key:Record<string,string>={'gear teeth':'gearTeeth','unresolved machining':'unresolvedMachining','annular grooves':'annularGrooves','other operations':'otherOperations','threads':'threadsOmitted','holes':'holesOmitted'};
  return key[kind] ? t(`machining.${key[kind]}`) : plainName(kind,kind);
};
const memory = (id: string) => `machining.${id}`;
const plainReason = (raw: string | undefined, t: (key: string, vars?: Record<string, unknown>) => string, state?: string) => t(`machining.${machiningReasonKey(raw, state)}`);
const decode = (v: unknown): { model: string; part: string } | null => {
  if (!v || typeof v !== 'object' || Array.isArray(v)) return null;
  const value = v as { model?: unknown; part?: unknown };
  return typeof value.model === 'string' && typeof value.part === 'string'
    ? { model: value.model, part: value.part } : null;
};

function adaptScene(root: Object3D): ObjectSceneAdapter {
  root.scale.setScalar(1000); // machining GLB metres, shared viewer millimetres
  root.traverse((node) => {
    const mesh = node as Mesh;
    if (!mesh.isMesh) return;
    if (node.userData?.role === 'edge_source') {
      mesh.material = new MeshBasicMaterial({ colorWrite: false, depthWrite: false });
      mesh.layers.set(1); // source surface supplies outlines but is neither drawn nor picked
    } else node.userData.ownEdges = true;
    if (node.userData?.role === 'region' && node.userData.region_id) node.name = `region:${node.userData.region_id}`;
  });
  const model = new Group();
  model.name = 'Machining';
  model.add(root);
  const groups: PartGroup[] = root.children.filter((child) => child.userData?.role !== 'edge_source').map((child) => ({ name: child.name, family: 'machining', explode: 0, colour: '#64748b' }));
  const box = new Box3().setFromObject(model);
  return { root: model, groups, box: { min: box.min.toArray() as [number, number, number], max: box.max.toArray() as [number, number, number] } };
}

/** The model the editor would open: this person's last pick there, else the project's main model. */
const openingMachiningModel = <T extends { model_id: string }>(projectId: string, models: ReadonlyArray<T>): T | undefined => {
  const remembered = readView(`project.cad.pick.${projectId}`, (raw) => typeof raw === 'string' ? raw : null);
  const id = openingCadModel(projectId, models.map((m) => ({ id: m.model_id })), remembered)?.id;
  return models.find((m) => m.model_id === id);
};

export default function ProjectMachining({ projectId, t: translate = (x) => x, language, canEdit = false }: { projectId: string; t?: (key: string, vars?: Record<string, unknown>) => string; language?: string; canEdit?: boolean }) {
  const t = (key: string, vars?: Record<string, unknown>) => machiningText(language, key.replace(/^machining\./, ''), vars, translate);
  const [toolsOpen, setToolsOpen] = useState(() => readView(`machining.toolsOpen.${projectId}`, v => typeof v === 'boolean' ? v : null) ?? false);
  useEffect(() => { setToolsOpen(readView(`machining.toolsOpen.${projectId}`, v => typeof v === 'boolean' ? v : null) ?? false); }, [projectId]);
  const changeToolsOpen = (value: boolean) => { setToolsOpen(value); writeView(`machining.toolsOpen.${projectId}`, value); };
  const [list, setList] = useState<List | null>(null);
  const [chosen, setChosen] = useState(() => readView(memory(projectId), decode) ?? { model: '', part: '' });
  const [record, setRecord] = useState<MachiningPartRecord | null>(null);
  const [recordKey, setRecordKey] = useState('');
  const [shownVersion, setShownVersion] = useState(0);
  const [scene, setScene] = useState<ObjectSceneAdapter | null>(null);
  const [loading, setLoading] = useState(true);
  const [partLoading, setPartLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [selectedOp, setSelectedOp] = useState<string | null>(null);
  const [showAllIssues, setShowAllIssues] = useState(false);
  const [selectedIssue, setSelectedIssue] = useState<string | null>(null);
  const [processData,setProcessData]=useState<MachiningProcessData|null>(null);
  const [processLoading,setProcessLoading]=useState(false);
  const [processError,setProcessError]=useState('');
  const processRequest=useRef(0);
  // One window: the 3-D model and the machining take turns in it.
  const [tab,setTab]=useState<'model'|'process'>(()=>readView('machining.tab',v=>v==='process'?v:null)??'model');
  const [wholeScreen,setWholeScreen]=useState(false);
  const changeTab=(next:'model'|'process')=>{setTab(next);writeView('machining.tab',next);};
  const changeWholeScreen=(on:boolean)=>{
    setWholeScreen(on);
    // The page itself goes full screen, so menus opened from the window stay visible; a browser that refuses still gets the window over the page.
    if(on)void document.documentElement.requestFullscreen?.().catch(()=>{});else if(document.fullscreenElement)void document.exitFullscreen().catch(()=>{});
  };
  useEffect(()=>{
    if(!wholeScreen)return;
    const left=()=>{if(!document.fullscreenElement)setWholeScreen(false);};
    const key=(e:KeyboardEvent)=>{if(e.key==='Escape'&&!e.defaultPrevented)setWholeScreen(false);};
    document.addEventListener('fullscreenchange',left);window.addEventListener('keydown',key);
    return()=>{document.removeEventListener('fullscreenchange',left);window.removeEventListener('keydown',key);if(document.fullscreenElement)void document.exitFullscreen().catch(()=>{});};
  },[wholeScreen]);
  const viewer = useRef<ModelCanvasHandle>(null);
  const model = newestFinishedModel(list?.models ?? [], chosen.model) ?? openingMachiningModel(projectId, list?.models ?? []);
  const summary = model?.parts.find((p) => p.id === chosen.part) ?? model?.parts.find((p) => p.machined) ?? model?.parts[0];
  const editable = canEdit && list?.can_edit === true;
  const finishedVersion = model && completedVersion(model);
  const visibleRecord = summary?.machined && model?.state !== 'no_parts' && recordKey === `${model?.model_id}:${finishedVersion}:${summary?.id}:${model?.result_sha256 ?? ''}` ? record : null;
  const processMemoryKey=`${projectId}:${model?.model_id}:${finishedVersion}:${summary?.id}:${model?.result_sha256??''}`;
  const routeMemory = `machining.route.${projectId}.${model?.model_id}.${summary?.id}`;
  const [routePick, setRoutePick] = useState<{key:string;id:string|null}>({key:'',id:null});
  // A picked route belongs to one result: a new calculation starts with its own fastest route and replay.
  const routeTag = `${(model?.result_sha256 ?? '').slice(0,12)}:`;
  const rememberedRoute = routePick.key === routeMemory+routeTag ? routePick.id : readView(routeMemory,v=>typeof v==='string'&&v.startsWith(routeTag)?v.slice(routeTag.length):null);
  const activeRoute = chooseMachineRoute(visibleRecord?.machine_routes ?? [], rememberedRoute, visibleRecord?.selected_machine_route);
  const displayedRoute = activeRoute ?? visibleRecord?.machine_routes?.find(r=>r.id==='mill');
  const processMatchesRoute=!visibleRecord?.process?.route_id||visibleRecord.process.route_id===displayedRoute?.id;
  const physicalPieceCount = Math.max(0, (displayedRoute?.totals.physical_piece_slots?.length ?? displayedRoute?.totals.tool_count ?? 0) - (displayedRoute?.unknown_tool_count ?? 0));
  const activeOperations = displayedRoute?.operations ?? visibleRecord?.route ?? [];
  const pickRoute = (id:string) => {setRoutePick({key:routeMemory+routeTag,id});writeView(routeMemory,routeTag+id);setSelectedOp(null);setSelectedIssue(null);};
  const routeScene = useMemo(() => {
    if (!scene || !displayedRoute?.region_colors) return scene;
    const root=scene.root.clone(true);
    root.traverse(node=>{
      const mesh=node as Mesh; if(!mesh.isMesh) return;
      const id=String(node.userData?.region_id??node.name.replace(/^region:/,''));
      const color=displayedRoute.region_colors?.[id];if(!color) return;
      const materials=Array.isArray(mesh.material)?mesh.material:[mesh.material];
      const changed=materials.map(material=>{const copy=material.clone();(copy as MeshBasicMaterial).color?.set(color);return copy;});
      mesh.material=Array.isArray(mesh.material)?changed:changed[0];
    });
    return {...scene,root};
  },[scene,displayedRoute]);
  useEffect(()=>()=>{if(routeScene&&routeScene!==scene)routeScene.root.traverse(node=>{const mesh=node as Mesh;if(mesh.isMesh&&displayedRoute?.region_colors?.[String(node.userData?.region_id??node.name.replace(/^region:/,''))]) (Array.isArray(mesh.material)?mesh.material:[mesh.material]).forEach(m=>m.dispose());});},[routeScene,scene]);
  const issueGroups = useMemo(() => groupMachiningIssues(visibleRecord?.issues ?? []), [visibleRecord]);
  const sceneLegend = useMemo(() => {
    const items: SceneColour[]=[];
    routeScene?.root.traverse((node) => {
      const mesh=node as Mesh;
      const material=Array.isArray(mesh.material)?mesh.material[0]:mesh.material;
      const color=(material as {color?:{getHexString?:()=>string}}|undefined)?.color?.getHexString?.();
      if(mesh.isMesh && color) items.push({role:String(node.userData?.role??''),color:`#${color}`,smallCutter:node.userData?.small_cutter===true,severity:node.userData?.severity});
    });
    return sceneLegendItems(items);
  },[routeScene]);
  const displayedEstimate = estimateForDisplay(visibleRecord?.estimate);
  const highlight = useMemo(() => {
    const names = regionNames(activeOperations, selectedOp);
    const group = issueGroups.find((item) => item.key === selectedIssue);
    for (const issue of group?.issues ?? []) names.add(`issue_${issue.id}`);
    return names;
  }, [visibleRecord, displayedRoute, selectedOp, selectedIssue]);
  const refresh = async () => {
    try {
      const next = await developmentApi.machining(projectId) as List;
      setList(next);
      setError('');
      setChosen((old) => {
        const m = newestFinishedModel(next.models, old.model) ?? openingMachiningModel(projectId, next.models);
        const p = m?.parts.find((x) => x.id === old.part) ?? m?.parts.find((x) => x.machined) ?? m?.parts[0];
        return { model: m?.model_id ?? '', part: p?.id ?? '' };
      });
    } catch (e) { setError(String(e)); }
    finally { setLoading(false); }
  };
  useEffect(() => {
    setLoading(true);
    setList(null);
    setRecord(null);
    setChosen(readView(memory(projectId), decode) ?? { model: '', part: '' });
    void refresh();
  }, [projectId]);
  useEffect(() => {
    const update = () => { if (!document.hidden) void refresh(); };
    window.addEventListener('focus', update);
    document.addEventListener('visibilitychange', update);
    return () => { window.removeEventListener('focus', update); document.removeEventListener('visibilitychange', update); };
  }, [projectId]);
  useEffect(() => {
    if (!model || (!['waiting', 'running'].includes(model.state) && !visibleRecord?.process?.pending)) return;
    const timer = window.setInterval(() => void refresh(), 15000);
    return () => window.clearInterval(timer);
  }, [projectId, model?.model_id, model?.state, visibleRecord?.process?.pending]);
  useEffect(() => {
    if (chosen.model && chosen.part) writeView(memory(projectId), chosen);
  }, [projectId, chosen.model, chosen.part]);
  useEffect(() => {
    if (!model || !summary || !summary.machined || model.state === 'no_parts' || !finishedVersion || summary.state === 'failed') { setRecord(null); setScene(null); return; }
    let live = true;
    const controller = new AbortController();
    setPartLoading(true);
    setSelectedOp(null);
    setSelectedIssue(null);
    setShowAllIssues(false);
    const load = async () => {
      try {
        const data = await developmentApi.machiningPart(projectId, model.model_id, finishedVersion, summary.id, model.result_sha256) as MachiningPartRecord;
        if (!live) return;
        const url = developmentApi.machiningSceneUrl(projectId, model.model_id, finishedVersion, summary.id);
        const response = await fetch(`${url}?result_sha256=${encodeURIComponent(model.result_sha256 ?? '')}`, { signal: controller.signal });
        if (!response.ok) throw new Error(`3-D scene: HTTP ${response.status}`);
        const parsed = await makeGltfLoader().parseAsync(await response.arrayBuffer(), '');
        if (!live) return;
        setRecord(data);
        setRecordKey(`${model.model_id}:${finishedVersion}:${summary.id}:${model.result_sha256 ?? ''}`);
        setShownVersion(finishedVersion);
        setScene(adaptScene(parsed.scene));
      } catch (e) { if (live) { setScene(null); setError(String(e)); } }
      finally { if (live) setPartLoading(false); }
    };
    void load();
    return () => { live = false; controller.abort(); };
  }, [projectId, model?.model_id, model?.state, model?.result_sha256, finishedVersion, summary?.id, summary?.machined, summary?.state]);
  useEffect(()=>{processRequest.current+=1;setProcessData(null);setProcessLoading(false);setProcessError('');},[processMemoryKey]);
  const changeParts = async (id: string, patch: { machined?: boolean; material?: string }) => {
    if (!model || !editable) return;
    setBusy(true);
    try {
      const parts = Object.fromEntries(model.parts.map((p) => [p.name, {
        machined: p.id === id ? patch.machined ?? p.machined : p.machined,
        material: p.id === id ? patch.material ?? p.material : p.material,
        material_given: p.id === id && patch.material !== undefined ? Boolean(patch.material.trim()) : p.material_given === true,
      }]));
      await developmentApi.saveMachiningParts(projectId, model.model_id, parts);
      await refresh();
    } catch (e) { setError(String(e)); }
    finally { setBusy(false); }
  };
  const check = async () => {
    if (!model || !editable) return;
    setBusy(true);
    try { await developmentApi.requestMachining(projectId, model.model_id, model.version); await refresh(); }
    catch (e) { setError(String(e)); }
    finally { setBusy(false); }
  };
  const showProcess = async () => {
    if(!model||!summary||!visibleRecord?.process?.available||!processMatchesRoute||!finishedVersion)return;
    const request=++processRequest.current;const key=processMemoryKey;
    setProcessLoading(true);setProcessError('');setProcessData(null);
    try { const data=await developmentApi.machiningProcess(projectId,model.model_id,finishedVersion,summary.id,model.result_sha256) as MachiningProcessData;if(request===processRequest.current&&key===processMemoryKey)setProcessData(data); }
    catch(e){if(request===processRequest.current)setProcessError(String(e));}
    finally{if(request===processRequest.current)setProcessLoading(false);}
  };
  const processReady=!!visibleRecord?.process?.available&&processMatchesRoute;
  useEffect(()=>{if(tab==='process'&&processReady&&!processData&&!processLoading&&!processError)void showProcess();},[tab,processReady,processMemoryKey,processData,processLoading,processError]);
  const onSceneSelect = (name: string | null) => {
    const region = visibleRecord?.regions?.find((r) => name === r.mesh_node || name === `region:${r.id}`);
    if (region) { setSelectedIssue(null); setSelectedOp(operationForRegion(activeOperations, region.id)); }
  };
  return <Box data-testid="project-machining" sx={{ display: 'flex', gap: 1.5, flexDirection: { xs: 'column', md: 'row' }, minHeight: 520 }}>
    <Paper sx={{ width: { xs: '100%', md: 265 }, flexShrink: 0, p: 1, bgcolor: 'var(--panel-2)' }}>
      <Button onClick={() => changeToolsOpen(true)}>{t('machining.toolCatalogue')}</Button>
      <MachiningTools projectId={projectId} open={toolsOpen} onClose={() => changeToolsOpen(false)} onSaved={() => void refresh()} canEdit={editable} t={t} />
      <Typography sx={{ fontWeight: 700 }}>{t('machining.parts')}</Typography>
      {loading && <CircularProgress size={18} aria-label={t('machining.loading')} />}
      <Select size="small" fullWidth value={model?.model_id ?? ''} displayEmpty sx={{ my: 1 }} aria-label={t('machining.model')}
        onChange={(e) => { const m = list?.models.find((x) => x.model_id === e.target.value); if (m) setChosen({ model: m.model_id, part: m.parts.find((p) => p.machined)?.id ?? m.parts[0]?.id ?? '' }); }}>
        {(list?.models ?? []).map((m) => <MenuItem key={m.model_id} value={m.model_id}>{m.title} · v{m.version}</MenuItem>)}
      </Select>
      <Stack sx={{ maxHeight: { xs: 170, md: 650 }, overflowY: 'auto' }}>
        {(model?.parts ?? []).map((p) => <Stack key={p.id} direction="row" alignItems="flex-start"
          sx={{ borderLeft: p.id === summary?.id ? '3px solid var(--accent)' : '3px solid transparent', py: .5 }}>
          <Checkbox size="small" checked={p.machined} disabled={!editable || busy}
            onChange={(e) => void changeParts(p.id, { machined: e.target.checked })}
            inputProps={{ 'aria-label': `${t('machining.parts')}: ${p.name}` }} />
          <Button size="small" onClick={() => setChosen({ model: model!.model_id, part: p.id })}
            sx={{ textTransform: 'none', justifyContent: 'flex-start', textAlign: 'left', flex: 1, minWidth: 0, overflowWrap: 'anywhere', p: .5 }}><Stack alignItems="flex-start" sx={{ minWidth: 0 }}><Typography sx={{ fontWeight: 600, overflowWrap: 'anywhere' }} color={p.machined ? undefined : 'text.secondary'}>{plainName(p.name,p.id)}</Typography><Typography color={!p.machined || p.state === 'failed' ? 'text.secondary' : tone(p.verdict) === 'success' ? 'success.main' : tone(p.verdict) === 'warning' ? 'warning.main' : tone(p.verdict) === 'error' ? 'error.main' : 'text.secondary'} sx={{ whiteSpace: 'normal', lineHeight: 1.25 }}>{!p.machined ? t('machining.notChecked') : p.state === 'failed' ? t('machining.couldNotCheck', { reason: plainReason(p.error ?? p.verdict, t) }) : verdict(p.verdict, p.issue_count ?? 0, t)}</Typography></Stack></Button>
        </Stack>)}
      </Stack>
      {summary && (!summary.material_given || summary.material_known === false) && <Chip size="small" sx={{ mt: 1 }} label={t(summary.machined && summary.material_assumed ? 'machining.materialAssumed' : 'machining.materialNotGiven')} />}
      {editable && summary && <TextField size="small" fullWidth label={t('machining.material')}
        defaultValue={summary.material ?? ''} key={`${model?.model_id}:${summary.id}:${summary.material}`} disabled={busy}
        onBlur={(e) => { if (e.target.value !== (summary.material ?? '')) void changeParts(summary.id, { material: e.target.value }); }} sx={{ mt: 1 }} />}
      {editable && <Button size="small" onClick={() => void check()} disabled={!model || busy} sx={{ mt: 1 }}>{t('machining.check')}</Button>}
    </Paper>
    <Box sx={{ flex: 1, minWidth: 0 }}>
      {visibleRecord?.tool_notes?.map(note => <Box key={`${note.face}-${note.code}`} component="details" sx={{my:1}}><Box component="summary">{t(note.code === 'flat_bottom' ? 'machining.toolFlatBottom' : note.code === 'no_drill' ? 'machining.toolNoDrill' : 'machining.toolDrillAccess',{diameter:Number(note.diameter_mm.toFixed(2)),tip:note.tip_extension_mm?.toFixed(2)})}</Box>{note.failures?.map((failure,index)=><Box key={index}>{failure.tool}, {failure.setup}: {t(`machining.drillFailure_${failure.reason}`,{needed:failure.needed_mm,available:failure.available_mm,nut:failure.nut_diameter_mm,shank:failure.shank_mm,face:failure.face,angle:failure.point_angle_deg,tip:failure.tip_extension_mm})}</Box>)}</Box>)}
      {!!visibleRecord?.setup_notes?.length && <Box component="details"><Box component="summary">{t('machining.setupsNotTested',{count:visibleRecord.setup_notes.length})}</Box>{visibleRecord.setup_notes.map((note,index)=><Box key={index}>{t('machining.setupDirection',{direction:note.direction?.map(v=>Number(v.toFixed(3))).join(', ')??'—'})}</Box>)}</Box>}
      {visibleRecord?.resolution && <Typography sx={{ fontSize: 12 }}>{t('machining.gridResolution', {pitch: visibleRecord.resolution.reach_grid_mm})}</Typography>}
      {error && <Alert severity="error" onClose={() => setError('')}>{t('machining.unknownReason')}</Alert>}
      {model && <Stack direction="row" spacing={1} alignItems="center" role="status" sx={{ mb: 2 }}>
        {['waiting', 'running'].includes(model.state) && <CircularProgress size={16} />}
        <Typography>{model.state === 'waiting' ? t('machining.waiting', { version: model.version }) : model.state === 'running' ? t('machining.beingChecked', { version: model.version }) : model.state === 'ready' ? t('machining.checked', { version: model.version }) : model.state === 'no_parts' ? t('machining.noParts') : t('machining.couldNotCheck', { reason: plainReason(model.reason ?? model.error, t, model.state) })}</Typography>
      </Stack>}
      {partLoading && <CircularProgress size={18} aria-label={t('machining.loading')} />}
      {summary?.state === 'failed' && <Alert severity="warning">{t('machining.couldNotCheck', { reason: plainReason(summary.error ?? summary.verdict, t) })}</Alert>}
      {visibleRecord && <>
        {visibleRecord.not_counted && visibleRecord.not_counted.length > 0 && <Typography sx={{ my: .5 }}>{t('machining.notCounted')}: {visibleRecord.not_counted.map((item) => `${item.count} ${omittedName(item.kind,t)}`).join(', ')}</Typography>}
        {verdictInfo({verdict:visibleRecord.verdict}).kind === 'neutral' && issueGroups.some((group) => group.severity !== 'info' && group.severity !== 'note' && group.severity !== 'gear') && <Alert severity="warning">{t('machining.retainedIssues', { count: issueGroups.filter((group) => group.severity !== 'info' && group.severity !== 'note' && group.severity !== 'gear').reduce((n, group) => n + group.count, 0) })}</Alert>}
        <Stack direction="row" gap={1} alignItems="center" flexWrap="wrap">
          <Typography variant="h6">{plainName(visibleRecord.name, summary?.name ?? '')}</Typography>
          <Chip color={tone(visibleRecord.verdict)} label={verdict(visibleRecord.verdict, visibleRecord.issues?.length ?? 0, t)} />
          {shownVersion !== model?.version && <Chip label={t('machining.resultVersion', { version: shownVersion })} />}
        </Stack>
        {smallCutterLines(visibleRecord.small_cutter_explanations ?? [], t).map((line, index) => <Typography key={index}>{line}</Typography>)}
        <Stack direction="row" gap={2} flexWrap="wrap" sx={{ my: 1 }}>
          <Typography>{displayedRoute ? t(activeRoute ? 'machining.machineHeadline' : 'machining.machineSubtotalHeadline',{minutes:Number(displayedRoute.totals.total_min.toFixed(1)),setups:displayedRoute.totals.setup_count,tools:`${physicalPieceCount}${displayedRoute.unknown_tool_count ? '+?' : ''}`}) : t('machining.noResult')}</Typography>
          {displayedEstimate.cost && <Typography>{t('machining.cost')}: {nominal(displayedEstimate.cost)} {visibleRecord.estimate?.owner_cost?.currency ?? 'EUR'} ({t('machining.costAllWork')})</Typography>}
        </Stack>
        <Box data-testid="machining-window" sx={{ display:'flex', flexDirection:'column', border:'1px solid var(--line-soft)', bgcolor:'var(--panel-2)', ...(wholeScreen ? { position:'fixed', inset:0, zIndex:1250 } : { height:{ xs:560, md:'max(520px, calc(100vh - 110px))' } }) }}>
          <Stack direction="row" alignItems="center" gap={1} sx={{ p:.5, borderBottom:'1px solid var(--line-soft)' }}>
            <ToggleButtonGroup size="small" exclusive value={tab} onChange={(_,v)=>{if(v)changeTab(v as 'model'|'process');}} aria-label={t('machining.windowView')}>
              <ToggleButton value="model" data-testid="machining-view-model" sx={{textTransform:'none',px:1.5,py:.4}}>{t('machining.viewModel')}</ToggleButton>
              <ToggleButton value="process" data-testid="machining-view-process" sx={{textTransform:'none',px:1.5,py:.4}}>{t('machining.viewProcess')}</ToggleButton>
            </ToggleButtonGroup>
            <Typography noWrap sx={{ flex:1, minWidth:0, color:'text.secondary' }}>{wholeScreen ? plainName(visibleRecord.name, summary?.name ?? '') : ''}</Typography>
            <IconButton size="small" onClick={()=>changeWholeScreen(!wholeScreen)} aria-label={t(wholeScreen?'machining.leaveFullScreen':'machining.fullScreen')} title={t(wholeScreen?'machining.leaveFullScreen':'machining.fullScreen')} data-testid="machining-full-screen">{wholeScreen?<FullscreenExitIcon />:<FullscreenIcon />}</IconButton>
          </Stack>
          <Box sx={{ position:'relative', flex:'1 1 0', minHeight:0 }}>
            {/* Both stay in place and keep their camera; only one is visible. */}
            <Box sx={{ position:'absolute', inset:0, visibility:tab==='model'?'visible':'hidden' }}>
              <ModelCanvas ref={viewer} sourceKey={`${projectId}:${model?.model_id}:${shownVersion}:${summary?.id}`}
                objectScene={routeScene} tools={{ hidden: new Set<string>(), explode: 0, section: { on: false, axis: 'x', position: 0 }, measure: false }} fullAccess highlight={highlight} onSelect={onSceneSelect}
                contextLostText={t('machining.noScene')} noViewText={t('machining.noScene')}
                onReady={(ready) => { if (ready) viewer.current?.view('iso'); }} />
            </Box>
            <Box sx={{ position:'absolute', inset:0, visibility:tab==='process'?'visible':'hidden' }}>
              {tab==='process'&&!visibleRecord.process?.available&&<Typography sx={{p:2}}>{t('machining.processUnavailable')}</Typography>}
              {tab==='process'&&!!visibleRecord.process?.available&&!processMatchesRoute&&<Box sx={{p:2}}><Typography sx={{mb:1}}>{t('machining.processRouteMismatch')}</Typography><Button size="small" variant="contained" data-testid="machining-show-replay-route" onClick={()=>pickRoute(visibleRecord.process!.route_id!)}>{t('machining.processShowReplayRoute')}</Button></Box>}
              {tab==='process'&&processLoading&&<Stack direction="row" gap={1} alignItems="center" sx={{p:2}}><CircularProgress size={18} /><Typography>{t('machining.processLoading')}</Typography></Stack>}
              {tab==='process'&&processError&&<Alert severity="error" action={<Button onClick={()=>void showProcess()}>{t('machining.showProcess')}</Button>}>{processError}</Alert>}
              {processData&&processMatchesRoute&&<Suspense fallback={<CircularProgress size={18} aria-label={t('machining.processLoading')} />}><MachiningProcessViewer data={processData} memoryKey={processMemoryKey} t={t} active={tab==='process'} /></Suspense>}
            </Box>
          </Box>
        </Box>
        {sceneLegend.length > 0 && <Stack direction="row" gap={1} alignItems="center" flexWrap="wrap" sx={{ mt: .5 }}><Typography>{t('machining.legend')}</Typography>{displayedRoute?.tool_colors && Object.entries(displayedRoute.tool_colors).map(([name,color])=><Tooltip key={name} title={name}><Chip size="small" label={name} sx={{borderLeft:`8px solid ${color}`,maxWidth:300}} /></Tooltip>)}{sceneLegend.filter(item=>!displayedRoute?.tool_colors || !['machinedRegion','smallCutterRegion'].includes(item.key)).map(({color,key})=><Chip key={`${key}:${color}`} size="small" label={t(`machining.${key}`)} sx={{ borderLeft: `8px solid ${color}` }} />)}</Stack>}
        <Typography sx={{ mt: 2, fontWeight: 700 }}>{t('machining.operations')}</Typography>
        {visibleRecord.machine_routes && <MachineRouteSelector routes={visibleRecord.machine_routes} active={activeRoute} onChange={pickRoute} t={t} />}
        {displayedRoute && <MachineRouteTable route={displayedRoute} selected={selectedOp} onSelect={id=>{setSelectedIssue(null);setSelectedOp(selectedOp===id?null:id);}} t={t} />}
        {issueGroups.length > 0 && <Typography sx={{ mt: 2, fontWeight: 700 }}>{t('machining.problems')}</Typography>}
        <Stack>{(showAllIssues ? issueGroups : issueGroups.slice(0,12)).map((group) => <Tooltip key={group.key} title={group.issues.map((issue) => issue.tool_requirement ? t('machining.toolRequired',{diameter:issue.tool_requirement.diameter_mm,reach:issue.tool_requirement.reach_mm}) : issue.kind==='setup_review' ? t('machining.setupReview') : issue.explanation ?? issue.reason ?? issue.diagnosis).filter(Boolean).filter((value,index,all) => all.indexOf(value) === index).join(' · ')}><Button size="small"
          onClick={() => { setSelectedIssue(group.key); setSelectedOp(null); if (group.point_mm) viewer.current?.focus(group.point_mm, Math.max(2, Math.max(...group.point_mm.map(Math.abs)) * .18)); }}
          color={['refuse','blocked','owner_restriction'].includes(group.severity) ? 'error' : 'inherit'}
          sx={{ justifyContent: 'flex-start', textTransform: 'none', textAlign: 'left' }}>
          {issueLabel(group,t)}
        </Button></Tooltip>)}{issueGroups.length > 12 && <Button size="small" onClick={() => setShowAllIssues((value)=>!value)}>{showAllIssues ? t('machining.less') : t('machining.more',{count:issueGroups.length-12})}</Button>}</Stack>
        {visibleRecord.not_checked && visibleRecord.not_checked.length > 0 && <Box component="details" sx={{ color: 'text.secondary', mt: 1 }}><Box component="summary" sx={{ cursor: 'pointer' }}>{t('machining.notChecked')}</Box><Typography>{notCheckedGroups(visibleRecord.not_checked).map((group) => `${group.count} ${t(`machining.${group.key}`)}`).join(', ')}</Typography></Box>}
        {!!model?.common_cutters?.length && <MachiningCutterList cutters={model.common_cutters} parts={model.parts} t={t} />}
      </>}
      {!loading && !visibleRecord && !partLoading && <Typography>{t('machining.noResult')}</Typography>}
        </Box>
  </Box>;
}
