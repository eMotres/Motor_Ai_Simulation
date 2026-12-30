/** Small, deterministic pool for retained editor frames.  DOM ownership stays with the
 * host; this module only decides which entry may be retained or evicted. */
export type EditorFrameKey = { modelId: string; version: string; packed_sha256: string };
export type EditorFrameEntry<T = unknown> = { key: string; value: T; dirty: boolean; lastUsed: number; whole?: boolean };

export const frameKey = (key: EditorFrameKey) => `${key.modelId}\u0000${key.version}\u0000${key.packed_sha256}`;

/** A retained frame can be selected only after the server authorizes this opening. */
export async function withFreshFrameAuthorization<T>(load: () => Promise<T>, open: (value: T) => Promise<void>): Promise<void> {
  const authorized = await load();
  await open(authorized);
}

export function framePoolLimit(input: { phone?: boolean; deviceMemory?: number; max?: number } = {}): number {
  if (input.phone || (input.deviceMemory !== undefined && input.deviceMemory <= 4)) return 1;
  return Math.max(1, input.max ?? 3);
}

export type PoolOptions<T> = {
  /** a function is asked at every opening: the limit is lower while another window has an editor open */
  limit?: number | (() => number);
  confirmDirty?: (entry: EditorFrameEntry<T>) => boolean | Promise<boolean>;
  dispose?: (entry: EditorFrameEntry<T>) => void | Promise<void>;
};

export function createEditorFramePool<T>(options: PoolOptions<T> = {}) {
  const entries: EditorFrameEntry<T>[] = [];
  let clock = 0;
  const limit = () => Math.max(1, (typeof options.limit === 'function' ? options.limit() : options.limit) ?? 3);
  const get = (key: string) => entries.find((entry) => entry.key === key);
  const remove = async (entry: EditorFrameEntry<T>) => {
    if (entry.dirty && !(await options.confirmDirty?.(entry))) return false;
    entries.splice(entries.indexOf(entry), 1);
    await options.dispose?.(entry);
    return true;
  };
  return {
    entries: () => entries.slice(),
    get,
    async acquire(key: string, value: T, dirty = false) {
      const existing = get(key);
      if (existing) { existing.dirty = dirty || existing.dirty; return existing; }
      while (entries.length >= limit()) {
        const oldest = entries[0];
        if (!(await remove(oldest))) return null;
      }
      const entry = { key, value, dirty, lastUsed: ++clock };
      entries.push(entry);
      return entry;
    },
    async release(key: string, dirty = false) {
      const entry = get(key); if (!entry) return true;
      entry.dirty = dirty || entry.dirty;
      return remove(entry);
    },
    markDirty(key: string) { const entry = get(key); if (entry) entry.dirty = true; },
    setDirty(key: string, dirty: boolean) { const entry = get(key); if (entry) entry.dirty = dirty; },
    /** Detach an active frame from its old version after a save, without disposing it. */
    detach(key: string) { const entry = get(key); if (entry) entries.splice(entries.indexOf(entry), 1); },
    forget(key: string) { const entry = get(key); if (entry) { entries.splice(entries.indexOf(entry), 1); void options.dispose?.(entry); } },
    /** Lets go of every kept frame that is not shown and holds no unsaved change. */
    dropKept(shown: string) {
      const gone = entries.filter((entry) => entry.key !== shown && !entry.dirty);
      for (const entry of gone) { entries.splice(entries.indexOf(entry), 1); void options.dispose?.(entry); }
      return gone.map((entry) => entry.key);
    },
    clear: async () => { for (const entry of entries.slice()) await remove(entry); },
    clearClean: async () => {
      for (const entry of entries.slice()) if (!entry.dirty) await remove(entry);
    },
  };
}
