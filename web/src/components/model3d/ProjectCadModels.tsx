// Project > 3D model > Parametric: the project's own parametric models in the embedded SolidCraft editor (prototype, administrators only; the
// server answers 404 to everybody else and this part is then not on the page at all).
//
// Opening is looking.  "Edit" asks the server for the write right of this model: one window at a time, the others wait in order.  A save is a new
// draft and gives the right back; whoever goes on working gets it again with the next change, unless somebody else's turn has come.  A design that
// can no longer become the next version stays in the editor and can be stored as a model of its own or as a file.
import React, { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Alert, Box, Button, Chip, CircularProgress, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Select, Table, TableBody, TableCell,
  TableHead, TableRow, TextField, Tooltip, Typography,
} from '@mui/material';
import { useTranslation } from 'react-i18next';
import { watchChunkImport } from '../../lib/chunkReload';
import { readView, writeView } from '../../lib/viewMemory';
import { CadError, NO_RIGHT, WriteRight, cadApi, outcome, type CadModel, type CadModelList, type CadVersion, type MyRight } from '../../modules/development/projectCad';
import type { EditorState, OpenWish, SolidCraftEditorHandle } from '../../modules/cadEditor/SolidCraftEditor';
import type { ModelParameter } from '../../modules/cadEditor/parameterLogic';

const SolidCraftEditor = lazy(watchChunkImport(() => import('../../modules/cadEditor/SolidCraftEditor')));
const STATUS_MS = 15_000;
/** as in the editor part: a computer with a graphics card in the browser (asked here so that the part itself loads only when a design is opened) */
const editorSupported = () => !/Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent) && !window.matchMedia('(pointer: coarse)').matches;
const NOTE_MAX = 200;
const btn = { textTransform: 'none', fontSize: 12.5 } as const;
const cell = { fontSize: 12.5 } as const;
const text = (e: unknown) => (e instanceof Error ? e.message : String(e));

function saveFile(name: string, content: string) {
  const href = URL.createObjectURL(new Blob([content], { type: 'application/json' }));
  const a = document.createElement('a');
  a.href = href; a.download = `${name.replace(/[^\p{L}\p{N} ._-]+/gu, '_')}.json`;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(href), 10_000);
}

const NewModelDialog: React.FC<{ open: boolean; busy: boolean; onClose: () => void; onSubmit: (title: string, file: File, note: string) => void }> = ({ open, busy, onClose, onSubmit }) => {
  const { t } = useTranslation('model3d');
  const [title, setTitle] = useState('');
  const [note, setNote] = useState('');
  const [file, setFile] = useState<File | null>(null);
  useEffect(() => { if (open) { setTitle(''); setNote(''); setFile(null); } }, [open]);
  return <Dialog open={open} onClose={busy ? undefined : onClose} maxWidth="xs" fullWidth>
    <DialogTitle sx={{ fontSize: 16 }}>{t('cad.add')}</DialogTitle>
    <DialogContent sx={{ display: 'flex', flexDirection: 'column', gap: 1.5, pt: '8px !important' }}>
      <Button variant="outlined" component="label" size="small" sx={{ ...btn, justifyContent: 'flex-start' }}>
        {file ? file.name : t('cad.pickFile')}
        <input hidden type="file" accept=".json" data-testid="cad-file" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
      </Button>
      <TextField size="small" label={t('cad.title')} value={title} onChange={(e) => setTitle(e.target.value)} slotProps={{ htmlInput: { maxLength: 120 } }} required />
      <TextField size="small" label={t('cad.note')} value={note} onChange={(e) => setNote(e.target.value)} slotProps={{ htmlInput: { maxLength: NOTE_MAX } }} />
    </DialogContent>
    <DialogActions>
      <Button size="small" onClick={onClose} disabled={busy}>{t('project.cancel')}</Button>
      <Button size="small" variant="contained" disabled={busy || !file || !title.trim()} data-testid="cad-add-submit" onClick={() => file && onSubmit(title.trim(), file, note.trim())}>{t('cad.add')}</Button>
    </DialogActions>
  </Dialog>;
};

interface Question { text: string; ok: string; value?: string; answer: (value: string | null) => void }

