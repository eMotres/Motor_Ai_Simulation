import * as React from 'react';
import { Box } from '@mui/material';
import SolidCraftEditor from './SolidCraftEditor';
import type { SolidCraftEditorHandle, SolidCraftEditorProps } from './SolidCraftEditor';
import { createEditorController, guardLeaseCall } from './persistentEditorController';
import { installPackedSessionSync } from '../../lib/localAuth';
import type { EditorLease } from './persistentEditorController';

type EditorProps = Omit<SolidCraftEditorProps, 'retainFrameOnClose'>;
type Slot = { owner: string; generation: number; props: React.MutableRefObject<EditorProps>; onHandle: React.MutableRefObject<((handle: SolidCraftEditorHandle | null) => void) | undefined> };
type Picture = { owner: string | null; generation: number; props: EditorProps | null; rect: DOMRect | null; clip: string; engineEpoch: number; ready: boolean };

function clippedToSlot(node: HTMLElement, rect: DOMRect): string {
  let top = 0, left = 0, right = window.innerWidth, bottom = window.innerHeight;
  for (let parent = node.parentElement; parent; parent = parent.parentElement) {
    const style = window.getComputedStyle(parent);
    if (!/(auto|scroll|hidden|clip)/.test(`${style.overflow} ${style.overflowX} ${style.overflowY}`)) continue;
    const box = parent.getBoundingClientRect();
    top = Math.max(top, box.top); left = Math.max(left, box.left);
    right = Math.min(right, box.right); bottom = Math.min(bottom, box.bottom);
  }
  return `inset(${Math.max(0, top - rect.top)}px ${Math.max(0, rect.right - right)}px ${Math.max(0, rect.bottom - bottom)}px ${Math.max(0, left - rect.left)}px)`;
}

let liveHost: { release(): Promise<boolean>; reset(): Promise<boolean> } | null = null;
/** App calls this after its unsaved dialog and before changing route or account. */
export const releasePersistentEditor = (): Promise<boolean> => liveHost?.release() ?? Promise.resolve(true);
/** Account changes clear the former account's document from the retained iframe. */
export const resetPersistentEditor = (): Promise<boolean> => liveHost?.reset() ?? Promise.resolve(true);

function makeHost() {
  let picture: Picture = { owner: null, generation: 0, props: null, rect: null, clip: 'none', engineEpoch: 0, ready: false };
  let slot: Slot | null = null;
  let engine: SolidCraftEditorHandle | null = null;
  let handle: SolidCraftEditorHandle | null = null;
  const listeners = new Set<() => void>();
  const emit = () => { for (const listener of listeners) listener(); };
  const controller = createEditorController((owner, generation) => {
    if (slot && (slot.owner !== owner || slot.generation !== generation)) { slot.onHandle.current?.(null); slot = null; handle = null; }
    picture = { ...picture, owner, generation, props: null, rect: owner ? picture.rect : null, ready: false };
    emit();
  });
  const publish = (next: Slot, rect: DOMRect | null, clip: string) => {
    if (controller.current().owner !== next.owner || controller.current().generation !== next.generation) return;
    const props = next.props.current;
    const newOwner = slot?.owner !== next.owner || slot.generation !== next.generation;
    if (newOwner) {
      slot?.onHandle.current?.(null);
      const owner = next.owner, generation = next.generation;
      const checked = <T,>(job: (editor: SolidCraftEditorHandle) => Promise<T>): Promise<T> => guardLeaseCall(
        () => controller.current().owner === owner && controller.current().generation === generation && !!engine,
        () => job(engine!),
      );
      handle = {
        save: (note) => checked((editor) => editor.save(note)),
        exportText: () => checked((editor) => editor.exportText()),
        verifyChanges: () => checked((editor) => editor.verifyChanges()),
        change: (params) => checked((editor) => editor.change(params)),
        section: () => checked((editor) => editor.section()),
        during: (stage, job) => checked((editor) => editor.during(stage, job)),
      };
    }
    slot = next;
    if (newOwner) next.onHandle.current?.(engine ? handle : null);
    if (!newOwner && picture.props?.open === props.open && picture.props?.canEdit === props.canEdit && picture.props?.canSave === props.canSave && picture.props?.look === props.look && picture.props?.unsaved === props.unsaved &&
      picture.rect?.x === rect?.x && picture.rect?.y === rect?.y && picture.rect?.width === rect?.width && picture.rect?.height === rect?.height && picture.clip === clip) return;
    picture = { ...picture, owner: next.owner, generation: next.generation, props: { ...props }, rect, clip };
    emit();
  };
  return {
    controller, publish,
    current: () => picture,
    subscribe: (listener: () => void) => { listeners.add(listener); return () => { listeners.delete(listener); }; },
    handle: (next: SolidCraftEditorHandle | null) => { engine = next; slot?.onHandle.current?.(next ? handle : null); },
    props: (owner: string, generation: number) => {
      if (slot?.owner !== owner || slot.generation !== generation || controller.current().owner !== owner || controller.current().generation !== generation) throw new Error('Editor owner changed');
      return slot.props.current;
    },
    ready: (owner: string | null, generation: number) => { if (owner && picture.owner === owner && picture.generation === generation && !picture.ready) { picture = { ...picture, ready: true }; emit(); } },
    release: () => controller.releaseCurrent(true),
    reset: async () => { controller.forceReset(); picture = { ...picture, owner: null, props: null, rect: null, clip: 'none', ready: false, engineEpoch: picture.engineEpoch + 1 }; emit(); return true; },
  };
}
type Host = ReturnType<typeof makeHost>;
const Context = React.createContext<Host | null>(null);

