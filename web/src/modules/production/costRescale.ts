// A BOM save that changed the quantity per motor of a priced part (owner 2026-12-16): the server keeps the PIECE price and rescales the stored price per
// motor.  The page then saves its cost rows; this keeps that save from writing the old line price back.  Pure, so it is tested without a browser.

import type { CostRow, CostRowSave } from './types';

/** One line the server rescaled (``PUT .../bom`` answer ``rescaled``). */
export interface RescaledLine {
  part_id: string;
  qty: { old: number; new: number };
  piece_price: number;
  currency?: string | null;
  old: { unit_price: number };
  new: { unit_price: number };
}

const same = (a: number, b: number) => Math.abs(a - b) <= 1e-6 * Math.max(1, Math.abs(b));

/** The cost rows to send after the BOM save: a row that still holds the old line price takes the rescaled one; a price typed in this same save wins
 *  (it differs from the old value), and every other row is returned as it is. */
export function applyRescaled<R extends { part_id: string; unit_price: number | null }>(rows: readonly R[], rescaled: readonly RescaledLine[] | null | undefined): R[] {
  const by = new Map((rescaled ?? []).map((l) => [l.part_id, l]));
  if (by.size === 0) return [...rows];
  return rows.map((r) => {
    const l = by.get(r.part_id);
    return l && r.unit_price !== null && same(r.unit_price, l.old.unit_price) ? { ...r, unit_price: l.new.unit_price } : r;
  });
}

/** The rows to save: a price a placed order holds is changed only in the order (owner 2026-12-22), so it is not sent back; the server keeps it. */
export function withoutHeld(rows: readonly CostRow[], held: readonly string[] = []): CostRowSave[] {
  return rows.map(({ order_lock, ...r }) => (order_lock || held.includes(r.part_id) ? { part_id: r.part_id, note: r.note } : r));
}
