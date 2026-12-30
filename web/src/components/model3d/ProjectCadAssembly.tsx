import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Alert, Box, Button, Chip, CircularProgress, MenuItem, Paper, Stack, Table, TableBody, TableCell, TableHead, TableRow,
  TextField, Tooltip, Typography,
} from '@mui/material';
import { useTranslation } from 'react-i18next';
import { startStatusLoop } from '../../lib/statusLoop';
import { developmentApi } from '../../modules/development/api';
import { cadApi, type CadModel, type CadVersion } from '../../modules/development/projectCad';
import {
  assemblyApi, assemblyFingerprint, assemblyIsIncomplete, assemblyIsRestricted, assemblyPartsEqual, normalizeAssemblyPart,
  type CadAssembly, type CadAssemblyPart, type CadAssemblySave,
} from '../../modules/development/projectCadAssembly';
import { UnifiedViewer, viewerFrameSx } from '../../modules/viewer3d';
import { AssemblySceneAccessError, AssemblySceneLoader, disposeAssemblyScene } from './cadAssemblyScene';
import type { ObjectSceneAdapter } from '../../modules/viewer3d';

const POLL_MS = 3_000;
const AXES = ['X', 'Y', 'Z'] as const;
type Axis = 0 | 1 | 2;
type PlaceField = 'position_mm' | 'rotation_deg';

interface DraftPart extends CadAssemblyPart {
  positionInput: [string, string, string];
  rotationInput: [string, string, string];
}

interface ProjectChoice { id: string; title: string }
interface ModelChoice { model: CadModel; versions: CadVersion[] }

export interface ProjectCadAssemblyProps {
  projectId: string;
  modelId: string;
  version: number;
  /** false: the design stands in SolidCraft above, only the list of the parts is shown and no geometry is loaded */
  view?: boolean;
  canEdit: boolean;
  ticket?: () => string;
  busy?: boolean;
  /** the box of the editor on the page: behind another page nothing is asked */
  place?: { readonly current: Element | null };
  note?: string;
  onSaved: (result: CadAssemblySave) => Promise<void> | void;
  onDirty?: (dirty: boolean) => void;
  onSaving?: (saving: boolean) => void;
}

const text = (error: unknown): string => error instanceof Error ? error.message : String(error);
const inputOf = (values: readonly number[]): [string, string, string] => [String(values[0]), String(values[1]), String(values[2])];
const draftOf = (part: CadAssemblyPart): DraftPart => {
  const normalized = normalizeAssemblyPart(part);
  return { ...normalized, positionInput: inputOf(normalized.place.position_mm), rotationInput: inputOf(normalized.place.rotation_deg) };
};
const cadPartOf = (part: DraftPart): CadAssemblyPart => ({
  project_id: part.project_id,
  model_id: part.model_id,
  version: part.version,
  project_title: part.project_title,
  title: part.title,
  newer_version: part.newer_version,
  place: {
    position_mm: part.positionInput.map(Number) as [number, number, number],
    rotation_deg: part.rotationInput.map(Number) as [number, number, number],
  },
});
const validDraft = (part: DraftPart): boolean => [...part.positionInput, ...part.rotationInput].every((value) => value.trim() !== '' && Number.isFinite(Number(value)));
const cloneDraft = (parts: readonly CadAssemblyPart[]): DraftPart[] => parts.map(draftOf);

function displayTitle(projectTitle: string, modelTitle: string): string {
  return projectTitle && modelTitle ? `${projectTitle} / ${modelTitle}` : projectTitle || modelTitle;
}

