import { useEffect, useMemo, useRef, useState } from 'react';
import { Alert, Box, Button, Checkbox, Chip, CircularProgress, MenuItem, Paper, Select, Stack, Table, TableBody, TableCell, TableHead, TableRow, TextField, Tooltip, Typography } from '@mui/material';
import { Box3, Group, type Mesh, type Object3D } from 'three';
import { makeGltfLoader, type ObjectSceneAdapter, type PartGroup } from '../../viewer3d';
import { ModelCanvas, type ModelCanvasHandle } from '../../viewer3d';
import { developmentApi } from '../api';
import { readView, writeView } from '../../../lib/viewMemory';
import { machiningText } from '../machiningText';
import { completedVersion, groupMachiningIssues, indexedDrillingTitle, machiningReasonKey, operationForRegion, regionNames, verdictInfo, worst, type Interval, type MachiningIssue, type IssueGroup } from '../machiningLogic';

export interface MachiningPartSummary {
  id: string; name: string; machined: boolean; material?: string; material_given?: boolean; material_assumed?: string; verdict?: string; issue_count?: number; state?: string; error?: string;
}
export interface MachiningModel {
  model_id: string; title: string; version: number; state: string; parts: MachiningPartSummary[];
  display_version?: number; last_finished_version?: number; result_sha256?: string; error?: string; reason?: string;
}
export interface MachiningPartRecord {
  id?: string; name?: string; verdict?: string;
  selected_stock_variant?: string; stock?: { axis?: number[] };
  estimate?: { minutes?: Interval | null; estimated_operations_minutes?: Interval | null; estimated_operations_cost?: Interval | null; without_teeth?: boolean; route_complete?: boolean; setup_count?: number; tool_count?: number; owner_cost?: { total?: Interval | null; currency?: string } };
  route?: Array<{ id: string; title: string; type?: string; setup?: string; side_up?: number[] | null; tool?: string; included?: boolean; required?: boolean; regions?: string[]; minutes?: Interval | null }>;
  regions?: Array<{ id: string; mesh_node?: string; route_operations?: string[] }>;
  issues?: MachiningIssue[];
  gear_scope?: { kind: string; tooth_count: number; scope: string };
}
type List = { models: MachiningModel[]; can_edit?: boolean };
const verdict = (raw: string | undefined, count: number, t: (key: string, vars?: Record<string, unknown>) => string) => {
  const info = verdictInfo({ verdict: raw, issue_count: count || undefined });
  if (info.kind === 'unchecked') return t('machining.couldNotCheck', { reason: plainReason(raw, t) });
  if (info.kind === 'error') return t('machining.cannot', { count: info.count });
  if (info.kind === 'neutral') return t('machining.gearNeutral');
  if (info.tool) return t('machining.smallCutter', { tool: info.tool });
  if (info.kind === 'warning') return t('machining.lookHere', { count: info.count });
  if (info.kind === 'success') return t('machining.canBeMade');
  return t('machining.noResult');
};
const tone = (raw?: string): 'success'|'warning'|'error'|'default' => {
  const kind = verdictInfo({ verdict: raw }).kind;
  return kind === 'unknown' || kind === 'unchecked' || kind === 'neutral' ? 'default' : kind;
};
const issueLabel = (group: IssueGroup, t: (key:string, vars?:Record<string,unknown>)=>string): string => {
  const vars = {count:group.count, diameter:group.diameter_mm};
  if (group.feature_kind === 'pin_groove' && group.closed_ends && group.diameter_mm != null) return t('machining.pinGrooveClosed', vars);
  if (group.feature_kind === 'peripheral_rectangular_slot') return t('machining.rectangularSlot', vars);
  if (group.feature_kind === 'planar_recess') return t('machining.planarRecess', vars);
  const first = group.issues[0];
  const kindLabels: Record<string,string> = { swept_residual:'remainingMaterial', sharp_concave_edge:'sharpInsideCorner', annular_process_review:'annularReview', turning_process_review:'turningReview' };
  const label = first.feature ?? (kindLabels[first.kind] ? t(`machining.${kindLabels[first.kind]}`) : first.kind.replace(/_/g, ' '));
  return `${label}${group.count > 1 ? ` × ${group.count}` : ''}`;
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
    if (mesh.isMesh && node.userData?.role === 'region' && node.userData.region_id)
      node.name = `region:${node.userData.region_id}`;
  });
  const model = new Group();
  model.name = 'Machining';
  model.add(root);
  const groups: PartGroup[] = root.children.map((child) => ({ name: child.name, family: 'machining', explode: 0, colour: '#64748b' }));
  const box = new Box3().setFromObject(model);
  return { root: model, groups, box: { min: box.min.toArray() as [number, number, number], max: box.max.toArray() as [number, number, number] } };
}

