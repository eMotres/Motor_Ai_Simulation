// The embedded SolidCraft editor as a part: it starts the editor, opens a design in it, watches whether it was changed, and hands the design out.
// Where the design comes from, where it goes and who may save it is the page's business (`load`, `save`, `canSave`): the Model editor of the
// motors and the models of a project use the same part.
//
// `open` is the wish of the page: a new object opens that version (null closes the editor).  The editor is started once; a design text is then
// opened in the running one.  Whatever happens to the right to save, the design stays where it is until the page opens another one.
import React from 'react';
import { Box, LinearProgress, Typography, useTheme } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { holdUnsaved } from '../../lib/unsavedPage';
import { editorLook, loadPercent } from './parameterLogic';
import { advanceStartup, createBusyMark, openingNeedsGuard, shouldRetryStartup, nameIn, withOwnName, wholeSectionCommand } from './editorLifecycle';
import { renewKeptEditor } from './keptEditor';
import { installPackedFrameTransport } from './packedFrameTransport';
import { createEditorFramePool, frameKey as packedFrameKey, framePoolLimit, withFreshFrameAuthorization } from './editorFramePool';
import { watchEditorWindows } from './editorWindows';
import { createDesignTracker, revisionKey } from './designFingerprint';
import type { ModelParameter, ParameterGraph } from './parameterLogic';

const EDITOR = '/cad-editor/0.75.0/';
const MODEL_WORK_MS = 900_000;
/** The look at the revision every second: a late answer is left, the next look asks again. */
const POLL_MS = 8_000;
const POLL_LATE = 'poll-late';
/** A copy with finished bodies opens in seconds; after this time without any news the design itself is opened. */
const COPY_WORK_MS = 180_000;
/** A window nobody has looked at for this time keeps no second design in memory. */
const HIDDEN_KEEP_MS = 180_000;
type SolidCraft = { request(method: string, params?: Record<string, unknown>): Promise<any>; execute(command: string, params?: Record<string, unknown>): Promise<any> };
type EditorWindow = Window & typeof globalThis & { solidcraft?: SolidCraft };
/** What the part is doing while it covers the editor; each is shown with its own time. */
export type Stage = 'downloading' | 'starting' | 'opening' | 'rebuilding' | 'saving';
/** `pending`: somebody touched the editor and it is not known yet whether the design changed. */
export type EditorState = { phase: 'idle' | 'opening' | 'ready'; busy: boolean; pending: boolean };
/** A design as text, or a file which the editor fetches itself: `link` gives a good address each time it is asked, `file` is the name in it.
 *  A copy with finished bodies has `source` too, the stored design itself, which is opened when the copy cannot be; `name` is the name in it. */
export type LoadedDesign = { title: string; version: string; /** Whole assemblies are display-only documents. */ whole?: boolean } & ({ text: string }
  | { link: () => Promise<string>; file?: string; name?: string; source?: () => Promise<string>; packed?: { modelId: string; sha256: string; bytes: () => Promise<Uint8Array> } });
export type OpenWish = { version?: string } | null;

/** The editor names a design after its file, so the address of a kept copy ends with the design's own file name. */
const keptName = (sha256: string, file?: string) => (file ?? '').replace(/\.sc$/, '') || sha256;
const keptAddress = (sha256: string, file?: string) => new URL(`/kept/${sha256}/${encodeURIComponent(keptName(sha256, file))}.sc`, window.location.origin).href;

export interface SolidCraftEditorHandle {
  /** Hands the design to `save` and tells the editor that it is stored.  Rejects when it was not. */
  save(note: string): Promise<void>;
  /** The design as it stands now, also without any right to save. */
  exportText(): Promise<string>;
  /** Resolve a possible edit immediately before discarding or replacing the frame. */
  verifyChanges(): Promise<boolean>;
  /** `parameters.change` of the editor: `{name, expression}` or `{changes: {name: expression}}`. */
  change(params: Record<string, unknown>): Promise<void>;
  /** Toggle SolidCraft's unsaved section analysis on the currently loaded document. */
  section(): Promise<void>;
  /** A job of the page behind the same cover. */
  during(stage: Stage, job: () => Promise<void>): Promise<void>;
}

export interface SolidCraftEditorProps {
  open: OpenWish;
  load: (version?: string) => Promise<LoadedDesign>;
  save: (text: string, basedOn: string, note: string) => Promise<{ version: string }>;
  /** may change the design at all / may store it now */
  canEdit: boolean;
  /** without the right to write: the design may be turned and looked into (a change made then can only be kept as a model of its own) */
  look?: boolean;
  canSave: boolean;
  /** the page itself holds something unsaved (a number typed and not applied yet) */
  unsaved?: boolean;
  onChanged?: (dirty: boolean) => void;
  onOrigin?: (origin: 'own' | 'whole') => void;
  onState?: (state: EditorState) => void;
  onParameters?: (parameters: ModelParameter[], graph: ParameterGraph) => void;
  onError?: (message: string) => void;
  /** A permanent host keeps its running iframe while no page owns the editor. */
  retainFrameOnClose?: boolean;
  /** Invalidates work from a former page owner before the new page becomes visible. */
  ownershipEpoch?: number;
}

