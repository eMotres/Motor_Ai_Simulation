// The words for a motor that another account's take holds (owner 2026-12-05): the load says so in one sentence, the catalog row says it in a tooltip.
// The translator is handed in (the component's own, or nsT('motors') for the load), so the sentence follows the language of whoever reads it.
import { heldWho, isParked, type HeldTake } from './takes.ts';

type T = (key: string, opts?: Record<string, unknown>) => string;

/** Thrown by a load that a take refused: its message is already the sentence for the person (not "cannot activate ..."). */
export class HeldError extends Error {}

function since(iso: string | null | undefined): string {
  if (!iso) return '?';
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? String(iso) : d.toLocaleString();
}

/** "Held by <label> (<holder>) since <time> - <purpose>; it opens when released."  With `withKept`: the motor that was loaded before stays loaded. */
export function heldText(t: T, take: HeldTake, withKept = true): string {
  if (isParked(take)) return t('held.parked', { who: String(take.label ?? '').trim() || take.holder || '?', since: since(take.parked_at), purpose: String(take.purpose ?? '').trim() || t('held.noPurpose') });
  const text = t('held.text', { who: heldWho(take), since: since(take.taken_at), purpose: String(take.purpose ?? '').trim() || t('held.noPurpose') });
  return withKept ? `${text} ${t('held.kept')}` : text;
}
