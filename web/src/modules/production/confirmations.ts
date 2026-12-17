// Confirmation of every production change (owner 2026-12-17: «чтобы точно понимать что все ознакомлены и согласны или нет»).  The server
// (production/confirmations.py) decides items, who answers and every state; this file only shapes what the page shows.

export type ConfirmState = 'pending' | 'seen' | 'agreed' | 'disagreed';
export interface ConfirmItem {
  id: string; kind: 'file' | 'change'; rev: string; published_at?: string | null; doc_id?: string; file_id?: string; name?: string; version?: string;
  text?: { en: string; zh: string }; part_id?: string;
  state: ConfirmState; seen_at?: string | null; at?: string | null; reason?: string | null;
  /** a disagreement this person later turned into "agreed": never hidden */
  was?: { state: 'disagreed'; reason?: string | null; at?: string | null } | null;
}
export interface ConfirmCounts { required: number; seen: number; agreed: number; disagreed: number; no_answer: number }
export interface ConfirmMember { email: string; role: string; items: number; summary: 'agreed' | 'seen' | 'partly' | 'disagreed' | 'no_answer'; last_at?: string | null;
  disagreed: Array<{ item: string; reason?: string | null }> }
export interface ConfirmBlock { counts: ConfirmCounts; members: ConfirmMember[] }
export interface ConfirmStatus { enabled: boolean; settings?: { mode: 'A' | 'B'; engineers: boolean; exclude?: string[]; enabled_at?: string | null; after_rev?: string | null };
  production?: ConfirmBlock; revisions?: Array<{ rev: string } & ConfirmBlock> }

/** green = everybody agreed everything; red = any disagreement; amber = something not answered; none = nothing asked. */
export function tone(c: ConfirmCounts | undefined): 'green' | 'red' | 'amber' | 'none' {
  if (!c || !c.required) return 'none';
  if (c.disagreed > 0) return 'red';
  return c.agreed === c.required ? 'green' : 'amber';
}
export const TONE_COLOR: Record<'green' | 'red' | 'amber' | 'none', string> = { green: '#16a34a', red: '#dc2626', amber: '#d97706', none: 'var(--text-3)' };

/** The open items first: disagreed, then not answered, then seen; agreed last. */
export function openFirst(items: readonly ConfirmItem[]): ConfirmItem[] {
  const order: Record<ConfirmState, number> = { disagreed: 0, pending: 1, seen: 2, agreed: 3 };
  return [...items].sort((a, b) => order[a.state] - order[b.state] || String(b.published_at ?? '').localeCompare(String(a.published_at ?? '')));
}
export const openCount = (items: readonly ConfirmItem[]): number => items.filter((i) => i.state !== 'agreed').length;
