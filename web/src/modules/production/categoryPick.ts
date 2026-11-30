// Which parts a category chip ticks (owner 2026-11-30): the rows stay, the ticks are what the Order uses.  Pure, so it is tested without a browser.
import type { CategoriesData } from './types';

export const OTHER = 'other';

export const categoryOf = (data: CategoriesData | null, partId: string): { id: string; info: CategoriesData['parts'][string] | undefined } => {
  const info = data?.parts[partId];
  return { id: info?.effective ?? OTHER, info };
};

/** The parts of one category among `partIds`; an assembly is never one of them. */
export const partsInCategory = (data: CategoriesData | null, partIds: readonly string[], id: string): string[] =>
  partIds.filter((pid) => categoryOf(data, pid).id === id && !data?.parts[pid]?.assembly);

/** A click on a category chip: if every orderable part of the category is ticked, untick them; otherwise tick them all.  The other ticks stay:
 *  several categories add up, and a row can still be ticked by hand.  Rows are never hidden. */
export function toggleCategory(picked: ReadonlySet<string>, data: CategoriesData | null, partIds: readonly string[], id: string): Set<string> {
  const ids = partsInCategory(data, partIds, id);
  const next = new Set(picked);
  if (ids.length > 0 && ids.every((p) => picked.has(p))) for (const p of ids) next.delete(p);
  else for (const p of ids) next.add(p);
  return next;
}
