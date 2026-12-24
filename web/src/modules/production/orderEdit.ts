/** The edit state of a DRAFT order's positions (owner 2026-11-30: «интерфейс для добавления позиций в ордер, и стирания позиций из ордера, пока он еще не выпущен»).
 *
 *  One working copy of the order: add / remove / quantity / spares / motors / manufacturer change it, ONE *Save changes* sends them all in one PATCH and a line says
 *  what will change.  A removed position stays in the table struck through with *Undo* until saved; the last position cannot be removed (delete the draft).  Nothing
 *  is sent before the save.  Pure functions (no React) so they run under `node --test`. */
import type { CategoriesData, OrderDetail, OrderLine } from './types';
import { partsInCategory } from './categoryPick.ts';

export interface EditState {
  motors: string;
  /** the chosen manufacturer id, or 'none' */
  supplier: string;
  spares: Record<string, string>;
  /** only the totals typed by hand; every other total is computed as shown (motors x per motor + spares) */
  totals: Record<string, string>;
  /** parts of the BOM added to the draft, in the order they were added */
  added: string[];
  /** saved positions taken out; they stay in the table struck through until the save (Undo puts them back) */
  removed: string[];
  /** an order of the tooling list: its quantities do not follow the motors */
  tooling?: boolean;
}

/** A part of the order's BOM list the picker may offer. */
export interface Candidate { part_id: string; qty_per_motor: number; per_order?: boolean; fixed_qty?: number }

export const supplierOf = (o: OrderDetail): string => o.supplier.id ?? 'none';

export function initEdit(o: OrderDetail): EditState {
  return {
    motors: String(o.motors), supplier: supplierOf(o),
    spares: Object.fromEntries(o.lines.map((l) => [l.part_id, String(l.spares)])),
    totals: Object.fromEntries(o.lines.filter((l) => l.qty_edited).map((l) => [l.part_id, String(l.qty)])),
    added: [], removed: [], tooling: !!o.list,
  };
}

/** What the order would hold: the saved positions that are not removed, then the added ones. */
export const visibleIds = (o: OrderDetail, s: EditState): string[] => [...o.lines.map((l) => l.part_id).filter((p) => !s.removed.includes(p)), ...s.added];

/** The BOM parts the picker offers: not already in the order (a removed one comes back by Undo) and not an assembly. */
export function missingParts(bom: readonly Candidate[], data: CategoriesData | null, o: OrderDetail, s: EditState): Candidate[] {
  const have = new Set([...o.lines.map((l) => l.part_id), ...s.added]);
  return bom.filter((r) => !have.has(r.part_id) && !data?.parts[r.part_id]?.assembly);
}

/** What a position would get, by the server's rule (`order.build_lines`): `motors x per motor`, a tooling list its own quantity, a row ordered per ORDER its
 *  fixed quantity whatever the motors; plus the spares. */
export const totalOf = (row: Omit<Candidate, 'part_id'>, motors: number, spares: number, tooling: boolean): number =>
  (row.per_order ? Math.max(1, row.fixed_qty ?? 1) : Math.max(0, row.qty_per_motor) * (tooling ? 1 : motors)) + spares;

/** Add parts (by hand or by a category chip); a part already there is skipped; the new position starts with no spares. */
export function addParts(s: EditState, ids: readonly string[]): EditState {
  const next = ids.filter((p, i) => !s.added.includes(p) && ids.indexOf(p) === i);
  if (next.length === 0) return s;
  return { ...s, added: [...s.added, ...next], spares: { ...s.spares, ...Object.fromEntries(next.map((p) => [p, '0'])) } };
}

/** A category chip of the picker: every missing part of that category. */
export const addCategory = (s: EditState, data: CategoriesData | null, missing: readonly Candidate[], categoryId: string): EditState =>
  addParts(s, partsInCategory(data, missing.map((c) => c.part_id), categoryId));

export type RemoveRefusal = 'last' | null;

/** Remove a position.  An added one just goes; a saved one is struck through (Undo).  The last position is refused: delete the draft instead. */
export function removePart(o: OrderDetail, s: EditState, pid: string): { state: EditState; refused: RemoveRefusal } {
  if (visibleIds(o, s).length <= 1) return { state: s, refused: 'last' };
  if (s.added.includes(pid)) return { state: { ...s, added: s.added.filter((p) => p !== pid) }, refused: null };
  if (s.removed.includes(pid) || !o.lines.some((l) => l.part_id === pid)) return { state: s, refused: null };
  return { state: { ...s, removed: [...s.removed, pid] }, refused: null };
}

/** Is the order read again still the one the working copy was made from?  The page reads it again every few seconds while the laser nesting runs and after every
 *  download: what a person typed and has not saved stays then.  It goes only when the saved positions themselves changed (her own save, or somebody else's). */
export function sameBase(before: OrderDetail | null, now: OrderDetail): boolean {
  const base = (o: OrderDetail) => JSON.stringify([o.id, o.version ?? null, o.status, o.motors, o.supplier.id ?? null, o.lines.map((l) => [l.part_id, l.qty, l.spares, !!l.qty_edited])]);
  return before !== null && base(before) === base(now);
}

