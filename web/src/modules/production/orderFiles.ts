/** What the files of an order show (owner 2026-12-26).  Pure: `node --test` imports it. */
import type { OrderFileRow, OrderFileSet, OrderFileState } from './types';

export interface StateChip { label: 'issued' | 'notIssued' | 'confirmed' | 'notConfirmed' | 'refused'; color: 'default' | 'success' | 'error' | 'info'; known: OrderFileState | null }

/** Issued and confirmed never follow from each other: a file can be issued and not confirmed. */
export function fileStateChip(row: OrderFileRow, state: 'issued' | 'confirmed'): StateChip {
  if (state === 'issued') return row.issued ? { label: 'issued', color: 'info', known: row.issued } : { label: 'notIssued', color: 'default', known: null };
  if (row.refused) return { label: 'refused', color: 'error', known: row.refused };
  return row.confirmed ? { label: 'confirmed', color: 'success', known: row.confirmed } : { label: 'notConfirmed', color: 'default', known: null };
}

/** A person writes down only what the application does not know, or changes his own note. */
export function canNote(row: OrderFileRow, state: 'issued' | 'confirmed'): boolean {
  if (state === 'confirmed' && row.refused) return false;
  return !row[state] || row[state]?.how === 'noted';
}

export const setLabelDates = (s: OrderFileSet): string => [s.from, s.until].map((d) => (d ?? '').slice(0, 10)).filter(Boolean).join(' - ');
