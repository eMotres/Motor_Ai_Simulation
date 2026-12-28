import React from 'react';
import { Alert, Box, Button, LinearProgress, MenuItem, Select, TextField, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { holdUnsaved } from '../../lib/unsavedPage';
import { readView, writeView } from '../../lib/viewMemory';
import { expression, isOlder, parameterRows } from './parameterLogic';
import type { AppParameter, ModelParameter, ParameterGraph, Version } from './parameterLogic';

const API = (import.meta.env.VITE_API_URL ?? 'http://localhost:8001') as string;
const EDITOR = '/cad-editor/0.75.0/';
type Model = { id: string; title: string; version: string; format: 'sc' | 'json' };
type SolidCraft = { request(method: string, params?: Record<string, unknown>): Promise<any>; execute(command: string, params?: Record<string, unknown>): Promise<any> };
type EditorWindow = Window & { solidcraft?: SolidCraft };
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
  const loadStarted = React.useRef<number | null>(null);
  const guardRelease = React.useRef<null | (() => void)>(null);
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
  const [phase, setPhase] = React.useState<'idle' | 'warm' | 'opening' | 'ready'>('idle');
  const [busy, setBusy] = React.useState(false);
  const [seconds, setSeconds] = React.useState(0);
  const [error, setError] = React.useState('');
  const [dirty, setDirty] = React.useState(false);
  const [interactionPending, setInteractionPending] = React.useState(false);
  const savedRevision = React.useRef('');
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
    const deadline = Date.now() + 120_000;
    while (generation.current === still && Date.now() < deadline) {
      try { return client(); } catch { await wait(250); }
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
  const guarded = async (job: (still: number) => Promise<void>) => {
    if (busyRef.current) return;
    busyRef.current = true;
    ensureGuard();
    setBusy(true); setSeconds(0); setError('');
    const still = generation.current;
    const started = Date.now();
    const clock = window.setInterval(() => setSeconds(Math.floor((Date.now() - started) / 1000)), 250);
    try {
      await new Promise<void>((resolve) => window.requestAnimationFrame(() => window.requestAnimationFrame(() => resolve())));
      await job(still);
    } catch (e) {
      if (generation.current === still) {
        setError(message(e)); setDrafts({});
        if (phase === 'warm' || phase === 'opening') { setPhase('idle'); setFrameSrc(''); }
      }
    }
    finally { window.clearInterval(clock); busyRef.current = false; setBusy(false); }
  };

  React.useEffect(() => {
    if (!capable) return;
    let alive = true;
    void json<{ models: Model[] }>('/api/cad-editor/models').then((reply) => {
      if (!alive) return;
      const choices = reply.models ?? [];
      setModels(choices);
      const remembered = readView('cadEditor.model', (raw) => typeof raw === 'string' ? raw : null);
      const first = choices.find((item) => item.id === remembered) ?? choices[0];
      if (first) { setSelected(first.id); setStored(first); }
    }).catch((e) => { if (alive) setError(message(e)); });
    return () => { alive = false; generation.current += 1; unbindFrame.current?.(); releaseGuard(); };
  }, [capable]);

  React.useEffect(() => {
    if (!selected) return;
    writeView('cadEditor.model', selected);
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
    if (dirty || draftDirty || busy || interactionPending || phase === 'warm' || phase === 'opening') ensureGuard();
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
    if (phase !== 'warm' && phase !== 'opening') return;
    const timer = window.setInterval(() => setSeconds(Math.floor((Date.now() - (loadStarted.current ?? Date.now())) / 1000)), 250);
    return () => window.clearInterval(timer);
  }, [phase]);

  const onFrameLoad = () => {
    if (phase === 'warm') {
      void guarded(async (still) => {
        const item = stored;
        if (!item) throw new Error(tr('noModels'));
        const sdk = await waitClient(still);
        if (item.format === 'sc') {
          const ticket = await json<{ path: string }>(`/api/cad-editor/models/${encodeURIComponent(item.id)}/ticket`, {
            method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ version: item.version }),
          });
          if (still !== generation.current) return;
          const open = new URL(EDITOR, window.location.origin);
          open.searchParams.set('embed', 'editor');
          open.searchParams.set('open', new URL(ticket.path, window.location.origin).href);
          setPhase('opening'); setFrameKey((old) => old + 1); setFrameSrc(open.href);
        } else {
          const saved = await json<{ text: string }>(`/api/cad-editor/models/${encodeURIComponent(item.id)}/versions/${encodeURIComponent(item.version)}`);
          const imported = await sdk.request('document.import', { text: saved.text, name: item.title });
          if (hasErrors(imported?.errors)) throw new Error((await engineError(sdk)) || tr('openFailed'));
          if (still !== generation.current) return;
          await sdk.request('ui.prefs', { nav: 'solidworks' });
          savedRevision.current = revisionKey(await sdk.request('document.revision'));
          lastObservedRevision.current = savedRevision.current;
          await refresh(sdk, still);
          setPhase('ready'); setDirty(false); setInteractionPending(false); bindFrame();
        }
      });
    } else if (phase === 'opening') {
      void guarded(async (still) => {
        const sdk = await waitClient(still);
        const stem = stored?.version.replace(/\.sc$/, '') ?? '';
        const deadline = Date.now() + 120_000;
        while (generation.current === still) {
          if (Date.now() >= deadline) throw new Error(tr('openFailed'));
          const ui = await sdk.request('ui.inspect');
          const docs = await sdk.execute('document.list');
          const active = docs?.documents?.find((item: any) => item.active);
          if (!ui?.file_picker_busy && !docs?.start_page && active &&
              (String(active.path ?? '').endsWith(`/${stored?.version}`) || active.name === stem)) break;
          const failure = await engineError(sdk);
          if (failure) throw new Error(failure);
          await wait(250);
        }
        if (generation.current !== still) return;
        await sdk.request('ui.prefs', { nav: 'solidworks' });
        savedRevision.current = revisionKey(await sdk.request('document.revision'));
        lastObservedRevision.current = savedRevision.current;
        await refresh(sdk, still);
        if (generation.current === still) { setPhase('ready'); setDirty(false); setInteractionPending(false); bindFrame(); }
      });
    }
  };

  // Without a version the newest one is opened; an older one is opened for viewing and cannot be saved over the newest.
  const load = (chosen?: Version) => {
    if (!stored || busyRef.current || phase === 'warm' || phase === 'opening' || ((dirty || draftDirty || interactionPending) && !window.confirm(tr('unsaved')))) return;
    releaseGuard();
    loadStarted.current = Date.now();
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
      setPhase('warm'); setFrameKey((old) => old + 1); setFrameSrc(`${EDITOR}?embed=editor`);
    });
  };
  const select = (id: string) => {
    if (id === selected || busyRef.current || phase === 'warm' || phase === 'opening' || ((dirty || draftDirty || interactionPending) && !window.confirm(tr('unsaved')))) return;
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
  });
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
    }).then(() => { if (done) { setDirty(false); setInteractionPending(false); setPhase('idle'); setFrameSrc(''); } });
  };

  if (!capable) return <Typography>{tr('computerNeeded')}</Typography>;
  const loading = phase === 'warm' || phase === 'opening';
  return <Box sx={{ display: 'flex', flexDirection: 'column', minHeight: 0, height: '100%' }}>
    <Typography variant="h6">{tr('title')}</Typography>
    {phase === 'idle' && <Typography>{tr('fetchOnce')}</Typography>}
    {error && <Alert severity="error">{error}</Alert>}
    <Box sx={{ display: 'flex', flex: 1, minHeight: 0, gap: 1 }}>
      <Box sx={{ flex: 1, minWidth: 0, position: 'relative' }}>
        {frameSrc && <iframe key={frameKey} ref={frame} src={frameSrc} title={tr('title')} onLoad={onFrameLoad} style={{ width: '100%', height: '100%', border: 0 }} />}
        {(busy || loading) && <Box sx={{ position: 'absolute', inset: 0, bgcolor: 'rgba(0,0,0,.7)', color: 'white', p: 2, zIndex: 2 }}>
          <Typography>{tr('rebuilding')} {seconds}s</Typography><LinearProgress />
        </Box>}
      </Box>
      <Box sx={{ width: 340, overflowY: 'auto', p: 1, borderLeft: '1px solid', borderColor: 'divider' }}>
        <Typography variant="h6">{tr('parameters')}</Typography>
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
        <Box sx={{ display: 'grid', gridTemplateColumns: '1fr 85px 85px', gap: 0.5, fontWeight: 700 }}>
          <Box>{tr('name')}</Box><Box>{tr('application')}</Box><Box>{tr('model')}</Box>
        </Box>
        {rows.map((row) => <Box key={row.key} sx={{ display: 'grid', gridTemplateColumns: '1fr 85px 85px', gap: 0.5, alignItems: 'center', opacity: row.disabledReason ? .5 : 1, my: 0.5 }}>
          <Typography title={row.disabledReason ? tr(row.disabledReason) : undefined} sx={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{row.key}{row.differs ? ' ●' : ''}</Typography>
          <Typography>{row.value ?? '—'} {row.unit}</Typography>
          <TextField size="small" type="number" disabled={phase !== 'ready' || busy || !!row.disabledReason} title={row.disabledReason ? tr(row.disabledReason) : undefined}
            value={drafts[row.name] ?? (row.model ?? '')} onChange={(e) => setDrafts((old) => ({ ...old, [row.name]: e.target.value }))}
            onBlur={(e) => { if (e.target.value !== String(row.model ?? '')) change(row.name, e.target.value); }}
            onKeyDown={(e) => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur(); }} />
        </Box>)}
      </Box>
    </Box>
  </Box>;
}
