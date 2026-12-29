export type PackedFrameTransportOptions = {
  frame: HTMLIFrameElement;
  address: string;
  bytes: Promise<Uint8Array>;
  isCurrent?: () => boolean;
  onFailure?: (error: unknown) => void;
  expectedFrameURL?: string;
  poll?: (callback: () => void, delay: number) => ReturnType<typeof setTimeout>;
  clearPoll?: (timer: ReturnType<typeof setTimeout>) => void;
  timeoutMs?: number;
};

/** Installs a narrow, realm-correct fetch bridge before the packed bytes arrive. */
export function installPackedFrameTransport(options: PackedFrameTransportOptions): () => void {
  const { frame, address } = options;
  const poll = options.poll ?? ((callback, delay) => setTimeout(callback, delay));
  const clearPoll = options.clearPoll ?? ((timer) => clearTimeout(timer));
  let disposed = false;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let original: typeof fetch | undefined;
  let ownerWindow: (Window & typeof globalThis) | undefined;
  let failureSent = false;
  const started = Date.now();
  const current = () => !disposed && (options.isCurrent?.() ?? true);
  const fail = (error: unknown) => {
    if (!failureSent) { failureSent = true; options.onFailure?.(error); }
  };
  const stop = () => { if (timer !== undefined) { clearPoll(timer); timer = undefined; } };
  const restore = () => {
    try { if (ownerWindow && original && ownerWindow.fetch === wrappedFetch) ownerWindow.fetch = original; } catch { /* detached frame */ }
  };
  const failAndRestore = (error: unknown) => { if (current()) fail(error); restore(); stop(); };

  const bytesPromise: Promise<Uint8Array> = Promise.resolve(options.bytes);
  // The download starts in parallel with frame startup; consume rejection now.
  void bytesPromise.catch(error => { if (current()) fail(error); });
  const wrappedFetch = function(this: Window, input: RequestInfo | URL, ...args: any[]): Promise<Response> {
    const requestURL = typeof input === 'string' ? input :
      (typeof (input as any)?.href === 'string' ? (input as any).href : (input as Request).url);
    if (requestURL !== address) return original!.apply(this, [input, ...args] as any);
    if (!current()) return Promise.reject(new Error('packed frame transport is stale'));
    const target = ownerWindow!;
    return bytesPromise.then((data) => {
      if (!current() || ownerWindow !== target) throw new Error('packed frame transport is stale');
      const response = new target.Response(new target.Uint8Array(data), { status: 200 });
      Object.defineProperty(response, 'url', { value: address });
      return response;
    }).catch((error) => { if (current()) fail(error); throw error; });
  } as typeof fetch;

  const install = () => {
    if (!current()) return;
    if (Date.now() - started >= (options.timeoutMs ?? 10000)) {
      failAndRestore(new Error('packed frame window timeout')); return;
    }
    let win: (Window & typeof globalThis) | null = null;
    let href = '';
    try { win = frame.contentWindow as Window & typeof globalThis; href = win?.location?.href ?? ''; } catch { /* cross-origin window is not usable */ }
    const expected = options.expectedFrameURL;
    if (!win || !href || href === 'about:blank' || (expected && href !== expected)) {
      timer = poll(install, 50); return;
    }
    try {
      const previous = win.fetch;
      if (typeof previous !== 'function') throw new Error('packed frame fetch unavailable');
      win.fetch = wrappedFetch;
      original = previous;
      ownerWindow = win;
    } catch (error) { failAndRestore(error); return; }
    stop();
  };
  install();
  return () => {
    disposed = true; stop(); restore();
  };
}