/** The page's own question: the browser's confirm and prompt do nothing inside the chat's frame. */
const AskDialog: React.FC<{ question: Question | null; onDone: () => void }> = ({ question, onDone }) => {
  const { t } = useTranslation('model3d');
  const [value, setValue] = useState('');
  useEffect(() => { setValue(question?.value ?? ''); }, [question]);
  const done = (answer: string | null) => { question?.answer(answer); onDone(); };
  const named = question?.value !== undefined;
  return <Dialog open={!!question} onClose={() => done(null)} maxWidth="xs" fullWidth data-testid="cad-ask">
    <DialogContent>{named
      ? <TextField autoFocus fullWidth size="small" sx={{ mt: 1 }} label={question?.text} value={value} onChange={(e) => setValue(e.target.value)} slotProps={{ htmlInput: { maxLength: 120 } }} />
      : <Typography sx={{ fontSize: 14 }}>{question?.text}</Typography>}</DialogContent>
    <DialogActions>
      <Button size="small" onClick={() => done(null)}>{t('project.cancel')}</Button>
      <Button size="small" variant="contained" disabled={named && !value.trim()} onClick={() => done(value.trim())} data-testid="cad-ask-ok">{question?.ok}</Button>
    </DialogActions>
  </Dialog>;
};

const ProjectCadModels: React.FC<{ projectId: string; first: CadModelList; language?: string }> = ({ projectId, first, language }) => {
  const { t } = useTranslation('model3d');
  const pickKey = `project.cad.pick.${projectId}`;
  const [capable] = useState(editorSupported);
  const [list, setList] = useState(first);
  const [picked, setPicked] = useState(() => { const kept = readView(pickKey, (raw) => (typeof raw === 'string' ? raw : null)); return first.models.some((m) => m.id === kept) ? kept! : first.models[0]?.id ?? ''; });
  const [versions, setVersions] = useState<CadVersion[]>([]);
  const [right, setRight] = useState<MyRight>(NO_RIGHT);
  const [basedOn, setBasedOn] = useState(0);        // the version the design in the editor was made from; 0 = the editor is closed
  const [dirty, setDirty] = useState(false);
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [offline, setOffline] = useState('');
  const [told, setTold] = useState('');
  const [adding, setAdding] = useState(false);
  const [question, setQuestion] = useState<Question | null>(null);
  const ask = (words: string, ok: string, value?: string) => new Promise<string | null>((answer) => { setQuestion({ text: words, ok, value, answer }); });
  const [stays, setStays] = useState(false);         // stored and still at work: the next change asks for the right again
  const editor = useRef<SolidCraftEditorHandle>(null);
  const holder = useRef<WriteRight | null>(null);
  const touched = useRef(false);                     // changed since the last sign of life
  const goingOn = useRef(false);
  const goOn = (on: boolean) => { goingOn.current = on; setStays(on); };
  const [wish, setWish] = useState<OpenWish>(null);
  const [state, setState] = useState<EditorState>({ phase: 'idle', busy: false, pending: false });
  const [parameters, setParameters] = useState<ModelParameter[]>([]);   // without the dimensions the editor numbers itself (d1, d2 ...)
  const [typed, setTyped] = useState<Record<string, string>>({});

  const model = useMemo(() => list.models.find((m) => m.id === picked) ?? null, [list, picked]);
  const newest = Math.max(model?.version ?? 0, right.version);
  const now = outcome({ right: right.state, basedOn, newest, dirty });
  const canSave = right.state === 'editing' && basedOn === newest;

  const refresh = useCallback(async (id: string) => {
    const next = await cadApi.list(projectId);
    setList(next);
    if (next.models.some((m) => m.id === id)) setVersions(await cadApi.versions(projectId, id));
  }, [projectId]);

  useEffect(() => {
    if (!picked) return undefined;
    writeView(pickKey, picked);
    let live = true;
    const look = () => {
      if (document.hidden) return;
      void refresh(picked).then(() => { if (live) setOffline(''); }).catch((e) => { if (live) setOffline(text(e)); });   // gone again with the next answer
    };
    look();
    const timer = window.setInterval(look, STATUS_MS);
    const mine = new WriteRight(projectId, picked, (n) => { if (live) setRight(n); }, () => { const was = touched.current; touched.current = false; return was; });
    holder.current = mine;
    const closing = () => void mine.leave();           // a reload would otherwise wait behind its own old window for 90 s
    window.addEventListener('pagehide', closing);
    return () => { live = false; window.clearInterval(timer); window.removeEventListener('pagehide', closing); void mine.leave(); };
  }, [projectId, picked, refresh]); // eslint-disable-line react-hooks/exhaustive-deps

  const run = async (job: () => Promise<void>) => {
    if (busy) return;
    setBusy(true); setError('');
    try { await job(); } catch (e) {
      if (e instanceof CadError && e.code === 'write_right') holder.current?.lose();
      setError(text(e));
      if (e instanceof CadError && e.code) await refresh(picked).catch(() => undefined);
    } finally { setBusy(false); }
  };
  const working = busy || state.busy || state.phase === 'opening';
  const discard = async () => !(dirty || state.pending) || (await ask(t('cad.discard'), t('cad.discardOk'))) !== null;
  const openVersion = (n: number) => { goOn(false); touched.current = false; setDirty(false); setBasedOn(n); setTold(''); setWish({ version: String(n) }); };
  const close = () => { goOn(false); setBasedOn(0); setWish(null); setState({ phase: 'idle', busy: false, pending: false }); setParameters([]); setTyped({}); setDirty(false); setNote(''); setTold(''); setError(''); };

  // The turn has come: the newest version is opened, unless changed work stands in the editor (then the person decides, below).
  const before = useRef(right.state);
  useEffect(() => {
    const was = before.current;
    before.current = right.state;
    if (right.state !== 'none') setTold('');
    if (right.state === 'editing' && was !== 'editing' && !dirty && basedOn !== right.version) openVersion(right.version);
  }, [right.state, right.version]); // eslint-disable-line react-hooks/exhaustive-deps

  const pick = async (id: string) => { if (id !== picked && await discard()) { close(); setVersions([]); setRight(NO_RIGHT); setPicked(id); } };
  const edit = () => run(async () => { await holder.current?.take(); });
  const leave = () => run(async () => { if (await discard()) { await holder.current?.leave(); close(); await refresh(picked); } });
  const changed = useCallback((isDirty: boolean) => {
    setDirty(isDirty);
    if (!isDirty) return;
    touched.current = true;
    if (goingOn.current) { goOn(false); void holder.current?.take().catch((e) => setError(text(e))); }
  }, []);
  const load = async (version?: string) => {
    const got = await cadApi.open(projectId, picked, Number(version));
    return { title: got.title, version: String(got.number), text: got.text };
  };
  const store = async (design: string, base: string, words: string) => {
    const got = await cadApi.save(projectId, picked, holder.current!.key(), Number(base), design, words);
    holder.current?.saved();
    goOn(!got.right.editor);
    setBasedOn(got.number); touched.current = false; setNote('');
    setTold(got.right.editor ? t('cad.savedNext', { version: got.number, who: got.right.editor }) : t('cad.saved', { version: got.number }));
    return { version: String(got.number) };
  };
  const change = (name: string) => {
    const entered = typed[name];
    setTyped((all) => { const next = { ...all }; delete next[name]; return next; });
    if (entered === undefined || entered.trim() === '' || entered === String(parameters.find((p) => p.name === name)?.value ?? '')) return;
    void run(async () => { await editor.current!.change({ name, expression: entered.trim() }); });
  };
  const save = () => run(async () => { await editor.current!.save(note.trim()); await refresh(picked); });

  const keepAsModel = () => run(async () => {
    const title = await ask(t('cad.newTitle'), t('cad.keepModel'), `${model?.title ?? ''} (2)`.slice(-120));
    if (!title || !model) return;
    const design = await editor.current!.exportText();
    const made = await cadApi.create(projectId, title, design, `${t('cad.madeFrom', { title: model.title, version: basedOn })}`.slice(0, NOTE_MAX));
    await holder.current?.leave();
    close(); setVersions([]); setRight(NO_RIGHT);
    setList(await cadApi.list(projectId)); setPicked(made.id);
  });
  const keepAsFile = () => run(async () => { saveFile(`${model?.title ?? 'model'} v${basedOn} changed`, await editor.current!.exportText()); });
  const add = (title: string, file: File, words: string) => run(async () => {
    const made = await cadApi.create(projectId, title, await file.text(), words);
    setAdding(false); close(); setVersions([]); setRight(NO_RIGHT);
    setList(await cadApi.list(projectId)); setPicked(made.id);
  });
  const publish = (v: CadVersion) => run(async () => { if ((await ask(t('cad.publishAsk', { version: v.number }), t('cad.publish'))) !== null) { await cadApi.publish(projectId, picked, v.number); await refresh(picked); } });

  const when = (iso: string) => { try { return new Date(iso).toLocaleString(language || undefined); } catch { return iso; } };
  const status = (m: CadModel) => {
    if (right.state === 'editing') return { label: t('cad.youEdit'), color: 'success' as const };
    if (right.state === 'waiting') return { label: t('cad.youWait', { place: right.place, who: m.right.editor ?? '' }), color: 'warning' as const };
    return m.right.editor ? { label: t('cad.edits', { who: m.right.editor }), color: 'warning' as const } : { label: t('cad.free'), color: 'default' as const };
  };

  return <Box data-testid="project-cad" sx={{ display: 'flex', flexDirection: 'column', gap: 1, minWidth: 0 }}>
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
      {list.models.length > 0 && <Select size="small" value={picked} disabled={working} onChange={(e) => void pick(String(e.target.value))} inputProps={{ 'aria-label': t('cad.model') }} sx={{ minWidth: 200 }}>
        {list.models.map((m) => <MenuItem key={m.id} value={m.id} sx={{ fontSize: 13 }}>{m.title}</MenuItem>)}
      </Select>}
      {model && <Tooltip title={t('cad.statusTip', { waiting: model.right.waiting })}><Chip size="small" data-testid="cad-status" {...status(model)} /></Tooltip>}
      {model && capable && list.can_edit && (right.state === 'none' || right.state === 'lost') && <Button size="small" variant="contained" sx={btn} disabled={working} onClick={() => void edit()} data-testid="cad-edit">{t(right.state === 'lost' ? 'cad.askAgain' : 'cad.edit')}</Button>}
      {(right.state === 'editing' || right.state === 'waiting') && <Button size="small" variant="outlined" sx={btn} disabled={working} onClick={() => void leave()} data-testid="cad-leave">{t(right.state === 'editing' ? 'cad.giveBack' : 'cad.leaveQueue')}</Button>}
      {right.state === 'editing' && <>
        <TextField size="small" label={t('cad.note')} value={note} disabled={working} onChange={(e) => setNote(e.target.value)} slotProps={{ htmlInput: { maxLength: NOTE_MAX, 'data-testid': 'cad-note' } }} />
        <Button size="small" variant="contained" sx={btn} disabled={working || now !== 'save'} onClick={() => void save()} data-testid="cad-save">{t('cad.save')}</Button>
      </>}
      <Box sx={{ flex: 1 }} />
      {list.can_edit && <Button size="small" variant="outlined" sx={btn} disabled={working} onClick={() => setAdding(true)} data-testid="cad-add">{t('cad.add')}</Button>}
    </Box>
    {offline && !error && <Alert severity="error" sx={{ fontSize: 12.5 }}>{t('cad.offline', { why: offline })}</Alert>}
    {error && <Alert severity="error" onClose={() => setError('')} sx={{ fontSize: 12.5 }}>{error}</Alert>}
    {told && now !== 'rescue' && <Alert severity="success" onClose={() => setTold('')} sx={{ fontSize: 12.5 }} data-testid="cad-told">{told}</Alert>}
    {now === 'rescue' && <Alert severity="warning" data-testid="cad-rescue" sx={{ fontSize: 12.5 }}
      action={<Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.5 }}>
        <Button size="small" color="inherit" sx={btn} disabled={working} onClick={() => void keepAsModel()} data-testid="cad-keep-model">{t('cad.keepModel')}</Button>
        <Button size="small" color="inherit" sx={btn} disabled={working} onClick={() => void keepAsFile()} data-testid="cad-keep-file">{t('cad.keepFile')}</Button>
      </Box>}>
      {t(basedOn !== newest ? 'cad.stale' : right.state === 'waiting' ? 'cad.changedWaiting' : 'cad.changedNoRight', { version: newest })}
    </Alert>}
    {!model && <Typography sx={{ fontSize: 13, color: 'var(--text-3)' }}>{t('cad.none')}</Typography>}
    {basedOn > 0 && model && !capable && <Alert severity="info" sx={{ fontSize: 12.5 }}>{t('cad.computer')}</Alert>}
    {basedOn > 0 && model && capable && <Box sx={{ display: 'flex', height: 'min(74vh, 820px)', minHeight: 420, border: '1px solid var(--line-soft)', borderRadius: 1.5, overflow: 'hidden' }}>
      <Box sx={{ flex: 1, minWidth: 0 }}>
        <Suspense fallback={<CircularProgress size={18} />}>
          <SolidCraftEditor key={picked} ref={editor} open={wish} load={load} save={store} canEdit={list.can_edit} canSave={canSave} unsaved={Object.keys(typed).length > 0}
            onChanged={changed} onState={setState} onParameters={(next) => { setParameters(next.filter((one) => !/^d\d+$/.test(one.name))); setTyped({}); }} onError={setError} />
        </Suspense>
      </Box>
      {parameters.length > 0 && <Box data-testid="cad-parameters" sx={{ width: 230, overflowY: 'auto', p: 1, borderLeft: '1px solid var(--line-soft)', display: 'flex', flexDirection: 'column', gap: 1 }}>
        {parameters.map((p) => <Box key={p.name} sx={{ display: 'flex', alignItems: 'center', gap: 1, flexShrink: 0 }}>
          <Box title={p.name} sx={{ flex: 1, minWidth: 0, fontSize: 13, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{p.name}</Box>
          <TextField size="small" sx={{ width: 100, flexShrink: 0 }} value={typed[p.name] ?? String(p.value ?? '')} error={!!p.error} disabled={working || !!p.read_only || (right.state !== 'editing' && !stays)}
          onChange={(e) => setTyped((all) => ({ ...all, [p.name]: e.target.value }))} onBlur={() => change(p.name)}
          onKeyDown={(e) => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur(); }} slotProps={{ htmlInput: { 'data-testid': `cad-parameter-${p.name}`, 'aria-label': p.name } }} />
        </Box>)}
      </Box>}
    </Box>}
    {model && <Box sx={{ overflowX: 'auto', minWidth: 0 }}><Table size="small" data-testid="cad-versions">
      <TableHead><TableRow><TableCell>{t('cad.version')}</TableCell><TableCell>{t('cad.date')}</TableCell><TableCell>{t('cad.author')}</TableCell><TableCell>{t('cad.note')}</TableCell><TableCell>{t('cad.basedOn')}</TableCell><TableCell /></TableRow></TableHead>
      <TableBody>{versions.map((v) => <TableRow key={v.number} hover selected={v.number === basedOn}>
        <TableCell sx={cell}>{v.number} <Chip size="small" color={v.state === 'published' ? 'success' : 'default'} label={t(`cad.${v.state}`)} sx={{ ml: 0.5, height: 20 }} /></TableCell>
        <TableCell sx={cell}>{when(v.at)}</TableCell><TableCell sx={cell}>{v.author}</TableCell>
        <TableCell sx={{ ...cell, overflowWrap: 'anywhere' }}>{v.note}</TableCell><TableCell sx={cell}>{v.based_on ?? ''}</TableCell>
        <TableCell sx={{ whiteSpace: 'nowrap' }}>
          {list.can_edit && right.state !== 'editing' && <Button size="small" sx={btn} disabled={working} onClick={() => void discard().then((yes) => { if (yes) openVersion(v.number); })} data-testid={`cad-open-${v.number}`}>{t('cad.open')}</Button>}
          {list.can_publish && v.state === 'draft' && <Button size="small" sx={btn} disabled={working} onClick={() => void publish(v)} data-testid={`cad-publish-${v.number}`}>{t('cad.publish')}</Button>}
        </TableCell>
      </TableRow>)}</TableBody>
    </Table></Box>}
    <AskDialog question={question} onDone={() => setQuestion(null)} />
    <NewModelDialog open={adding} busy={busy} onClose={() => setAdding(false)} onSubmit={(a, b, c) => void add(a, b, c)} />
  </Box>;
};

export default ProjectCadModels;
