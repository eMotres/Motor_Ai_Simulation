// Project > Model editor: a stored view for project readers and the embedded SolidCraft editor for the current edit turn.
//
// Who may edit sees the design in SolidCraft at once, without a web view before it or under it (owner 2026-12-29); who may only look and a
// phone get the web view.  An assembly opens whole in SolidCraft; Edit opens its own design.  The first own-document change asks for the write right.
// one window at a time, the others wait in order.  A save is a new draft and gives the right back; the design stays open. A design that can no longer become the next version stays exportable for rescue.
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Alert, Box, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, IconButton, Menu, MenuItem, Select, Table, TableBody, TableCell,
  TableHead, TableRow, TextField, Tooltip, Typography,
} from '@mui/material';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import { holdUnsaved } from '../../lib/unsavedPage';
import { assemblyPartLabel, chooseCadView, copyOfferState, designToShow, editBlock, editVersionToOpen, nextEditVersion, latestVersionAction, openWithoutCopy, openingCadModel, failedCadFallback, guardedCadStore, hasTypedCadChanges, isCadAccessRevoked, linkedCadModel, prepareCadNavigation, shownParameters, versionMark } from './cadViewState';
import { readView, writeView } from '../../lib/viewMemory';
import { isFramed } from '../../lib/framed';
import { CadError, NO_RIGHT, WriteRight, cadApi, outcome, type CadModel, type CadModelList, type CadVersion, type MyRight } from '../../modules/development/projectCad';
import { addressOf } from '../../modules/cadEditor/editorLifecycle';
import { desktopAddress, desktopTarget, desktopTip, offersDesktop } from '../../modules/cadEditor/desktopLink';
import type { EditorState, OpenWish, SolidCraftEditorHandle } from '../../modules/cadEditor/SolidCraftEditor';
import { resetPersistentEditor, usePersistentEditorSlot } from '../../modules/cadEditor/persistentEditorHost';
import EditorLoadingNote from '../../modules/cadEditor/EditorLoadingNote';
import { packedCache, preparePacked } from '../../modules/cadEditor/packedCache';
import { PACKED_PREPARING, needsPackedCopy, newestOlderPacked, prefetchPackedTargets, prefetchAllowed, relatedProjectIds } from '../../modules/cadEditor/packedOpening';
import { developmentApi } from '../../modules/development/api';
import { machiningText } from '../../modules/development/machiningText';
import { aggregateMachiningVerdicts } from '../../modules/development/machiningLogic';
import { startMachiningVerdictPoll, type MachiningVerdict } from '../../modules/development/machiningVerdictPoll';
import type { ModelParameter } from '../../modules/cadEditor/parameterLogic';
import ProjectCadAssembly from './ProjectCadAssembly';
import AddIcon from '@mui/icons-material/Add';
import MoreVertIcon from '@mui/icons-material/MoreVert';
import { assemblyApi } from '../../modules/development/projectCadAssembly';
import type { CadAssemblySave, CadAssemblySceneNode } from '../../modules/development/projectCadAssembly';
import HelpTip from '../common/HelpTip';
import LockIcon from '@mui/icons-material/Lock';
import { startStatusLoop } from '../../lib/statusLoop';
import { changedProfileNames, filledProfileBaseline, lockedParameterNames, profileExpiryMs, profileUnlockActive, profileUnlockExpiry, profileRestoreChanges, type CadProfile } from '../../modules/cadEditor/profileLock';

/** as in the editor part: a computer with a graphics card in the browser (asked here so that the part itself loads only when a design is opened) */
const editorSupported = () => !/Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent) && !window.matchMedia('(pointer: coarse)').matches;
const NOTE_MAX = 200;
const btn = { textTransform: 'none', fontSize: 12.5, whiteSpace: 'nowrap', flexShrink: 0 } as const;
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
        <input hidden type="file" accept=".json,.sc,application/json" data-testid="cad-file" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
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