const message = (error: unknown) => error instanceof Error ? error.message : String(error);
const wait = (ms: number) => new Promise<void>((resolve) => window.setTimeout(resolve, ms));
const bounded = async <T,>(job: Promise<T>, timeout: number, reason: string): Promise<T> => {
  let timer: number | undefined;
  try {
    return await Promise.race([job, new Promise<T>((_, reject) => {
      timer = window.setTimeout(() => reject(new Error(reason)), timeout);
    })]);
  } finally { window.clearTimeout(timer); }
};
const hasErrors = (raw: unknown) => typeof raw === 'number' ? raw > 0 : Array.isArray(raw) ? raw.length > 0 : !!raw && typeof raw === 'object' && Object.keys(raw).length > 0;

/** The editor needs a computer with a graphics card in the browser. */
export function editorSupported(): boolean {
  if (/Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent) || window.matchMedia('(pointer: coarse)').matches) return false;
  if ('gpu' in navigator) return true;
  try { return !!document.createElement('canvas').getContext('webgl2'); } catch { return false; }
}

const SolidCraftEditor = React.forwardRef<SolidCraftEditorHandle, SolidCraftEditorProps>(function SolidCraftEditor(props, ref) {
  const { open, onChanged, onState } = props;
  const { t } = useTranslation('admin');
  const tr = (key: string) => t(`cadEditor.${key}`);
  const { mode, background } = useTheme().palette;
  const look = React.useMemo(() => editorLook(mode, background.default), [mode, background.default]);
  const page = React.useRef(props);
  page.current = props;
  const frame = React.useRef<HTMLIFrameElement | null>(null);
  // Held by one opening only: what a model already left behind still waits for (its window may never answer) must not hold up the next one.
  const busyRef = React.useRef(createBusyMark());
  const generation = React.useRef(0);
  const mounted = React.useRef(true);
  const design = React.useRef<LoadedDesign | null>(null);
  const loadedWhole = React.useRef(false);
  const sectionActive = React.useRef(false);
  /** the name the editor gave the design at the opening, and the one it has in the store */
  const names = React.useRef<{ given: string; own?: string }>({ given: '' });
  const basedOn = React.useRef('');
  const savedRevision = React.useRef('');
  const lastObservedRevision = React.useRef('');
  const tracker = React.useRef(createDesignTracker());
  const trackersByFrame = React.useRef(new Map<string, ReturnType<typeof createDesignTracker>>());
  const warmOpening = React.useRef(false);
  const stageStarted = React.useRef(Date.now());
  const fileUrl = React.useRef('');
  const frameHandled = React.useRef(false);
  const guardRelease = React.useRef<null | (() => void)>(null);
  const unbindFrame = React.useRef<null | (() => void)>(null);
  const packedTransport = React.useRef<null | (() => void)>(null);
  const packedBytes = React.useRef<Promise<Uint8Array> | null>(null);
  const packedFallback = React.useRef(false);
  const nativePackedFallback = React.useRef(false);
  const startupAttempt = React.useRef(1);
  const engineDownloadFinished = React.useRef(false);
  const [retained, setRetained] = React.useState<{ id: number; src: string; key: string }[]>([]);
  const frames = React.useRef(new Map<number, HTMLIFrameElement>());
  const frameRefs = React.useRef(new Map<number, (node: HTMLIFrameElement | null) => void>());
  const activeFrameId = React.useRef(0);
  /** other windows of ours with an editor open: then only the shown design stays loaded here */
  const otherWindows = React.useRef(0);
  const frameLimit = React.useRef(() => framePoolLimit({ phone: /Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent),
    deviceMemory: (navigator as Navigator & { deviceMemory?: number }).deviceMemory, max: otherWindows.current > 0 ? 1 : 2 }));
  const framePool = React.useRef(createEditorFramePool<number>({
    limit: () => frameLimit.current(),
    confirmDirty: () => window.confirm(tr('unsaved')),
    dispose: (entry) => { trackersByFrame.current.delete(entry.key); frames.current.delete(entry.value); setRetained((all) => all.filter((item) => item.id !== entry.value)); },
  }));
  const activePackedKey = React.useRef('');
  const sectionByFrame = React.useRef(new Map<string, boolean>());
  const readyFrames = React.useRef(new Set<string>());
  const [frameSrc, setFrameSrc] = React.useState('');
  const [frameKey, setFrameKey] = React.useState(0);
  const nextFrameId = React.useRef(0);
  const [phase, setPhase] = React.useState<EditorState['phase']>('idle');
  const phaseRef = React.useRef(phase);
  phaseRef.current = phase;
  const [stage, setStage] = React.useState<Stage>('rebuilding');
  const [percent, setPercent] = React.useState<number | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [seconds, setSeconds] = React.useState(0);
  const [dirty, setDirty] = React.useState(false);
  const [pending, setPending] = React.useState(false);

  const enter = (next: Stage) => { stageStarted.current = Date.now(); setStage(next); setSeconds(0); setPercent(null); };
  const ensureGuard = () => { if (!guardRelease.current) guardRelease.current = holdUnsaved(tr('unsaved')); };
  const releaseGuard = () => { guardRelease.current?.(); guardRelease.current = null; };
  const unbind = () => { unbindFrame.current?.(); unbindFrame.current = null; };
  const leaveActiveFrame = () => {
    const key = activePackedKey.current;
    if (!key) return;
    if (dirty || pending || page.current.unsaved || framePool.current.get(key)?.dirty) {
      readyFrames.current.delete(key);
      sectionByFrame.current.delete(key);
      framePool.current.forget(key); // The page's existing leave guard already confirmed this transition.
    }
    activePackedKey.current = '';
  };
  const dropRetainedFrames = () => {
    for (const entry of framePool.current.entries()) framePool.current.forget(entry.key);
    trackersByFrame.current.clear();
    readyFrames.current.clear(); sectionByFrame.current.clear(); activePackedKey.current = '';
    setRetained([]);
  };
  /** Frees the loaded designs that are not shown.  One with unsaved changes stays, and nothing is touched while a design is being opened. */
  const dropKeptFrames = () => {
    if (busyRef.current.heldBy(generation.current) || phaseRef.current === 'opening') return;
    const shown = phaseRef.current === 'ready' ? activePackedKey.current : '';
    for (const key of framePool.current.dropKept(shown)) { readyFrames.current.delete(key); sectionByFrame.current.delete(key); }
    // A design opened from its text is in no pool: its frame goes too, unless it is the one shown or holds unsaved changes.
    const held = phaseRef.current !== 'idle' || dirty || pending || page.current.unsaved ? frameKey : null;
    setRetained((all) => (all.some((slot) => !slot.key && slot.id !== held) ? all.filter((slot) => !!slot.key || slot.id === held) : all));
  };
  const dropKeptLatest = React.useRef(dropKeptFrames);
  dropKeptLatest.current = dropKeptFrames;
  const windows = React.useRef<ReturnType<typeof watchEditorWindows> | null>(null);
  React.useEffect(() => {
    const watch = watchEditorWindows((count) => { otherWindows.current = count; if (count > 0) dropKeptLatest.current(); });
    windows.current = watch;
    let hidden: number | undefined;
    const seen = () => {
      window.clearInterval(hidden);
      // Again and again: an opening under way holds the first attempt back.
      hidden = document.hidden ? window.setInterval(() => dropKeptLatest.current(), HIDDEN_KEEP_MS) : undefined;
      if (!document.hidden) void watch.look();
    };
    seen();
    document.addEventListener('visibilitychange', seen);
    return () => { window.clearInterval(hidden); document.removeEventListener('visibilitychange', seen); watch.stop(); windows.current = null; };
  }, []);
  const running = retained.length > 0;
  React.useEffect(() => { windows.current?.running(running); }, [running]);
  const bindFrame = () => {
    unbind();
    const doc = frame.current?.contentDocument;
    if (!doc) return;
    const mark = () => { if (page.current.canEdit) setPending(true); };
    doc.addEventListener('pointerdown', mark, true);
    doc.addEventListener('keydown', mark, true);
    unbindFrame.current = () => { doc.removeEventListener('pointerdown', mark, true); doc.removeEventListener('keydown', mark, true); };
  };
  const shut = (clearFrame = true) => { if (activePackedKey.current) framePool.current.setDirty(activePackedKey.current, tracker.current.dirty || !!page.current.unsaved); generation.current += 1; packedTransport.current?.(); packedTransport.current = null; packedBytes.current = null; frameHandled.current = false; sectionActive.current = false; setPhase('idle'); if (clearFrame) setFrameSrc(''); };
  React.useLayoutEffect(() => { generation.current += 1; }, [props.ownershipEpoch]);

  const client = () => {
    const app = (frame.current?.contentWindow as EditorWindow | null)?.solidcraft;
    if (!app) throw new Error(tr('notReady'));
    return app;
  };
  const waitClient = async (still: number): Promise<SolidCraft> => {
    let last: number | null = null;
    let lastProgressAt = Date.now();
    let deadline = lastProgressAt + 120_000;
    while (mounted.current && generation.current === still && Date.now() < deadline) {
      try { return client(); } catch { /* still loading */ }
      const bar = frame.current?.contentDocument?.getElementById('solidcraft_progress');
      const now = loadPercent(bar?.getAttribute('aria-valuenow'));
      const state = advanceStartup({ attempt: startupAttempt.current, now: Date.now(), progressAt: lastProgressAt,
        previous: last, current: now, downloadFinished: engineDownloadFinished.current,
        serviceWorkerControlled: !!frame.current?.contentWindow?.navigator.serviceWorker?.controller });
      lastProgressAt = state.progressAt;
      engineDownloadFinished.current = state.downloadFinished;
      deadline = state.deadline;
      if (now !== last) {
        last = now;
        if (now === 100) enter('starting'); else setPercent(now);
      }
      await wait(250);
    }
    const error = new Error(startupAttempt.current > 1 ? tr('notReadyAfterRetry') : tr('notReady')) as Error & { startupTimeout?: boolean };
    error.startupTimeout = true;
    throw error;
  };
  const engineError = async (sdk: SolidCraft) => {
    const [inspect, messages] = await Promise.all([sdk.request('ui.inspect'), sdk.request('ui.messages')]);
    const last = [...(messages?.messages ?? [])].reverse().find((item: any) => item?.error && item?.text);
    return String(last?.text ?? (inspect?.status?.error ? inspect.status.text : '') ?? '');
  };
  const refresh = async (sdk: SolidCraft, still: number) => {
    const [listed, used] = await bounded(Promise.all([sdk.execute('parameters.list'), sdk.execute('parameters.graph')]), MODEL_WORK_MS, tr('notReady'));
    if (generation.current !== still) return;
    page.current.onParameters?.(Array.isArray(listed?.parameters) ? listed.parameters : [], used ?? {});
  };
  /** One job at a time; an answer that comes after another design was opened counts for nothing.  Rejects with the reason. */
  const guarded = async (job: (still: number) => Promise<void>, doing: Stage = 'rebuilding', token?: number) => {
    const still = token ?? generation.current;
    // The revision check every second holds the editor for a moment: a wish of the person waits for it and is never dropped.
    for (const until = Date.now() + 10_000; busyRef.current.heldBy(generation.current);) {
      if (still !== generation.current) return;
      if (Date.now() > until) throw new Error(tr('notReady'));
      await wait(50);
    }
    if (still !== generation.current) return;
    const mark = busyRef.current.take(still);
    if (!loadedWhole.current && openingNeedsGuard(false, false, false, true, doing) && phaseRef.current !== 'opening') ensureGuard();
    enter(doing); setBusy(true);
    try {
      await new Promise<void>((resolve) => window.requestAnimationFrame(() => window.requestAnimationFrame(() => resolve())));
      if (still !== generation.current) return;
      await job(still);
    } catch (e) {
      if (generation.current === still) throw e;
    } finally { if (busyRef.current.free(mark) && mounted.current) setBusy(false); }
  };

  const opened = async (sdk: SolidCraft, still: number) => {
    const before = await bounded(sdk.request('ui.prefs', {}), MODEL_WORK_MS, tr('notReady')) as { up_axis?: string } | undefined;
    // Y points up as in our Fusion models, so the motor's axis Z lies to the left.  Only the view turns, the geometry stays.
    await bounded(sdk.request('ui.prefs', { nav: 'solidworks', up_axis: 'y', ...look }), MODEL_WORK_MS, tr('notReady'));
    if (generation.current !== still) return;
    if (before?.up_axis !== 'y') await bounded(sdk.execute('view.home', {}), MODEL_WORK_MS, tr('notReady')).catch(() => undefined);
    if (generation.current !== still) return;
    const openingTracker = tracker.current;
    let openingRevision = await bounded(sdk.request('document.revision'), MODEL_WORK_MS, tr('notReady'));
    if (generation.current !== still) return;
    // Let recomputation after import/kept-frame activation settle before freezing the base.
    let quiet = 0;
    for (let attempts = 0; quiet < 2 && attempts < 12; attempts++) {
      await wait(500);
      if (generation.current !== still) return;
      const next = await bounded(sdk.request('document.revision'), MODEL_WORK_MS, tr('notReady'));
      if (generation.current !== still) return;
      quiet = revisionKey(next) === revisionKey(openingRevision) ? quiet + 1 : 0;
      openingRevision = next;
    }
    savedRevision.current = revisionKey(openingRevision);
    if (generation.current !== still) return;
    lastObservedRevision.current = savedRevision.current;
    let openingExport: any = null;
    try {
      if (warmOpening.current) throw new Error('warm baseline already exists');
      // A whole assembly is only looked at, so nothing is compared with it later.
      if (design.current?.whole) throw new Error('no baseline for a whole assembly');
      openingExport = await bounded(sdk.request('document.export'), MODEL_WORK_MS, tr('notReady'));
      if (generation.current !== still) return;
      const after = await bounded(sdk.request('document.revision'), MODEL_WORK_MS, tr('notReady'));
      if (generation.current !== still) return;
      if (revisionKey(after) !== savedRevision.current) openingExport = null;
    } catch { /* an unverified baseline fails closed */ }
    if (generation.current !== still || openingTracker !== tracker.current) return;
    if (warmOpening.current) {
      openingTracker.observe(openingRevision);
      savedRevision.current = openingTracker.savedRevision;
      lastObservedRevision.current = revisionKey(openingRevision);
    } else openingTracker.opened(openingRevision, quiet === 2 ? openingExport : null);
    warmOpening.current = false;
    if (activePackedKey.current) trackersByFrame.current.set(activePackedKey.current, tracker.current);
    if (generation.current !== still) return;
    await refresh(sdk, still);
    if (generation.current === still) { loadedWhole.current = !!design.current?.whole; if (activePackedKey.current) readyFrames.current.add(activePackedKey.current); sectionActive.current = sectionByFrame.current.get(activePackedKey.current) ?? false; page.current.onOrigin?.(loadedWhole.current ? 'whole' : 'own'); setPhase('ready'); setDirty(false); setPending(false); bindFrame(); }
  };
  const importText = async (sdk: SolidCraft, text: string, title: string, still: number) => {
    if (still !== generation.current) return;
    const imported = await bounded(sdk.request('document.import', { text, name: title }), MODEL_WORK_MS, tr('notReady'));
    if (hasErrors(imported?.errors)) throw new Error((await bounded(engineError(sdk), MODEL_WORK_MS, tr('notReady'))) || tr('openFailed'));
    if (still === generation.current) await opened(sdk, still);
  };

  /** Starts the editor anew with this design. */
  const restart = async (next: LoadedDesign, still: number) => {
    packedTransport.current?.(); packedTransport.current = null;
    const address = new URL(EDITOR, window.location.origin);
    address.searchParams.set('embed', 'editor');
    const key = 'link' in next && next.packed && !packedFallback.current
      ? `${next.whole ? 'whole:' : 'own:'}${packedFrameKey({ modelId: next.packed.modelId, version: next.version, packed_sha256: next.packed.sha256 })}` : '';
    const warm = key ? framePool.current.get(key) : undefined;
    if (warm && 'link' in next && next.packed && !warm.dirty && readyFrames.current.has(key) && frames.current.has(warm.value)) {
      tracker.current = trackersByFrame.current.get(key) ?? createDesignTracker();
      warmOpening.current = trackersByFrame.current.has(key);
      activePackedKey.current = key;
      frame.current = frames.current.get(warm.value)!;
      packedBytes.current = null;
      fileUrl.current = keptAddress(next.packed!.sha256, next.file);
      names.current.given = keptName(next.packed!.sha256, next.file);
      setFrameSrc(retained.find((slot) => slot.id === warm.value)?.src ?? '');
      frameHandled.current = true;
      setPhase('opening'); setFrameKey(warm.value);
      void (async () => { await wait(0); if (still !== generation.current) return; await opened(await waitClient(still), still); })()
        .catch((error) => {
          if (still !== generation.current) return;
          if (shouldRetryStartup(startupAttempt.current, !!(error as any)?.startupTimeout)) void retryStartup(next, still, error);
          else { shut(); page.current.onError?.(message(error)); }
        });
      return;
    }
    if ('link' in next) {
      // Start the download and engine together. The iframe fetch bridge supplies the
      // verified bytes at this exact same-origin .sc address before native startup.
      packedBytes.current = next.packed && !packedFallback.current ? next.packed.bytes() : null;
      packedBytes.current?.catch(() => undefined);
      fileUrl.current = packedBytes.current
        ? keptAddress(next.packed!.sha256, next.file)
        : await next.link();
      names.current.given = packedBytes.current ? keptName(next.packed!.sha256, next.file) : (next.file ?? '').replace(/\.sc$/, '');
      address.searchParams.set('open', fileUrl.current);
    }
    await renewKeptEditor(EDITOR);
    if (still !== generation.current) return;
    if (key && framePool.current.get(key) && !(await framePool.current.release(key))) throw new Error(tr('unsaved'));
    readyFrames.current.delete(key);
    if (!key && framePool.current.entries().length >= frameLimit.current()) {
      const oldest = framePool.current.entries()[0];
      if (oldest && !(await framePool.current.release(oldest.key))) throw new Error(tr('unsaved'));
    }
    const id = ++nextFrameId.current;
    tracker.current = createDesignTracker(); warmOpening.current = false;
    if (key && !(await framePool.current.acquire(key, id))) throw new Error(tr('unsaved'));
    activePackedKey.current = key;
    frameHandled.current = false;
    setPhase('opening'); setFrameKey(id); setFrameSrc(address.href);
    setRetained((all) => [...all.filter((slot) => !!slot.key), { id, src: address.href, key }]);
  };

  const retryStartup = async (item: LoadedDesign, still: number, error: unknown): Promise<boolean> => {
    if (!mounted.current || still !== generation.current) return true;
    if (!shouldRetryStartup(startupAttempt.current, !!(error as Error & { startupTimeout?: boolean })?.startupTimeout)) return false;
    if (dirty || pending || page.current.unsaved || framePool.current.get(activePackedKey.current)?.dirty) {
      shut(false); page.current.onError?.(tr('unsaved'));
      return true;
    }
    startupAttempt.current = 2;
    setPhase('opening'); enter('starting');
    // Invalidate every callback from the failed frame before asynchronous cleanup.
    const active = ++generation.current;
    try {
      await framePool.current.clearClean();
      if (!mounted.current || active !== generation.current) return true;
      // The active frame can be unpooled. Remove it as well, but keep every dirty frame.
      setRetained((all) => all.filter((slot) => slot.key && framePool.current.get(slot.key)?.dirty));
      await new Promise<void>((resolve) => window.requestAnimationFrame(() => resolve()));
      if (!mounted.current || active !== generation.current) return true;
      frame.current = null; frameHandled.current = true;
      await restart(item, active);
    } catch (reason) {
      if (mounted.current && active === generation.current) {
        shut(); page.current.onError?.(message(reason));
      }
    }
    return true;
  };

  const useFrame = (node: HTMLIFrameElement | null) => {
    if (!node) { packedTransport.current?.(); packedTransport.current = null; frame.current = null; return; }
    if (frame.current === node && packedTransport.current) return;
    if (node) frames.current.set(frameKey, node);
    frame.current = node;
    if (!node || !packedBytes.current || !design.current || !('link' in design.current) || !design.current.packed) return;
    const still = generation.current;
    packedTransport.current = installPackedFrameTransport({ frame: node, address: fileUrl.current,
      expectedFrameURL: node.src, bytes: packedBytes.current, isCurrent: () => mounted.current && still === generation.current,
      onFailure: (error) => {
        if (!mounted.current || still !== generation.current || packedFallback.current) return;
        if (/account changed|stale|denied|unauthor/i.test(message(error))) { shut(); page.current.onError?.(message(error)); return; }
        if (activePackedKey.current) { readyFrames.current.delete(activePackedKey.current); framePool.current.forget(activePackedKey.current); }
        packedFallback.current = true;
        frameHandled.current = true; frame.current = null;
        const retry = ++generation.current;
        void restart(design.current!, retry).catch((error) => { if (retry === generation.current) { shut(); page.current.onError?.(message(error)); } });
      } });
  };
  const useFrameLatest = React.useRef(useFrame);
  useFrameLatest.current = useFrame;
  activeFrameId.current = frameKey;
  const refFor = (id: number) => {
    let ref = frameRefs.current.get(id);
    if (!ref) {
      ref = (node) => {
        if (node) frames.current.set(id, node); else frames.current.delete(id);
        if (activeFrameId.current === id) useFrameLatest.current(node);
      };
      frameRefs.current.set(id, ref);
    }
    return ref;
  };
  React.useLayoutEffect(() => { const node = frames.current.get(frameKey); if (node) useFrame(node); }, [frameKey, retained]); // eslint-disable-line react-hooks/exhaustive-deps

  // The editor is started once.  An original file (.sc) is named in its address, a design text is handed to it when it runs.
  const onFrameLoad = (event: React.SyntheticEvent<HTMLIFrameElement>) => {
    const openingGeneration = generation.current;
    const item = design.current;
    const win = frame.current?.contentWindow as EditorWindow | null;
    if (event.currentTarget !== frame.current || phase !== 'opening' || !item || !win || !mounted.current || frameHandled.current) return;
    frameHandled.current = true;
    if ('link' in item && !packedBytes.current) {
      // The link in the address lives two minutes, the first download may take longer: the editor gets a fresh one when it asks.
      const first = fileUrl.current;
      const fetchOwn = win.fetch.bind(win);
      win.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = input instanceof win.Request ? input.url : String(input);
        return fetchOwn(url === first ? await item.link() : input, init);
      };
    }
    let running = false;
    const source = 'link' in item ? item.source : undefined;
    const limit = source ? COPY_WORK_MS : MODEL_WORK_MS;
    void guarded(async (still) => {
      const sdk = await waitClient(still);
      if (still !== generation.current) return;
      running = true;
      enter('opening');
      if ('text' in item) { await importText(sdk, item.text, item.title, still); return; }
      const file = packedBytes.current ? fileUrl.current.split('/').pop()! : item.file ?? item.version;
      const stem = file.replace(/\.sc$/, '');
      let idleUntil = Date.now() + limit;
      let lastStatus = '';
      while (mounted.current && generation.current === still && Date.now() < idleUntil) {
        const ui = await bounded(sdk.request('ui.inspect'), limit, tr('notReady'));
        const docs = await bounded(sdk.execute('document.list'), limit, tr('notReady'));
        if (generation.current !== still) return;
        const active = docs?.documents?.find((entry: any) => entry.active);
        if (!ui?.file_picker_busy && !docs?.start_page && active &&
            (String(active.path ?? '').endsWith(`/${file}`) || active.name === stem)) break;
        const status = JSON.stringify([ui?.file_picker_busy, docs?.start_page, active?.path, active?.name]);
        if (status !== lastStatus) { lastStatus = status; idleUntil = Date.now() + limit; }
        const failure = await bounded(engineError(sdk), limit, tr('notReady'));
        if (failure) throw new Error(failure);
        await wait(250);
      }
      if (mounted.current && generation.current === still && Date.now() >= idleUntil) throw new Error(tr('notReady'));
      if (generation.current === still) await opened(sdk, still);
    }, win.navigator.serviceWorker?.controller ? 'starting' : 'downloading', openingGeneration)
      .catch((e) => {
        if (!mounted.current || openingGeneration !== generation.current) return;
        const fail = (reason: unknown) => { shut(); page.current.onError?.(message(reason)); };
        if (shouldRetryStartup(startupAttempt.current, !!(e as any)?.startupTimeout)) { void retryStartup(item, openingGeneration, e); return; }
        if ((e as any)?.startupTimeout) { fail(e); return; }
        if ('link' in item && item.packed && !nativePackedFallback.current && !packedFallback.current) {
          nativePackedFallback.current = true; packedFallback.current = true;
          if (activePackedKey.current) { readyFrames.current.delete(activePackedKey.current); framePool.current.forget(activePackedKey.current); }
          frameHandled.current = true; frame.current = null;
          const retry = ++generation.current;
          void restart(item, retry).catch((reason) => { if (retry === generation.current) fail(reason); });
          return;
        }
        if (!source || !running) { fail(e); return; }
        // The copy could not be opened: the stored design itself, once, in an editor started anew.
        void guarded(async (still) => {
          const next = { title: item.title, version: item.version, whole: item.whole, text: await source() };
          if (still !== generation.current) return;
          design.current = next;
          names.current = { given: next.title, own: nameIn(next.text) };
          await restart(next, still);
        }, 'opening', openingGeneration).catch((reason) => { if (mounted.current && openingGeneration === generation.current) fail(reason); });
      });
  };

  const start = (version?: string) => {
    releaseGuard();
    leaveActiveFrame();
    // Invalidate the previous owner before any ticket/load awaits. A slow old
    // response must never be able to install itself after a newer request.
    const requested = ++generation.current;
    void guarded(async (before) => {
      await withFreshFrameAuthorization(() => page.current.load(version), async (next) => {
        if (before !== generation.current || requested !== generation.current) return;
        const still = requested;
        unbind();
        design.current = next; if (next.whole) loadedWhole.current = true; basedOn.current = next.version;
        packedFallback.current = false; nativePackedFallback.current = false;
        startupAttempt.current = 1;
        engineDownloadFinished.current = false;
        names.current = 'link' in next ? { given: next.packed ? keptName(next.packed.sha256, next.file) : (next.file ?? '').replace(/\.sc$/, ''), own: next.name } : { given: next.title, own: nameIn(next.text) };
        savedRevision.current = ''; lastObservedRevision.current = '';
        tracker.current = createDesignTracker(); warmOpening.current = false;
        setDirty(false); setPending(false);
        activePackedKey.current = '';
        page.current.onParameters?.([], {});
        try {
          await restart(next, still);
        } catch (e) {
          if (still === generation.current) { shut(); page.current.onError?.(message(e)); }
        }
      });
    }, 'opening', requested).catch((e) => { if (requested === generation.current) { dropRetainedFrames(); shut(); page.current.onError?.(message(e)); } });
  };

  React.useEffect(() => {
    mounted.current = true;
    if (open) { start(open.version); return; }
    generation.current += 1;
    loadedWhole.current = false;
    leaveActiveFrame(); unbind(); setDirty(false); setPending(false); shut(!props.retainFrameOnClose);
  }, [open]); // eslint-disable-line react-hooks/exhaustive-deps
  React.useEffect(() => { mounted.current = true; return () => { mounted.current = false; generation.current += 1; packedTransport.current?.(); packedTransport.current = null; unbind(); releaseGuard(); }; }, []); // eslint-disable-line react-hooks/exhaustive-deps
  React.useEffect(() => { if (!loadedWhole.current) onChanged?.(dirty); }, [dirty]); // eslint-disable-line react-hooks/exhaustive-deps
  React.useEffect(() => { onState?.({ phase, busy, pending }); }, [phase, busy, pending]); // eslint-disable-line react-hooks/exhaustive-deps
  React.useEffect(() => { if (activePackedKey.current) framePool.current.setDirty(activePackedKey.current, dirty || !!page.current.unsaved); }, [dirty, props.unsaved]);
  React.useEffect(() => {
    if (openingNeedsGuard(dirty, !!props.unsaved, false, busy && !loadedWhole.current, stage)) ensureGuard();
    else releaseGuard();
  }, [dirty, props.unsaved, busy, pending, stage, t]); // eslint-disable-line react-hooks/exhaustive-deps
  React.useEffect(() => {
    if (!props.canEdit && !props.look) { frame.current?.blur(); frame.current?.setAttribute('inert', ''); }
    else frame.current?.removeAttribute('inert');
  }, [props.canEdit, props.look, frameSrc]);
  React.useEffect(() => {
    try { window.localStorage.setItem('solidcraft.loading-tone', mode); } catch { /* loading page preference only */ }
    if (phase === 'ready') void client().request('ui.prefs', look).catch(() => undefined);
  }, [look, mode, phase]);
  React.useEffect(() => {
    if (phase !== 'ready') return;
    const poll = window.setInterval(() => {
      const still = generation.current;
      if (busyRef.current.heldBy(still) || document.hidden) return;
      const mark = busyRef.current.take(still);
      try {
        const sdk = client();
        void bounded(sdk.request('document.revision'), POLL_MS, POLL_LATE).then(async (reply) => {
          if (still !== generation.current) return;
          const key = revisionKey(reply);
          const observation = tracker.current.observe(reply);
          if (key !== lastObservedRevision.current) {
            lastObservedRevision.current = key;
            await refresh(sdk, still);
            if (still !== generation.current) return;
          } else if (observation.stable && !loadedWhole.current) {
            const result = await tracker.current.compare(
              () => bounded(sdk.request('document.export'), POLL_MS, tr('notReady')),
              () => bounded(sdk.request('document.revision'), POLL_MS, tr('notReady')),
            );
            if (still !== generation.current) return;
            if (result !== null) {
              setDirty(result); setPending(false);
              if (result && key !== savedRevision.current) page.current.onChanged?.(true);
              else page.current.onChanged?.(result);
            }
          }
          if (key === savedRevision.current && !tracker.current.dirty) { setPending(false); setDirty(false); }
        }).catch((e) => { if (still === generation.current && message(e) !== POLL_LATE) { setDirty(true); page.current.onChanged?.(true); page.current.onError?.(message(e)); } })
          .finally(() => { busyRef.current.free(mark); });
      } catch { busyRef.current.free(mark); }
    }, 1000);
    return () => window.clearInterval(poll);
  }, [phase]); // eslint-disable-line react-hooks/exhaustive-deps
  React.useEffect(() => {
    if (!busy && phase !== 'opening') return;
    const timer = window.setInterval(() => setSeconds(Math.floor((Date.now() - stageStarted.current) / 1000)), 250);
    return () => window.clearInterval(timer);
  }, [busy, phase]);

  const exported = async () => {
    if (loadedWhole.current) throw new Error(tr('noRight'));
    const still = generation.current;
    const reply = await client().request('document.export');
    if (loadedWhole.current || still !== generation.current) throw new Error(tr('noRight'));
    if (reply?.format !== 'json' || typeof reply.text !== 'string') throw new Error(tr('exportFailed'));
    return { ...reply, rawText: reply.text, text: withOwnName(reply.text, names.current.given, names.current.own) };
  };
  const verifyChanges = async (): Promise<boolean> => {
    if (loadedWhole.current || phaseRef.current !== 'ready') return false;
    const still = generation.current;
    try {
      const sdk = client();
      const deadline = Date.now() + POLL_MS;
      while (tracker.current.inFlight) { if (Date.now() > deadline) return true; await wait(50); if (still !== generation.current) return true; }
      let revision = await bounded(sdk.request('document.revision'), POLL_MS, tr('notReady'));
      if (still !== generation.current) return true;
      const first = tracker.current.observe(revision);
      if (first.changed) {
        await wait(500);
        if (still !== generation.current) return true;
        revision = await bounded(sdk.request('document.revision'), POLL_MS, tr('notReady'));
        if (still !== generation.current) return true;
        if (tracker.current.observe(revision).changed) return true;
      }
      const result = await tracker.current.compare(
        () => bounded(sdk.request('document.export'), POLL_MS, tr('notReady')),
        () => bounded(sdk.request('document.revision'), POLL_MS, tr('notReady')),
      );
      if (still !== generation.current || result === null) return true;
      setDirty(result); setPending(false); page.current.onChanged?.(result);
      return result;
    } catch { if (still === generation.current) { setDirty(true); page.current.onChanged?.(true); } return true; }
  };
  React.useImperativeHandle(ref, () => ({
    verifyChanges,
    save: (note) => guarded(async (still) => {
      if (loadedWhole.current || !page.current.canEdit || !page.current.canSave) throw new Error(tr('noRight'));
      const reply = await exported();
      if (still !== generation.current || loadedWhole.current || !page.current.canEdit || !page.current.canSave) throw new Error(tr('noRight'));
      const result = await page.current.save(reply.text, basedOn.current, note);
      if (still !== generation.current) return;
      basedOn.current = result.version;
      if (activePackedKey.current) {
        trackersByFrame.current.delete(activePackedKey.current);
        framePool.current.detach(activePackedKey.current);
        activePackedKey.current = '';
        setRetained((all) => all.map((slot) => slot.id === frameKey ? { ...slot, key: '' } : slot));
      }
      await client().request('document.saved', { revision: reply.revision });
      if (still !== generation.current) return;
      tracker.current.saved({ ...reply, text: reply.rawText });
      savedRevision.current = revisionKey(reply);
      lastObservedRevision.current = savedRevision.current;
      setDirty(false); setPending(false);
    }, 'saving'),
    exportText: async () => (await exported()).text,
    change: (params) => guarded(async (still) => {
      if (loadedWhole.current || !page.current.canEdit) throw new Error(tr('noRight'));
      const sdk = client();
      await sdk.execute('parameters.change', params);
      if (still !== generation.current) return;
      try {
        let current = await bounded(sdk.request('document.revision'), POLL_MS, tr('notReady'));
        if (still !== generation.current) return;
        tracker.current.observe(current);
        await wait(500);
        if (still !== generation.current) return;
        current = await bounded(sdk.request('document.revision'), POLL_MS, tr('notReady'));
        if (still !== generation.current) return;
        if (tracker.current.observe(current).changed) { setPending(true); await refresh(sdk, still); return; }
        const result = await tracker.current.compare(
          () => bounded(sdk.request('document.export'), POLL_MS, tr('notReady')),
          () => bounded(sdk.request('document.revision'), POLL_MS, tr('notReady')),
        );
        if (still === generation.current && result !== null) { setDirty(result); setPending(false); }
        await refresh(sdk, still);
      } catch (error) {
        if (still === generation.current) { setDirty(true); page.current.onChanged?.(true); }
        throw error;
      }
    }),
    section: () => guarded(async (still) => {
      if (still !== generation.current || phaseRef.current !== 'ready' || !loadedWhole.current || page.current.canEdit || !page.current.look) throw new Error(tr('noRight'));
      await client().execute('inspect.section', wholeSectionCommand(sectionActive.current));
      if (still !== generation.current) return;
      sectionActive.current = !sectionActive.current;
      sectionByFrame.current.set(activePackedKey.current, sectionActive.current);
    }),
    during: (doing, job) => guarded(() => job(), doing),
  }));

  return <Box sx={{ width: '100%', height: '100%', position: 'relative' }}>
    {retained.map((slot) => { const activeFrame = !!frameSrc && slot.id === frameKey; return <iframe key={slot.id} ref={refFor(slot.id)} src={slot.src} title={tr('title')}
      onLoad={activeFrame ? onFrameLoad : undefined} aria-hidden={!activeFrame} style={{ width: '100%', height: '100%', border: 0, position: activeFrame ? 'relative' : 'absolute', inset: 0,
        visibility: activeFrame ? 'visible' : 'hidden', pointerEvents: activeFrame ? 'auto' : 'none' }} />; })}
    {!props.canEdit && !props.look && phase === 'ready' && <Box aria-label={tr('noRight')} tabIndex={0} onFocus={() => frame.current?.blur()}
      sx={{ position: 'absolute', inset: 0, zIndex: 1, bgcolor: 'transparent' }} />}
    {(busy || phase === 'opening') && <Box sx={{ position: 'absolute', inset: 0, bgcolor: 'rgba(0,0,0,.7)', color: 'white', p: 2, zIndex: 2 }}>
      <Typography>{tr(`stage.${stage}`)}{percent === null ? '' : ` ${percent}%`} {seconds}s</Typography>
      <LinearProgress variant={percent === null ? 'indeterminate' : 'determinate'} value={percent ?? 0} />
    </Box>}
  </Box>;
});

export default SolidCraftEditor;
