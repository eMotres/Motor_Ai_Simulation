// A list as a tree with no stored data (owner 2026-12-17: «Структура каталогов производства и проектов не готова еще»): rows that share a
// parent key are drawn under one collapsible parent; a key with one row stays a single row; when ALL visible rows share one key (a customer's
// own projects) no parent is drawn at all.  Only the rows the caller may see are grouped, so no other parent name ever appears.
import { readView, writeView } from './viewMemory.ts';

export type ListTreeEntry<R> =
  | { kind: 'single'; row: R }
  | { kind: 'group'; key: string; label: string; rows: R[]; unread: number; statuses: Array<{ status: string; count: number }> };

/** `keyOf` gives the parent's label ('' = no parent: always a single row); keys compare trimmed and case-blind, the first spelling is the label. */
export function groupRows<R extends { status: string }>(rows: readonly R[], keyOf: (r: R) => string, unreadOf: (r: R) => number): ListTreeEntry<R>[] {
  const norm = (s: string) => s.trim().replace(/\s+/g, ' ').toLowerCase();
  const keys = new Set(rows.map((r) => norm(keyOf(r))).filter(Boolean));
  if (keys.size <= 1) return rows.map((row) => ({ kind: 'single', row }));
  const order: string[] = [];
  const by = new Map<string, { label: string; rows: R[] }>();
  const singles = new Map<R, true>();
  for (const r of rows) {
    const k = norm(keyOf(r));
    if (!k) { singles.set(r, true); order.push(''); continue; }
    const g = by.get(k);
    if (g) g.rows.push(r); else { by.set(k, { label: keyOf(r).trim().replace(/\s+/g, ' '), rows: [r] }); order.push(k); }
  }
  const out: ListTreeEntry<R>[] = [];
  let i = 0;
  const loose = rows.filter((r) => singles.has(r));
  for (const k of order) {
    if (!k) { out.push({ kind: 'single', row: loose[i++] }); continue; }
    const g = by.get(k)!;
    if (g.rows.length === 1) { out.push({ kind: 'single', row: g.rows[0] }); continue; }
    const counts = new Map<string, number>();
    for (const r of g.rows) counts.set(r.status, (counts.get(r.status) ?? 0) + 1);
    out.push({ kind: 'group', key: k, label: g.label, rows: g.rows, unread: g.rows.reduce((s, r) => s + Math.max(0, unreadOf(r) || 0), 0),
      statuses: [...counts].map(([status, count]) => ({ status, count })) });
  }
  return out;
}

const keysOk = (raw: unknown): string[] | null =>
  Array.isArray(raw) && raw.length <= 500 && raw.every((x) => typeof x === 'string' && x.length > 0 && x.length <= 200) ? raw as string[] : null;

/** The collapsed parents of one list, remembered per browser (a vanished parent is simply never shown). */
export function readCollapsedKeys(scope: string): Set<string> {
  try { return new Set(readView(scope, keysOk) ?? []); } catch { return new Set(); }
}
export function writeCollapsedKeys(scope: string, s: ReadonlySet<string>): void {
  try { writeView(scope, [...s]); } catch { /* private window */ }
}
