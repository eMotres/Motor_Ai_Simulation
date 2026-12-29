import React from 'react';
import { Alert, Box, Button, MenuItem, Select, TextField, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { readView, writeView } from '../../lib/viewMemory';
import { expression, firstModel, isOlder, motorKey, parameterRows } from './parameterLogic';
import type { AppParameter, MotorName, ModelParameter, ParameterGraph, Version } from './parameterLogic';
import { shouldAutoOpen } from './editorLifecycle';
import { editorSupported } from './SolidCraftEditor';
import EditorLoadingNote from './EditorLoadingNote';
import { usePersistentEditorSlot } from './persistentEditorHost';
import { addressOf } from './editorLifecycle';
import type { EditorState, LoadedDesign, OpenWish, SolidCraftEditorHandle } from './SolidCraftEditor';

const API = (import.meta.env.VITE_API_URL ?? 'http://localhost:8001') as string;
const COLUMNS = 'minmax(0, 1fr) 92px 85px';
type Model = { id: string; title: string; version: string; format: 'sc' | 'json'; projects?: string[] };
const lastModel = (raw: unknown) => { const x = raw as { id?: unknown; motor?: unknown } | null; return x && typeof x.id === 'string' && typeof x.motor === 'string' ? { id: x.id, motor: x.motor } : null; };
const message = (error: unknown) => error instanceof Error ? error.message : String(error);

async function json<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API}${path}`, { cache: 'no-store', ...init });
  if (!response.ok) {
    let detail = '';
    try { detail = String((await response.json()).detail ?? ''); } catch { /* use HTTP status */ }
    throw new Error(detail || `HTTP ${response.status}`);
  }
  return response.json() as Promise<T>;
}

export default function CadEditorPage() {
  const { t } = useTranslation('admin');
  const tr = (key: string) => t(`cadEditor.${key}`);
  const editor = React.useRef<SolidCraftEditorHandle>(null);
  const alive = React.useRef(true);
  const selectedRef = React.useRef('');
  const motor = React.useRef<MotorName | null>(null);
  const attempted = React.useRef('');
  const confirmedSelection = React.useRef(false);
  const [capable] = React.useState(editorSupported);
  const [models, setModels] = React.useState<Model[]>([]);
  const [selected, setSelected] = React.useState('');
  const [stored, setStored] = React.useState<Model | null>(null);
  const [versions, setVersions] = React.useState<Version[]>([]);
  const [note, setNote] = React.useState('');
  const [app, setApp] = React.useState<AppParameter[]>([]);
  const [model, setModel] = React.useState<ModelParameter[]>([]);
  const [graph, setGraph] = React.useState<ParameterGraph>({});
  const [drafts, setDrafts] = React.useState<Record<string, string>>({});
  const [wish, setWish] = React.useState<OpenWish>(null);
  const [{ phase, busy, pending }, setState] = React.useState<EditorState>({ phase: 'idle', busy: false, pending: false });
  const [error, setError] = React.useState('');
  const [dirty, setDirty] = React.useState(false);
  selectedRef.current = selected;

  const history = async (id: string) => (await json<{ versions: Version[] }>(`/api/cad-editor/models/${encodeURIComponent(id)}/history`)).versions ?? [];
  const run = async (job: () => Promise<void> | undefined) => {
    setError('');
    try { await job(); } catch (e) { if (alive.current) { setError(message(e)); setDrafts({}); } }
  };

  React.useEffect(() => {
    if (!capable) return;
    alive.current = true;
    let live = true;
    void Promise.all([json<{ models: Model[] }>('/api/cad-editor/models'),
      json<{ active?: boolean; die?: string; config?: string }>('/api/family/context').catch(() => null)]).then(([reply, work]) => {
      if (!live) return;
      const choices = reply.models ?? [];
      setModels(choices);
      motor.current = work?.active && work.die && work.config ? { die: work.die, config: work.config } : null;
      const first = firstModel(choices.filter((x) => !x.projects), motor.current, readView('cadEditor.last', lastModel));
      if (first) { setSelected(first.id); setStored(first); }
    }).catch((e) => { if (live) setError(message(e)); });
    return () => { live = false; alive.current = false; };
  }, [capable]);

  React.useEffect(() => {
    if (!selected) return;
    writeView('cadEditor.last', { id: selected, motor: motorKey(motor.current) });
    let live = true;
    void json<{ parameters: AppParameter[] }>(`/api/cad-editor/models/${encodeURIComponent(selected)}/parameters`)
      .then((reply) => { if (live) setApp(reply.parameters ?? []); })
      .catch((e) => { if (live) setError(message(e)); });
    void history(selected).then((all) => { if (live) setVersions(all); }).catch((e) => { if (live) setError(message(e)); });
    return () => { live = false; };
  }, [selected]);

  const rows = parameterRows(app, model, graph);
  const older = isOlder(versions, stored?.version);
  const draftDirty = rows.some((row) => drafts[row.name] !== undefined && drafts[row.name] !== String(row.model ?? ''));
  const mayDiscard = () => !(dirty || draftDirty || pending) || window.confirm(tr('unsaved'));

  React.useEffect(() => {
    if (!shouldAutoOpen(selected, stored?.id, attempted.current, phase)) return;
    attempted.current = selected;
    setWish({});
  }, [phase, selected, stored?.id]);

  // Without a version the newest one is opened; an older one is opened for viewing and cannot be saved over the newest.
  const load = async (version?: string): Promise<LoadedDesign> => {
    const id = selected;
    const listed = await json<{ models: Model[] }>('/api/cad-editor/models');
    const newest = listed.models.find((item) => item.id === id);
    if (!newest) throw new Error(tr('noModels'));
    const all = await history(id);
    const chosen = version === undefined ? undefined : all.find((item) => item.version === version);
    const latest: Model = chosen ? { ...newest, version: chosen.version, format: chosen.format } : newest;
    const current = await json<{ parameters: AppParameter[] }>(`/api/cad-editor/models/${encodeURIComponent(id)}/parameters`);
    const path = `/api/cad-editor/models/${encodeURIComponent(id)}`;
    const ask = () => json<{ path: string; packed?: boolean; name?: string }>(`${path}/ticket`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ version: latest.version, packed: true }),
    });
    // The copy with finished bodies opens without building every step again; where there is none, the stored design is opened.
    const made = await ask().catch((e) => { if (latest.format === 'json') return null; throw e; });
    const source = async () => (await json<{ text: string }>(`${path}/versions/${encodeURIComponent(latest.version)}`)).text;
    const text = latest.format === 'json' && !made?.packed ? await source() : null;
    if (selectedRef.current === id) { setModels(listed.models); setStored(latest); setVersions(all); setApp(current.parameters ?? []); setError(''); }
    if (text !== null || !made) return { title: latest.title, version: latest.version, text: text ?? '' };
    return { title: latest.title, version: latest.version, link: addressOf(made.path, () => ask().then((again) => again.path)),
      ...(made.packed ? { file: made.path.split('/').pop(), name: made.name, source } : {}) };
  };
  const open = (chosen?: Version) => {
    if (!stored || busy || phase === 'opening' || !mayDiscard()) return;
    setError('');
    attempted.current = selected;
    setWish({ version: chosen?.version });
  };
  const select = (id: string) => {
    if (id === selected || busy || phase === 'opening' || !mayDiscard()) return;
    confirmedSelection.current = true;
    // A model of a project is edited on the page of its project: there it has its queue and its one write right.
    const home = models.find((item) => item.id === id)?.projects?.[0];
    if (home) { window.location.assign(`/projects/${encodeURIComponent(home)}/model3d`); return; }
    setWish(null); setState({ phase: 'idle', busy: false, pending: false }); setDirty(false);
    setSelected(id); setStored(models.find((item) => item.id === id) ?? null);
    setVersions([]); setNote(''); setApp([]); setModel([]); setGraph({}); setDrafts({}); setError('');
  };
  const change = (name: string, raw: string) => {
    const row = rows.find((item) => item.name === name);
    const entered = Number(raw);
    if (!row || row.disabledReason || raw.trim() === '' || !Number.isFinite(entered)) { setDrafts((old) => ({ ...old, [name]: String(row?.model ?? '') })); return; }
    if (row.model !== null && Math.abs(entered - row.model) <= 1e-8) return;
    void run(() => editor.current?.change({ name, expression: expression(entered, row.unit) }));
  };
  const applyAll = () => {
    const changes: Record<string, string> = {};
    for (const row of rows) if (!row.disabledReason && row.differs && row.target !== null) changes[row.name] = expression(row.target, row.unit);
    if (Object.keys(changes).length) void run(() => editor.current?.change({ changes }));
  };
  // The base is what this page shows as opened: after a return to an older version that is the new version, which holds the same content.
  const store = async (text: string) => {
    if (!stored || older) throw new Error(tr('noModels'));
    const result = await json<{ version: string }>(`/api/cad-editor/models/${encodeURIComponent(stored.id)}`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ based_on: stored.version, text, note }),
    });
    const updated: Model = { ...stored, version: result.version, format: 'json' };
    if (selectedRef.current === updated.id) {
      setStored(updated); setNote('');
      setModels((all) => all.map((item) => item.id === updated.id ? updated : item));
    }
    return result;
  };
  const save = () => void run(async () => {
    const id = selected;
    await editor.current?.save(note);
    const all = await history(id);
    if (selectedRef.current === id) setVersions(all);
  });
  const returnTo = () => {
    if (!stored || !older || busy || !mayDiscard()) return;
    const id = stored.id;
    void run(async () => {
      let done = false;
      await editor.current?.during('saving', async () => {
        await json(`/api/cad-editor/models/${encodeURIComponent(id)}/return`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ version: stored.version, based_on: versions[0].version }),
        });
        const [listed, all] = await Promise.all([json<{ models: Model[] }>('/api/cad-editor/models'), history(id)]);
        if (selectedRef.current !== id) return;
        const newest = listed.models.find((item) => item.id === id);
        if (!newest) throw new Error(tr('noModels'));
        // The new version holds what is open already: nothing to load again unless it was changed while being viewed.
        setModels(listed.models); setStored(newest); setVersions(all);
        done = dirty || draftDirty;
      });
      if (done) setWish(null);
    });
  };

  const { slotRef } = usePersistentEditorSlot(capable && selected ? `admin:${selected}` : '', {
    open: wish, load, save: store, canEdit: true, canSave: !older, unsaved: draftDirty,
    onChanged: setDirty, onState: setState,
    onParameters: (next, used) => { setModel(next); setGraph(used); setDrafts({}); },
    onError: (text) => { setError(text); setDrafts({}); },
  }, (confirmed) => { const accepted = confirmed || confirmedSelection.current || mayDiscard(); confirmedSelection.current = false; return accepted; }, (handle) => { editor.current = handle; });

  if (!capable) return <Typography>{tr('computerNeeded')}</Typography>;
  const loading = phase === 'opening';
  return <Box sx={{ display: 'flex', flexDirection: { xs: 'column', sm: 'row' }, minHeight: 0, height: '100%', overflow: 'hidden' }}>
      <Box sx={{ flex: 1, minWidth: 0, minHeight: { xs: 260, sm: 0 }, position: 'relative' }}>
        {!!selected && !error && phase !== 'ready' && <EditorLoadingNote key={selected} text={(seconds) => `${tr('stage.opening')}, ${seconds} s`} />}
        <Box ref={slotRef} data-testid="cad-admin-slot" sx={{ width: '100%', height: '100%' }} />
      </Box>
      <Box component="aside" aria-label={tr('parameters')} sx={{ width: { xs: '100%', sm: 360 }, flexShrink: 0, maxHeight: { xs: '42%', sm: 'none' }, overflowY: 'auto', p: 1,
        borderLeft: { xs: 0, sm: '1px solid' }, borderTop: { xs: '1px solid', sm: 0 }, borderColor: 'divider' }}>
        <Typography variant="subtitle2">{tr('title')}</Typography>
        {phase === 'idle' && <Typography>{tr('fetchOnce')}</Typography>}
        {error && <Alert severity="error">{error}</Alert>}
        <Typography variant="h6">{tr('parameters')}</Typography>
        <Select size="small" fullWidth value={selected} disabled={busy || loading} onChange={(e) => select(e.target.value)}>
          {models.map((item) => <MenuItem key={item.id} value={item.id}>{item.title}</MenuItem>)}
        </Select>
        <Box sx={{ display: 'flex', flexWrap: 'wrap', my: 1, gap: 0.5 }}>
          <Button disabled={!stored || busy || loading} onClick={() => open()}>{phase === 'idle' ? tr('open') : tr('reopen')}</Button>
          <Button disabled={phase !== 'ready' || busy} onClick={applyAll}>{tr('applyAll')}</Button>
          <Button disabled={phase !== 'ready' || busy || !dirty || draftDirty || older} onClick={save}>{tr('save')}</Button>
          {older && <Button disabled={busy || loading} onClick={returnTo}>{tr('returnTo')}</Button>}
        </Box>
        <TextField size="small" fullWidth label={tr('note')} value={note} disabled={busy || loading || older} onChange={(e) => setNote(e.target.value)}
          slotProps={{ htmlInput: { maxLength: 200 } }} />
        <Typography variant="h6" sx={{ mt: 1 }}>{tr('versions')}</Typography>
        <Box sx={{ maxHeight: 200, overflowY: 'auto', mb: 1 }}>
          {versions.map((item) => <Box key={item.version} component="button" type="button" disabled={busy || loading} onClick={() => open(item)}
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
