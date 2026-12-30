/** Compare the saved design data, excluding only documented presentation state. */
const ROOT_VIEW = new Set(['camera', 'cameras', 'selection', 'selected', 'visibility', 'visible', 'preview', 'uiState', 'viewState', 'view_frame', 'plane_extents', 'hidden_sketch_copies']);
const STAMPS = new Set(['created_at', 'updated_at', 'modified_at', 'saved_at', 'exported_at', 'imported_at', 'timestamp']);

function normalized(value: unknown, parent = '', root = false): unknown {
  if (Array.isArray(value)) return value.map((item) => normalized(item));
  if (value !== null && typeof value === 'object') {
    const result: Record<string, unknown> = Object.create(null);
    for (const key of Object.keys(value).sort()) {
      // Names, appearances, component visibility and saved definitions are design data.
      if (root && ROOT_VIEW.has(key)) continue;
      if (parent === 'metadata' && STAMPS.has(key)) continue;
      const clean = normalized((value as Record<string, unknown>)[key], key);
      if (key === 'metadata' && clean && typeof clean === 'object' && !Object.keys(clean).length) continue;
      result[key] = clean;
    }
    return result;
  }
  if (typeof value === 'number' && (!Number.isFinite(value) || !Number.isSafeInteger(value) && Number.isInteger(value))) throw new Error('invalid numeric export');
  return value;
}

export function designFingerprint(text: string): string {
  const parsed = JSON.parse(text) as unknown;
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error('invalid design export');
  return JSON.stringify(normalized(parsed, '', true));
}

export function sameDesign(left: string, right: string): boolean {
  return designFingerprint(left) === designFingerprint(right);
}

type Revision = { document_id: string | number; revision: string | number };
type Export = Revision & { format: string; text: string };
export const revisionKey = (reply: Revision) => `${reply?.document_id ?? ''}:${reply?.revision ?? ''}`;
const validRevision = (reply: Revision) => reply && (typeof reply.document_id === 'string' || typeof reply.document_id === 'number')
  && String(reply.document_id) !== '' && (typeof reply.revision === 'string' || typeof reply.revision === 'number')
  && String(reply.revision) !== '';

/** A revision is a hint. Export only after two observations agree, and verify
 * the exported revision again before publishing a clean result. */
export function createDesignTracker() {
  let baseline: string | null = null;
  let saved = '';
  let observed = '';
  let checked = '';
  let sequence = 0;
  let dirty = false;
  let inFlight = false;
  let flight = 0;
  return {
    get dirty() { return dirty; },
    get inFlight() { return inFlight; },
    get savedRevision() { return saved; },
    reset() { baseline = null; saved = observed = checked = ''; dirty = false; inFlight = false; sequence++; flight++; },
    opened(reply: Revision, exported: Export | null) {
      this.reset();
      saved = observed = revisionKey(reply);
      // An export that raced a late recompute cannot establish a trusted base.
      try { baseline = exported && validRevision(exported) && validRevision(reply) && exported.format === 'json' && revisionKey(exported) === saved ? designFingerprint(exported.text) : null; }
      catch { baseline = null; }
    },
    observe(reply: Revision) {
      if (!validRevision(reply)) { dirty = true; throw new Error('invalid revision'); }
      const key = revisionKey(reply);
      const changed = key !== observed;
      if (changed) { observed = key; checked = ''; sequence++; }
      return { changed, stable: !changed, key };
    },
    async compare(exportDocument: () => Promise<Export>, readRevision: () => Promise<Revision>): Promise<boolean | null> {
      if (inFlight) return null;
      const target = observed;
      if (target === checked) return dirty;
      // The revision of the opened design is still the same: nothing was changed, also where no base could be taken.
      if (target === saved && !dirty) return false;
      inFlight = true;
      const currentFlight = ++flight;
      const ticket = sequence;
      try {
        const exported = await exportDocument();
        const after = await readRevision();
        if (sequence !== ticket) return null;
        if (!validRevision(after) || !validRevision(exported)) throw new Error('invalid revision');
        if (revisionKey(after) !== target || revisionKey(exported) !== target) return null;
        dirty = baseline === null || exported.format !== 'json' || designFingerprint(exported.text) !== baseline;
        checked = target;
        return dirty;
      } catch {
        if (sequence !== ticket) return null;
        dirty = true; checked = target;
        return true;
      } finally { if (flight === currentFlight) inFlight = false; }
    },
    saved(reply: Export) {
      // Call only after document.saved succeeded for this revision.
      baseline = designFingerprint(reply.text);
      saved = observed = checked = revisionKey(reply);
      dirty = false; sequence++;
    },
  };
}
