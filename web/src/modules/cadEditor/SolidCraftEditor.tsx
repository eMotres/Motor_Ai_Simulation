// The embedded SolidCraft editor as a part: it starts the editor, opens a design in it, watches whether it was changed, and hands the design out.
// Where the design comes from, where it goes and who may save it is the page's business (`load`, `save`, `canSave`): the Model editor of the
// motors and the models of a project use the same part.
//
// `open` is the wish of the page: a new object opens that version (null closes the editor).  The editor is started once; a design text is then
// opened in the running one.  Whatever happens to the right to save, the design stays where it is until the page opens another one.
import React from 'react';
import { Box, LinearProgress, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { holdUnsaved } from '../../lib/unsavedPage';
import { loadPercent } from './parameterLogic';
import type { ModelParameter, ParameterGraph } from './parameterLogic';

const EDITOR = '/cad-editor/0.75.0/';
type SolidCraft = { request(method: string, params?: Record<string, unknown>): Promise<any>; execute(command: string, params?: Record<string, unknown>): Promise<any> };
type EditorWindow = Window & typeof globalThis & { solidcraft?: SolidCraft };
/** What the part is doing while it covers the editor; each is shown with its own time. */
export type Stage = 'downloading' | 'starting' | 'opening' | 'rebuilding' | 'saving';
/** `pending`: somebody touched the editor and it is not known yet whether the design changed. */
export type EditorState = { phase: 'idle' | 'opening' | 'ready'; busy: boolean; pending: boolean };
/** A design as text, or an original file which the editor fetches itself: `link` gives a fresh address each time it is asked. */
export type LoadedDesign = { title: string; version: string } & ({ text: string } | { link: () => Promise<string> });
export type OpenWish = { version?: string } | null;

export interface SolidCraftEditorHandle {
  /** Hands the design to `save` and tells the editor that it is stored.  Rejects when it was not. */
  save(note: string): Promise<void>;
  /** The design as it stands now, also without any right to save. */
  exportText(): Promise<string>;
  /** `parameters.change` of the editor: `{name, expression}` or `{changes: {name: expression}}`. */
  change(params: Record<string, unknown>): Promise<void>;
  /** A job of the page behind the same cover. */
  during(stage: Stage, job: () => Promise<void>): Promise<void>;
}

interface Props {
  open: OpenWish;
  load: (version?: string) => Promise<LoadedDesign>;
  save: (text: string, basedOn: string, note: string) => Promise<{ version: string }>;
  /** may change the design at all / may store it now */
  canEdit: boolean;
  canSave: boolean;
  /** the page itself holds something unsaved (a number typed and not applied yet) */
  unsaved?: boolean;
  onChanged?: (dirty: boolean) => void;
  onState?: (state: EditorState) => void;
  onParameters?: (parameters: ModelParameter[], graph: ParameterGraph) => void;
  onError?: (message: string) => void;
}

const message = (error: unknown) => error instanceof Error ? error.message : String(error);
const revisionKey = (reply: any) => `${reply?.document_id ?? ''}:${reply?.revision ?? ''}`;
const wait = (ms: number) => new Promise<void>((resolve) => window.setTimeout(resolve, ms));
const hasErrors = (raw: unknown) => typeof raw === 'number' ? raw > 0 : Array.isArray(raw) ? raw.length > 0 : !!raw && typeof raw === 'object' && Object.keys(raw).length > 0;

/** The editor needs a computer with a graphics card in the browser. */
export function editorSupported(): boolean {
  if (/Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent) || window.matchMedia('(pointer: coarse)').matches) return false;
  if ('gpu' in navigator) return true;
  try { return !!document.createElement('canvas').getContext('webgl2'); } catch { return false; }
}