export type TypedPrice = { unit_price: string; currency: string };
const savedPrice = (l: OrderLine): TypedPrice => ({ unit_price: l.price ? String(l.price.unit_price) : '', currency: l.price?.currency ?? 'CNY' });

/** The price fields after the order was read again: a line whose saved price did not change keeps what was typed. */
export function carryPrices(typed: Record<string, TypedPrice>, before: OrderDetail | null, now: OrderDetail): Record<string, TypedPrice> {
  return Object.fromEntries(now.lines.map((l) => {
    const old = before?.id === now.id ? before.lines.find((x) => x.part_id === l.part_id) : undefined;
    const same = !!old && JSON.stringify(savedPrice(old)) === JSON.stringify(savedPrice(l));
    return [l.part_id, same && typed[l.part_id] ? typed[l.part_id] : savedPrice(l)];
  }));
}

export const undoRemove = (s: EditState, pid: string): EditState => ({ ...s, removed: s.removed.filter((p) => p !== pid) });

const num = (v: string | undefined): number => Number(v === undefined || v === '' ? 0 : v);

/** A per-order line and a tooling line keep their quantity (the computed one without its spares) whatever the motors. */
const computedTotal = (l: OrderLine, s: EditState): number =>
  (l.per_order || s.tooling ? l.qty_computed - l.spares : Number(s.motors) * l.qty_per_motor) + num(s.spares[l.part_id]);

/** The total a saved position shows: the hand-typed one, else what the motors and the spares on the screen give at once (owner 2026-12-22: «когда добавляю
 *  spare total не пересчитывается»); empty while the motors or the spares are not a number. */
export function totalShown(l: OrderLine, s: EditState): string {
  const typed = s.totals[l.part_id];
  if (typed !== undefined) return typed;
  const v = computedTotal(l, s);
  return s.motors !== '' && Number.isFinite(v) ? String(v) : '';
}

/** Leaving an emptied total field: the position follows the computation again. */
export function clearEmptyTotal(s: EditState, pid: string): EditState {
  if (s.totals[pid] !== '') return s;
  const totals = { ...s.totals }; delete totals[pid];
  return { ...s, totals };
}

/** One saved position as the PATCH sends it (spares; a hand-typed total only when it differs from what the computation gives). */
function savedItem(l: OrderLine, s: EditState): { part_id: string; spares: number; qty?: number } {
  const typed = s.totals[l.part_id] ?? '';
  const sp = num(s.spares[l.part_id]);
  return { part_id: l.part_id, spares: sp, ...(typed !== '' && Number.isFinite(Number(typed)) && Number(typed) !== computedTotal(l, s) ? { qty: Number(typed) } : {}) };
}

export interface Summary { added: number; removed: number; quantities: number; motors: boolean; supplier: boolean; count: number }

/** What the save would change, for the line under the button ("+2 positions, -1, 3 quantities"). */
export function summarise(o: OrderDetail, s: EditState): Summary {
  const kept = o.lines.filter((l) => !s.removed.includes(l.part_id));
  const quantities = kept.filter((l) => {
    const it = savedItem(l, s);
    return it.spares !== l.spares || (it.qty ?? null) !== (l.qty_edited ? l.qty : null);          // a hand-typed total set, changed or given back to the computation
  }).length;
  const motors = Number(s.motors) !== o.motors;
  const supplier = s.supplier !== supplierOf(o);
  const count = s.added.length + s.removed.length + quantities + (motors ? 1 : 0) + (supplier ? 1 : 0);
  return { added: s.added.length, removed: s.removed.length, quantities, motors, supplier, count };
}

export const isDirty = (o: OrderDetail, s: EditState): boolean => summarise(o, s).count > 0;

/** Why the save cannot be sent yet, or null. */
export function saveProblem(o: OrderDetail, s: EditState): 'motors' | 'qty' | 'spares' | 'empty' | null {
  const m = Number(s.motors);
  if (!Number.isInteger(m) || m < 1) return 'motors';
  const ids = visibleIds(o, s);
  if (ids.length === 0) return 'empty';
  for (const p of ids) {
    const sp = s.spares[p] ?? '';
    if (sp !== '' && (!Number.isInteger(Number(sp)) || Number(sp) < 0)) return 'spares';
    const t = s.totals[p];
    if (t !== undefined && t !== '' && (!Number.isInteger(Number(t)) || Number(t) < 1)) return 'qty';
  }
  return null;
}

/** The ONE PATCH body: the motors, the manufacturer (when it changed), every position of the order as it should be, and the version it was made from. */
export function payload(o: OrderDetail, s: EditState): { motors: number; items: Array<{ part_id: string; spares: number; qty?: number }>; supplier_id?: string; version?: string } {
  const items = [
    ...o.lines.filter((l) => !s.removed.includes(l.part_id)).map((l) => savedItem(l, s)),
    ...s.added.map((p) => ({ part_id: p, spares: num(s.spares[p]) })),
  ];
  return { motors: Number(s.motors), items, ...(s.supplier !== supplierOf(o) ? { supplier_id: s.supplier } : {}), ...(o.version ? { version: o.version } : {}) };
}
