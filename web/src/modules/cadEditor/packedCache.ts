import { readSessionIdentity, shouldResetPackedSession } from './packedSession.ts';

export type PackedTicket = { path: string; packed_sha256: string; packed_size?: number };
type Store = Pick<CacheStorage, 'open'>;
type Lock = <T>(work: () => Promise<T>) => Promise<T>;
type Options = {
  cacheStorage?: Store;
  fetcher?: typeof fetch;
  sha256?: (bytes: Uint8Array) => Promise<string>;
  accountIdentity: () => string;
  withLock?: Lock;
  maxBytes?: number;
  maxFiles?: number;
};
const NAME = 'packed-cad-v3';
const ORIGIN = 'https://packed-cache.invalid/';
const ITEM = ORIGIN + 'item/';
const OWNER = ORIGIN + 'owner/';
const HEX = /^[0-9a-f]{64}$/;
function copy(bytes: Uint8Array): ArrayBuffer {
  const result = new Uint8Array(bytes.length);
  result.set(bytes);
  return result.buffer;
}
async function digest(bytes: Uint8Array): Promise<string> {
  const data = new Uint8Array(await crypto.subtle.digest('SHA-256', copy(bytes)));
  return Array.from(data, x => x.toString(16).padStart(2, '0')).join('');
}
const browserLock: Lock = work =>
  typeof navigator !== 'undefined' && navigator.locks?.request
    ? (navigator.locks.request(NAME, work) as ReturnType<typeof work>)
    : Promise.reject(new Error('Web Locks unavailable'));
const changed = () => new Error('account changed');

