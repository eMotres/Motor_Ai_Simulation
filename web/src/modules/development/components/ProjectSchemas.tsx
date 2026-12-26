/** Tab Schemas of a project: its diagrams by name, each interactive and with its versions.  The first one is made from the specification
 *  until somebody saves it; people and agents save by the same call (docs/PROJECT_DIAGRAM.md). */
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { FC } from 'react';
import { Alert, Box, Button, Chip, CircularProgress, Dialog, DialogActions, DialogContent, DialogTitle, Divider, FormControlLabel, IconButton, ListItemText, Menu, MenuItem, Select, Switch, TextField, Tooltip } from '@mui/material';
import HistoryIcon from '@mui/icons-material/History';
import MoreVertIcon from '@mui/icons-material/MoreVert';
import ProjectDiagramView from '../../../components/diagram/ProjectDiagramView';
import type { DiagramPart } from '../../../components/diagram/ProjectDiagramView';
import { emptyDiagram } from '../../../components/diagram/projectDiagram';
import type { ProjectDiagram } from '../../../components/diagram/projectDiagram';
import { holdUnsaved } from '../../../lib/unsavedPage';
import { whenVisible } from '../../../lib/pageVisible';
import { useRememberedView } from '../../../lib/useRememberedView';
import { text } from '../../../lib/viewMemory';
import { DevelopmentApiError, schemasApi } from '../api';
import { documentTitle, MAIN, partsOf, schemaId, shownSchema } from '../schemas';
import type { SchemaAnswer, SchemaHead, SchemaList, SchemaVersion } from '../schemas';

const POLL_MS = 30_000;
const msg = (e: unknown) => (e instanceof Error ? e.message : String(e));

type Conflict = { revision: number; by: string; mine: ProjectDiagram };
/** one small dialog for every text the page asks for */
type Ask = { kind: 'note'; diagram: ProjectDiagram; done: (answer: unknown) => void } | { kind: 'new'; from: string; diagram?: ProjectDiagram } | { kind: 'rename' };