const ProjectCadModelsInner: React.FC<{ projectId: string; first: CadModelList; language?: string; initialModelId?: string; initialVersion?: number | null;
  onMachiningOpen?: () => void;
  navigation?: React.ReactNode;
  staffNavigation?: boolean;
  navigationChild?: boolean;
  navigationBusy?: boolean;
  prefetchRoot?: { projectId: string; modelId: string; version: number };
  onNavigationSource?: (model: CadModel | null, parts: Awaited<ReturnType<typeof assemblyApi.get>>['parts']) => void;
  leaveRef?: React.MutableRefObject<(() => Promise<boolean>) | null>;
  /** the box of the editor on the page, shared by every loop that asks for it */ place: React.MutableRefObject<HTMLDivElement | null>;
  pinnedByAssembly?: number | null;
  /** the row of the page that takes the controls; without it they are a row of their own */ row?: HTMLElement | null }> = ({ projectId, first, language, initialModelId, initialVersion = null, navigation, staffNavigation = false, navigationChild = false, navigationBusy = false, prefetchRoot, onNavigationSource, place, leaveRef, pinnedByAssembly, row = null, onMachiningOpen }) => {
  const { t } = useTranslation('model3d');
  const pickKey = `project.cad.pick.${projectId}`;
  const [capable] = useState(editorSupported);
  const [list, setList] = useState(first);
  const [machining, setMachining] = useState<{ verdict?: string; issues?: number } | null>(null);
  const [picked, setPicked] = useState(() => { const kept = initialModelId ?? readView(pickKey, (raw) => (typeof raw === 'string' ? raw : null)); return first.models.some((m) => m.id === kept) ? kept! : first.models[0]?.id ?? ''; });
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
  const editor = useRef<SolidCraftEditorHandle | null>(null);
  const [editorMounted, setEditorMounted] = useState(false);
  const editorRef = useCallback((instance: SolidCraftEditorHandle | null) => { editor.current = instance; setEditorMounted(!!instance); }, []);
  const holder = useRef<WriteRight | null>(null);
  const rightOwner = useRef<{ key: string; mine: WriteRight } | null>(null);
  const rightRelease = useRef<{ key: string; done: Promise<void> } | null>(null);
  const confirmedSelection = useRef(false);
  const touched = useRef(false);                     // changed since the last sign of life
  const [wish, setWish] = useState<OpenWish>(null);
  const [state, setState] = useState<EditorState>({ phase: 'idle', busy: false, pending: false });
  const [parameters, setParameters] = useState<ModelParameter[]>([]);   // without the dimensions the editor numbers itself (d1, d2 ...)
  const [typed, setTyped] = useState<Record<string, string>>({});
  const profileBaseline = useRef<Record<string, number | null> | null>(null);
  const profileCurrent = useRef<Record<string, number | null>>({});
  const profileCurrentReady = useRef(false);
  const profileExpressions = useRef<Record<string, unknown>>({});
  const [profileLiveChanges, setProfileLiveChanges] = useState<string[]>([]);
  const [profileEntry, setProfileEntry] = useState<{ key: string; value: CadProfile } | null>(null);
  const [unlockUntil, setUnlockUntil] = useState<{ key: string; at: number } | null>(null);
  const [unlockClock, setUnlockClock] = useState(Date.now());
  const [assemblyDirty, setAssemblyDirty] = useState(false);
  const assemblyDirtyRef = useRef(false);
  const assemblyVersionRef = useRef<number | null>(null);
  const [assemblyEpoch, setAssemblyEpoch] = useState(0);
  const [assemblyBusy, setAssemblyBusy] = useState(false);
  const [view, setView] = useState<{ version: number; view_sha256?: string; state: 'waiting' | 'building' | 'lost' | 'failed' | 'done'; message: string } | null>(null);
  const readyView = useRef<{ model: string; version: number } | null>(null);
  readyView.current = view?.state === 'done' ? { model: picked, version: view.version } : null;
  const fallback = useRef({ key: '', cursor: 1, retryAt: 0 });
  const [newestBuild, setNewestBuild] = useState<{ version: number; state: 'waiting' | 'building' | 'lost' | 'failed' | 'done'; message: string } | null>(null);
  const keepView = (next: NonNullable<typeof view>) => setView((old) => old?.state === 'done' && old.version !== next.version ? old : old?.version === next.version && old.state === next.state && old.message === next.message && old.view_sha256 === next.view_sha256 ? old : next);
  const keepBuild = (next: NonNullable<typeof newestBuild>) => setNewestBuild((old) => old?.version === next.version && old.state === next.state && old.message === next.message ? old : next);
  const [menuAnchor, setMenuAnchor] = useState<HTMLElement | null>(null);
  const [wholeOf, setWholeOf] = useState(() => navigationChild ? `own:${projectId}\u0000${initialModelId ?? ''}` : '');        // child opens its own newest parametric design
  const [hands, setHands] = useState(true);
  const [pins, setPins] = useState<{ key: string; count: number | null } | null>(null);
  const wholeRef = useRef(false);
  const wholeMode = useRef({ key: '', whole: false });
  const originRef = useRef<'own' | 'whole' | 'unknown'>('unknown');
  const [editIntent, setEditIntent] = useState<{ key: string; version: number; loaded: boolean } | null>(null);
  const takingEdit = useRef(false);
  const [origin, setOrigin] = useState<'own' | 'whole' | 'unknown'>('unknown');
  const [preparing, setPreparing] = useState(false);
  const [preparingOpen, setPreparingOpen] = useState<{ key: string; target: number; shown: number | null; started: number } | null>(null);
  const [withoutCopy, setWithoutCopy] = useState('');   // the version whose stored design is opened because it has no quick copy
  const [preparingSeconds, setPreparingSeconds] = useState(0);
  const allowLargeSource = useRef('');
  const olderShown = useRef(false);                  // an older version stands there while the newest one is being prepared: only to look at
  const [wholeBuildState, setWholeBuildState] = useState<'building' | 'failed' | null>(null);
  const [copyOffer, setCopyOffer] = useState<{ key: string; state: 'preparing' | 'ready'; fallback: boolean } | null>(null);
  const allowOwnFallback = useRef('');
  const [pinnedVersion, setPinnedVersion] = useState<number | null>(initialVersion);
  const [assemblyParts, setAssemblyParts] = useState<Awaited<ReturnType<typeof assemblyApi.get>>['parts']>([]);
  const pinnedRef = useRef<number | null>(initialVersion);
  const selectionSeq = useRef(0);
  useEffect(() => () => { selectionSeq.current += 1; }, []);
  const selectionKey = `${projectId}\u0000${picked}`;
  const selectionEpoch = selectionSeq.current;
  const activeSelection = useRef(selectionKey);
  activeSelection.current = selectionKey;
  const refreshSeq = useRef(0);
  const versionsOwner = useRef('');
  const versionsRef = useRef(versions);
  versionsRef.current = versionsOwner.current === picked ? versions : [];

  const model = useMemo(() => list.models.find((m) => m.id === picked) ?? null, [list, picked]);
  useEffect(() => { onNavigationSource?.(model, assemblyParts); }, [model, assemblyParts, onNavigationSource]);
  const newest = Math.max(model?.version ?? 0, right.version);
  const currentVersions = useRef({ basedOn, newest });
  currentVersions.current = { basedOn, newest };
  const typedUnsaved = hasTypedCadChanges(typed, parameters);
  const typedUnsavedRef = useRef(typedUnsaved);
  typedUnsavedRef.current = typedUnsaved;
  const ownSourceUnsaved = dirty || state.pending || typedUnsaved;
  const localUnsaved = ownSourceUnsaved || assemblyDirty;
  const displayedVersion = basedOn || pinnedVersion || view?.version || model?.version || 0;
  useEffect(() => {
    setMachining(null);
    if (!picked || !displayedVersion) return;
    return startMachiningVerdictPoll(displayedVersion,
      () => developmentApi.machiningVerdict(projectId, picked, displayedVersion) as Promise<MachiningVerdict>,
      (value) => {
        if (value.state !== 'ready' || !value.parts?.length) return;
        setMachining(aggregateMachiningVerdicts(value.parts));
      },
      () => !document.hidden,
      (listener) => { document.addEventListener('visibilitychange', listener); return () => document.removeEventListener('visibilitychange', listener); });
  }, [projectId, picked, displayedVersion]);
  const profileKey = `${projectId}:${picked}:${displayedVersion}`;
  const profile = list.can_edit && capable && profileEntry?.key === profileKey ? profileEntry.value : null;
  const canSave = right.state === 'editing' && basedOn === newest && !!profile;
  // A click in the editor is only a possible change (state.pending) until the next look at the revision: it guards leaving and may be saved, it is no warning.
  const now = outcome({ right: right.state, basedOn, newest, dirty: dirty || typedUnsaved || (state.pending && canSave) });
  const profileKeys = useMemo(() => new Set(profile?.locked_keys ?? model?.profile?.locked_keys ?? []), [profile, model]);
  const lockedNames = useMemo(() => new Set(lockedParameterNames(parameters, profileKeys)), [parameters, profileKeys]);
  // What the model works out itself is no input field either (owner 2026-12-29).  A free wire may move it, so it is not in the lock's own list.
  const derivedNames = useMemo(() => new Set(lockedParameterNames(parameters, new Set(profile?.derived_keys ?? []))), [parameters, profile]);
  const closedNames = useMemo(() => new Set([...lockedNames, ...derivedNames]), [lockedNames, derivedNames]);
  const [lockedOpen, setLockedOpen] = useState(() => readView('project.cad.locked', (raw) => raw === true) === true);
  const listedProfileMark = versionsRef.current.find((version) => version.number === displayedVersion)?.profile_differs;
  const profileChanged = profile?.differs ?? listedProfileMark ?? (displayedVersion === model?.version && !!model?.profile_differs);
  // The model-list poll is authoritative once it supplies the field.
  // Local state only bridges a response while that field is absent.
  const polledUnlockExpiry = model?.profile?.unlock_expires_at;
  const unlockExpiry = profileUnlockExpiry(polledUnlockExpiry, profile?.unlock_expires_at,
    unlockUntil?.key === profileKey ? unlockUntil.at : 0);
  const unlockActive = profileUnlockActive(unlockExpiry, unlockClock, list.can_edit && capable);
  useEffect(() => {
    if (!picked || displayedVersion <= 0 || !list.can_edit || !capable) return undefined;
    let live = true;
    void cadApi.profile(picked, displayedVersion).then((value) => {
      if (live) {
        setProfileEntry({ key: profileKey, value });
        if (value.unlock_expires_at !== undefined) setUnlockUntil(null);
        if (value.model_values) {
          profileBaseline.current = value.model_values;
          profileExpressions.current = value.model_expressions ?? {};
          if (profileCurrentReady.current && originRef.current === 'own') {
            profileBaseline.current = filledProfileBaseline(value.model_values, profileCurrent.current);
            setProfileLiveChanges(changedProfileNames(profileBaseline.current, profileCurrent.current, new Set(value.locked_keys)));
          }
        }
      }
    }).catch((failure) => { if (live) setError(t('cad.profileStatusFailed', { status: failure instanceof CadError ? `HTTP ${failure.status}` : t('cad.profileNetwork') })); });
    return () => { live = false; };
  }, [picked, displayedVersion, profileKey, list.can_edit, capable, t]);
  useEffect(() => {
    if (profileBaseline.current && profileCurrentReady.current) setProfileLiveChanges(changedProfileNames(profileBaseline.current, profileCurrent.current, profileKeys));
  }, [profileKeys]);
  useEffect(() => {
    if (!unlockUntil && !profile?.unlock_expires_at && !polledUnlockExpiry) return undefined;
    const timer = window.setInterval(() => setUnlockClock(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [unlockUntil, profile?.unlock_expires_at, polledUnlockExpiry]);

  const assemblyKey = `${projectId}\u0000${picked}\u0000${pinnedVersion ?? (basedOn || newest)}`;
  const pinsKnown = pins?.key === assemblyKey;
  const pinned = pinsKnown ? pins.count : null;
  const mayDesign = capable && list.can_edit;
  if (wholeMode.current.key !== selectionKey) wholeMode.current = { key: selectionKey, whole: false };
  if (pinsKnown) wholeMode.current.whole = !!pinned;
  const whole = mayDesign && wholeOf !== `own:${projectId}\u0000${picked}` && (pinsKnown ? !!pinned : wholeMode.current.whole);
  wholeRef.current = whole;
  const offerWhole = whole && origin === 'own';
  const offerNeeded = (basedOn > 0 || view?.version) && (newest > (basedOn || view?.version || 0) || offerWhole);
  const offerKey = `${projectId}\u0000${picked}\u0000${newest}\u0000${!mayDesign ? 'view' : whole ? 'whole' : 'packed'}`;
  useEffect(() => {
    if (!offerNeeded) return undefined;
    let live = true;
    let checking = false;
    const started = Date.now();
    setCopyOffer({ key: offerKey, state: 'preparing', fallback: false });
    const check = async () => {
      if (checking || document.hidden) return;
      checking = true;
      try {
        if (!mayDesign) {
          const files = await cadApi.files(projectId, picked, newest);
          if (copyOfferState({ ready: files.state === 'done' || files.state === 'failed', code: '', shown: view?.version ?? null, seconds: (Date.now() - started) / 1000 }) === 'preparing') return;
        } else if (whole) await cadApi.whole(projectId, picked, newest);
        else await cadApi.packed(projectId, picked, newest);
        if (live) setCopyOffer((old) => old?.key === offerKey && old.state === 'ready' && !old.fallback ? old : { key: offerKey, state: 'ready', fallback: false });
      } catch (e) {
        if (live && e instanceof CadError && e.status === 404) {
          const ready = copyOfferState({ ready: false, code: e.code, shown: basedOn, seconds: (Date.now() - started) / 1000 }) === 'ready';
          setCopyOffer((old) => old?.key === offerKey && old.state === (ready ? 'ready' : 'preparing') && old.fallback === ready ? old : { key: offerKey, state: ready ? 'ready' : 'preparing', fallback: ready });
        }
      } finally { checking = false; }
    };
    void check();
    const stop = startStatusLoop(() => void check(), place);
    return () => { live = false; stop(); };
  }, [offerNeeded, offerKey, mayDesign, whole, projectId, picked, newest, basedOn, view?.version]);
  const web = !mayDesign;
  const assemblyVersion = assemblyDirty && assemblyVersionRef.current !== null ? assemblyVersionRef.current : displayedVersion;
  const assemblyChanged = useCallback((changed: boolean) => {
    if (changed && assemblyVersionRef.current === null) assemblyVersionRef.current = displayedVersion;
    if (!changed) assemblyVersionRef.current = null;
    assemblyDirtyRef.current = changed;
    setAssemblyDirty(changed);
  }, [displayedVersion]);

  useEffect(() => {
    if (!assemblyDirty || editorMounted) return undefined;
    return holdUnsaved(t('cad.discard'));
  }, [assemblyDirty, editorMounted, t]);

  const refresh = useCallback(async (id: string) => {
    const seq = ++refreshSeq.current;
    const key = `${projectId}\u0000${id}`;
    const next = await cadApi.list(projectId);
    if (seq !== refreshSeq.current || activeSelection.current !== key) return;
    setList((old) => JSON.stringify(old) === JSON.stringify(next) ? old : next);
    setUnlockClock(Date.now());
    if (next.models.some((m) => m.id === id)) {
      const nextVersions = await cadApi.versions(projectId, id);
      if (seq === refreshSeq.current && activeSelection.current === key) { versionsOwner.current = id; versionsRef.current = nextVersions; setVersions((old) => JSON.stringify(old) === JSON.stringify(nextVersions) ? old : nextVersions); }
    } else {
      await packedCache.reset(); await resetPersistentEditor();
      if (seq === refreshSeq.current && activeSelection.current === key) { setList({ models: [], can_edit: false, can_publish: false }); setVersions([]); setView(null); }
    }
  }, [projectId]);

  useEffect(() => {
    if (!picked) return undefined;
    writeView(pickKey, picked);
    let live = true;
    let probing = false;
    const look = () => {
      if (document.hidden || probing) return;
      probing = true;
      void refresh(picked).then(() => { if (live) setOffline(''); }).catch((e) => {
        if (!live) return;
        if (isCadAccessRevoked(e)) { void packedCache.reset(); void resetPersistentEditor(); setList((current) => ({ ...current, models: [], can_edit: false, can_publish: false })); setVersions([]); setView(null); setNewestBuild(null); setOffline(''); }
        else setOffline(text(e));
      }).finally(() => { probing = false; });
    };
    look();
    const stop = startStatusLoop(look, place);
    const mine = new WriteRight(projectId, picked, (n) => { if (live) setRight((old) => JSON.stringify(old) === JSON.stringify(n) ? old : n); }, () => { const was = touched.current; touched.current = false; return was; });
    holder.current = mine;
    rightOwner.current = { key: `${projectId}\u0000${picked}`, mine };
    const closing = () => void mine.leave();           // a reload would otherwise wait behind its own old window for 90 s
    window.addEventListener('pagehide', closing);
    return () => { live = false; refreshSeq.current += 1; stop(); window.removeEventListener('pagehide', closing); if (holder.current === mine) holder.current = null; if (rightOwner.current?.mine === mine) rightOwner.current = null; rightRelease.current = { key: `${projectId}\u0000${picked}`, done: mine.leave() }; };
  }, [projectId, picked, refresh]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!model || !picked) { setView(null); return undefined; }
    let live = true;
    let probing = false;
    const probe = async () => {
      if (probing) return;
      probing = true;
      try {
        const rows = [...versionsRef.current, { number: model.version } as CadVersion].sort((a, b) => b.number - a.number)
          .filter((row, index, all) => index === 0 || row.number !== all[index - 1].number);
        const candidates = rows.length ? rows : [{ number: model.version } as CadVersion];
        if (pinnedVersion !== null) {
          const selected = candidates.find((row) => row.number === pinnedVersion) ?? ({ number: pinnedVersion } as CadVersion);
          const files = await cadApi.files(projectId, picked, selected.number);
          if (!live) return;
          keepBuild({ version: selected.number, state: files.state, message: files.message });
          if (files.state === 'done' && basedOn === 0) keepView({ version: selected.number, ...files });
          return;
        }
        const newestRow = candidates[0];
        const fallbackKey = `${projectId}\u0000${picked}\u0000${newestRow.number}`;
        if (fallback.current.key !== fallbackKey) fallback.current = { key: fallbackKey, cursor: 1, retryAt: 0 };
        const newest = await cadApi.files(projectId, picked, newestRow.number);
        if (!live) return;
        const checked = [{ version: newestRow.number, files: newest }];
        const selection = chooseCadView(checked);
        if (selection.newest) keepBuild({ version: selection.newest.version, state: selection.newest.files.state, message: selection.newest.files.message });
        if (selection.ready) { if (basedOn === 0) keepView({ version: selection.ready.version, ...selection.ready.files }); return; }
        if (readyView.current?.model === picked && readyView.current.version < newestRow.number) return;
        if (fallback.current.cursor >= candidates.length && Date.now() >= fallback.current.retryAt) fallback.current.cursor = 1;
        if (fallback.current.cursor >= candidates.length) return;
        const end = Math.min(fallback.current.cursor + 8, candidates.length);
        for (const row of candidates.slice(fallback.current.cursor, end)) {
          const files = await cadApi.files(projectId, picked, row.number);
          if (!live) return;
          checked.push({ version: row.number, files });
          if (files.state === 'done') break;
        }
        const ready = chooseCadView(checked).ready;
        if (ready) { if (basedOn === 0) keepView({ version: ready.version, ...ready.files }); return; }
        fallback.current.cursor = end;
        if (end === candidates.length) fallback.current.retryAt = Date.now() + 60_000;
      } catch (e) {
        if (live && isCadAccessRevoked(e)) { setView(null); setNewestBuild(null); setVersions([]); setList((current) => ({ ...current, models: [], can_edit: false, can_publish: false })); setOffline(''); }
        else if (live) setOffline(text(e));
      } finally { probing = false; }
    };
    void probe();
    const stop = startStatusLoop(() => void probe(), place);
    return () => { live = false; stop(); };
  }, [projectId, picked, model?.version, pinnedVersion, basedOn]);

  const partsVersion = pinnedVersion ?? (basedOn || newest);
  useEffect(() => {
    if (!mayDesign || !picked || partsVersion <= 0) return undefined;
    let live = true;
    let checking = false;
    const probe = () => {
      if (checking) return;
      checking = true;
      void assemblyApi.get(projectId, picked, partsVersion).then((a) => a.restricted ? 1 : a.parts.length)
        .then((count) => { if (live) setPins((old) => old?.key === `${projectId}\u0000${picked}\u0000${partsVersion}` && old.count === count ? old : { key: `${projectId}\u0000${picked}\u0000${partsVersion}`, count }); })
        .catch(() => { if (live) setPins((old) => old?.key === `${projectId}\u0000${picked}\u0000${partsVersion}` && old.count === null ? old : { key: `${projectId}\u0000${picked}\u0000${partsVersion}`, count: null }); }).finally(() => { checking = false; });
    };
    probe();
    const stop = startStatusLoop(probe, place);
    return () => { live = false; stop(); };
  }, [mayDesign, projectId, picked, partsVersion]);

  // Keep the breadcrumb sourced from the same access-filtered assembly call as
  // the scene.  A failed or restricted call deliberately yields no names.
  useEffect(() => {
    setAssemblyParts([]);
    if (!staffNavigation || !picked || partsVersion <= 0) return undefined;
    let live = true;
    let checking = false;
    const probe = () => {
      if (checking) return;
      checking = true;
      void assemblyApi.get(projectId, picked, partsVersion).then((assembly) => {
        if (live) setAssemblyParts((old) => JSON.stringify(old) === JSON.stringify(assembly.parts) ? old : assembly.parts);
      }).catch(() => { if (live) setAssemblyParts((old) => old.length ? [] : old); }).finally(() => { checking = false; });
    };
    probe();
    const stop = startStatusLoop(probe, place);
    return () => { live = false; stop(); };
  }, [staffNavigation, projectId, picked, partsVersion]);

  // Copy preparation is observed below for the explicit Open button.  A status
  // change never sends another wish to the editor that is already on screen.

  const run = async (job: () => Promise<void>) => {
    if (busy) return;
    setBusy(true); setError('');
    try { await job(); } catch (e) {
      if (e instanceof CadError && (e.code === 'write_right' || e.code === 'another_window')) holder.current?.lose(e.code === 'another_window' ? 'another_window' : 'expired');
      setError(e instanceof CadError && e.code === 'profile_locked' && e.changes
        ? t('cad.profileRefused', { changes: e.changes.map((change) => `${change.name} (${change.old == null ? t('cad.profileMissing') : String(change.old)} \u2192 ${change.new == null ? t('cad.profileMissing') : String(change.new)})`).join(', ') })
        : text(e));
      if (e instanceof CadError && e.code) await refresh(picked).catch(() => undefined);
    } finally { setBusy(false); }
  };
  const working = busy || assemblyBusy || state.busy || state.phase === 'opening';
  const resetAssemblyDraft = () => { assemblyDirtyRef.current = false; assemblyVersionRef.current = null; setAssemblyDirty(false); setAssemblyEpoch((n) => n + 1); };
  const discard = async (after?: (own: boolean) => void) => {
    const verified = editor.current ? await editor.current.verifyChanges() : dirty;
    const own = verified || typedUnsavedRef.current;
    if (!own && !assemblyDirtyRef.current) { after?.(false); return true; }
    const agreed = (await ask(t('cad.discard'), t('cad.discardOk'))) !== null;
    if (agreed && assemblyDirtyRef.current) resetAssemblyDraft();
    if (agreed) after?.(own);
    return agreed;
  };
  if (leaveRef) leaveRef.current = async () => {
    if (working || !(await discard())) return false;
    await holder.current?.leave();
    return true;
  };
  useEffect(() => () => { if (leaveRef) leaveRef.current = null; }, [leaveRef]);
  /** One press of an administrator (the button exists for nobody else): the server grants this person this version for a short time. */
  const unlockProfile = () => void run(async () => {
    const result = await cadApi.unlockProfile(picked, profile?.unlock_name ?? profile?.die ?? '', 'Unlocked with one press').catch((failure) => {
      throw new Error(t('cad.profileUnlockFailed', { status: failure instanceof CadError ? `HTTP ${failure.status}` : t('cad.profileNetwork') }));
    });
    setUnlockUntil({ key: profileKey, at: result.expires_at ? profileExpiryMs(result.expires_at) : Date.now() + (result.expires_in ?? 900) * 1000 });
    setUnlockClock(Date.now());
  });
  const openVersion = (n: number) => { touched.current = false; profileBaseline.current = null; profileCurrent.current = {}; profileCurrentReady.current = false; profileExpressions.current = {}; setProfileLiveChanges([]); setDirty(false); setTyped({}); setBasedOn(n); setWish({ version: String(n) }); };
  /** The stored design itself, without its quick copy: slower to open, but it opens.  Nobody is asked. */
  const openStored = (key: string, n: number) => { allowLargeSource.current = `${key}:${n}`; setWithoutCopy(allowLargeSource.current); setPreparingOpen(null); openVersion(n); };
  const close = (keepMessage = false) => { setEditIntent(null); profileBaseline.current = null; profileCurrent.current = {}; profileCurrentReady.current = false; profileExpressions.current = {}; setProfileLiveChanges([]); setBasedOn(0); setWish(null); setState({ phase: 'idle', busy: false, pending: false }); setParameters([]); setTyped({}); setDirty(false); setNote(''); if (!keepMessage) setTold(''); setError(''); };
  useEffect(() => {
    if (!editIntent || editIntent.key !== selectionKey) return;
    const advance = nextEditVersion(editIntent.version, newest, takingEdit.current);
    if (advance !== null) {
      setEditIntent({ ...editIntent, version: advance, loaded: false });
      allowLargeSource.current = `${selectionKey}:${advance}`;
      openVersion(advance);
      return;
    }
    if (!editIntent.loaded || basedOn !== editIntent.version || origin !== 'own' || state.phase !== 'ready' || state.busy || takingEdit.current) return;
    const mine = holder.current;
    if (!mine) return;
    takingEdit.current = true;
    void mine.take().then(async (turn) => {
      if (activeSelection.current !== selectionKey) return;
      if (turn.version > editIntent.version) {
        await mine.leave();
        setEditIntent({ key: selectionKey, version: turn.version, loaded: false });
        allowLargeSource.current = `${selectionKey}:${turn.version}`;
        openVersion(turn.version);
      } else setEditIntent(null);
    }).catch((e) => { if (activeSelection.current === selectionKey) { setEditIntent(null); setError(text(e)); } })
      .finally(() => { takingEdit.current = false; });
  }, [editIntent, newest, basedOn, origin, state.phase, state.busy, selectionKey]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { if (right.state !== 'none') setTold(''); }, [right.state]);
  // First selection opens once.  Later status changes only update the Open
  // offer; history, latest, and Edit are explicit version changes.
  const waitingForPacked = preparingOpen?.key === selectionKey && preparingOpen.target === (pinnedVersion ?? newest) ? preparingOpen : null;
  olderShown.current = !!waitingForPacked && waitingForPacked.shown !== null;
  const blocked = editBlock({ waiting: waitingForPacked?.shown === null, shown: displayedVersion, newest });
  const show = waitingForPacked && (waitingForPacked.shown === null || basedOn === waitingForPacked.shown)
    ? null : designToShow({ mayDesign: mayDesign && pinsKnown, whole, right: right.state, rightVersion: right.version, pinnedVersion, newest, basedOn, unsaved: localUnsaved });
  useEffect(() => {
    if (show === null || !model) return;
    let active = true;
    void (async () => {
      if (await editor.current?.verifyChanges()) return;
      if (!active || activeSelection.current !== selectionKey || typedUnsavedRef.current || assemblyDirtyRef.current) return;
      if (show === 0) close(true); else openVersion(show);
    })().catch(() => undefined);
    return () => { active = false; };
  }, [show, picked]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!waitingForPacked) { setPreparingSeconds(0); return undefined; }
    const tick = () => setPreparingSeconds(Math.floor((Date.now() - waitingForPacked.started) / 1000));
    tick(); const timer = window.setInterval(tick, 1000);
    return () => window.clearInterval(timer);
  }, [waitingForPacked?.key, waitingForPacked?.target, waitingForPacked?.started]);

  useEffect(() => {
    if (!waitingForPacked) return undefined;
    const { key, target, shown, started } = waitingForPacked;
    let live = true, checking = false;
    const check = async () => {
      if (checking || shown !== null || document.hidden) return;
      checking = true;
      try {
        if (whole) await cadApi.whole(projectId, picked, target);
        else await cadApi.packed(projectId, picked, target);
        if (live && activeSelection.current === key && shown === null) openStored(key, target);
      } catch (e) {
        if (e instanceof CadError && (e.status === 401 || e.status === 403)) { await packedCache.reset(); await resetPersistentEditor(); if (live) { setPreparingOpen(null); setList((current) => ({ ...current, models: [], can_edit: false, can_publish: false })); } }
        else if (e instanceof CadError && e.status === 404) {
          if (live && activeSelection.current === key && shown === null && openWithoutCopy({ code: e.code, shown, seconds: (Date.now() - started) / 1000 })) openStored(key, target);
        } else if (live) setError(text(e));
      } finally { checking = false; }
    };
    void check(); const stop = startStatusLoop(() => void check(), place);
    return () => { live = false; stop(); };
  }, [waitingForPacked?.key, waitingForPacked?.target, waitingForPacked?.shown, waitingForPacked?.started, basedOn, whole, projectId, picked]);

  useEffect(() => {
    if (!prefetchRoot || !prefetchAllowed() || state.phase !== 'ready' || working || localUnsaved || right.state === 'editing' || right.state === 'waiting') return undefined;
    let live = true;
    const begin = () => {
      void (async () => {
        const tree = await assemblyApi.get(prefetchRoot.projectId, prefetchRoot.modelId, prefetchRoot.version).catch(() => null);
        if (!live) return;
        const nodes: CadAssemblySceneNode[] = [];
        const visit = (node: CadAssemblySceneNode) => { if (!node.restricted) { nodes.push(node); node.children.forEach(visit); } };
        if (tree && !tree.restricted) visit(tree.scene);
        const hierarchy = relatedProjectIds(await developmentApi.list(), prefetchRoot.projectId);
        const projects = new Set([...hierarchy, ...nodes.map((node) => node.project_id)]);
        const candidates = new Map<string, { projectId: string; modelId: string; version: number }>();
        for (const project of projects) {
          if (!live || !prefetchAllowed()) return;
          const access = await cadApi.list(project);
          if (!access.can_edit) continue;
          for (const item of access.models) candidates.set(`${project}:${item.id}:${item.version}`, { projectId: project, modelId: item.id, version: item.version });
          for (const node of nodes) if (node.project_id === project && access.models.some((item) => item.id === node.model_id)) {
            candidates.set(`${project}:${node.model_id}:${node.version}`, { projectId: project, modelId: node.model_id, version: node.version });
          }
        }
        const targets = [] as Array<{ key: string; ask: () => ReturnType<typeof cadApi.packed> }>;
        for (const item of candidates.values()) {
          if (item.projectId === projectId && item.modelId === picked && item.version === basedOn) continue;
          targets.push({ key: `${item.projectId}:${item.modelId}:${item.version}:open`, ask: () => cadApi.packed(item.projectId, item.modelId, item.version) });
        }
        // A return to the whole assembly can reuse its own verified packed bytes.
        targets.unshift({ key: `${prefetchRoot.projectId}:${prefetchRoot.modelId}:${prefetchRoot.version}:whole`,
          ask: () => cadApi.whole(prefetchRoot.projectId, prefetchRoot.modelId, prefetchRoot.version) });
        if (live) await prefetchPackedTargets(targets, () => live && !document.hidden);
      })().catch(() => undefined);
    };
    const idle = 'requestIdleCallback' in window ? window.requestIdleCallback(begin, { timeout: 5000 }) : null;
    const timer = idle === null ? window.setTimeout(begin, 1000) : null;
    return () => { live = false; if (idle !== null) window.cancelIdleCallback(idle); if (timer !== null) window.clearTimeout(timer); };
  }, [prefetchRoot?.projectId, prefetchRoot?.modelId, prefetchRoot?.version, state.phase, working, localUnsaved, right.state, projectId, picked, basedOn]);

  /** Asks before unsaved work is dropped, and takes it out of the editor, so that the wished version can open. */
  const drop = () => discard((own) => { if (own) close(); });
  const selectModel = (id: string) => { confirmedSelection.current = true; selectionSeq.current += 1; setUnlockUntil(null); resetAssemblyDraft(); close(); originRef.current = 'unknown'; setOrigin('unknown'); setPreparing(false); setWholeOf(''); pinnedRef.current = null; setPinnedVersion(null); setView(null); readyView.current = null; fallback.current = { key: '', cursor: 1, retryAt: 0 }; setNewestBuild(null); versionsOwner.current = ''; versionsRef.current = []; setVersions([]); setRight(NO_RIGHT); setHands(true); setPicked(id); };
  const pick = async (id: string) => { if (id !== picked && await discard()) selectModel(id); };
  const edit = () => run(async () => {
    setHands(true);
    const wasWhole = wholeRef.current || originRef.current === 'whole';
    const wasHistory = pinnedRef.current !== null;
    const editTarget = editVersionToOpen({ shown: displayedVersion, newest, whole: wasWhole, history: wasHistory });
    if (editTarget !== null) {
      if (!(await drop())) return;
      setPreparingOpen(null);
    }
    if (wasHistory) {
      selectionSeq.current += 1; pinnedRef.current = null; setPinnedVersion(null); setView(null); setNewestBuild(null);
    }
    // The person's Edit press selects their own newest design before taking
    // a turn.  The old displayed assembly is never given editing rights.
    if (editTarget !== null) {
      setEditIntent({ key: activeSelection.current, version: editTarget, loaded: false });
      allowLargeSource.current = `${activeSelection.current}:${editTarget}`;
      setWholeOf(`own:${projectId}\u0000${picked}`); setPreparing(false); openVersion(editTarget);
      return;
    }
    const key = activeSelection.current;
    const mine = holder.current;
    const turn = await mine?.take();
    if (key !== activeSelection.current) return;
    setWholeOf(`own:${projectId}\u0000${picked}`);
    setPreparing(false);
    if (turn && turn.version > newest) {
      await mine?.leave();
      setEditIntent({ key, version: turn.version, loaded: false });
      allowLargeSource.current = `${key}:${turn.version}`;
      openVersion(turn.version);
    }
  });
  const leave = () => run(async () => { if (await drop()) { setHands(false); await holder.current?.leave(); await refresh(picked); } });
  const changed = useCallback((isDirty: boolean, source: string, epoch: number) => {
    if (source !== activeSelection.current || epoch !== selectionSeq.current || originRef.current !== 'own' || wholeRef.current || olderShown.current) return;
    setDirty(isDirty);
    if (!isDirty) return;
    touched.current = true;
    const mine = holder.current;
    if (!mine || pinnedRef.current !== null || currentVersions.current.basedOn !== currentVersions.current.newest) return;
    void mine.take().catch((e) => { if (holder.current === mine) setError(text(e)); });
  }, []);
  const discardAndLook = () => run(async () => {
    const key = activeSelection.current;
    const epoch = selectionSeq.current;
    if (!(await discard())) return;
    if (key !== activeSelection.current || epoch !== selectionSeq.current) return;
    const mine = holder.current;
    await mine?.leave();
    if (key !== activeSelection.current || epoch !== selectionSeq.current) return;
    const latest = await cadApi.status(projectId, picked);
    if (key !== activeSelection.current || epoch !== selectionSeq.current) return;
    touched.current = false;
    setDirty(false); setTyped({}); setNote('');
    openVersion(Math.max(latest.version, model?.version ?? 0));
    await refresh(picked);
  });
  const load = async (version?: string) => {
    const requestedWhole = wholeRef.current;
    const selected = picked;
    const number = Number(version);
    const key = activeSelection.current;
    const turn = () => (holder.current?.now.state === 'editing' ? holder.current.key() : undefined);
    const askWhole = () => cadApi.whole(projectId, selected, number, turn());
    const askPacked = () => cadApi.packed(projectId, selected, number, turn());
    const ask = requestedWhole ? askWhole : askPacked;
    // 404: this version has no copy with finished bodies, the design itself is opened.
    const authorized = async (request: typeof ask) => request().catch(async (e) => {
      if (e instanceof CadError && (e.status === 401 || e.status === 403)) { await packedCache.reset(); await resetPersistentEditor(); }
      throw e;
    });
    let copyCode = '';
    let prepared = await preparePacked(`${projectId}:${selected}:${number}:${requestedWhole ? 'whole' : 'open'}`, () => authorized(ask)).catch((e) => {
      if (e instanceof CadError && e.status === 404) { copyCode = e.code; if (requestedWhole && key === activeSelection.current) { setPreparing(true); setWholeBuildState(e.code === 'whole_failed' ? 'failed' : 'building'); } return null; }
      throw e;
    });
    let displayedWhole = requestedWhole && !!prepared;
    let knownVersions = versionsRef.current;
    const ensureVersions = async () => { if (!knownVersions.some((row) => row.number === number)) knownVersions = await cadApi.versions(projectId, selected); return knownVersions; };
    const sourceSize = (n: number) => knownVersions.find((row) => row.number === n)?.size;
    const source = async (n: number) => {
      await ensureVersions();
      // Asked only when the quick copy of this very version did not open: then the stored design follows by itself.
      if (needsPackedCopy(sourceSize(n), allowLargeSource.current === `${key}:${n}`) && key === activeSelection.current) {
        allowLargeSource.current = `${key}:${n}`; setWithoutCopy(allowLargeSource.current);
      }
      return cadApi.open(projectId, selected, n, turn()).catch(async (e) => {
      if (e instanceof CadError && (e.status === 401 || e.status === 403 || e.status === 404)) { await packedCache.reset(); await resetPersistentEditor(); }
      throw e;
      });
    };
    let displayedNumber = number;
    if (!prepared) await ensureVersions();
    if (requestedWhole && !prepared && allowOwnFallback.current !== `${key}:${number}`) {
      // A whole scene has priority over the quick copy of the requested
      // version.  Keep the first picture stable while that version builds.
      const olderWhole = await newestOlderPacked(knownVersions, number, async (row) => ({
        copy: await preparePacked(`${projectId}:${selected}:${row.number}:whole`, () => authorized(() => cadApi.whole(projectId, selected, row.number, turn()))), isWhole: true,
      }), (e) => e instanceof CadError && e.status === 404);
      if (olderWhole) {
        prepared = olderWhole.packed.copy;
        displayedNumber = olderWhole.version.number;
        displayedWhole = true;
        if (key === activeSelection.current) setBasedOn(displayedNumber);
      } else {
        prepared = await preparePacked(`${projectId}:${selected}:${number}:open`, () => authorized(askPacked)).catch((e) => { if (e instanceof CadError && e.status === 404) { copyCode = e.code; return null; } throw e; });
        if (!prepared && key === activeSelection.current) { allowLargeSource.current = `${key}:${number}`; setWithoutCopy(allowLargeSource.current); }
      }
    }
    // No copy will come, or this person has the turn and must see the newest version: the stored design is opened at once, without a question.
    if (!prepared && key === activeSelection.current && needsPackedCopy(sourceSize(number), false) && (copyCode === 'packed_failed' || holder.current?.now.state === 'editing')) {
      allowLargeSource.current = `${key}:${number}`; setWithoutCopy(allowLargeSource.current);
    }
    if (!requestedWhole && !prepared && needsPackedCopy(sourceSize(number), allowLargeSource.current === `${key}:${number}`)) {
      if (key === activeSelection.current) setPreparingOpen({ key, target: number, shown: null, started: Date.now() });
      const older = await newestOlderPacked(knownVersions, number, async (row) => {
        return { copy: await preparePacked(`${projectId}:${selected}:${row.number}:open`, () => authorized(() => cadApi.packed(projectId, selected, row.number, turn()))), isWhole: false };
      }, (e) => e instanceof CadError && e.status === 404);
      if (!older) throw new Error(PACKED_PREPARING);
      prepared = older.packed.copy;
      displayedNumber = older.version.number;
      displayedWhole = older.packed.isWhole;
      if (key === activeSelection.current) { setBasedOn(displayedNumber); setPreparingOpen({ key, target: number, shown: displayedNumber, started: Date.now() }); }
    }
    if (prepared) { const packed = prepared.ticket; if (displayedWhole && key === activeSelection.current) { setPreparing(false); setWholeBuildState(null); } const refill = displayedWhole ? () => cadApi.whole(projectId, selected, displayedNumber, turn()) : () => cadApi.packed(projectId, selected, displayedNumber, turn()); return { title: packed.title, version: String(packed.number), whole: displayedWhole, file: packed.path.split('/').pop(), name: packed.name,
      link: addressOf(packed.path, () => refill().then((again) => again.path)), source: () => source(displayedNumber).then((got) => got.text),
      packed: { modelId: `project:${projectId}:${selected}`, sha256: packed.packed_sha256, bytes: prepared.bytes } };
    }
    const got = await source(number);
    return { title: got.title, version: String(got.number), whole: false, text: got.text };
  };
  const store = guardedCadStore(() => ({ whole: wholeRef.current, origin: originRef.current, right: holder.current?.now.state ?? right.state, canSave }), async (design: string, _base: string, words: string) => {
    if (assemblyDirtyRef.current) throw new Error(t('cad.assembly.savePartsFirst'));
    const got = await cadApi.save(projectId, picked, holder.current!.key(), basedOn, design, words);
    holder.current?.saved();
    setUnlockUntil(null); setProfileEntry(null);
    profileBaseline.current = { ...profileCurrent.current }; setProfileLiveChanges([]);
    touched.current = false; setNote(''); setBasedOn(got.number); setDirty(false);
    setTold(got.right.editor ? t('cad.savedNext', { version: got.number, who: got.right.editor }) : t('cad.saved', { version: got.number }));
    return { version: String(got.number) };
  }, () => t('cad.wholeReadOnly'));
  const change = (name: string) => {
    if (assemblyDirtyRef.current) return;
    const entered = typed[name];
    if (entered === undefined || entered.trim() === '') return;
    if (entered === String(parameters.find((p) => p.name === name)?.value ?? '')) {
      setTyped((all) => { const next = { ...all }; delete next[name]; return next; });
      return;
    }
    void run(async () => {
      await editor.current!.change({ name, expression: entered.trim() });
      setTyped((all) => {
        if (all[name] !== entered) return all;
        const next = { ...all }; delete next[name]; return next;
      });
    });
  };
  const save = () => run(async () => { if (assemblyDirtyRef.current) throw new Error(t('cad.assembly.savePartsFirst')); await editor.current!.save(note.trim()); await refresh(picked); });

  const keepAsModel = () => run(async () => {
    const title = await ask(t('cad.newTitle'), t('cad.keepModel'), `${model?.title ?? ''} (2)`.slice(-120));
    if (!title || !model) return;
    if (assemblyDirtyRef.current && !(await discard())) return;
    const design = await editor.current!.exportText();
    const made = await cadApi.create(projectId, title, design, `${t('cad.madeFrom', { title: model.title, version: basedOn })}`.slice(0, NOTE_MAX));
    await holder.current?.leave();
    setList(await cadApi.list(projectId)); selectModel(made.id);
  });
  const keepAsFile = () => run(async () => { saveFile(`${model?.title ?? 'model'} v${basedOn} changed`, await editor.current!.exportText()); });
  const add = (title: string, file: File, words: string) => run(async () => {
    if (!(await discard())) return;
    const made = await cadApi.create(projectId, title, await file.text(), words);
    setAdding(false); setList(await cadApi.list(projectId)); selectModel(made.id);
  });
  const publish = (v: CadVersion) => run(async () => { if ((await ask(t('cad.publishAsk', { version: v.number }), t('cad.publish'))) !== null) { await cadApi.publish(projectId, picked, v.number); await refresh(picked); } });
  const showHistory = async (version: number) => {
    const key = activeSelection.current;
    if (!(await drop())) return;
    const seq = ++selectionSeq.current;
    if (key !== activeSelection.current || seq !== selectionSeq.current) return;
    setPreparingOpen(null);
    setWholeOf('');
    pinnedRef.current = version;
    setPinnedVersion(version);
    setView(null);
    if (mayDesign) close(true);
    await holder.current?.leave();
    if (key !== activeSelection.current || seq !== selectionSeq.current) return;
    try {
      const files = await cadApi.files(projectId, picked, version);
      if (key === activeSelection.current && seq === selectionSeq.current) setView({ version, ...files });
    } catch (e) { if (key === activeSelection.current && seq === selectionSeq.current) setError(text(e)); }
  };
  const showLatest = async () => {
    if (!(await drop())) return;
    const key = activeSelection.current;
    const seq = ++selectionSeq.current;
    if (copyOffer?.key === offerKey && copyOffer.fallback) { allowOwnFallback.current = `${key}:${newest}`; allowLargeSource.current = `${key}:${newest}`; }
    setPreparingOpen(null);
    pinnedRef.current = null;
    setPinnedVersion(null);
    setView(null);
    setNewestBuild(null);
    if (mayDesign) close(true);
    else {
      const files = await cadApi.files(projectId, picked, newest);
      if (key === activeSelection.current && seq === selectionSeq.current) keepView({ version: newest, ...files });
    }
    await refresh(picked).catch((e) => { if (key === activeSelection.current && seq === selectionSeq.current) setOffline(text(e)); });
  };

  const assemblySaved = async (result: CadAssemblySave) => {
    holder.current?.saved();
    setUnlockUntil(null); setProfileEntry(null);
    touched.current = false;
    assemblyDirtyRef.current = false; assemblyVersionRef.current = null; setAssemblyDirty(false);
    setNote('');
    setBasedOn(result.number);
    setTold(result.right.editor ? t('cad.savedNext', { version: result.number, who: result.right.editor }) : t('cad.saved', { version: result.number }));
    await refresh(picked);
  };

  const when = (iso: string) => { try { return new Date(iso).toLocaleString(language || undefined); } catch { return iso; } };
  const status = (m: CadModel) => {
    if (right.state === 'lost') return { label: t(holder.current?.loss === 'another_window' ? 'cad.editingElsewhere' : 'cad.rightExpired'), color: 'warning' as const };
    if (right.state === 'editing') return { label: t('cad.youEdit'), color: 'success' as const };
    if (right.state === 'waiting') return { label: t('cad.youWait', { place: right.place, who: m.right.editor ?? '' }), color: 'warning' as const };
    return m.right.editor ? { label: t('cad.edits', { who: m.right.editor }), color: 'warning' as const } : { label: t('cad.free'), color: 'default' as const };
  };

  const { slotRef } = usePersistentEditorSlot(basedOn > 0 && model && mayDesign ? `project:${selectionKey}` : '', {
    open: wish, load, save: store,
    canEdit: list.can_edit && !whole && origin === 'own' && !assemblyDirty && !olderShown.current && basedOn === newest && !editIntent,
    look: whole || olderShown.current || basedOn < newest || !!editIntent || (!assemblyDirty && right.state !== 'editing' && (right.state !== 'none' || !hands || pinnedVersion !== null)),
    canSave: canSave && !whole && origin === 'own' && !assemblyDirty,
    unsaved: typedUnsaved || assemblyDirty,
    onChanged: (value) => changed(value, selectionKey, selectionEpoch),
    onOrigin: (next) => { if (selectionKey !== activeSelection.current || selectionEpoch !== selectionSeq.current) return; const previous = originRef.current; originRef.current = next; setOrigin(next); if (next === 'whole') { setProfileLiveChanges([]); setPreparing(false); } else { if (previous !== 'own') profileBaseline.current = profile?.model_values ?? { ...profileCurrent.current }; if (profileCurrentReady.current && profileBaseline.current) { profileBaseline.current = filledProfileBaseline(profileBaseline.current, profileCurrent.current); setProfileLiveChanges(changedProfileNames(profileBaseline.current, profileCurrent.current, profileKeys)); } if (wholeRef.current) setPreparing(true); setEditIntent((old) => old?.key === selectionKey && old.version === basedOn ? { ...old, loaded: true } : old); } },
    onState: (next) => { if (selectionKey !== activeSelection.current || selectionEpoch !== selectionSeq.current) return; if (originRef.current !== 'whole') setState(next); else setState({ ...next, pending: false }); },
    onParameters: (next) => { if (selectionKey === activeSelection.current && selectionEpoch === selectionSeq.current) {
      const visible = next.filter((one) => !/^d\d+$/.test(one.name));
      const current = Object.fromEntries(visible.map((p) => [p.name, p.value]));
      if (visible.length || (profileBaseline.current && state.phase === 'ready' && !state.busy)) {
        profileBaseline.current = originRef.current === 'whole' ? profileBaseline.current ?? current : filledProfileBaseline(profileBaseline.current ?? current, current);
        profileCurrent.current = current; profileCurrentReady.current = true;
        if (originRef.current !== 'whole') setProfileLiveChanges(changedProfileNames(profileBaseline.current, current, profileKeys));
      }
      setParameters(visible);
    } },
    onError: (reason) => { if (reason !== PACKED_PREPARING) setError(reason); },
  }, async (confirmed) => {
    const verified = editor.current ? await editor.current.verifyChanges() : dirty;
    const hasDraft = typedUnsavedRef.current || assemblyDirtyRef.current;
    const accepted = (confirmed || confirmedSelection.current) && (dirty || !verified)
      || (!hasDraft && !verified) || await discard();
    confirmedSelection.current = false;
    if (!accepted) return false;
    if (rightOwner.current?.key === selectionKey) await rightOwner.current.mine.leave();
    else if (rightRelease.current?.key === selectionKey) await rightRelease.current.done;
    return true;
  }, editorRef);

  const table = shownParameters(parameters, unlockActive ? derivedNames : closedNames, lockedOpen);
  const mark = versionMark({ shown: displayedVersion, newest, pinned: pinnedVersion !== null, unsaved: localUnsaved });
  const controls = <>
      {navigation}
      {!waitingForPacked && withoutCopy === `${selectionKey}:${basedOn}` && state.phase !== 'ready' && <Typography data-testid="cad-without-copy" sx={{ fontSize: 12.5, whiteSpace: 'nowrap' }}>{t('cad.withoutCopy')}</Typography>}
      {!navigationChild && list.models.length > 0 && <Select size="small" value={picked} disabled={working || navigationBusy} onChange={(e) => void pick(String(e.target.value))} inputProps={{ 'aria-label': t('cad.model') }} sx={{ minWidth: 90, flexShrink: 1 }}>
        {list.models.map((m) => <MenuItem key={m.id} value={m.id} sx={{ fontSize: 13 }}>{m.title}</MenuItem>)}
      </Select>}
      {!navigationChild && list.can_edit && <Tooltip title={t('cad.add')}><span><IconButton size="small" disabled={working || navigationBusy} onClick={() => setAdding(true)} aria-label={t('cad.add')} data-testid="cad-add"><AddIcon sx={{ fontSize: 20 }} /></IconButton></span></Tooltip>}
      {model && <><Tooltip title={t('cad.statusTip', { waiting: model.right.waiting })}><Chip size="small" data-testid="cad-status" {...status(model)} /></Tooltip>
        {model.right.waiting > 0 && <Chip size="small" variant="outlined" data-testid="cad-queue-count" label={t('cad.queueCount', { waiting: model.right.waiting })} />}</>}
      {model && mark && <Tooltip title={t(mark.behind ? 'cad.openOlderTip' : 'cad.openLatestTip', { version: displayedVersion, newest, next: newest + 1 })}>
        <Chip size="small" variant={mark.behind ? 'filled' : 'outlined'} color={mark.behind ? 'warning' : 'success'} data-testid="cad-open-version" sx={{ flexShrink: 0 }}
          label={t(mark.behind ? 'cad.openOlder' : 'cad.openLatest', { version: displayedVersion, newest })} /></Tooltip>}
      {machining && <Chip size="small" clickable onClick={() => { writeView(`machining.${projectId}`, { model: picked, part: '' }); onMachiningOpen?.(); }} color={machining.verdict === 'can' ? 'success' : machining.verdict === 'cannot' ? 'error' : machining.verdict === 'warning' ? 'warning' : 'default'} label={machiningText(language,machining.verdict === 'can' ? 'chipCan' : machining.verdict === 'small' ? 'chipSmall' : machining.verdict === 'neutral' ? 'chipGear' : machining.verdict === 'unchecked' ? 'chipUnchecked' : 'chipPlaces',{count:machining.issues},(key,vars)=>t(key,{ns:'development',...vars}))} />}
      {(mark?.offerNewest || offerWhole) && (() => { const action = offerNeeded ? latestVersionAction({ shown: displayedVersion, newest, copy: copyOffer?.key === offerKey && copyOffer.state === 'ready' ? 'done' : 'building', sameVersionWhole: offerWhole }) : 'ready'; return <Button size="small" variant={action === 'ready' ? 'contained' : 'outlined'} color={action === 'ready' ? 'primary' : undefined} sx={btn} disabled={working || action !== 'ready'} onClick={() => void showLatest()} data-testid="cad-latest">{action === 'preparing' ? t('cad.latestPreparing', { version: newest }) : t('cad.latestReady', { version: newest })}</Button>; })()}
      {model && capable && list.can_edit && (whole || right.state === 'none' || right.state === 'lost') && <Tooltip title={blocked ? t(blocked === 'preparing' ? 'cad.editWhenReady' : 'cad.editNewestOnly', { version: newest }) : ''}><span><Button size="small" variant="contained" sx={btn} disabled={working || blocked === 'preparing'} onClick={() => void edit()} data-testid="cad-edit">{t(right.state === 'lost' ? 'cad.askAgain' : 'cad.edit')}</Button></span></Tooltip>}
      {model && offersDesktop({ canEdit: list.can_edit, modelId: model.id, userAgent: navigator.userAgent }) && right.state !== 'editing' && <Tooltip title={t(desktopTip(assemblyParts.length), { count: assemblyParts.length })}><Button size="small" variant="outlined" sx={btn} component="a" href={desktopAddress(model.id)!} target={desktopTarget(isFramed())} data-testid="cad-desktop">{t('cad.desktop')}</Button></Tooltip>}
      {model && list.can_publish && <>
        <IconButton size="small" disabled={working} onClick={(event) => setMenuAnchor(event.currentTarget)} aria-label={t('cad.modelMenu')} data-testid="cad-model-menu"><MoreVertIcon /></IconButton>
        <Menu anchorEl={menuAnchor} open={!!menuAnchor} onClose={() => setMenuAnchor(null)}>
          <MenuItem disabled={working} onClick={() => { setMenuAnchor(null); void run(async () => { await cadApi.visibility(projectId, model.id, !model.for_work); await refresh(model.id); }); }} data-testid="cad-visibility">
            <Box component="span" sx={{ width: 22 }}>{!model.for_work ? '✓' : ''}</Box>{t('cad.customersSee')}
          </MenuItem>
        </Menu>
      </>}
      {failedCadFallback(web && basedOn === 0, newestBuild, view) && <Box sx={{ display: 'flex', alignItems: 'center', whiteSpace: 'nowrap', fontSize: 12.5 }} data-testid="cad-stale-build">
        {t('cad.showingOlder', { shown: view!.version, newest: newestBuild!.version })}
        {newestBuild!.message && <HelpTip title={newestBuild!.message} />}
      </Box>}
      {(right.state === 'editing' || right.state === 'waiting') && <Button size="small" variant="outlined" sx={btn} disabled={working} onClick={() => void leave()} data-testid="cad-leave">{t(right.state === 'editing' ? 'cad.giveBack' : 'cad.leaveQueue')}</Button>}
      {mayDesign && !!pinned && !whole && <Tooltip title={t('cad.wholeTip')}><span><Button size="small" variant="outlined" sx={btn} disabled={working || localUnsaved}
        onClick={() => void run(async () => {
          if (!(await discard())) return;
          if (right.state === 'editing' || right.state === 'waiting') await holder.current?.leave();
          setWholeOf(''); setWish({ version: String(basedOn || newest) });
        })} data-testid="cad-whole">{t('cad.whole')}</Button></span></Tooltip>}
      {whole && origin === 'whole' && <Tooltip title={t('cad.sectionTip')}><span><Button size="small" variant="outlined" sx={btn} disabled={working || !editorMounted} onClick={() => void run(async () => { await editor.current?.section(); })} data-testid="cad-section">{t('cad.section')}</Button></span></Tooltip>}
      {basedOn > 0 && editorMounted && state.phase === 'idle' && !state.busy && <Button size="small" variant="outlined" sx={btn} disabled={working} onClick={() => { profileBaseline.current = null; profileCurrent.current = {}; profileCurrentReady.current = false; setProfileLiveChanges([]); setError(''); setWish({ version: String(basedOn) }); }} data-testid="cad-retry-open">{t('cad.retryOpen')}</Button>}
      {profile?.no_catalogue_config && <Alert severity="info" data-testid="cad-profile-no-catalogue">{t('cad.noCatalogueConfig')}</Alert>}
      {profile?.locked && profile.can_unlock && !whole && <Button size="small" variant="outlined" sx={btn} disabled={working || unlockActive || displayedVersion !== newest} data-testid="cad-unlock-profile" onClick={unlockProfile}>{t('cad.profileUnlock')}</Button>}
      {unlockActive && <Chip size="small" color="warning" label={t('cad.profileUnlockedUntil', { time: new Date(unlockExpiry).toLocaleTimeString(language || undefined) })} />}
      {right.state === 'editing' && !whole && origin === 'own' && <>
        <TextField size="small" label={t('cad.note')} value={note} disabled={working} onChange={(e) => setNote(e.target.value)} sx={{ flex: '0 1 220px', minWidth: 80 }} slotProps={{ htmlInput: { maxLength: NOTE_MAX, 'data-testid': 'cad-note' } }} />
        <Button size="small" variant="contained" sx={btn} disabled={working || typedUnsaved || assemblyDirty || !canSave || now !== 'save'} onClick={() => void save()} data-testid="cad-save">{t('cad.save')}</Button>
      </>}
      <Box sx={{ flex: 1 }} />
    </>;

  return <Box ref={place} data-testid="project-cad" sx={{ display: 'flex', flexDirection: 'column', gap: 1, minWidth: 0 }}>
    {row ? createPortal(controls, row) : <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'nowrap', overflowX: 'auto', minWidth: 0 }}>{controls}</Box>}
    {waitingForPacked?.shown === null && <Box data-testid="cad-packed-preparing" sx={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', minWidth: 0, maxWidth: '100%', gap: 0.5, fontSize: 12.5 }}>
      {waitingForPacked.shown !== null
        ? t('cad.showingWhilePreparing', { target: waitingForPacked.target, seconds: preparingSeconds, shown: waitingForPacked.shown })
        : t('cad.packedPreparing', { target: waitingForPacked.target, seconds: preparingSeconds })}
      <Button size="small" sx={{ ...btn, whiteSpace: 'normal' }} disabled={working || state.busy} onClick={() => void run(async () => {
        if (!(await drop())) return;
        openStored(waitingForPacked.key, waitingForPacked.target);
      })} data-testid="cad-open-anyway">{t('cad.openAnyway', { target: waitingForPacked.target })}</Button>
    </Box>}
    {offline && !error && <Alert severity="error" sx={{ fontSize: 12.5 }}>{t('cad.offline', { why: offline })}</Alert>}
    {error && <Alert severity="error" onClose={() => setError('')} sx={{ fontSize: 12.5 }} action={basedOn > 0 && origin === 'own' && editorMounted && localUnsaved
      ? <Button size="small" color="inherit" sx={btn} onClick={() => void keepAsFile()}>{t('cad.keepFile')}</Button> : undefined}>{error}</Alert>}
    {profileChanged && <Alert severity="warning" data-testid="cad-profile-differs" sx={{ fontSize: 12.5 }}>{t('cad.profileDiffers')}{profile?.differences?.length ? `: ${profile.differences.map((d) => `${d.name} ${String(d.model)} (${t('cad.catalogue')} ${String(d.catalogue)})`).join(', ')}` : ''}</Alert>}
    {profile?.die && profile.warnings?.length ? <Tooltip title={[t('cad.profileWarningTip'), ...profile.warnings].join(' ')}><Chip size="small" sx={{ alignSelf: 'flex-start' }} color="warning" label={t('cad.profileWarning')} /></Tooltip> : null}
    {basedOn > 0 && profileLiveChanges.length > 0 &&
      <Alert severity={unlockActive ? 'info' : 'warning'} data-testid="cad-profile-edit-warning" sx={{ fontSize: 12.5 }}>
        {t(unlockActive ? 'cad.profileUnlockedChange' : 'cad.profileCannotStore', { values: profileLiveChanges.join(', ') })}
        <Button size="small" color="inherit" sx={btn} disabled={working} onClick={() => void run(async () => {
          const baseline = profileBaseline.current;
          if (!baseline) return;
          const changes = profileRestoreChanges(baseline, profileCurrent.current, profileKeys, profileExpressions.current);
          if (Object.keys(changes).length) await editor.current!.change({ changes });
          const remaining = changedProfileNames(baseline, profileCurrent.current, profileKeys);
          if (remaining.length) setError(t('cad.profileRestoreIncomplete', { values: remaining.join(', ') }));
        })}>{t('cad.profilePutBack')}</Button>
      </Alert>}
    {told && now !== 'rescue' && <Alert severity="success" onClose={() => setTold('')} sx={{ fontSize: 12.5 }} data-testid="cad-told">{told}</Alert>}
    {now === 'rescue' && origin === 'own' && !whole && <Alert severity="warning" data-testid="cad-rescue" sx={{ fontSize: 12.5 }}
      action={<Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.5 }}>
        {!navigationChild && <Button size="small" color="inherit" sx={btn} disabled={working} onClick={() => void keepAsModel()} data-testid="cad-keep-model">{t('cad.keepModel')}</Button>}
        <Button size="small" color="inherit" sx={btn} disabled={working} onClick={() => void keepAsFile()} data-testid="cad-keep-file">{t('cad.keepFile')}</Button>
        <Button size="small" color="inherit" sx={btn} disabled={working} onClick={() => void discardAndLook()} data-testid="cad-discard-look">{t('cad.discardLook')}</Button>
      </Box>}>
      {t(basedOn !== newest ? 'cad.stale' : right.state === 'waiting' ? 'cad.changedWaiting' : 'cad.changedNoRight', { version: newest })}
    </Alert>}
    {!model && <Typography sx={{ fontSize: 13, color: 'var(--text-3)' }}>{t('cad.none')}</Typography>}
    {basedOn > 0 && model && !capable && <Alert severity="info" sx={{ fontSize: 12.5 }}>{t('cad.computer')}</Alert>}
    {whole && preparing && origin === 'own' && <Alert severity={wholeBuildState === 'failed' ? 'error' : 'info'} data-testid="cad-whole-preparing">{wholeBuildState === 'failed' ? t('cad.wholeFailed') : wholeBuildState === 'building' ? t('cad.wholeBuilding') : t('cad.preparing')}</Alert>}
    {pinnedByAssembly !== null && pinnedByAssembly !== undefined && newest > pinnedByAssembly && <Typography data-testid="cad-pinned-version" sx={{ fontSize: 12.5 }}>{t('cad.assembly.usesVersion', { version: String(pinnedByAssembly).padStart(4, '0') })}</Typography>}
    {basedOn > 0 && model && mayDesign && <Box data-testid="cad-design" sx={{ display: 'flex', height: 'calc(100vh - 172px)', '@supports (height: 100dvh)': { height: 'calc(100dvh - 172px)' }, minHeight: 420, border: '1px solid var(--line-soft)', borderRadius: 1.5, overflow: 'hidden' }}>
      <Box sx={{ flex: 1, minWidth: 0, position: 'relative' }}>
        {!error && (!waitingForPacked || waitingForPacked.shown === null) && state.phase !== 'ready' && <EditorLoadingNote key={selectionKey} text={(seconds) => t('cad.loading', { seconds })} />}
        <Box ref={slotRef} data-testid="cad-project-slot" sx={{ width: '100%', height: '100%' }} />
      </Box>
    </Box>}
    {model && web && basedOn === 0 && (view || newestBuild) && <Box data-testid="cad-view">
      {view?.state === 'done'
        ? newestBuild && newestBuild.version > view.version && newestBuild.state !== 'failed' && <Alert severity="info" data-testid="cad-newest-building">{t(`cad.build.${newestBuild.state}`, { defaultValue: newestBuild.state })}</Alert>
        : <Alert severity={newestBuild?.state === 'failed' ? 'error' : 'info'} data-testid="cad-view-state">
          {t(`cad.build.${newestBuild?.state ?? view?.state}`, { defaultValue: newestBuild?.state ?? view?.state })}{(newestBuild?.message ?? view?.message) ? `: ${newestBuild?.message ?? view?.message}` : ''}
        </Alert>}
    </Box>}
    {model && assemblyVersion > 0 && <ProjectCadAssembly place={place}
      key={`${projectId}:${picked}:${assemblyVersion}:${assemblyEpoch}`}
      projectId={projectId} modelId={picked} version={assemblyVersion} view={web}
      canEdit={capable && list.can_edit && !whole && origin === 'own' && right.state === 'editing' && basedOn > 0 && pinnedVersion === null && basedOn === newest && !ownSourceUnsaved}
      ticket={() => holder.current!.key()} busy={working} note={note}
      onDirty={assemblyChanged} onSaving={setAssemblyBusy} onSaved={assemblySaved}
    />}
    {/* Under the model, before the versions: the editor has the whole width (owner 2026-12-29). */}
    {basedOn > 0 && model && mayDesign && parameters.length > 0 && <Box data-testid="cad-parameters" sx={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(230px, 1fr))', columnGap: 3, rowGap: 1, p: 1, border: '1px solid var(--line-soft)', borderRadius: 1.5 }}>
      {table.shown.map((p) => { const derived = derivedNames.has(p.name); const locked = derived || (lockedNames.has(p.name) && !unlockActive); return <Box key={p.name} sx={{ display: 'flex', alignItems: 'center', gap: 1, minWidth: 0 }}>
        <Tooltip title={derived ? t('cad.calculated') : locked ? t('cad.fromCatalogue') : !profile ? t('cad.profileStatusPending') : p.name}><Box sx={{ flex: 1, minWidth: 0, fontSize: 13, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{p.name}{locked && <LockIcon sx={{ fontSize: 13, ml: .5, verticalAlign: 'middle' }} />}</Box></Tooltip>
        {locked || !profile ? <Typography data-testid={locked ? `cad-locked-${p.name}` : undefined} title={p.value == null ? undefined : String(p.value)} sx={{ width: 100, flexShrink: 0 }}>{p.value == null ? '—' : Number(p.value.toFixed(4))}{locked && profile?.differences?.find((d) => d.name === p.name) ? `, ${t('cad.catalogue')} ${String(profile.differences.find((d) => d.name === p.name)?.catalogue ?? '?')}` : ''}</Typography> : <TextField size="small" sx={{ width: 100, flexShrink: 0 }} value={typed[p.name] ?? String(p.value ?? '')} error={!!p.error} disabled={working || whole || origin !== 'own' || assemblyDirty || !!p.read_only || right.state !== 'editing'}
        onChange={(e) => setTyped((all) => ({ ...all, [p.name]: e.target.value }))} onBlur={() => change(p.name)}
        onKeyDown={(e) => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur(); }} slotProps={{ htmlInput: { 'data-testid': `cad-parameter-${p.name}`, 'aria-label': p.name } }} />}
      </Box>; })}
      {table.locked > 0 && <Box sx={{ gridColumn: '1 / -1' }}>
        <Button size="small" sx={btn} startIcon={<LockIcon sx={{ fontSize: 14 }} />} aria-expanded={lockedOpen} data-testid="cad-locked-toggle"
          onClick={() => { setLockedOpen(!lockedOpen); writeView('project.cad.locked', !lockedOpen); }}>{t(lockedOpen ? 'cad.lockedHide' : 'cad.lockedShow', { count: table.locked })}</Button>
      </Box>}
    </Box>}
    {model && <Box sx={{ overflowX: 'auto', minWidth: 0 }}><Table size="small" data-testid="cad-versions">
      <TableHead><TableRow><TableCell>{t('cad.version')}</TableCell><TableCell>{t('cad.date')}</TableCell><TableCell>{t('cad.author')}</TableCell><TableCell>{t('cad.note')}</TableCell><TableCell>{t('cad.basedOn')}</TableCell><TableCell /></TableRow></TableHead>
      <TableBody>{versions.map((v) => <TableRow key={v.number} hover selected={v.number === (basedOn || view?.version)}>
        <TableCell sx={cell}>{v.number} {v.profile_differs && <Chip size="small" color="warning" label={t('cad.profileDiffers')} sx={{ mr: 0.5, height: 20 }} />}<Chip size="small" color={v.state === 'published' ? 'success' : 'default'} label={t(`cad.${v.state}`)} sx={{ ml: 0.5, height: 20 }} />{basedOn === 0 && v.number === view?.version && view.state === 'done' && <Chip size="small" color="info" label={t('cad.currentView')} sx={{ ml: 0.5, height: 20 }} />}</TableCell>
        <TableCell sx={cell}>{when(v.at)}</TableCell><TableCell sx={cell}>{v.author}</TableCell>
        <TableCell sx={{ ...cell, overflowWrap: 'anywhere' }}>{v.note}</TableCell><TableCell sx={cell}>{v.based_on ?? ''}</TableCell>
        <TableCell sx={{ whiteSpace: 'nowrap' }}>
          <Button size="small" sx={btn} disabled={working} onClick={() => void showHistory(v.number)} data-testid={`cad-open-${v.number}`}>{t('cad.open')}</Button>
          {list.can_publish && v.state === 'draft' && <Button size="small" sx={btn} disabled={working} onClick={() => void publish(v)} data-testid={`cad-publish-${v.number}`}>{t('cad.publish')}</Button>}
        </TableCell>
      </TableRow>)}</TableBody>
    </Table></Box>}
    <AskDialog question={question} onDone={() => setQuestion(null)} />
    <NewModelDialog open={adding} busy={busy} onClose={() => setAdding(false)} onSubmit={(a, b, c) => void add(a, b, c)} />
  </Box>;
};

