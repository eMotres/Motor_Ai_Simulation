// The project page inside a frame of the chat (/embed/project/<id>, owner 2026-12-23): the documents, the 3-D model and the diagrams, to look at and
// to download.  No menu, no uploads, no approvals, no orders: whoever wants more opens the project itself in a new tab.
//
// The session of the browser is used (the chat is the same site).  A signed-out visitor gets a link to the sign-in in a NEW tab,
// because Google's sign-in does not open in a frame; the page starts by itself when the browser has a session.
import React, { Suspense, lazy, useCallback, useEffect, useMemo, useState } from 'react';
import {
  Alert, Box, Button, Chip, CircularProgress, CssBaseline, Dialog, DialogActions, DialogContent, DialogTitle, IconButton, Paper, Tab, Table,
  TableBody, TableCell, TableHead, TableRow, Tabs, ThemeProvider, Tooltip, Typography,
} from '@mui/material';
import ChevronRightIcon from '@mui/icons-material/ChevronRight';
import DownloadIcon from '@mui/icons-material/Download';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import OpenInNewIcon from '@mui/icons-material/OpenInNew';
import { useTranslation } from 'react-i18next';
import { useAuth } from '../../../contexts/AuthContext';
import { useServerLocale } from '../../../i18n/persist';
import { watchChunkImport } from '../../../lib/chunkReload';
import { sessionMoved } from '../../../lib/embedPage';
import { getStoredUser } from '../../../lib/localAuth';
import { NARROW } from '../../../lib/narrowLayout';
import { useRememberedView } from '../../../lib/useRememberedView';
import { oneOf } from '../../../lib/viewMemory';
import { mayLeave } from '../../../lib/unsavedPage';
import { buildAppTheme, loadThemeMode } from '../../../theme';
import { DevelopmentApiError, developmentApi, downloadProjectDocument, downloadProjectDocumentsZip } from '../api';
import { groupByRevision, isReleaseGroupOpen, orderByRelease } from '../documentRevisions';
import { formatBytes } from '../documentsModel';
import type { ProjectDocument, ProjectDocumentList, ProjectMotor, ProjectSummary } from '../types';

// The project's editor stands in a host; the application has one above all pages, this frame one for the model alone.
const PersistentEditorHostProvider = lazy(watchChunkImport(() => import('../../cadEditor/persistentEditorHost').then((m) => ({ default: m.PersistentEditorHostProvider }))));
const ProjectModel3D = lazy(watchChunkImport(() => import('../../../components/model3d/ProjectModel3D')));
const ProjectSchemas = lazy(watchChunkImport(() => import('./ProjectSchemas')));

const msg = (e: unknown) => (e instanceof Error ? e.message : String(e));
type View = 'documents' | 'model3d' | 'schemas';

const centre = (children: React.ReactNode) => <Box sx={{ minHeight: '60vh', display: 'grid', placeItems: 'center', textAlign: 'center' }}><Box>{children}</Box></Box>;

const EmbedFrame: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const theme = useMemo(() => buildAppTheme(loadThemeMode()), []);
  return <ThemeProvider theme={theme}>
    <CssBaseline />
    <Box data-testid="project-embed" sx={{ minHeight: '100vh', bgcolor: 'var(--panel)', color: 'var(--text-0)', p: 1.5 }}>{children}</Box>
  </ThemeProvider>;
};

const EmbedClosed: React.FC = () => {
  const { t } = useTranslation('development', { useSuspense: false });
  return centre(<Typography data-testid="embed-closed">{t('embed.closed')}</Typography>);
};