/** Mounted once above all route and tab pages. The iframe never changes DOM parent. */
export function PersistentEditorHostProvider({ children, accountReady = true }: React.PropsWithChildren<{ accountReady?: boolean }>) {
  const host = React.useMemo(makeHost, []);
  const picture = React.useSyncExternalStore(host.subscribe, host.current, host.current);
  React.useEffect(() => { liveHost = host; return () => { if (liveHost === host) liveHost = null; }; }, [host]);
  React.useEffect(() => { const clear = () => { void host.reset(); }; const stop = installPackedSessionSync(clear);
    window.addEventListener('packed-session-changed', clear);
    return () => { stop(); window.removeEventListener('packed-session-changed', clear); }; }, [host]);
  const p = picture.props;
  const active = accountReady && !!picture.owner && picture.ready && !!picture.rect && picture.rect.width > 0 && picture.rect.height > 0;
  const owner = picture.owner;
  const generation = picture.generation;
  const guarded = <K extends keyof EditorProps>(key: K) => async (...args: any[]) => {
    let current: EditorProps;
    try { current = host.props(owner!, generation); } catch (error) { if (key === 'load' || key === 'save') throw error; return; }
    const callback = current[key] as (...values: any[]) => any;
    const result = await callback?.(...args);
    if ((key === 'load' || key === 'save') && host.controller.current().generation !== generation) throw new Error('Editor owner changed');
    if (key === 'onOrigin') host.ready(owner, generation);
    return result;
  };
  return <Context.Provider value={host}>
    {children}
    <Box data-testid="persistent-cad-host" aria-hidden={!active} sx={{ position: 'fixed', zIndex: 1200, top: picture.rect?.top ?? 0, left: picture.rect?.left ?? 0,
      width: picture.rect?.width ?? 0, height: picture.rect?.height ?? 0, clipPath: picture.clip, visibility: active ? 'visible' : 'hidden', pointerEvents: active ? 'auto' : 'none' }}>
      <SolidCraftEditor key={picture.engineEpoch} ref={host.handle} open={p?.open ?? null} load={guarded('load')} save={guarded('save')}
        canEdit={active && !!p?.canEdit} canSave={active && !!p?.canSave} look={active && !!p?.look} unsaved={active && !!p?.unsaved}
        onChanged={guarded('onChanged')} onOrigin={guarded('onOrigin')} onState={guarded('onState')}
        onParameters={guarded('onParameters')} onError={guarded('onError')} retainFrameOnClose ownershipEpoch={generation} />
    </Box>
  </Context.Provider>;
}

/** A page reserves space; the permanent host measures it and floats the one editor over that space. */
export function usePersistentEditorSlot(owner: string, props: EditorProps, beforeRelease: (confirmed: boolean) => boolean | Promise<boolean>, onHandle?: (handle: SolidCraftEditorHandle | null) => void) {
  const host = React.useContext(Context);
  if (!host) throw new Error('PersistentEditorHostProvider is required');
  const marker = React.useRef<HTMLDivElement | null>(null);
  const latest = React.useMemo(() => ({ current: props }), [owner]);
  latest.current = props;
  const releaseRef = React.useMemo(() => ({ current: beforeRelease }), [owner]);
  releaseRef.current = beforeRelease;
  const handleRef = React.useMemo(() => ({ current: onHandle }), [owner]);
  handleRef.current = onHandle;
  const lease = React.useRef<EditorLease | null>(null);
  const publish = React.useCallback(() => {
    const node = marker.current;
    const mine = lease.current;
    if (!node || !mine) return;
    const rect = node.getBoundingClientRect();
    const visible = node.getClientRects().length > 0 && rect.width > 0 && rect.height > 0;
    host.publish({ owner: mine.owner, generation: mine.generation, props: latest, onHandle: handleRef }, visible ? rect : null, visible ? clippedToSlot(node, rect) : 'none');
  }, [host, latest, handleRef]);
  React.useLayoutEffect(() => { publish(); });
  React.useEffect(() => {
    let live = true;
    let wasVisible = false;
    const acquire = async () => {
      if (!owner || !marker.current || marker.current.getClientRects().length === 0 || lease.current) return;
      const mine = await host.controller.acquire(owner, (confirmed) => releaseRef.current(confirmed));
      if (!mine) return;
      if (!live) { await mine.release(); return; }
      lease.current = mine;
      publish();
    };
    void acquire();
    const resize = new ResizeObserver(() => {
      const visible = !!marker.current?.getClientRects().length;
      if (!visible && lease.current) { const mine = lease.current; lease.current = null; void mine.release(); }
      if (visible && !wasVisible) void acquire();
      wasVisible = visible;
      publish();
    });
    if (marker.current) resize.observe(marker.current);
    const unsubscribe = host.subscribe(() => {
      if (lease.current && host.controller.current().generation !== lease.current.generation) lease.current = null;
    });
    window.addEventListener('scroll', publish, true);
    window.addEventListener('resize', publish);
    return () => { live = false; resize.disconnect(); unsubscribe(); window.removeEventListener('scroll', publish, true); window.removeEventListener('resize', publish);
      const mine = lease.current; lease.current = null; if (mine) void mine.release(); };
  }, [host, owner, publish]);
  return { slotRef: marker };
}