const SolidCraftEditor = React.forwardRef<SolidCraftEditorHandle, Props>(function SolidCraftEditor(props, ref) {
  const { open, onChanged, onState } = props;
  const { t } = useTranslation('admin');
  const tr = (key: string) => t(`cadEditor.${key}`);
  const page = React.useRef(props);
  page.current = props;
  const frame = React.useRef<HTMLIFrameElement>(null);
  const busyRef = React.useRef(false);
  const generation = React.useRef(0);
  const design = React.useRef<LoadedDesign | null>(null);
  const basedOn = React.useRef('');
  const savedRevision = React.useRef('');
  const lastObservedRevision = React.useRef('');
  const stageStarted = React.useRef(Date.now());
  const fileUrl = React.useRef('');
  const guardRelease = React.useRef<null | (() => void)>(null);
  const unbindFrame = React.useRef<null | (() => void)>(null);
  const [frameSrc, setFrameSrc] = React.useState('');
  const [frameKey, setFrameKey] = React.useState(0);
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
  const bindFrame = () => {
    unbind();
    const doc = frame.current?.contentDocument;
    if (!doc) return;
    const mark = () => { ensureGuard(); setPending(true); };
    doc.addEventListener('pointerdown', mark, true);
    doc.addEventListener('keydown', mark, true);
    unbindFrame.current = () => { doc.removeEventListener('pointerdown', mark, true); doc.removeEventListener('keydown', mark, true); };
  };
  const shut = () => { setPhase('idle'); setFrameSrc(''); };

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
  const refresh = async (sdk: SolidCraft, still: number) => {
    const [listed, used] = await Promise.all([sdk.execute('parameters.list'), sdk.execute('parameters.graph')]);
    if (generation.current !== still) return;
    page.current.onParameters?.(Array.isArray(listed?.parameters) ? listed.parameters : [], used ?? {});
  };
  /** One job at a time; an answer that comes after another design was opened counts for nothing.  Rejects with the reason. */
  const guarded = async (job: (still: number) => Promise<void>, doing: Stage = 'rebuilding') => {
    // The look at the revision every 5 s holds the editor for a moment: a wish of the person waits for it and is never dropped.
    for (const until = Date.now() + 10_000; busyRef.current;) {
      if (Date.now() > until) throw new Error(tr('notReady'));
      await wait(50);
    }
    busyRef.current = true;
    ensureGuard();
    enter(doing); setBusy(true);
    const still = generation.current;
    try {
      await new Promise<void>((resolve) => window.requestAnimationFrame(() => window.requestAnimationFrame(() => resolve())));
      await job(still);
    } catch (e) {
      if (generation.current === still) throw e;
    } finally { busyRef.current = false; setBusy(false); }
  };

  const opened = async (sdk: SolidCraft, still: number) => {
    await sdk.request('ui.prefs', { nav: 'solidworks' });
    savedRevision.current = revisionKey(await sdk.request('document.revision'));
    lastObservedRevision.current = savedRevision.current;
    await refresh(sdk, still);
    if (generation.current === still) { setPhase('ready'); setDirty(false); setPending(false); bindFrame(); }
  };
  const importText = async (sdk: SolidCraft, text: string, title: string, still: number) => {
    if (still !== generation.current) return;
    const imported = await sdk.request('document.import', { text, name: title });
    if (hasErrors(imported?.errors)) throw new Error((await engineError(sdk)) || tr('openFailed'));
    if (still === generation.current) await opened(sdk, still);
  };

  // The editor is started once.  An original file (.sc) is named in its address, a design text is handed to it when it runs.
  const onFrameLoad = () => {
    const item = design.current;
    const win = frame.current?.contentWindow as EditorWindow | null;
    if (phase !== 'opening' || !item || !win) return;
    if ('link' in item) {
      // The link in the address lives two minutes, the first download may take longer: the editor gets a fresh one when it asks.
      const first = fileUrl.current;
      const fetchOwn = win.fetch.bind(win);
      win.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = input instanceof win.Request ? input.url : String(input);
        return fetchOwn(url === first ? await item.link() : input, init);
      };
    }
    void guarded(async (still) => {
      const sdk = await waitClient(still);
      if (still !== generation.current) return;
      enter('opening');
      if ('text' in item) { await importText(sdk, item.text, item.title, still); return; }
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
    }, win.navigator.serviceWorker?.controller ? 'starting' : 'downloading')
      .catch((e) => { shut(); page.current.onError?.(message(e)); });
  };

  const start = (version?: string) => {
    releaseGuard();
    void guarded(async (before) => {
      const next = await page.current.load(version);
      if (before !== generation.current) return;
      generation.current += 1;
      const still = generation.current;
      unbind();
      design.current = next; basedOn.current = next.version;
      savedRevision.current = ''; lastObservedRevision.current = '';
      setDirty(false); setPending(false);
      page.current.onParameters?.([], {});
      try {
        if (phaseRef.current === 'ready' && 'text' in next) {
          // The editor runs already: the design is opened in it, without a new start.
          await importText(client(), next.text, next.title, still);
          return;
        }
        const address = new URL(EDITOR, window.location.origin);
        address.searchParams.set('embed', 'editor');
        if ('link' in next) { fileUrl.current = await next.link(); address.searchParams.set('open', fileUrl.current); }
        if (still !== generation.current) return;
        setPhase('opening'); setFrameKey((old) => old + 1); setFrameSrc(address.href);
      } catch (e) {
        if (still === generation.current) { shut(); page.current.onError?.(message(e)); }
      }
    }, 'opening').catch((e) => page.current.onError?.(message(e)));
  };

  React.useEffect(() => {
    if (open) { start(open.version); return; }
    generation.current += 1;
    unbind(); setDirty(false); setPending(false); shut();
  }, [open]); // eslint-disable-line react-hooks/exhaustive-deps
  React.useEffect(() => () => { generation.current += 1; unbind(); releaseGuard(); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  React.useEffect(() => { onChanged?.(dirty); }, [dirty]); // eslint-disable-line react-hooks/exhaustive-deps
  React.useEffect(() => { onState?.({ phase, busy, pending }); }, [phase, busy, pending]); // eslint-disable-line react-hooks/exhaustive-deps
  React.useEffect(() => {
    if (dirty || props.unsaved || busy || pending || phase === 'opening') ensureGuard();
    else releaseGuard();
  }, [dirty, props.unsaved, busy, pending, phase, t]); // eslint-disable-line react-hooks/exhaustive-deps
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
          if (key === savedRevision.current) setPending(false);
        }).catch((e) => { if (still === generation.current) page.current.onError?.(message(e)); })
          .finally(() => { busyRef.current = false; });
      } catch { busyRef.current = false; }
    }, 5000);
    return () => window.clearInterval(poll);
  }, [phase]); // eslint-disable-line react-hooks/exhaustive-deps
  React.useEffect(() => {
    if (!busy && phase !== 'opening') return;
    const timer = window.setInterval(() => setSeconds(Math.floor((Date.now() - stageStarted.current) / 1000)), 250);
    return () => window.clearInterval(timer);
  }, [busy, phase]);

  const exported = async () => {
    const reply = await client().request('document.export');
    if (reply?.format !== 'json' || typeof reply.text !== 'string') throw new Error(tr('exportFailed'));
    return reply;
  };
  React.useImperativeHandle(ref, () => ({
    save: (note) => guarded(async (still) => {
      if (!page.current.canEdit || !page.current.canSave) throw new Error(tr('noRight'));
      const reply = await exported();
      const result = await page.current.save(reply.text, basedOn.current, note);
      if (still !== generation.current) return;
      basedOn.current = result.version;
      await client().request('document.saved', { revision: reply.revision });
      savedRevision.current = revisionKey(reply);
      lastObservedRevision.current = savedRevision.current;
      setDirty(false); setPending(false);
    }, 'saving'),
    exportText: async () => (await exported()).text,
    change: (params) => guarded(async (still) => {
      if (!page.current.canEdit) throw new Error(tr('noRight'));
      const sdk = client();
      await sdk.execute('parameters.change', params);
      if (still !== generation.current) return;
      setDirty(true);
      await refresh(sdk, still);
    }),
    during: (doing, job) => guarded(() => job(), doing),
  }));

  return <Box sx={{ width: '100%', height: '100%', position: 'relative' }}>
    {frameSrc && <iframe key={frameKey} ref={frame} src={frameSrc} title={tr('title')} onLoad={onFrameLoad} style={{ width: '100%', height: '100%', border: 0 }} />}
    {(busy || phase === 'opening') && <Box sx={{ position: 'absolute', inset: 0, bgcolor: 'rgba(0,0,0,.7)', color: 'white', p: 2, zIndex: 2 }}>
      <Typography>{tr(`stage.${stage}`)}{percent === null ? '' : ` ${percent}%`} {seconds}s</Typography>
      <LinearProgress variant={percent === null ? 'indeterminate' : 'determinate'} value={percent ?? 0} />
    </Box>}
  </Box>;
});

export default SolidCraftEditor;