export function createPackedCache(o: Options) {
  const storage = o.cacheStorage ?? (typeof caches === 'undefined' ? undefined : caches);
  const fetcher = o.fetcher ?? fetch;
  const sha256 = o.sha256 ?? digest;
  const withLock = o.withLock ?? browserLock;
  const maxBytes = o.maxBytes ?? 1_500_000_000;
  const maxFiles = o.maxFiles ?? Infinity;
  let identity = o.accountIdentity();
  let epoch = 0;
  let mutation: Promise<void> = Promise.resolve();
  const downloads = new Map<string, Promise<Uint8Array>>();
  const known = new Map<string, string>();

  function current(owner: string, generation: number): void {
    if (owner !== identity || generation !== epoch || o.accountIdentity() !== owner) throw changed();
  }
  function serial<T>(work: () => Promise<T>): Promise<T> {
    const next = mutation.then(() => withLock(work), () => withLock(work));
    mutation = next.then(() => undefined, () => undefined);
    return next;
  }
  async function clear(): Promise<void> {
    if (!storage) return;
    const work = async () => {
      const cache = await storage.open(NAME);
      for (const key of await cache.keys()) await cache.delete(key);
    };
    try { await serial(work); }
    catch { try { await work(); } catch { /* unavailable storage */ } }
  }
  function reset(): Promise<void> {
    identity = o.accountIdentity();
    epoch++;
    known.clear();
    downloads.clear();
    try { window.dispatchEvent(new CustomEvent('packed-cache-reset')); } catch { /* no window */ }
    return clear();
  }
  function checkIdentity(): void {
    if (identity !== o.accountIdentity()) void reset();
  }
  async function removeHash(hash: string, owner: string, generation: number): Promise<void> {
    if (!storage || !HEX.test(hash)) return;
    try {
      await serial(async () => {
        current(owner, generation);
        await (await storage.open(NAME)).delete(ITEM + hash);
      });
    } catch { current(owner, generation); }
  }
  async function evict(key: string): Promise<void> {
    checkIdentity();
    const owner = identity, generation = epoch, hash = known.get(key);
    known.delete(key);
    if (hash) await removeHash(hash, owner, generation);
    else await clear();
  }
  async function preparePacked<T extends PackedTicket>(key: string, ask: () => Promise<T>, options?: { missingIsUnready?: boolean }): Promise<{ ticket: T; bytes: () => Promise<Uint8Array> }> {
    checkIdentity();
    const owner = identity;
    const generation = epoch;
    let ticket: T;
    try { ticket = await ask(); }
    catch (error) {
      current(owner, generation);
      // An absent, not-yet-built artifact has no cached association to revoke.
      if (!options?.missingIsUnready || known.has(key) || (error as { status?: number })?.status !== 404) await evict(key);
      throw error;
    }
    current(owner, generation);
    if (!ticket || typeof ticket.path !== 'string' || !ticket.path.startsWith('/api/') ||
        typeof ticket.packed_sha256 !== 'string' || !HEX.test(ticket.packed_sha256)) {
      await evict(key);
      throw new Error('invalid packed ticket');
    }
    let ownerHash = '';
    try { ownerHash = await sha256(new TextEncoder().encode(owner)); }
    catch { current(owner, generation); /* continue with verified network, without persistence */ }
    current(owner, generation);
    const marker = HEX.test(ownerHash) ? OWNER + ownerHash : '';
    let ready = false;
    if (storage && marker) try {
      await serial(async () => {
        current(owner, generation);
        const cache = await storage.open(NAME);
        const keys = await cache.keys();
        const markers = keys.filter(k => k.url.startsWith(OWNER));
        if (markers.length !== 1 || markers[0].url !== marker) {
          for (const key of keys) await cache.delete(key);
          current(owner, generation);
          await cache.put(marker, new Response(''));
        }
      });
      ready = true;
    } catch { current(owner, generation); }
    known.set(key, ticket.packed_sha256);
    let memo: Promise<Uint8Array> | undefined;
    const bytes = () => memo ??= (async () => {
      current(owner, generation);
      const hash = ticket.packed_sha256;
      if (ready && storage) try {
        const cache = await storage.open(NAME);
        const hit = await cache.match(ITEM + hash);
        if (hit) {
          const result = new Uint8Array(await hit.arrayBuffer());
          current(owner, generation);
          if (await sha256(result) === hash) {
            current(owner, generation);
            return result;
          }
          await removeHash(hash, owner, generation);
        }
      } catch { current(owner, generation); }
      let download = downloads.get(hash);
      if (!download) {
        download = (async () => {
          const response = await fetcher(ticket.path, { credentials: 'same-origin' });
          if (!response.ok) throw new Error(`packed download failed: ${response.status}`);
          const result = new Uint8Array(await response.arrayBuffer());
          current(owner, generation);
          if (await sha256(result) !== hash) throw new Error('packed hash mismatch');
          current(owner, generation);
          if (ready && storage && result.byteLength <= maxBytes && maxFiles > 0) try {
            await serial(async () => {
              current(owner, generation);
              const cache = await storage.open(NAME);
              if (!(await cache.match(marker)) || await cache.match(ITEM + hash)) return;
              const entries: { key: Request; size: number }[] = [];
              for (const key of await cache.keys()) {
                if (!key.url.startsWith(ITEM)) continue;
                const cached = await cache.match(key); if (!cached) continue;
                const header = cached.headers.get('x-packed-size');
                const declaredSize = header === null ? NaN : Number(header);
                const size = Number.isSafeInteger(declaredSize) && declaredSize >= 0
                  ? declaredSize : (await cached.arrayBuffer()).byteLength;
                entries.push({ key, size });
              }
              let total = entries.reduce((sum, entry) => sum + entry.size, 0);
              while (entries.length >= maxFiles || total + result.byteLength > maxBytes) {
                const oldest = entries.shift();
                if (!oldest) return;
                await cache.delete(oldest.key);
                total -= oldest.size;
              }
              current(owner, generation);
              await cache.put(ITEM + hash, new Response(copy(result), {
                headers: { 'x-packed-size': String(result.byteLength) },
              }));
              current(owner, generation);
            });
          } catch { current(owner, generation); }
          return result;
        })();
        downloads.set(hash, download);
        void download.finally(() => {
          if (downloads.get(hash) === download) downloads.delete(hash);
        }).catch(() => undefined);
      }
      const result = await download;
      current(owner, generation);
      return result;
    })();
    return { ticket, bytes };
  }
  const open = async (ask: () => Promise<PackedTicket>) => (await preparePacked('', ask)).bytes();
  return { preparePacked, open, evict, reset };
}
export const packedCache = createPackedCache({ accountIdentity: readSessionIdentity });
export const preparePacked = packedCache.preparePacked;
try { window.addEventListener('packed-session-changed', () => { void packedCache.reset(); }); } catch { /* no window */ }
try { window.addEventListener('storage', event => {
  if (shouldResetPackedSession(event)) void packedCache.reset();
}); } catch { /* no window */ }
