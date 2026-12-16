/** The ticked rows of the BOM's order (owner 2026-11-30: «тогда надо делать кнопку не нажимаемую пока я не выберу производителя … или вообще её убери»).
 *
 *  There is NO order mode and no header "Order" button: the row checkboxes are always there for who may order, and the "Make order" panel exists exactly
 *  while at least one part is ticked (by a chip or by hand).  Its one button, *Make order*, is disabled until a manufacturer is chosen.  *Clear selection*
 *  asks first when more than one part is ticked.  A successful create spends the selection and the app opens the new order.  The ticked rows are remembered
 *  for the session (storage, scoped to the motor and the list) so a sort, a part card or another production tab does not lose them; a reload clears them.
 *  Pure functions (no React) so they run under `node --test`. */

export interface OrderSelection { picked: ReadonlySet<string> }

export const EMPTY: OrderSelection = { picked: new Set() };

/** The panel is open exactly while something is ticked. */
export const panelOpen = (s: OrderSelection): boolean => s.picked.size > 0;

/** A category chip or a checkbox changed the selection. */
export const withPicked = (_s: OrderSelection, picked: ReadonlySet<string>): OrderSelection => ({ picked });

/** "Clear selection": one part (or none) is cleared at once; more than one asks first (``confirm`` = how many parts would be cleared). */
export type ClearPress = { state: OrderSelection; confirm: number | null };
export function pressClear(s: OrderSelection): ClearPress {
  if (s.picked.size > 1) return { state: s, confirm: s.picked.size };
  return { state: EMPTY, confirm: null };
}

/** The answer to the confirmation: yes clears, no changes nothing. */
export const answerClear = (s: OrderSelection, clear: boolean): OrderSelection => (clear ? EMPTY : s);

/** The order was created: the selection is spent (so the panel closes) and the app goes to the new order. */
export const afterCreate = (_s: OrderSelection): { state: OrderSelection; openOrder: true } => ({ state: EMPTY, openOrder: true });

// ── the selection of the session ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

export interface OrderStorage { getItem(key: string): string | null; setItem(key: string, value: string): void; removeItem(key: string): void }
const defaultStorage = (): OrderStorage | null => { try { return typeof sessionStorage === 'undefined' ? null : sessionStorage; } catch { return null; } };
export const selectionKey = (die: string, config: string, list: string): string => `production.order.${die}.${config}.${list}`;

export function readSelection(key: string, storage: OrderStorage | null = defaultStorage()): OrderSelection {
  try {
    const raw = storage?.getItem(key);
    if (!raw) return EMPTY;
    const v = JSON.parse(raw) as { picked?: unknown };
    const ids = Array.isArray(v.picked) ? v.picked.filter((x): x is string => typeof x === 'string') : [];
    return ids.length ? { picked: new Set(ids) } : EMPTY;
  } catch { return EMPTY; }
}

export function writeSelection(key: string, s: OrderSelection, storage: OrderStorage | null = defaultStorage()): void {
  try {
    if (!storage) return;
    if (s.picked.size === 0) storage.removeItem(key);
    else storage.setItem(key, JSON.stringify({ picked: [...s.picked] }));
  } catch { /* storage blocked or full: the selection is simply not remembered */ }
}
