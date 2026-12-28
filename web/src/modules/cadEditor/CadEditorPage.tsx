import React from 'react';
import { Alert, Box, Button, LinearProgress, MenuItem, Select, TextField, Typography, useTheme } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { holdUnsaved } from '../../lib/unsavedPage';
import { readView, writeView } from '../../lib/viewMemory';
import { editorLook, expression, firstModel, isOlder, loadPercent, motorKey, parameterRows } from './parameterLogic';
import type { AppParameter, MotorName, ModelParameter, ParameterGraph, Version } from './parameterLogic';

const API = (import.meta.env.VITE_API_URL ?? 'http://localhost:8001') as string;
const EDITOR = '/cad-editor/0.75.0/';
const COLUMNS = 'minmax(0, 1fr) 92px 85px';
type Model = { id: string; title: string; version: string; format: 'sc' | 'json'; die?: string; config?: string; configs?: Record<string, unknown> | null };
const lastModel = (raw: unknown) => { const x = raw as { id?: unknown; motor?: unknown } | null; return x && typeof x.id === 'string' && typeof x.motor === 'string' ? { id: x.id, motor: x.motor } : null; };
type SolidCraft = { request(method: string, params?: Record<string, unknown>): Promise<any>; execute(command: string, params?: Record<string, unknown>): Promise<any> };
type EditorWindow = Window & typeof globalThis & { solidcraft?: SolidCraft };
/** What the page is doing while it covers the editor; each is shown with its own time. */
type Stage = 'downloading' | 'starting' | 'opening' | 'rebuilding' | 'saving';
const message = (error: unknown) => error instanceof Error ? error.message : String(error);
const revisionKey = (reply: any) => `${reply?.document_id ?? ''}:${reply?.revision ?? ''}`;
const wait = (ms: number) => new Promise<void>((resolve) => window.setTimeout(resolve, ms));
const hasErrors = (raw: unknown) => typeof raw === 'number' ? raw > 0 : Array.isArray(raw) ? raw.length > 0 : !!raw && typeof raw === 'object' && Object.keys(raw).length > 0;