export default function ProjectMachining({ projectId, t: translate = (x) => x, language, canEdit = false }: { projectId: string; t?: (key: string, vars?: Record<string, unknown>) => string; language?: string; canEdit?: boolean }) {
  const t = (key: string, vars?: Record<string, unknown>) => machiningText(language, key.replace(/^machining\./, ''), vars, translate);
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
  const [showCandidates, setShowCandidates] = useState(() => readView(`${memory(projectId)}.candidates`, (value) => typeof value === 'boolean' ? value : null) ?? false);
  const [showAllIssues, setShowAllIssues] = useState(false);
  const [selectedIssue, setSelectedIssue] = useState<string | null>(null);
  const viewer = useRef<ModelCanvasHandle>(null);
  const model = list?.models.find((m) => m.model_id === chosen.model) ?? list?.models[0];
  const summary = model?.parts.find((p) => p.id === chosen.part) ?? model?.parts.find((p) => p.machined) ?? model?.parts[0];
  const selectedParts = model?.parts.filter((p) => p.machined) ?? [];
  const candidateParts = model?.parts.filter((p) => !p.machined) ?? [];
  const editable = canEdit && list?.can_edit === true;
  const visibleRecord = summary?.machined && model?.state !== 'no_parts' && recordKey === `${model?.model_id}:${summary?.id}:${model?.result_sha256 ?? ''}` ? record : null;
  const finishedVersion = model && completedVersion(model);
  const issueGroups = useMemo(() => groupMachiningIssues(visibleRecord?.issues ?? []), [visibleRecord]);
  const highlight = useMemo(() => {
    const names = regionNames(visibleRecord?.route ?? [], selectedOp);
    const group = issueGroups.find((item) => item.key === selectedIssue);
    for (const issue of group?.issues ?? []) names.add(`issue_${issue.id}`);
    return names;
  }, [visibleRecord, selectedOp, selectedIssue]);
  const refresh = async () => {
    try {
      const next = await developmentApi.machining(projectId) as List;
      setList(next);
      setError('');
      setChosen((old) => {
        const m = next.models.find((x) => x.model_id === old.model) ?? next.models[0];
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
    setShowCandidates(readView(`${memory(projectId)}.candidates`, (value) => typeof value === 'boolean' ? value : null) ?? false);
    void refresh();
  }, [projectId]);
  useEffect(() => {
    if (!model || !['waiting', 'running'].includes(model.state)) return;
    const timer = window.setInterval(() => void refresh(), 15000);
    return () => window.clearInterval(timer);
  }, [projectId, model?.model_id, model?.state]);
  useEffect(() => {
    if (chosen.model && chosen.part) writeView(memory(projectId), chosen);
  }, [projectId, chosen.model, chosen.part]);
  useEffect(() => { writeView(`${memory(projectId)}.candidates`, showCandidates); }, [projectId, showCandidates]);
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
        setRecordKey(`${model.model_id}:${summary.id}:${model.result_sha256 ?? ''}`);
        setShownVersion(finishedVersion);
        setScene(adaptScene(parsed.scene));
      } catch (e) { if (live) { setScene(null); setError(String(e)); } }
      finally { if (live) setPartLoading(false); }
    };
    void load();
    return () => { live = false; controller.abort(); };
  }, [projectId, model?.model_id, model?.state, model?.result_sha256, finishedVersion, summary?.id, summary?.machined, summary?.state]);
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
  const onSceneSelect = (name: string | null) => {
    const region = visibleRecord?.regions?.find((r) => name === r.mesh_node || name === `region:${r.id}`);
    if (region) { setSelectedIssue(null); setSelectedOp(region.route_operations?.[0] ?? operationForRegion(visibleRecord?.route ?? [], region.id)); }
  };
  return <Box data-testid="project-machining" sx={{ display: 'flex', gap: 1.5, flexDirection: { xs: 'column', md: 'row' }, minHeight: 520 }}>
    <Paper sx={{ width: { xs: '100%', md: 265 }, flexShrink: 0, p: 1, bgcolor: 'var(--panel-2)' }}>
      <Typography sx={{ fontWeight: 700 }}>{t('machining.parts')}</Typography>
      {loading && <CircularProgress size={18} aria-label={t('machining.loading')} />}
      <Select size="small" fullWidth value={model?.model_id ?? ''} displayEmpty sx={{ my: 1 }} aria-label={t('machining.model')}
        onChange={(e) => { const m = list?.models.find((x) => x.model_id === e.target.value); if (m) setChosen({ model: m.model_id, part: m.parts.find((p) => p.machined)?.id ?? m.parts[0]?.id ?? '' }); }}>
        {(list?.models ?? []).map((m) => <MenuItem key={m.model_id} value={m.model_id}>{m.title} · v{m.version}</MenuItem>)}
      </Select>
      <Stack sx={{ maxHeight: { xs: 170, md: 650 }, overflowY: 'auto' }}>
        {selectedParts.map((p) => <Stack key={p.id} direction="row" alignItems="center"
          sx={{ borderLeft: p.id === summary?.id ? '3px solid var(--accent)' : '3px solid transparent' }}>
          <Checkbox size="small" checked disabled={!editable || busy}
            onChange={(e) => void changeParts(p.id, { machined: e.target.checked })}
            inputProps={{ 'aria-label': `${t('machining.parts')}: ${p.name}` }} />
          <Button size="small" onClick={() => setChosen({ model: model!.model_id, part: p.id })}
            sx={{ textTransform: 'none', justifyContent: 'flex-start', textAlign: 'left', flex: 1, minWidth: 0, overflowWrap: 'anywhere' }}>{p.name}</Button>
          {p.state === 'failed' ? <Chip size="small" color="warning" label={t('machining.couldNotCheck', { reason: plainReason(p.error ?? p.verdict, t) })} /> : p.verdict && <Chip size="small" color={tone(p.verdict)} label={verdict(p.verdict, p.issue_count ?? 0, t)}
            sx={{ maxWidth: 100, '& .MuiChip-label': { overflow: 'hidden', textOverflow: 'ellipsis' } }} />}
        </Stack>)}
        {candidateParts.length > 0 && <>
          <Button size="small" onClick={() => setShowCandidates((open) => !open)} sx={{ textTransform: 'none', justifyContent: 'flex-start' }}>
            {t('machining.partsToCheck')} ({candidateParts.length})
          </Button>
          {showCandidates && candidateParts.map((p) => <Stack key={p.id} direction="row" alignItems="center">
            <Checkbox size="small" checked={false} disabled={!editable || busy} onChange={(e) => void changeParts(p.id, { machined: e.target.checked })} inputProps={{ 'aria-label': `${t('machining.parts')}: ${p.name}` }} />
            <Button size="small" onClick={() => setChosen({ model: model!.model_id, part: p.id })} sx={{ textTransform: 'none', justifyContent: 'flex-start', flex: 1 }}>{p.name}</Button>
          </Stack>)}
        </>}
      </Stack>
      {summary && !summary.material_given && <Chip size="small" sx={{ mt: 1 }} label={t('machining.materialNotGiven')} />}
      {editable && summary && <TextField size="small" fullWidth label={t('machining.material')}
        defaultValue={summary.material ?? ''} key={`${model?.model_id}:${summary.id}:${summary.material}`} disabled={busy}
        onBlur={(e) => { if (e.target.value !== (summary.material ?? '')) void changeParts(summary.id, { material: e.target.value }); }} sx={{ mt: 1 }} />}
      {editable && <Button size="small" onClick={() => void check()} disabled={!model || busy} sx={{ mt: 1 }}>{t('machining.check')}</Button>}
    </Paper>
    <Box sx={{ flex: 1, minWidth: 0 }}>
      {error && <Alert severity="error" onClose={() => setError('')}>{t('machining.unknownReason')}</Alert>}
      {model && <Stack direction="row" spacing={1} alignItems="center" role="status">
        {['waiting', 'running'].includes(model.state) && <CircularProgress size={16} />}
        <Typography>{model.state === 'waiting' ? t('machining.waiting', { version: model.version }) : model.state === 'running' ? t('machining.beingChecked', { version: model.version }) : model.state === 'ready' ? t('machining.checked', { version: model.version }) : model.state === 'no_parts' ? t('machining.noParts') : t('machining.couldNotCheck', { reason: plainReason(model.reason ?? model.error, t, model.state) })}</Typography>
      </Stack>}
      {partLoading && <CircularProgress size={18} aria-label={t('machining.loading')} />}
      {summary?.state === 'failed' && <Alert severity="warning">{t('machining.couldNotCheck', { reason: plainReason(summary.error ?? summary.verdict, t) })}</Alert>}
      {visibleRecord && <>
        {visibleRecord.estimate?.route_complete === false && <Alert severity="warning">{t('machining.routeIncomplete')}</Alert>}
        {verdictInfo({verdict:visibleRecord.verdict}).kind === 'neutral' && issueGroups.some((group) => group.severity !== 'info' && group.severity !== 'note' && group.severity !== 'gear') && <Alert severity="warning">{t('machining.retainedIssues', { count: issueGroups.filter((group) => group.severity !== 'info' && group.severity !== 'note' && group.severity !== 'gear').reduce((n, group) => n + group.count, 0) })}</Alert>}
        <Stack direction="row" gap={1} alignItems="center" flexWrap="wrap">
          <Typography variant="h6">{visibleRecord.name ?? summary?.name}</Typography>
          <Chip color={tone(visibleRecord.verdict)} label={verdict(visibleRecord.verdict, visibleRecord.issues?.length ?? 0, t)} />
          {shownVersion !== model?.version && <Chip label={t('machining.resultVersion', { version: shownVersion })} />}
        </Stack>
        <Stack direction="row" gap={2} flexWrap="wrap" sx={{ my: 1 }}>
          <Typography>{visibleRecord.estimate?.without_teeth ? t('machining.timeWithoutTeeth') : t('machining.time')}: {worst(visibleRecord.estimate?.without_teeth ? visibleRecord.estimate?.estimated_operations_minutes : visibleRecord.estimate?.minutes)} min ({t('machining.assumed')})</Typography>
          <Typography>{t('machining.setups')}: {visibleRecord.estimate?.setup_count ?? '—'}</Typography>
          <Typography>{t('machining.tools')}: {visibleRecord.estimate?.tool_count ?? '—'}</Typography>
          {(visibleRecord.estimate?.without_teeth ? visibleRecord.estimate?.estimated_operations_cost : visibleRecord.estimate?.owner_cost?.total) && <Typography>{t('machining.cost')}{visibleRecord.estimate?.without_teeth ? ` (${t('machining.withoutTeeth')})` : ''}: {worst(visibleRecord.estimate?.without_teeth ? visibleRecord.estimate?.estimated_operations_cost : visibleRecord.estimate?.owner_cost?.total)} {visibleRecord.estimate?.owner_cost?.currency ?? 'EUR'} ({t('machining.assumed')})</Typography>}
        </Stack>
        <Box sx={{ height: { xs: 330, sm: 430 }, border: '1px solid var(--line-soft)', bgcolor: 'var(--panel-2)' }}>
          <ModelCanvas ref={viewer} sourceKey={`${projectId}:${model?.model_id}:${shownVersion}:${summary?.id}`}
            objectScene={scene} tools={{ hidden: new Set<string>(), explode: 0, section: { on: false, axis: 'x', position: 0 }, measure: false }} fullAccess highlight={highlight} onSelect={onSceneSelect}
            contextLostText={t('machining.noScene')} noViewText={t('machining.noScene')}
            onReady={(ready) => { if (ready) viewer.current?.view('iso'); }} />
        </Box>
        <Typography sx={{ mt: 2, fontWeight: 700 }}>{t('machining.operations')}</Typography>
        <Box sx={{ overflowX: 'auto' }}><Table size="small">
          <TableHead><TableRow>
            <TableCell>{t('machining.operation')}</TableCell><TableCell>{t('machining.setups')}</TableCell>
            <TableCell>{t('machining.tools')}</TableCell><TableCell align="right">{t('machining.time')}</TableCell>
          </TableRow></TableHead>
          <TableBody>{(visibleRecord.route ?? []).map((op) => <TableRow hover key={op.id} selected={selectedOp === op.id}
            onClick={() => { setSelectedIssue(null); setSelectedOp(op.id === selectedOp ? null : op.id); }} sx={{ cursor: 'pointer', opacity: op.included === false && !op.required ? .6 : 1 }}>
            <TableCell>{indexedDrillingTitle(op, visibleRecord.selected_stock_variant, visibleRecord.stock?.axis, t('machining.indexedDrilling'))}</TableCell><TableCell>{op.setup ?? '—'}</TableCell>
            <TableCell>{op.tool ?? '—'}</TableCell><TableCell align="right">{/gear.?cutting/i.test(op.title) ? t('machining.unestimated') : op.minutes ? `${worst(op.minutes)} min` : t('machining.unestimated')}</TableCell>
          </TableRow>)}</TableBody>
        </Table></Box>
        <Typography sx={{ mt: 2, fontWeight: 700 }}>{t('machining.problems')}</Typography>
        <Stack>{(showAllIssues ? issueGroups : issueGroups.slice(0,12)).map((group) => <Tooltip key={group.key} title={group.issues.map((issue) => issue.explanation ?? issue.reason ?? issue.diagnosis).filter(Boolean).filter((value,index,all) => all.indexOf(value) === index).join(' · ')}><Button size="small"
          onClick={() => { setSelectedIssue(group.key); setSelectedOp(null); if (group.point_mm) viewer.current?.focus(group.point_mm, Math.max(2, Math.max(...group.point_mm.map(Math.abs)) * .18)); }}
          color={['refuse','blocked','owner_restriction'].includes(group.severity) ? 'error' : 'inherit'}
          sx={{ justifyContent: 'flex-start', textTransform: 'none', textAlign: 'left' }}>
          {issueLabel(group,t)}
        </Button></Tooltip>)}{issueGroups.length > 12 && <Button size="small" onClick={() => setShowAllIssues((value)=>!value)}>{showAllIssues ? t('machining.less') : t('machining.more',{count:issueGroups.length-12})}</Button>}</Stack>
      </>}
      {!loading && !visibleRecord && !partLoading && <Typography>{t('machining.noResult')}</Typography>}
    </Box>
  </Box>;
}