const EmbedDocuments: React.FC<{ projectId: string; list: ProjectDocumentList }> = ({ projectId, list }) => {
  const { t, i18n } = useTranslation('development');
  const [toggled, setToggled] = useState<Record<string, boolean>>({});
  const [confirmDoc, setConfirmDoc] = useState<ProjectDocument | null>(null);
  const [error, setError] = useState('');
  const releases = list.releases ?? [];
  const current = list.current_release ?? null;
  const labelled = releases.some((r) => r.revision);
  const groups = orderByRelease(groupByRevision(list.documents), releases);
  const run = async (action: () => Promise<unknown>) => { setError(''); try { await action(); } catch (e) { setError(msg(e)); } };
  const dateOf = (iso: string) => { const d = new Date(iso); return Number.isNaN(d.getTime()) ? '' : d.toLocaleDateString(i18n.language); };
  const mark = { ml: 0.5, height: 16, fontSize: 10 } as const;

  const row = (d: ProjectDocument) => <TableRow key={d.id} hover sx={d.superseded ? { opacity: 0.5 } : undefined}>
    <TableCell sx={{ maxWidth: 320, overflowWrap: 'anywhere' }}>
      <Box sx={{ minWidth: 170 }}>{d.name}
      {d.superseded && <Tooltip title={t('documents.supersededTip')}><Chip size="small" label={t('documents.superseded')} sx={mark} /></Tooltip>}
      {d.internal && <Tooltip title={t('documents.internalTip')}><Chip size="small" label={t('documents.colInternal')} sx={mark} /></Tooltip>}
      {d.price_restricted && <Tooltip title={t('documents.priceRestrictedTip')}><Chip size="small" label={t('documents.colPriceRestricted')} sx={mark} /></Tooltip>}</Box>
    </TableCell>
    <TableCell>{t(`documents.folders.${d.folder}`)}</TableCell>
    <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>{formatBytes(d.size, i18n.language)}</TableCell>
    <TableCell sx={{ whiteSpace: 'nowrap' }}>{dateOf(d.uploaded_at)}</TableCell>
    <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>
      {d.superseded && list.superseded_download === false
        ? <Tooltip title={t('documents.supersededViewOnly')}><span><IconButton size="small" disabled aria-label={t('documents.supersededViewOnly')}><DownloadIcon fontSize="small" /></IconButton></span></Tooltip>
        : <Tooltip title={t('documents.download')}><IconButton size="small" aria-label={t('documents.download')}
          onClick={() => { if (d.superseded) setConfirmDoc(d); else void run(() => downloadProjectDocument(projectId, d)); }}><DownloadIcon fontSize="small" /></IconButton></Tooltip>}
    </TableCell>
  </TableRow>;

  return <Box>
    {current !== null && <Tooltip title={t('documents.releaseZipTip')}><Button size="small" startIcon={<DownloadIcon />} sx={{ mb: 1 }}
      onClick={() => void run(() => downloadProjectDocumentsZip(projectId, current))}>{t('documents.releaseZip', { release: current || t('documents.generalDocuments') })}</Button></Tooltip>}
    {error && <Alert severity="error" onClose={() => setError('')} sx={{ mb: 1 }}>{error}</Alert>}
    <Paper sx={{ bgcolor: 'var(--panel-2)', border: '1px solid var(--line-soft)', borderRadius: 1.5, overflow: 'auto' }}>
      <Table size="small" sx={{ [NARROW]: { minWidth: 520 }, '& td, & th': { borderColor: 'var(--panel)', fontSize: 12.5 } }}>
        <TableHead><TableRow>
          <TableCell>{t('documents.colName')}</TableCell><TableCell>{t('documents.colCategory')}</TableCell>
          <TableCell align="right">{t('documents.colSize')}</TableCell><TableCell>{t('documents.colDate')}</TableCell><TableCell />
        </TableRow></TableHead>
        <TableBody>
          {groups.length < 2 ? list.documents.map(row) : groups.map((g) => {
            const open = isReleaseGroupOpen(g, toggled);
            return <React.Fragment key={`rev:${g.key}`}>
              <TableRow><TableCell colSpan={5} sx={{ p: 0, bgcolor: 'var(--panel)' }}>
                <Box component="button" type="button" aria-expanded={open} onClick={() => setToggled((m) => ({ ...m, [g.key]: !open }))}
                  sx={{ display: 'flex', alignItems: 'center', gap: 0.75, width: '100%', px: 1, py: 0.75, border: 0, bgcolor: 'transparent', color: 'inherit',
                    font: 'inherit', fontWeight: 700, textAlign: 'left', cursor: 'pointer', opacity: g.superseded ? 0.5 : 1 }}>
                  {open ? <ExpandMoreIcon fontSize="small" /> : <ChevronRightIcon fontSize="small" />}
                  <span>{g.key || t(labelled ? 'documents.generalDocuments' : 'documents.noRevision')}</span>
                  <Chip size="small" label={g.docs.length} sx={{ height: 16, fontSize: 10 }} />
                  {g.current && labelled && <Chip size="small" color="primary" label={t('documents.currentRelease')} sx={{ height: 18, fontSize: 10.5 }} />}
                  {g.superseded && <Chip size="small" label={t('documents.superseded')} sx={{ height: 18, fontSize: 10.5 }} />}
                </Box>
              </TableCell></TableRow>
              {open && g.docs.map(row)}
            </React.Fragment>;
          })}
          {!list.documents.length && <TableRow><TableCell colSpan={5} align="center" sx={{ py: 3, color: 'var(--text-3)' }}>{t('documents.empty')}</TableCell></TableRow>}
        </TableBody>
      </Table>
    </Paper>
    <Dialog open={!!confirmDoc} onClose={() => setConfirmDoc(null)} maxWidth="xs" fullWidth>
      <DialogTitle>{t('documents.supersededConfirmTitle')}</DialogTitle>
      <DialogContent><Typography sx={{ fontSize: 13 }}>{confirmDoc && t('documents.supersededConfirm', {
        name: confirmDoc.name, release: confirmDoc.revision, current: current || t('documents.generalDocuments') })}</Typography></DialogContent>
      <DialogActions>
        <Button onClick={() => setConfirmDoc(null)}>{t('documents.cancel')}</Button>
        <Button color="warning" onClick={() => { const d = confirmDoc; setConfirmDoc(null); if (d) void run(() => downloadProjectDocument(projectId, d)); }}>{t('documents.downloadAnyway')}</Button>
      </DialogActions>
    </Dialog>
  </Box>;
};

