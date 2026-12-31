// The project's "3D model" tab (owner 2026-11-22): the SAME viewer as Configure, two sources behind one switch.
//
// Generated = the 3-D model of the project's linked configuration, exactly what Configure shows for it (Model3DPanel limited to
// the project's motors, read-only here).  Uploaded = the STEP of the real CAD (full assembly or the simplified integration model),
// uploaded by staff with a revision and a "what changed" note; the viewer opens the newest one that is not archived.  The server
// decides who sees which upload (/api/projects/{id}/model3d): the customer side only the ones marked visible, and the STEP itself
// only through the NDA / verification gate - looking at it here never hands out the file.
import React, { Suspense, lazy, useCallback, useEffect, useMemo, useState } from 'react';
import {
  Alert, Box, Button, Checkbox, CircularProgress, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel, IconButton,
  MenuItem, Select, Switch, Table, TableBody, TableCell, TableHead, TableRow, TextField, ToggleButton, ToggleButtonGroup, Tooltip, Typography,
} from '@mui/material';
import DownloadIcon from '@mui/icons-material/Download';
import ArchiveOutlinedIcon from '@mui/icons-material/ArchiveOutlined';
import UnarchiveOutlinedIcon from '@mui/icons-material/UnarchiveOutlined';
import { useTranslation } from 'react-i18next';
import HelpTip from '../common/HelpTip';
import { UnifiedViewer, viewerFrameSx, type PartGroup } from '../../modules/viewer3d';
import { filenameFromDisposition, formatBytes } from '../../lib/model3d';
import Model3DPanel from './Model3DPanel';
import { useRememberedView } from '../../lib/useRememberedView';
import { bool, oneOf, readView, writeView } from '../../lib/viewMemory';
import { watchChunkImport } from '../../lib/chunkReload';
import { mayLeave } from '../../lib/unsavedPage';
import { cadApi, type CadModelList } from '../../modules/development/projectCad';
import { openingSource, sourceScope, type ModelSource } from './projectModelSource';
import { categoryLabeller } from '../../lib/cadCategories';
import { hasFrameless, modelTree, notFrameless } from './projectModelTree';
import EditOutlinedIcon from '@mui/icons-material/EditOutlined';
import EditorLoadingNote from '../../modules/cadEditor/EditorLoadingNote';

const API = ((import.meta.env.VITE_API_URL ?? 'http://localhost:8001') as string).replace(/\/$/, '');
const enc = encodeURIComponent;
const ProjectCadModels = lazy(watchChunkImport(() => import('./ProjectCadModels')));
const SOURCES = oneOf(['generated', 'uploaded', 'parametric'] as const);

export interface ProjectModelRow {
  id: string; name: string; revision: string; note: string; size: number; sha256: string; uploaded_at: string; uploader: string;
  /** the customer side gets the component names (tree, Frameless) */
  show_part_names?: boolean;
  /** staff only */
  visible_to_customer?: boolean; archived?: boolean; archived_at?: string | null;
}
interface ProjectModelList { models: ProjectModelRow[]; latest: string | null; can_upload: boolean; can_download: boolean }

const base = (projectId: string) => `${API}/api/projects/${enc(projectId)}/model3d`;

async function failure(r: Response): Promise<string> {
  try {
    const body = await r.json();
    const d = body?.detail;
    return typeof d === 'string' ? d : typeof d?.message === 'string' ? d.message : `HTTP ${r.status}`;
  } catch { return `HTTP ${r.status}`; }
}

