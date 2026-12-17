// The Production list as a tree (owner 2026-12-17: «производство лучше сделать в виде дерева. Например, пропеллер-стенд, и под ним всякие
// коробки такие»).  Step 1, no stored data: the productions of one die (e.g. the thrust stand's stand, control unit and meters) are grouped
// under that die as one collapsible parent; a die with one production stays a single row.  Only the rows the caller may see are grouped,
// so a factory member sees his own branches and nothing of the others.
import { readView, writeView } from '../../lib/viewMemory.ts';

export interface TreeRowIn { die: string; config: string; designation?: string | null; status: string; open_remarks?: number }
export type TreeEntry<P extends TreeRowIn> =
  | { kind: 'single'; p: P }
  | { kind: 'group'; die: string; children: P[]; unread: number; openRemarks: number; statuses: Array<{ status: string; count: number }> };

/** Group by die in the order the rows come; the roll-up sums the children's unread messages and open remarks; `statuses` lists each status
 *  with its count (one entry = they all share it). */
export function groupByDie<P extends TreeRowIn>(rows: readonly P[], unreadOf: (p: P) => number): TreeEntry<P>[] {
  const byDie = new Map<string, P[]>();
  for (const p of rows) {
    const list = byDie.get(p.die);
    if (list) list.push(p); else byDie.set(p.die, [p]);
  }
  const out: TreeEntry<P>[] = [];
  for (const [die, children] of byDie) {
    if (children.length === 1) { out.push({ kind: 'single', p: children[0] }); continue; }
    const counts = new Map<string, number>();
    for (const c of children) counts.set(c.status, (counts.get(c.status) ?? 0) + 1);
    out.push({
      kind: 'group', die, children,
      unread: children.reduce((s, c) => s + Math.max(0, unreadOf(c) || 0), 0),
      openRemarks: children.reduce((s, c) => s + Math.max(0, c.open_remarks || 0), 0),
      statuses: [...counts].map(([status, count]) => ({ status, count })),
    });
  }
  return out;
}

/** A production's name under its die: its designation, else its configuration (the die is the parent row's name). */
export function childName(p: TreeRowIn): string {
  return String(p.designation ?? '').replace(/\s+Rev\s+[A-Z]+$/, '').trim() || p.config;
}

const SCOPE = 'production.treeCollapsed';
const dies = (raw: unknown): string[] | null =>
  Array.isArray(raw) && raw.length <= 500 && raw.every((x) => typeof x === 'string' && x.length > 0 && x.length <= 200) ? raw as string[] : null;

/** The collapsed parents, remembered per browser (a vanished die is simply never shown). */
export function readCollapsed(): Set<string> {
  try { return new Set(readView(SCOPE, dies) ?? []); } catch { return new Set(); }
}
export function writeCollapsed(s: ReadonlySet<string>): void {
  try { writeView(SCOPE, [...s]); } catch { /* private window */ }
}
