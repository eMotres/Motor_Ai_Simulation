import { preparePacked } from './packedCache.ts';
import { readSessionIdentity, shouldResetPackedSession } from './packedSession.ts';
import type { PackedTicket } from './packedCache.ts';

export const LARGE_SOURCE_BYTES = 2_000_000;
export const PREFETCH_SESSION_BYTES = 150_000_000;
export const PACKED_PREPARING = 'packed-copy-preparing';

export const needsPackedCopy = (size: number | undefined, openAnyway: boolean) =>
  typeof size === 'number' && size > LARGE_SOURCE_BYTES && !openAnyway;

export function mayAutoReplace(input: { dirty: boolean; pending: boolean; typed: boolean; editing: boolean; busy: boolean; visible: boolean }): boolean {
  return input.visible && !input.dirty && !input.pending && !input.typed && !input.editing && !input.busy;
}

export async function newestOlderPacked<T extends { number: number }, R>(versions: readonly T[], target: number,
  ask: (version: T) => Promise<R>, absent: (error: unknown) => boolean): Promise<{ version: T; packed: R } | null> {
  for (const version of versions.filter((item) => item.number < target).sort((a, b) => b.number - a.number)) {
    try { return { version, packed: await ask(version) }; }
    catch (error) { if (!absent(error)) throw error; }
  }
  return null;
}

/** Visible parents and descendants of this project, with cycles and duplicate links ignored. */
export function relatedProjectIds<P extends { id: string; parent_project?: string | null }>(rows: readonly P[], selected: string): string[] {
  const byId = new Map(rows.map((row) => [row.id, row]));
  if (!byId.has(selected)) return [];
  const seen = new Set<string>();
  const result: string[] = [];
  const add = (id: string) => { if (!seen.has(id)) { seen.add(id); result.push(id); } };
  add(selected);
  let at = byId.get(selected)?.parent_project;
  while (at && byId.has(at) && !seen.has(at)) { add(at); at = byId.get(at)?.parent_project; }
  for (let cursor = 0; cursor < result.length; cursor++) {
    const parent = result[cursor];
    for (const row of rows) if (row.parent_project === parent) add(row.id);
  }
  return result;
}

export type PrefetchTarget<T extends PackedTicket = PackedTicket> = { key: string; ask: () => Promise<T> };
let generation = 0;
let account = readSessionIdentity();
let spent = 0;
let queue: Promise<void> = Promise.resolve();
const fetched = new Set<string>();

export function resetPackedPrefetch(): void { generation++; account = readSessionIdentity(); spent = 0; fetched.clear(); }
export function prefetchAllowed(): boolean {
  if (typeof navigator === 'undefined' || typeof document === 'undefined' || document.hidden) return false;
  if (/Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent)) return false;
  const connection = (navigator as Navigator & { connection?: { saveData?: boolean; effectiveType?: string } }).connection;
  return !connection?.saveData && !['slow-2g', '2g'].includes(connection?.effectiveType ?? '');
}

/** One download at a time across pages, with a session-wide byte ceiling. */
export function prefetchPackedTargets(targets: readonly PrefetchTarget[], stillCurrent: () => boolean,
  permitted = prefetchAllowed, prepare = preparePacked): Promise<void> {
  if (readSessionIdentity() !== account) resetPackedPrefetch();
  const owner = account, epoch = generation;
  const active = () => epoch === generation && readSessionIdentity() === owner && stillCurrent() && permitted();
  const task = async () => {
    for (const target of targets) {
      if (!active()) return;
      if (fetched.has(target.key)) continue;
      try {
        // Every prefetch asks the server for a fresh ticket, including cached bytes.
        const prepared = await prepare(target.key, target.ask, { missingIsUnready: true });
        if (!active()) return;
        const size = prepared.ticket.packed_size;
        if (typeof size !== 'number' || !Number.isSafeInteger(size) || size <= 0 || spent + size > PREFETCH_SESSION_BYTES) continue;
        // Reserve before the download. Navigation cannot make in-flight bytes free again.
        spent += size;
        const bytes = await prepared.bytes();
        if (!active()) return;
        if (bytes.byteLength > size) spent += bytes.byteLength - size;
        fetched.add(target.key);
      } catch { if (!active()) return; /* inaccessible or not ready: try the next permitted model */ }
    }
  };
  const next = queue.then(task, task);
  queue = next.then(() => undefined, () => undefined);
  return next;
}

try {
  window.addEventListener('packed-session-changed', resetPackedPrefetch);
  window.addEventListener('storage', (event) => {
    if (shouldResetPackedSession(event)) resetPackedPrefetch();
  });
} catch { /* server/test import */ }