const ProjectCadAssembly: React.FC<ProjectCadAssemblyProps> = (props) => {
  const { t } = useTranslation('model3d');
  const view = props.view !== false;
  const [metadata, setMetadata] = useState<CadAssembly | null>(null);
  const [draftParts, setDraftParts] = useState<DraftPart[]>([]);
  const [baseVersion, setBaseVersion] = useState(props.version);
  const [stale, setStale] = useState(false);
  const [scene, setScene] = useState<ObjectSceneAdapter | null>(null);
  const [sceneErrors, setSceneErrors] = useState<string[]>([]);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [projects, setProjects] = useState<ProjectChoice[]>([]);
  const [projectLoading, setProjectLoading] = useState(false);
  const [projectChoice, setProjectChoice] = useState('');
  const [modelChoices, setModelChoices] = useState<ModelChoice[]>([]);
  const [modelChoice, setModelChoice] = useState('');
  const [versionChoice, setVersionChoice] = useState('');
  const [addError, setAddError] = useState('');
  const dirtyRef = useRef(false);
  const basePartsRef = useRef<CadAssemblyPart[]>([]);
  const baseVersionRef = useRef(props.version);
  const sceneFingerprintRef = useRef('');
  const sceneRef = useRef<ObjectSceneAdapter | null>(null);
  const latestRef = useRef<CadAssembly | null>(null);
  const restrictedRef = useRef(false);
  const retryRef = useRef({ fingerprint: '', after: 0 });
  const buildErrorsRef = useRef<string[]>([]);
  const modelRequest = useRef(0);
  const selectedProject = useRef('');

  const setDraft = useCallback((next: DraftPart[]) => {
    setDraftParts(next);
    const changed = next.some((part) => !validDraft(part)) || !assemblyPartsEqual(next.map(cadPartOf), basePartsRef.current);
    dirtyRef.current = changed;
    setDirty(changed);
    props.onDirty?.(changed);
  }, [props.onDirty]);

  useEffect(() => {
    props.onDirty?.(dirty);
  }, [dirty, props.onDirty]);
  useEffect(() => { props.onSaving?.(saving); }, [saving, props.onSaving]);

  useEffect(() => {
    sceneFingerprintRef.current = '';
    latestRef.current = null;
    restrictedRef.current = false;
    retryRef.current = { fingerprint: '', after: 0 };
    buildErrorsRef.current = [];
    sceneRef.current = null;
    setScene(null); setMetadata(null); setSceneErrors([]); setError(''); setLoading(true);
    let live = true;
    const loader = new AssemblySceneLoader();
    let controller = new AbortController();
    let probing = false;
    const poll = async () => {
      if (!live || probing) return;
      probing = true;
      try {
        const next = await assemblyApi.get(props.projectId, props.modelId, props.version);
        if (!live) return;
        const fingerprint = assemblyFingerprint(next.scene);
        const restricted = next.restricted || assemblyIsRestricted(next.scene);
        if (restricted && (!restrictedRef.current || fingerprint !== sceneFingerprintRef.current)) {
          controller.abort();
          if (sceneRef.current) disposeAssemblyScene(sceneRef.current);
          sceneRef.current = null; setScene(null);
          buildErrorsRef.current = [];
          loader.dispose();
        }
        restrictedRef.current = restricted;
        latestRef.current = next;
        setMetadata(next);
        setError('');
        if (!dirtyRef.current) {
          const parts = next.parts.map(normalizeAssemblyPart);
          basePartsRef.current = parts;
          baseVersionRef.current = next.scene.version;
          setBaseVersion(next.scene.version);
          setDraftParts(cloneDraft(parts));
          setStale(false);
        } else {
          setStale(next.scene.version !== baseVersionRef.current || !assemblyPartsEqual(next.parts, basePartsRef.current));
          setDraftParts((current) => current.map((part, index) => {
            const fresh = next.parts[index];
            return fresh && part.project_id === fresh.project_id && part.model_id === fresh.model_id && part.version === fresh.version
              ? { ...part, title: fresh.title, project_title: fresh.project_title, newer_version: fresh.newer_version } : part;
          }));
        }
        if (!view) { setSceneErrors([]); return; }
        const incomplete = assemblyIsIncomplete(next.scene) || next.scene.complete === false;
        setSceneErrors([...(incomplete ? [t('cad.assembly.incomplete')] : []), ...buildErrorsRef.current]);
        if (fingerprint !== sceneFingerprintRef.current && (retryRef.current.fingerprint !== fingerprint || Date.now() >= retryRef.current.after)) {
          controller.abort();
          controller = new AbortController();
          let built;
          try { built = await loader.build(next.scene, controller.signal); }
          catch (caught) { retryRef.current = { fingerprint, after: Date.now() + 15_000 }; throw caught; }
          if (!live || fingerprint !== assemblyFingerprint(latestRef.current?.scene ?? next.scene)) {
            if (built.scene) disposeAssemblyScene(built.scene);
            return;
          }
          if (built.errors.length) retryRef.current = { fingerprint, after: Date.now() + 15_000 };
          else { sceneFingerprintRef.current = fingerprint; retryRef.current = { fingerprint: '', after: 0 }; }
          buildErrorsRef.current = built.errors;
          if (sceneRef.current) disposeAssemblyScene(sceneRef.current);
          sceneRef.current = built.scene;
          setScene(built.scene);
          setSceneErrors([...(incomplete ? [t('cad.assembly.incomplete')] : []), ...built.errors]);
        }
      } catch (caught) {
        if (live && !(caught instanceof DOMException && caught.name === 'AbortError')) {
          const status = (caught as { status?: number })?.status;
          if (caught instanceof AssemblySceneAccessError || status === 401 || status === 403 || status === 404) {
            controller.abort();
            if (sceneRef.current) disposeAssemblyScene(sceneRef.current);
            sceneRef.current = null; sceneFingerprintRef.current = ''; setScene(null); loader.dispose();
            setMetadata(null); buildErrorsRef.current = []; setSceneErrors([]);
          }
          setError(text(caught));
        }
      } finally {
        probing = false;
        if (live) setLoading(false);
      }
    };
    void poll();
    const stop = startStatusLoop(() => void poll(), props.place, POLL_MS);
    return () => {
      live = false;
      controller.abort();
      stop();
      if (sceneRef.current) disposeAssemblyScene(sceneRef.current);
      sceneRef.current = null;
      loader.dispose();
    };
  }, [props.projectId, props.modelId, props.version, props.place, view, t]);

  useEffect(() => {
    let live = true;
    void developmentApi.list().then((rows) => {
      if (!live) return;
      setProjects(rows.map((project) => ({ id: project.id, title: project.title })));
    }).catch((caught) => { if (live) setAddError(text(caught)); });
    return () => { live = false; };
  }, [props.projectId]);

  useEffect(() => () => { modelRequest.current += 1; }, []);

  const loadModels = useCallback(async (projectId: string) => {
    const request = ++modelRequest.current;
    selectedProject.current = projectId;
    setModelChoices([]); setModelChoice(''); setVersionChoice('');
    if (!projectId) { setProjectLoading(false); return; }
    setProjectLoading(true);
    setAddError('');
    try {
      const list = await cadApi.list(projectId);
      const choices = await Promise.all(list.models.filter((model) => projectId !== props.projectId || model.id !== props.modelId)
        .map(async (model) => ({ model, versions: await cadApi.versions(projectId, model.id) })));
      if (request !== modelRequest.current || selectedProject.current !== projectId) return;
      setModelChoices(choices);
      setModelChoice(choices[0]?.model.id ?? '');
      setVersionChoice(choices[0]?.versions[0] ? String(choices[0].versions[0].number) : '');
    } catch (caught) {
      if (request !== modelRequest.current || selectedProject.current !== projectId) return;
      setModelChoices([]); setModelChoice(''); setVersionChoice(''); setAddError(text(caught));
    } finally { if (request === modelRequest.current) setProjectLoading(false); }
  }, [props.projectId, props.modelId]);

  const selectedModel = useMemo(() => modelChoices.find((choice) => choice.model.id === modelChoice) ?? null, [modelChoices, modelChoice]);
  const restricted = !!metadata && (metadata.restricted || assemblyIsRestricted(metadata.scene));
  const canMutate = props.canEdit && !!metadata && !restricted && !props.busy && !saving && !!props.ticket;
  const invalid = draftParts.some((part) => !validDraft(part));
  const visibleParts = metadata?.parts ?? [];
  const visibleDraft = draftParts.map((part, index) => ({ part, index })).filter(({ part }) =>
    !!metadata && (!restricted && !basePartsRef.current.some((base) => base.project_id === part.project_id && base.model_id === part.model_id && base.version === part.version)
      || visibleParts.some((visible) => visible.project_id === part.project_id && visible.model_id === part.model_id && visible.version === part.version)));
  const readyForSave = canMutate && dirty && !stale && !invalid && baseVersionRef.current === props.version;

  const updateValue = (index: number, field: PlaceField, axis: Axis, value: string) => {
    setDraft(draftParts.map((part, at) => at !== index ? part : {
      ...part,
      [field === 'position_mm' ? 'positionInput' : 'rotationInput']: (field === 'position_mm' ? part.positionInput : part.rotationInput).map((current, atAxis) => atAxis === axis ? value : current) as [string, string, string],
    }));
  };

  const addPart = () => {
    const versionNumber = Number(versionChoice);
    const model = selectedModel?.model;
    if (!projectChoice || !model || !Number.isInteger(versionNumber) || versionNumber < 1 || !canMutate) return;
    const project = projects.find((choice) => choice.id === projectChoice);
    if (!project) return;
    const next = normalizeAssemblyPart({
      project_id: project.id, model_id: model.id, version: versionNumber,
      project_title: project.title, title: model.title, newer_version: null,
      place: { position_mm: [0, 0, 0], rotation_deg: [0, 0, 0] },
    });
    setDraft([...draftParts, draftOf(next)]);
  };

  const removePart = (index: number) => { if (canMutate) setDraft(draftParts.filter((_, at) => at !== index)); };
  const updateVersion = (index: number) => {
    if (!canMutate) return;
    const part = draftParts[index];
    if (!part?.newer_version) return;
    setDraft(draftParts.map((current, at) => at === index ? { ...current, version: current.newer_version!, newer_version: null } : current));
  };

  const save = async () => {
    if (!readyForSave || !props.ticket || restricted) return;
    setSaving(true); setError('');
    try {
      const latest = await assemblyApi.get(props.projectId, props.modelId, baseVersionRef.current);
      if (latest.restricted || assemblyIsRestricted(latest.scene)) {
        if (sceneRef.current) disposeAssemblyScene(sceneRef.current);
        sceneRef.current = null; sceneFingerprintRef.current = ''; buildErrorsRef.current = [];
        setScene(null); setMetadata(latest); setSceneErrors([]);
        throw new Error(t('cad.assembly.restricted'));
      }
      if (!assemblyPartsEqual(latest.parts, basePartsRef.current) || latest.scene.version !== baseVersionRef.current) {
        setStale(true);
        throw new Error(t('cad.assembly.stale'));
      }
      if (!props.canEdit) throw new Error(t('cad.assembly.stale'));
      const result = await assemblyApi.saveParts(props.projectId, props.modelId, props.ticket(), baseVersionRef.current, draftParts.map(cadPartOf), props.note?.trim() ?? '');
      const saved = draftParts.map(cadPartOf);
      basePartsRef.current = saved;
      baseVersionRef.current = result.number;
      setBaseVersion(result.number); setStale(false); setDraftParts(cloneDraft(saved));
      dirtyRef.current = false; setDirty(false);
      props.onDirty?.(false);
      await props.onSaved(result);
    } catch (caught) {
      if (caught instanceof Error && 'status' in caught && Number((caught as { status?: number }).status) === 409) setStale(true);
      const status = (caught as { status?: number })?.status;
      if (status === 401 || status === 403 || status === 404) {
        if (sceneRef.current) disposeAssemblyScene(sceneRef.current);
        sceneRef.current = null; sceneFingerprintRef.current = ''; buildErrorsRef.current = [];
        setScene(null); setMetadata(null); setSceneErrors([]);
      }
      setError(text(caught));
    } finally { setSaving(false); }
  };

  const reload = () => {
    const latest = latestRef.current;
    if (!latest) return;
    const parts = latest.parts.map(normalizeAssemblyPart);
    basePartsRef.current = parts; baseVersionRef.current = latest.scene.version;
    setBaseVersion(latest.scene.version); setDraftParts(cloneDraft(parts)); setStale(false); dirtyRef.current = false; setDirty(false); props.onDirty?.(false);
  };

  return <Stack spacing={1.2} sx={{ width: '100%', minWidth: 0 }} data-testid="cad-assembly">
    <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 1, flexWrap: 'wrap' }}>
      <Typography sx={{ fontSize: 16, fontWeight: 700 }}>{t('cad.assembly.title')}</Typography>
      <Button size="small" variant="contained" disabled={!readyForSave} onClick={() => void save()}>{saving ? <CircularProgress size={16} /> : t('cad.assembly.save')}</Button>
    </Box>
    {error && <Alert severity="error" onClose={() => setError('')}>{error}</Alert>}
    {stale && <Alert severity="warning" action={<Button color="inherit" size="small" onClick={reload}>{t('cad.assembly.reload')}</Button>}>{t('cad.assembly.stale')}</Alert>}
    {metadata && (metadata.restricted || assemblyIsRestricted(metadata.scene)) && <Tooltip title={t('cad.assembly.restrictedTip')}><Alert severity="info">{t('cad.assembly.restricted')}</Alert></Tooltip>}
    {sceneErrors.length > 0 && <Tooltip title={t('cad.assembly.incompleteTip')}><Alert severity="warning">{t('cad.assembly.incomplete')}</Alert></Tooltip>}
    {loading && !metadata && <Box sx={{ display: 'flex', justifyContent: 'center', p: 2 }}><CircularProgress size={22} /></Box>}
    {scene && <Box sx={{ ...viewerFrameSx, maxWidth: 'none', height: 'min(55vh, 560px)', minHeight: 280 }}><UnifiedViewer
      sourceKey={`cad-assembly:${props.projectId}:${props.modelId}:${baseVersion}:${sceneFingerprintRef.current}`}
      resetKey={`cad-assembly:${props.projectId}:${props.modelId}:${baseVersion}`}
      objectScene={scene} initialView="iso" toolbarSpec="full" tree={null} contextLostText={t('contextLost')} noViewText={t('cad.assembly.noView')}
    /></Box>}
    <Paper variant="outlined" sx={{ p: 1, overflowX: 'auto' }}>
      <Table size="small" sx={{ minWidth: 620 }} aria-label={t('cad.assembly.parts')}>
        <TableHead><TableRow><TableCell>{t('cad.assembly.part')}</TableCell><TableCell>{t('cad.assembly.version')}</TableCell><TableCell>{t('cad.assembly.position')}</TableCell><TableCell>{t('cad.assembly.rotation')}</TableCell><TableCell /></TableRow></TableHead>
        <TableBody>{visibleDraft.map(({ part, index }) => <TableRow key={`${part.project_id}:${part.model_id}:${index}`}>
          <TableCell sx={{ verticalAlign: 'top', minWidth: 150 }}><Typography sx={{ fontSize: 12.5, fontWeight: 600 }}>{displayTitle(part.project_title, part.title)}</Typography>{part.newer_version !== null && <Chip size="small" color="info" label={t('cad.assembly.newer')} sx={{ mt: .5, height: 22 }} />}</TableCell>
          <TableCell sx={{ verticalAlign: 'top', whiteSpace: 'nowrap' }}>{part.version}{part.newer_version !== null && <Button size="small" sx={{ display: 'block', p: 0, minWidth: 0, textTransform: 'none' }} disabled={!canMutate} onClick={() => updateVersion(index)}>{t('cad.assembly.update')}</Button>}</TableCell>
          <TableCell sx={{ verticalAlign: 'top' }}><Stack direction="row" spacing={.5}>{AXES.map((axis, axisIndex) => <TextField key={axis} size="small" type="number" label={axis} value={part.positionInput[axisIndex]} disabled={!canMutate} error={part.positionInput[axisIndex].trim() === '' || !Number.isFinite(Number(part.positionInput[axisIndex]))} onChange={(event) => updateValue(index, 'position_mm', axisIndex as Axis, event.target.value)} slotProps={{ htmlInput: { 'aria-label': `${t('cad.assembly.position')} ${axis}` } }} sx={{ width: 68 }} />)}</Stack></TableCell>
          <TableCell sx={{ verticalAlign: 'top' }}><Stack direction="row" spacing={.5}>{AXES.map((axis, axisIndex) => <TextField key={axis} size="small" type="number" label={axis} value={part.rotationInput[axisIndex]} disabled={!canMutate} error={part.rotationInput[axisIndex].trim() === '' || !Number.isFinite(Number(part.rotationInput[axisIndex]))} onChange={(event) => updateValue(index, 'rotation_deg', axisIndex as Axis, event.target.value)} slotProps={{ htmlInput: { 'aria-label': `${t('cad.assembly.rotation')} ${axis}` } }} sx={{ width: 68 }} />)}</Stack></TableCell>
          <TableCell sx={{ verticalAlign: 'top' }}><Button size="small" color="error" disabled={!canMutate} onClick={() => removePart(index)}>{t('cad.assembly.remove')}</Button></TableCell>
        </TableRow>)}</TableBody>
      </Table>
      {visibleDraft.length === 0 && <Typography sx={{ p: 1, fontSize: 13 }}>{t('cad.assembly.noParts')}</Typography>}
    </Paper>
    {props.canEdit && <Paper variant="outlined" sx={{ p: 1 }}>
      <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1} alignItems={{ sm: 'center' }}>
        <TextField select size="small" fullWidth label={t('cad.assembly.project')} value={projectChoice} disabled={!canMutate || projectLoading} onChange={(event) => { const next = event.target.value; setProjectChoice(next); setModelChoice(''); setVersionChoice(''); void loadModels(next); }} inputProps={{ 'aria-label': t('cad.assembly.project') }}>
          {projects.map((project) => <MenuItem key={project.id} value={project.id}>{project.title}</MenuItem>)}
        </TextField>
        <TextField select size="small" fullWidth label={t('cad.assembly.model')} value={modelChoice} disabled={!canMutate || projectLoading} onChange={(event) => { const next = event.target.value; const choice = modelChoices.find((one) => one.model.id === next); setModelChoice(next); setVersionChoice(choice?.versions[0] ? String(choice.versions[0].number) : ''); }} inputProps={{ 'aria-label': t('cad.assembly.model') }}>
          {modelChoices.map((choice) => <MenuItem key={choice.model.id} value={choice.model.id}>{choice.model.title}</MenuItem>)}
        </TextField>
        <TextField select size="small" label={t('cad.assembly.version')} value={versionChoice} disabled={!canMutate || !selectedModel} onChange={(event) => setVersionChoice(event.target.value)} inputProps={{ 'aria-label': t('cad.assembly.version') }} sx={{ minWidth: 110 }}>
          {(selectedModel?.versions ?? []).map((one) => <MenuItem key={one.number} value={String(one.number)}>{one.number}</MenuItem>)}
        </TextField>
        <Button size="small" variant="outlined" disabled={!canMutate || !projectChoice || !modelChoice || !versionChoice} onClick={addPart}>{t('cad.assembly.add')}</Button>
      </Stack>
      {addError && <Alert severity="error" sx={{ mt: 1 }} onClose={() => setAddError('')}>{addError}</Alert>}
    </Paper>}
    {invalid && <Alert severity="error">{t('cad.assembly.invalidPlacement')}</Alert>}
  </Stack>;
};

export default ProjectCadAssembly;