/** `projectId` null: the address names no project (the server sends this page for every address under /embed/project/). */
const ProjectEmbed: React.FC<{ projectId: string | null }> = ({ projectId }) => {
  if (!projectId) return <EmbedFrame><EmbedClosed /></EmbedFrame>;
  return <EmbedProject projectId={projectId} />;
};

const EmbedProject: React.FC<{ projectId: string }> = ({ projectId }) => {
  const { user, resolved, enforced } = useAuth();
  const { t, i18n, ready } = useTranslation('development', { useSuspense: false });
  useServerLocale(i18n, true, user?.email);
  const [project, setProject] = useState<ProjectSummary | null>(null);
  const [list, setList] = useState<ProjectDocumentList | null>(null);
  const [motors, setMotors] = useState<ProjectMotor[] | null>(null);
  const [failed, setFailed] = useState<{ closed: boolean; text: string } | null>(null);
  const [view, setView] = useRememberedView<View>(`embed.project.view.${projectId}`, 'documents', oneOf(['documents', 'model3d', 'schemas'] as const));
  const [leaveFor, setLeaveFor] = useState<{ view: View; message: string } | null>(null);
  const chooseView = (next: View) => {
    if (next === view) return;
    if (mayLeave((message) => { setLeaveFor({ view: next, message }); return false; })) setView(next);
  };
  const email = user?.email ?? null;
  const open = !!user || (resolved && !enforced);   // a backend without sign-in (the local dev server) shows the page at once

  const load = useCallback(async () => {
    try {
      const [p, docs] = await Promise.all([developmentApi.get(projectId), developmentApi.documents(projectId)]);
      setProject(p); setList(docs); setFailed(null);
    } catch (e) {
      const closed = e instanceof DevelopmentApiError && (e.status === 403 || e.status === 404);
      // an answer "not yours any more" empties the page; a failed refresh keeps what is on screen and says so
      if (closed) { setProject(null); setList(null); setMotors(null); }
      setFailed({ closed, text: msg(e) });
    }
  }, [projectId]);
  useEffect(() => { if (open) void load(); }, [open, load]);

  // the linked motors only when the model is looked at
  useEffect(() => {
    if (!project || view !== 'model3d' || motors) return undefined;
    let live = true;
    developmentApi.motors(projectId).then((m) => { if (live) setMotors(m); }).catch((e) => { if (live) setFailed({ closed: false, text: msg(e) }); });
    return () => { live = false; };
  }, [project, view, motors, projectId]);

  // back on this page: another account or none in the browser -> start again with it; the same one -> read the list again
  useEffect(() => {
    const check = () => {
      if (document.visibilityState !== 'visible') return;
      if (sessionMoved(email, getStoredUser()?.email)) window.location.reload();
    };
    const back = () => { check(); if (open && document.visibilityState === 'visible') void load(); };
    window.addEventListener('storage', check);
    window.addEventListener('focus', check);
    document.addEventListener('visibilitychange', back);
    return () => { window.removeEventListener('storage', check); window.removeEventListener('focus', check); document.removeEventListener('visibilitychange', back); };
  }, [email, open, load]);

  const variants = useMemo(() => {
    const shown = (motors ?? []).filter((m) => m.kind !== 'history');
    return [...shown.filter((m) => m.recommended), ...shown.filter((m) => !m.recommended)];
  }, [motors]);

  const appLink = (label: string, variant: 'contained' | 'text') => <Button size="small" variant={variant} component="a" href={`/projects/${projectId}`}
    target="_blank" rel="noopener" endIcon={<OpenInNewIcon />}>{label}</Button>;

  let body: React.ReactNode;
  if (!ready || (!user && !resolved)) body = centre(<CircularProgress size={22} />);
  else if (!open) body = centre(<><Typography sx={{ mb: 1.5 }}>{t('embed.signedOut')}</Typography>{appLink(t('embed.signIn'), 'contained')}</>);
  else if (failed?.closed) body = <EmbedClosed />;
  else if (!project || !list) body = failed ? <Alert severity="error" action={<Button color="inherit" size="small" onClick={() => void load()}>{t('embed.retry')}</Button>}>{failed.text}</Alert> : centre(<CircularProgress size={22} />);
  else body = <>
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
      <Typography component="h1" sx={{ fontSize: 17, fontWeight: 800, overflowWrap: 'anywhere' }}>{project.title}</Typography>
      <Chip size="small" label={t(`status.${project.status}`)} />
      <Box sx={{ flex: 1 }} />
      {appLink(t('embed.openApp'), 'text')}
    </Box>
    <Tabs value={view} onChange={(_e, v: View) => chooseView(v)} sx={{ minHeight: 36, mb: 1.5, '& .MuiTab-root': { minHeight: 36, textTransform: 'none' } }}>
      <Tab value="documents" label={t('embed.documents')} />
      <Tab value="model3d" label={t('embed.model')} />
      <Tab value="schemas" label={t('embed.schemas')} />
    </Tabs>
    <Dialog open={!!leaveFor} onClose={() => setLeaveFor(null)} maxWidth="xs" fullWidth>
      <DialogContent>{leaveFor?.message}</DialogContent>
      <DialogActions>
        <Button onClick={() => setLeaveFor(null)}>{t('cancel')}</Button>
        <Button color="warning" onClick={() => { const next = leaveFor?.view; setLeaveFor(null); if (next && mayLeave(() => true)) setView(next); }}>{t('discardChanges')}</Button>
      </DialogActions>
    </Dialog>
    {failed && <Alert severity="error" onClose={() => setFailed(null)} sx={{ mb: 1 }}>{failed.text}</Alert>}
    {view === 'documents' && <EmbedDocuments projectId={projectId} list={list} />}
    {view === 'model3d' && (motors
      ? <Suspense fallback={<CircularProgress size={18} />}><PersistentEditorHostProvider><ProjectModel3D viewOnly projectId={projectId} motors={variants} language={i18n.language} /></PersistentEditorHostProvider></Suspense>
      : !failed && <CircularProgress size={18} />)}
    {view === 'schemas' && <Suspense fallback={<CircularProgress size={18} />}><ProjectSchemas viewOnly projectId={projectId} projectTitle={project.title} language={i18n.language} t={t} /></Suspense>}
  </>;

  return <EmbedFrame>{body}</EmbedFrame>;
};

export default ProjectEmbed;
