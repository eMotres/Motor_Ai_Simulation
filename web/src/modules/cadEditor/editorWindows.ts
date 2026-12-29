/** The windows of this browser that hold a started editor.  Each takes 1-2 GB, so with two of them open every window keeps only the design it shows.
 *
 *  A window holds a shared lock of its own as long as an editor runs in it: the browser gives the lock back when the window closes or crashes, and
 *  the list of locks is right also when timers sleep in a hidden window.  The channel only tells the others to look now. */
const NAME = 'motres-cad-editor-window';
const LOOK_MS = 30_000;

type Locks = Pick<LockManager, 'request' | 'query'>;
type Channel = { postMessage: (data: unknown) => void; close: () => void; onmessage: ((event: MessageEvent) => void) | null };

/** How many other windows run an editor; none where the browser does not tell. */
export async function otherEditorWindows(own: string, locks: Pick<Locks, 'query'> | undefined = globalThis.navigator?.locks): Promise<number> {
  try {
    const held = (await locks?.query())?.held ?? [];
    return new Set(held.map((lock) => lock.name ?? '').filter((name) => name.startsWith(`${NAME}:`) && name !== `${NAME}:${own}`)).size;
  } catch { return 0; }
}

export function watchEditorWindows(onOthers: (count: number) => void, parts: { locks?: Locks; channel?: () => Channel; id?: string } = {}) {
  const locks = parts.locks ?? globalThis.navigator?.locks;
  const id = parts.id ?? `${Date.now().toString(36)}${Math.random().toString(36).slice(2)}`;
  let channel: Channel | null = null;
  try { channel = parts.channel ? parts.channel() : new BroadcastChannel(NAME); } catch { /* the timer looks as well */ }
  let release: (() => void) | null = null;
  let live = true;
  const look = async () => { const count = await otherEditorWindows(id, locks); if (live) onOthers(count); };
  const tell = () => { try { channel?.postMessage('changed'); } catch { /* closed */ } };
  if (channel) channel.onmessage = () => { void look(); };
  const timer = setInterval(() => { void look(); }, LOOK_MS);
  (timer as unknown as { unref?: () => void }).unref?.();
  return {
    look,
    /** An editor runs in this window, or none any more. */
    running(on: boolean) {
      if (!on) { release?.(); release = null; tell(); return; }
      if (release || !locks) return;
      const ended = new Promise<void>((resolve) => { release = resolve; });
      // The others look only when the lock is really held.
      void Promise.resolve(locks.request(`${NAME}:${id}`, { mode: 'shared' }, () => { tell(); void look(); return ended; })).catch(() => undefined);
    },
    stop() { live = false; clearInterval(timer); release?.(); release = null; tell(); channel?.close(); },
  };
}
