import { readSessionIdentity, shouldResetPackedSession } from '../cadEditor/packedSession.ts';

type Entry = { value: Promise<unknown>; until: number; generation: number; pending: boolean };
const entries = new Map<string, Entry>();
let generation = 0;
let identity = readSessionIdentity();
const TTL_MS = 1500;

/** A mutation drops reusable answers without making an in-flight page read fail. */
export function invalidateCadReads(): void { entries.clear(); }
export function resetCadReads(): void { generation += 1; entries.clear(); identity = readSessionIdentity(); }

/** Share simultaneous and very recent GET answers. Never use for packed tickets. */
export function sharedCadRead<T>(key: string, ask: () => Promise<T>, now = Date.now()): Promise<T> {
  const account = readSessionIdentity();
  if (account !== identity) resetCadReads();
  const scoped = `${account}\u0000${key}`;
  const old = entries.get(scoped);
  if (old && (old.pending || old.until > now) && old.generation === generation) return old.value as Promise<T>;
  const mine = generation;
  const entry: Entry = { value: Promise.resolve() as Promise<T>, until: 0, generation: mine, pending: true };
  const value = Promise.resolve().then(ask).then((answer) => {
    if (mine !== generation || account !== readSessionIdentity()) throw new Error('CAD account changed');
    entry.pending = false;
    entry.until = Date.now() + TTL_MS;
    return answer;
  });
  entry.value = value;
  entries.set(scoped, entry);
  void value.catch(() => { if (entries.get(scoped) === entry) entries.delete(scoped); });
  return value;
}

try {
  window.addEventListener('packed-session-changed', resetCadReads);
  window.addEventListener('packed-cache-reset', resetCadReads);
  window.addEventListener('storage', (event) => {
    if (shouldResetPackedSession(event)) resetCadReads();
  });
} catch { /* server/test import */ }