const ProjectSchemas: FC<{ projectId: string; projectTitle: string; language: string; viewOnly?: boolean; /** the diagram a link named (…/schemas?item=<id>), once */ takeLinkItem?: () => string; t: (key: string, opts?: Record<string, unknown>) => string }> = ({ projectId, projectTitle, language, viewOnly, takeLinkItem, t }) => {
  const [list, setList] = useState<SchemaList | null>(null);
  const [error, setError] = useState('');
  const [wanted, setWanted] = useRememberedView<string>(`project.schemas.${projectId}`, '', (raw) => text(raw) ?? null);
  const [old, setOld] = useState<number | null>(null);      // an earlier version that is looked at
  const [shown, setShown] = useState<SchemaAnswer | null>(null);   // the present version of the diagram on the screen
  const [oldHead, setOldHead] = useState<SchemaVersion | null>(null);
  const [readAgain, setReadAgain] = useState(0);
  const [fresh, setFresh] = useState(0);                    // counts the times the drawing on the screen was given up
  const [state, setState] = useState({ editing: false, dirty: false });
  const [parts, setParts] = useState<DiagramPart[]>([]);
  const [menu, setMenu] = useState<{ kind: 'versions' | 'more'; at: HTMLElement } | null>(null);
  const [ask, setAsk] = useState<Ask | null>(null);
  const [value, setValue] = useState('');
  const [internal, setInternal] = useState(true);          // a new diagram of staff stays with staff until somebody opens it
  const [busy, setBusy] = useState(false);
  const [conflict, setConflict] = useState<Conflict | null>(null);

  const id = list ? shownSchema(list, wanted || null) : null;
  const row = list?.schemas.find((s) => s.id === id);
  const canEdit = !viewOnly && !!list?.can_edit, canDraw = canEdit && (shown?.id !== id || shown?.can_edit !== false);
  const title = useCallback((s: { id: string; name: string }) => s.name || t(s.id === MAIN ? 'schemas.main' : 'schemas.unnamed'), [t]);
  const when = (h: SchemaHead) => { const d = new Date(h.at ?? ''); return Number.isNaN(d.getTime()) ? '' : d.toLocaleString(language, { dateStyle: 'medium', timeStyle: 'short' }); };

  const open = (schema: string, version: number | null = null) => { setWanted(schema); setOld(version); setConflict(null); setMenu(null); };
  useEffect(() => {
    let live = true;
    schemasApi.list(projectId).then((l) => {
      if (!live) return;
      const linked = takeLinkItem?.();
      if (linked && l.schemas.some((s) => s.id === linked)) setWanted(linked);
      setList(l);
    }).catch((e: unknown) => { if (live) setError(msg(e)); });
    return () => { live = false; };
  }, [projectId]);   // eslint-disable-line react-hooks/exhaustive-deps

  // what somebody else, or an agent, saved appears by itself; never under the hands of a person who is drawing
  const now = useRef({ id, revision: 0, busy: false });
  now.current = { id, revision: shown && shown.id === id ? shown.revision : -1, busy: state.editing || !!ask };
  useEffect(() => {
    let live = true, timer = 0;
    const look = async () => {
      await whenVisible();
      if (!live) return;
      if (!now.current.busy) {
        try {
          const l = await schemasApi.list(projectId);
          if (!live) return;
          if (!now.current.busy) {
            setList(l);
            const there = l.schemas.find((s) => s.id === now.current.id);
            if (there && now.current.revision >= 0 && there.revision !== now.current.revision) setReadAgain((n) => n + 1);
          }
        } catch { /* the next look */ }
      }
      if (live) timer = window.setTimeout(() => void look(), POLL_MS);
    };
    timer = window.setTimeout(() => void look(), POLL_MS);
    return () => { live = false; window.clearTimeout(timer); };
  }, [projectId]);

  useEffect(() => (state.dirty ? holdUnsaved(t('diagram.discard')) : undefined), [state.dirty, t]);

  // a diagram of its own shows the parts somebody put on it: the menu offers the others
  const editsOther = state.editing && id !== MAIN;
  useEffect(() => {
    if (!editsOther) return undefined;
    let live = true;
    schemasApi.get(projectId, MAIN).then((a) => { if (live) setParts(partsOf(a.diagram, projectId)); }).catch(() => { /* the menu offers plain boxes only */ });
    return () => { live = false; };
  }, [editsOther, projectId]);

  const load = async (): Promise<unknown> => {
    if (old !== null) { const v = await schemasApi.version(projectId, id!, old); setOldHead(v); return v.diagram; }
    const a = await schemasApi.get(projectId, id!); setShown(a); return a.diagram;
  };
  const isNew = !!ask && (ask.kind === 'new' || ask.kind === 'note' && !shown?.revision), kept = list?.staff && isNew ? { internal } : {};
  useEffect(() => { if (isNew) setInternal(true); }, [isNew]);
  const refresh = async () => setList(await schemasApi.list(projectId));
  const run = async (action: () => Promise<unknown>) => { setBusy(true); setError(''); setMenu(null); try { await action(); } catch (e) { setError(msg(e)); } finally { setBusy(false); } };

  const save = (diagram: ProjectDiagram): Promise<unknown> => new Promise((done) => { setValue(''); setError(''); setAsk({ kind: 'note', diagram, done }); });
  const drop = () => { if (ask?.kind === 'note') ask.done(false); setAsk(null); };
  const taken = () => [...(list?.schemas ?? []), ...(list?.archived ?? [])].map((s) => s.id);
  const create = async (name: string, body: { diagram: unknown; internal?: boolean } | { document: string }) => {
    const made = schemaId(name, taken());
    await schemasApi.save(projectId, made, { revision: 0, name, ...body });
    await refresh(); open(made);
  };
  const submit = async () => {
    if (!ask || !id) return;
    setBusy(true); setError('');
    try {
      if (ask.kind === 'rename') setList(await schemasApi.change(projectId, id, { name: value.trim() }));
      else if (ask.kind === 'new') {
        const diagram = ask.diagram ?? (ask.from === 'copy' ? (await schemasApi.get(projectId, id)).diagram : emptyDiagram());
        await create(value.trim(), { diagram, ...kept }); setConflict(null);
      } else {
        try {
          const a = await schemasApi.save(projectId, id, { revision: shown?.revision ?? 0, note: value.trim(), diagram: ask.diagram, ...kept });
          setShown(a); setConflict(null); ask.done(a.diagram); void refresh().catch(() => {});
        } catch (e) {
          const detail = e instanceof DevelopmentApiError && e.status === 409 ? (e.body as { detail?: { revision?: number; by?: string } } | null)?.detail : undefined;
          if (!detail?.revision) throw e;
          setConflict({ revision: detail.revision, by: detail.by ?? '', mine: ask.diagram }); ask.done(false);
        }
      }
      setAsk(null);
    } catch (e) { setError(msg(e)); } finally { setBusy(false); }
  };
  const takeOver = (document: { id: string; name: string }) => run(async () => {
    const main = list?.schemas.find((s) => s.id === MAIN);
    if (main?.automatic) { await schemasApi.save(projectId, MAIN, { revision: 0, document: document.id }); await refresh(); open(MAIN); setReadAgain((n) => n + 1); }
    else await create(documentTitle(document.name) || document.name, { document: document.id });
  });
  const putBack = () => run(async () => {
    const a = await schemasApi.save(projectId, id!, { revision: shown?.revision ?? row?.revision ?? 0, version: old! });
    setShown(a); await refresh(); setOld(null);
  });

  const heads = shown && shown.id === id ? shown.versions : [];
  const present = shown && shown.id === id ? shown : row;
  const stamp = useMemo(() => {
    const h = old !== null ? oldHead : present;
    return !h || present?.automatic ? t('schemas.automatic') : [t('schemas.version', { number: h.revision }), when(h)].filter(Boolean).join(', ');
  }, [old, oldHead, present, t]);   // eslint-disable-line react-hooks/exhaustive-deps

  // the drawing takes the screen under the head of the page; on a phone, where the head is long, a whole screen to scroll to
  const frame = useRef<HTMLDivElement>(null);
  const [height, setHeight] = useState(520);
  useLayoutEffect(() => {
    const fit = () => { if (frame.current) { const over = frame.current.getBoundingClientRect().top + window.scrollY; setHeight(Math.max(window.innerWidth < 600 ? window.innerHeight - 170 : 0, window.innerHeight - over - 14, 440)); } };
    fit();
    const seen = new ResizeObserver(fit); seen.observe(document.body); window.addEventListener('resize', fit);
    return () => { seen.disconnect(); window.removeEventListener('resize', fit); };
  }, [!list]);   // eslint-disable-line react-hooks/exhaustive-deps

  if (!list) return error ? <Alert severity="error">{error}</Alert> : <CircularProgress size={18} />;
  const askTitle = ask && (ask.kind === 'note' ? t('schemas.saveTitle') : ask.kind === 'rename' ? t('schemas.rename') : t('schemas.add'));
  return <Box ref={frame} data-testid="project-schemas" style={{ height }} sx={{ display: 'flex', flexDirection: 'column', boxSizing: 'border-box', border: '1px solid var(--line-soft)', borderRadius: 1.5, overflow: 'hidden', bgcolor: 'var(--panel)' }}>
    {error && !ask && <Alert severity="error" onClose={() => setError('')}>{error}</Alert>}
    {conflict && <Alert severity="warning" data-testid="schemas-conflict" action={<>
      <Button color="inherit" size="small" onClick={() => { setValue(''); setAsk({ kind: 'new', from: 'mine', diagram: conflict.mine }); }}>{t('schemas.saveApart')}</Button>
      <Button color="inherit" size="small" onClick={() => { if (window.confirm(t('schemas.takeTheirsAsk'))) { setConflict(null); setState({ editing: false, dirty: false }); setFresh((n) => n + 1); } }}>{t('schemas.takeTheirs', { number: conflict.revision })}</Button></>}>
      {t('schemas.conflict', { number: conflict.revision, by: conflict.by })}</Alert>}
    {old !== null && <Alert severity="info" data-testid="schemas-old" action={<>
      {canEdit && <Button color="inherit" size="small" disabled={busy} onClick={() => void putBack()}>{t('schemas.putBack')}</Button>}
      <Button color="inherit" size="small" onClick={() => setOld(null)}>{t('schemas.showPresent')}</Button></>}>
      {[t('schemas.version', { number: old }), oldHead?.revision === old ? when(oldHead) : '', oldHead?.revision === old ? oldHead.by : '', oldHead?.revision === old ? oldHead.note : ''].filter(Boolean).join(', ')}</Alert>}
    {!id ? <Box sx={{ p: 2 }}>{canEdit && <Button size="small" onClick={(e) => setMenu({ kind: 'more', at: e.currentTarget })}>{t('schemas.more')}</Button>}</Box> : <Box sx={{ flex: 1, minHeight: 0 }}>
      <ProjectDiagramView key={`${id}:${old ?? ''}:${fresh}`} name={`${projectTitle}: ${title(row!)}`} canEdit={canDraw && old === null} load={load} reloadKey={readAgain} save={save} onState={setState}
        self={projectId} parts={id === MAIN ? undefined : parts} stamp={stamp} t={t}
        left={<Box sx={{ display: 'flex', alignItems: 'center', gap: 1, minWidth: 0 }}>
          {list.schemas.length > 1 ? <Select size="small" value={id} disabled={state.editing} onChange={(e) => open(e.target.value)} inputProps={{ 'aria-label': t('tabs.schemas') }} data-testid="schemas-choose" sx={{ maxWidth: 260, fontWeight: 700, fontSize: 14, '& .MuiSelect-select': { py: 0.5 } }}>
            {list.schemas.map((s) => <MenuItem key={s.id} value={s.id}>{title(s)}</MenuItem>)}</Select>
            : <Box component="span" sx={{ fontWeight: 700, fontSize: 15 }}>{title(row!)}</Box>}
          {present?.internal && <Tooltip title={t('schemas.internalTip')}><Chip size="small" variant="outlined" data-testid="schemas-internal" label={t('schemas.internal')} /></Tooltip>}
          {present?.automatic && <Tooltip title={t('schemas.automaticTip')}><Chip size="small" color="warning" variant="outlined" data-testid="schemas-automatic" label={t('schemas.automatic')} /></Tooltip>}
        </Box>}
        right={<>
          {canEdit && !row?.revision && list.documents.slice(0, 1).map((d) => <Tooltip key={d.id} title={t('schemas.takeOverTip', { name: d.name })}><Button size="small" disabled={busy} data-testid="schemas-take-over" onClick={() => void takeOver(d)}>{t('schemas.takeOver')}</Button></Tooltip>)}
          {heads.length > 0 && <Tooltip title={present ? [when(present), present.by, present.note].filter(Boolean).join(', ') : ''}><Button size="small" startIcon={<HistoryIcon />} data-testid="schemas-versions" onClick={(e) => setMenu({ kind: 'versions', at: e.currentTarget })}>{t('schemas.version', { number: old ?? present!.revision })}</Button></Tooltip>}
          {canEdit && <Tooltip title={t('schemas.more')}><IconButton size="small" aria-label={t('schemas.more')} data-testid="schemas-more" onClick={(e) => setMenu({ kind: 'more', at: e.currentTarget })}><MoreVertIcon fontSize="small" /></IconButton></Tooltip>}
        </>} />
    </Box>}
    <Menu open={menu?.kind === 'versions'} anchorEl={menu?.at} onClose={() => setMenu(null)} slotProps={{ paper: { sx: { maxHeight: 420, maxWidth: 420 } } }}>
      {heads.map((h) => <MenuItem key={h.revision} selected={h.revision === (old ?? present?.revision)} onClick={() => open(id!, h.revision === present?.revision ? null : h.revision)}>
        <ListItemText primary={[t('schemas.version', { number: h.revision }), when(h)].filter(Boolean).join(', ')} secondary={[h.by, h.note].filter(Boolean).join(': ')} slotProps={{ primary: { sx: { fontSize: 14 } }, secondary: { sx: { fontSize: 13, whiteSpace: 'normal' } } }} /></MenuItem>)}
    </Menu>
    <Menu open={menu?.kind === 'more'} anchorEl={menu?.at} onClose={() => setMenu(null)}>
      {id && <MenuItem onClick={() => { setMenu(null); setValue(''); setAsk({ kind: 'new', from: 'copy' }); }}>{t('schemas.addCopy')}</MenuItem>}
      <MenuItem onClick={() => { setMenu(null); setValue(''); setAsk({ kind: 'new', from: 'empty' }); }}>{t('schemas.addEmpty')}</MenuItem>
      {list.documents.map((d) => <MenuItem key={d.id} onClick={() => void takeOver(d)}>{t('schemas.addFrom', { name: d.name })}</MenuItem>)}
      {id && <Divider />}
      {id && list.first !== id && <MenuItem onClick={() => void run(async () => setList(await schemasApi.change(projectId, id, { first: true })))}>{t('schemas.showFirst')}</MenuItem>}
      {id && row && !row.automatic && <MenuItem onClick={() => { setMenu(null); setValue(row.name); setAsk({ kind: 'rename' }); }}>{t('schemas.rename')}</MenuItem>}
      {id && row && !row.automatic && list.staff && <MenuItem data-testid="schemas-audience" onClick={() => { if (row.internal && !window.confirm(t('schemas.openAsk'))) return; void run(async () => { setList(await schemasApi.change(projectId, id, { internal: !row.internal })); setReadAgain((n) => n + 1); }); }}>{t(row.internal ? 'schemas.openToAll' : 'schemas.keepInternal')}</MenuItem>}
      {id && row && !row.automatic && <MenuItem onClick={() => void run(async () => { setList(await schemasApi.change(projectId, id, { archived: true })); setOld(null); })}>{t('schemas.archive')}</MenuItem>}
      {list.archived.length > 0 && <Divider />}
      {list.archived.map((a) => <MenuItem key={a.id} onClick={() => void run(async () => { setList(await schemasApi.change(projectId, a.id, { archived: false })); open(a.id); })}>{t('schemas.restore', { name: title(a) })}</MenuItem>)}
    </Menu>
    <Dialog open={!!ask} onClose={drop} maxWidth="xs" fullWidth>
      <DialogTitle>{askTitle}</DialogTitle>
      <DialogContent>
        {error && ask && <Alert severity="error" sx={{ mb: 1 }}>{error}</Alert>}
        <TextField autoFocus fullWidth size="small" sx={{ mt: 1 }} label={t(ask?.kind === 'note' ? 'schemas.note' : 'schemas.name')} value={value} data-testid="schemas-ask"
          onChange={(e) => setValue(e.target.value.slice(0, ask?.kind === 'note' ? 300 : 80))} onKeyDown={(e) => { if (e.key === 'Enter' && !busy && (ask?.kind === 'note' || value.trim())) void submit(); }} />
        {isNew && list.staff && <Tooltip title={t('schemas.internalTip')}><FormControlLabel sx={{ mt: 1 }} control={<Switch size="small" checked={internal} data-testid="schemas-ask-internal" onChange={(e) => setInternal(e.target.checked)} />} label={t('schemas.internal')} /></Tooltip>}
      </DialogContent>
      <DialogActions>
        <Button onClick={drop}>{t('diagram.cancel')}</Button>
        <Button variant="contained" disabled={busy || (ask?.kind !== 'note' && !value.trim())} data-testid="schemas-ask-save" onClick={() => void submit()}>{t('diagram.save')}</Button>
      </DialogActions>
    </Dialog>
  </Box>;
};

export default ProjectSchemas;
