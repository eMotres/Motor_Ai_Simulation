/**
 * Which build is this page, and which one does the server serve?  Pure functions (UpdateBanner.tsx does the reading).
 *
 * The page carries its own build in <meta name="app-build"> (web/scripts/stamp-build.mjs).  Without the tag (a local start) the first
 * /build.json that is read stands for it, as before.
 */
export interface Build { build: string; modules: Record<string, string> | null }

export function parseBuild(raw: unknown): Build | null {
  let j: unknown = raw;
  if (typeof raw === 'string') { try { j = JSON.parse(raw); } catch { return null; } }
  const o = j as { build?: unknown; modules?: unknown } | null;
  if (!o || typeof o !== 'object' || typeof o.build !== 'string' || !o.build) return null;
  return { build: o.build, modules: o.modules && typeof o.modules === 'object' ? o.modules as Record<string, string> : null };
}

export const ownBuild = (doc: Pick<Document, 'querySelector'>): Build | null =>
  parseBuild(doc.querySelector('meta[name="app-build"]')?.getAttribute('content') ?? null);

/** The modules that differ; empty = the page is current.  A new build without module prints counts as "core" (everybody). */
export function changedModules(page: Build, served: Build): Set<string> {
  const out = new Set<string>();
  if (page.build === served.build) return out;
  if (!page.modules || !served.modules) return out.add('core');
  for (const k of new Set([...Object.keys(page.modules), ...Object.keys(served.modules)])) if (page.modules[k] !== served.modules[k]) out.add(k);
  return out;
}

export const RELOADED_FOR_KEY = 'mas:reloaded-for-build';

/** May this tab reload itself for `build`?  Once for each build: when the page is still the old one afterwards, the bar stays and a person
 *  decides.  Without storage there is nothing to count with, so the page never reloads itself.  Records the attempt. */
export function mayReloadFor(storage: Pick<Storage, 'getItem' | 'setItem'> | null | undefined, build: string): boolean {
  try {
    if (!storage || storage.getItem(RELOADED_FOR_KEY) === build) return false;
    storage.setItem(RELOADED_FOR_KEY, build);
    return storage.getItem(RELOADED_FOR_KEY) === build;
  } catch { return false; }
}