const UploadDialog: React.FC<{ open: boolean; busy: boolean; onClose: () => void; onSubmit: (f: File, revision: string, note: string, visible: boolean) => void }> =
  ({ open, busy, onClose, onSubmit }) => {
    const { t } = useTranslation('model3d');
    const [file, setFile] = useState<File | null>(null);
    const [revision, setRevision] = useState('');
    const [note, setNote] = useState('');
    const [visible, setVisible] = useState(false);
    useEffect(() => { if (open) { setFile(null); setRevision(''); setNote(''); setVisible(false); } }, [open]);
    return (
      <Dialog open={open} onClose={busy ? undefined : onClose} maxWidth="xs" fullWidth>
        <DialogTitle sx={{ fontSize: 16 }}>{t('project.uploadTitle')}</DialogTitle>
        <DialogContent sx={{ display: 'flex', flexDirection: 'column', gap: 1.5, pt: '8px !important' }}>
          <Button variant="outlined" component="label" size="small" sx={{ textTransform: 'none', justifyContent: 'flex-start' }}>
            {file ? `${file.name} (${formatBytes(file.size)})` : t('project.pickFile')}
            <input hidden type="file" accept=".step,.stp" data-testid="project-model-file" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
          </Button>
          <TextField size="small" label={t('project.revision')} value={revision} onChange={(e) => setRevision(e.target.value)} inputProps={{ maxLength: 40 }} required />
          <TextField size="small" label={t('project.note')} value={note} onChange={(e) => setNote(e.target.value)} inputProps={{ maxLength: 500 }} multiline minRows={2} />
          <Box sx={{ display: 'flex', alignItems: 'center' }}>
            <FormControlLabel control={<Checkbox size="small" checked={visible} onChange={(e) => setVisible(e.target.checked)} />}
              label={<Typography sx={{ fontSize: 13 }}>{t('project.visible')}</Typography>} />
            <HelpTip title={t('project.visibleTip')} />
          </Box>
        </DialogContent>
        <DialogActions>
          <Button size="small" onClick={onClose} disabled={busy}>{t('project.cancel')}</Button>
          <Button size="small" variant="contained" disabled={busy || !file || !revision.trim()} data-testid="project-model-upload-submit"
            startIcon={busy ? <CircularProgress size={14} /> : undefined} onClick={() => file && onSubmit(file, revision.trim(), note.trim(), visible)}>
            {t('project.upload')}
          </Button>
        </DialogActions>
      </Dialog>
    );
  };