/** Navigation stays mounted while each project's editor is replaced.  The part list
 * is supplied only by the assembly endpoint, which filters inaccessible projects. */
const ProjectCadModels: React.FC<{ projectId: string; first: CadModelList; language?: string; staff: boolean; row?: HTMLElement | null; takeLinkItem?: (projectId: string) => string | undefined; onLinkOpened?: () => void; onMachiningOpen?: () => void }> = ({ projectId, first, language, staff, row = null, takeLinkItem, onLinkOpened, onMachiningOpen }) => {
  const { t } = useTranslation('model3d');
  const [linked, setLinked] = useState(() => linkedCadModel(takeLinkItem?.(projectId), first.models));
  useEffect(() => { onLinkOpened?.(); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const [rootModel, setRootModel] = useState<CadModel | null>(() => {
    if (linked) return first.models.find((model) => model.id === linked.id) ?? null;
    const remembered = readView(`project.cad.pick.${projectId}`, (raw) => typeof raw === 'string' ? raw : null);
    return openingCadModel(projectId, first.models, remembered);
  });
  const [rootList, setRootList] = useState(first);
  const [parts, setParts] = useState<Awaited<ReturnType<typeof assemblyApi.get>>['parts']>([]);
  const [target, setTarget] = useState<{ projectId: string; modelId: string; first: CadModelList; pin: number | null; instance: number } | null>(null);
  const [switchError, setSwitchError] = useState('');
  const [switching, setSwitching] = useState(false);
  const switchingRef = useRef(false);
  const leaveRef = useRef<(() => Promise<boolean>) | null>(null);
  const place = useRef<HTMLDivElement | null>(null);        // the editor's own box: behind another page of the application nothing is asked
  const sequence = useRef(0);
  const rootId = rootModel?.id ?? first.models[0]?.id ?? '';
  const activeRootId = useRef(rootId);
  activeRootId.current = rootId;
  const rootVersion = rootModel?.version ?? first.models[0]?.version ?? 0;
  const onNavigationSource = useCallback((model: CadModel | null, visible: Awaited<ReturnType<typeof assemblyApi.get>>['parts']) => {
    setRootModel(model);
    setParts(visible);
  }, []);
  useEffect(() => {
    if (!staff || !target || !rootId || rootVersion <= 0) return undefined;
    let live = true;
    let checking = false;
    const probe = () => {
      if (checking) return;
      checking = true;
      void cadApi.list(projectId).then((list) => {
        if (!live) return;
        const current = list.models.find((model) => model.id === rootId);
        if (!current) { setRootModel(null); setParts([]); return; }
        setRootModel(current);
        return assemblyApi.get(projectId, rootId, current.version).then((assembly) => {
          if (live) setParts(assembly.parts);
        });
      }).catch(() => { if (live) setParts([]); }).finally(() => { checking = false; });
    };
    probe();
    const stop = startStatusLoop(probe, place);
    return () => { live = false; stop(); };
  }, [staff, target, projectId, rootId, rootVersion]);
  useEffect(() => () => { sequence.current += 1; }, [projectId]);
  const navigate = async (part: { project_id: string; model_id: string; version: number } | null, instance = 0) => {
    if (!staff || switchingRef.current) return;
    const seq = ++sequence.current;
    const sourceRootId = rootId;
    switchingRef.current = true;
    setSwitching(true); setSwitchError('');
    try {
      const nextProject = part?.project_id ?? projectId;
      const nextModel = part?.model_id ?? rootId;
      if (!nextModel || (part === null && !target) || (part !== null && target?.projectId === nextProject && target.modelId === nextModel && target.instance === instance)) return;
      // Resolve access and the exact model before asking the current editor to leave.
      const nextList = await prepareCadNavigation(
        () => cadApi.list(nextProject),
        (list) => list.models.some((candidate) => candidate.id === nextModel),
        async () => seq === sequence.current && sourceRootId === activeRootId.current && !!(await leaveRef.current?.()),
      );
      if (!nextList) return;
      if (seq !== sequence.current) return;
      if (!part) setRootList(nextList);
      setLinked(null);
      setTarget(part ? { projectId: nextProject, modelId: nextModel, first: nextList, pin: part.version, instance } : null);
    } catch (e) { if (seq === sequence.current) setSwitchError(text(e)); }
    finally { switchingRef.current = false; if (seq === sequence.current) setSwitching(false); }
  };
  // One list instead of a button for every part: beside the chat the row had to be scrolled (owner 2 January 2027).
  const chosen = target ? parts.findIndex((part, index) => target.projectId === part.project_id && target.modelId === part.model_id && target.instance === index) : -1;
  const navigation = staff && (parts.length > 0 || target) && <Select size="small" data-testid="cad-part-nav" value={chosen < 0 ? (target ? '' : 'assembly') : String(chosen)} displayEmpty disabled={switching}
    onChange={(e) => { const value = String(e.target.value); if (value === 'assembly') void navigate(null); else void navigate(parts[Number(value)], Number(value)); }}
    renderValue={(value) => value === 'assembly' ? t('cad.assembly.back') : parts[Number(value)] && value !== '' ? assemblyPartLabel(parts[Number(value)], t('cad.assembly.part')) : t('cad.assembly.part')}
    inputProps={{ 'aria-label': t('cad.assembly.part') }} sx={{ minWidth: 110, maxWidth: 240, flexShrink: 1 }}>
    <MenuItem value="assembly" sx={{ fontSize: 13 }} data-testid="cad-part-assembly">{t('cad.assembly.back')}</MenuItem>
    {parts.map((part, index) => <MenuItem key={`${part.project_id}:${part.model_id}:${index}`} value={String(index)} sx={{ fontSize: 13 }} data-testid={`cad-part-${part.model_id}-${index}`}>{assemblyPartLabel(part, t('cad.assembly.part'))}</MenuItem>)}
  </Select>;
  return <>
    {switchError && <Alert severity="error" onClose={() => setSwitchError('')} sx={{ fontSize: 12.5 }}>{switchError}</Alert>}
    <ProjectCadModelsInner key={target ? `${target.projectId}:${target.modelId}:${target.instance}` : `root:${projectId}`} projectId={target?.projectId ?? projectId}
      first={target?.first ?? rootList} initialModelId={target?.modelId ?? rootId} initialVersion={target ? null : linked?.version ?? null} pinnedByAssembly={target?.pin} language={language} row={row}
      prefetchRoot={rootId && rootVersion > 0 ? { projectId, modelId: rootId, version: rootVersion } : undefined}
      navigation={navigation || <></>} staffNavigation={staff && !target} navigationChild={!!target} navigationBusy={switching}
      onNavigationSource={target ? undefined : onNavigationSource} leaveRef={leaveRef} place={place} onMachiningOpen={onMachiningOpen} />
  </>;
};

export default ProjectCadModels;
