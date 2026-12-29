/** Verified packed bytes only. A fresh server ticket is required before every cache read. */
export type PackedTicket = { path: string; packed_sha256: string };

type Store = Pick<CacheStorage, 'open'>;
type CacheLock = <T>(work: () => Promise<T>) => Promise<T>;
type Options = {
  cacheStorage?: Store;
  fetcher?: typeof fetch;
  sha256?: (bytes: Uint8Array) => Promise<string>;
  accountIdentity: () => string;
  withLock?: CacheLock;
  maxFiles?: number;
  maxBytes?: number;
};

const NAME = 'packed-cad-v2';
const ORIGIN = 'https://packed-cache.invalid';
const ITEM = `${ORIGIN}/item/`;
const ACCOUNT = `${ORIGIN}/account/`;
const HEX = /^[0-9a-f]{64}$/;
const encoder = new TextEncoder();
const ownedBuffer = (bytes: Uint8Array): ArrayBuffer => { const copy = new Uint8Array(bytes.byteLength); copy.set(bytes); return copy.buffer; };

const digest = async (bytes: Uint8Array): Promise<string> => {
  const hash = await crypto.subtle.digest('SHA-256', ownedBuffer(bytes));
  return Array.from(new Uint8Array(hash), (byte) => byte.toString(16).padStart(2, '0')).join('');
};

/** Without Web Locks, mutations are serialized within this instance only. */
function browserLock<T>(work: () => Promise<T>): Promise<T> {
  if (typeof navigator !== 'undefined' && navigator.locks?.request) return navigator.locks.request(NAME, work);
  return work();
}

export function createPackedCache(options: Options) {
  const storage = options.cacheStorage ?? (typeof caches !== 'undefined' ? caches : undefined);
  const fetcher = options.fetcher ?? fetch;
  const sha256 = options.sha256 ?? digest;
  const withLock = options.withLock ?? browserLock;
  const maxFiles = options.maxFiles ?? 8;
  const maxBytes = options.maxBytes ?? 150_000_000;
  let account = options.accountIdentity();
  let epoch = 0;
  let mutation = Promise.resolve();

  const current = (owner: string, generation: number) => {
    if (account !== owner || epoch !== generation || options.accountIdentity() !== owner) throw new Error('account changed');
  };
  const serial = <T>(work: () => Promise<T>): Promise<T> => {
    const next = mutation.then(() => withLock(work), () => withLock(work));
    mutation = next.then(() => undefined, () => undefined);
    return next;
  };
  const clear = async () => {
    if (!storage) return;
    try { await serial(async () => {
      const cache = await storage.open(NAME);
      for (const key of await cache.keys()) await cache.delete(key);
    }); } catch { /* Cache Storage unavailable: network remains usable */ }
  };
  const reset = async () => {
    account = options.accountIdentity();
    epoch += 1;
    await clear();
  };
  const prepare = async (owner: string, generation: number, marker: string) => {
    if (!storage) return false;
    try {
      await serial(async () => {
        current(owner, generation);
        const cache = await storage.open(NAME);
        current(owner, generation);
        const keys = await cache.keys();
        if (keys.some((key) => key.url.startsWith(ACCOUNT) && key.url !== ACCOUNT + marker) ||
            !keys.some((key) => key.url === ACCOUNT + marker)) {
          for (const key of keys) await cache.delete(key);
          current(owner, generation);
          await cache.put(ACCOUNT + marker, new Response(''));
        }
      });
      return true;
    } catch { current(owner, generation); return false; }
  };

  async function open(askFreshTicket: () => Promise<PackedTicket>): Promise<Uint8Array> {
    const requestedBy = options.accountIdentity();
    const started = epoch;
    const ticket = await askFreshTicket(); // authorization happens before any lookup of model bytes
    if (options.accountIdentity() !== requestedBy || started !== epoch) throw new Error('account changed');
    if (!ticket || typeof ticket.path !== 'string' || !ticket.path.startsWith('/api/') ||
        typeof ticket.packed_sha256 !== 'string' || !HEX.test(ticket.packed_sha256)) throw new Error('invalid packed ticket');
    if (account !== requestedBy) await reset();
    const generation = epoch;
    current(requestedBy, generation);
    const marker = await sha256(encoder.encode(requestedBy));
    current(requestedBy, generation);
    if (!HEX.test(marker)) throw new Error('invalid account digest');
    const ready = await prepare(requestedBy, generation, marker);
    current(requestedBy, generation);
    if (ready && storage) {
      try {
        const cache = await storage.open(NAME);
        current(requestedBy, generation);
        const hit = await cache.match(ITEM + ticket.packed_sha256);
        if (hit) {
          const bytes = new Uint8Array(await hit.arrayBuffer());
          current(requestedBy, generation);
          if (await sha256(bytes) === ticket.packed_sha256) { current(requestedBy, generation); return bytes; }
          await serial(async () => { current(requestedBy, generation); await cache.delete(ITEM + ticket.packed_sha256); });
        }
      } catch { current(requestedBy, generation); /* verified network fallback */ }
    }
    const response = await fetcher(ticket.path, { credentials: 'same-origin' });
    if (!response.ok) throw new Error(`packed download failed: ${response.status}`);
    const bytes = new Uint8Array(await response.arrayBuffer());
    current(requestedBy, generation);
    if (await sha256(bytes) !== ticket.packed_sha256) throw new Error('packed hash mismatch');
    current(requestedBy, generation);
    if (ready && storage && bytes.byteLength <= maxBytes && maxFiles > 0) {
      try { await serial(async () => {
        current(requestedBy, generation);
        const cache = await storage.open(NAME);
        current(requestedBy, generation);
        const keys = await cache.keys();
        if (!keys.some((key) => key.url === ACCOUNT + marker)) return; // another account reset this cache
        if (await cache.match(ITEM + ticket.packed_sha256)) return; // a hit never becomes the newest FIFO entry
        const items = keys.filter((key) => key.url.startsWith(ITEM));
        const sizes: number[] = [];
        for (const key of items) sizes.push((await (await cache.match(key))?.arrayBuffer())?.byteLength ?? 0);
        let total = sizes.reduce((sum, size) => sum + size, 0);
        while (items.length >= maxFiles || total + bytes.byteLength > maxBytes) {
          const oldest = items.shift(); if (!oldest) break;
          total -= sizes.shift() ?? 0;
          await cache.delete(oldest);
        }
        current(requestedBy, generation);
        await cache.put(ITEM + ticket.packed_sha256, new Response(ownedBuffer(bytes)));
      }); } catch { current(requestedBy, generation); /* verified bytes remain usable */ }
    }
    current(requestedBy, generation);
    return bytes;
  }

  return { open, reset };
}