const ProjectModel3D: React.FC<{ projectId: string; motors: ReadonlyArray<{ die: string; config: string }>; language?: string; controller?: boolean;
  /** the page in the chat's frame: look and download only (no upload, history, marks or NDA signing) */ viewOnly?: boolean;
  /** the model and version a link named (…/model3d?item=<model>.v<number>), once */ takeLinkItem?: (projectId: string) => string | undefined; onMachiningOpen?: () => void; }> = ({ projectId, motors, language, controller = false, viewOnly = false, takeLinkItem, onMachiningOpen }) => {
  // The link is held here until the editor page really stands: a first drawing of it that waits for its code is thrown away, and the link with it.
  const linkHeld = React.useRef<{ projectId: string; item?: string } | null>(null);
  const holdLinkItem = (id: string) => { if (linkHeld.current?.projectId !== id) linkHeld.current = { projectId: id, item: takeLinkItem?.(id) }; return linkHeld.current.item; };
  const linkOpened = () => { if (linkHeld.current) linkHeld.current.item = undefined; };
  // the parametric model draws its controls into the row of the source switch: one row above the editor (owner 2026-12-28)
  const [cadRow, setCadRow] = useState<HTMLElement | null>(null);
  const { t, ready, i18n } = useTranslation('model3d');
  // remembered across reloads (owner rule: every page remembers where the user was): per project the source chosen and the revision
  // picked, and Show archived; a picked revision that has gone (archived, not visible) falls back to the latest.  With no choice made
  // in this project the tab opens on Uploaded when an uploaded model exists (owner 2026-11-23); a controller project has no Generated.
  const [remembered, setRemembered] = useState<ModelSource | null>(() => readView(sourceScope(projectId), SOURCES));
  const [pickedNow, setPickedNow] = useState<ModelSource | null>(null);   // a click in this visit wins (staff add the first model)
  const [leaveFor, setLeaveFor] = useState<{ source: ModelSource; message: string } | null>(null);
  useEffect(() => { setRemembered(readView(sourceScope(projectId), SOURCES)); setPickedNow(null); }, [projectId]);
  const setSource = (next: ModelSource) => { setPickedNow(next); setRemembered(next); writeView(sourceScope(projectId), next); };
  const [uploadState, setUploadState] = useState<{ project: string; list: ProjectModelList } | null>(null);
  const list = uploadState?.project === projectId ? uploadState.list : null;
  const [uploadResolved, setUploadResolved] = useState<string | null>(null);
  const [showArchived, setShowArchived] = useRememberedView<boolean>('project.model3d.showArchived', false, (raw) => bool(raw) ?? null);
  const pickKey = `project.model3d.pick.${projectId}`;
  const [picked, setPickedState] = useState<string>('');
  const setPicked = (next: string | ((cur: string) => string)) => setPickedState((cur) => {
    const value = typeof next === 'function' ? next(cur) : next;
    if (value) writeView(pickKey, value);
    return value;
  });
  // the components of the model on screen; Frameless hides everything that is not the stator, the coils or the rotor (owner 2026-11-24)
  const [loaded, setLoaded] = useState<{ id: string; groups: PartGroup[] }>({ id: '', groups: [] });
  const [frameless, setFrameless] = useRememberedView<boolean>('project.model3d.frameless', false, (raw) => bool(raw) ?? null);
  const [uploadOpen, setUploadOpen] = useState(false);
  const [customerOpen, setCustomerOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const [cadRetry, setCadRetry] = useState(0);
  // The server lists only parametric models this project reader may see.
  const [cad, setCad] = useState<{ project: string; list: CadModelList } | null>(null);
  const [cadResolved, setCadResolved] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    void cadApi.list(projectId).then((next) => { if (live) setCad({ project: projectId, list: next }); }).catch(() => { if (live) setErr(t('cad.loadFailed')); }).finally(() => { if (live) setCadResolved(projectId); });
    return () => { live = false; };
  }, [projectId, cadRetry]); // eslint-disable-line react-hooks/exhaustive-deps
  const parametric = cad?.project === projectId ? cad.list : null;

  // one key per linked configuration, so the generated view does not reload on every project refresh
  const linked = useMemo(() => motors.filter((m, i) => motors.findIndex((o) => o.die === m.die && o.config === m.config) === i).map((m) => ({ die: m.die, config: m.config })),
    [motors.map((m) => `${m.die}\u0000${m.config}`).join('\u0001')]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    let live = true;
    (async () => {
      try {
        const r = await fetch(`${base(projectId)}${showArchived && !viewOnly ? '?archived=1' : ''}`);
        if (!r.ok) { if (live) setErr(await failure(r)); return; }
        const j = (await r.json()) as ProjectModelList;
        if (!live) return;
        setUploadState({ project: projectId, list: j });
        // the latest upload opens first (and again after an upload)
        const isLive = (id: string | null | undefined) => !!id && j.models.some((m) => m.id === id && !m.archived);
        const remembered = readView(pickKey, (raw) => (typeof raw === 'string' ? raw : null));
        setPicked((cur) => (isLive(cur) ? cur : isLive(remembered) ? remembered! : j.latest ?? ''));
      } catch (e: any) { if (live) setErr(e?.message ?? String(e)); }
      finally { if (live) setUploadResolved(projectId); }
    })();
    return () => { live = false; };
  }, [projectId, showArchived, reload]);

  const shown = useMemo(() => list?.models.find((m) => m.id === picked) ?? null, [list, picked]);
  const groups = useMemo(() => (shown && loaded.id === shown.id ? loaded.groups : []), [loaded, shown]);
  const canFrameless = useMemo(() => hasFrameless(groups), [groups]);
  const framelessOn = frameless && canFrameless;
  const tree = useMemo(() => modelTree(groups, framelessOn, t('project.otherParts'), undefined, categoryLabeller(i18n.language)), [groups, framelessOn, t, i18n.language]);
  const filtered = useMemo(() => (framelessOn ? notFrameless(groups) : null), [groups, framelessOn]);
  const staff = !viewOnly && !!list?.can_upload;
  useEffect(() => { setCustomerOpen(false); setUploadOpen(false); setErr(null); }, [projectId]);
  useEffect(() => { if (!staff) setCustomerOpen(false); }, [staff]);
  const date = (iso: string) => { try { return new Date(iso).toLocaleDateString(language || undefined); } catch { return iso.slice(0, 10); } };

  const upload = async (file: File, revision: string, note: string, visible: boolean) => {
    setBusy(true); setErr(null);
    try {
      const form = new FormData();
      form.append('file', file, file.name);
      form.append('revision', revision);
      if (note) form.append('note', note);
      if (visible) form.append('visible_to_customer', 'true');
      const r = await fetch(base(projectId), { method: 'POST', body: form });
      if (!r.ok) { setErr(await failure(r)); return; }
      const row = (await r.json()) as ProjectModelRow;
      setUploadOpen(false); setPicked(row.id); setReload((n) => n + 1);
    } catch (e: any) { setErr(e?.message ?? String(e)); } finally { setBusy(false); }
  };

  const patch = useCallback(async (row: ProjectModelRow, body: { archived?: boolean; visible_to_customer?: boolean; show_part_names?: boolean; note?: string | null }) => {
    setBusy(true); setErr(null);
    try {
      const r = await fetch(`${base(projectId)}/${enc(row.id)}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
      if (!r.ok) { setErr(await failure(r)); return; }
      setReload((n) => n + 1);
    } catch (e: any) { setErr(e?.message ?? String(e)); } finally { setBusy(false); }
  }, [projectId]);

  const download = async (row: ProjectModelRow) => {
    setBusy(true); setErr(null);
    try {
      const r = await fetch(`${base(projectId)}/${enc(row.id)}/download`);
      if (!r.ok) { setErr(await failure(r)); return; }
      const href = URL.createObjectURL(await r.blob());
      const a = document.createElement('a');
      a.href = href; a.download = filenameFromDisposition(r.headers.get('Content-Disposition'), row.name || 'model.step');
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(href), 10_000);
    } catch (e: any) { setErr(e?.message ?? String(e)); } finally { setBusy(false); }
  };

  const opening = <Box sx={{ position: 'relative', height: 'calc(100vh - 172px)', minHeight: 240 }}><EditorLoadingNote text={(seconds) => t('cad.loading', { seconds })} /></Box>;
  if (!ready) return opening;
  const live = (list?.models ?? []).filter((m) => !m.archived);
  const source: ModelSource = openingSource({ controller, pickedNow, remembered, liveUploads: live.length, parametric: (parametric?.models.length ?? 0) > 0, staff });
  const chooseSource = (next: ModelSource) => {
    if (next === source) return;
    if (source !== 'parametric' || mayLeave((message) => { setLeaveFor({ source: next, message }); return false; })) setSource(next);
  };
  const btn = { textTransform: 'none', fontSize: 12.5 } as const;
  if (cadResolved !== projectId || uploadResolved !== projectId) return <Box data-testid="project-model3d-loading">{opening}</Box>;
  if (!list || (staff && !parametric)) return <Box data-testid="project-model3d-error"><Alert severity="error">{err ?? t('cad.loadFailed')}</Alert><Button onClick={() => { setErr(null); setReload((n) => n + 1); setCadRetry((n) => n + 1); }}>{t('cad.retryOpen')}</Button></Box>;
  const uploadedManagement = staff && (
    <Box>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
        <Typography sx={{ fontSize: 13, fontWeight: 700, flex: 1 }}>{t('project.history')}</Typography>
        <FormControlLabel control={<Switch size="small" checked={showArchived} onChange={(e) => setShowArchived(e.target.checked)} />}
          label={<Typography sx={{ fontSize: 12 }}>{t('project.showArchived')}</Typography>} />
      </Box>
      <Box sx={{ overflowX: 'auto' }}><Table size="small" data-testid="project-model-history">
        <TableHead><TableRow>
          <TableCell>{t('project.revision')}</TableCell><TableCell>{t('project.file')}</TableCell><TableCell>{t('project.note')}</TableCell>
          <TableCell>{t('project.date')}</TableCell><TableCell>{t('project.visibleShort')}</TableCell>
          <TableCell><Box sx={{ display: 'flex', alignItems: 'center' }}>{t('project.partNames')}<HelpTip title={t('project.partNamesTip')} /></Box></TableCell><TableCell />
        </TableRow></TableHead>
        <TableBody>
          {list?.models.length === 0 && <TableRow><TableCell colSpan={7} sx={{ fontSize: 12.5, color: 'var(--text-3)' }}>{t(showArchived ? 'project.noUpload' : 'project.noLive')}</TableCell></TableRow>}
          {list?.models.map((m) => (
            <TableRow key={m.id} hover selected={m.id === picked} sx={{ opacity: m.archived ? 0.55 : 1, cursor: m.archived ? 'default' : 'pointer' }}
              onClick={() => { if (!m.archived) setPicked(m.id); }}>
              <TableCell sx={{ fontSize: 12.5 }}>{m.revision}{m.archived ? ` · ${t('project.archived')}` : ''}</TableCell>
              <TableCell sx={{ fontSize: 12.5 }}><Tooltip title={`sha256 ${m.sha256}`}><span>{m.name} ({formatBytes(m.size)})</span></Tooltip></TableCell>
              <TableCell sx={{ fontSize: 12.5, whiteSpace: 'normal', maxWidth: 320 }} onClick={(e) => e.stopPropagation()}>
                {m.note}
                <Tooltip title={t('project.editNote')}><span><IconButton size="small" disabled={busy} aria-label={t('project.editNote')} data-testid="project-model-edit-note" sx={{ ml: 0.25, p: 0.25 }}
                  onClick={() => { const next = window.prompt(t('project.editNote'), m.note ?? ''); if (next !== null && next !== (m.note ?? '')) void patch(m, { note: next }); }}>
                  <EditOutlinedIcon sx={{ fontSize: 14 }} />
                </IconButton></span></Tooltip>
              </TableCell>
              <TableCell sx={{ fontSize: 12.5 }}>{date(m.uploaded_at)}{m.uploader ? ` · ${m.uploader}` : ''}</TableCell>
              <TableCell onClick={(e) => e.stopPropagation()}><Switch size="small" checked={!!m.visible_to_customer} disabled={busy} inputProps={{ 'aria-label': t('project.visible') }}
                onChange={(e) => void patch(m, { visible_to_customer: e.target.checked })} /></TableCell>
              <TableCell onClick={(e) => e.stopPropagation()}><Switch size="small" checked={!!m.show_part_names} disabled={busy} inputProps={{ 'aria-label': t('project.partNames') }} data-testid="project-model-part-names"
                onChange={(e) => void patch(m, { show_part_names: e.target.checked })} /></TableCell>
              <TableCell onClick={(e) => e.stopPropagation()}>
                {list?.can_download && <Tooltip title={t('downloadStep')}><span><IconButton size="small" disabled={busy} aria-label={t('downloadStep')} onClick={() => void download(m)}><DownloadIcon sx={{ fontSize: 17 }} /></IconButton></span></Tooltip>}
                <Tooltip title={t(m.archived ? 'project.restore' : 'project.archive')}><span><IconButton size="small" disabled={busy} aria-label={t(m.archived ? 'project.restore' : 'project.archive')} onClick={() => void patch(m, { archived: !m.archived })}>
                  {m.archived ? <UnarchiveOutlinedIcon sx={{ fontSize: 17 }} /> : <ArchiveOutlinedIcon sx={{ fontSize: 17 }} />}
                </IconButton></span></Tooltip>
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table></Box>
    </Box>
  );
  return (
    <Box data-testid="project-model3d" sx={{ display: 'flex', flexDirection: 'column', gap: 1, minWidth: 0 }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: source === 'parametric' ? 0.75 : 1.25, flexWrap: source === 'parametric' || staff ? 'nowrap' : 'wrap', ...((source === 'parametric' || staff) ? { overflowX: 'auto', minWidth: 0, '& > *': { flexShrink: 0 } } : {}) }}>
        {staff ? <Typography sx={{ fontSize: 13, fontWeight: 700, whiteSpace: 'nowrap' }}>{t(source === 'parametric' ? 'cad.source' : source === 'uploaded' ? 'project.uploaded' : 'project.generated')}</Typography>
          : controller && !parametric
          ? <Typography sx={{ fontSize: 13, fontWeight: 700 }}>{t('project.uploaded')}{live.length ? ` (${live.length})` : ''}</Typography>
          : <ToggleButtonGroup size="small" exclusive value={source} onChange={(_e, v: ModelSource | null) => { if (v) chooseSource(v); }} aria-label={t('project.source')}>
              <ToggleButton value="uploaded" sx={btn} data-testid="project-model-uploaded">{t('project.uploaded')}{live.length ? ` (${live.length})` : ''}</ToggleButton>
              {!controller && <ToggleButton value="generated" sx={btn} data-testid="project-model-generated">{t('project.generated')}</ToggleButton>}
              {parametric && <ToggleButton value="parametric" sx={btn} data-testid="project-model-parametric">{t('cad.source')}</ToggleButton>}
            </ToggleButtonGroup>}
        <HelpTip title={t(source === 'parametric' ? 'cad.sourceTip' : source === 'generated' ? 'project.generatedTip' : 'project.uploadedTip')} />
        {source === 'uploaded' && live.length > 1 && (
          <Select size="small" value={picked} onChange={(e) => setPicked(String(e.target.value))} sx={{ minWidth: 200 }} aria-label={t('project.revision')}>
            {live.map((m) => <MenuItem key={m.id} value={m.id} sx={{ fontSize: 13 }}>{m.revision} · {m.name}</MenuItem>)}
          </Select>
        )}
        {source === 'uploaded' && shown && (
          list?.can_download
            ? <Button size="small" variant="outlined" sx={btn} disabled={busy} startIcon={<DownloadIcon sx={{ fontSize: 16 }} />} onClick={() => void download(shown)} data-testid="project-model-download">
                {t('downloadStep')} ({formatBytes(shown.size)})
              </Button>
            : <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}><Typography sx={{ fontSize: 12, color: 'var(--text-3)' }}>{t('downloadLocked')}</Typography><HelpTip title={t('downloadLockedHelp')} /></Box>
        )}
        {source === 'uploaded' && shown && canFrameless && (
          <Tooltip title={t('project.framelessTip')}>
            <ToggleButton size="small" value="frameless" selected={framelessOn} onChange={() => setFrameless(!framelessOn)} sx={btn} data-testid="project-model-frameless">
              {t('project.frameless')}
            </ToggleButton>
          </Tooltip>
        )}
        {source === 'parametric' ? <Box ref={setCadRow} sx={{ display: 'contents' }} /> : <Box sx={{ flex: 1 }} />}
        {staff && <Button size="small" variant="outlined" sx={{ ...btn, ml: 'auto', whiteSpace: 'nowrap', flexShrink: 0 }} onClick={() => setCustomerOpen(true)} data-testid="project-model-customer-models">{t('project.customerModels')}</Button>}
      </Box>
      {err && <Alert severity="error" onClose={() => setErr(null)} sx={{ fontSize: 12 }}>{err}</Alert>}

      {source === 'generated' && (list || err) && (   // not before the upload list is known: it may open on Uploaded
        <Box sx={{ ...viewerFrameSx, border: '1px solid var(--line-soft)', borderRadius: 1.5, overflow: 'hidden' }}>
          {linked.length === 0
            ? <Typography sx={{ p: 2, fontSize: 13, color: 'var(--text-3)' }}>{t('project.noLinkedMotor')}</Typography>
            : <Model3DPanel only={linked} viewOnly={viewOnly} />}
        </Box>
      )}

      {source === 'parametric' && parametric && <Suspense fallback={opening}><ProjectCadModels key={projectId} projectId={projectId} first={parametric} language={language} row={cadRow} staff={staff} takeLinkItem={holdLinkItem} onLinkOpened={linkOpened} onMachiningOpen={onMachiningOpen} /></Suspense>}

      {source === 'uploaded' && (
        <>
          {shown && (
            // one short line (owner 2026-12-17: «длинную строчку, она не нужна»): file, revision, date; never wraps, an overlong name ends in
            // an ellipsis.  The checksum and the uploader's note are in the tooltip.
            <Tooltip title={<Box sx={{ whiteSpace: 'pre-line', fontSize: 12 }}>{`${shown.name}\nsha256 ${shown.sha256}`}{shown.note ? `\n${t('project.note')}: ${shown.note}` : ''}</Box>}>
              <Typography data-testid="project-model-line" noWrap sx={{ fontSize: 12.5, color: 'var(--text-2)', minWidth: 0, maxWidth: '100%' }}>
                {t('project.revision')} {shown.revision} · {date(shown.uploaded_at)} · {shown.name}
              </Typography>
            </Tooltip>
          )}
          <Box sx={{ ...viewerFrameSx, position: 'relative', border: '1px solid var(--line-soft)', borderRadius: 1.5, overflow: 'hidden' }}>
            {shown
              ? <UnifiedViewer sourceKey={`project-model:${projectId}:${shown.id}:${shown.show_part_names ? 'names' : ''}`} resetKey={`project-model:${projectId}:${shown.id}`}
                  glbUrl={`${base(projectId)}/${enc(shown.id)}/model.glb`} toolbarSpec="full" tree={tree} hiddenNames={filtered}
                  onLoaded={(r) => setLoaded({ id: shown.id, groups: r.groups })}
                  contextLostText={t('contextLost')} noViewText="" onError={(m) => m && setErr(m)} />
              : <Typography sx={{ p: 2, fontSize: 13, color: 'var(--text-3)' }}>{list ? t('project.noUpload') : ''}</Typography>}
          </Box>
        </>
      )}
      <UploadDialog open={uploadOpen} busy={busy} onClose={() => setUploadOpen(false)} onSubmit={(f, r, n, v) => void upload(f, r, n, v)} />
      <Dialog open={staff && customerOpen} onClose={() => setCustomerOpen(false)} maxWidth="lg" fullWidth>
        <DialogTitle sx={{ fontSize: 16 }}>{t('project.customerModels')}</DialogTitle>
        <DialogContent>{uploadedManagement}</DialogContent>
        <DialogActions><Button onClick={() => setUploadOpen(true)} disabled={busy}>{t('project.upload')}</Button><Button onClick={() => setCustomerOpen(false)}>{t('project.close')}</Button></DialogActions>
      </Dialog>
      <Dialog open={!!leaveFor} onClose={() => setLeaveFor(null)} maxWidth="xs" fullWidth>
        <DialogContent>{leaveFor?.message}</DialogContent>
        <DialogActions>
          <Button onClick={() => setLeaveFor(null)}>{t('project.cancel')}</Button>
          <Button color="warning" onClick={() => { const next = leaveFor?.source; setLeaveFor(null); if (next && mayLeave(() => true)) setSource(next); }}>{t('cad.discardOk')}</Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
};

export default ProjectModel3D;
