import React from 'react';
import { Alert, Box, Button, MenuItem, Select, TextField, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { readView, writeView } from '../../lib/viewMemory';
import { expression, firstModel, isOlder, motorKey, parameterRows } from './parameterLogic';
import type { AppParameter, MotorName, ModelParameter, ParameterGraph, Version } from './parameterLogic';
import { shouldAutoOpen } from './editorLifecycle';
import { editorSupported } from './SolidCraftEditor';
import EditorLoadingNote from './EditorLoadingNote';
import { resetPersistentEditor, usePersistentEditorSlot } from './persistentEditorHost';
import { packedCache, preparePacked } from './packedCache';
import { openWithoutCopy } from '../../components/model3d/cadViewState';
import { PACKED_PREPARING, mayAutoReplace, needsPackedCopy, newestOlderPacked } from './packedOpening';
import { invalidateCadReads, sharedCadRead } from '../development/sharedCadReads';
import { addressOf } from './editorLifecycle';
import type { EditorState, LoadedDesign, OpenWish, SolidCraftEditorHandle } from './SolidCraftEditor';

const API = (import.meta.env.VITE_API_URL ?? 'http://localhost:8001') as string;
const COLUMNS = 'minmax(0, 1fr) 92px 85px';
type Model = { id: string; title: string; version: string; format: 'sc' | 'json'; size?: number; packed_size?: number; projects?: string[] };
const lastModel = (raw: unknown) => { const x = raw as { id?: unknown; motor?: unknown } | null; return x && typeof x.id === 'string' && typeof x.motor === 'string' ? { id: x.id, motor: x.motor } : null; };
const message = (error: unknown) => error instanceof Error ? error.message : String(error);
const denied = (error: unknown) => /HTTP (401|403|404)/.test(message(error));
const newestVersionNumber = (all: Version[]) => all.reduce((value, row) => Math.max(value, row.number), 0);

async function json<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API}${path}`, { cache: 'no-store', ...init });
  if (!response.ok) {
    let detail = '';
    try { detail = String((await response.json()).detail ?? ''); } catch { /* use HTTP status */ }
    throw new Error(`HTTP ${response.status}${detail ? `: ${detail}` : ''}`);
  }
  if (init?.method && init.method !== 'GET' && !path.endsWith('/ticket')) invalidateCadReads();
  return response.json() as Promise<T>;
}

export default function CadEditorPage() {
  const { t } = useTranslation('admin');
  const tr = (key: string, options?: Record<string, unknown>) => t(`cadEditor.${key}`, options);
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
  const [preparingOpen, setPreparingOpen] = React.useState<{ id: string; target: string; shown: string | null; started: number } | null>(null);
  const [preparingSeconds, setPreparingSeconds] = React.useState(0);
  const allowLargeSource = React.useRef('');
  selectedRef.current = selected;

  const modelsRead = () => sharedCadRead('admin:models', () => json<{ models: Model[] }>('/api/cad-editor/models'));
  const parametersRead = (id: string) => sharedCadRead(`admin:parameters:${id}`, () => json<{ parameters: AppParameter[] }>(`/api/cad-editor/models/${encodeURIComponent(id)}/parameters`));
  const history = async (id: string) => (await sharedCadRead(`admin:history:${id}`,
    () => json<{ versions: Version[] }>(`/api/cad-editor/models/${encodeURIComponent(id)}/history`))).versions ?? [];
  const run = async (job: () => Promise<void> | undefined) => {
    setError('');
    try { await job(); } catch (e) { if (alive.current) setError(message(e)); }
  };

  React.useEffect(() => {
    if (!capable) return;
    alive.current = true;
    let live = true;
    void Promise.all([modelsRead(),
      json<{ active?: boolean; die?: string; config?: string }>('/api/family/context').catch(() => null)]).then(([reply, work]) => {
      if (!live) return;
      const choices = reply.models ?? [];
      setModels(choices);
      motor.current = work?.active && work.die && work.config ? { die: work.die, config: work.config } : null;
      const first = firstModel(choices.filter((x) => !x.projects), motor.current, readView('cadEditor.last', lastModel));
      if (first) { setSelected(first.id); setStored(first); }
    }).catch((e) => { if (live) { if (denied(e)) { void packedCache.reset(); void resetPersistentEditor(); setModels([]); setStored(null); } setError(message(e)); } });
    return () => { live = false; alive.current = false; };
  }, [capable]);

  React.useEffect(() => {
    if (!selected) return;
    writeView('cadEditor.last', { id: selected, motor: motorKey(motor.current) });
    let live = true;
    void parametersRead(selected)
      .then((reply) => { if (live) setApp(reply.parameters ?? []); })
      .catch((e) => { if (live) { if (denied(e)) { void packedCache.reset(); void resetPersistentEditor(); setModels([]); setStored(null); } setError(message(e)); } });
    void history(selected).then((all) => { if (live) setVersions(all); }).catch((e) => { if (live) setError(message(e)); });
    return () => { live = false; };
  }, [selected]);

  const rows = parameterRows(app, model, graph);
  const older = isOlder(versions, stored?.version);
  const draftDirty = rows.some((row) => drafts[row.name] !== undefined && drafts[row.name] !== String(row.model ?? ''));
  const draftDirtyRef = React.useRef(draftDirty);
  draftDirtyRef.current = draftDirty;
  const mayDiscard = async () => {
    const changed = editor.current ? await editor.current.verifyChanges() : dirty;
    return !(draftDirtyRef.current || changed) || window.confirm(tr('unsaved'));
  };

  React.useEffect(() => {
    if (!shouldAutoOpen(selected, stored?.id, attempted.current, phase)) return;
    attempted.current = selected;
    setWish({});
  }, [phase, selected, stored?.id]);

  React.useEffect(() => {
    if (!preparingOpen) return undefined;
    const tick = () => setPreparingSeconds(Math.floor((Date.now() - preparingOpen.started) / 1000));
    tick(); const timer = window.setInterval(tick, 1000);
    return () => window.clearInterval(timer);
  }, [preparingOpen?.id, preparingOpen?.target, preparingOpen?.started]);
  React.useEffect(() => {
    if (!preparingOpen || preparingOpen.id !== selected) return undefined;
    let live = true, checking = false;
    const check = async () => {
      if (checking || !mayAutoReplace({ dirty, pending, typed: draftDirty, editing: false, busy, visible: !document.hidden })) return;
      checking = true;
      try {
        const path = `/api/cad-editor/models/${encodeURIComponent(preparingOpen.id)}`;
        const answer = await json<{ packed?: boolean; packed_state?: string }>(`${path}/ticket`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ version: preparingOpen.target, packed: true }) });
        if (!answer.packed) {
          if (!live || selectedRef.current !== preparingOpen.id || !openWithoutCopy({ code: answer.packed_state === 'failed' ? 'packed_failed' : '', shown: preparingOpen.shown === null ? null : 1, seconds: (Date.now() - preparingOpen.started) / 1000 })) return;
          allowLargeSource.current = `${preparingOpen.id}:${preparingOpen.target}`;
        }
        if (!live || selectedRef.current !== preparingOpen.id || await editor.current?.verifyChanges()) return;
        if (!live || selectedRef.current !== preparingOpen.id || draftDirtyRef.current) return;
        setPreparingOpen(null); setWish({ version: preparingOpen.target });
      } catch (e) {
        if (denied(e) && !/HTTP 404/.test(message(e))) { await packedCache.reset(); await resetPersistentEditor(); if (live) { setPreparingOpen(null); setModels([]); setStored(null); setVersions([]); setApp([]); } }
        else if (!/HTTP 404/.test(message(e)) && live) setError(message(e));
      } finally { checking = false; }
    };
    void check(); const timer = window.setInterval(() => void check(), 3000);
    return () => { live = false; window.clearInterval(timer); };
  }, [preparingOpen?.id, preparingOpen?.target, preparingOpen?.shown, preparingOpen?.started, selected, dirty, pending, draftDirty, busy]);

  // Without a version the newest one is opened; an older one is opened for viewing and cannot be saved over the newest.
  const load = async (version?: string): Promise<LoadedDesign> => {
    const id = selected;
    const listedPromise = modelsRead();
    const allPromise = history(id).then((value) => ({ value }), (error) => ({ error }));
    const currentPromise = parametersRead(id).then((value) => ({ value }), (error) => ({ error }));
    const listed = await listedPromise;
    const newest = listed.models.find((item) => item.id === id);
    if (!newest) { await packedCache.reset(); await resetPersistentEditor(); setModels([]); setStored(null); throw new Error(tr('noModels')); }
    const allResult = await allPromise;
    if ('error' in allResult) throw allResult.error;
    const all = allResult.value;
    const chosen = version === undefined ? undefined : all.find((item) => item.version === version);
    const latest: Model = chosen ? { ...newest, version: chosen.version, format: chosen.format, size: chosen.size }
      : { ...newest, size: all.find((row) => row.version === newest.version)?.size ?? newest.size };
    const path = `/api/cad-editor/models/${encodeURIComponent(id)}`;
    const ask = () => json<{ path: string; packed?: boolean; packed_state?: string; name?: string; packed_sha256?: string; packed_size?: number }>(`${path}/ticket`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ version: latest.version, packed: true }),
    });
    // The copy with finished bodies opens without building every step again; where there is none, the stored design is opened.
    let made = await ask().catch(async (e) => { if (denied(e) && !/HTTP 404/.test(message(e))) { await packedCache.reset(); await resetPersistentEditor(); } if (latest.format === 'json' && /HTTP 404/.test(message(e))) return null; throw e; });
    // No copy will come: the stored design is opened at once.
    if (made?.packed_state === 'failed') allowLargeSource.current = `${id}:${latest.version}`;
    let displayed = latest;
    if (!made?.packed && needsPackedCopy(latest.size, allowLargeSource.current === `${id}:${latest.version}`)) {
      setPreparingOpen({ id, target: latest.version, shown: null, started: Date.now() });
      const older = await newestOlderPacked(all, chosen?.number ?? newestVersionNumber(all), async (row) => {
        const reply = await json<NonNullable<typeof made>>(`${path}/ticket`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ version: row.version, packed: true }) });
        if (!reply.packed) throw new Error('HTTP 404');
        return reply;
      }, (e) => /HTTP 404/.test(message(e)));
      if (!older) throw new Error(PACKED_PREPARING);
      displayed = { ...newest, version: older.version.version, format: older.version.format, size: older.version.size };
      made = older.packed;
      setPreparingOpen({ id, target: latest.version, shown: displayed.version, started: Date.now() });
    }
    const source = async () => {
      // Asked only when the quick copy of this very version did not open: then the stored design follows by itself.
      if (needsPackedCopy(displayed.size, allowLargeSource.current === `${id}:${displayed.version}`) && selectedRef.current === id) allowLargeSource.current = `${id}:${displayed.version}`;
      try { return (await json<{ text: string }>(`${path}/versions/${encodeURIComponent(displayed.version)}`)).text; }
      catch (e) { if (denied(e)) { await packedCache.reset(); await resetPersistentEditor(); } throw e; }
    };
    // Large source documents must wait for a packed copy; importing JSON here would
    // freeze the editor and defeats the prepared-copy path. Small JSON remains the
    // explicit native fallback used by legacy models.
    const text = displayed.format === 'json' && !made?.packed && !needsPackedCopy(displayed.size, allowLargeSource.current === `${id}:${displayed.version}`) ? await source() : null;
    const currentResult = await currentPromise;
    if ('error' in currentResult) { if (denied(currentResult.error)) { await packedCache.reset(); await resetPersistentEditor(); setModels([]); setStored(null); } throw currentResult.error; }
    const current = currentResult.value;
    if (selectedRef.current === id) { setModels(listed.models); setStored(displayed); setVersions(all); setApp(current.parameters ?? []); setError(''); }
    if (text !== null || !made) {
      if (!text && displayed.format === 'json' && needsPackedCopy(displayed.size, allowLargeSource.current === `${id}:${displayed.version}`)) throw new Error(PACKED_PREPARING);
      return { title: displayed.title, version: displayed.version, text: text ?? '' };
    }
    const packedTicket = made;
    const prepared = packedTicket.packed && packedTicket.packed_sha256
      ? await preparePacked(`admin:${id}:${displayed.version}`, () => Promise.resolve({ ...packedTicket, packed_sha256: packedTicket.packed_sha256! }))
      : null;
    return { title: displayed.title, version: displayed.version, link: addressOf(made.path, () => json<{ path: string }>(`${path}/ticket`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ version: displayed.version, packed: true }) }).then((again) => again.path)),
      ...(made.packed ? { file: made.path.split('/').pop(), name: made.name, source,
        ...(prepared ? { packed: { modelId: `admin:${id}`, sha256: prepared.ticket.packed_sha256, bytes: prepared.bytes } } : {}) } : {}) };
  };
  const open = async (chosen?: Version) => {
    if (!stored || busy || phase === 'opening' || !(await mayDiscard())) return;
    setError('');
    setDrafts({});
    attempted.current = selected;
    setWish({ version: chosen?.version });
  };
  const select = async (id: string) => {
    if (id === selected || busy || phase === 'opening' || !(await mayDiscard())) return;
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
    void run(async () => {
      if (!editor.current) return;
      await editor.current.change({ name, expression: expression(entered, row.unit) });
      setDrafts((old) => { if (old[name] !== raw) return old; const next = { ...old }; delete next[name]; return next; });
    });
  };
  const applyAll = () => {
    const changes: Record<string, string> = {};
    for (const row of rows) if (!row.disabledReason && row.differs && row.target !== null) changes[row.name] = expression(row.target, row.unit);
    if (Object.keys(changes).length) {
      const submitted = Object.fromEntries(Object.keys(changes).map((name) => [name, drafts[name]]));
      void run(async () => {
        if (!editor.current) return;
        await editor.current.change({ changes });
        setDrafts((old) => { const next = { ...old }; for (const name of Object.keys(changes)) if (next[name] === submitted[name]) delete next[name]; return next; });
      });
    }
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
  const returnTo = async () => {
    if (!stored || !older || busy || !(await mayDiscard())) return;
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
    onParameters: (next, used) => { setModel(next); setGraph(used); },
    onError: (text) => { if (text !== PACKED_PREPARING) setError(text); },
  }, async (confirmed) => {
    const changed = await editor.current?.verifyChanges() ?? false;
    const accepted = (confirmed || confirmedSelection.current) && (dirty || !changed)
      || await mayDiscard();
    confirmedSelection.current = false;
    return accepted;
  }, (handle) => { editor.current = handle; });

  if (!capable) return <Typography>{tr('computerNeeded')}</Typography>;
  const loading = phase === 'opening';
  return <Box sx={{ display: 'flex', flexDirection: { xs: 'column', sm: 'row' }, minHeight: 0, height: '100%', overflow: 'hidden' }}>
      <Box sx={{ flex: 1, minWidth: 0, minHeight: { xs: 260, sm: 0 }, position: 'relative' }}>
        {!!selected && !error && !preparingOpen && phase !== 'ready' && <EditorLoadingNote key={selected} text={(seconds) => `${tr('stage.opening')}, ${seconds} s`} />}
        <Box ref={slotRef} data-testid="cad-admin-slot" sx={{ width: '100%', height: '100%' }} />
      </Box>
      <Box component="aside" aria-label={tr('parameters')} sx={{ width: { xs: '100%', sm: 360 }, flexShrink: 0, maxHeight: { xs: '42%', sm: 'none' }, overflowY: 'auto', p: 1,
        borderLeft: { xs: 0, sm: '1px solid' }, borderTop: { xs: '1px solid', sm: 0 }, borderColor: 'divider' }}>
        <Typography variant="subtitle2">{tr('title')}</Typography>
        {phase === 'idle' && <Typography>{tr('fetchOnce')}</Typography>}
        {error && <Alert severity="error">{error}</Alert>}
        {preparingOpen?.id === selected && <Box data-testid="admin-packed-preparing" sx={{ fontSize: 13, display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 0.5 }}>
          {preparingOpen.shown !== null
            ? tr('showingWhilePreparing', { target: preparingOpen.target, seconds: preparingSeconds, shown: preparingOpen.shown })
            : tr('packedPreparingSeconds', { target: preparingOpen.target, seconds: preparingSeconds })}
          <Button size="small" data-testid="admin-open-anyway" disabled={busy || phase === 'opening'} onClick={() => void (async () => {
            if (!(await mayDiscard())) return;
            confirmedSelection.current = true;
            allowLargeSource.current = `${preparingOpen.id}:${preparingOpen.target}`;
            setPreparingOpen(null); setWish({ version: preparingOpen.target });
          })()}>{tr('openAnyway', { target: preparingOpen.target })}</Button>
        </Box>}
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