async function json<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API}${path}`, { cache: 'no-store', ...init });
  if (!response.ok) {
    let detail = '';
    try { detail = String((await response.json()).detail ?? ''); } catch { /* use HTTP status */ }
    throw new Error(detail || `HTTP ${response.status}`);
  }
  return response.json() as Promise<T>;
}

function supported(): boolean {
  if (/Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent) || window.matchMedia('(pointer: coarse)').matches) return false;
  if ('gpu' in navigator) return true;
  try { return !!document.createElement('canvas').getContext('webgl2'); } catch { return false; }
}

export default function CadEditorPage() {
  const { t } = useTranslation('admin');
  const tr = (key: string) => t(`cadEditor.${key}`);
  const frame = React.useRef<HTMLIFrameElement>(null);
  const busyRef = React.useRef(false);
  const generation = React.useRef(0);
  const lastObservedRevision = React.useRef('');
  const stageStarted = React.useRef(Date.now());
  const ticketUrl = React.useRef('');
  const guardRelease = React.useRef<null | (() => void)>(null);
  const motor = React.useRef<MotorName | null>(null);                    // the motor in work when the page opened
  const unbindFrame = React.useRef<null | (() => void)>(null);
  const [capable] = React.useState(supported);
  const [models, setModels] = React.useState<Model[]>([]);
  const [selected, setSelected] = React.useState('');
  const [stored, setStored] = React.useState<Model | null>(null);
  const [versions, setVersions] = React.useState<Version[]>([]);
  const [note, setNote] = React.useState('');
  const [app, setApp] = React.useState<AppParameter[]>([]);
  const [model, setModel] = React.useState<ModelParameter[]>([]);
  const [graph, setGraph] = React.useState<ParameterGraph>({});
  const [drafts, setDrafts] = React.useState<Record<string, string>>({});
  const [frameSrc, setFrameSrc] = React.useState('');
  const [frameKey, setFrameKey] = React.useState(0);
  const [phase, setPhase] = React.useState<'idle' | 'opening' | 'ready'>('idle');
  const [stage, setStage] = React.useState<Stage>('rebuilding');
  const [percent, setPercent] = React.useState<number | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [seconds, setSeconds] = React.useState(0);
  const [error, setError] = React.useState('');
  const [dirty, setDirty] = React.useState(false);
  const [interactionPending, setInteractionPending] = React.useState(false);
  const savedRevision = React.useRef('');
  const enter = (next: Stage) => { stageStarted.current = Date.now(); setStage(next); setSeconds(0); setPercent(null); };
  const ensureGuard = () => { if (!guardRelease.current) guardRelease.current = holdUnsaved(tr('unsaved')); };
  const releaseGuard = () => { guardRelease.current?.(); guardRelease.current = null; };
  const bindFrame = () => {
    unbindFrame.current?.();
    const doc = frame.current?.contentDocument;
    if (!doc) return;
    const mark = () => { ensureGuard(); setInteractionPending(true); };
    doc.addEventListener('pointerdown', mark, true);
    doc.addEventListener('keydown', mark, true);
    unbindFrame.current = () => { doc.removeEventListener('pointerdown', mark, true); doc.removeEventListener('keydown', mark, true); };
  };

  const client = () => {
    const app = (frame.current?.contentWindow as EditorWindow | null)?.solidcraft;
    if (!app) throw new Error(tr('notReady'));
    return app;
  };
  const waitClient = async (still: number): Promise<SolidCraft> => {
    // The download may take minutes on a slow line: only one that stands still for two minutes has failed.
    let deadline = Date.now() + 120_000;
    let last: number | null = null;
    while (generation.current === still && Date.now() < deadline) {
      try { return client(); } catch { /* still loading */ }
      const bar = frame.current?.contentDocument?.getElementById('solidcraft_progress');
      const now = loadPercent(bar?.getAttribute('aria-valuenow'));
      if (now !== last) {
        last = now; deadline = Date.now() + 120_000;
        if (now === 100) enter('starting'); else setPercent(now);
      }
      await wait(250);
    }
    throw new Error(tr('notReady'));
  };
  const engineError = async (sdk: SolidCraft) => {
    const [inspect, messages] = await Promise.all([sdk.request('ui.inspect'), sdk.request('ui.messages')]);
    const last = [...(messages?.messages ?? [])].reverse().find((item: any) => item?.error && item?.text);
    return String(last?.text ?? (inspect?.status?.error ? inspect.status.text : '') ?? '');
  };
  const history = async (id: string) => (await json<{ versions: Version[] }>(`/api/cad-editor/models/${encodeURIComponent(id)}/history`)).versions ?? [];
  const refresh = async (sdk: SolidCraft, still: number) => {
    const [listed, used] = await Promise.all([sdk.execute('parameters.list'), sdk.execute('parameters.graph')]);
    if (generation.current !== still) return;
    setModel(Array.isArray(listed?.parameters) ? listed.parameters : []);
    setGraph(used ?? {});
    setDrafts({});
  };
  const guarded = async (job: (still: number) => Promise<void>, doing: Stage = 'rebuilding') => {
    if (busyRef.current) return;
    busyRef.current = true;
    if (doing !== 'opening' && phase !== 'opening') ensureGuard();
    enter(doing); setBusy(true); setError('');
    const still = generation.current;
    try {
      await new Promise<void>((resolve) => window.requestAnimationFrame(() => window.requestAnimationFrame(() => resolve())));
      await job(still);
    } catch (e) {
      if (generation.current === still) {
        setError(message(e)); setDrafts({});
        if (phase === 'opening') { setPhase('idle'); setFrameSrc(''); }
      }
    }
    finally { busyRef.current = false; setBusy(false); }
  };

  React.useEffect(() => {
    if (!capable) return;
    let alive = true;
    void Promise.all([json<{ models: Model[] }>('/api/cad-editor/models'),
      json<{ active?: boolean; die?: string; config?: string }>('/api/family/context').catch(() => null)]).then(([reply, work]) => {
      if (!alive) return;
      const choices = reply.models ?? [];
      setModels(choices);
      motor.current = work?.active && work.die && work.config ? { die: work.die, config: work.config } : null;
      const first = firstModel(choices, motor.current, readView('cadEditor.last', lastModel));
      if (first) { setSelected(first.id); setStored(first); }
    }).catch((e) => { if (alive) setError(message(e)); });
    return () => { alive = false; generation.current += 1; unbindFrame.current?.(); releaseGuard(); };
  }, [capable]);

  React.useEffect(() => {
    if (!selected) return;
    writeView('cadEditor.last', { id: selected, motor: motorKey(motor.current) });
    let alive = true;
    void json<{ parameters: AppParameter[] }>(`/api/cad-editor/models/${encodeURIComponent(selected)}/parameters`)
      .then((reply) => { if (alive) setApp(reply.parameters ?? []); })
      .catch((e) => { if (alive) setError(message(e)); });
    void history(selected).then((all) => { if (alive) setVersions(all); }).catch((e) => { if (alive) setError(message(e)); });
    return () => { alive = false; };
  }, [selected]);

  const rows = parameterRows(app, model, graph);
  const older = isOlder(versions, stored?.version);
  const draftDirty = rows.some((row) => drafts[row.name] !== undefined && drafts[row.name] !== String(row.model ?? ''));
  React.useEffect(() => {
    // Nothing is lost while a model is only being opened: leaving the page asks nothing then.
    if (dirty || draftDirty || interactionPending || (busy && phase !== 'opening')) ensureGuard();
    else releaseGuard();
  }, [dirty, draftDirty, busy, interactionPending, phase, t]);
  React.useEffect(() => {
    if (phase !== 'ready') return;
    const poll = window.setInterval(() => {
      if (busyRef.current || document.hidden) return;
      const still = generation.current;
      busyRef.current = true;
      try {
        const sdk = client();
        void sdk.request('document.revision').then(async (reply) => {
          if (still !== generation.current) return;
          const key = revisionKey(reply);
          if (key !== lastObservedRevision.current) {
            lastObservedRevision.current = key;
            setDirty(key !== savedRevision.current);
            await refresh(sdk, still);
          }
          if (key === savedRevision.current) setInteractionPending(false);
        }).catch((e) => { if (still === generation.current) setError(message(e)); })
          .finally(() => { busyRef.current = false; });
      } catch { busyRef.current = false; }
    }, 5000);
    return () => window.clearInterval(poll);
  }, [phase]);
  React.useEffect(() => {
    if (!busy && phase !== 'opening') return;
    const timer = window.setInterval(() => setSeconds(Math.floor((Date.now() - stageStarted.current) / 1000)), 250);
    return () => window.clearInterval(timer);
  }, [busy, phase]);

  const ticket = async (item: Model) => {
    const made = await json<{ path: string }>(`/api/cad-editor/models/${encodeURIComponent(item.id)}/ticket`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ version: item.version }),
    });
    return new URL(made.path, window.location.origin).href;
  };
  // owner 2026-12-28: the editor wears the application's colours; it forgets its settings, so they are given with every opening
  const { mode, background } = useTheme().palette;
  const look = React.useMemo(() => editorLook(mode, background.default), [mode, background.default]);
  React.useEffect(() => {
    try { window.localStorage.setItem('solidcraft.loading-tone', mode); } catch { /* only the colour of its loading page */ }
    if (phase === 'ready') void client().request('ui.prefs', { ...look }).catch(() => undefined);
  }, [look]);
  const opened = async (sdk: SolidCraft, still: number) => {
    await sdk.request('ui.prefs', { nav: 'solidworks', ...look });
    savedRevision.current = revisionKey(await sdk.request('document.revision'));
    lastObservedRevision.current = savedRevision.current;
    await refresh(sdk, still);
    if (generation.current === still) { setPhase('ready'); setDirty(false); setInteractionPending(false); bindFrame(); }
  };
  const importText = async (sdk: SolidCraft, item: Model, still: number) => {
    const saved = await json<{ text: string }>(`/api/cad-editor/models/${encodeURIComponent(item.id)}/versions/${encodeURIComponent(item.version)}`);
    if (still !== generation.current) return;
    const imported = await sdk.request('document.import', { text: saved.text, name: item.title });
    if (hasErrors(imported?.errors)) throw new Error((await engineError(sdk)) || tr('openFailed'));
    if (still === generation.current) await opened(sdk, still);
  };

  // The editor is started once.  An imported file (.sc) is named in its address, a text version is handed to it when it runs.
  const onFrameLoad = () => {
    const item = stored;
    const win = frame.current?.contentWindow as EditorWindow | null;
    if (phase !== 'opening' || !item || !win) return;
    if (item.format === 'sc') {
      // The link in the address lives two minutes, the first download may take longer: the editor gets a fresh one when it asks.
      const link = ticketUrl.current;
      const fetchOwn = win.fetch.bind(win);
      win.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = input instanceof win.Request ? input.url : String(input);
        return fetchOwn(url === link ? await ticket(item) : input, init);
      };
    }
    void guarded(async (still) => {
      const sdk = await waitClient(still);
      if (still !== generation.current) return;
      enter('opening');
      if (item.format !== 'sc') { await importText(sdk, item, still); return; }
      const stem = item.version.replace(/\.sc$/, '');
      const deadline = Date.now() + 120_000;
      while (generation.current === still) {
        if (Date.now() >= deadline) throw new Error(tr('openFailed'));
        const ui = await sdk.request('ui.inspect');
        const docs = await sdk.execute('document.list');
        const active = docs?.documents?.find((entry: any) => entry.active);
        if (!ui?.file_picker_busy && !docs?.start_page && active &&
            (String(active.path ?? '').endsWith(`/${item.version}`) || active.name === stem)) break;
        const failure = await engineError(sdk);
        if (failure) throw new Error(failure);
        await wait(250);
      }
      if (generation.current === still) await opened(sdk, still);
    }, win.navigator.serviceWorker?.controller ? 'starting' : 'downloading');
  };

  // Without a version the newest one is opened; an older one is opened for viewing and cannot be saved over the newest.
  const load = (chosen?: Version) => {
    if (!stored || busyRef.current || phase === 'opening' || ((dirty || draftDirty || interactionPending) && !window.confirm(tr('unsaved')))) return;
    releaseGuard();
    void guarded(async () => {
      const listed = await json<{ models: Model[] }>('/api/cad-editor/models');
      const newest = listed.models.find((item) => item.id === stored.id);
      if (!newest) throw new Error(tr('noModels'));
      const latest: Model = chosen ? { ...newest, version: chosen.version, format: chosen.format } : newest;
      const all = await history(latest.id);
      const current = await json<{ parameters: AppParameter[] }>(`/api/cad-editor/models/${encodeURIComponent(latest.id)}/parameters`);
      generation.current += 1;
      unbindFrame.current?.(); unbindFrame.current = null;
      savedRevision.current = ''; lastObservedRevision.current = '';
      setModels(listed.models); setStored(latest); setVersions(all); setApp(current.parameters ?? []);
      setDirty(false); setInteractionPending(false); setModel([]); setGraph({}); setDrafts({}); setError('');
      if (phase === 'ready' && latest.format === 'json') {
        // The editor runs already: the version is opened in it, without a new start.
        try { await importText(client(), latest, generation.current); }
        catch (e) { setPhase('idle'); setFrameSrc(''); setError(message(e)); }
        return;
      }
      const open = new URL(EDITOR, window.location.origin);
      open.searchParams.set('embed', 'editor');
      if (latest.format === 'sc') { ticketUrl.current = await ticket(latest); open.searchParams.set('open', ticketUrl.current); }
      setPhase('opening'); setFrameKey((old) => old + 1); setFrameSrc(open.href);
    }, 'opening');
  };
  // owner 2026-12-28: whoever chooses this page or a model sees the model at once, without a button; a failed opening waits for the button
  const shown = React.useRef('');
  React.useEffect(() => {
    if (phase !== 'idle' || !stored || stored.id !== selected || shown.current === selected) return;
    shown.current = selected;
    load();
  }, [phase, selected, stored?.id]);
  const select = (id: string) => {
    if (id === selected || busyRef.current || phase === 'opening' || ((dirty || draftDirty || interactionPending) && !window.confirm(tr('unsaved')))) return;
    releaseGuard(); unbindFrame.current?.(); unbindFrame.current = null;
    generation.current += 1;
    setSelected(id); setStored(models.find((item) => item.id === id) ?? null);
    setDirty(false); setInteractionPending(false); setVersions([]); setNote(''); setApp([]); setModel([]); setGraph({}); setDrafts({}); setError('');
    setPhase('idle'); setFrameSrc('');
  };
  const change = (name: string, raw: string) => {
    const row = rows.find((item) => item.name === name);
    const entered = Number(raw);
    if (!row || row.disabledReason || raw.trim() === '' || !Number.isFinite(entered)) { setDrafts((old) => ({ ...old, [name]: String(row?.model ?? '') })); return; }
    if (row.model !== null && Math.abs(entered - row.model) <= 1e-8) return;
    void guarded(async (still) => {
      const sdk = client();
      await sdk.execute('parameters.change', { name, expression: expression(entered, row.unit) });
      if (still !== generation.current) return;
      setDirty(true);
      await refresh(sdk, still);
    });
  };
  const applyAll = () => void guarded(async (still) => {
    const changes: Record<string, string> = {};
    for (const row of rows) if (!row.disabledReason && row.differs && row.target !== null) changes[row.name] = expression(row.target, row.unit);
    if (!Object.keys(changes).length) return;
    const sdk = client();
    await sdk.execute('parameters.change', { changes });
    if (still !== generation.current) return;
    setDirty(true);
    await refresh(sdk, still);
  });
  const save = () => void guarded(async (still) => {
    if (!stored || older) return;
    const sdk = client();
    const exported = await sdk.request('document.export');
    if (exported?.format !== 'json' || typeof exported.text !== 'string') throw new Error(tr('exportFailed'));
    const result = await json<{ version: string }>(`/api/cad-editor/models/${encodeURIComponent(stored.id)}`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ based_on: stored.version, text: exported.text, note }),
    });
    if (still !== generation.current) return;
    const updated: Model = { ...stored, version: result.version, format: 'json' };
    setStored(updated); setModels((all) => all.map((item) => item.id === updated.id ? updated : item));
    await sdk.request('document.saved', { revision: exported.revision });
    savedRevision.current = revisionKey(exported);
    lastObservedRevision.current = savedRevision.current;
    setDirty(false); setInteractionPending(false); setNote('');
    const all = await history(updated.id);
    if (still === generation.current) setVersions(all);
  }, 'saving');
  const returnTo = () => {
    if (!stored || !older || busyRef.current || ((dirty || draftDirty || interactionPending) && !window.confirm(tr('unsaved')))) return;
    let done = false;
    void guarded(async (still) => {
      await json(`/api/cad-editor/models/${encodeURIComponent(stored.id)}/return`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ version: stored.version, based_on: versions[0].version }),
      });
      if (still !== generation.current) return;
      const [listed, all] = await Promise.all([json<{ models: Model[] }>('/api/cad-editor/models'), history(stored.id)]);
      if (still !== generation.current) return;
      const newest = listed.models.find((item) => item.id === stored.id);
      if (!newest) throw new Error(tr('noModels'));
      // The new version holds what is open already: nothing to load again unless it was changed while being viewed.
      setModels(listed.models); setStored(newest); setVersions(all);
      done = dirty || draftDirty;
    }, 'saving').then(() => { if (done) { setDirty(false); setInteractionPending(false); setPhase('idle'); setFrameSrc(''); } });
  };

  if (!capable) return <Typography sx={{ p: 2 }}>{tr('computerNeeded')}</Typography>;
  const loading = phase === 'opening';
  // owner 2026-12-28: no strip above the model, it takes the whole height; the title and the messages stand in the column on the right
  return <Box sx={{ display: 'flex', minHeight: 0, height: '100%' }}>
    <Box sx={{ flex: 1, minWidth: 0, position: 'relative' }}>
      {frameSrc && <iframe key={frameKey} ref={frame} src={frameSrc} title={tr('title')} onLoad={onFrameLoad} style={{ width: '100%', height: '100%', border: 0 }} />}
      {(busy || loading) && <Box sx={{ position: 'absolute', inset: 0, bgcolor: 'rgba(0,0,0,.7)', color: 'white', p: 2, zIndex: 2 }}>
        <Typography>{tr(`stage.${stage}`)}{percent === null ? '' : ` ${percent}%`} {seconds}s</Typography>
        <LinearProgress variant={percent === null ? 'indeterminate' : 'determinate'} value={percent ?? 0} />
      </Box>}
    </Box>
    <Box component="aside" aria-label={tr('parameters')} sx={{ width: 360, flexShrink: 0, overflowY: 'auto', p: 1, borderLeft: '1px solid', borderColor: 'divider' }}>
      <Typography variant="subtitle2" sx={{ mb: 0.5 }}>{tr('title')}</Typography>
      {error && <Alert severity="error" sx={{ mb: 1 }}>{error}</Alert>}
      {phase === 'idle' && <Typography variant="body2" sx={{ mb: 1 }}>{tr('fetchOnce')}</Typography>}
      <Select size="small" fullWidth value={selected} disabled={busy || loading} onChange={(e) => select(e.target.value)}>
        {models.map((item) => <MenuItem key={item.id} value={item.id}>{item.title}</MenuItem>)}
      </Select>
      <Box sx={{ display: 'flex', flexWrap: 'wrap', my: 1, gap: 0.5 }}>
        <Button disabled={!stored || busy || loading} onClick={() => load()}>{phase === 'idle' ? tr('open') : tr('reopen')}</Button>
        <Button disabled={phase !== 'ready' || busy} onClick={applyAll}>{tr('applyAll')}</Button>
        <Button disabled={phase !== 'ready' || busy || !dirty || draftDirty || older} onClick={save}>{tr('save')}</Button>
        {older && <Button disabled={busy || loading} onClick={returnTo}>{tr('returnTo')}</Button>}
      </Box>
      <TextField size="small" fullWidth label={tr('note')} value={note} disabled={busy || loading || older} onChange={(e) => setNote(e.target.value)}
        slotProps={{ htmlInput: { maxLength: 200 } }} />
      <Typography variant="h6" sx={{ mt: 1 }}>{tr('versions')}</Typography>
      <Box sx={{ maxHeight: 200, overflowY: 'auto', mb: 1 }}>
        {versions.map((item) => <Box key={item.version} component="button" type="button" disabled={busy || loading} onClick={() => load(item)}
          aria-current={item.version === stored?.version} title={tr('view')}
          sx={{ display: 'grid', gridTemplateColumns: '28px 1fr', gap: 0.5, width: '100%', textAlign: 'left', font: 'inherit', color: 'inherit', cursor: 'pointer',
            border: 0, borderBottom: '1px solid', borderColor: 'divider', py: 0.5, bgcolor: item.version === stored?.version ? 'action.selected' : 'transparent' }}>
          <Box sx={{ fontWeight: 700 }}>{item.number}</Box>
          <Box sx={{ minWidth: 0, overflowWrap: 'anywhere' }}>
            <Box>{new Date(item.at).toLocaleString()}</Box><Box>{item.author}</Box><Box>{item.note}</Box>
          </Box>
        </Box>)}
      </Box>
      <Box sx={{ display: 'grid', gridTemplateColumns: COLUMNS, columnGap: 1, fontWeight: 700 }}>
        <Box>{tr('name')}</Box><Box>{tr('application')}</Box><Box>{tr('model')}</Box>
      </Box>
      {rows.map((row) => <Box key={row.key} sx={{ display: 'grid', gridTemplateColumns: COLUMNS, columnGap: 1, alignItems: 'center', opacity: row.disabledReason ? .5 : 1, my: 0.5 }}>
        <Typography title={row.disabledReason ? tr(row.disabledReason) : undefined} sx={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{row.key}{row.differs ? ' ●' : ''}</Typography>
        <Typography>{row.value ?? '—'} {row.unit}</Typography>
        <TextField size="small" type="number" disabled={phase !== 'ready' || busy || !!row.disabledReason} title={row.disabledReason ? tr(row.disabledReason) : undefined}
          value={drafts[row.name] ?? (row.model ?? '')} onChange={(e) => setDrafts((old) => ({ ...old, [row.name]: e.target.value }))}
          onBlur={(e) => { if (e.target.value !== String(row.model ?? '')) change(row.name, e.target.value); }}
          onKeyDown={(e) => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur(); }} />
      </Box>)}
    </Box>
  </Box>;
}
